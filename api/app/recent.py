"""A team's last finished games before one of our games, from ESPN's team schedule."""
import uuid

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import NotFound, Unavailable
from app.models import Game
from app.sync.espn import TeamGame, parse_schedule

SHOWN = 4
# (league, team_id) -> (the game it was fetched for, the team's finished games, oldest first).
# One entry per team for every user; the team's next game replaces it, so it clears itself when the week rolls.
# Keyed by game, not by week number: ESPN files a whole CFB postseason (and weeks 0 and 1) under one week.
# ponytail: per-container dict, lost on restart; two first taps at once both fetch. Move to Postgres if that matters.
Cache = dict[tuple[str, str], tuple[uuid.UUID, list[TeamGame]]]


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
    key, kickoff = (game.league, team_id), game.kickoff_at
    hit = cache.get(key)
    if hit and hit[0] == game.id:
        played = hit[1]
    else:
        # a regular-season game has no postseason game before it
        fetches = [(game.league, team_id, game.season, t) for t in ((2, 3) if game.season_type == 3 else (2,))]
        gid = game.id
        # hand the connection back first: a slow ESPN must not hold the pool that picks are saved through
        await session.rollback()
        try:
            async with open_client() as client:
                played = [g for f in fetches for g in parse_schedule(team_id, await client.fetch_schedule(*f))]
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
            raise Unavailable("Couldn't load recent games.") from e
        played.sort(key=lambda g: g.kickoff_at)
        cache[key] = (gid, played)
    return [g for g in played if g.kickoff_at < kickoff][-SHOWN:][::-1]
