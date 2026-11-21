/**
 * Dates and times of the progress board. The backend reads a viewing time without a zone as
 * Lithuanian time and returns an instant, so everything here is read and shown in
 * Europe/Vilnius, whatever zone the browser is in. Reminder days are plain "YYYY-MM-DD".
 */
import { formatDate } from '$lib/ui';

const ZONE = 'Europe/Vilnius';

const partsFormat = new Intl.DateTimeFormat('en-CA', {
	timeZone: ZONE,
	year: 'numeric',
	month: '2-digit',
	day: '2-digit',
	hour: '2-digit',
	minute: '2-digit',
	hourCycle: 'h23'
});

/** An instant as Vilnius wall-clock parts: { date: "2026-11-24", time: "14:30" }. */
export function vilniusParts(
	value: string | Date | null | undefined
): { date: string; time: string } | null {
	if (!value) return null;
	const d = value instanceof Date ? value : new Date(value);
	if (Number.isNaN(d.getTime())) return null;
	const p: Record<string, string> = {};
	for (const part of partsFormat.formatToParts(d)) p[part.type] = part.value;
	return { date: `${p.year}-${p.month}-${p.day}`, time: `${p.hour}:${p.minute}` };
}

/** Today in Vilnius as "YYYY-MM-DD". */
export const todayVilnius = (now: Date = new Date()): string => vilniusParts(now)!.date;

/** The value of a `datetime-local` input for an instant ("" when there is none). */
export function toDateTimeInput(value: string | null | undefined): string {
	const p = vilniusParts(value);
	return p ? `${p.date}T${p.time}` : '';
}

/** Whole days from one "YYYY-MM-DD" to another (b minus a). */
export function dayDiff(a: string, b: string): number {
	const ms = (s: string) => Date.parse(`${s}T00:00:00Z`);
	return Math.round((ms(b) - ms(a)) / 86_400_000);
}

/** "2026-11-24" through format.ts. Noon keeps the day right in any browser zone. */
export const formatDay = (ymd: string | null | undefined): string =>
	ymd ? formatDate(`${ymd}T12:00:00`) : '';

/** "2026-11-24 14:30" in Vilnius time. */
export function formatViewing(value: string | null | undefined): string {
	const p = vilniusParts(value);
	return p ? `${formatDay(p.date)} ${p.time}` : '';
}

/** "šiandien", "rytoj", "po 3 d.", "vakar", "prieš 2 d." for a day against today. */
export function relativeDay(ymd: string, today: string): string {
	const n = dayDiff(today, ymd);
	if (n === 0) return 'šiandien';
	if (n === 1) return 'rytoj';
	if (n === -1) return 'vakar';
	return n > 0 ? `po ${n} d.` : `prieš ${-n} d.`;
}
