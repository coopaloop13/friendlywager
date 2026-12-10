<!-- A team's last finished games before the tapped game: a bottom sheet on phones and in the store apps,
     a small panel beside the team name on wide screens. One native dialog, so focus and Escape are the browser's. -->
<script lang="ts" module>
	import type { RecentGame } from '#lib/picks.js';

	// answers for this visit; the API keeps its own copy for the whole week
	const seen = new Map<string, RecentGame[]>();
</script>

<script lang="ts">
	import { gql } from '#lib/gql.js';
	import { isNative } from '#lib/native.js';
	import { RECENT_QUERY, outcome } from '#lib/picks.js';
	import Spinner from '#lib/Spinner.svelte';

	const WIDTH = 320; // the panel, in px (20rem at the default font size)
	const ROOM = 280; // the tallest the panel gets; less room than this below the name and it opens upwards

	const title = $props.id(); // one of these per card, so the heading's id must be its own
	let dialog: HTMLDialogElement;
	let team = $state('');
	let rows = $state<RecentGame[] | null>(null);
	let error = $state('');
	let place = $state(''); // where the panel goes on a wide screen; empty means bottom sheet
	let asked = 0;

	export function open(gameId: string, home: boolean, teamName: string, anchor: HTMLElement) {
		const key = `${gameId}:${home}`;
		const mine = ++asked;
		team = teamName;
		error = '';
		rows = seen.get(key) ?? null;

		if (!isNative() && matchMedia('(min-width: 640px)').matches) {
			const r = anchor.getBoundingClientRect();
			const left = Math.max(8, Math.min(r.left, innerWidth - WIDTH - 8));
			place =
				innerHeight - r.bottom < ROOM && r.top > innerHeight - r.bottom
					? `left:${left}px;bottom:${innerHeight - r.top + 6}px`
					: `left:${left}px;top:${r.bottom + 6}px`;
		} else place = '';
		dialog.showModal();

		if (rows) return;
		gql<{ recentGames: RecentGame[] }>(RECENT_QUERY, { g: gameId, h: home }, fetch, { quiet: true })
			.then((d) => {
				seen.set(key, d.recentGames);
				if (mine === asked) rows = d.recentGames; // a slower answer for a team since closed is only kept
			})
			.catch(() => mine === asked && (error = "Couldn't load recent games."));
	}

	const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
</script>

<!-- the panel sits beside a name on the page, so it goes when the page moves under it -->
<svelte:window onresize={() => place && dialog.close()} onscroll={() => place && dialog.close()} />

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions (Escape and the Close button are the keyboard's way out; this is the tap outside) -->
<dialog
	bind:this={dialog}
	class:sheet={!place}
	style={place}
	aria-labelledby={title}
	onclick={(e) => e.target === dialog && dialog.close()}
>
	<div class="in">
		<header>
			<h2 id={title}>{team} <small>last 4</small></h2>
			<button type="button" class="x" aria-label="Close" onclick={() => dialog.close()}>✕</button>
		</header>
		{#if error}
			<p class="note" role="status">{error}</p>
		{:else if !rows}
			<p class="note wait" role="status"><Spinner /><span class="sr">Loading</span></p>
		{:else if !rows.length}
			<p class="note">No games yet this season.</p>
		{:else}
			<ol>
				{#each rows as g (g.kickoffAt)}
					{@const o = outcome(g.teamScore, g.opponentScore)}
					<li>
						<b class:won={o === 'W'}>{o}</b>
						<span class="score">{g.teamScore}–{g.opponentScore}</span>
						<span>{g.home ? 'vs' : 'at'} <abbr title={g.opponentName}>{g.opponentAbbr}</abbr></span>
						<time datetime={g.kickoffAt}>{day(g.kickoffAt)}</time>
					</li>
				{/each}
			</ol>
		{/if}
	</div>
</dialog>

<style>
	dialog {
		position: fixed;
		inset: auto;
		margin: 0;
		padding: 0; /* so a click on the dialog itself can only be the backdrop */
		width: 20rem;
		max-width: calc(100vw - 16px);
		box-sizing: border-box;
		background: var(--surface);
		color: var(--ink);
		border: 2px solid var(--line);
		border-radius: var(--radius);
		box-shadow:
			0 0 0 1px var(--rule),
			0 6px 18px rgb(0 0 0 / 0.25);
	}
	dialog::backdrop {
		background: transparent;
	}
	dialog.sheet {
		inset: auto 0 0;
		width: 100%;
		max-width: 100%;
		border-width: 2px 0 0;
		border-radius: var(--radius) var(--radius) 0 0;
	}
	dialog.sheet::backdrop {
		background: color-mix(in srgb, var(--inv) 55%, transparent);
	}
	dialog.sheet[open] {
		animation: rise 0.2s ease-out;
	}
	@keyframes rise {
		from {
			transform: translateY(100%);
		}
	}
	@media (prefers-reduced-motion: reduce) {
		dialog.sheet[open] {
			animation: none;
		}
	}
	.in {
		padding: 0.5rem 0.9rem 0.9rem;
	}
	.sheet .in {
		padding-bottom: max(1rem, env(safe-area-inset-bottom));
	}
	header {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 0.5rem;
	}
	h2 {
		margin: 0;
		font: 700 1.05rem var(--display);
		text-transform: var(--caps);
	}
	h2 small {
		color: var(--muted);
		font-weight: 600;
		white-space: nowrap;
	}
	.x {
		flex: none;
		min-width: 44px;
		min-height: 44px;
		padding: 0;
		background: none;
		border-color: transparent;
		box-shadow: none;
		color: var(--ink);
	}
	ol {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	li {
		display: grid;
		grid-template-columns: 1.4rem 4.2rem 1fr auto;
		align-items: baseline;
		gap: 0.5rem;
		padding: 0.5rem 0;
		border-top: 1px solid var(--rule);
	}
	b {
		font-family: var(--display);
		color: var(--muted);
	}
	b.won {
		color: var(--good);
	}
	.score {
		font-family: var(--num);
		font-variant-numeric: tabular-nums;
		font-weight: 800;
	}
	abbr {
		text-decoration: none;
		font-weight: 600;
	}
	time,
	.note {
		color: var(--muted);
		font-size: 0.85rem;
	}
	.note {
		margin: 0.75rem 0 0.25rem;
	}
	.wait {
		text-align: center;
	}
	.sr {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
	}
</style>
