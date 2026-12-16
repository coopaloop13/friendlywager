# Pick'ems: Box Score Picks

Public name: **Pick'ems: Box Score Picks** (short: Pick'ems). The repo, Workers (`fw-*`), cookie and storage keys keep the old working name, Friendly Wager.

## What this is

A small social app for friendly, no-money pick'em between friends on NFL, college football and PGA Tour golf. Each week a user predicts final scores for the week's games, or picks players for the week's golf tournament. Friends compete 1-on-1 for bragging rights, and the app keeps every week's picks and results for history and a season leaderboard. The first release is a mobile-first web app (SvelteKit, installable as a PWA) used for testing with friends. The backend is a GraphQL API that native iOS/Android apps can use later without changes.

## Core rules

- The spread **never** affects scoring. It is display-only text.
- A pick can't be created, edited or deleted when `now >= game.kickoff_at` (server-enforced, UTC, timezone-aware).
- A friend's pick, or whether one exists, is never returned before that game's kickoff, and never to a non-friend.
- Scoring per game per pair, each player independently: 1 point for picking the actual winner; +1 for an exact score; +1 for lower closeness when both picked the winner (equal closeness → no bonus). Max 3. Closeness = `|pred_home − home| + |pred_away − away|`. Only `final` games score; a tied final scores nothing.
- Week result per pair per league: more points wins; equal is a tie; a week where neither player picked any game in that league is not counted.
- Head-to-head covers the whole season, including weeks before the friendship. The leaderboard has a card per opponent (your head-to-head record against each friend) under a standings table that ranks you and your friends only: each person's record summed against everyone else in that group, by weeks won, then point differential (level people share a rank). Never a ranking of all users.
- Leagues are `nfl`, `cfb` and `pga`. Football weeks are keyed by `(league, season, season_type, week)`. Golf has its own tables (`tournaments`, `tournament_players`, `golf_picks`, `golf_pick_players`) and code (`api/app/golf*.py`, `api/app/sync/golf*.py`); football's tables and scoring know nothing about it.
- Golf pick: one per user per tournament, saved whole: six players to make the weekend, one of the six to win, and the winning score to par (-60 to 40). Points, each player alone: +1 per picked player who makes the weekend; winner pick 1st/2nd/3rd = +5/+2/+1 (ties share the place: two tied behind the winner are both 2nd); +3 for the exact winning score. Max 14. Weekend points count once round 3 scores appear; the rest only when the tournament is `final`. In a no-cut event everyone who plays the weekend counts.
- Golf lock: a pick can't be created, changed or deleted when `now >= tournament.starts_at` or the status isn't `scheduled`. `starts_at` is ESPN's event start (midnight Eastern going into Thursday), not the first tee time. A friend's golf pick, or whether one exists, is never returned before then, and never to a non-friend.
- Golf versus a friend: more points wins the tournament, which counts as one week (season = calendar year, season_type 2, week = ISO week of the start) in the same head-to-head record and per-opponent leaderboard football uses. A tournament neither picked, or not yet started, isn't counted.
- Golf slate: every individual stroke-play event on ESPN's PGA Tour scoreboard, one per week (unique `(season, week)`; with two events the first listed is kept, the other ignored). Team events are skipped. A player once loaded is never removed. The feed has no cut, tie or withdrawn flags: made the weekend = has a round 3 score; places are worked out from scores among players who finished; a player missing from the feed before the start is marked `withdrawn` (hidden from the list, refused in a save). A withdrawn player scores 0; no substitutions.
- Golf sync and pushes: golf rides the hourly sync (a result can be an hour late); the cron also wakes 6 hours before a tournament starts to send "picks lock soon" to users with a device who haven't picked it and who have picked golf before or have a friend who picked this one (same 12-hour limit as football). One result push per tournament when it goes final (`tournaments.result_pushed_at`), same rules and mute as football's.
- Slate: all NFL games; CFB games where either team's AP rank is ≤ 25 at load time. Once loaded, a game is never removed. A game whose opponent isn't decided yet (ESPN's "TBD" team, a negative id) isn't loaded until it is.
- Handles: stored lowercase, `^[a-z0-9_]{3,20}$`, unique. Emails stored lowercase, unique.
- Sign-in is by a 6-digit code emailed to the address (10 minutes, 5 attempts, one live code per email, stored hashed). A new email picks a handle with the same code. No passwords, no invite code.
- Blocking a user removes any friendship or request between the two and silently drops that user's later requests; they are never told. Sending a request to someone you blocked unblocks them.
- At most 20 unanswered sent friend requests per user; the sender can cancel one. Handles on a short reserved/offensive list are refused at sign-up and rename.
- Abuse limits: the `fw-api` Worker allows 120 `/graphql` requests and 5 sign-in code requests per client IP per minute (429, code `RATE_LIMITED`); the web proxy passes the visitor's IP as `x-real-ip`. The API refuses bodies over 16 KB and more than 10 aliases, and has no introspection in production.
- Invite links: `/add/<handle>`. Logged out, the handle is kept in `sessionStorage` through sign-in; the request is only ever sent by a tap on that page, never by opening the link.
- Public pages (no login): `/`, `/login`, `/terms`, `/privacy`. No money, no prizes; minimum age 13. The contact and report address is `SUPPORT` in `web/src/lib/site.ts`.
- Store apps: the same web app in a Capacitor shell (`web/ios`, `web/android`, app id `cc.sportspicks.app`). Build with `npm run build:app` in `web/` (static build + `cap sync`). In the shell, `web/src/lib/native.ts` sends requests straight to `api.pickem.cc` with the session token (kept in device preferences) as a bearer token; the API allows only the shell origins by CORS. The shell shows team abbreviations, never ESPN logos.
- Reminders: the sync cron pushes "picks lock soon" to users with a registered device and an unpicked game kicking off within the hour, at most once per 12 hours per user. `Notifier` is injected like `EmailSender`; the real one is Firebase Cloud Messaging (project `sportspicks-1c8fe`), used when the Worker secret `FCM_SERVICE_ACCOUNT` (the service account JSON) is set, otherwise pushes are only logged. The app registers its device in `web/src/lib/push.ts` after sign-in. After a fresh clone run `npm run build:app` before opening the native projects; Android builds need JDK 21.
- Looks: two, Backyard (default, light) and Section 112 (dark), chosen in Settings and kept on the device (`localStorage` `fw_look`, `web/src/lib/look.ts`). Each is one block of CSS variables in `web/src/routes/+layout.svelte`; components use only those variables, never literal colors. `app.html` sets the look before first paint.
- Result pushes: the same cron tells each player with a device, a pick on the game and at least one friend when a game goes final: the score, and their points against each friend for it (3 friends named, the rest counted). Games that go final in the same run share one push. Each game is announced once (`games.result_pushed_at`, set even if a push fails); a player with no pick or no friends gets nothing, nor does one who muted them in Settings (`users.result_pushes`; pick reminders are not affected).
- Recent games: tapping a team on a picks card shows its last 4 finished games before that game (`recentGames`, from ESPN's team schedule; a bottom sheet on phones and in the store apps, a panel beside the name from 640px). The API keeps each team's schedule in memory until that team's next game asks for it (so, until the week rolls), shared by all users; an ESPN failure only affects the popup.
- Deleting an account removes the user, their picks and their friendships for good; their friends lose that history too.
- Auth cookie `fw_session`: HttpOnly, SameSite=Lax, Secure when `COOKIE_SECURE=true`. The same JWT is accepted as `Authorization: Bearer <token>`.
- Development principles: **TDD** (a failing test first in every task), **SOLID** (services depend on injected `Clock`, `ScoreboardClient`, `EmailSender`, and `AsyncSession`, never on concrete globals), **ACID** (integrity in Postgres constraints; every multi-step write in one transaction).
- Local lifecycle: `docker compose up --build` and `docker compose down -v`.
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Anti-goals

- The spread affecting scoring in any way. The spread is shown for information only.
- A user seeing a friend's pick for a game before that game kicks off, or a friend's golf pick before the tournament starts.
- A pick being created or changed after kickoff, or a golf pick after the tournament starts.
- Losing historical picks or results (the one exception: a user deleting their own account).

## Principles

- TDD first: a failing test before any implementation.
- SOLID: inject `Clock`, `ScoreboardClient`, `EmailSender`, `Notifier`, `AsyncSession`; no concrete globals.
- GraphQL: resolvers stay thin (args → one service call → GraphQL type). Each field returns only what its screen needs. Pages query only the fields they render, so responses stay small. Sibling fields share one `AsyncSession` and are serialized by `Context.db_lock` in `DomainErrors.resolve`; never run concurrent session work (e.g. `asyncio.gather`). Each page's exact query string gets a test.
- ACID: integrity lives in Postgres constraints; multi-step writes use one transaction.

## Commands

- `docker compose up --build`
- `docker compose down -v`
- `docker compose run --rm api pytest`
- `docker compose run --rm web npm test`

## Deploy

API: Cloudflare Worker `fw-api` (`deploy/api-worker`, serves `api.pickem.cc`; `api.sportspicks.cc` still serves for store app builds from before the move) fronting a container built from `api/Dockerfile`; a 5-minute cron calls `/internal/sync` (also keeps the container from sleeping; a container cold start is ~2 minutes of 500s). The sync only uses Postgres around games (70 minutes before a kickoff until all are over) and otherwise once an hour, so the Neon compute can suspend in between; see `quiet_until` in `api/app/sync/service.py`. Web: Cloudflare Worker `fw-web` with static assets (`web/`, serves `pickem.cc`, `API_URL=https://api.pickem.cc`; it forwards `www.pickem.cc` and the old `sportspicks.cc` there in `web/src/hooks.server.ts`). Domains `pickem.cc` and `sportspicks.cc` live on the user's Cloudflare account.

1. Confirm `npx wrangler whoami` shows the intended Cloudflare account (see your notes; never commit emails or account_id).
2. Create a Neon database. `DATABASE_URL` must be `postgresql+asyncpg://USER:PASS@HOST/DB?ssl=require` (asyncpg scheme, TLS required).
3. Migrations: none to run by hand. The container runs `alembic upgrade head` on every start (optional manual run: `DATABASE_URL=... alembic upgrade head` from `api/`).
4. In `deploy/api-worker`, `npm i`, then `npx wrangler secret put` for each of `DATABASE_URL`, `SESSION_SECRET` (>=32 chars), `SYNC_SECRET` (>=16 chars), `EMAIL_API_TOKEN` (Cloudflare API token with Email Sending permission) and `CLOUDFLARE_ACCOUNT_ID`. Sign-in codes are sent from `signin@pickem.cc` through Cloudflare Email Service (`npx wrangler email sending enable pickem.cc`); without the two email secrets the code is only written to the container log and nobody can sign in. Generate SESSION_SECRET and SYNC_SECRET with `openssl rand -base64 48`. The first `secret put` before the first deploy will offer to create the Worker; accept.
5. `npx wrangler deploy` in `deploy/api-worker` (needs Docker running; builds the image with the Dockerfile default `INSTALL_DEV=0`). Allow a few minutes for container provisioning.
6. Web: `cd web && npm run build && npx wrangler deploy`. If host Node fails the engine check, build in Docker (`docker compose run --rm --no-deps web npm run build`) and run `npx wrangler deploy` from `web/` on the host; the container has no Cloudflare login.
7. Dry runs: `npx wrangler deploy --dry-run` in either directory.
8. iOS app: `npm run testflight` in `web/` builds the app and uploads it to TestFlight (Xcode must be signed in to the team in the project; the build number is the upload time). Testers get it from the TestFlight app after Apple processes it.
9. Rotating a secret (`wrangler secret put`): the running container keeps its old env until the image changes; it only picks up the new value on a new image rollout or after it idles out (10m with no requests, but the 5-minute cron usually keeps it awake).

## Pointers

- Runbook (health check, fixing a score): `docs/runbook.md`
- Spec: `docs/superpowers/specs/2026-10-19-friendly-wager-design.md`; PGA picks: `docs/superpowers/specs/2026-12-15-pga-golf-design.md`
- Plan: `docs/superpowers/plans/2026-10-19-friendly-wager.md`
