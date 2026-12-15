export type WeekLine = { seasonType: number; week: number; pointsFor: number; pointsAgainst: number };
export type Row = {
	userId: string;
	handle: string;
	pointsFor: number;
	pointsAgainst: number;
	weeksWon: number;
	weeksLost: number;
	weeksTied: number;
	weeks: WeekLine[];
};
export type Standing = Omit<Row, 'weeks'> & { rank: number };
export type Stats = { picked: number; winners: number; exact: number };
export type Outcome = 'W' | 'L' | 'T';

export const CURRENT_WEEK_QUERY = 'query($l: League!) { currentWeek(league: $l) { season seasonType week } }';
export const BOARD_QUERY =
	'query($l: League!, $s: Int!) { leaderboard(league: $l, season: $s) { userId handle pointsFor pointsAgainst weeksWon weeksLost weeksTied weeks { seasonType week pointsFor pointsAgainst } } standings(league: $l, season: $s) { rank userId handle pointsFor pointsAgainst weeksWon weeksLost weeksTied } seasonStats(league: $l, season: $s) { picked winners exact } }';

export const outcome = (w: WeekLine): Outcome =>
	w.pointsFor > w.pointsAgainst ? 'W' : w.pointsFor < w.pointsAgainst ? 'L' : 'T';

export function streak(weeks: WeekLine[]): string {
	if (!weeks.length) return '';
	const last = outcome(weeks[weeks.length - 1]);
	let n = 0;
	for (let i = weeks.length - 1; i >= 0 && outcome(weeks[i]) === last; i--) n++;
	return `${last}${n}`;
}

export const thisWeek = (weeks: WeekLine[], cur: { seasonType: number; week: number }): WeekLine | undefined =>
	weeks.find((w) => w.seasonType === cur.seasonType && w.week === cur.week);

export const settled = (weeks: WeekLine[], cur: { seasonType: number; week: number } | null): WeekLine[] =>
	cur ? weeks.filter((w) => !(w.seasonType === cur.seasonType && w.week === cur.week)) : weeks;

export const weekLabel = (w: { seasonType: number; week: number }): string =>
	`${w.seasonType === 3 ? 'P' : w.seasonType === 1 ? 'Pre' : 'W'}${w.week}`;

export const diff = (r: Pick<Row, 'pointsFor' | 'pointsAgainst'>): number => r.pointsFor - r.pointsAgainst;

export function lead(r: Row): 'lead' | 'trail' | 'even' {
	const d = r.weeksWon - r.weeksLost || diff(r);
	return d > 0 ? 'lead' : d < 0 ? 'trail' : 'even';
}

export const pct = (part: number, whole: number): string =>
	whole === 0 ? '' : `${Math.round((100 * part) / whole)}%`;
