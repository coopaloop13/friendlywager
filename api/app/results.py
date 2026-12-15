# ponytail: computed on read; cache per-week results if leaderboard queries get slow
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import friends
from app.clock import Clock
from app.errors import Forbidden
from app.models import Game, Pick, User
from app.scoring import Score, closeness, game_points, picked_winner, week_result
from app.sync.espn import WeekKey


@dataclass
class MatchupGame:
    game: Game
    mine: Score | None
    theirs: Score | None
    my_points: int
    their_points: int


@dataclass
class Matchup:
    games: list[MatchupGame]
    my_points: int
    their_points: int


@dataclass(frozen=True)
class WeekLine:
    season_type: int
    week: int
    points_for: int
    points_against: int


@dataclass
class HeadToHead:
    points_for: int
    points_against: int
    weeks_won: int
    weeks_lost: int
    weeks_tied: int
    weeks: list[WeekLine]


@dataclass
class LeaderboardRow(HeadToHead):
    user_id: uuid.UUID
    handle: str


@dataclass
class Standing:
    rank: int
    user_id: uuid.UUID
    handle: str
    points_for: int
    points_against: int
    weeks_won: int
    weeks_lost: int
    weeks_tied: int


Record = Callable[[uuid.UUID, uuid.UUID], HeadToHead]  # the first player's season against the second


def _score(p: Pick | None) -> Score | None:
    return Score(p.pred_home, p.pred_away) if p else None


def _actual(g: Game) -> Score | None:
    """The final score, or None when the game doesn't score yet."""
    if g.status != "final" or g.home_score is None or g.away_score is None:
        return None
    return Score(g.home_score, g.away_score)


def _points(g: Game, mine: Score | None, theirs: Score | None) -> tuple[int, int]:
    actual = _actual(g)
    return game_points(actual, mine, theirs) if actual else (0, 0)


async def _require_friend(session: AsyncSession, me: uuid.UUID, friend_id: uuid.UUID) -> None:
    if not await friends.are_friends(session, me, friend_id):
        raise Forbidden("Not friends")


async def _pair_rows(session: AsyncSession, me: uuid.UUID, them: uuid.UUID, *where):
    """Every matching game with both players' picks, in one query."""
    pa, pb = aliased(Pick), aliased(Pick)
    q = (
        select(Game, pa, pb)
        .outerjoin(pa, (pa.game_id == Game.id) & (pa.user_id == me))
        .outerjoin(pb, (pb.game_id == Game.id) & (pb.user_id == them))
        .where(*where)
        .order_by(Game.kickoff_at, Game.id)
    )
    return (await session.execute(q)).all()


async def matchup(
    session: AsyncSession, clock: Clock, me: uuid.UUID, friend_id: uuid.UUID, key: WeekKey
) -> Matchup:
    await _require_friend(session, me, friend_id)
    rows = await _pair_rows(
        session, me, friend_id,
        Game.league == key.league, Game.season == key.season,
        Game.season_type == key.season_type, Game.week == key.week,
    )
    now = clock.now()
    games = []
    for g, pa, pb in rows:
        visible = now >= g.kickoff_at  # a friend's pick, or its existence, never shows before kickoff
        mine, theirs = _score(pa), (_score(pb) if visible else None)
        games.append(MatchupGame(g, mine, theirs, *(_points(g, mine, theirs) if visible else (0, 0))))
    return Matchup(games, sum(mg.my_points for mg in games), sum(mg.their_points for mg in games))


async def head_to_head(
    session: AsyncSession, clock: Clock, me: uuid.UUID, friend_id: uuid.UUID, league: str, season: int
) -> HeadToHead:
    await _require_friend(session, me, friend_id)
    rows = await _pair_rows(session, me, friend_id, Game.league == league, Game.season == season)
    return _tally(rows, clock.now())


