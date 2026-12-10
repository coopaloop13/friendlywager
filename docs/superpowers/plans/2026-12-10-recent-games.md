# Recent Games Popup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tapping a team on a picks-page game card shows that team's last 4 finished games before this game.

**Architecture:** The sync stores ESPN's team id on each game. A new GraphQL query `recentGames(gameId, home)` fetches the team's ESPN schedule, trims it, and keeps it in the API container's memory until a game from a newer week asks. The web app shows the rows in one native `<dialog>`: a bottom sheet on phones and in the store apps, an anchored popover from 640px up.

**Tech Stack:** FastAPI, Strawberry GraphQL, SQLAlchemy async, Alembic, httpx; SvelteKit (Svelte 5 runes), vitest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-10-recent-games-design.md`

## Global Constraints

- TDD: every task starts with a failing test.
- No new dependencies in `api/` or `web/`.
- Components use only the CSS variables from `web/src/routes/+layout.svelte`; no literal colors.
- No ESPN logos in the popup (it shows abbreviations only, on web and in the store apps).
- Resolvers stay thin: args, one service call, GraphQL type. No `asyncio.gather` on the session.
- The client never sends an ESPN team id; the server reads it from our own game row.
- An ESPN failure must never affect picks; it surfaces as `Unavailable` (code `UNAVAILABLE`) on this query only.
- Run tests with `docker compose run --rm api pytest` and `docker compose run --rm web npm test -- --run`.
- Work on a branch `recent-games`, not `main`. Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A canceled or postponed game on ESPN's schedule (state `post`, no score) must be left out, not crash or show as 0-0. Test in Task 2.
2. A tied final shows `T`, not `L`. Tests in Task 2 (parse keeps it) and Task 4 (`outcome`).
3. A game row with no team id yet (loaded before the migration, not yet re-synced) returns an empty list without calling ESPN. Test in Task 3.
4. A malformed or unknown `gameId` gives `NOT_FOUND`, not a 500. Test in Task 3.
5. A slow answer for one team must not appear in the popup after the user has opened another team. Guard in Task 4 Step 5, checked by hand in Step 7.

---

### Task 1: Store ESPN team ids on games

**Files:**
- Create: `api/alembic/versions/0011_team_ids.py`
- Modify: `api/app/models.py` (class `Game`), `api/app/sync/espn.py` (`GameData`, `parse_scoreboard`, module docstring)
- Test: `api/tests/test_espn.py`, `api/tests/test_sync.py`

**Interfaces:**
- Produces: `Game.home_team_id: str | None`, `Game.away_team_id: str | None`; `GameData.home_team_id: str | None`, `GameData.away_team_id: str | None` (ESPN `competitors[].team.id`, as a string).

- [ ] **Step 1: Write the failing tests**

In `test_espn.py`, using the real fixture:

```python
def test_team_ids_parsed():
    _, games = parse_scoreboard("nfl", load("espn_nfl.json"))
    assert all(g.home_team_id and g.home_team_id.isdigit() for g in games)
    assert all(g.away_team_id and g.away_team_id.isdigit() for g in games)
    assert games[0].home_team_id != games[0].away_team_id
```

Add `"id"` to neither side of the hand-built `event()` helper, and assert `parse_scoreboard("nfl", payload(event()))[1][0].home_team_id is None` (a missing id must not raise).

In `test_sync.py`, after an existing sync-of-fixture test's sync call, add a test that every stored `Game` has non-null `home_team_id` and `away_team_id`.

- [ ] **Step 2: Run and see them fail**

Run: `docker compose run --rm api pytest tests/test_espn.py tests/test_sync.py -q`
Expected: FAIL, `GameData` has no attribute `home_team_id`.

- [ ] **Step 3: Implement**

- Migration `0011` (`down_revision = "0010"`): add nullable `String` columns `home_team_id`, `away_team_id` to `games`; downgrade drops them.
- `Game`: two `Mapped[str | None]` columns.
- `GameData`: the two fields after `away_logo`. `parse_scoreboard` fills them with `str(team["id"]) if team.get("id") else None`. `_upsert` already writes every `GameData` field, so no sync change.
- Add `team.id` to the field list in the `espn.py` docstring.

- [ ] **Step 4: Run the whole API suite**

Run: `docker compose run --rm api pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit** `feat: games keep ESPN's team ids`

---

### Task 2: Parse and fetch a team's schedule

**Files:**
- Modify: `api/app/sync/espn.py`
- Create: `api/tests/fixtures/espn_schedule_nfl.json`, `api/tests/fixtures/espn_schedule_cfb.json`
- Test: `api/tests/test_espn.py`

