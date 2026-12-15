from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.golf_push import send_golf_reminders, send_golf_results
from app.models import DeviceToken, Tournament, User
from app.notify import get_notifier
from app.sync.espn import get_scoreboard_client
from golfkit import befriend, make_person, make_pick, make_tournament, results
from test_reminders import FakeNotifier
from test_sync import FakeClient, pl

NOW = datetime(2027, 1, 20, 23, 0, tzinfo=UTC)  # Wednesday evening
SOON = NOW + timedelta(hours=5, minutes=59)


@pytest.fixture
def now(clock):
    clock.dt = NOW
    return NOW


async def with_device(session, handle):
    uid = await make_person(session, handle)
    session.add(DeviceToken(token=f"tok-{handle}", user_id=uid, platform="ios"))
    await session.commit()
    return uid


async def golfer(session, handle="josh"):
    """Someone with a device who picked last week's tournament."""
    uid = await with_device(session, handle)
    old, ps = await make_tournament(session, starts_at=NOW - timedelta(days=7), week=2, status="final")
    await make_pick(session, uid, old, ps[:6], ps[0], -10)
    await session.execute(update(Tournament).where(Tournament.id == old.id).values(result_pushed_at=NOW))
    await session.commit()
    return uid


async def remind(session, clock, notifier=None):
    notifier = notifier or FakeNotifier()
    n = await send_golf_reminders(session, notifier, clock)
    await session.commit()
    return n, getattr(notifier, "sent", [])


async def announce(session, clock, notifier=None):
    notifier = notifier or FakeNotifier()
    n = await send_golf_results(session, notifier, clock)
    await session.commit()
    return n, getattr(notifier, "sent", [])


async def test_reminds_six_hours_before_the_lock(session, clock, now):
    await golfer(session)
    await make_tournament(session, starts_at=SOON)
    n, sent = await remind(session, clock)
    assert n == 1 and sent == [
        (["tok-josh"], "Picks lock soon", "Sony Open in Hawaii picks lock in a few hours. Pick your six.")
    ]


async def test_no_reminder_earlier_than_six_hours(session, clock, now):
    await golfer(session)
    await make_tournament(session, starts_at=NOW + timedelta(hours=6, minutes=1))
    assert (await remind(session, clock))[0] == 0


async def test_no_reminder_after_the_start_or_when_not_scheduled(session, clock, now):
    await golfer(session)
    await make_tournament(session, starts_at=NOW)
    await make_tournament(session, starts_at=SOON, week=4, status="canceled")
    assert (await remind(session, clock))[0] == 0


async def test_no_reminder_once_picked(session, clock, now):
    uid = await golfer(session)
    t, ps = await make_tournament(session, starts_at=SOON)
    await make_pick(session, uid, t, ps[:6], ps[0], -14)
    assert (await remind(session, clock))[0] == 0


async def test_no_reminder_for_someone_who_never_picked_golf_and_has_no_friend_in(session, clock, now):
    await with_device(session, "josh")
    sam = await make_person(session, "sam")  # a stranger who picked
    t, ps = await make_tournament(session, starts_at=SOON)
    await make_pick(session, sam, t, ps[:6], ps[0], -14)
    assert (await remind(session, clock))[0] == 0


async def test_reminder_when_a_friend_has_picked_this_tournament(session, clock, now):
    me, sam = await with_device(session, "josh"), await make_person(session, "sam")
    await befriend(session, sam, me)
    t, ps = await make_tournament(session, starts_at=SOON)
    await make_pick(session, sam, t, ps[:6], ps[0], -14)
    n, sent = await remind(session, clock)
    assert n == 1 and sent[0][0] == ["tok-josh"]


async def test_no_reminder_without_a_device(session, clock, now):
    uid = await make_person(session, "josh")
    old, ps = await make_tournament(session, starts_at=NOW - timedelta(days=7), week=2, status="final")
    await make_pick(session, uid, old, ps[:6], ps[0], -10)
    await make_tournament(session, starts_at=SOON)
    assert (await remind(session, clock))[0] == 0


async def test_reminded_once(session, clock, now):
    uid = await golfer(session)
    await make_tournament(session, starts_at=SOON)
    assert (await remind(session, clock))[0] == 1
    assert await session.scalar(select(User.reminded_at).where(User.id == uid)) == NOW
    clock.dt = NOW + timedelta(hours=1)
    assert (await remind(session, clock))[0] == 0


async def test_a_failed_reminder_is_tried_again_and_dead_devices_are_dropped(session, clock, now):
    await golfer(session)
    await make_tournament(session, starts_at=SOON)

    class Broken:
        async def send(self, *a):
            raise RuntimeError("push service down")

    assert (await remind(session, clock, Broken()))[0] == 0
    assert (await remind(session, clock, FakeNotifier(dead=["tok-josh"])))[0] == 1
    assert (await session.scalars(select(DeviceToken))).all() == []


