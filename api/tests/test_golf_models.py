from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models import GolfPick, GolfPickPlayer, LeagueState, Tournament, TournamentPlayer, User


def mkuser(handle: str) -> User:
    return User(email=f"{handle}@x.com", handle=handle, password_hash="h")


def mktournament(ext: str = "1", week: int = 3) -> Tournament:
    return Tournament(
        external_id=ext, season=2027, week=week, name="Sony Open", starts_at=datetime.now(UTC), status="scheduled"
    )


async def setup(session, field: int = 7):
    u, t = mkuser("alice"), mktournament()
    session.add_all([u, t])
    await session.flush()
    players = [TournamentPlayer(tournament_id=t.id, external_id=str(i), name=f"P{i}") for i in range(field)]
    session.add_all(players)
    await session.flush()
    return u, t, players


def pick(u, t, winner, score=-14):
    return GolfPick(user_id=u.id, tournament_id=t.id, winner_player_id=winner.id, winning_score=score)


def slot(u, t, n, p):
    return GolfPickPlayer(user_id=u.id, tournament_id=t.id, slot=n, player_id=p.id)


async def test_one_tournament_per_week(session):
    session.add(mktournament("1"))
    await session.flush()
    session.add(mktournament("2"))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_a_seventh_slot_is_refused(session):
    u, t, ps = await setup(session)
    session.add(pick(u, t, ps[0]))
    await session.flush()
    session.add(slot(u, t, 7, ps[6]))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_same_player_twice_is_refused(session):
    u, t, ps = await setup(session)
    session.add(pick(u, t, ps[0]))
    await session.flush()
    session.add_all([slot(u, t, 1, ps[0]), slot(u, t, 2, ps[0])])
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_player_from_another_tournament_is_refused(session):
    u, t, ps = await setup(session)
    other = mktournament("2", week=4)
    session.add(other)
    await session.flush()
    stranger = TournamentPlayer(tournament_id=other.id, external_id="x", name="X")
    session.add_all([stranger, pick(u, t, ps[0])])
    await session.flush()
    session.add(slot(u, t, 1, stranger))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_winner_must_be_one_of_the_picked(session):
    u, t, ps = await setup(session)
    session.add(pick(u, t, ps[6]))
    await session.flush()
    session.add_all([slot(u, t, i + 1, ps[i]) for i in range(6)])
    await session.flush()  # deferred: only refused when the transaction ends
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_a_complete_pick_commits(session):
    u, t, ps = await setup(session)
    session.add(pick(u, t, ps[0]))
    await session.flush()
    session.add_all([slot(u, t, i + 1, ps[i]) for i in range(6)])
    await session.commit()
    assert await session.scalar(select(func.count()).select_from(GolfPickPlayer)) == 6


@pytest.mark.parametrize("score", [41, -61])
async def test_winning_score_out_of_range_is_refused(session, score):
    u, t, ps = await setup(session)
    session.add(pick(u, t, ps[0], score))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_deleting_a_user_removes_their_golf_picks(session):
    u, t, ps = await setup(session)
    session.add(pick(u, t, ps[0]))
    await session.flush()
    session.add_all([slot(u, t, i + 1, ps[i]) for i in range(6)])
    await session.commit()
    await session.delete(u)
    await session.commit()
    assert await session.scalar(select(func.count()).select_from(GolfPick)) == 0
    assert await session.scalar(select(func.count()).select_from(GolfPickPlayer)) == 0


async def test_league_state_accepts_pga(session):
    session.add(LeagueState(league="pga", season=2027, season_type=2, week=2))
    await session.commit()