**Interfaces:**
- Produces:
  ```python
  @dataclass(frozen=True)
  class TeamGame:
      kickoff_at: datetime
      opponent_name: str
      opponent_abbr: str
      home: bool          # the team was the home side
      team_score: int
      opponent_score: int

  def parse_schedule(team_id: str, payload: dict) -> list[TeamGame]   # finished games, oldest first
  class ScoreboardClient(Protocol):   # gains
      async def fetch_schedule(self, league: str, team_id: str, season: int, season_type: int) -> dict: ...
  ```

- [ ] **Step 1: Make the fixtures**

Fetch `https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/12/schedule?season=2026` and `.../college-football/teams/12/schedule?season=2026`. Keep only `events[]` with `id`, `date`, and `competitions[0].{status.type.{state,name}, competitors[].{homeAway, score, team.{id,abbreviation,displayName}}}`; write as the two fixture files (a few KB each). Verified shape, 2026-12-10: `score` is `{"value": 17.0, "displayValue": "17"}` on finished games and absent on scheduled ones.

- [ ] **Step 2: Write the failing tests**

```python
def test_schedule_keeps_only_finals_oldest_first():
    games = parse_schedule("12", load("espn_schedule_nfl.json"))
    assert games and games == sorted(games, key=lambda g: g.kickoff_at)
    last = games[-1]   # KC 17, at LAR 10, 2026-12-04
    assert (last.opponent_abbr, last.home, last.team_score, last.opponent_score) == ("LAR", False, 17, 10)
    assert last.opponent_name == "Los Angeles Rams" and last.kickoff_at.tzinfo is not None

def test_schedule_cfb_home_side():
    g = parse_schedule("12", load("espn_schedule_cfb.json"))[-1]   # ARIZ 42, vs ASU 21
    assert (g.opponent_abbr, g.home, g.team_score, g.opponent_score) == ("ASU", True, 42, 21)

def test_schedule_skips_unplayed_and_canceled():
    # build two events by hand: one {"state": "pre", "name": "STATUS_SCHEDULED"} with no score,
    # one {"state": "post", "name": "STATUS_CANCELED"} with no score; plus one tied STATUS_FINAL 20-20
    games = parse_schedule("12", {"events": [scheduled, canceled, tied]})
    assert [(g.team_score, g.opponent_score) for g in games] == [(20, 20)]

def test_schedule_empty_payload():
    assert parse_schedule("12", {}) == []
```

- [ ] **Step 3: Run and see them fail**

Run: `docker compose run --rm api pytest tests/test_espn.py -q`
Expected: FAIL, cannot import `parse_schedule`.

- [ ] **Step 4: Implement**

- `parse_schedule`: keep events whose `competitions[0].status.type.name == "STATUS_FINAL"`; the team is the competitor whose `team.id == team_id`; scores are `int(score["value"])`. Skip any event that lacks the team, the opponent or either score.
- `EspnClient.fetch_schedule`: `GET {BASE}/{nfl|college-football}/teams/{team_id}/schedule` with params `season` and `seasontype`; `raise_for_status`; return JSON. Add the path names next to `URLS`.
- Add the schedule field paths to the module docstring.

- [ ] **Step 5: Run** `docker compose run --rm api pytest tests/test_espn.py -q` — Expected: PASS.

- [ ] **Step 6: Commit** `feat: read a team's finished games from ESPN's schedule`

---

### Task 3: `recentGames` query with the week-long cache

**Files:**
- Create: `api/app/recent.py`, `api/tests/test_recent.py`
- Modify: `api/app/gql/schema.py` (`Context`, `get_context`, new type and field), `api/app/main.py` (`create_app`), `api/app/sync/espn.py` (export a context manager)

**Interfaces:**
- Consumes: `TeamGame`, `parse_schedule`, `ScoreboardClient.fetch_schedule` (Task 2); `Game.home_team_id` / `away_team_id` (Task 1).
- Produces:
  ```python
  # app/sync/espn.py
  open_espn = contextlib.asynccontextmanager(get_scoreboard_client)   # () -> async context manager of ScoreboardClient

  # app/recent.py
  Cache = dict[tuple[str, str], tuple[tuple[int, int, int], list[TeamGame]]]   # (league, team_id) -> ((season, season_type, week), games)
  async def recent_games(session: AsyncSession, open_client, cache: Cache, game_id: str, home: bool) -> list[TeamGame]
  ```
  GraphQL: `recentGames(gameId: ID!, home: Boolean!): [RecentGame!]!` with `RecentGame { kickoffAt: DateTime! opponentName: String! opponentAbbr: String! home: Boolean! teamScore: Int! opponentScore: Int! }`.
