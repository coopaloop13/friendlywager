<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { gql } from '#lib/gql.js';
	import { isLocked } from '#lib/picks.js';
	import { fmtPar, GOLF_MATCHUP_QUERY, H2H_QUERY, LANDING_QUERY, place, theirPick, type GolfMatchup, type GolfPick } from '#lib/golf.js';

	let { friendId, onfriend }: { friendId: string; onfriend?: (handle: string) => void } = $props();

	type H = { pointsFor: number; pointsAgainst: number; weeksWon: number; weeksLost: number; weeksTied: number };
	type Wk = { season: number; week: number };

	let wk = $state<Wk | null>(null);
	let m = $state<GolfMatchup | null>(null);
	let h = $state<H | null>(null);
	let loading = $state(true);
	let error = $state('');
	let now = $state(new Date());
	onMount(() => {
		const tick = setInterval(() => (now = new Date()), 30_000);
		return () => clearInterval(tick);
	});

	let token = 0; // only the latest request may apply its result
	let fetchedAt = $state(new Date()); // when the matchup on screen was answered

	// ponytail: no kept copy between visits (football keeps one); add `fresh` here if this page feels slow
	async function load(w: Wk | null, f: string) {
		const mine = ++token;
		loading = true;
		error = '';
		m = null;
		try {
			if (!w) {
				const d = await gql<{ currentWeek: Wk | null; friends: { id: string; handle: string }[] }>(LANDING_QUERY, { l: 'PGA' });
				if (mine !== token) return;
				onfriend?.(d.friends.find((u) => u.id === f)?.handle ?? '');
				w = d.currentWeek && { season: d.currentWeek.season, week: d.currentWeek.week };
			}
			wk = w;
			if (!w) return;
			const [a, b] = await Promise.all([
				gql<{ golfMatchup: GolfMatchup | null }>(GOLF_MATCHUP_QUERY, { f, s: w.season, w: w.week }),
				gql<{ headToHead: H }>(H2H_QUERY, { f, l: 'PGA', s: w.season })
			]);
			if (mine !== token) return;
			m = a.golfMatchup;
			h = b.headToHead;
			fetchedAt = new Date();
		} catch (e) {
			if (mine !== token) return;
			// no longer friends: nothing of theirs stays on screen
			[m, h] = [null, null];
			error = (e as Error).message;
		} finally {
			if (mine === token) loading = false;
		}
	}

	$effect(() => {
		const f = friendId;
		untrack(() => {
			wk = h = null;
			load(null, f);
		});
	});

	const step = (d: number) => wk && wk.week + d >= 1 && wk.week + d <= 53 && load({ ...wk, week: wk.week + d }, friendId);

	const t = $derived(m?.tournament ?? null);
	const started = $derived(!!t && isLocked(t.startsAt, now));
	const mine = $derived(t?.myPick ?? null);
	const theirs = $derived(m?.theirs ?? null);
	const them = $derived(t ? theirPick(theirs, t.startsAt, fetchedAt, now) : 'hidden');
	// the start passed while the page was open: ask again, now that their pick may be shown
	$effect(() => {
		if (them === 'checking') untrack(() => load(wk, friendId));
	});
	const winnerOf = (p: GolfPick) => p.players.find((x) => x.id === p.winnerId);
</script>

