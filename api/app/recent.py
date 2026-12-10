"""A team's last finished games before one of our games, from ESPN's team schedule."""
import uuid

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import NotFound, Unavailable
from app.models import Game
from app.sync.espn import TeamGame, parse_schedule

SHOWN = 4
# (league, team_id) -> ((season, season_type, week), the team's finished games, oldest first).
# One entry per team for every user; a game from another week replaces it, so it clears itself when the week rolls.
# ponytail: per-container dict, lost on restart; two first taps at once both fetch. Move to Postgres if that matters.
Cache = dict[tuple[str, str], tuple[tuple[int, int, int], list[TeamGame]]]


async def recent_games(session: AsyncSession, open_client, cache: Cache, game_id: str, home: bool) -> list[TeamGame]:
    try:
        game = await session.get(Game, uuid.UUID(game_id))
    except ValueError:
        game = None
    if game is None:
        raise NotFound("No such game")
    team_id = game.home_team_id if home else game.away_team_id
    if not team_id:
        return []  # loaded before team ids were kept; the next sync fills it in
    week = (game.season, game.season_type, game.week)
    hit = cache.get((game.league, team_id))
    if hit and hit[0] == week:
        played = hit[1]
    else:
        # a regular-season game has no postseason game before it
        types = (2, 3) if game.season_type == 3 else (2,)
        try:
            async with open_client() as client:
                played = [
                    g
                    for t in types
                    for g in parse_schedule(team_id, await client.fetch_schedule(game.league, team_id, game.season, t))
                ]
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
            raise Unavailable("Couldn't load recent games.") from e
        played.sort(key=lambda g: g.kickoff_at)
        cache[(game.league, team_id)] = (week, played)
    return [g for g in played if g.kickoff_at < game.kickoff_at][-SHOWN:][::-1]