- App state: `app.state.open_espn = open_espn` and `app.state.recent_cache = {}` set in `create_app`; `Context` gains `open_espn` and `recent_cache`, filled in `get_context` from `request.app.state`.

- [ ] **Step 1: Write the failing tests** in `test_recent.py`

Reuse `gql` from `test_auth`, `make_user` from `test_friends` and `mkgame` from `test_picks` (pass `home_team_id="12"`, `away_team_id="14"`, `season=2026`, `season_type=2`, `week=14`, kickoff `2026-12-13T18:00Z`). A `FakeEspn` records calls and returns a payload of 6 hand-built finals for team 12 dated Nov 1, 8, 15, 22, 29 and Dec 20 (the last one is after kickoff); install it with `client._transport.app.state.open_espn = lambda: ctx(fake)` where `ctx` is a tiny `asynccontextmanager` yielding the fake.

```python
Q = "query($g:ID!,$h:Boolean!){recentGames(gameId:$g,home:$h){kickoffAt opponentName opponentAbbr home teamScore opponentScore}}"
```

- `test_last_four_before_kickoff_newest_first`: 4 rows, dates Nov 29, 22, 15, 8; the Dec 20 game is absent.
- `test_requires_login`: no session → error code `UNAUTHENTICATED`, ESPN not called.
- `test_second_call_same_week_uses_cache`: two calls, `len(fake.calls) == 1`.
- `test_shared_across_games_and_users`: a second user asks about another game in week 14 where team 12 is the away side → still 1 call.
- `test_new_week_refetches`: a week-15 game for team 12 → 2 calls; a week-14 call afterwards → 3 calls (entry was replaced, not kept beside).
- `test_regular_season_fetches_one_feed`: `fake.calls == [("nfl", "12", 2026, 2)]`.
- `test_postseason_fetches_both_feeds`: game with `season_type=3` → calls for season types 2 and 3, rows merged in date order.
- `test_espn_failure_is_unavailable_and_not_cached`: fake raises `httpx.HTTPError` once → code `UNAVAILABLE`; next call succeeds and fetches.
- `test_no_team_id_is_empty`: game with `home_team_id=None` → `[]`, ESPN not called.
- `test_unknown_or_malformed_game`: a random UUID and `"nope"` → code `NOT_FOUND`.

- [ ] **Step 2: Run and see them fail**

Run: `docker compose run --rm api pytest tests/test_recent.py -q`
Expected: FAIL, unknown field `recentGames`.

- [ ] **Step 3: Implement `app/recent.py`**

`recent_games`: parse `game_id` as a UUID (`ValueError` → `NotFound("No such game")`); load the `Game` (`None` → `NotFound`); pick the side's team id (`None` → `[]`). Week key is `(game.season, game.season_type, game.week)`. If `cache[(league, team_id)]` holds that key, use it. Otherwise open the client, fetch season type 2, and also 3 when `game.season_type == 3`; `parse_schedule` each; sort by `kickoff_at`; store under the key (replacing any older entry). Wrap the fetch and parse in `except (httpx.HTTPError, KeyError, ValueError, TypeError)` → `raise Unavailable("Couldn't load recent games.")`. Return the last 4 with `kickoff_at < game.kickoff_at`, newest first.

Leave this comment on the cache: `# ponytail: per-container dict, lost on restart; two first taps at once both fetch. Move to Postgres if that matters.`

- [ ] **Step 4: Wire it up**

`open_espn` in `espn.py`; state in `create_app`; the two `Context` fields; the `RecentGame` type; the `recent_games` field on `Query` (`require_user`, one service call, map to `RecentGame`).

- [ ] **Step 5: Run the whole API suite**

Run: `docker compose run --rm api pytest -q`
Expected: all pass.

- [ ] **Step 6: Commit** `feat: recentGames returns a team's last four, cached until the week rolls`

---

### Task 4: The popup on the picks page

**Files:**
- Create: `web/src/lib/RecentGames.svelte`
- Modify: `web/src/lib/picks.ts`, `web/src/lib/picks.test.ts`, `web/src/lib/GameCard.svelte`, `CLAUDE.md`

**Interfaces:**
- Consumes: the `recentGames` query (Task 3).
- Produces, in `picks.ts`:
  ```ts
  export type RecentGame = { kickoffAt: string; opponentName: string; opponentAbbr: string; home: boolean; teamScore: number; opponentScore: number };
  export const RECENT_QUERY = `query($g: ID!, $h: Boolean!) { recentGames(gameId: $g, home: $h) { kickoffAt opponentName opponentAbbr home teamScore opponentScore } }`;
  export const outcome = (teamScore: number, opponentScore: number): 'W' | 'L' | 'T'
  ```
