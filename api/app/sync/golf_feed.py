"""ESPN golf scoreboard adapter (pure parsing).

Field paths, verified 2026-12-15 against three FINAL 2026 events (Sony Open, The Open, Corales Puntacana):
  leagues[0].calendar[]: id, label, startDate, endDate (the season's events, in order)
  events[]: id, name, date ("2026-01-15T05:00Z": midnight Eastern, not the first tee time), season.year,
            status.type.state/name
  events[].competitions[0].competitors[]: id, type ("athlete"), order (1, 2, 3, ... ties are NOT marked),
            athlete.displayName, score (to par as text: "-14", "+5", "E"),
            linescores[]: one per round, period (1-4), value (strokes; 0.0 for a round not played)
  There is no cut flag, no withdrawn flag and no tie flag. A cut player has two rounds.
  A week with two events lists the main one first.
  A playoff adds a period-5 linescore for the players in it, and the winner's `score` includes those holes
  (verified on RBC Heritage 2025: Thomas -18 after tying Novak at -17).
The before-start and mid-round shapes have NOT been seen yet; tests build them from a final payload.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.sync.espn import NAME_OVERRIDE, STATE

GRACE = timedelta(days=1)  # an event stays "current" this long after its listed end (Monday finishes)


@dataclass(frozen=True)
class PlayerData:
    external_id: str
    name: str
    score: int | None
    made_cut: bool
    position: int | None


@dataclass(frozen=True)
class TournamentData:
    external_id: str
    season: int
    week: int
    name: str
    starts_at: datetime
    status: str
    winning_score: int | None
    players: list[PlayerData]


def parse_par(text: str | None) -> int | None:
    """A score to par: "-14" -> -14, "+5" -> 5, "E" -> 0; anything else is no score."""
    if text == "E":
        return 0
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


ROUNDS = range(1, 5)  # a playoff shows up as period 5, only for the players in it


def _rounds(c: dict) -> int:
    return sum(1 for l in c.get("linescores") or [] if l.get("period") in ROUNDS and l.get("value"))


def _in_playoff(c: dict) -> bool:
    return any(l.get("period") not in ROUNDS and l.get("value") for l in c.get("linescores") or [])


def _made_cut(c: dict) -> bool:
    return any(l.get("period") == 3 and l.get("value") for l in c.get("linescores") or [])


def parse_golf(payload: dict, external_id: str | None = None) -> TournamentData | None:
    """The week's tournament: the event asked for, else the first individual event. None when there is none."""
    for e in payload.get("events") or []:
        field = e["competitions"][0].get("competitors") or []
        if external_id is not None:
            if str(e["id"]) == external_id:
                break
        elif all(c.get("type") == "athlete" for c in field):
            break
    else:
        return None
    if any(c.get("type") != "athlete" for c in field):
        return None  # a team event, even one stored earlier while its field was still empty
    t = e["status"]["type"]
    status = NAME_OVERRIDE.get(t["name"]) or STATE[t["state"]]
    final = status == "final"
    scores = {str(c["id"]): parse_par(c.get("score")) for c in field}
    winner = next((c for c in field if c.get("order") == 1), None) if final else None
    places: dict[str, int] = {}
    winning_score = None
    if winner:
        # finishers played as many rounds as the winner; the rest were cut or withdrew
        done = [str(c["id"]) for c in field if _rounds(c) == _rounds(winner) and scores[str(c["id"])] is not None]
        for pid in done:
            # ESPN's first-listed player won (playoffs leave the loser on the same score): nobody else is 1st
            places[pid] = max(2, 1 + sum(scores[o] < scores[pid] for o in done))
        places[str(winner["id"])] = 1
        winning_score = scores[str(winner["id"])]
        others = [scores[pid] for pid in done if pid != str(winner["id"])]
        if _in_playoff(winner) and others:
            # the feed counts playoff holes in the winner's score; the winning score is the one they tied at
            winning_score = min(others)
    starts_at = datetime.fromisoformat(e["date"])
    return TournamentData(
        external_id=str(e["id"]),
        season=e["season"]["year"],
        week=starts_at.isocalendar().week,
        name=e["name"],
        starts_at=starts_at,
        status=status,
        winning_score=winning_score,
        players=[
            PlayerData(str(c["id"]), c["athlete"]["displayName"], scores[str(c["id"])], _made_cut(c), places.get(str(c["id"])))
            for c in field
        ],
    )


def current_date(payload: dict, now: datetime) -> str | None:
    """The `dates=` value for the event to load now: the first one that hasn't been over for a day."""
    for c in (payload.get("leagues") or [{}])[0].get("calendar") or []:
        if datetime.fromisoformat(c["endDate"]) + GRACE > now:
            return datetime.fromisoformat(c["startDate"]).strftime("%Y%m%d")
    return None
