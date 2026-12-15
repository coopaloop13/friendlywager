import asyncio
import enum
import inspect
import uuid
from datetime import datetime
from collections.abc import Callable
from dataclasses import dataclass, field

import strawberry
from fastapi import Depends, Request, Response
from graphql import GraphQLError
from sqlalchemy.ext.asyncio import AsyncSession
from strawberry.extensions import DisableIntrospection, MaskErrors, MaxAliasesLimiter, SchemaExtension
from strawberry.fastapi import BaseContext, GraphQLRouter
from strawberry.types import Info

from app import auth, friends, golf, picks, recent, reminders, results
from app.clock import Clock
from app.config import Settings
from app.db import get_session
from app.email import EmailSender, get_email_sender
from app.errors import DomainError, Forbidden, Invalid, NotFound, Unauthenticated
from app.models import Game as GameModel
from app.models import Pick as PickModel
from app.models import Tournament as TournamentModel
from app.models import User as UserModel
from app.sync.espn import WeekKey

COOKIE = "fw_session"
COOKIE_MAX_AGE = auth.SESSION_DAYS * 24 * 3600


@dataclass
class Context(BaseContext):
    session: AsyncSession
    clock: Clock
    settings: Settings
    user_id: uuid.UUID | None
    response: Response
    email: EmailSender
    open_espn: Callable  # () -> async context manager of a ScoreboardClient
    recent_cache: recent.Cache
    # sibling fields resolve concurrently, but one AsyncSession allows one operation at a time
    db_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def require_user(ctx: Context) -> uuid.UUID:
    if ctx.user_id is None:
        raise Unauthenticated("Log in required")
    return ctx.user_id


async def get_context(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
    email: EmailSender = Depends(get_email_sender),
) -> Context:
    settings: Settings = request.app.state.settings
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else request.cookies.get(COOKIE)
    user_id = auth.read_token(token, settings.session_secret) if token else None
    state = request.app.state
    return Context(session, state.clock, settings, user_id, response, email, state.open_espn, state.recent_cache)


class DomainErrors(SchemaExtension):
    """DomainError -> GraphQL error with extensions.code; always roll back leftovers after the operation."""

    async def resolve(self, _next, root, info, *args, **kwargs):
        try:
            result = _next(root, info, *args, **kwargs)
            if not inspect.isawaitable(result):
                return result
            async with info.context.db_lock:
                return await result
        except DomainError as e:
            raise GraphQLError(e.message, extensions={"code": e.code}) from e

    async def on_operation(self):
        yield
        # mutations commit themselves; this discards anything uncommitted (e.g. after an error)
        await self.execution_context.context.session.rollback()


@strawberry.type
class User:
    id: strawberry.ID
    handle: str


@strawberry.enum
class League(enum.Enum):
    NFL = "nfl"
    CFB = "cfb"
    PGA = "pga"


@strawberry.type
class PickView:
    home: int
    away: int


@strawberry.type
class GameView:
    id: strawberry.ID
    home_name: str
    home_abbr: str
    away_name: str
    away_abbr: str
    home_logo: str | None
    away_logo: str | None
    home_rank: int | None
    away_rank: int | None
    home_record: str | None
    away_record: str | None
    kickoff_at: datetime
    status: str
    home_score: int | None
    away_score: int | None
    spread: str | None
    locked: bool
    my_pick: PickView | None


@strawberry.type
class RecentGame:
    kickoff_at: datetime
    opponent_name: str
    opponent_abbr: str
    home: bool
    team_score: int
    opponent_score: int


@strawberry.type
class Week:
    league: League
    season: int
    season_type: int
    week: int
    games: list[GameView]


def _to_pick(p: PickModel | None) -> PickView | None:
    return PickView(home=p.pred_home, away=p.pred_away) if p else None


def _to_game(g: GameModel, p: PickModel | None, now: datetime) -> GameView:
    return GameView(
        id=strawberry.ID(str(g.id)), home_name=g.home_name, home_abbr=g.home_abbr,
        away_name=g.away_name, away_abbr=g.away_abbr, home_logo=g.home_logo, away_logo=g.away_logo,
        home_rank=g.home_rank, away_rank=g.away_rank, home_record=g.home_record, away_record=g.away_record,
        kickoff_at=g.kickoff_at, status=g.status, home_score=g.home_score, away_score=g.away_score,
        spread=g.spread_text, locked=picks.is_locked(g, now), my_pick=_to_pick(p),
    )