def _tally(rows, now: datetime) -> HeadToHead:
    """Season record from (game, my pick, their pick) rows."""
    # only weeks where someone picked a game that has kicked off; earlier picks must not leak
    weeks: dict[tuple[int, int], list[int]] = {}
    pts_for = pts_against = 0
    for g, pa, pb in rows:
        wk = (g.season_type, g.week)
        if (pa or pb) and now >= g.kickoff_at:
            weeks.setdefault(wk, [0, 0])
        mine, theirs = _points(g, _score(pa), _score(pb))
        pts_for += mine
        pts_against += theirs
        if wk in weeks:
            weeks[wk][0] += mine
            weeks[wk][1] += theirs
    outcomes = [week_result(a, b) for a, b in weeks.values()]
    return HeadToHead(pts_for, pts_against, outcomes.count("a"), outcomes.count("b"), outcomes.count("tie"),
                      [WeekLine(st, wk, a, b) for (st, wk), (a, b) in sorted(weeks.items())])


async def _records(session: AsyncSession, clock: Clock, users: list[uuid.UUID], league: str, season: int) -> Record:
    """Any two of these users' season record. Two queries however many users."""
    games = list(await session.scalars(
        select(Game).where(Game.league == league, Game.season == season).order_by(Game.kickoff_at, Game.id)
    ))
    picks = {(p.user_id, p.game_id): p for p in await session.scalars(
        select(Pick).join(Game, Pick.game_id == Game.id)
        .where(Pick.user_id.in_(users), Game.league == league, Game.season == season)
    )}
    now = clock.now()
    return lambda a, b: _tally([(g, picks.get((a, g.id)), picks.get((b, g.id))) for g in games], now)


def _order(r: LeaderboardRow | Standing) -> tuple[int, int]:
    return -r.weeks_won, r.points_against - r.points_for


def friend_rows(me: uuid.UUID, people: list[User], record: Record) -> list[LeaderboardRow]:
    rows = [LeaderboardRow(**vars(record(me, u.id)), user_id=u.id, handle=u.handle) for u in people]
    return sorted(rows, key=lambda r: (*_order(r), r.handle))


def rank(people: list[User], record: Record) -> list[Standing]:
    """Each person's record summed against everyone else here; level people share a rank."""
    # ponytail: every pair is tallied, so it grows with friends squared; cache if friend lists get long
    rows = []
    for u in people:
        hs = [record(u.id, v.id) for v in people if v.id != u.id]
        rows.append(Standing(0, u.id, u.handle, *(
            sum(getattr(h, f) for h in hs)
            for f in ("points_for", "points_against", "weeks_won", "weeks_lost", "weeks_tied")
        )))
    rows.sort(key=lambda r: (*_order(r), r.handle))
    for i, r in enumerate(rows):
        r.rank = rows[i - 1].rank if i and _order(rows[i - 1]) == _order(r) else i + 1
    return rows


async def group(session: AsyncSession, me: uuid.UUID) -> list[User]:
    """Me and my friends."""
    return [await session.get_one(User, me), *await friends.list_friends(session, me)]


async def leaderboard(
    session: AsyncSession, clock: Clock, me: uuid.UUID, league: str, season: int
) -> list[LeaderboardRow]:
    """My head-to-head record against each friend this season."""
    people = await friends.list_friends(session, me)
    return friend_rows(me, people, await _records(session, clock, [me, *(u.id for u in people)], league, season))


async def standings(session: AsyncSession, clock: Clock, me: uuid.UUID, league: str, season: int) -> list[Standing]:
    """Me and my friends, ranked."""
    people = await group(session, me)
    return rank(people, await _records(session, clock, [u.id for u in people], league, season))


@dataclass(frozen=True)
class SeasonStats:
    picked: int
    winners: int
    exact: int


async def season_stats(session: AsyncSession, me: uuid.UUID, league: str, season: int) -> SeasonStats:
    """My own pick accuracy over final games; a final game has always kicked off, so no Clock."""
    rows = (await session.execute(
        select(Game, Pick).join(Pick, (Pick.game_id == Game.id) & (Pick.user_id == me))
        .where(Game.league == league, Game.season == season, Game.status == "final")
    )).all()
    scored = [(_score(p), a) for g, p in rows if (a := _actual(g))]
    return SeasonStats(
        picked=len(scored),
        winners=sum(picked_winner(s, a) for s, a in scored),
        exact=sum(closeness(s, a) == 0 for s, a in scored),
    )