async def finished(session, friends=("sam",), mine=True):
    """A final tournament: my six all made the weekend, my winner won, my score was right (14 points)."""
    me = await with_device(session, "josh")
    others = [await make_person(session, h) for h in friends]
    for o in others:
        await befriend(session, me, o)
    t, ps = await make_tournament(session, starts_at=NOW - timedelta(days=4), field=14)
    if mine:
        await make_pick(session, me, t, ps[:6], ps[0], -16)
    await session.execute(update(type(ps[0])).where(type(ps[0]).id == ps[0].id).values(name="Chris Gotterup"))
    await results(session, t, winning_score=-16, cut=ps[:10], places={ps[0]: 1})
    return me, others, t, ps


async def test_result_push_when_final(session, clock, now):
    me, (sam,), t, ps = await finished(session)
    await make_pick(session, sam, t, ps[6:12], ps[6], -12)  # four made the weekend
    n, sent = await announce(session, clock)
    assert n == 1 and sent == [(["tok-josh"], "Sony Open in Hawaii: Chris Gotterup -16", "You 14, @sam 4")]
    assert (await session.get(Tournament, t.id, populate_existing=True)).result_pushed_at == NOW
    assert (await announce(session, clock))[0] == 0  # announced once


@pytest.mark.parametrize("score,text", [(0, "E"), (2, "+2")])
async def test_winning_score_reads_as_golf_writes_it(session, clock, now, score, text):
    _, _, t, _ = await finished(session)
    await session.execute(update(Tournament).where(Tournament.id == t.id).values(winning_score=score))
    await session.commit()
    _, sent = await announce(session, clock)
    assert sent[0][1] == f"Sony Open in Hawaii: Chris Gotterup {text}"


async def test_nothing_is_announced_before_final(session, clock, now):
    _, _, t, _ = await finished(session)
    await session.execute(update(Tournament).where(Tournament.id == t.id).values(status="in_progress"))
    await session.commit()
    assert (await announce(session, clock))[0] == 0
    assert (await session.get(Tournament, t.id, populate_existing=True)).result_pushed_at is None


async def test_result_announced_once_even_if_the_push_fails(session, clock, now):
    await finished(session)

    class Broken:
        async def send(self, *a):
            raise RuntimeError("push service down")

    assert (await announce(session, clock, Broken()))[0] == 0
    assert (await announce(session, clock))[0] == 0


async def test_no_result_push_without_a_pick(session, clock, now):
    await finished(session, mine=False)
    assert (await announce(session, clock))[0] == 0


async def test_no_result_push_without_friends(session, clock, now):
    await finished(session, friends=())
    assert (await announce(session, clock))[0] == 0


async def test_no_result_push_when_muted(session, clock, now):
    me, *_ = await finished(session)
    await session.execute(update(User).where(User.id == me).values(result_pushes=False))
    await session.commit()
    assert (await announce(session, clock))[0] == 0


async def test_more_than_three_friends_are_counted(session, clock, now):
    await finished(session, friends=("dan", "amy", "sam", "bob"))
    _, sent = await announce(session, clock)
    assert sent[0][2] == "You 14, @amy 0 · You 14, @bob 0 · You 14, @dan 0 +1 more"


async def test_friend_without_a_pick_scores_zero(session, clock, now):
    await finished(session)
    assert (await announce(session, clock))[1][0][2] == "You 14, @sam 0"


async def test_cron_sends_golf_pushes_and_survives_a_failure(client, session, clock, now):
    await finished(session)
    await make_tournament(session, starts_at=SOON, week=4)  # josh picked golf before and hasn't picked this one
    notifier = FakeNotifier()
    app = client._transport.app
    app.dependency_overrides[get_scoreboard_client] = lambda: FakeClient(pl(1, type=4))
    app.dependency_overrides[get_notifier] = lambda: notifier
    secret = {"X-Sync-Secret": "test-sync-secret-0123456789"}
    r = await client.post("/internal/sync", headers=secret)
    assert r.status_code == 200
    assert sorted(s[1] for s in notifier.sent) == ["Picks lock soon", "Sony Open in Hawaii: Chris Gotterup -16"]

    class Broken:
        async def send(self, *a):
            raise RuntimeError("push service down")

    await session.execute(update(Tournament).values(result_pushed_at=None))
    await session.execute(update(User).values(reminded_at=None))
    await session.commit()
    app.dependency_overrides[get_notifier] = lambda: Broken()
    clock.dt = NOW + timedelta(hours=2)
    r = await client.post("/internal/sync", headers=secret)
    assert r.status_code == 200 and r.json() == {"nfl": 0, "cfb": 0, "pga": 0}


async def test_no_reminder_while_the_field_is_not_out(session, clock, now):
    await golfer(session)
    await make_tournament(session, starts_at=SOON, field=0)  # nothing to pick from yet
    assert (await remind(session, clock))[0] == 0
