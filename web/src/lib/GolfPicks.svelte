<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { fresh, gql, GqlError, remember } from '#lib/gql.js';
	import { fmtKickoff, isLocked } from '#lib/picks.js';
	import {
		DELETE_GOLF_PICK,
		fmtPar,
		overPar,
		parseScore,
		place,
		ready,
		SAVE_GOLF_PICK,
		search,
		SIX,
		toggle,
		TOURNAMENT_QUERY,
		type GolfPick,
		type Tournament
	} from '#lib/golf.js';

	let { userId, onfriends }: { userId: string; onfriends?: (count: number) => void } = $props();

	let t = $state<Tournament | null>(null);
	let loading = $state(true);
	let error = $state('');

	// the pick being built; it only reaches the server whole
	let ids = $state<string[]>([]);
	let winner = $state<string | null>(null);
	let score = $state('');
	let q = $state('');
	let touched = false; // once the user edits, a background refresh must not undo it
	let friends: { id: string }[] = []; // kept only so the remembered copy stays whole
	let status = $state('');
	let failed = $state(false);
	let saving = $state(false);

	let now = $state(new Date());
	onMount(() => {
		const tick = setInterval(() => (now = new Date()), 30_000);
		return () => clearInterval(tick);
	});
	// server flag OR local clock, so the screen locks at the start without a reload
	const locked = $derived(!!t && (t.locked || isLocked(t.startsAt, now)));
	const byId = $derived(new Map((t?.players ?? []).map((p) => [p.id, p])));
	const six = $derived(ids.map((id) => byId.get(id)).filter((p) => p !== undefined));
	const rest = $derived(search((t?.players ?? []).filter((p) => !ids.includes(p.id) && !p.withdrawn), q));
	const full = $derived(ids.length === SIX);
	const canSave = $derived(ready(ids, winner, score) && !six.some((p) => p.withdrawn));
	const key = $derived(`golf:${userId}`);

	function adopt(pick: GolfPick | null) {
		ids = pick?.players.map((p) => p.id) ?? [];
		winner = pick?.winnerId ?? null;
		score = pick ? fmtPar(pick.winningScore) : '';
	}

	$effect(() => {
		const k = key;
		let stale = false;
		touched = false;
		loading = true;
		error = '';
		// untrack: with a kept copy, `fresh` shows it at once, inside this effect. Whatever that reads must not
		// become a dependency, or the effect re-runs on its own writes and fetches without end.
		untrack(() =>
			fresh(
			k,
			(quiet) =>
				gql<{ currentTournament: Tournament | null; friends: { id: string }[] }>(TOURNAMENT_QUERY, undefined, fetch, { quiet }),
			(d) => {
				if (stale) return;
				t = d.currentTournament;
				if (!touched) adopt(t?.myPick ?? null);
				friends = d.friends;
				onfriends?.(friends.length);
				loading = false;
			}
			)
		)
			.catch((e) => stale || (error = e.message))
			.finally(() => stale || (loading = false));
		return () => (stale = true);
	});

	function edit(change: () => void) {
		touched = true;
		[status, failed] = ['', false];
		change();
	}
	const pick = (id: string) =>
		edit(() => {
			ids = toggle(ids, id);
			if (winner && !ids.includes(winner)) winner = null;
		});

	function fail(e: unknown) {
		failed = true;
		status = e instanceof GqlError && e.code === 'LOCKED' ? 'Locked. The tournament has started.' : (e as Error).message;
	}

	async function save() {
		const s = parseScore(score);
		if (!t || !s || !winner || !canSave) return;
		if (s.confirm && !confirm(overPar(s.value))) return;
		saving = true;
		[status, failed] = ['Saving…', false];
		try {
			const d = await gql<{ saveGolfPick: GolfPick }>(
				SAVE_GOLF_PICK,
				{ t: t.id, p: ids, w: winner, s: s.value },
				fetch,
				{ quiet: true }
			);
			t = { ...t, myPick: d.saveGolfPick };
			touched = false;
			adopt(d.saveGolfPick);
			status = 'Saved ✓';
			remember(key, { currentTournament: t, friends });
		} catch (e) {
			fail(e);
		} finally {
			saving = false;
		}
	}

	async function remove() {
		if (!t) return;
		saving = true;
		[status, failed] = ['Removing…', false];
		try {
			await gql(DELETE_GOLF_PICK, { t: t.id }, fetch, { quiet: true });
			t = { ...t, myPick: null };
			touched = false;
			adopt(null);
			status = 'Pick removed';
			remember(key, { currentTournament: t, friends });
		} catch (e) {
			fail(e);
		} finally {
			saving = false;
		}
	}
