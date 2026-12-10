import json
from pathlib import Path

import pytest

from app.sync.espn import WeekKey, parse_schedule, parse_scoreboard

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())


def event(state="pre", name="STATUS_SCHEDULED", home_rank=99, away_rank=99, odds=None):
    comp = {
        "competitors": [
            {"homeAway": "home", "score": "21", "team": {"displayName": "Home U", "abbreviation": "HOM"},
             "curatedRank": {"current": home_rank}},
            {"homeAway": "away", "score": "14", "team": {"displayName": "Away U", "abbreviation": "AWY"},
             "curatedRank": {"current": away_rank}},
        ]
    }
    if odds:
        comp["odds"] = [{"details": odds}]
    return {"id": "1", "date": "2026-10-20T00:15Z", "status": {"type": {"state": state, "name": name}},
            "competitions": [comp]}


def payload(*events):
    return {"season": {"year": 2026, "type": 2}, "week": {"number": 6}, "events": list(events)}


def test_parse_nfl_week_key():
    p = load("espn_nfl.json")
    key, _ = parse_scoreboard("nfl", p)
    assert key == WeekKey("nfl", p["season"]["year"], p["season"]["type"], p["week"]["number"])


def test_parse_nfl_all_games():
    p = load("espn_nfl.json")
    _, games = parse_scoreboard("nfl", p)
    assert len(games) == len(p["events"])
    assert games[0].home_abbr and games[0].kickoff_at.tzinfo
    assert games[0].home_logo.startswith("https://") and games[0].away_logo.startswith("https://")


def test_parse_missing_logo_is_none():
    _, [g] = parse_scoreboard("nfl", payload(event()))
    assert g.home_logo is None and g.away_logo is None


def test_parse_overall_record():
    _, games = parse_scoreboard("nfl", load("espn_nfl.json"))
    assert games[0].home_record == "5-0" and games[0].away_record == "1-3-1"
    _, [g] = parse_scoreboard("nfl", payload(event()))
    assert g.home_record is None and g.away_record is None


def test_parse_unranked_is_none():
    _, games = parse_scoreboard("cfb", load("espn_cfb.json"))
    assert any(g.home_rank is None and g.away_rank is None for g in games)
    assert any((g.home_rank or g.away_rank) for g in games)


def test_parse_spread_and_scores():
    _, [g] = parse_scoreboard("nfl", payload(event("pre", odds="SF -7.5")))
    assert g.spread_text == "SF -7.5" and g.home_score is None and g.away_score is None
    _, [g] = parse_scoreboard("nfl", payload(event("post", "STATUS_FINAL")))
    assert (g.home_score, g.away_score) == (21, 14)


@pytest.mark.parametrize(
    "state,name,expected",
    [
        ("pre", "STATUS_SCHEDULED", "scheduled"),
        ("in", "STATUS_IN_PROGRESS", "in_progress"),
        ("post", "STATUS_FINAL", "final"),
        ("pre", "STATUS_POSTPONED", "postponed"),
        ("post", "STATUS_CANCELED", "canceled"),
    ],
)
def test_parse_status_mapping(state, name, expected):
    _, [g] = parse_scoreboard("nfl", payload(event(state, name)))
    assert g.status == expected


def test_parse_canceled_post_has_no_scores():
    _, [g] = parse_scoreboard("nfl", payload(event("post", "STATUS_CANCELED")))
    assert g.status == "canceled" and g.home_score is None and g.away_score is None


def test_team_ids_parsed():
    _, games = parse_scoreboard("nfl", load("espn_nfl.json"))
    assert all(g.home_team_id and g.home_team_id.isdigit() for g in games)
    assert all(g.away_team_id and g.away_team_id.isdigit() for g in games)
    assert games[0].home_team_id != games[0].away_team_id


def test_missing_team_id_is_none():
    _, [g] = parse_scoreboard("nfl", payload(event()))
    assert g.home_team_id is None and g.away_team_id is None


def sched(date, state, name, mine=None, theirs=None, home=True):
    def side(ha, tid, score):
        c = {"homeAway": ha, "team": {"id": tid, "abbreviation": f"T{tid}", "displayName": f"Team {tid}"}}
        return c if score is None else {**c, "score": {"value": float(score), "displayValue": str(score)}}

    return {"id": date, "date": date, "competitions": [{
        "status": {"type": {"state": state, "name": name}},
        "competitors": [side("home" if home else "away", "12", mine), side("away" if home else "home", "99", theirs)],
    }]}


def test_schedule_keeps_only_finals_oldest_first():
    games = parse_schedule("12", load("espn_schedule_nfl.json"))
    assert games and games == sorted(games, key=lambda g: g.kickoff_at)
    last = games[-1]  # KC 17, at LAR 10, 2026-12-04
    assert (last.opponent_abbr, last.home, last.team_score, last.opponent_score) == ("LAR", False, 17, 10)
    assert last.opponent_name == "Los Angeles Rams" and last.kickoff_at.tzinfo is not None


def test_schedule_cfb_home_side():
    g = parse_schedule("12", load("espn_schedule_cfb.json"))[-1]  # ARIZ 42, vs ASU 21
    assert (g.opponent_abbr, g.home, g.team_score, g.opponent_score) == ("ASU", True, 42, 21)


def test_schedule_skips_unplayed_and_canceled():
    scheduled = sched("2026-12-13T18:00Z", "pre", "STATUS_SCHEDULED")
    canceled = sched("2026-11-01T18:00Z", "post", "STATUS_CANCELED")
    tied = sched("2026-11-08T18:00Z", "post", "STATUS_FINAL", 20, 20)
    games = parse_schedule("12", {"events": [scheduled, canceled, tied]})
    assert [(g.team_score, g.opponent_score) for g in games] == [(20, 20)]


def test_schedule_skips_a_final_without_scores_or_without_the_team():
    no_score = sched("2026-11-01T18:00Z", "post", "STATUS_FINAL")
    assert parse_schedule("12", {"events": [no_score]}) == []
    assert parse_schedule("7", {"events": [sched("2026-11-08T18:00Z", "post", "STATUS_FINAL", 20, 3)]}) == []


def test_schedule_empty_payload():
    assert parse_schedule("12", {}) == []
