import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
from sqlalchemy import update

from app.models import Game

from test_auth import code, gql
from test_espn import sched
from test_friends import make_user
from test_picks import mkgame

Q = "query($g:ID!,$h:Boolean!){recentGames(gameId:$g,home:$h){kickoffAt opponentName opponentAbbr home teamScore opponentScore}}"
KICKOFF = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)
# team 12: five finals before the week-14 kickoff, one after it
REGULAR = {"events": [
    sched(f"2026-{d}T18:00Z", "post", "STATUS_FINAL", 20 + i, 10, home=i % 2 == 0)
    for i, d in enumerate(["11-01", "11-08", "11-15", "11-22", "11-29", "12-20"])
]}
POST = {"events": [sched("2027-01-10T18:00Z", "post", "STATUS_FINAL", 31, 30)]}


class FakeEspn:
    def __init__(self, fail=0, session=None):
        self.calls, self.fail, self.session, self.in_tx = [], fail, session, []

    async def fetch_schedule(self, league, team_id, season, season_type):
        self.calls.append((league, team_id, season, season_type))
        if self.session:
            self.in_tx.append(self.session.in_transaction())
        if self.fail:
            self.fail -= 1
            raise httpx.ConnectError("espn is down")
        return REGULAR if season_type == 2 else POST


def install(client, fake):
    @asynccontextmanager
    async def ctx():
        yield fake

    client._transport.app.state.open_espn = ctx
    return fake


async def game(session, ext="1", **kw):
    kw = {"home_team_id": "12", "away_team_id": "14", "week": 14, **kw}
    fixed = {k: kw.pop(k) for k in ("week", "season_type") if k in kw}  # mkgame sets these itself
    g = await mkgame(session, kw.pop("kickoff", KICKOFF), ext, **kw)
    await session.execute(update(Game).where(Game.id == g.id).values(**fixed))
    await session.commit()
    return g


async def ask(client, headers, g, home=True):
    _, body = await gql(client, Q, {"g": str(g.id), "h": home}, headers)
    return body


async def test_last_four_before_kickoff_newest_first(client, session):
    fake, (h, _) = install(client, FakeEspn()), await make_user(client, "josh")
    rows = (await ask(client, h, await game(session)))["data"]["recentGames"]
    assert [r["kickoffAt"][:10] for r in rows] == ["2026-11-29", "2026-11-22", "2026-11-15", "2026-11-08"]
    assert rows[0] == {
        "kickoffAt": "2026-11-29T18:00:00+00:00", "opponentName": "Team 99", "opponentAbbr": "T99",
        "home": True, "teamScore": 24, "opponentScore": 10,
    }


async def test_requires_login(client, session):
    fake = install(client, FakeEspn())
    assert code(await ask(client, None, await game(session))) == "UNAUTHENTICATED"
    assert fake.calls == []


async def test_second_call_same_week_uses_cache(client, session):
    fake, (h, _) = install(client, FakeEspn()), await make_user(client, "josh")
    g = await game(session)
    first, second = await ask(client, h, g), await ask(client, h, g)
    assert first == second and len(fake.calls) == 1


async def test_shared_across_users(client, session):
    fake, (a, _), (b, _) = install(client, FakeEspn()), await make_user(client, "josh"), await make_user(client, "maria")
    g = await game(session)
    await ask(client, a, g)
    assert len((await ask(client, b, g))["data"]["recentGames"]) == 4 and len(fake.calls) == 1


async def test_a_second_game_in_the_same_week_refetches(client, session):
    # every bowl and playoff round of a CFB season is one ESPN week: the first game's answer must not serve the next
    fake, (h, _) = install(client, FakeEspn()), await make_user(client, "josh")
    first = await game(session)
    later = await game(session, "2", home_team_id="30", away_team_id="12", kickoff=datetime(2026, 12, 27, 18, 0, tzinfo=UTC))
    await ask(client, h, first)
    rows = (await ask(client, h, later, home=False))["data"]["recentGames"]
    assert len(fake.calls) == 2 and rows[0]["kickoffAt"][:10] == "2026-12-20"


async def test_no_database_transaction_is_held_while_espn_answers(client, session):
    fake, (h, _) = install(client, FakeEspn(session=session)), await make_user(client, "josh")
    assert len((await ask(client, h, await game(session)))["data"]["recentGames"]) == 4
    assert fake.in_tx == [False]


async def test_new_week_refetches_and_replaces(client, session):
    fake, (h, _) = install(client, FakeEspn()), await make_user(client, "josh")
    w14, w15 = await game(session), await game(session, "2", week=15)
    await ask(client, h, w14)
    await ask(client, h, w15)
    assert len(fake.calls) == 2
    await ask(client, h, w14)
    assert len(fake.calls) == 3


async def test_regular_season_fetches_one_feed(client, session):
    fake, (h, _) = install(client, FakeEspn()), await make_user(client, "josh")
    await ask(client, h, await game(session))
    assert fake.calls == [("nfl", "12", 2026, 2)]


async def test_postseason_fetches_both_feeds(client, session):
    fake, (h, _) = install(client, FakeEspn()), await make_user(client, "josh")
    g = await game(session, season_type=3, week=2, kickoff=datetime(2027, 1, 17, 18, 0, tzinfo=UTC))
    rows = (await ask(client, h, g))["data"]["recentGames"]
    assert fake.calls == [("nfl", "12", 2026, 2), ("nfl", "12", 2026, 3)]
    assert [r["kickoffAt"][:10] for r in rows] == ["2027-01-10", "2026-12-20", "2026-11-29", "2026-11-22"]


async def test_espn_failure_is_unavailable_and_not_cached(client, session):
    fake, (h, _) = install(client, FakeEspn(fail=1)), await make_user(client, "josh")
    g = await game(session)
    assert code(await ask(client, h, g)) == "UNAVAILABLE"
    assert len((await ask(client, h, g))["data"]["recentGames"]) == 4 and len(fake.calls) == 2


async def test_no_team_id_is_empty(client, session):
    fake, (h, _) = install(client, FakeEspn()), await make_user(client, "josh")
    g = await game(session, home_team_id=None)
    assert (await ask(client, h, g))["data"]["recentGames"] == [] and fake.calls == []


async def test_unknown_or_malformed_game(client, session):
    install(client, FakeEspn())
    h, _ = await make_user(client, "josh")
    for bad in (str(uuid.uuid4()), "nope"):
        _, body = await gql(client, Q, {"g": bad, "h": True}, h)
        assert code(body) == "NOT_FOUND"
