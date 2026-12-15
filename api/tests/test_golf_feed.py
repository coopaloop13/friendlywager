import copy
import json
from datetime import UTC, datetime
from pathlib import Path

from app.sync.golf_feed import current_date, parse_golf, parse_par

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())


def final():
    return load("espn_pga_final.json")


def players(payload, event=0):
    return payload["events"][event]["competitions"][0]["competitors"]


# ASSUMED shapes: no real before-start or mid-tournament payload has been captured yet (see the plan, Task 11).
def pre():
    p = final()
    p["events"][0]["status"]["type"] = {"name": "STATUS_SCHEDULED", "state": "pre"}
    for c in players(p):
        c["linescores"], c["score"] = [], "E"
    return p


def after_round_two(round_three_started=False):
    p = final()
    p["events"][0]["status"]["type"] = {"name": "STATUS_IN_PROGRESS", "state": "in"}
    for c in players(p):
        made = len([l for l in c["linescores"] if l["value"]]) == 4
        c["linescores"] = c["linescores"][:2]
        if made and round_three_started:
            c["linescores"].append({"period": 3, "value": 70.0})
    return p


def named(t):
    return {p.name: p for p in t.players}


def test_final_event():
    t = parse_golf(final())
    assert (t.external_id, t.name, t.season, t.status, t.winning_score) == (
        "401811928", "Sony Open in Hawaii", 2026, "final", -16)
    assert t.starts_at == datetime(2026, 1, 15, 5, 0, tzinfo=UTC) and t.week == 3
    assert len(t.players) == 120
    assert sum(p.made_cut for p in t.players) == 74
    by = named(t)
    assert by["Chris Gotterup"].score == -16
    assert (by["Chris Gotterup"].position, by["Ryan Gerard"].position, by["Patrick Rodgers"].position) == (1, 2, 3)
    assert by["Robert MacIntyre"].position == by["Jacob Bridgeman"].position == 4  # tied at -12
    assert by["Kristoffer Reitan"].made_cut is False and by["Kristoffer Reitan"].position is None  # missed the cut
    assert by["Yuta Sugiura"].made_cut is False and by["Yuta Sugiura"].position is None  # withdrew: round 3 is 0.0


def test_two_tied_behind_the_winner_are_both_second():
    t = parse_golf(load("espn_pga_two_events.json"), external_id="401811958")  # Corales: -20, -19, -19, -18
    by = named(t)
    assert t.name == "Corales Puntacana Championship"
    assert [by[n].position for n in ("Stefano Mazzoli", "Gordon Sargent", "Todd Clements", "Will Gordon")] == [1, 2, 2, 4]


def test_playoff_loser_is_second():
    p = final()
    players(p)[1]["score"] = players(p)[0]["score"]
    by = named(parse_golf(p))
    assert (by["Chris Gotterup"].position, by["Ryan Gerard"].position, by["Patrick Rodgers"].position) == (1, 2, 3)


def test_main_event_is_the_first_listed():
    assert parse_golf(load("espn_pga_two_events.json")).name == "The Open"


def test_unknown_event_id_is_none():
    assert parse_golf(final(), external_id="nope") is None


def test_team_event_week_is_skipped():
    p = final()
    for c in players(p):
        c["type"] = "team"
    assert parse_golf(p) is None


def test_no_events_is_none():
    assert parse_golf({"events": []}) is None


def test_before_the_start():
    t = parse_golf(pre())
    assert (t.status, t.winning_score, len(t.players)) == ("scheduled", None, 120)
    assert all(p.position is None and not p.made_cut for p in t.players)


def test_event_with_no_field_yet():
    p = pre()
    p["events"][0]["competitions"][0]["competitors"] = []
    t = parse_golf(p)
    assert (t.name, t.players) == ("Sony Open in Hawaii", [])


def test_after_the_cut_before_round_three():
    t = parse_golf(after_round_two())
    assert t.status == "in_progress" and not any(p.made_cut for p in t.players)


def test_after_the_cut_once_round_three_starts():
    t = parse_golf(after_round_two(round_three_started=True))
    assert sum(p.made_cut for p in t.players) == 74
    assert t.winning_score is None and all(p.position is None for p in t.players)


def test_shortened_event_places_three_round_finishers():
    p = final()
    for c in players(p):
        c["linescores"] = c["linescores"][:3]
    t = parse_golf(p)
    by = named(t)
    assert sum(pl.made_cut for pl in t.players) == 74
    assert (by["Chris Gotterup"].position, by["Ryan Gerard"].position, by["Robert MacIntyre"].position) == (1, 2, 4)
    assert by["Yuta Sugiura"].position is None


def test_canceled():
    p = pre()
    p["events"][0]["status"]["type"] = {"name": "STATUS_CANCELED", "state": "post"}
    t = parse_golf(p)
    assert t.status == "canceled" and t.winning_score is None


def test_parse_par():
    assert [parse_par(x) for x in ("-14", "+5", "E", "", None, "CUT")] == [-14, 5, 0, None, None, None]


def test_current_date():
    p = final()
    assert current_date(p, datetime(2026, 1, 13, tzinfo=UTC)) == "20260115"  # Sony Open not yet over
    # the calendar entry ends 2026-01-18T08:00Z (calendar times differ from the event's own 05:00Z)
    assert current_date(p, datetime(2026, 1, 19, 7, tzinfo=UTC)) == "20260115"  # within a day of its end
    assert current_date(p, datetime(2026, 1, 19, 9, tzinfo=UTC)) == "20260122"  # the next event
    assert current_date({"leagues": [{"calendar": []}]}, datetime(2026, 1, 13, tzinfo=UTC)) is None
    assert current_date(copy.deepcopy(p), datetime(2027, 6, 1, tzinfo=UTC)) is None  # season over


def test_real_playoff_places_everyone_and_keeps_the_regulation_score():
    # RBC Heritage 2025: Thomas and Novak tied at -17; ESPN adds a period-5 linescore for the playoff
    # and counts Thomas's playoff birdie in his score (-18).
    t = parse_golf(load("espn_pga_playoff.json"))
    by = named(t)
    assert t.winning_score == -17
    assert (by["Justin Thomas"].position, by["Andrew Novak"].position) == (1, 2)
    assert [by[n].position for n in ("Daniel Berger", "Mackenzie Hughes", "Brian Harman", "Maverick McNealy")] == [3] * 4
    assert sum(p.position is not None for p in t.players) == 72  # no cut: everyone finished


def test_a_stored_event_that_turns_out_to_be_a_team_event_is_none():
    p = final()
    for c in players(p):
        c["type"] = "team"
        del c["athlete"]
    assert parse_golf(p, external_id="401811928") is None
