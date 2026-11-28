import { redirect } from '@sveltejs/kit';
import { canonicalMapSearch } from '$lib/map/params';

/**
 * An address that carries the list's names for the map's own controls (`types`, `show_hidden`)
 * is rewritten once, before the page opens, to the map's names (`type`, `hidden`), so the type
 * switch and the hidden chip show what is in force and use one name when he changes them. A
 * redirect replaces the address in the history, so Back does not return to the old spelling.
 */
export function load({ url }) {
	const search = canonicalMapSearch(url.searchParams);
	if (search !== null) redirect(307, `${url.pathname}${search ? `?${search}` : ''}${url.hash}`);
}
