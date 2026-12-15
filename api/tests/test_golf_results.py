from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event

from app import golf
from app.errors import Forbidden
from app.results import WeekLine
from golfkit import befriend, make_person, make_pick, make_tournament, results

NOW = datetime(2027, 1, 20, 12, 0, tzinfo=UTC)
PAST = NOW - timedelta(days=5)


@pytest.fixture
def now(clock):
    clock.dt = NOW
    return NOW


async def pair(session):
    me, sam = await make_person(session, "josh"), await make_person(session, "sam")
    await befriend(session, me, sam)
    return me, sam


async def played(session, me, sam, week=3, mine=13, theirs=4, starts_at=PAST):
    """A final tournament where I score `mine` and sam `theirs` (None: no pick). Points come from cut + place."""
    t, ps = await make_tournament(session, starts_at=starts_at, week=week, field=14)
    # players 0-5 are mine, 6-11 sam's; the guesses are both wrong, so points = made cuts (+5 if the winner won)
    for user, six, pts in ((me, ps[:6], mine), (sam, ps[6:12], theirs)):
        if pts is not None:
            await make_pick(session, user, t, six, six[0], 0)
    cut, places = [], {}
    for six, pts in ((ps[:6], mine), (ps[6:12], theirs)):
        pts = pts or 0
        if pts > 6:
            places[six[0]] = 1
            pts -= 5
        cut += six[:pts]
    await results(session, t, winning_score=-16, cut=cut, places=places)
    return t, ps


async def test_friends_pick_is_hidden_until_the_start(session, clock, now):
    me, sam = await pair(session)
    t, ps = await make_tournament(session, starts_at=NOW + timedelta(hours=1))
    await make_pick(session, me, t, ps[:6], ps[0], -14)
    await make_pick(session, sam, t, ps[2:8], ps[2], -12)
    clock.dt = t.starts_at - timedelta(seconds=1)
    m = await golf.matchup(session, clock, me, sam, 2027, 3)
    assert m.theirs is None and m.mine.winning_score == -14 and m.winner_name is None
    clock.dt = t.starts_at
    m = await golf.matchup(session, clock, me, sam, 2027, 3)
    assert (m.theirs.winning_score, [p.id for p in m.theirs.players]) == (-12, [p.id for p in ps[2:8]])


async def test_matchup_shows_both_scores_and_the_winner_once_final(session, clock, now):
    me, sam = await pair(session)
    await played(session, me, sam, mine=11, theirs=4)
    m = await golf.matchup(session, clock, me, sam, 2027, 3)
    assert (m.mine.points.total, m.theirs.points.total, m.winner_name) == (11, 4, "Player 00")
    assert m.tournament.winning_score == -16


async def test_matchup_needs_friendship(session, clock, now):
    me, stranger = await make_person(session, "josh"), await make_person(session, "sam")
    await played(session, me, stranger)
    with pytest.raises(Forbidden):
        await golf.matchup(session, clock, me, stranger, 2027, 3)
    with pytest.raises(Forbidden):
        await golf.head_to_head(session, clock, me, stranger, "pga", 2027)


async def test_matchup_for_a_week_without_a_tournament_is_none(session, clock, now):
    me, sam = await pair(session)
    assert await golf.matchup(session, clock, me, sam, 2027, 9) is None


async def test_more_points_wins_the_tournament(session, clock, now):
    me, sam = await pair(session)
    await played(session, me, sam, mine=11, theirs=4)
    h = await golf.head_to_head(session, clock, me, sam, "pga", 2027)
    assert (h.points_for, h.points_against, h.weeks_won, h.weeks_lost, h.weeks_tied) == (11, 4, 1, 0, 0)
    assert h.weeks == [WeekLine(2, 3, 11, 4)]
    theirs = await golf.head_to_head(session, clock, sam, me, "pga", 2027)
    assert (theirs.weeks_won, theirs.weeks_lost, theirs.points_for) == (0, 1, 4)


async def test_equal_points_is_a_tie(session, clock, now):
    me, sam = await pair(session)
    await played(session, me, sam, mine=3, theirs=3)
    h = await golf.head_to_head(session, clock, me, sam, "pga", 2027)
    assert (h.weeks_won, h.weeks_lost, h.weeks_tied) == (0, 0, 1)


async def test_tournament_nobody_picked_is_not_counted(session, clock, now):
    me, sam = await pair(session)
    await played(session, me, sam, mine=None, theirs=None)
    h = await golf.head_to_head(session, clock, me, sam, "pga", 2027)
    assert (h.weeks, h.weeks_tied) == ([], 0)


async def test_only_one_of_us_picked_still_counts(session, clock, now):
    me, sam = await pair(session)
    await played(session, me, sam, mine=6, theirs=None)
    h = await golf.head_to_head(session, clock, me, sam, "pga", 2027)
    assert (h.weeks_won, h.weeks) == (1, [WeekLine(2, 3, 6, 0)])


async def test_unstarted_tournament_is_not_in_the_record(session, clock, now):
    me, sam = await pair(session)
    t, ps = await make_tournament(session, starts_at=NOW + timedelta(hours=1))
    await make_pick(session, me, t, ps[:6], ps[0], -14)
    await make_pick(session, sam, t, ps[:6], ps[0], -14)
    h = await golf.head_to_head(session, clock, me, sam, "pga", 2027)
    assert h.weeks == [] and h.weeks_tied == 0


