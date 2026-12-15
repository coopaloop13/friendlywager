import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app import golf
from app.errors import Invalid, Locked, NotFound
from app.models import GolfPick, GolfPickPlayer, Tournament, TournamentPlayer
from golfkit import make_person, make_pick, make_tournament, results

NOW = datetime(2027, 1, 13, 12, 0, tzinfo=UTC)
START = NOW + timedelta(days=1)


@pytest.fixture
def now(clock):
    clock.dt = NOW
    return NOW


async def ready(session, **kw):
    me = await make_person(session, "josh")
    t, ps = await make_tournament(session, starts_at=START, **kw)
    return me, t, ps


def ids(players):
    return [p.id for p in players]


async def save(session, clock, me, t, players, winner=None, score=-14):
    v = await golf.save_pick(session, clock, me, t.id, ids(players), (winner or players[0]).id, score)
    await session.commit()
    return v


async def test_save_then_read_back(session, clock, now):
    me, t, ps = await ready(session)
    six = [ps[5], ps[0], ps[3], ps[1], ps[2], ps[7]]
    saved = await save(session, clock, me, t, six, winner=ps[3])
    v = await golf.view(session, clock, me, t)
    for pick in (saved, v.my_pick):
        assert (ids(pick.players), pick.winner_id, pick.winning_score) == (ids(six), ps[3].id, -14)
    assert [p.name for p in v.players] == [f"Player {i:02}" for i in range(8)]  # whole field, by name
    assert v.tournament.id == t.id


async def test_saving_again_replaces_the_whole_pick(session, clock, now):
    me, t, ps = await ready(session)
    await save(session, clock, me, t, ps[:6])
    await save(session, clock, me, t, ps[2:8], winner=ps[7], score=-9)
    v = await golf.view(session, clock, me, t)
    assert (ids(v.my_pick.players), v.my_pick.winner_id, v.my_pick.winning_score) == (ids(ps[2:8]), ps[7].id, -9)
    assert await session.scalar(select(func.count()).select_from(GolfPickPlayer)) == 6
    assert await session.scalar(select(func.count()).select_from(GolfPick)) == 1


async def test_needs_exactly_six_different_players(session, clock, now):
    me, t, ps = await ready(session)
    for bad in (ps[:5], ps[:7], ps[:5] + [ps[0]], []):
        with pytest.raises(Invalid):
            await save(session, clock, me, t, bad, winner=ps[0])
    assert await golf.pick_of(session, me, t) is None


async def test_winner_must_be_one_of_the_six(session, clock, now):
    me, t, ps = await ready(session)
    with pytest.raises(Invalid):
        await save(session, clock, me, t, ps[:6], winner=ps[6])


async def test_score_must_be_between_minus_60_and_40(session, clock, now):
    me, t, ps = await ready(session)
    for bad in (-61, 41):
        with pytest.raises(Invalid):
            await save(session, clock, me, t, ps[:6], score=bad)
    for ok in (-60, 40):
        assert (await save(session, clock, me, t, ps[:6], score=ok)).winning_score == ok


async def test_player_from_another_tournament_is_refused(session, clock, now):
    me, t, ps = await ready(session)
    _, others = await make_tournament(session, starts_at=START, week=4)
    with pytest.raises(Invalid):
        await save(session, clock, me, t, ps[:5] + [others[0]])
    with pytest.raises(Invalid):
        await golf.save_pick(session, clock, me, t.id, ids(ps[:5]) + [uuid.uuid4()], ps[0].id, -14)


async def test_withdrawn_player_is_refused(session, clock, now):
    me, t, ps = await ready(session)
    await session.execute(update(TournamentPlayer).where(TournamentPlayer.id == ps[1].id).values(withdrawn=True))
    await session.commit()
    with pytest.raises(Invalid, match="Player 01 has withdrawn"):
        await save(session, clock, me, t, ps[:6])