- `RecentGames.svelte` exports `open(gameId: string, home: boolean, teamName: string, anchor: HTMLElement): void`; `GameCard` holds one instance with `bind:this`.

- [ ] **Step 1: Write the failing tests** in `picks.test.ts`

```ts
test('recent games query asks only for what the popup shows', () => {
	expect(RECENT_QUERY).toBe('query($g: ID!, $h: Boolean!) { recentGames(gameId: $g, home: $h) { kickoffAt opponentName opponentAbbr home teamScore opponentScore } }');
});
test('outcome', () => {
	expect([outcome(17, 10), outcome(10, 17), outcome(20, 20)]).toEqual(['W', 'L', 'T']);
});
```

- [ ] **Step 2: Run and see them fail**

Run: `docker compose run --rm web npm test -- --run src/lib/picks.test.ts`
Expected: FAIL, `RECENT_QUERY` is not exported.

- [ ] **Step 3: Add the type, query and `outcome` to `picks.ts`; run again** — Expected: PASS.

- [ ] **Step 4: Team names become buttons in `GameCard.svelte`**

In the two `.team` rows only, wrap the existing `.name` content in `<button type="button" class="name" aria-haspopup="dialog" aria-label="{name}: last 4 games">` calling `recent.open(game.id, isHome, name, event.currentTarget)`. Reset the global button look (no background, border or shadow; inherit font and color; left-aligned), keep `min-height: 44px`, and add a dotted underline in `var(--muted)` on the team name so it reads as tappable. The score inputs below are unchanged.

- [ ] **Step 5: Build `RecentGames.svelte`**

- One `<dialog>` opened with `showModal()`; `aria-labelledby` on its heading `{teamName} · last 4`; a close button (`aria-label="Close"`, 44px); a click on the dialog element itself (the backdrop) closes it.
- State: `rows: RecentGame[] | null`, `error: string`, plus a module-level `Map<string, RecentGame[]>` keyed `${gameId}:${home}` so reopening is instant. Fetch with `gql(RECENT_QUERY, { g, h }, fetch, { quiet: true })`. Keep a request counter and ignore an answer that is not for the latest `open()` call.
- Body: `Spinner` while loading; `Couldn't load recent games.` on error; `No games yet this season.` for an empty list; otherwise a list, one row per game: outcome letter, `teamScore–opponentScore`, `vs`/`at`, `<abbr title={opponentName}>{opponentAbbr}</abbr>`, date as `toLocaleDateString(undefined, { month: 'short', day: 'numeric' })`.
- Style with variables only: `--surface`, `--line`, `--radius`, `--ink`, `--muted`, `--num` for scores, `--good` for `W`, `--muted` for `L` and `T` (the letter carries the meaning, color is extra).
- Under 640px, and always when `isNative()`: bottom sheet. `margin: auto 0 0`, `width: 100%`, `max-width: none`, top corners rounded, `padding-bottom: max(1rem, env(safe-area-inset-bottom))`, slide up 200ms, backdrop dimmed.
- From 640px (web only): popover. `position: fixed`, width 20rem, `::backdrop` transparent, placed from `anchor.getBoundingClientRect()`: below the anchor, flipped above when it would pass the viewport bottom, clamped 8px inside the left and right edges.
- `@media (prefers-reduced-motion: reduce)`: no animation.

- [ ] **Step 6: Type check**

Run: `docker compose run --rm web npm run check`
Expected: 0 errors.

- [ ] **Step 7: Check by hand in a browser** (`docker compose up --build`, sign in, open the picks page)

In both looks (Backyard and Section 112, switched in Settings), at 390px and at 1280px wide:
- tapping each team opens its own list; Escape, the close button and a click outside all close it, and focus returns to the team button;
- the last card on the page opens its popover above, not off-screen;
- Tab reaches the team buttons with a visible focus ring;
- with the API stopped, the popup shows the error line and saving a pick shows its own usual error;
- opening team A then quickly team B shows team B's rows.

- [ ] **Step 8: Record the rule in `CLAUDE.md`**

Add to Core rules: `- Recent games: tapping a team on a picks card shows its last 4 finished games before that game (\`recentGames\`, from ESPN's team schedule). The API keeps each team's schedule in memory until a game from a newer week asks for it; an ESPN failure only affects the popup.`

- [ ] **Step 9: Run both suites, then commit** `feat: tap a team to see its last four games`

Run: `docker compose run --rm api pytest -q` and `docker compose run --rm web npm test -- --run`
Expected: all pass.
