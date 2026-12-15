<script lang="ts">
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { fresh, gql, remember } from '#lib/gql.js';
	import {
		GAME_FIELDS,
		fmtKickoff,
		isLocked,
		leagueFrom,
		teamLabel,
		type GameView,
		type PickView,
		type WeekView
	} from '#lib/picks.js';
	import GolfMatchup from '#lib/GolfMatchup.svelte';
	import LeagueToggle from '#lib/LeagueToggle.svelte';
	import TeamMark from '#lib/TeamMark.svelte';

	type MG = { game: GameView; mine: PickView | null; theirs: PickView | null; myPoints: number; theirPoints: number };
	type M = { games: MG[]; myPoints: number; theirPoints: number };
	type H = { pointsFor: number; pointsAgainst: number; weeksWon: number; weeksLost: number; weeksTied: number };

	const friendId = $derived(page.params.friendId ?? "");
	const league = $derived(leagueFrom(page.url.searchParams));
	let wk = $state<WeekView | null>(null);
	let friend = $state('');
	const me = $derived(page.data.user?.handle ?? '');
	let m = $state<M | null>(null);
	let h = $state<H | null>(null);
	let now = $state(new Date());
	onMount(() => {
		const t = setInterval(() => (now = new Date()), 30_000);
		return () => clearInterval(t);
	});
	let loading = $state(true);
	let error = $state('');

	const MATCHUP = `query($f: ID!, $l: League!, $s: Int!, $t: Int!, $w: Int!) {
		matchup(friendId: $f, league: $l, season: $s, seasonType: $t, week: $w) {
			myPoints theirPoints games { mine { home away } theirs { home away } myPoints theirPoints game { ${GAME_FIELDS} } } } }`;

	let token = 0; // only the latest request may apply its result
	// false while a kept copy is on screen unconfirmed: it may predate a kickoff, so a missing pick isn't "no pick" yet
	let confirmed = $state(false);

	const week = async (l: typeof league, w: WeekView, f: string, quiet: boolean) => {
		const [d, hh] = await Promise.all([
			gql<{ matchup: M }>(MATCHUP, { f, l, s: w.season, t: w.seasonType, w: w.week }, fetch, { quiet }),
			gql<{ headToHead: H }>(
				'query($f: ID!, $l: League!, $s: Int!) { headToHead(friendId: $f, league: $l, season: $s) { pointsFor pointsAgainst weeksWon weeksLost weeksTied } }',
				{ f, l, s: w.season },
				fetch,
				{ quiet }
			)
		]);
		return { m: d.matchup, h: hh.headToHead };
	};

	// what the page opens on: the current week against this friend
	type Landing = { wk: WeekView | null; friend: string; m: M | null; h: H | null };

	async function landing(l: typeof league, f: string, quiet: boolean): Promise<Landing> {
		const d = await gql<{ currentWeek: WeekView | null; friends: { id: string; handle: string }[] }>(
			'query($l: League!) { currentWeek(league: $l) { league season seasonType week } friends { id handle } }',
			{ l },
			fetch,
			{ quiet }
		);
		const friend = d.friends.find((u) => u.id === f)?.handle ?? '';
		if (!d.currentWeek) return { wk: null, friend, m: null, h: null };
		return { wk: d.currentWeek, friend, ...(await week(l, d.currentWeek, f, quiet)) };
	}

	async function loadWeek(l: typeof league, w: WeekView, f: string) {
		const mine = ++token;
		wk = w;
		m = null;
		loading = true;
		error = '';
		try {
			const d = await week(l, w, f, false);
			if (mine !== token) return;
			m = d.m;
			h = d.h;
			confirmed = true;
		} catch (e) {
			if (mine === token) error = (e as Error).message;
		} finally {
			if (mine === token) loading = false;
		}
	}

	$effect(() => {
		const l = league;
		const f = friendId;
		const mine = ++token;
		if (l === 'PGA') {
			// golf has its own screen and queries (GolfMatchup); nothing of football's stays behind
			wk = m = h = null;
			error = '';
			return;
		}
		const key = `matchup:${page.data.user?.id}:${f}:${l}`;
		const show = (v: Landing) => {
			if (mine !== token) return;
			({ wk, friend, m, h } = v);
			loading = false;
		};
		wk = m = h = null;
		error = '';
		loading = true;
		confirmed = false;
		// scores only move while games are on: show the last copy at once, refresh quietly.
		// Only this opening view is kept; other weeks are fetched as you step to them.
		fresh(key, (quiet) => landing(l, f, quiet), show)
			.then(() => mine === token && (confirmed = true))
			.catch((e) => {
				if (e.code === 'FORBIDDEN') {
					// no longer friends: their picks leave the screen and the device
					show({ wk: null, friend: '', m: null, h: null });
					remember(key, null);
				}
				if (mine === token) error = e.message;
			})
			.finally(() => {
				if (mine === token) loading = false;
			});
	});

	function step(d: number) {
		if (wk && wk.week + d >= 1) return loadWeek(league, { ...wk, week: wk.week + d }, friendId);
	}

