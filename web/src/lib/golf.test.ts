import { expect, it } from 'vitest';
import {
	DELETE_GOLF_PICK,
	fmtPar,
	GOLF_MATCHUP_QUERY,
	H2H_QUERY,
	LANDING_QUERY,
	parseScore,
	place,
	ready,
	SAVE_GOLF_PICK,
	theirPick,
	search,
	toggle,
	TOURNAMENT_QUERY,
	type GolfPlayer
} from './golf';

it('reads a typed score', () => {
	expect(parseScore('-14')).toEqual({ value: -14, confirm: false });
	expect(parseScore(' -7 ')).toEqual({ value: -7, confirm: false });
	expect(parseScore('−14')).toEqual({ value: -14, confirm: false }); // − from a phone keyboard
	expect(parseScore('–14')).toEqual({ value: -14, confirm: false }); // –
	expect(parseScore('12')).toEqual({ value: 12, confirm: true }); // no minus: ask first
	expect(parseScore('+3')).toEqual({ value: 3, confirm: true });
	expect(parseScore('0')).toEqual({ value: 0, confirm: false });
	expect(parseScore('-0')).toEqual({ value: 0, confirm: false });
	expect(parseScore('E')).toEqual({ value: 0, confirm: false });
	expect(parseScore('e')).toEqual({ value: 0, confirm: false });
	expect(parseScore('-60')).toEqual({ value: -60, confirm: false });
	expect(parseScore('40')).toEqual({ value: 40, confirm: true });
});

it('refuses what is not a score', () => {
	for (const t of ['', '-', 'abc', '1.5', '--3', '-61', '41', '1e1', '+-3', '- 3'])
		expect(parseScore(t), t).toBeNull();
});

it('formats to par', () => expect([-14, 0, 3].map(fmtPar)).toEqual(['-14', 'E', '+3']));

it('names a place', () =>
	expect([1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101, 111].map(place)).toEqual([
		'1st', '2nd', '3rd', '4th', '11th', '12th', '13th', '21st', '22nd', '23rd', '101st', '111th'
	]));

it('holds at most six', () => {
	let ids: string[] = [];
	for (const id of ['a', 'b', 'c', 'd', 'e', 'f']) ids = toggle(ids, id);
	expect(ids).toEqual(['a', 'b', 'c', 'd', 'e', 'f']);
	expect(toggle(ids, 'g')).toEqual(ids); // a seventh is ignored
	expect(toggle(ids, 'c')).toEqual(['a', 'b', 'd', 'e', 'f']);
});

it('is ready only with six, a winner among them and a score', () => {
	const six = ['a', 'b', 'c', 'd', 'e', 'f'];
	expect(ready(six, 'a', '-14')).toBe(true);
	expect(ready(six.slice(0, 5), 'a', '-14')).toBe(false);
	expect(ready(six, null, '-14')).toBe(false);
	expect(ready(six, 'z', '-14')).toBe(false);
	expect(ready(six, 'a', 'abc')).toBe(false);
	expect(ready(six, 'a', '')).toBe(false);
});

const P = (id: string, name: string): GolfPlayer => ({ id, name, score: null, position: null, madeCut: false, withdrawn: false });
const field = [P('1', 'Ludvig Åberg'), P('2', 'Scottie Scheffler'), P('3', 'Adam Scott')];

it('finds players without accents or case', () => {
	expect(search(field, 'aberg').map((p) => p.name)).toEqual(['Ludvig Åberg']);
	expect(search(field, 'SCOTT').map((p) => p.name)).toEqual(['Adam Scott', 'Scottie Scheffler']);
	expect(search(field, '  ').map((p) => p.id)).toEqual(['3', '1', '2']); // empty: everyone, by name
	expect(search(field, 'zzz')).toEqual([]);
});

it('queries match the API tests (api/tests/test_golf_gql.py)', () => {
	const PLAYER = 'id name score position madeCut withdrawn';
	const PICK = `players { ${PLAYER} } winnerId winningScore points { cut place score total }`;
	expect(TOURNAMENT_QUERY).toBe(
		`query { currentTournament { id name season week startsAt status locked winningScore winnerName players { ${PLAYER} } myPick { ${PICK} } } friends { id } }`
	);
	expect(SAVE_GOLF_PICK).toBe(
		`mutation($t: ID!, $p: [ID!]!, $w: ID!, $s: Int!) { saveGolfPick(tournamentId: $t, playerIds: $p, winnerId: $w, winningScore: $s) { ${PICK} } }`
	);
	expect(LANDING_QUERY).toBe('query($l: League!) { currentWeek(league: $l) { league season seasonType week } friends { id handle } }');
	expect(H2H_QUERY).toBe(
		'query($f: ID!, $l: League!, $s: Int!) { headToHead(friendId: $f, league: $l, season: $s) { pointsFor pointsAgainst weeksWon weeksLost weeksTied } }'
	);
	expect(DELETE_GOLF_PICK).toBe('mutation($t: ID!) { deleteGolfPick(tournamentId: $t) }');
	expect(GOLF_MATCHUP_QUERY).toBe(
		`query($f: ID!, $s: Int!, $w: Int!) { golfMatchup(friendId: $f, season: $s, week: $w) { tournament { name season week startsAt status winningScore winnerName myPick { ${PICK} } } theirs { ${PICK} } } }`
	);
});

it("only says a friend didn't pick when the answer came after the start", () => {
	const start = '2027-01-21T05:00:00Z';
	const at = (iso: string) => new Date(iso);
	const pick = { players: [], winnerId: 'a', winningScore: -14, points: { cut: 0, place: 0, score: 0, total: 0 } };
	expect(theirPick(null, start, at('2027-01-21T04:00:00Z'), at('2027-01-21T04:59:59Z'))).toBe('hidden');
	// the page was opened before the start and the clock has now passed it: null meant "hidden", not "no pick"
	expect(theirPick(null, start, at('2027-01-21T04:00:00Z'), at('2027-01-21T05:00:00Z'))).toBe('checking');
	expect(theirPick(null, start, at('2027-01-21T05:00:01Z'), at('2027-01-21T05:00:02Z'))).toBe('none');
	expect(theirPick(pick, start, at('2027-01-21T05:00:01Z'), at('2027-01-21T05:00:02Z'))).toBe('shown');
});
