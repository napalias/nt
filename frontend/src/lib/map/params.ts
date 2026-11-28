/**
 * The map's address. It has its own names for two of its controls (`type`, `hidden`) and takes
 * the list's names for the same filters (`types`, `show_hidden`) and for all the others. Pure
 * functions, no DOM: the route's load function and the page share them.
 */
import { PROPERTY_TYPES, parseFilters, type Filters } from '$lib/listings/query';

/** `type` as the switch offers it: exactly `house` or `plot`; anything else narrows nothing. */
const singleType = (raw: string | null): string | null =>
	PROPERTY_TYPES.find((t) => t.value === raw)?.value ?? null;

/**
 * The address with the list's names for the map's own controls turned into the map's names, so
 * a control always finds its filter under one name:
 *   types=plot       becomes  type=plot        (one known type)
 *   types=xyz        is dropped                (no known type)
 *   types=house,plot stays (known types only)  (several types are a filter: the API then leaves
 *                                               out the other property types; the switch shows
 *                                               "Visi" and the bar's "Valyti" removes it)
 *   show_hidden=1    becomes  hidden=1         (anything else drops it)
 * When both names arrive the list's name wins (the map's names are the older ones), so
 * `?type=house&types=plot` is plots and `?hidden=1&show_hidden=0` is not showing hidden ads.
 * One exception: several types in `types` next to one known `type` give way to the `type`, which
 * is what a click on the type switch leaves behind, and that click must work.
 * Every other parameter, `at` included, is kept as it is.
 */
export function canonicalMapParams(params: URLSearchParams): URLSearchParams {
	const out = new URLSearchParams(params);
	if (out.has('types')) {
		const types = parseFilters(new URLSearchParams({ types: out.get('types') ?? '' })).types;
		if (types.length > 1 && singleType(out.get('type')) !== null) {
			out.delete('types');
		} else {
			out.delete('type');
			if (types.length === 1) {
				out.delete('types');
				out.set('type', types[0]);
			} else if (types.length > 1) {
				out.set('types', types.join(','));
			} else {
				out.delete('types');
			}
		}
	}
	if (out.has('show_hidden')) {
		const on = out.get('show_hidden') === '1';
		out.delete('show_hidden');
		out.delete('hidden');
		if (on) out.set('hidden', '1');
	}
	return out;
}

/** The search string the address should have, or null when it is the map's own already. */
export function canonicalMapSearch(params: URLSearchParams): string | null {
	const canonical = canonicalMapParams(params).toString();
	return canonical === params.toString() ? null : canonical;
}

/** Every filter in force on the map's address, read the way the list reads its own. */
export function mapFilters(params: URLSearchParams): Filters {
	const own = canonicalMapParams(params);
	const asList = new URLSearchParams(own);
	const type = singleType(own.get('type'));
	if (type !== null) asList.set('types', type);
	if (own.get('hidden') === '1') asList.set('show_hidden', '1');
	return parseFilters(asList);
}
