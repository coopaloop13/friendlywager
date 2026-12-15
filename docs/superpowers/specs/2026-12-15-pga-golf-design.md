# PGA Tour picks: design

Date: 2026-12-15. Status: awaiting approval.

## Intent

Add golf as a third league (`pga`) next to `nfl` and `cfb`, so friends keep competing after football ends. Golf is not a set of games with two scores, so it gets its own pick format, its own scoring and its own tables. Friends, blocking, the per-opponent leaderboard and the head-to-head record are shared.

## The rules (decided by Josh)

For each tournament a user makes one pick with three parts:

1. **Six players** from the field who they think will make the weekend.
2. **One of those six** as their winner.
3. **The winning score** to par (for example `-14`).

Points, each player independently (nothing depends on the friend's pick):

| What | Points |
|---|---|
| Each of the six who makes the weekend | +1 |
| Winner pick finishes 1st / 2nd / 3rd | +5 / +2 / +1 |
| Winning score exactly right | +3 |

Maximum 14. Further rulings:

- **Versus a friend:** more points wins the tournament. A tournament counts as one "week" in the head-to-head record and the leaderboard. Equal points is a tie. A tournament neither player picked is not counted.
- **Lock:** the whole pick locks when the tournament starts. A friend's pick, or whether one exists, is hidden until then, and never shown to a non-friend.
- **Ties:** tied for 2nd pays as 2nd (+2); tied for 3rd pays as 3rd (+1).
- **Winning score:** exact only. No points for being close.
- **No-cut events:** everyone who plays the weekend counts, so six points each is expected and fine.
- **Withdrawals:** a picked player who withdraws, before or during the event, scores 0. No substitutions.
- **Which events:** every PGA Tour event on ESPN's schedule, majors included. One tournament per week: when two are played the same week, only the main one is offered.
- **Typing the score:** the user types the minus sign themselves. A number above zero with no minus asks for confirmation before saving ("You entered +12, that is 12 over par. Winners are usually under par. Keep +12?").

## Goals

- Pick, edit and delete a golf pick before the tournament starts.
- See a friend's pick and both players' points once it has started.
- Golf weeks in the head-to-head record and leaderboard, under a PGA tab.
- "Picks lock soon" reminder and one result push per tournament.

## Non-goals

- Live in-round scoring, player stats, odds, world rankings, headshots or flags.
- Other tours, team events, match play, the second event in a two-event week.
- Saving a half-finished pick on the server.
- A per-league mute for notifications.

## Anti-goals

- Any change to football scoring, football tables' rules or football pick hiding.
- A friend's golf pick visible before the tournament starts.
- A golf pick created, changed or deleted after the start.
- Losing a past tournament's picks or results (except account deletion).

## Approaches

| | A: own tables (chosen) | B: reuse `games`/`picks` | C: one generic "contest" model |
|---|---|---|---|
| Idea | `tournaments`, their players, golf picks | A tournament stored as a game | Rebuild all three sports on one model |
| Cost | More new code | Loosen home/away columns and pick checks for all leagues | A rewrite |
| Risk | Low; football untouched | Football scoring and hiding rules at risk | High |

Josh chose A on 2026-12-15. B bends constraints that protect football; C is a rewrite for one new sport.

## What ESPN gives us

Feed: `https://site.api.espn.com/apis/site/v2/sports/golf/pga/scoreboard` (optional `?dates=YYYYMMDD`). Verified 2026-12-15 against Sony Open 2026, The Open 2026 and Corales Puntacana 2026 (all final).

- `leagues[0].calendar[]`: the season's events: `id`, `label`, `startDate`, `endDate`.
- `events[]`: `id`, `name`, `date`, `endDate`, `status.type.state` (`pre`/`in`/`post`), `season.year`.
- `events[].competitions[0].competitors[]`: `id`, `type` (`athlete`), `order` (1, 2, 3, ... with no tie marking), `athlete.displayName`, `score` (to par as text: `"-14"`, `"+5"`, `"E"`), `linescores[]` (one per round: `period`, `value` = strokes, `0.0` when not played).
- There is **no cut flag, no withdrawn flag and no tie flag**. A cut player has two rounds. A withdrawn player has a `0.0` round.
- A two-event week returns both events; the main one was first in all four 2026 cases.
- **Not yet seen:** a payload before the start or mid-tournament. January 2027 events return no field yet, so how early the field appears is unknown.

## Design

### Data (one migration, `0012`)

- **`tournaments`**: `id`, `external_id` (unique), `season` (calendar year), `week` (ISO week of the start date), `name`, `starts_at`, `status` (`scheduled`/`in_progress`/`final`/`canceled`), `winning_score` (to par, null until final), `result_pushed_at`, `updated_at`. Unique on `(season, week)`: this is the "one tournament per week" rule as a constraint.
- **`tournament_players`**: `id`, `tournament_id`, `external_id`, `name`, `score` (to par, nullable), `made_cut` (bool), `position` (finishing place, null for non-finishers and until final), `withdrawn` (bool). Unique on `(tournament_id, external_id)`. A player once loaded is never removed, so a pick on someone who withdraws early still stands and scores 0. Before the start, a stored player missing from the latest feed is marked `withdrawn`: hidden from the search list, refused in a new save, and shown struck through in a pick that already has them (the user can swap them out until the lock).
- **`golf_picks`**: primary key `(user_id, tournament_id)`, `winner_player_id`, `winning_score` (checked to a sane range, about -60 to +40), `updated_at`.
- **`golf_pick_players`**: primary key `(user_id, tournament_id, slot)` with `slot` checked 1 to 6, unique `(user_id, tournament_id, player_id)`. Foreign keys make sure each player belongs to that tournament and that the winner is one of the six.
- `league_state` accepts `pga` (season = year, season_type = 2, week = ISO week), so the health check and `currentWeek` work as they do for football. The `games` table is not changed.
- Users cascade on delete as for football picks.

"Exactly six" is checked in the service; the slot constraint guarantees "never more than six". A save replaces the whole pick in one transaction.

### Reading the feed (`api/app/sync/`)

Parsing is a pure function from payload to tournament + players, like `parse_scoreboard`:

- **Which event:** the first event in the payload whose competitors are `athlete`s. A week with none (team event) is skipped.
- **Made the weekend:** the player has a third-round score above zero.
- **Finishers:** players with as many completed rounds as the player ESPN lists first.
- **Position (set only when final):** ESPN's first-listed player is 1st (this handles playoffs). Every other finisher is placed by score: 1 + the number of finishers with a strictly better score, never better than 2nd. All finishers get a position; the screens show it as a plain place ("4th"), with no tie marker.
- **Winning score:** the first-listed player's score at final. `"E"` is 0.
- **Start:** the event's `date`. A stored start that has passed may move earlier, never later (same one-way rule as kickoffs).

Each sync run reads the default scoreboard, finds the current calendar entry (the first that has not ended more than a day ago), fetches it by date, and upserts. A stored tournament that is not yet final is also refreshed, so a result is never missed when the feed rolls to the next event.

Timing: golf does not need 5-minute polling. It rides the existing hourly idle sync, and `quiet_until` also wakes in time for the golf reminder, six hours before a tournament start. A final can be noticed up to an hour late. Sync runs `pga` in its own transaction, like the other leagues.

### Scoring and results (`api/app/golf.py`, new)

- `golf_points(pick, players, tournament) -> (cut, place, score)`: a pure function, the only place the rules above live.
- Make-the-weekend points count as soon as round 3 scores appear. Place and winning-score points count only when the tournament is final.
- Head-to-head, leaderboard and season stats for `pga` return the same shapes football returns (`HeadToHead`, `LeaderboardRow`, `WeekLine`, `SeasonStats`), so the leaderboard page needs no new query. One tournament is one `WeekLine` (season_type 2, week = ISO week). For golf, season stats mean: tournaments picked, winners called, exact winning scores.
- A tournament enters the record only if at least one of the two picked it and it has started.
- Pick rules: save and delete are refused once `now >= starts_at` or the status is not `scheduled`. The friend's pick is returned only when `now >= starts_at` and the two are friends.

### GraphQL

- `League` gains `PGA`. `headToHead`, `leaderboard`, `seasonStats` and `currentWeek` accept it.
- New: `currentTournament`, `tournament(season, week)`, `golfMatchup(friendId, season, week)`, `saveGolfPick(tournamentId, playerIds, winnerId, winningScore)`, `deleteGolfPick(tournamentId)`.
- Resolvers stay thin and each page's exact query string gets a test, as today. The full field is about 150 names, well under the 16 KB limit as a response; the save mutation sends six ids.

### Screens (`web/`)

A third **PGA** tab in `LeagueToggle` on picks, matchup and leaderboard. Names only: no ESPN images, in the web app or the store apps. Colors come from the look variables.

Picks page, before the start:

```
[ NFL ][ CFB ][ PGA ]
Sony Open in Hawaii · locks Thu 12:00 AM

Your six (4 of 6)                Winner: tap a star
 ★ Scottie Scheffler      ✕
 ☆ Rory McIlroy           ✕
 ☆ Collin Morikawa        ✕
 ☆ Xander Schauffele      ✕

Winning score  [ -14 ]

[ Search the field…        ]
 Ludvig Åberg              +
 Akshay Bhatia             +
 …

[ Save pick ]   (enabled with six players, a winner and a score)
```

- The selection lives on the page until all three parts are there; then one save. After saving, the same screen edits it. A "Remove pick" action deletes it.
- The score field must offer a keyboard with a minus key (the iPhone number pad has none). It accepts `-14`, `14`, `+3`, `0`, `E`. Above zero without a minus asks for confirmation; `0`/`E` does not.
- After the start the page is read-only and shows each of the six with made-the-weekend state, the winner's place, the real winning score and the points so far.

Matchup page for PGA:

```
Sony Open in Hawaii · Final · winner Chris Gotterup -16
                 You            @sam
Made weekend     5              4
Winner pick      Gotterup 1st +5   MacIntyre 4th +0
Winning score    -16  +3        -18  +0
Total            13             4
```

with each side's six listed underneath, a check beside those who made the weekend. Before the start, the friend's column shows nothing, exactly as football does.

### Notifications

- **Reminder (decided by Josh):** sent about six hours before the lock (around 6 PM Eastern on Wednesday), not in the last hour. It goes only to users with a device who have not picked this tournament and who either have made a golf pick before or have a friend who has picked this tournament. Same once-per-12-hours limit as football reminders.
- **Result:** one push per tournament when it goes final, to players with a device, a pick and at least one friend: title with the winner and score, body with their points against each friend (three named, the rest counted). Uses `tournaments.result_pushed_at` and respects the existing mute.

### Docs

Update `CLAUDE.md` core rules and `docs/runbook.md` (fixing a golf result by hand), and any public copy that says the app is only football.

## Calls made by Claude (not decided by Josh; correct any)

1. **Lock time is ESPN's event start, which is midnight Eastern going into Thursday**, not the literal first tee time. Josh accepted this on 2026-12-15. It is always before the first tee shot, so nothing leaks. If the pre-tournament payload turns out to carry tee times, moving the lock to the earliest one is a later change, not part of this work.
2. The main event in a two-event week is the one ESPN lists first.
3. ESPN's PGA schedule also lists a few non-standard events (fall events, Q-School). Any individual stroke-play event it lists is offered.
4. A player who makes the cut and then withdraws before round 3 scores 0 for the weekend point (no round 3 score).
5. Golf results can be up to an hour late, since golf uses the hourly sync.
6. Week labels in the leaderboard strip stay `W<n>` using the ISO week; the matchup page shows the tournament name.
7. A pick is all-or-nothing on the server.
8. Places past 3rd are stored and shown as a plain number, without a "T" for ties.
9. A player who drops out of the field before the start is hidden from the list and marked in picks that already have them.

## Left to the builder

- Exact column types, index names and the migration body.
- Whether golf results code lives in one module or two; how resolvers branch on `PGA`.
- Component breakdown and styling of the golf picks and matchup screens within the existing looks.
- The confirmation's form (native `confirm` is acceptable).
- Test fixtures: trim the captured final payloads into before-start and mid-tournament shapes, and mark those as assumed.

## Going live (decided by Josh)

The PGA tab ships visible, showing "field not out yet" until a field is loaded. During the first 2027 event week, capture a real before-start and mid-tournament payload, add them as fixtures, and fix the parser if they differ from what was assumed. Friends are told to use golf only after that check. Store app users get the tab when they update.

## Known unknowns

- When ESPN posts the field, and what the before-start and mid-tournament payloads look like. Check during the first 2027 event week and adjust the parser before relying on it. Until the field is posted the PGA tab says the field is not out yet.
