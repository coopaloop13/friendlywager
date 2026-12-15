"""Rows for golf tests, inserted directly (no lock checks). Everything is committed and detached, as mkgame does."""
import uuid
from datetime import UTC, datetime

from app.models import Friendship, GolfPick, GolfPickPlayer, Tournament, TournamentPlayer, User


async def make_tournament(
    session, *, starts_at: datetime, status="scheduled", season=2027, week=3, field=8, winning_score=None,
    name="Sony Open in Hawaii",
) -> tuple[Tournament, list[TournamentPlayer]]:
    t = Tournament(external_id=f"e{season}{week}", season=season, week=week, name=name, starts_at=starts_at,
                   status=status, winning_score=winning_score)
    session.add(t)
    await session.flush()
    players = [TournamentPlayer(tournament_id=t.id, external_id=str(i), name=f"Player {i:02}") for i in range(field)]
    session.add_all(players)
    await session.commit()
    session.expunge_all()
    return t, players


async def make_pick(session, user_id: uuid.UUID, t: Tournament, players, winner, score: int) -> None:
    session.add(GolfPick(user_id=user_id, tournament_id=t.id, winner_player_id=winner.id, winning_score=score))
    await session.flush()
    session.add_all(
        GolfPickPlayer(user_id=user_id, tournament_id=t.id, slot=i + 1, player_id=p.id) for i, p in enumerate(players)
    )
    await session.commit()
    session.expunge_all()


async def results(session, t: Tournament, *, status="final", winning_score=None, cut=(), places=None) -> None:
    """Set a tournament's outcome: `cut` players made the weekend, `places` maps player -> finishing place."""
    row = await session.get(Tournament, t.id)
    row.status, row.winning_score = status, winning_score
    for p in cut:
        (await session.get(TournamentPlayer, p.id)).made_cut = True
    for p, place in (places or {}).items():
        (await session.get(TournamentPlayer, p.id)).position = place
    await session.commit()
    session.expunge_all()


async def make_person(session, handle: str) -> uuid.UUID:
    u = User(email=f"{handle}@x.com", handle=handle)
    session.add(u)
    await session.commit()
    session.expunge_all()
    return u.id


async def befriend(session, a: uuid.UUID, b: uuid.UUID) -> None:
    session.add(Friendship(requester_id=a, addressee_id=b, status="accepted", accepted_at=datetime.now(UTC)))
    await session.commit()
