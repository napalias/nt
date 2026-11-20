/**
 * Lithuanian formatting helpers. Pure functions, no state, no DOM. Each returns '' for a missing
 * value so a template can print the result without its own null check.
 */

const LOCALE = 'lt-LT';

const priceFormat = new Intl.NumberFormat(LOCALE, {
	style: 'currency',
	currency: 'EUR',
	maximumFractionDigits: 0
});

const numberFormat = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 2 });
const oneDecimal = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 });

function isNum(value: number | null | undefined): value is number {
	return typeof value === 'number' && Number.isFinite(value);
}

/** 125000 -> "125 000 €" */
export function formatPrice(eur: number | null | undefined): string {
	return isNum(eur) ? priceFormat.format(eur) : '';
}

/** Plain number in Lithuanian style: 1234.5 -> "1 234,5" */
export function formatNumber(value: number | null | undefined): string {
	return isNum(value) ? numberFormat.format(value) : '';
}

/** Floor area: 85 -> "85 m²", 85.5 -> "85,5 m²" */
export function formatArea(sqm: number | null | undefined): string {
	return isNum(sqm) ? `${oneDecimal.format(sqm)} m²` : '';
}

/**
 * Plot size from ares (1 a = 100 m²). Below 100 a it stays in ares ("12 a"); from 100 a (1 ha)
 * it switches to hectares ("1 ha", "1,5 ha").
 */
export function formatPlot(ares: number | null | undefined): string {
	if (!isNum(ares)) return '';
	if (ares < 100) return `${oneDecimal.format(ares)} a`;
	return `${numberFormat.format(ares / 100)} ha`;
}

/** Distance from metres: 850 -> "850 m", 1200 -> "1,2 km", 12400 -> "12 km" */
export function formatDistance(meters: number | null | undefined): string {
	if (!isNum(meters)) return '';
	if (meters < 1000) return `${Math.round(meters)} m`;
	const km = meters / 1000;
	return `${(km < 10 ? oneDecimal : new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 0 })).format(km)} km`;
}

/** Calendar date, Lithuanian style: "2026-11-20". */
export function formatDate(value: Date | string | number | null | undefined): string {
	const d = toDate(value);
	return d ? d.toLocaleDateString(LOCALE) : '';
}

function toDate(value: Date | string | number | null | undefined): Date | null {
	if (value === null || value === undefined || value === '') return null;
	const d = value instanceof Date ? value : new Date(value);
	return Number.isNaN(d.getTime()) ? null : d;
}

/**
 * "prieš 2 d." style age. Under a minute is "ką tik". `now` is a parameter so the result is
 * testable and a list can share one clock.
 */
export function formatRelativeDate(
	value: Date | string | number | null | undefined,
	now: Date = new Date()
): string {
	const d = toDate(value);
	if (!d) return '';
	const seconds = Math.max(0, Math.round((now.getTime() - d.getTime()) / 1000));
	if (seconds < 60) return 'ką tik';
	const minutes = Math.floor(seconds / 60);
	if (minutes < 60) return `prieš ${minutes} min.`;
	const hours = Math.floor(minutes / 60);
	if (hours < 24) return `prieš ${hours} val.`;
	const days = Math.floor(hours / 24);
	if (days < 7) return `prieš ${days} d.`;
	if (days < 30) return `prieš ${Math.floor(days / 7)} sav.`;
	if (days < 365) return `prieš ${Math.floor(days / 30)} mėn.`;
	return `prieš ${Math.floor(days / 365)} m.`;
}

/**
 * Lithuanian noun form for a count: 1 skelbimas, 2 skelbimai, 10 skelbimų, 21 skelbimas.
 * Usage: `${n} ${plural(n, 'skelbimas', 'skelbimai', 'skelbimų')}`
 */
export function plural(n: number, one: string, few: string, many: string): string {
	const abs = Math.abs(Math.trunc(n));
	const last = abs % 10;
	const lastTwo = abs % 100;
	if (last === 1 && lastTwo !== 11) return one;
	if (last === 0 || (lastTwo >= 11 && lastTwo <= 19)) return many;
	return few;
}
