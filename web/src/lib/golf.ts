export type GolfPlayer = {
	id: string;
	name: string;
	score: number | null; // to par
	position: number | null;
	madeCut: boolean;
	withdrawn: boolean; // left the field before the start
};
export type GolfPoints = { cut: number; place: number; score: number; total: number };
export type GolfPick = { players: GolfPlayer[]; winnerId: string; winningScore: number; points: GolfPoints };
export type Tournament = {
	id: string;
	name: string;
	season: number;
	week: number;
	startsAt: string;
	status: string;
	locked: boolean;
	winningScore: number | null;
	winnerName: string | null;
	players: GolfPlayer[];
	myPick: GolfPick | null;
};
export type GolfMatchup = { tournament: Omit<Tournament, 'id' | 'locked' | 'players'>; theirs: GolfPick | null };

// Each string has a twin in api/tests/test_golf_gql.py; golf.test.ts holds them together.
const PLAYER = 'id name score position madeCut withdrawn';
const PICK = `players { ${PLAYER} } winnerId winningScore points { cut place score total }`;
export const TOURNAMENT_QUERY = `query { currentTournament { id name season week startsAt status locked winningScore winnerName players { ${PLAYER} } myPick { ${PICK} } } friends { id } }`;
export const SAVE_GOLF_PICK = `mutation($t: ID!, $p: [ID!]!, $w: ID!, $s: Int!) { saveGolfPick(tournamentId: $t, playerIds: $p, winnerId: $w, winningScore: $s) { ${PICK} } }`;
export const DELETE_GOLF_PICK = 'mutation($t: ID!) { deleteGolfPick(tournamentId: $t) }';
export const GOLF_MATCHUP_QUERY = `query($f: ID!, $s: Int!, $w: Int!) { golfMatchup(friendId: $f, season: $s, week: $w) { tournament { name season week startsAt status winningScore winnerName myPick { ${PICK} } } theirs { ${PICK} } } }`;

// the matchup page's opening and season queries, the same strings football sends
export const LANDING_QUERY = 'query($l: League!) { currentWeek(league: $l) { league season seasonType week } friends { id handle } }';
export const H2H_QUERY =
	'query($f: ID!, $l: League!, $s: Int!) { headToHead(friendId: $f, league: $l, season: $s) { pointsFor pointsAgainst weeksWon weeksLost weeksTied } }';

export const SIX = 6;
const MIN = -60;
const MAX = 40;

/**
 * A typed winning score. `confirm` is set for a number above par typed without a minus:
 * winners are nearly always under par, so the page asks before saving it.
 */
export function parseScore(text: string): { value: number; confirm: boolean } | null {
	const t = text.trim().replace(/[−–—]/g, '-'); // the minus signs phone keyboards produce
	if (/^e$/i.test(t)) return { value: 0, confirm: false };
	if (!/^[+-]?\d{1,2}$/.test(t)) return null;
	const value = Number(t) || 0; // "-0" is even par
	if (value < MIN || value > MAX) return null;
	return { value, confirm: value > 0 };
}

export const fmtPar = (n: number): string => (n === 0 ? 'E' : n > 0 ? `+${n}` : `${n}`);

export function place(n: number): string {
	const teen = n % 100 >= 11 && n % 100 <= 13;
	return `${n}${teen ? 'th' : (['th', 'st', 'nd', 'rd'][n % 10] ?? 'th')}`;
}

/** Add or remove a player; a seventh is ignored. */
export const toggle = (ids: string[], id: string): string[] =>
	ids.includes(id) ? ids.filter((x) => x !== id) : ids.length < SIX ? [...ids, id] : ids;

export const ready = (ids: string[], winner: string | null, score: string): boolean =>
	ids.length === SIX && winner !== null && ids.includes(winner) && parseScore(score) !== null;

const fold = (s: string) =>
	s
		.normalize('NFD')
		.replace(/[̀-ͯ]/g, '')
		.toLowerCase();

/** The field by name, narrowed to names containing `q` (accents and case ignored). */
export function search(players: GolfPlayer[], q: string): GolfPlayer[] {
	const want = fold(q.trim());
	return players.filter((p) => fold(p.name).includes(want)).sort((a, b) => fold(a.name).localeCompare(fold(b.name)));
}

export const overPar = (n: number) =>
	`You entered +${n}, that is ${n} over par. Winners are usually under par. Keep +${n}?`;

/**
 * What the matchup shows for the friend's pick. The server sends null both for "hidden until the start" and
 * for "no pick", so an answer fetched before the start can't be read as "no pick" once the clock passes it.
 */
export function theirPick(
	theirs: GolfPick | null,
	startsAt: string,
	fetchedAt: Date,
	now: Date
): 'hidden' | 'checking' | 'none' | 'shown' {
	const start = new Date(startsAt).getTime();
	if (now.getTime() < start) return 'hidden';
	if (theirs) return 'shown';
	return fetchedAt.getTime() < start ? 'checking' : 'none';
}
