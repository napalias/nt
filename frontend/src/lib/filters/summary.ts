/**
 * Text helpers for saved filters: the one-line summary of a filter's conditions, the property
 * type labels, and the mapping of API validation errors onto form fields.
 */
import { formatDistance, formatNumber, formatPrice } from '$lib/ui/format';
import type { SavedFilter } from '$lib/api/app';

export interface TypeOption {
	value: string;
	/** Singular, for the form's toggle chips. */
	label: string;
	/** Plural nominative, for the summary line ("Namai ir sklypai"). */
	plural: string;
}

/** The six property types a filter can pick, in the order the owner listed them. */
export const PROPERTY_TYPES: TypeOption[] = [
	{ value: 'house', label: 'Namas', plural: 'Namai' },
	{ value: 'plot', label: 'Sklypas', plural: 'Sklypai' },
	{ value: 'cottage', label: 'Sodyba', plural: 'Sodybos' },
	{ value: 'flat', label: 'Butas', plural: 'Butai' },
	{ value: 'part_of_house', label: 'Namo dalis', plural: 'Namo dalys' },
	{ value: 'commercial', label: 'Komercinis', plural: 'Komerciniai' }
];

/** Types a filter really applies: the list, or the older single `property_type` when it is empty. */
export function filterTypes(f: Pick<SavedFilter, 'property_types' | 'property_type'>): string[] {
	if (f.property_types?.length) return [...f.property_types];
	return f.property_type ? [f.property_type] : [];
}

function joinWords(words: string[]): string {
	if (words.length <= 1) return words.join('');
	return `${words.slice(0, -1).join(', ')} ir ${words[words.length - 1]}`;
}

function typesText(types: string[]): string {
	if (!types.length) return 'Visi tipai';
	const words = types.map((t, i) => {
		const plural = PROPERTY_TYPES.find((p) => p.value === t)?.plural ?? t;
		// Only the first word is capitalised: "Namai ir sklypai".
		return i === 0 ? plural : plural.toLowerCase();
	});
	return joinWords(words);
}

function range(
	label: string,
	min: number | null,
	max: number | null,
	format: (n: number) => string,
	unitless: (n: number) => string = format
): string | null {
	if (min !== null && max !== null) return `${label} ${unitless(min)}–${format(max)}`;
	if (max !== null) return `${label} iki ${format(max)}`;
	if (min !== null) return `${label} nuo ${format(min)}`;
	return null;
}

const asNum = (n: number | null | undefined): number | null =>
	typeof n === 'number' && Number.isFinite(n) ? n : null;

/** Number with a unit suffix: 80 -> "80 m²". The unit is dropped from the low end of a range. */
const withUnit = (unit: string) => (n: number) => `${formatNumber(n)} ${unit}`;
const bare = (n: number) => formatNumber(n);

/**
 * "Namai ir sklypai · iki 120 000 € · sklypas 8–20 a · raktažodžiai: miškas".
 * Every condition that is set appears once; nothing set reads "visi tipai · be kitų sąlygų".
 */
export function summarizeFilter(f: SavedFilter): string {
	const parts: string[] = [typesText(filterTypes(f))];
	if (f.listing_type === 'rent') parts.push('nuoma');

	const price = range('', asNum(f.min_price), asNum(f.max_price), formatPrice, bare);
	if (price) parts.push(price.trim());
	const area = range('plotas', asNum(f.min_area_sqm), asNum(f.max_area_sqm), withUnit('m²'), bare);
	if (area) parts.push(area);
	const plot = range('sklypas', asNum(f.min_plot_ares), asNum(f.max_plot_ares), withUnit('a'), bare);
	if (plot) parts.push(plot);
	if (f.rooms !== null && f.rooms !== undefined) parts.push(`kambarių: ${f.rooms}`);
	if (f.is_new_construction === true) parts.push('nauja statyba');
	if (f.is_new_construction === false) parts.push('ne nauja statyba');
	if (f.keywords?.length) parts.push(`raktažodžiai: ${f.keywords.join(', ')}`);

	if (f.lat !== null && f.lat !== undefined && f.lng !== null && f.lng !== undefined) {
		parts.push(`${formatDistance(f.radius_m)} nuo pažymėto taško`);
	}
	if (f.max_home_distance_m) parts.push(`iki ${formatDistance(f.max_home_distance_m)} nuo namų`);
	if (!f.hide_disliked) parts.push('rodo ir nemėgstamas vietas');
	if (f.instant_alert) {
		const score = asNum(f.alert_min_score);
		parts.push(score === null ? 'pranešimas iškart' : `pranešimas iškart, balas nuo ${formatNumber(score)}`);
	}

	return parts.length === 1 && !filterTypes(f).length ? 'Visi tipai · be kitų sąlygų' : parts.join(' · ');
}

// --- API validation errors -> form fields ---

/** The form slots an error can land on. `general` is the form-level fallback. */
export type FormSlot =
	| 'name'
	| 'types'
	| 'price'
	| 'area'
	| 'plot'
	| 'rooms'
	| 'keywords'
	| 'location'
	| 'home'
	| 'alert'
	| 'general';

const FIELD_SLOT: Record<string, FormSlot> = {
	name: 'name',
	property_types: 'types',
	property_type: 'types',
	min_price: 'price',
	max_price: 'price',
	min_area_sqm: 'area',
	max_area_sqm: 'area',
	min_plot_ares: 'plot',
	max_plot_ares: 'plot',
	rooms: 'rooms',
	keywords: 'keywords',
	lat: 'location',
	lng: 'location',
	radius_m: 'location',
	max_home_distance_m: 'home',
	alert_min_score: 'alert'
};

export type SlotErrors = Partial<Record<FormSlot, string>>;

/**
 * Sort a 422 body into per-field messages. Two shapes arrive: Ninja's validation list
 * (`detail: [{loc: ['body', 'payload', 'max_price'], msg}]`) and our own whole-filter check
 * (`detail: "min_price is above max_price; lat and lng go together..."`). Anything that cannot
 * be placed goes to `general`, so no message is dropped.
 */
export function slotErrors(body: unknown, fallback: string): SlotErrors {
	const out: SlotErrors = {};
	const put = (slot: FormSlot, msg: string) => {
		out[slot] = out[slot] ? `${out[slot]}; ${msg}` : msg;
	};
	const detail = body && typeof body === 'object' && 'detail' in body ? (body as { detail: unknown }).detail : fallback;

	if (Array.isArray(detail)) {
		for (const item of detail) {
			const loc = item && typeof item === 'object' && 'loc' in item ? ((item as { loc: unknown }).loc as unknown[]) : [];
			const msg = item && typeof item === 'object' && 'msg' in item ? String((item as { msg: unknown }).msg) : String(item);
			const field = [...loc].reverse().find((l) => typeof l === 'string' && l in FIELD_SLOT) as string | undefined;
			put(field ? FIELD_SLOT[field] : 'general', msg);
		}
		return out;
	}

	for (const problem of String(detail).split(';')) {
		const text = problem.trim();
		if (!text) continue;
		const field = text.match(/\b(min|max)_[a-z_]+\b|\balert_min_score\b|\b(lat|lng|rooms|name|keywords|property_type)\b/)?.[0];
		put(field && field in FIELD_SLOT ? FIELD_SLOT[field] : 'general', text);
	}
	return out;
}
