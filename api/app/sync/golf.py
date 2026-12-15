"""Load the week's PGA Tour tournament and its field. Rides the hourly sync; golf needs no 5-minute polling."""
import logging
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.clock import Clock
from app.models import LeagueState, Tournament, TournamentPlayer
from app.sync.espn import ScoreboardClient
from app.sync.golf_feed import TournamentData, current_date, parse_golf

log = logging.getLogger(__name__)
REMIND_BEFORE = timedelta(hours=6)  # the "picks lock soon" push goes out this long before the start
ABANDONED = timedelta(days=10)  # an unfinished tournament older than this was dropped by the feed


async def _store(session: AsyncSession, data: TournamentData, now: datetime) -> Tournament | None:
    """Upsert one tournament and its field. None when another event already holds that week."""
    t = await session.scalar(select(Tournament).where(Tournament.external_id == data.external_id))
    if t is None:
        if await session.scalar(
            select(Tournament.id).where(Tournament.season == data.season, Tournament.week == data.week)
        ):
            return None  # one tournament a week: the first one loaded stays
        t = Tournament(external_id=data.external_id, season=data.season, week=data.week, starts_at=data.starts_at)
        session.add(t)
    elif not (t.starts_at <= now and data.starts_at > t.starts_at):
        t.starts_at = data.starts_at  # one-way lock: a start that has passed may move earlier, never later
    t.name, t.status, t.winning_score, t.updated_at = data.name, data.status, data.winning_score, now
    await session.flush()
    if not data.players:
        return t
    stmt = insert(TournamentPlayer).values([
        {"tournament_id": t.id, "external_id": p.external_id, "name": p.name, "score": p.score,
         "made_cut": p.made_cut, "position": p.position}
        for p in data.players
    ])
    await session.execute(stmt.on_conflict_do_update(
        index_elements=["tournament_id", "external_id"],
        set_={c: stmt.excluded[c] for c in ("name", "score", "made_cut", "position")},
    ))
    if data.status == "scheduled":
        # no withdrawn flag in the feed: before the start, a stored player the feed no longer lists has withdrawn
        listed = TournamentPlayer.external_id.in_([p.external_id for p in data.players])
        await session.execute(
            update(TournamentPlayer).where(TournamentPlayer.tournament_id == t.id).values(withdrawn=~listed)
        )
    return t


async def sync_pga(session: AsyncSession, client: ScoreboardClient, clock: Clock) -> int:
    """Upsert the current tournament and any stored one that hasn't finished. Never commits."""
    now = clock.now()
    n = 0
    current = None
    date = current_date(await client.fetch_golf(), now)
    if date:
        payload = await client.fetch_golf(date)
        data = parse_golf(payload)
        if data:
            # one tournament a week: once one is stored, keep reading that one even if the feed's order changes
            kept = await session.scalar(
                select(Tournament.external_id).where(Tournament.season == data.season, Tournament.week == data.week)
            )
            if kept and kept != data.external_id:
                data = parse_golf(payload, external_id=kept)
        if data:
            current = await _store(session, data, now)
            n += len(data.players) if current else 0
    # the feed rolls to the next event a day after the last round: finish off what it left behind
    behind = await session.scalars(
        select(Tournament).where(
            Tournament.status.in_(("scheduled", "in_progress")), Tournament.starts_at > now - ABANDONED,
            Tournament.starts_at <= now, Tournament.id != (current.id if current else None),
        )
    )
    for t in list(behind):
        try:  # an old event that can't be read must not cost us the current one
            data = parse_golf(await client.fetch_golf(t.starts_at.strftime("%Y%m%d")), external_id=t.external_id)
            if data:
                async with session.begin_nested():
                    await _store(session, data, now)
                n += len(data.players)
        except Exception:
            log.exception("could not refresh tournament %s", t.external_id)
    if current:
        state = insert(LeagueState).values(
            league="pga", season=current.season, season_type=2, week=current.week, last_synced_at=now
        )
        await session.execute(state.on_conflict_do_update(
            index_elements=["league"],
            set_={c: state.excluded[c] for c in ("season", "season_type", "week", "last_synced_at")},
        ))
    else:  # between events or off-season: the week stays put, but the feed answered
        await session.execute(update(LeagueState).where(LeagueState.league == "pga").values(last_synced_at=now))
    return n
