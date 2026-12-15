import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models import Friendship, LeagueState
from golfkit import make_pick, make_tournament, results
from test_auth import code, gql
from test_friends import make_user
from test_results import PAGE_BOARD, PAGE_CURRENT_WEEK

NOW = datetime(2027, 1, 13, 12, 0, tzinfo=UTC)
START = NOW + timedelta(days=1)

# the exact strings web/src/lib/golf.ts sends
PLAYER = "id name score position madeCut withdrawn"
PICK = f"players {{ {PLAYER} }} winnerId winningScore points {{ cut place score total }}"
PAGE_TOURNAMENT = f"query {{ currentTournament {{ id name season week startsAt status locked winningScore winnerName players {{ {PLAYER} }} myPick {{ {PICK} }} }} friends {{ id }} }}"
PAGE_SAVE = f"mutation($t: ID!, $p: [ID!]!, $w: ID!, $s: Int!) {{ saveGolfPick(tournamentId: $t, playerIds: $p, winnerId: $w, winningScore: $s) {{ {PICK} }} }}"
PAGE_DELETE = "mutation($t: ID!) { deleteGolfPick(tournamentId: $t) }"
PAGE_GOLF_MATCHUP = f"query($f: ID!, $s: Int!, $w: Int!) {{ golfMatchup(friendId: $f, season: $s, week: $w) {{ tournament {{ name season week startsAt status winningScore winnerName myPick {{ {PICK} }} }} theirs {{ {PICK} }} }} }}"
PAGE_H2H = "query($f: ID!, $l: League!, $s: Int!) { headToHead(friendId: $f, league: $l, season: $s) { pointsFor pointsAgainst weeksWon weeksLost weeksTied } }"
PAGE_LANDING = "query($l: League!) { currentWeek(league: $l) { league season seasonType week } friends { id handle } }"


@pytest.fixture
def now(clock):
    clock.dt = NOW
    return NOW


async def current(session, **kw):
    t, ps = await make_tournament(session, starts_at=kw.pop("starts_at", START), **kw)
    session.add(LeagueState(league="pga", season=t.season, season_type=2, week=t.week))
    await session.commit()
    return t, ps


def save_vars(t, ps, winner=0, score=-14):
    return {"t": str(t.id), "p": [str(p.id) for p in ps], "w": str(ps[winner].id), "s": score}


async def friends(session, a, b):
    session.add(Friendship(requester_id=uuid.UUID(a), addressee_id=uuid.UUID(b), status="accepted", accepted_at=NOW))
    await session.commit()


async def test_picks_page_query(client, session, now):
    a, _ = await make_user(client, "josh")
    _, r = await gql(client, PAGE_TOURNAMENT, headers=a)
    assert r["data"] == {"currentTournament": None, "friends": []}
    t, ps = await current(session)
    _, r = await gql(client, PAGE_TOURNAMENT, headers=a)
    ct = r["data"]["currentTournament"]
    assert (ct["id"], ct["name"], ct["season"], ct["week"], ct["status"]) == (
        str(t.id), "Sony Open in Hawaii", 2027, 3, "scheduled")
    assert (ct["locked"], ct["winningScore"], ct["winnerName"], ct["myPick"]) == (False, None, None, None)
    assert datetime.fromisoformat(ct["startsAt"]) == START
    assert ct["players"][0] == {"id": str(ps[0].id), "name": "Player 00", "score": None, "position": None,
                                "madeCut": False, "withdrawn": False}
    assert len(ct["players"]) == 8 and r["data"]["friends"] == []


async def test_save_and_delete_through_the_api(client, session, now):
    a, _ = await make_user(client, "josh")
    t, ps = await current(session)
    _, r = await gql(client, PAGE_SAVE, save_vars(t, ps[:6], winner=2), a)
    saved = r["data"]["saveGolfPick"]
    assert [p["id"] for p in saved["players"]] == [str(p.id) for p in ps[:6]]
    assert (saved["winnerId"], saved["winningScore"]) == (str(ps[2].id), -14)
    assert saved["points"] == {"cut": 0, "place": 0, "score": 0, "total": 0}
    _, r = await gql(client, PAGE_TOURNAMENT, headers=a)
    assert r["data"]["currentTournament"]["myPick"] == saved
    _, r = await gql(client, PAGE_DELETE, {"t": str(t.id)}, a)
    assert r["data"]["deleteGolfPick"] is True
    _, r = await gql(client, PAGE_TOURNAMENT, headers=a)
    assert r["data"]["currentTournament"]["myPick"] is None


