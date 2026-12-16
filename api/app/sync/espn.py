"""ESPN scoreboard adapter.

Real field paths (verified against live payloads captured 2026-10-19), same as the brief:
  season: payload.season.year / payload.season.type (1 pre, 2 reg, 3 post, 4 off); week: payload.week.number
  event: id, date ("2026-10-20T00:15Z"), status.type.state/name,
         competitions[0].competitors[].{homeAway, score, team.id, team.displayName, team.abbreviation, team.logo (optional), curatedRank.current,
                                        records[] (optional; type "total" summary is the overall record, e.g. "5-2" or "1-3-1")}
         competitions[0].odds[0].details (optional)
  curatedRank.current is 99 for unranked teams. Offseason payloads may lack `week`.

Team schedule ({BASE}/<sport>/teams/<id>/schedule?season=&seasontype=, verified 2026-12-10):
  events[]: date, competitions[0].status.type.name ("STATUS_FINAL" when played; a canceled game is state "post" too),
            competitions[0].competitors[].{homeAway, team.id, team.abbreviation, team.displayName,
                                           score.value (a float; absent until played)}
  One season type per call: 2 regular (the default), 3 postseason.
"""
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import httpx


BASE = "https://site.api.espn.com/apis/site/v2/sports/football"
SPORT = {"nfl": "nfl", "cfb": "college-football"}
URLS = {
    "nfl": (f"{BASE}/nfl/scoreboard", {}),
    "cfb": (f"{BASE}/college-football/scoreboard", {"groups": 80, "limit": 400}),
}
GOLF_URL = "https://site.api.espn.com/apis/site/v2/sports/golf/pga/scoreboard"
STATE = {"pre": "scheduled", "in": "in_progress", "post": "final"}
NAME_OVERRIDE = {"STATUS_POSTPONED": "postponed", "STATUS_CANCELED": "canceled"}


@dataclass(frozen=True)
class WeekKey:
    league: str
    season: int
    season_type: int
    week: int


@dataclass(frozen=True)
class GameData:
    league: str
    season: int
    season_type: int
    week: int
    external_id: str
    home_name: str
    home_abbr: str
    away_name: str
    away_abbr: str
    home_logo: str | None
    away_logo: str | None
    home_team_id: str | None
    away_team_id: str | None
    home_rank: int | None
    away_rank: int | None
    home_record: str | None
    away_record: str | None
    kickoff_at: datetime
    status: str
    home_score: int | None
    away_score: int | None
    spread_text: str | None


def _rank(c: dict) -> int | None:
    r = c.get("curatedRank", {}).get("current")
    return r if r is not None and r != 99 else None


def _team_id(c: dict) -> str | None:
    return str(c["team"]["id"]) if c["team"].get("id") else None


def _record(c: dict) -> str | None:
    return next((r.get("summary") for r in c.get("records") or [] if r.get("type") == "total"), None)


def parse_scoreboard(league: str, payload: dict) -> tuple[WeekKey, list[GameData]]:
    key = WeekKey(
        league, payload["season"]["year"], payload["season"]["type"], payload["week"]["number"]
    )
    games = []
    for e in payload["events"]:
        comp = e["competitions"][0]
        if any("pro bowl" in n.get("headline", "").lower() for n in comp.get("notes") or []):
            continue  # NFL Pro Bowl: not a real pick'em game (ESPN note headline "Pro Bowl Games")
        if any((_team_id(c) or "").startswith("-") for c in comp["competitors"]):
            continue  # opponent not decided yet (ESPN sends "TBD" with a negative id); loads once it is
        side = {c["homeAway"]: c for c in comp["competitors"]}
        t = e["status"]["type"]
        status = NAME_OVERRIDE.get(t["name"]) or STATE[t["state"]]
        scored = status in ("in_progress", "final")
        odds = comp.get("odds") or []
        games.append(
            GameData(
                league=league,
                season=key.season,
                season_type=key.season_type,
                week=key.week,
                external_id=str(e["id"]),
                home_name=side["home"]["team"]["displayName"],
                home_abbr=side["home"]["team"]["abbreviation"],
                away_name=side["away"]["team"]["displayName"],
                away_abbr=side["away"]["team"]["abbreviation"],
                home_logo=side["home"]["team"].get("logo"),
                away_logo=side["away"]["team"].get("logo"),
                home_team_id=_team_id(side["home"]),
                away_team_id=_team_id(side["away"]),
                home_rank=_rank(side["home"]),
                away_rank=_rank(side["away"]),
                home_record=_record(side["home"]),
                away_record=_record(side["away"]),
                kickoff_at=datetime.fromisoformat(e["date"]),
                status=status,
                home_score=int(side["home"]["score"]) if scored else None,
                away_score=int(side["away"]["score"]) if scored else None,
                spread_text=odds[0].get("details") if odds else None,
            )
        )
    return key, games


