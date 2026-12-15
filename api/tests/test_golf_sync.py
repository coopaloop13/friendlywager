from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.models import Game, LeagueState, Tournament, TournamentPlayer
from app.sync.espn import get_scoreboard_client
from app.sync.golf import REMIND_BEFORE, sync_pga
from app.sync.service import IDLE, quiet_until
from test_golf_feed import after_round_two, final, load, players, pre
from test_sync import FakeClient, ev, pl

BEFORE = datetime(2026, 1, 13, tzinfo=UTC)  # two days before the Sony Open
START = datetime(2026, 1, 15, 5, tzinfo=UTC)
SECRET = {"X-Sync-Secret": "test-sync-secret-0123456789"}


class FakeGolf(FakeClient):
    """Football answers as FakeClient; golf answers `default`, or `by_date[dates]` when asked for a date."""

    def __init__(self, default, by_date=None, football=None):
        super().__init__(football or pl(1, type=4))
        self.default, self.by_date, self.golf_calls = default, by_date or {}, []

    async def fetch_golf(self, dates=None):
        self.golf_calls.append(dates)
        return self.by_date.get(dates, self.default)


async def sync(session, clock, payload, when=BEFORE, **kw):
    clock.dt = when
    return await sync_pga(session, FakeGolf(payload, **kw), clock)


async def the_tournament(session) -> Tournament:
    return (await session.scalars(select(Tournament).execution_options(populate_existing=True))).one()


async def field(session, **where):
    q = select(TournamentPlayer).filter_by(**where).execution_options(populate_existing=True)
    return list(await session.scalars(q))


async def test_loads_the_current_tournament_and_field(session, clock):
    assert await sync(session, clock, pre()) == 120
    t = await the_tournament(session)
    assert (t.name, t.season, t.week, t.status, t.starts_at) == ("Sony Open in Hawaii", 2026, 3, "scheduled", START)
    assert len(await field(session)) == 120
    s = await session.get(LeagueState, "pga")
    assert (s.season, s.season_type, s.week, s.last_synced_at) == (2026, 2, 3, BEFORE)


async def test_asks_the_feed_for_the_current_event_by_date(session, clock):
    clock.dt = BEFORE
    fake = FakeGolf(pre())
    await sync_pga(session, fake, clock)
    assert fake.golf_calls == [None, "20260115"]


async def test_resync_updates_scores_and_never_removes_a_player(session, clock):
    await sync(session, clock, pre())
    done = final()
    gone = players(done).pop()  # the feed dropped someone mid-tournament
    await sync(session, clock, done, when=START + timedelta(days=4))
    t = await the_tournament(session)
    assert (t.status, t.winning_score) == ("final", -16)
    assert len(await field(session)) == 120
    (winner,) = await field(session, name="Chris Gotterup")
    assert (winner.score, winner.position, winner.made_cut) == (-16, 1, True)
    (kept,) = await field(session, external_id=gone["id"])
    assert kept.withdrawn is False  # only a pre-start disappearance means "withdrew"


async def test_player_missing_before_the_start_is_marked_withdrawn(session, clock):
    await sync(session, clock, pre())
    short = pre()
    gone = players(short).pop()
    await sync(session, clock, short)
    (p,) = await field(session, external_id=gone["id"])
    assert p.withdrawn is True
    assert len(await field(session, withdrawn=True)) == 1
    await sync(session, clock, pre())  # back in the field
    assert await field(session, withdrawn=True) == []


async def test_empty_field_before_the_start_marks_nobody(session, clock):
    await sync(session, clock, pre())
    empty = pre()
    empty["events"][0]["competitions"][0]["competitors"] = []
    assert await sync(session, clock, empty) == 0
    assert await field(session, withdrawn=True) == [] and len(await field(session)) == 120


async def test_second_event_of_a_week_never_replaces_the_first(session, clock):
    two = load("espn_pga_two_events.json")
    when = datetime(2026, 7, 14, tzinfo=UTC)
    await sync(session, clock, two, when=when)
    two["events"].reverse()  # the feed lists Corales first this time
    players(two, 1).pop()  # ...and The Open's field changed: it must still be read
    assert await sync(session, clock, two, when=when) == 155
    assert (await the_tournament(session)).name == "The Open"
    assert (await session.get(LeagueState, "pga")).last_synced_at == when


async def test_start_time_is_one_way_once_passed(session, clock):
    await sync(session, clock, pre())
    later = pre()
    later["events"][0]["date"] = "2026-01-16T05:00Z"
    await sync(session, clock, later, when=START + timedelta(hours=1))  # already started: can't move later
    assert (await the_tournament(session)).starts_at == START
    earlier = pre()
    earlier["events"][0]["date"] = "2026-01-15T03:00Z"
    await sync(session, clock, earlier, when=START + timedelta(hours=1))
    assert (await the_tournament(session)).starts_at == START - timedelta(hours=2)