async def test_a_winner_outside_the_six_is_invalid(client, session, now):
    a, _ = await make_user(client, "josh")
    t, ps = await current(session)
    v = {**save_vars(t, ps[:6]), "w": str(ps[7].id)}
    _, r = await gql(client, PAGE_SAVE, v, a)
    assert code(r) == "INVALID"


async def test_save_after_the_start_is_locked(client, session, clock, now):
    a, _ = await make_user(client, "josh")
    t, ps = await current(session)
    clock.dt = START
    _, r = await gql(client, PAGE_SAVE, save_vars(t, ps[:6]), a)
    assert code(r) == "LOCKED"
    _, r = await gql(client, PAGE_DELETE, {"t": str(t.id)}, a)
    assert code(r) == "LOCKED"
    _, r = await gql(client, PAGE_TOURNAMENT, headers=a)
    assert r["data"]["currentTournament"]["locked"] is True


async def test_bad_ids_are_invalid_not_a_crash(client, session, now):
    a, _ = await make_user(client, "josh")
    t, ps = await current(session)
    good = save_vars(t, ps[:6])
    for bad in ({"t": "nope"}, {"p": ["nope"] * 6}, {"w": "nope"}):
        _, r = await gql(client, PAGE_SAVE, {**good, **bad}, a)
        assert code(r) == "INVALID", bad
    _, r = await gql(client, PAGE_DELETE, {"t": "nope"}, a)
    assert code(r) == "INVALID"
    _, r = await gql(client, PAGE_GOLF_MATCHUP, {"f": "nope", "s": 2027, "w": 3}, a)
    assert code(r) == "FORBIDDEN"


async def test_golf_needs_login(client, session, now):
    t, ps = await current(session)
    for q, v in ((PAGE_TOURNAMENT, None), (PAGE_SAVE, save_vars(t, ps[:6])), (PAGE_DELETE, {"t": str(t.id)}),
                 (PAGE_GOLF_MATCHUP, {"f": str(uuid.uuid4()), "s": 2027, "w": 3}),
                 ("{ tournament(season: 2027, week: 3) { id } }", None)):
        _, r = await gql(client, q, v)
        assert code(r) == "UNAUTHENTICATED", q


async def test_tournament_by_week(client, session, now):
    a, _ = await make_user(client, "josh")
    await current(session)
    q = "query($s: Int!, $w: Int!) { tournament(season: $s, week: $w) { name week players { name } } }"
    _, r = await gql(client, q, {"s": 2027, "w": 3}, a)
    assert r["data"]["tournament"]["week"] == 3 and len(r["data"]["tournament"]["players"]) == 8
    _, r = await gql(client, q, {"s": 2027, "w": 9}, a)
    assert r["data"]["tournament"] is None


async def test_matchup_page_query(client, session, clock, now):
    a, aid = await make_user(client, "josh")
    b, bid = await make_user(client, "sam")
    await friends(session, aid, bid)
    t, ps = await current(session)
    await gql(client, PAGE_SAVE, save_vars(t, ps[:6]), a)
    await gql(client, PAGE_SAVE, save_vars(t, ps[2:8], score=-11), b)
    v = {"f": bid, "s": 2027, "w": 3}
    _, r = await gql(client, PAGE_GOLF_MATCHUP, v, a)
    m = r["data"]["golfMatchup"]
    assert m["theirs"] is None and m["tournament"]["myPick"]["winningScore"] == -14  # hidden until the start
    clock.dt = START
    _, r = await gql(client, PAGE_GOLF_MATCHUP, v, a)
    m = r["data"]["golfMatchup"]
    assert m["theirs"]["winningScore"] == -11 and [p["name"] for p in m["theirs"]["players"]][0] == "Player 02"
    assert m["tournament"]["name"] == "Sony Open in Hawaii" and m["tournament"]["winnerName"] is None
    _, r = await gql(client, PAGE_GOLF_MATCHUP, {**v, "w": 9}, a)
    assert r["data"]["golfMatchup"] is None