</script>

{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if loading}
	<p>Loading…</p>
{:else if !t}
	<p>No tournament loaded yet.</p>
{:else}
	<p class="sub">
		{t.name} ·
		{#if t.status === 'final'}Final{:else if locked}Locked{:else}locks {fmtKickoff(t.startsAt)}{/if}
	</p>
	{#if locked}
		<article class="card">
			{#if t.status === 'final' && t.winnerName && t.winningScore !== null}
				<p class="result">Winner: <strong>{t.winnerName}</strong> <span class="num">{fmtPar(t.winningScore)}</span></p>
			{/if}
			{#if t.myPick}
				{@const mine = t.myPick}
				<h2>Your six</h2>
				<ul>
					{#each mine.players as p (p.id)}
						<li>
							<span class="who">
								{#if p.id === mine.winnerId}<span class="star" aria-hidden="true">★</span><span class="sr">Your winner: </span>{/if}
								{p.name}
								{#if p.id === mine.winnerId && p.position}<small>{place(p.position)}</small>{/if}
							</span>
							{#if p.madeCut}<span class="made">✓ <span class="sr">made the weekend</span></span>{/if}
						</li>
					{/each}
				</ul>
				<p class="guess">
					Winning score: <span class="num">{fmtPar(mine.winningScore)}</span>
					{#if t.winningScore !== null}<small>(was {fmtPar(t.winningScore)})</small>{/if}
				</p>
				<p class="total">
					<strong class="num">{mine.points.total}</strong> points
					<small>weekend {mine.points.cut} · winner {mine.points.place} · score {mine.points.score}</small>
				</p>
			{:else}
				<p>You didn't pick this one.</p>
			{/if}
		</article>
	{:else if t.players.length === 0}
		<p>The field isn't out yet. Check back closer to Thursday.</p>
	{:else}
		<article class="card">
			<h2>Your six <small>({ids.length} of {SIX})</small></h2>
			{#if six.length}
				<p class="hint">Tap a star to choose your winner.</p>
				<ul>
					{#each six as p (p.id)}
						<li>
							<button
								type="button"
								class="quiet star"
								aria-pressed={winner === p.id}
								aria-label="{p.name} to win"
								onclick={() => edit(() => (winner = p.id))}>{winner === p.id ? '★' : '☆'}</button>
							<span class="who"><span class:gone={p.withdrawn}>{p.name}</span>{#if p.withdrawn}{' '}<small>withdrew</small>{/if}</span>
							<button type="button" class="quiet" aria-label="Remove {p.name}" onclick={() => pick(p.id)}>✕</button>
						</li>
					{/each}
				</ul>
			{:else}
				<p class="hint">Pick six players you think will make the weekend.</p>
			{/if}
			{#if six.some((p) => p.withdrawn)}
				<p class="error" role="alert">A player you picked has withdrawn. Swap them out to save.</p>
			{/if}
			<label class="score">
				Winning score
				<input type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="-14" bind:value={score} oninput={() => edit(() => {})} />
			</label>
			<p class="hint">To par. Type the minus yourself: -14 is fourteen under.</p>
			<div class="actions">
				<button type="button" disabled={!canSave || saving} onclick={save}>Save pick</button>
				{#if t.myPick}<button type="button" class="plain" disabled={saving} onclick={remove}>Remove pick</button>{/if}
			</div>
			<p class:error={failed} class="status" role={failed ? 'alert' : 'status'}>{status}</p>
		</article>

		<label class="find">
			<span class="sr">Search the field</span>
			<input type="search" placeholder="Search the field…" bind:value={q} />
		</label>
		<ul class="field">
			{#each rest as p (p.id)}
				<li>
					<button type="button" class="quiet row" disabled={full} aria-label="Add {p.name}" onclick={() => pick(p.id)}>
						<span>{p.name}</span><span aria-hidden="true">+</span>
					</button>
				</li>
			{:else}
				<li class="hint">No player by that name.</li>
			{/each}
		</ul>
	{/if}
{/if}

<style>
	.sub {
		color: var(--muted);
		font-size: 0.85rem;
		text-transform: var(--caps);
	}
	.card {
		background: var(--surface);
		border: 2px solid var(--line);
		border-radius: var(--radius);
		padding: 0.9rem;
		margin-bottom: 1rem;
		box-shadow: 0 4px 0 var(--line);
	}
	h2 {
		margin-top: 0;
	}
	h2 small,
	small {
		color: var(--muted);
		font-weight: 400;
		font-size: 0.8rem;
		text-transform: none;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	li {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		min-height: 44px;
		border-bottom: 1px solid var(--rule);
	}
	.who {
		flex: 1;
		min-width: 0;
		font-weight: 600;
	}
	.gone {
		text-decoration: line-through;
		color: var(--muted);
	}
	/* list controls read as part of the row, not as the page's main buttons */
	.quiet {
		min-width: 44px;
		min-height: 44px;
		padding: 0;
		background: none;
		border: 0;
		border-radius: var(--radius-s);
		box-shadow: none;
		color: var(--ink);
		font: inherit;
		text-transform: none;
	}
	.quiet:active {
		transform: none;
		box-shadow: none;
	}
	.star {
		font-size: 1.3rem;
	}
	.star[aria-pressed='true'],
	span.star {
		color: var(--link);
	}
	.row {
		flex: 1;
		display: flex;
		justify-content: space-between;
		align-items: center;
		padding: 0 0.25rem;
		text-align: left;
		font-weight: 600;
	}
	.made {
		color: var(--good);
		font-weight: 800;
	}
	.hint {
		color: var(--muted);
		font-size: 0.85rem;
		margin: 0.25rem 0;
		border: 0;
	}
	.score {
		margin-top: 0.9rem;
	}
	.score input {
		min-height: 48px;
		box-sizing: border-box;
		width: 100%;
		text-align: center;
		font-family: var(--num);
		font-size: 1.4rem;
		font-weight: 800;
		background: var(--well);
		color: var(--on-tile);
		border-color: var(--line);
	}
	.actions {
		display: flex;
		gap: 0.75rem;
		margin-top: 0.75rem;
	}
	.actions button {
		min-height: 44px;
	}
	.plain {
		background: none;
		color: var(--ink);
		box-shadow: none;
		border-color: var(--rule);
	}
	.status {
		min-height: 1.5rem;
		margin: 0.5rem 0 0;
		font-size: 0.85rem;
		color: var(--good);
		font-weight: 600;
	}
	.status.error {
		color: var(--bad);
	}
	.find input {
		min-height: 44px;
		box-sizing: border-box;
		width: 100%;
	}
	.field {
		margin-top: 0.5rem;
	}
	.num {
		font-family: var(--num);
		font-variant-numeric: tabular-nums;
		font-weight: 800;
	}
	.result,
	.guess,
	.total {
		margin: 0.5rem 0;
	}
	.total strong {
		font-size: 1.4rem;
	}
</style>