{#snippet winnerCell(p: GolfPick | null)}
	{#if p}
		{@const w = winnerOf(p)}
		{w?.name}{#if w?.position}{' '}<small>{place(w.position)}</small>{/if}{#if t?.status === 'final'}{' '}<span class="pts">+{p.points.place}</span>{/if}
	{:else}–{/if}
{/snippet}

{#snippet six(title: string, p: GolfPick | null, state: 'hidden' | 'checking' | 'none' | 'shown')}
	<article class="card">
		<h2>{title}</h2>
		{#if state === 'hidden'}
			<p><em>hidden until the start</em></p>
		{:else if state === 'checking'}
			<p><em>checking…</em></p>
		{:else if !p}
			<p>no pick</p>
		{:else}
			<ul>
				{#each p.players as x (x.id)}
					<li>
						<span>
							{#if x.id === p.winnerId}<span class="star" aria-hidden="true">★</span><span class="sr">Winner pick: </span>{' '}{/if}{x.name}
						</span>
						{#if x.madeCut}<span class="made">✓ <span class="sr">made the weekend</span></span>{/if}
					</li>
				{/each}
			</ul>
		{/if}
	</article>
{/snippet}

{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if !wk}
	{#if !loading && !error}<p>No tournaments loaded yet.</p>{/if}
{:else}
	<div class="weeks">
		<button onclick={() => step(-1)} disabled={wk.week <= 1} aria-label="Previous week">‹</button>
		<span>Week {wk.week}</span>
		<button onclick={() => step(1)} disabled={wk.week >= 53} aria-label="Next week">›</button>
	</div>
	{#if loading}
		<p>Loading…</p>
	{:else if !t}
		{#if !error}<p>No tournament this week.</p>{/if}
	{:else}
		<p class="sub">
			{t.name} · {t.status === 'final' ? 'Final' : started ? 'In progress' : 'Not started'}{#if t.status === 'final' && t.winnerName && t.winningScore !== null}{' · '}winner {t.winnerName} {fmtPar(t.winningScore)}{/if}
		</p>
		{#if started}
			<p class="totals"><strong>You {mine?.points.total ?? 0}</strong> – <strong>{theirs?.points.total ?? 0} Them</strong></p>
			<table>
				<thead>
					<tr><td></td><th scope="col">You</th><th scope="col">Them</th></tr>
				</thead>
				<tbody>
					<tr>
						<th scope="row">Made weekend</th>
						<td class="num">{mine ? mine.points.cut : '–'}</td>
						<td class="num">{theirs ? theirs.points.cut : '–'}</td>
					</tr>
					<tr>
						<th scope="row">Winner pick</th>
						<td>{@render winnerCell(mine)}</td>
						<td>{@render winnerCell(theirs)}</td>
					</tr>
					<tr>
						<th scope="row">Winning score</th>
						{#each [mine, theirs] as p, i (i)}
							<td class="num">
								{#if p}{fmtPar(p.winningScore)}{#if t.status === 'final'}{' '}<span class="pts">+{p.points.score}</span>{/if}{:else}–{/if}
							</td>
						{/each}
					</tr>
				</tbody>
			</table>
		{/if}
		{@render six('Me', mine, mine ? 'shown' : 'none')}
		{@render six('Them', theirs, them)}
	{/if}
{/if}

{#if h}
	<h2>Season head-to-head</h2>
	<p>Points {h.pointsFor}–{h.pointsAgainst} · Tournaments {h.weeksWon}W {h.weeksLost}L {h.weeksTied}T</p>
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
	.sub {
		color: var(--muted);
		font-size: 0.85rem;
		text-transform: var(--caps);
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
	table {
		width: 100%;
		border-collapse: collapse;
		margin-bottom: 0.75rem;
	}
	th,
	td {
		padding: 0.45rem 0.35rem;
		border-bottom: 1px solid var(--rule);
		text-align: left;
		vertical-align: top;
	}
	thead th,
	th[scope='row'] {
		color: var(--muted);
		font-size: 0.85rem;
		font-weight: 600;
	}
	.num {
		font-family: var(--num);
		font-variant-numeric: tabular-nums;
		font-weight: 800;
	}
	.pts {
		color: var(--good);
		font-family: var(--num);
		font-weight: 800;
	}
	small {
		color: var(--muted);
	}
	.card {
		background: var(--surface);
		border: 2px solid var(--line);
		border-radius: var(--radius);
		padding: 0.75rem;
		margin-bottom: 0.75rem;
	}
	.card h2 {
		margin-top: 0;
	}
	.card p {
		margin: 0.25rem 0;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	li {
		display: flex;
		justify-content: space-between;
		padding: 0.3rem 0;
		border-bottom: 1px solid var(--rule);
		font-weight: 600;
	}
	.star {
		color: var(--link);
	}
	.made {
		color: var(--good);
		font-weight: 800;
	}
</style>