async def _week(ctx: Context, key: WeekKey) -> Week:
    rows = await picks.week_games(ctx.session, require_user(ctx), key)
    now = ctx.clock.now()
    return Week(
        league=League(key.league), season=key.season, season_type=key.season_type, week=key.week,
        games=[_to_game(g, p, now) for g, p in rows],
    )


def _uuid(value: strawberry.ID, error: DomainError) -> uuid.UUID:
    """A client-sent id; anything that is not a UUID is that caller's `error`."""
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise error from None


def _game_id(value: strawberry.ID) -> uuid.UUID:
    return _uuid(value, NotFound("No such game"))


@strawberry.type
class MatchupGame:
    game: GameView
    mine: PickView | None
    theirs: PickView | None
    my_points: int
    their_points: int


@strawberry.type
class Matchup:
    games: list[MatchupGame]
    my_points: int
    their_points: int


@strawberry.type
class WeekLine:
    season_type: int
    week: int
    points_for: int
    points_against: int


@strawberry.type
class HeadToHead:
    points_for: int
    points_against: int
    weeks_won: int
    weeks_lost: int
    weeks_tied: int
    weeks: list[WeekLine]


@strawberry.type
class LeaderboardRow(HeadToHead):
    user_id: strawberry.ID
    handle: str


@strawberry.type
class Standing:
    rank: int
    user_id: strawberry.ID
    handle: str
    points_for: int
    points_against: int
    weeks_won: int
    weeks_lost: int
    weeks_tied: int


@strawberry.type
class SeasonStats:
    picked: int
    winners: int
    exact: int


@strawberry.type
class GolfPlayer:
    id: strawberry.ID
    name: str
    score: int | None  # to par
    position: int | None
    made_cut: bool
    withdrawn: bool


@strawberry.type
class GolfPoints:
    cut: int
    place: int
    score: int
    total: int


@strawberry.type
class GolfPick:
    players: list[GolfPlayer]  # the six, in the order picked
    winner_id: strawberry.ID
    winning_score: int
    points: GolfPoints


@strawberry.type
class Tournament:
    id: strawberry.ID
    name: str
    season: int
    week: int
    starts_at: datetime
    status: str
    locked: bool
    winning_score: int | None
    winner_name: str | None
    players: list[GolfPlayer]
    my_pick: GolfPick | None


@strawberry.type
class GolfMatchup:
    tournament: Tournament  # my_pick is mine; players is empty (the page shows only the picked)
    theirs: GolfPick | None


def _to_golf_player(p) -> GolfPlayer:
    return GolfPlayer(id=strawberry.ID(str(p.id)), name=p.name, score=p.score, position=p.position,
                      made_cut=p.made_cut, withdrawn=p.withdrawn)


def _to_golf_pick(v: golf.PickView | None) -> GolfPick | None:
    if v is None:
        return None
    p = v.points
    return GolfPick(
        players=[_to_golf_player(x) for x in v.players], winner_id=strawberry.ID(str(v.winner_id)),
        winning_score=v.winning_score, points=GolfPoints(cut=p.cut, place=p.place, score=p.score, total=p.total),
    )


def _to_tournament(t: TournamentModel, players, mine: golf.PickView | None, now: datetime,
                   winner_name: str | None) -> Tournament:
    return Tournament(
        id=strawberry.ID(str(t.id)), name=t.name, season=t.season, week=t.week, starts_at=t.starts_at,
        status=t.status, locked=golf.is_locked(t, now), winning_score=t.winning_score, winner_name=winner_name,
        players=[_to_golf_player(p) for p in players], my_pick=_to_golf_pick(mine),
    )


async def _tournament(ctx: "Context", t: TournamentModel | None) -> Tournament | None:
    if t is None:
        return None
    v = await golf.view(ctx.session, require_user(ctx), t)
    winner = next((p.name for p in v.players if p.position == 1), None)
    return _to_tournament(t, v.players, v.my_pick, ctx.clock.now(), winner)


def _golf_id(value: strawberry.ID) -> uuid.UUID:
    return _uuid(value, Invalid("No such tournament or player"))