async def test_matchup_shows_the_winner_and_points_when_final(client, session, clock, now):
    a, aid = await make_user(client, "josh")
    _, bid = await make_user(client, "sam")
    await friends(session, aid, bid)
    t, ps = await current(session, starts_at=NOW - timedelta(days=4))
    await make_pick(session, uuid.UUID(aid), t, ps[:6], ps[0], -16)
    await results(session, t, winning_score=-16, cut=ps[:5], places={ps[0]: 1})
    _, r = await gql(client, PAGE_GOLF_MATCHUP, {"f": bid, "s": 2027, "w": 3}, a)
    m = r["data"]["golfMatchup"]
    assert (m["tournament"]["winnerName"], m["tournament"]["winningScore"]) == ("Player 00", -16)
    assert m["tournament"]["myPick"]["points"] == {"cut": 5, "place": 5, "score": 3, "total": 13}
    assert m["theirs"] is None  # sam never picked


async def test_matchup_with_a_non_friend_is_forbidden(client, session, now):
    a, _ = await make_user(client, "josh")
    _, bid = await make_user(client, "sam")
    await current(session)
    _, r = await gql(client, PAGE_GOLF_MATCHUP, {"f": bid, "s": 2027, "w": 3}, a)
    assert code(r) == "FORBIDDEN"
    _, r = await gql(client, PAGE_H2H, {"f": bid, "l": "PGA", "s": 2027}, a)
    assert code(r) == "FORBIDDEN"


async def golf_and_football(client, session):
    a, aid = await make_user(client, "josh")
    _, bid = await make_user(client, "sam")
    await friends(session, aid, bid)
    t, ps = await current(session, starts_at=NOW - timedelta(days=4))
    await make_pick(session, uuid.UUID(aid), t, ps[:6], ps[0], -16)
    await results(session, t, winning_score=-16, cut=ps[:5], places={ps[0]: 1})
    return a, bid


async def test_leaderboard_page_queries_work_for_pga(client, session, now):
    a, bid = await golf_and_football(client, session)
    _, r = await gql(client, PAGE_CURRENT_WEEK, {"l": "PGA"}, a)
    assert r["data"]["currentWeek"] == {"season": 2027, "seasonType": 2, "week": 3}
    _, r = await gql(client, PAGE_BOARD, {"l": "PGA", "s": 2027}, a)
    assert r["data"]["leaderboard"] == [{
        "userId": bid, "handle": "sam", "pointsFor": 13, "pointsAgainst": 0, "weeksWon": 1, "weeksLost": 0,
        "weeksTied": 0, "weeks": [{"seasonType": 2, "week": 3, "pointsFor": 13, "pointsAgainst": 0}],
    }]
    assert r["data"]["seasonStats"] == {"picked": 1, "winners": 1, "exact": 1}
    assert [(x["rank"], x["handle"], x["weeksWon"]) for x in r["data"]["standings"]] == [(1, "josh", 1), (2, "sam", 0)]


async def test_matchup_landing_and_head_to_head_for_pga(client, session, now):
    a, bid = await golf_and_football(client, session)
    _, r = await gql(client, PAGE_LANDING, {"l": "PGA"}, a)
    assert r["data"]["currentWeek"] == {"league": "PGA", "season": 2027, "seasonType": 2, "week": 3}
    assert r["data"]["friends"] == [{"id": bid, "handle": "sam"}]
    _, r = await gql(client, PAGE_H2H, {"f": bid, "l": "PGA", "s": 2027}, a)
    assert r["data"]["headToHead"] == {"pointsFor": 13, "pointsAgainst": 0, "weeksWon": 1, "weeksLost": 0, "weeksTied": 0}


async def test_football_board_is_unchanged_by_golf_picks(client, session, now):
    a, bid = await golf_and_football(client, session)
    _, r = await gql(client, PAGE_BOARD, {"l": "NFL", "s": 2027}, a)
    assert r["data"]["leaderboard"] == [{
        "userId": bid, "handle": "sam", "pointsFor": 0, "pointsAgainst": 0, "weeksWon": 0, "weeksLost": 0,
        "weeksTied": 0, "weeks": [],
    }]
    assert r["data"]["seasonStats"] == {"picked": 0, "winners": 0, "exact": 0}
    _, r = await gql(client, PAGE_H2H, {"f": bid, "l": "NFL", "s": 2027}, a)
    assert r["data"]["headToHead"]["pointsFor"] == 0
