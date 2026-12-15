"""PGA picks: six players to make the weekend, one of them to win, and the winning score.

Points are computed on read (app.golf_scoring), like football's.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import friends
from app.clock import Clock
from app.errors import Forbidden, Invalid, Locked, NotFound
from app.golf_scoring import PLACE, GolfPoints, golf_points
from app.models import GolfPick, GolfPickPlayer, LeagueState, Tournament, TournamentPlayer
from app.results import HeadToHead, LeaderboardRow, Record, SeasonStats, Standing, WeekLine, friend_rows, group, rank
from app.scoring import week_result

SIX = 6
CALLED_OFF = ("canceled", "postponed")  # never played: no week in anyone's record
SCORE_RANGE = (-60, 40)  # same as ck_golf_picks_score


@dataclass
class PickView:
    players: list[TournamentPlayer]  # the six, in the order they were picked
    winner_id: uuid.UUID
    winning_score: int
    points: GolfPoints


@dataclass
class TournamentView:
    players: list[TournamentPlayer]  # the field by name; withdrawn players only if I picked them
    my_pick: PickView | None


def is_locked(t: Tournament, now: datetime) -> bool:
    return now >= t.starts_at or t.status != "scheduled"


async def _open(session: AsyncSession, clock: Clock, tournament_id: uuid.UUID) -> Tournament:
    t = await session.get(Tournament, tournament_id)
    if t is None:
        raise NotFound("No such tournament")
    if is_locked(t, clock.now()):
        raise Locked("Picks are locked for this tournament")
    return t


async def picks_for(
    session: AsyncSession, tournaments: list[Tournament], user_ids: list[uuid.UUID]
) -> dict[tuple[uuid.UUID, uuid.UUID], PickView]:
    """Every pick these users made on these tournaments, scored, keyed (user, tournament). One query."""
    by_id = {t.id: t for t in tournaments}
    rows = await session.execute(
        select(GolfPick, TournamentPlayer)
        .join(GolfPickPlayer, and_(GolfPickPlayer.user_id == GolfPick.user_id,
                                   GolfPickPlayer.tournament_id == GolfPick.tournament_id))
        .join(TournamentPlayer, TournamentPlayer.id == GolfPickPlayer.player_id)
        .where(GolfPick.tournament_id.in_(list(by_id)), GolfPick.user_id.in_(user_ids))
        .order_by(GolfPickPlayer.slot)
        .execution_options(populate_existing=True)
    )
    found: dict[tuple[uuid.UUID, uuid.UUID], tuple[GolfPick, list[TournamentPlayer]]] = {}
    for pick, player in rows.all():
        found.setdefault((pick.user_id, pick.tournament_id), (pick, []))[1].append(player)
    out = {}
    for key, (pick, players) in found.items():
        t = by_id[pick.tournament_id]
        winner = next(p for p in players if p.id == pick.winner_player_id)
        points = golf_points(
            [p.made_cut for p in players], winner.position, pick.winning_score, t.winning_score, t.status == "final"
        )
        out[key] = PickView(players, pick.winner_player_id, pick.winning_score, points)
    return out


async def pick_of(session: AsyncSession, user_id: uuid.UUID, t: Tournament) -> PickView | None:
    return (await picks_for(session, [t], [user_id])).get((user_id, t.id))


async def save_pick(
    session: AsyncSession, clock: Clock, user_id: uuid.UUID, tournament_id: uuid.UUID,
    player_ids: list[uuid.UUID], winner_id: uuid.UUID, winning_score: int,
) -> PickView:
    """Create or replace the whole pick. The caller commits: the winner-is-one-of-the-six check runs then."""
    t = await _open(session, clock, tournament_id)
    if len(player_ids) != SIX or len(set(player_ids)) != SIX:
        raise Invalid("Pick six different players")
    if winner_id not in player_ids:
        raise Invalid("Your winner must be one of your six")
    if not SCORE_RANGE[0] <= winning_score <= SCORE_RANGE[1]:
        raise Invalid("Winning score must be between -60 and +40")
    field = {
        p.id: p for p in await session.scalars(
            select(TournamentPlayer).where(TournamentPlayer.tournament_id == t.id, TournamentPlayer.id.in_(player_ids))
        )
    }
    if len(field) != SIX:
        raise Invalid("Those players aren't all in this tournament")
    if gone := next((p for p in field.values() if p.withdrawn), None):
        raise Invalid(f"{gone.name} has withdrawn. Swap them out.")
    stmt = insert(GolfPick).values(
        user_id=user_id, tournament_id=t.id, winner_player_id=winner_id, winning_score=winning_score
    )
    await session.execute(stmt.on_conflict_do_update(
        index_elements=["user_id", "tournament_id"],
        set_={"winner_player_id": winner_id, "winning_score": winning_score, "updated_at": clock.now()},
    ))
    await session.execute(
        delete(GolfPickPlayer).where(GolfPickPlayer.user_id == user_id, GolfPickPlayer.tournament_id == t.id)
    )
    await session.execute(insert(GolfPickPlayer).values([
        {"user_id": user_id, "tournament_id": t.id, "slot": i + 1, "player_id": pid}
        for i, pid in enumerate(player_ids)
    ]))
    return await pick_of(session, user_id, t)


async def delete_pick(session: AsyncSession, clock: Clock, user_id: uuid.UUID, tournament_id: uuid.UUID) -> None:
    t = await _open(session, clock, tournament_id)
    await session.execute(delete(GolfPick).where(GolfPick.user_id == user_id, GolfPick.tournament_id == t.id))


async def tournament_at(session: AsyncSession, season: int, week: int) -> Tournament | None:
    return await session.scalar(select(Tournament).where(Tournament.season == season, Tournament.week == week))


async def current_tournament(session: AsyncSession) -> Tournament | None:
    s = await session.get(LeagueState, "pga")
    return await tournament_at(session, s.season, s.week) if s else None


async def view(session: AsyncSession, user_id: uuid.UUID, t: Tournament) -> TournamentView:
    mine = await pick_of(session, user_id, t)
    picked = {p.id for p in mine.players} if mine else set()
    field = await session.scalars(
        select(TournamentPlayer).where(TournamentPlayer.tournament_id == t.id)
        .order_by(TournamentPlayer.name, TournamentPlayer.id)
    )
    return TournamentView([p for p in field if not p.withdrawn or p.id in picked], mine)


# --- against a friend: the same shapes football returns, one tournament counting as one week ---


@dataclass
class GolfMatchup:
    tournament: Tournament
    winner_name: str | None  # once final
    mine: PickView | None
    theirs: PickView | None  # None before the start, whatever is stored


async def _require_friend(session: AsyncSession, me: uuid.UUID, friend_id: uuid.UUID) -> None:
    if not await friends.are_friends(session, me, friend_id):
        raise Forbidden("Not friends")


async def matchup(
    session: AsyncSession, clock: Clock, me: uuid.UUID, friend_id: uuid.UUID, season: int, week: int
) -> GolfMatchup | None:
    """Both picks for one tournament; None when no tournament was played that week."""
    await _require_friend(session, me, friend_id)
    t = await tournament_at(session, season, week)
    if t is None:
        return None
    picks = await picks_for(session, [t], [me, friend_id])
    visible = clock.now() >= t.starts_at  # a friend's pick, or its existence, never shows before the start
    winner = None
    if t.status == "final":
        winner = await session.scalar(
            select(TournamentPlayer.name).where(TournamentPlayer.tournament_id == t.id, TournamentPlayer.position == 1)
        )
    return GolfMatchup(t, winner, picks.get((me, t.id)), picks.get((friend_id, t.id)) if visible else None)


async def _season(session: AsyncSession, season: int) -> list[Tournament]:
    return list(await session.scalars(
        select(Tournament).where(Tournament.season == season).order_by(Tournament.starts_at, Tournament.id)
    ))


def _record(tournaments: list[Tournament], picks: dict, me: uuid.UUID, them: uuid.UUID, now: datetime) -> HeadToHead:
    """Season record: a tournament counts once it has started and at least one of the two picked it."""
    weeks = []
    for t in tournaments:
        mine, theirs = picks.get((me, t.id)), picks.get((them, t.id))
        if now < t.starts_at or not (mine or theirs) or t.status in CALLED_OFF:
            continue
        weeks.append(WeekLine(2, t.week, mine.points.total if mine else 0, theirs.points.total if theirs else 0))
    outcomes = [week_result(w.points_for, w.points_against) for w in weeks]
    return HeadToHead(
        sum(w.points_for for w in weeks), sum(w.points_against for w in weeks),
        outcomes.count("a"), outcomes.count("b"), outcomes.count("tie"), weeks,
    )


async def head_to_head(
    session: AsyncSession, clock: Clock, me: uuid.UUID, friend_id: uuid.UUID, league: str, season: int
) -> HeadToHead:
    await _require_friend(session, me, friend_id)
    tournaments = await _season(session, season)
    picks = await picks_for(session, tournaments, [me, friend_id])
    return _record(tournaments, picks, me, friend_id, clock.now())


async def _records(session: AsyncSession, clock: Clock, users: list[uuid.UUID], season: int) -> Record:
    """Any two of these users' season record. Two queries however many users."""
    tournaments = await _season(session, season)
    picks = await picks_for(session, tournaments, users)
    now = clock.now()
    return lambda a, b: _record(tournaments, picks, a, b, now)


async def leaderboard(
    session: AsyncSession, clock: Clock, me: uuid.UUID, league: str, season: int
) -> list[LeaderboardRow]:
    """My head-to-head record against each friend this season."""
    people = await friends.list_friends(session, me)
    return friend_rows(me, people, await _records(session, clock, [me, *(u.id for u in people)], season))


async def standings(session: AsyncSession, clock: Clock, me: uuid.UUID, league: str, season: int) -> list[Standing]:
    """Me and my friends, ranked."""
    people = await group(session, me)
    return rank(people, await _records(session, clock, [u.id for u in people], season))


async def season_stats(session: AsyncSession, me: uuid.UUID, league: str, season: int) -> SeasonStats:
    """Over final tournaments I picked: how many, winners called, exact winning scores."""
    finals = [t for t in await _season(session, season) if t.status == "final"]
    picks = (await picks_for(session, finals, [me])).values()
    return SeasonStats(
        picked=len(picks),
        winners=sum(p.points.place == PLACE[1] for p in picks),
        exact=sum(p.points.score > 0 for p in picks),
    )