def _by_league(league: League):
    """Golf answers the season questions in football's shapes: pick the module that knows the league."""
    return golf if league is League.PGA else results


def _score_view(s) -> PickView | None:
    return PickView(home=s.home, away=s.away) if s else None


def _h2h_fields(h: results.HeadToHead) -> dict:
    return {**vars(h), "weeks": [WeekLine(**vars(w)) for w in h.weeks]}


def _friend_id(value: strawberry.ID) -> uuid.UUID:
    return _uuid(value, Forbidden("Not friends"))


@strawberry.type
class FriendRequest:
    id: strawberry.ID
    from_: User = strawberry.field(name="from")


@strawberry.type
class SentRequest:
    id: strawberry.ID
    to: User


@strawberry.type
class AuthPayload:
    user: User
    token: str


def _to_user(u: UserModel) -> User:
    return User(id=strawberry.ID(str(u.id)), handle=u.handle)


def _start_session(ctx: Context, u: UserModel) -> AuthPayload:
    token = auth.issue_token(u.id, ctx.settings.session_secret)
    ctx.response.set_cookie(
        COOKIE, token, max_age=COOKIE_MAX_AGE, httponly=True, samesite="lax", secure=ctx.settings.cookie_secure
    )
    return AuthPayload(user=_to_user(u), token=token)


def _end_session(ctx: Context) -> None:
    ctx.response.delete_cookie(COOKIE, httponly=True, samesite="lax")


@strawberry.type
class Query:
    @strawberry.field
    async def me(self, info: Info[Context, None]) -> User | None:
        ctx = info.context
        if ctx.user_id is None:
            return None
        u = await ctx.session.get(UserModel, ctx.user_id)
        return _to_user(u) if u else None

    @strawberry.field
    async def result_pushes(self, info: Info[Context, None]) -> bool:
        ctx = info.context
        return await reminders.wants_results(ctx.session, require_user(ctx))

    @strawberry.field
    async def friends(self, info: Info[Context, None]) -> list[User]:
        ctx = info.context
        return [_to_user(u) for u in await friends.list_friends(ctx.session, require_user(ctx))]

    @strawberry.field
    async def pending_requests(self, info: Info[Context, None]) -> list[FriendRequest]:
        ctx = info.context
        rows = await friends.pending_incoming(ctx.session, require_user(ctx))
        return [FriendRequest(id=strawberry.ID(str(f.id)), from_=_to_user(u)) for f, u in rows]

    @strawberry.field
    async def sent_requests(self, info: Info[Context, None]) -> list[SentRequest]:
        ctx = info.context
        rows = await friends.pending_outgoing(ctx.session, require_user(ctx))
        return [SentRequest(id=strawberry.ID(str(f.id)), to=_to_user(u)) for f, u in rows]

    @strawberry.field
    async def current_week(self, info: Info[Context, None], league: League) -> Week | None:
        ctx = info.context
        require_user(ctx)
        key = await picks.current_week(ctx.session, league.value)
        return await _week(ctx, key) if key else None

    @strawberry.field
    async def recent_games(self, info: Info[Context, None], game_id: strawberry.ID, home: bool) -> list[RecentGame]:
        ctx = info.context
        require_user(ctx)
        games = await recent.recent_games(ctx.session, ctx.open_espn, ctx.recent_cache, str(game_id), home)
        return [RecentGame(**vars(g)) for g in games]

    @strawberry.field
    async def week(
        self, info: Info[Context, None], league: League, season: int, season_type: int, week: int
    ) -> Week:
        return await _week(info.context, WeekKey(league.value, season, season_type, week))

    @strawberry.field
    async def matchup(
        self, info: Info[Context, None], friend_id: strawberry.ID, league: League, season: int,
        season_type: int, week: int,
    ) -> Matchup:
        ctx = info.context
        me = require_user(ctx)
        m = await results.matchup(
            ctx.session, ctx.clock, me, _friend_id(friend_id), WeekKey(league.value, season, season_type, week)
        )
        now = ctx.clock.now()
        games = []
        for mg in m.games:
            gv = _to_game(mg.game, None, now)
            gv.my_pick = _score_view(mg.mine)
            games.append(MatchupGame(game=gv, mine=gv.my_pick, theirs=_score_view(mg.theirs),
                                     my_points=mg.my_points, their_points=mg.their_points))
        return Matchup(games=games, my_points=m.my_points, their_points=m.their_points)

    @strawberry.field
    async def head_to_head(
        self, info: Info[Context, None], friend_id: strawberry.ID, league: League, season: int
    ) -> HeadToHead:
        ctx = info.context
        me = require_user(ctx)
        h = await _by_league(league).head_to_head(ctx.session, ctx.clock, me, _friend_id(friend_id), league.value, season)
        return HeadToHead(**_h2h_fields(h))

    @strawberry.field
    async def leaderboard(self, info: Info[Context, None], league: League, season: int) -> list[LeaderboardRow]:
        ctx = info.context
        rows = await _by_league(league).leaderboard(ctx.session, ctx.clock, require_user(ctx), league.value, season)
        return [LeaderboardRow(**{**_h2h_fields(r), "user_id": strawberry.ID(str(r.user_id))}) for r in rows]

    @strawberry.field
    async def standings(self, info: Info[Context, None], league: League, season: int) -> list[Standing]:
        ctx = info.context
        rows = await _by_league(league).standings(ctx.session, ctx.clock, require_user(ctx), league.value, season)
        return [Standing(**{**vars(r), "user_id": strawberry.ID(str(r.user_id))}) for r in rows]

    @strawberry.field
    async def season_stats(self, info: Info[Context, None], league: League, season: int) -> SeasonStats:
        ctx = info.context
        stats = await _by_league(league).season_stats(ctx.session, require_user(ctx), league.value, season)
        return SeasonStats(**vars(stats))

    @strawberry.field
    async def current_tournament(self, info: Info[Context, None]) -> Tournament | None:
        ctx = info.context
        require_user(ctx)
        return await _tournament(ctx, await golf.current_tournament(ctx.session))

    @strawberry.field
    async def tournament(self, info: Info[Context, None], season: int, week: int) -> Tournament | None:
        ctx = info.context
        require_user(ctx)
        return await _tournament(ctx, await golf.tournament_at(ctx.session, season, week))

    @strawberry.field
    async def golf_matchup(
        self, info: Info[Context, None], friend_id: strawberry.ID, season: int, week: int
    ) -> GolfMatchup | None:
        ctx = info.context
        m = await golf.matchup(ctx.session, ctx.clock, require_user(ctx), _friend_id(friend_id), season, week)
        if m is None:
            return None
        return GolfMatchup(
            tournament=_to_tournament(m.tournament, [], m.mine, ctx.clock.now(), m.winner_name),
            theirs=_to_golf_pick(m.theirs),
        )


