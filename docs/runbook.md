# Runbook

## Is it healthy?

`GET https://api.pickem.cc/health` answers 200 `{"ok": true}` only when Postgres answers and every league's
feed was fetched in the last 90 minutes. Otherwise it answers 503 with `{"ok": false, "stale": ["cfb"]}`.
Point an uptime monitor at it, checking no more often than hourly: every check wakes the Neon compute.

The cron runs every 5 minutes but only uses the database around games: from 70 minutes before a kickoff until
every game is over, and otherwise once an hour. In between it answers `{"quiet_until": ...}` without a query,
so the Neon compute can suspend (the free plan's 100 CU-hours a month do not cover always-on).

The 5-minute cron fails loudly (Worker logs, `sync failed: 502 {"nfl": 12, "cfb": null}`) when a league's fetch or
parse breaks. The other league is still saved. `null` marks the league that failed; the traceback is in the
container log.

## Fix a wrong final score

Results are computed on read from `games`, so correcting the row corrects every matchup, head-to-head and
leaderboard at once. Nothing else needs re-running.

```sql
-- find it
SELECT id, external_id, away_abbr, away_score, home_abbr, home_score, status
FROM games WHERE league = 'nfl' AND season = 2026 AND season_type = 2 AND week = 11;

-- fix it
UPDATE games SET home_score = 27, away_score = 24, status = 'final', updated_at = now()
WHERE id = '<game id>';
```

The next sync overwrites the row with whatever the feed says, so this only sticks once the feed is right or has
stopped returning that week (it returns the current week, plus the previous week once at rollover).

## Fix a golf result

Golf points are computed on read from `tournaments` and `tournament_players`, so correcting those rows is all it takes. A tournament that is `final` is not fetched again, so a manual fix stays.

```sql
SELECT id, name, season, week, status, winning_score FROM tournaments ORDER BY starts_at DESC LIMIT 5;
SELECT name, score, made_cut, position FROM tournament_players
WHERE tournament_id = '<id>' ORDER BY position NULLS LAST, score LIMIT 20;

-- the tournament: status and the winner's score to par
UPDATE tournaments SET status = 'final', winning_score = -16, updated_at = now() WHERE id = '<id>';
-- a player: made the weekend, and finishing place (1 = winner; ties share a place; null for anyone who didn't finish)
UPDATE tournament_players SET made_cut = true, position = 2 WHERE tournament_id = '<id>' AND name = 'Ryan Gerard';
```

A tournament still `scheduled` or `in_progress` is overwritten by the next hourly sync, so fix those only after setting the status to `final`. The result push goes out once, when the cron first sees `final` with a winning score; to stop a push for a hand-finished tournament, also set `result_pushed_at = now()`.

To load or reload a tournament the cron missed (it only goes back 10 days), there is no command yet: insert it by hand or widen `ABANDONED` in `api/app/sync/golf.py`.
