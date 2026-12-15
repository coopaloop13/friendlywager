"""Golf pushes: "picks lock soon" a few hours before a tournament, and one result push when it ends."""
import logging
import uuid

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clock import Clock
from app.golf import picks_for
from app.models import DeviceToken, Friendship, GolfPick, Tournament, TournamentPlayer, User
from app.notify import Notifier
from app.reminders import NAMED, QUIET, _forget
from app.sync.golf import REMIND_BEFORE

log = logging.getLogger(__name__)


def _par(n: int) -> str:
    return "E" if n == 0 else f"{n:+d}"


async def send_golf_reminders(session: AsyncSession, notifier: Notifier, clock: Clock) -> int:
    """Remind golfers who haven't picked a tournament that locks within REMIND_BEFORE.

    Only people golf concerns: they have picked golf before, or a friend has picked this tournament.
    """
    now = clock.now()
    soon = list(await session.scalars(
        select(Tournament).where(
            Tournament.status == "scheduled", Tournament.starts_at > now, Tournament.starts_at <= now + REMIND_BEFORE
        ).order_by(Tournament.starts_at)
    ))
    sent, gone = 0, []
    for t in soon:
        picked = exists().where(GolfPick.user_id == User.id, GolfPick.tournament_id == t.id)
        golfer = exists().where(GolfPick.user_id == User.id)
        friend_in = exists().where(
            Friendship.status == "accepted", GolfPick.tournament_id == t.id,
            or_(
                and_(Friendship.requester_id == User.id, GolfPick.user_id == Friendship.addressee_id),
                and_(Friendship.addressee_id == User.id, GolfPick.user_id == Friendship.requester_id),
            ),
        )
        rows = await session.execute(
            select(User, func.array_agg(DeviceToken.token))
            .join(DeviceToken, DeviceToken.user_id == User.id)
            .where(~picked, or_(golfer, friend_in), or_(User.reminded_at.is_(None), User.reminded_at < now - QUIET))
            .group_by(User.id)
        )
        for user, tokens in rows.all():
            try:
                dead = await notifier.send(
                    tokens, "Picks lock soon", f"{t.name} picks lock in a few hours. Pick your six."
                )
            except Exception:  # one bad push must not stop the rest; this user is tried again next run
                log.exception("golf reminder failed for user %s", user.id)
                continue
            user.reminded_at = now
            gone += dead
            sent += 1
    await _forget(session, gone)
    return sent


async def send_golf_results(session: AsyncSession, notifier: Notifier, clock: Clock) -> int:
    """Tell each player who picked a tournament that just went final how they did against each friend."""
    finals = list(await session.scalars(
        select(Tournament).where(
            Tournament.status == "final", Tournament.winning_score.is_not(None), Tournament.result_pushed_at.is_(None)
        ).order_by(Tournament.starts_at)
    ))
    sent, gone = 0, []
    for t in finals:
        t.result_pushed_at = clock.now()  # at most once: marked even if a push below fails
        players = list(await session.scalars(select(GolfPick.user_id).where(GolfPick.tournament_id == t.id)))
        tokens: dict[uuid.UUID, list[str]] = {}
        listening = select(User.id).where(User.id.in_(players), User.result_pushes)  # not muted in Settings
        for d in await session.scalars(select(DeviceToken).where(DeviceToken.user_id.in_(listening))):
            tokens.setdefault(d.user_id, []).append(d.token)
        if not tokens:
            continue
        friends: dict[uuid.UUID, set[uuid.UUID]] = {}
        pairs = await session.execute(
            select(Friendship.requester_id, Friendship.addressee_id).where(
                Friendship.status == "accepted",
                or_(Friendship.requester_id.in_(tokens), Friendship.addressee_id.in_(tokens)),
            )
        )
        for a, b in pairs.all():
            friends.setdefault(a, set()).add(b)
            friends.setdefault(b, set()).add(a)
        everyone = {f for u in tokens for f in friends.get(u, ())}
        handles = dict((await session.execute(select(User.id, User.handle).where(User.id.in_(everyone)))).all())
        picks = await picks_for(session, [t], [*tokens, *everyone])
        winner = await session.scalar(
            select(TournamentPlayer.name).where(TournamentPlayer.tournament_id == t.id, TournamentPlayer.position == 1)
        )
        title = f"{t.name}: {winner} {_par(t.winning_score)}" if winner else f"{t.name}: final"

        def total(u: uuid.UUID) -> int:
            return picks[(u, t.id)].points.total if (u, t.id) in picks else 0

        for user, devices in tokens.items():
            lines = [
                f"You {total(user)}, @{handles[f]} {total(f)}"
                for f in sorted(friends.get(user, ()), key=handles.__getitem__)
            ]
            if not lines:
                continue
            body = " · ".join(lines[:NAMED]) + (f" +{len(lines) - NAMED} more" if len(lines) > NAMED else "")
            try:
                dead = await notifier.send(devices, title, body)
            except Exception:  # one bad push must not stop the rest
                log.exception("golf result push failed for user %s", user)
                continue
            gone += dead
            sent += 1
    await _forget(session, gone)
    return sent