</script>

{#snippet line(g: GameView, away: number, home: number)}
	<TeamMark logo={g.awayLogo} abbr={g.awayAbbr} name={g.awayName} size={20} />
	{away} –
	<TeamMark logo={g.homeLogo} abbr={g.homeAbbr} name={g.homeName} size={20} />
	{home}
{/snippet}

<p><a href="/friends">← Friends</a></p>
<h1>{#if friend}@{me} vs. @{friend} {/if}Matchup</h1>
<LeagueToggle {league} />
{#if league === 'PGA'}
	<GolfMatchup {friendId} onfriend={(handle) => (friend = handle)} />
{:else}
{#if error}<p class="error" role="alert">{error}</p>{/if}

{#if !wk}
	{#if !loading}<p>No games loaded yet.</p>{/if}
{:else}
	<div class="weeks">
		<button onclick={() => step(-1)} disabled={wk.week <= 1} aria-label="Previous week">‹</button>
		<span>Week {wk.week}</span>
		<button onclick={() => step(1)} aria-label="Next week">›</button>
	</div>
	{#if loading}<p>Loading…</p>{/if}
	{#if m && !m.games.length}<p>No games this week.</p>{/if}
	{#if m}
		<p class="totals"><strong>You {m.myPoints}</strong> – <strong>{m.theirPoints} Them</strong></p>
		{#each m.games as g (g.game.id)}
			<article class="card">
				<header>
					<strong>{teamLabel(g.game.awayName, g.game.awayRank)} @ {teamLabel(g.game.homeName, g.game.homeRank)}</strong>
				</header>
				<p class="meta">
					{fmtKickoff(g.game.kickoffAt)}
					{#if g.game.homeScore !== null && g.game.awayScore !== null}· Final/live: {@render line(g.game, g.game.awayScore, g.game.homeScore)}{/if}
				</p>
				<p class="pick" class:win={g.myPoints > g.theirPoints}>Me: {#if g.mine}{@render line(g.game, g.mine.away, g.mine.home)}{:else}no pick{/if}</p>
				<p class="pick" class:win={g.theirPoints > g.myPoints}>
					Them:
					{#if !isLocked(g.game.kickoffAt, now)}<em>hidden until kickoff</em>
					{:else if g.theirs}{@render line(g.game, g.theirs.away, g.theirs.home)}
					{:else if !confirmed}<em>checking…</em>
					{:else}no pick{/if}
				</p>
				{#if g.myPoints || g.theirPoints}<p class="meta">Points: You {g.myPoints} – {g.theirPoints} Them</p>{/if}
			</article>
		{/each}
	{/if}
{/if}

{#if h}
	<h2>Season head-to-head</h2>
	<p>Points {h.pointsFor}–{h.pointsAgainst} · Weeks {h.weeksWon}W {h.weeksLost}L {h.weeksTied}T</p>
{/if}
{/if}

<style>
	.weeks {
		font-family: var(--display);
		font-weight: 800;
		text-transform: var(--caps);
		font-size: 1.2rem;
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 0.5rem;
	}
	.weeks button {
		min-width: 44px;
		min-height: 44px;
	}
	.totals {
		font-family: var(--num);
		font-size: 1.5rem;
		text-align: center;
		background: var(--inv);
		color: var(--on-inv);
		border-radius: var(--radius);
		padding: 0.6rem;
	}
	.card {
		background: var(--surface);
		border: 2px solid var(--line);
		border-radius: var(--radius);
		padding: 0.75rem;
		margin-bottom: 0.75rem;
	}
	.card p {
		margin: 0.25rem 0;
	}
	.meta {
		color: var(--muted);
		font-size: 0.85rem;
	}
	.pick {
		padding: 0.25rem 0.5rem;
		border-radius: var(--radius-s);
		border: 2px solid transparent;
	}
	.win {
		border-color: var(--accent);
		background: color-mix(in srgb, var(--accent) 18%, transparent);
	}
	.win::after {
		content: 'Winner';
		float: right;
		font-family: var(--display);
		font-weight: 700;
		text-transform: var(--caps);
		font-size: 0.75rem;
		background: var(--accent);
		color: var(--on-accent);
		border-radius: var(--pill);
		padding: 0 0.5rem;
	}
</style>