async def test_cut_points_count_while_in_progress(session, clock, now):
    me, sam = await pair(session)
    t, ps = await make_tournament(session, starts_at=PAST, field=14)
    await make_pick(session, me, t, ps[:6], ps[0], -16)
    await results(session, t, status="in_progress", cut=ps[:4], places={ps[0]: 1}, winning_score=-16)
    h = await golf.head_to_head(session, clock, me, sam, "pga", 2027)
    assert (h.points_for, h.points_against) == (4, 0)  # nothing for place or score until it is final


async def test_record_covers_the_season_and_only_that_season(session, clock, now):
    me, sam = await pair(session)  # friends as of NOW; both tournaments were before that
    await played(session, me, sam, week=2, mine=2, theirs=5, starts_at=PAST - timedelta(days=7))
    await played(session, me, sam, week=3, mine=11, theirs=4)
    t, ps = await make_tournament(session, starts_at=PAST - timedelta(days=365), season=2026, week=3, field=14)
    await make_pick(session, me, t, ps[:6], ps[0], 0)
    h = await golf.head_to_head(session, clock, me, sam, "pga", 2027)
    assert (h.weeks_won, h.weeks_lost) == (1, 1)
    assert h.weeks == [WeekLine(2, 2, 2, 5), WeekLine(2, 3, 11, 4)]


async def test_leaderboard_has_a_row_per_friend_in_football_order(session, clock, now):
    me, sam = await pair(session)
    amy, zed = await make_person(session, "amy"), await make_person(session, "zed")
    await befriend(session, me, amy)
    await befriend(session, zed, me)
    t, ps = await played(session, me, sam, mine=4, theirs=2)  # I beat sam
    await make_pick(session, amy, t, ps[6:12], ps[6], 0)  # amy: sam's six, 2 points -> I beat amy too, same margin
    await make_pick(session, zed, t, ps[:6], ps[0], -16)  # zed: my six plus the exact score -> zed beats me
    rows = await golf.leaderboard(session, clock, me, "pga", 2027)
    assert [(r.handle, r.weeks_won, r.weeks_lost, r.points_for, r.points_against) for r in rows] == [
        ("amy", 1, 0, 4, 2), ("sam", 1, 0, 4, 2), ("zed", 0, 1, 4, 7),
    ]
    assert rows[0].user_id == amy and rows[0].weeks == [WeekLine(2, 3, 4, 2)]


async def test_standings_rank_me_and_my_friends(session, clock, now):
    me, sam = await pair(session)
    zed = await make_person(session, "zed")
    await befriend(session, zed, me)
    t, ps = await played(session, me, sam, mine=4, theirs=2)
    await make_pick(session, zed, t, ps[:6], ps[0], -16)  # my six plus the exact score: 7
    rows = await golf.standings(session, clock, me, "pga", 2027)
    assert [(r.rank, r.handle, r.weeks_won, r.weeks_lost, r.points_for, r.points_against) for r in rows] == [
        (1, "zed", 2, 0, 14, 6), (2, "josh", 1, 1, 8, 9), (3, "sam", 0, 2, 4, 11)]


async def test_leaderboard_query_count_does_not_grow_with_friends(session, clock, now):
    me, sam = await pair(session)
    t, ps = await played(session, me, sam)
    for h in ("maria", "bob", "zed", "amy"):
        f = await make_person(session, h)
        await befriend(session, me, f)
        await make_pick(session, f, t, ps[:6], ps[0], 0)
    statements: list[str] = []
    event.listen(session.bind.sync_engine, "before_cursor_execute", lambda *a: statements.append(a[2]))
    rows = await golf.leaderboard(session, clock, me, "pga", 2027)
    # friends, the season's tournaments, everyone's picks: never one round trip per friend
    assert len(rows) == 5 and len(statements) == 3, statements


async def test_season_stats(session, clock, now):
    me, sam = await pair(session)
    await played(session, me, sam, week=2, mine=11, theirs=None, starts_at=PAST - timedelta(days=7))  # my winner won
    t, ps = await make_tournament(session, starts_at=PAST, week=3)
    await make_pick(session, me, t, ps[:6], ps[0], -16)
    await results(session, t, winning_score=-16, places={ps[1]: 1})  # exact score, wrong winner
    live, lp = await make_tournament(session, starts_at=PAST, week=4, status="in_progress")
    await make_pick(session, me, live, lp[:6], lp[0], -10)  # not final: not counted
    s = await golf.season_stats(session, me, "pga", 2027)
    assert (s.picked, s.winners, s.exact) == (2, 1, 1)
    assert vars(await golf.season_stats(session, sam, "pga", 2027)) == {"picked": 0, "winners": 0, "exact": 0}


@pytest.mark.parametrize("status", ["canceled", "postponed"])
async def test_a_called_off_tournament_is_not_in_the_record(session, clock, now, status):
    me, sam = await pair(session)
    t, ps = await make_tournament(session, starts_at=PAST, status=status)
    await make_pick(session, me, t, ps[:6], ps[0], -14)
    h = await golf.head_to_head(session, clock, me, sam, "pga", 2027)
    assert (h.weeks, h.weeks_tied) == ([], 0)