async def test_no_field_yet_is_refused(session, clock, now):
    me, t, _ = await ready(session, field=0)
    with pytest.raises(Invalid):
        await golf.save_pick(session, clock, me, t.id, [uuid.uuid4() for _ in range(6)], uuid.uuid4(), -14)
    assert (await golf.view(session, clock, me, t)).players == []


async def test_locked_at_the_start(session, clock, now):
    me, t, ps = await ready(session)
    await save(session, clock, me, t, ps[:6])
    clock.dt = START - timedelta(seconds=1)
    await save(session, clock, me, t, ps[:6], score=-10)  # the last second still counts
    clock.dt = START
    with pytest.raises(Locked):
        await save(session, clock, me, t, ps[2:8], winner=ps[2])
    with pytest.raises(Locked):
        await golf.delete_pick(session, clock, me, t.id)
    pick = await golf.pick_of(session, me, t)
    assert (ids(pick.players), pick.winning_score) == (ids(ps[:6]), -10)


async def test_locked_when_not_scheduled(session, clock, now):
    me, t, ps = await ready(session, status="in_progress")
    with pytest.raises(Locked):
        await save(session, clock, me, t, ps[:6])
    assert golf.is_locked(t, NOW) is True


async def test_delete_before_the_start(session, clock, now):
    me, t, ps = await ready(session)
    await save(session, clock, me, t, ps[:6])
    await golf.delete_pick(session, clock, me, t.id)
    await session.commit()
    assert (await golf.view(session, clock, me, t)).my_pick is None
    assert await session.scalar(select(func.count()).select_from(GolfPickPlayer)) == 0


async def test_unknown_tournament(session, clock, now):
    me = await make_person(session, "josh")
    with pytest.raises(NotFound):
        await golf.save_pick(session, clock, me, uuid.uuid4(), [uuid.uuid4()] * 6, uuid.uuid4(), -14)
    with pytest.raises(NotFound):
        await golf.delete_pick(session, clock, me, uuid.uuid4())


async def test_my_pick_is_mine_alone(session, clock, now):
    me, t, ps = await ready(session)
    other = await make_person(session, "maria")
    await save(session, clock, other, t, ps[:6])
    assert (await golf.view(session, clock, me, t)).my_pick is None


async def test_view_hides_withdrawn_players_unless_i_picked_them(session, clock, now):
    me, t, ps = await ready(session)
    await save(session, clock, me, t, ps[:6])
    await session.execute(
        update(TournamentPlayer).where(TournamentPlayer.id.in_([ps[0].id, ps[7].id])).values(withdrawn=True)
    )
    await session.commit()
    v = await golf.view(session, clock, me, t)
    assert ps[0].id in ids(v.players) and ps[7].id not in ids(v.players)
    assert v.my_pick.players[0].withdrawn is True


async def test_view_scores_my_pick(session, clock, now):
    me, t, ps = await ready(session)
    await make_pick(session, me, t, ps[:6], ps[1], -16)
    await results(session, t, winning_score=-16, cut=ps[:4], places={ps[0]: 1, ps[1]: 2})
    t = await session.get(Tournament, t.id)
    p = (await golf.view(session, clock, me, t)).my_pick.points
    assert (p.cut, p.place, p.score, p.total) == (4, 2, 3, 9)


async def test_current_tournament_follows_the_league_state(session, clock, now):
    from app.models import LeagueState

    assert await golf.current_tournament(session) is None
    t, _ = await make_tournament(session, starts_at=START, season=2027, week=3)
    await make_tournament(session, starts_at=START + timedelta(days=7), season=2027, week=4)
    session.add(LeagueState(league="pga", season=2027, season_type=2, week=3))
    await session.commit()
    assert (await golf.current_tournament(session)).id == t.id
    assert (await golf.tournament_at(session, 2027, 4)).week == 4
    assert await golf.tournament_at(session, 2027, 9) is None