@dataclass(frozen=True)
class TeamGame:
    kickoff_at: datetime
    opponent_name: str
    opponent_abbr: str
    home: bool  # the team was the home side
    team_score: int
    opponent_score: int


def parse_schedule(team_id: str, payload: dict) -> list[TeamGame]:
    """The team's finished games, oldest first. Anything unplayed, canceled or half-described is left out."""
    games = []
    for e in payload.get("events") or []:
        comp = e["competitions"][0]
        if comp["status"]["type"]["name"] != "STATUS_FINAL":
            continue
        sides = comp["competitors"]
        us = next((c for c in sides if str(c["team"].get("id")) == team_id), None)
        them = next((c for c in sides if c is not us), None)
        if not us or not them or not us.get("score") or not them.get("score"):
            continue
        games.append(
            TeamGame(
                kickoff_at=datetime.fromisoformat(e["date"]),
                opponent_name=them["team"]["displayName"],
                opponent_abbr=them["team"]["abbreviation"],
                home=us["homeAway"] == "home",
                team_score=int(us["score"]["value"]),
                opponent_score=int(them["score"]["value"]),
            )
        )
    return sorted(games, key=lambda g: g.kickoff_at)


class ScoreboardClient(Protocol):
    async def fetch(self, league: str, key: WeekKey | None = None) -> dict: ...

    async def fetch_schedule(self, league: str, team_id: str, season: int, season_type: int) -> dict: ...

    async def fetch_golf(self, dates: str | None = None) -> dict: ...


# ponytail: unofficial ESPN feed behind ScoreboardClient; swap EspnClient for a paid feed if it breaks
class EspnClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    async def fetch(self, league: str, key: WeekKey | None = None) -> dict:
        url, params = URLS[league]
        if key:
            params = {**params, "seasontype": key.season_type, "week": key.week, "dates": key.season}
        r = await self.http.get(url, params=params)
        r.raise_for_status()
        return r.json()

    async def fetch_schedule(self, league: str, team_id: str, season: int, season_type: int) -> dict:
        r = await self.http.get(
            f"{BASE}/{SPORT[league]}/teams/{team_id}/schedule",
            params={"season": season, "seasontype": season_type},
            timeout=6,  # someone is looking at a spinner; the sync's 15s is for the cron
        )
        r.raise_for_status()
        return r.json()

    async def fetch_golf(self, dates: str | None = None) -> dict:
        """The PGA Tour scoreboard: the current event, or the one played on `dates` (YYYYMMDD)."""
        r = await self.http.get(GOLF_URL, params={"dates": dates} if dates else {})
        r.raise_for_status()
        return r.json()


async def get_scoreboard_client():
    async with httpx.AsyncClient(timeout=15) as http:
        yield EspnClient(http)


open_espn = asynccontextmanager(get_scoreboard_client)  # for callers outside FastAPI's Depends (GraphQL resolvers)