async def test_future_start_time_moves_freely(session, clock):
    await sync(session, clock, pre())
    later = pre()
    later["events"][0]["date"] = "2026-01-16T05:00Z"
    await sync(session, clock, later)
    assert (await the_tournament(session)).starts_at == START + timedelta(days=1)


async def test_unfinished_tournament_is_refreshed_after_the_feed_moves_on(session, clock):
    await sync(session, clock, after_round_two(), when=START + timedelta(days=2))
    # Tuesday: the calendar has moved on to The American Express, which has no field yet
    nothing = {"leagues": final()["leagues"], "events": []}
    fake = FakeGolf(nothing, by_date={"20260115": final()})
    clock.dt = datetime(2026, 1, 20, tzinfo=UTC)
    await sync_pga(session, fake, clock)
    assert fake.golf_calls == [None, "20260122", "20260115"]
    t = await the_tournament(session)
    assert (t.status, t.winning_score) == ("final", -16)
    assert (await session.get(LeagueState, "pga")).week == 3  # stays put until the next one loads


async def test_a_finished_tournament_is_not_fetched_again(session, clock):
    await sync(session, clock, final(), when=START + timedelta(days=4))
    fake = FakeGolf({"leagues": final()["leagues"], "events": []})
    clock.dt = datetime(2026, 1, 20, tzinfo=UTC)
    await sync_pga(session, fake, clock)
    assert fake.golf_calls == [None, "20260122"]


async def test_offseason_only_records_the_sync(session, clock):
    await sync(session, clock, pre())
    later = datetime(2027, 6, 1, tzinfo=UTC)
    assert await sync(session, clock, {"leagues": final()["leagues"], "events": []}, when=later) == 0
    s = await session.get(LeagueState, "pga", populate_existing=True)
    assert (s.week, s.last_synced_at) == (3, later)


async def test_offseason_with_nothing_stored(session, clock):
    assert await sync(session, clock, {"events": []}) == 0
    assert await session.get(LeagueState, "pga") is None


async def test_cron_syncs_pga(client, session, clock):
    clock.dt = BEFORE
    fake = FakeGolf(pre(), football=pl(6, ev("1", date="2026-01-18T18:00Z")))
    client._transport.app.dependency_overrides[get_scoreboard_client] = lambda: fake
    r = await client.post("/internal/sync", headers=SECRET)
    assert r.status_code == 200 and r.json() == {"nfl": 1, "cfb": 0, "pga": 120}
    assert await session.scalar(select(func.count()).select_from(TournamentPlayer)) == 120


async def test_a_golf_failure_keeps_football(client, session, clock):
    class NoGolf(FakeGolf):
        async def fetch_golf(self, dates=None):
            raise RuntimeError("espn golf down")

    clock.dt = BEFORE
    fake = NoGolf(None, football=pl(6, ev("1", date="2026-01-18T18:00Z")))
    client._transport.app.dependency_overrides[get_scoreboard_client] = lambda: fake
    r = await client.post("/internal/sync", headers=SECRET)
    assert r.status_code == 502 and r.json() == {"nfl": 1, "cfb": 0, "pga": None}
    await session.rollback()
    assert await session.scalar(select(func.count()).select_from(Game)) == 1


async def test_cron_wakes_six_hours_before_a_tournament(session, clock):
    await sync(session, clock, pre(), when=START - timedelta(hours=6, minutes=20))
    assert await quiet_until(session, clock.dt) == START - REMIND_BEFORE
    assert REMIND_BEFORE == timedelta(hours=6)


async def test_cron_keeps_its_hourly_rhythm_when_golf_is_far_off(session, clock):
    await sync(session, clock, pre())
    assert await quiet_until(session, BEFORE) == BEFORE + IDLE


async def test_a_tournament_in_progress_does_not_keep_the_cron_busy(session, clock):
    when = START + timedelta(days=2)
    await sync(session, clock, after_round_two(), when=when)
    assert await quiet_until(session, when) == when + IDLE


async def test_a_stored_event_that_breaks_does_not_stop_the_current_one(session, clock):
    # a team event was stored before its field was posted; once it starts, refreshing it fails every run
    session.add(Tournament(external_id="team", season=2026, week=2, name="Team event", status="scheduled",
                           starts_at=START - timedelta(days=7)))
    await session.commit()

    class Flaky(FakeGolf):
        async def fetch_golf(self, dates=None):
            if dates == "20260108":
                raise RuntimeError("unreadable event")
            return await super().fetch_golf(dates)

    clock.dt = BEFORE
    assert await sync_pga(session, Flaky(pre()), clock) == 120
    await session.commit()
    assert len(await field(session)) == 120
    assert (await session.get(LeagueState, "pga")).week == 3
