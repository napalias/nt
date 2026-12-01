/**
 * Time helpers for the scan pages that format.ts does not cover: a clock time, a future moment
 * ("po 12 min.") and a run's length. Dates themselves still come from `formatDate`.
 */
import { formatDate } from '$lib/ui';

const LOCALE = 'lt-LT';

function toDate(value: string | Date | null | undefined): Date | null {
	if (!value) return null;
	const d = value instanceof Date ? value : new Date(value);
	return Number.isNaN(d.getTime()) ? null : d;
}

/** "2026-11-21 14:05", for tooltips and run lists. '' when missing. */
export function formatDateTime(value: string | Date | null | undefined): string {
	const d = toDate(value);
	if (!d) return '';
	const time = d.toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit' });
	return `${formatDate(d)} ${time}`;
}

/** "14:05" for a moment today, the full "2026-11-22 14:05" for any other day. */
export function formatClock(value: string | Date | null | undefined, now: Date = new Date()): string {
	const d = toDate(value);
	if (!d) return '';
	if (d.toDateString() !== now.toDateString()) return formatDateTime(d);
	return d.toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit' });
}

/** "šiandien 14:05", "rytoj 06:00", else the full "2026-11-29 04:00". '' when missing. */
export function formatDayClock(
	value: string | Date | null | undefined,
	now: Date = new Date()
): string {
	const d = toDate(value);
	if (!d) return '';
	const clock = d.toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit' });
	const tomorrow = new Date(now);
	tomorrow.setDate(now.getDate() + 1);
	if (d.toDateString() === now.toDateString()) return `šiandien ${clock}`;
	if (d.toDateString() === tomorrow.toDateString()) return `rytoj ${clock}`;
	return formatDateTime(d);
}

/** "po 12 min." / "po 3 val." / "po 2 d."; a moment already past reads "dabar". */
export function formatUntil(value: string | Date | null | undefined, now: Date = new Date()): string {
	const d = toDate(value);
	if (!d) return '';
	const seconds = Math.round((d.getTime() - now.getTime()) / 1000);
	if (seconds <= 60) return 'dabar';
	const minutes = Math.round(seconds / 60);
	if (minutes < 60) return `po ${minutes} min.`;
	const hours = Math.round(minutes / 60);
	if (hours < 24) return `po ${hours} val.`;
	return `po ${Math.round(hours / 24)} d.`;
}

/** Length of a run: "42 s" or "3 min 5 s". A run still going counts to `now`. */
export function formatDuration(
	startedAt: string,
	finishedAt: string | null,
	now: Date = new Date()
): string {
	const start = toDate(startedAt);
	if (!start) return '';
	const end = toDate(finishedAt) ?? now;
	const s = Math.max(0, Math.round((end.getTime() - start.getTime()) / 1000));
	return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}
