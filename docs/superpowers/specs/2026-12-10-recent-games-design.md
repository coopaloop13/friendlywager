# Recent games popup: design

## Intent

Help a user decide on a score. On the picks page, tapping a team on a game card shows that team's 4 most recent finished games: win or loss, final score, opponent, home or away, date.

## Goals, non-goals, anti-goals

- Goals: works for every team on the slate, including unranked CFB opponents; one shared cache for all users; nothing new to install.
- Non-goals: quarter-by-quarter scores, averages, last season's games, the matchup or leaderboard pages, hover.
- Anti-goals: the API becoming an open ESPN proxy; ESPN being down breaking picks; ESPN logos in the store apps; literal colors in the component.

## Approaches

1. **Fetch on tap, cache in the API's memory (picked).** Least code, only fetches teams someone taps. First tap per team per week waits on ESPN.
2. Sync cron pre-loads every slate team into Postgres. Instant popup, but about 100 large fetches per refresh, a new table and more cron logic.
3. Browser calls ESPN directly. 330-570 KB per tap on a phone, may not work in the store apps. Ruled out.

Josh picked 1, with the cache kept until the league's next week starts instead of for an hour.

## Design

### Data

- Migration `0011`: `games.home_team_id`, `games.away_team_id` (nullable strings, ESPN's `team.id`). `parse_scoreboard` reads them and the existing upsert fills them, so current rows get them on the next sync.
- ESPN: `GET {BASE}/{nfl|college-football}/teams/{id}/schedule` with `season=<year>` (regular season), plus `seasontype=3` (playoffs, bowls) only when the tapped game is itself a postseason game. Verified live 2026-12-10: `events[].date`, `competitions[0].status.type.state`, `competitors[].{homeAway, team.id, team.abbreviation, team.displayName, score.value, winner}`.
- `ScoreboardClient` gains `fetch_schedule(league, team_id, season_type)`. A pure `parse_schedule(team_id, payload)` returns the team's finished games (status name `STATUS_FINAL` only, so canceled games are left out; date, opponent name and abbreviation, home or away, both scores).

### API

- Query `recentGames(gameId: ID!, home: Boolean!): [RecentGame!]!`, login required. The server reads the team id from our own game row, so a client can only ask about teams on the slate.
- Returns the team's last 4 finished games **that kicked off before the tapped game**, newest first. Fewer than 4 early in the season; empty if the game has no team id yet.
- `RecentGame`: `kickoffAt`, `opponentName`, `opponentAbbr`, `home`, `teamScore`, `opponentScore`. The page works out W/L/T from the scores.
- Cache: one dict in the container, keyed `(league, team_id)`, holding the id of the game it was fetched for and the team's parsed finished games. A request for a different game of that team refetches and replaces it. A team plays once a week, so the cache clears itself when the week rolls, with no weekday rules in our code, and every user reads the same entry. (Keyed by game and not by week number because ESPN files a whole CFB postseason under one week.) Failed fetches are not cached. The request gives its database connection back before calling ESPN, and the call times out after 6 seconds.
- ESPN failure: the existing `Unavailable` error (code `UNAVAILABLE`); the popup shows "Couldn't load recent games."

Josh's cache rule and the "before the tapped game" filter go together: the list for a game is the same on Thursday and on Sunday night, so a week-long cache is never stale for the game it is shown on.

Known ceilings, by choice:
- The cache is lost when the container restarts or a deploy rolls out; the next tap per team refetches.
- A makeup game from an earlier week that finishes after the week rolled would be missing until the next week.

### Web

- `GameCard.svelte`: each team name in the two team rows becomes a button (44px tall, visible focus ring, `aria-haspopup="dialog"`).
- New `RecentGames.svelte`: one native `<dialog>` opened with `showModal()`, which gives focus trap, Escape and backdrop for free. Clicking the backdrop closes it.
  - Under 640px wide and in the store apps: a bottom sheet (full width, slides up, respects `safe-area-inset-bottom`).
  - 640px and up: a small popover placed next to the tapped team name, no dimming.
  - Motion is off under `prefers-reduced-motion`.
- Rows: `W 17-10  at LAR  Dec 4`. W/L/T uses `--good` and existing ink variables; scores use `--num`. Opponents are abbreviations with the full name as the accessible label, so no logos are needed anywhere.
- States: spinner while loading, "No games yet this season", the error line above.
- The page keeps answers for the session in a small map keyed `gameId:side`, so reopening is instant.
- `web/src/lib/picks.ts` holds the query string and a pure `outcome(teamScore, opponentScore)` helper.

### Tests (each written first)

- `parse_scoreboard` returns team ids; the sync stores them.
- `parse_schedule` against trimmed real payloads for NFL and CFB: finished games only, correct side and scores.
- `recentGames`: last 4 before kickoff, newest first; logged out is refused; second call in the same week does not hit ESPN; a new week does; ESPN failure gives `UNAVAILABLE` and is not cached; missing team id gives an empty list.
- The page's exact query string; `outcome`.
- The popup itself is checked by hand in a browser in both looks and at phone and desktop widths: the web tests are plain TypeScript, and a component test would need a new test library.

## Left to the builder

Exact spacing, the popover's edge-of-screen placement, and the trimmed fixture files.