@strawberry.type
class Mutation:
    @strawberry.mutation
    async def request_login_code(self, info: Info[Context, None], email: str) -> bool:
        ctx = info.context
        await auth.request_login_code(ctx.session, ctx.email, ctx.clock, email=email)
        await ctx.session.commit()
        return True

    @strawberry.mutation
    async def verify_login_code(
        self, info: Info[Context, None], email: str, code: str, handle: str | None = None
    ) -> AuthPayload:
        ctx = info.context
        u = await auth.verify_login_code(ctx.session, ctx.clock, email=email, code=code, handle=handle)
        await ctx.session.commit()
        return _start_session(ctx, u)

    @strawberry.mutation
    async def log_out(self, info: Info[Context, None]) -> bool:
        _end_session(info.context)
        return True

    @strawberry.mutation
    async def change_handle(self, info: Info[Context, None], handle: str) -> User:
        ctx = info.context
        u = await auth.change_handle(ctx.session, require_user(ctx), handle)
        await ctx.session.commit()
        return _to_user(u)

    @strawberry.mutation
    async def delete_account(self, info: Info[Context, None]) -> bool:
        ctx = info.context
        await auth.delete_account(ctx.session, require_user(ctx))
        await ctx.session.commit()
        _end_session(ctx)
        return True

    @strawberry.mutation
    async def send_friend_request(self, info: Info[Context, None], handle: str) -> bool:
        ctx = info.context
        await friends.send_request(ctx.session, ctx.clock, require_user(ctx), handle)
        await ctx.session.commit()
        return True

    @strawberry.mutation
    async def respond_to_friend_request(self, info: Info[Context, None], id: strawberry.ID, accept: bool) -> bool:
        ctx = info.context
        me = require_user(ctx)
        try:
            fid = uuid.UUID(str(id))
        except ValueError:
            raise NotFound("No such request") from None
        await friends.respond(ctx.session, ctx.clock, me, fid, accept)
        await ctx.session.commit()
        return True

    @strawberry.mutation
    async def remove_friend(self, info: Info[Context, None], user_id: strawberry.ID) -> bool:
        ctx = info.context
        me = require_user(ctx)
        try:
            uid = uuid.UUID(str(user_id))
        except ValueError:
            raise NotFound("Not friends") from None
        await friends.remove(ctx.session, me, uid)
        await ctx.session.commit()
        return True

    @strawberry.mutation
    async def block_user(self, info: Info[Context, None], user_id: strawberry.ID) -> bool:
        ctx = info.context
        me = require_user(ctx)
        try:
            uid = uuid.UUID(str(user_id))
        except ValueError:
            raise NotFound("No such user") from None
        await friends.block(ctx.session, me, uid)
        await ctx.session.commit()
        return True

    @strawberry.mutation
    async def register_device(self, info: Info[Context, None], token: str, platform: str) -> bool:
        ctx = info.context
        await reminders.register_device(ctx.session, require_user(ctx), token, platform)
        await ctx.session.commit()
        return True

    @strawberry.mutation
    async def unregister_device(self, info: Info[Context, None], token: str) -> bool:
        ctx = info.context
        await reminders.unregister_device(ctx.session, require_user(ctx), token)
        await ctx.session.commit()
        return True

    @strawberry.mutation
    async def set_result_pushes(self, info: Info[Context, None], on: bool) -> bool:
        ctx = info.context
        await reminders.set_result_pushes(ctx.session, require_user(ctx), on)
        await ctx.session.commit()
        return on

    @strawberry.mutation
    async def save_pick(self, info: Info[Context, None], game_id: strawberry.ID, home: int, away: int) -> PickView:
        ctx = info.context
        me = require_user(ctx)
        p = await picks.save_pick(ctx.session, ctx.clock, me, _game_id(game_id), home, away)
        await ctx.session.commit()
        return _to_pick(p)

    @strawberry.mutation
    async def delete_pick(self, info: Info[Context, None], game_id: strawberry.ID) -> bool:
        ctx = info.context
        me = require_user(ctx)
        await picks.delete_pick(ctx.session, ctx.clock, me, _game_id(game_id))
        await ctx.session.commit()
        return True

    @strawberry.mutation
    async def save_golf_pick(
        self, info: Info[Context, None], tournament_id: strawberry.ID, player_ids: list[strawberry.ID],
        winner_id: strawberry.ID, winning_score: int,
    ) -> GolfPick:
        ctx = info.context
        me = require_user(ctx)
        v = await golf.save_pick(
            ctx.session, ctx.clock, me, _golf_id(tournament_id), [_golf_id(p) for p in player_ids],
            _golf_id(winner_id), winning_score,
        )
        await ctx.session.commit()
        return _to_golf_pick(v)

    @strawberry.mutation
    async def delete_golf_pick(self, info: Info[Context, None], tournament_id: strawberry.ID) -> bool:
        ctx = info.context
        me = require_user(ctx)
        await golf.delete_pick(ctx.session, ctx.clock, me, _golf_id(tournament_id))
        await ctx.session.commit()
        return True


def _mask_unexpected(error: GraphQLError) -> bool:
    # DomainErrors carry extensions.code; GraphQL syntax/validation errors have no original_error
    return error.original_error is not None and "code" not in (error.extensions or {})


def _schema(public: bool) -> strawberry.Schema:
    return strawberry.Schema(
        query=Query,
        mutation=Mutation,
        extensions=[
            DomainErrors,
            lambda: MaskErrors(should_mask_error=_mask_unexpected, error_message="Internal error"),
            # No type refers back to another, so depth is bounded by the schema; aliases are the way to
            # multiply work in one request. No page uses any.
            lambda: MaxAliasesLimiter(max_alias_count=10),
            *([DisableIntrospection] if public else []),
        ],
    )


def make_graphql_router(ide: bool) -> GraphQLRouter:
    """ide=True is local development: GraphiQL and introspection on. Production gets neither."""
    return GraphQLRouter(_schema(public=not ide), context_getter=get_context, graphql_ide="graphiql" if ide else None)
