/**
 * The list page's state lives in the URL. This module turns `?view=new&sort=price_asc&q=...`
 * into a typed `Filters` object and back, and into the query the feed API takes.
 * Pure functions, no DOM: the page and the toolbar share them.
 */
import type { FeedPageQuery, FeedQuery, FeedSort, FeedView } from '$lib/api/app';
import { STAGES } from '$lib/progress/stages';

export const VIEWS: { value: FeedView; label: string }[] = [
	{ value: 'all', label: 'Visi' },
	{ value: 'new', label: 'Nauji' },
	{ value: 'favourites', label: 'Mėgstami' },
	{ value: 'hidden', label: 'Paslėpti' },
	{ value: 'inactive', label: 'Neaktualūs' },
	// The properties the owner rejected ("Atmesti"). They leave every other tab and show only here.
	{ value: 'rejected', label: 'Atmesta' }
];
export const DEFAULT_VIEW: FeedView = 'all';

export const SORTS: { value: FeedSort; label: string }[] = [
	{ value: 'newest', label: 'Naujausi' },
	{ value: 'oldest', label: 'Ilgiausiai skelbiami' },
	{ value: 'score', label: 'Geriausiai atitinka' },
	{ value: 'price_asc', label: 'Pigiausi' },
	{ value: 'price_desc', label: 'Brangiausi' },
	{ value: 'price_drop', label: 'Labiausiai atpigę' },
	{ value: 'distance', label: 'Arčiausiai namų' }
];
export const DEFAULT_SORT: FeedSort = 'newest';

export const PROPERTY_TYPES = [
	{ value: 'house', label: 'Namai' },
	{ value: 'plot', label: 'Sklypai' }
] as const;

/** Land purposes of the plot filters: the API's codes with its Lithuanian names. */
export const LAND_PURPOSES = [
	{ value: 'house_plot', label: 'Namų valda' },
	{ value: 'agricultural', label: 'Žemės ūkio' },
	{ value: 'forest', label: 'Miškų ūkio' },
	{ value: 'recreational', label: 'Rekreacinė' },
	{ value: 'commercial', label: 'Komercinė' },
	{ value: 'other', label: 'Kita' }
] as const;

/** Utilities of the plot filters (an ad must have all the chosen ones). */
export const UTILITIES = [
	{ value: 'electricity', label: 'Elektra' },
	{ value: 'water', label: 'Vanduo' },
	{ value: 'sewage', label: 'Kanalizacija' },
	{ value: 'gas', label: 'Dujos' },
	{ value: 'paved_road', label: 'Asfaltuotas privažiavimas' }
] as const;

/** The stage filter: "any" is every property that has a stage, then one option per stage. */
export const STAGE_ANY = 'any';
export const STAGE_FILTER_OPTIONS: { value: string; label: string }[] = [
	{ value: STAGE_ANY, label: 'Eigoje' },
	...STAGES.map((s) => ({ value: s.value as string, label: s.label }))
];

export interface Filters {
	q: string;
	types: string[];
	minPrice: number | null;
	maxPrice: number | null;
	/** Smallest living area in m². Judges buildings only: plots have none and stay in the list. */
	minArea: number | null;
	/** Plot size in ares (the API's unit). */
	minPlot: number | null;
	maxPlot: number | null;
	/** Max distance from home in km; null: no limit from the page (the settings limit applies). */
	maxDistKm: number | null;
	showHidden: boolean;
	/** Leave out ads marked reserved. */
	hideReserved: boolean;
	/** Land purpose codes (any of them). Plots only. */
	land: string[];
	/** Utility codes (all of them). */
	utilities: string[];
	/** '' for no stage filter, 'any' for every property with a stage, else stage codes joined by commas. */
	stage: string;
	/** Saved filter id as text, '' for none. */
	saved: string;
}

export const emptyFilters = (): Filters => ({
	q: '',
	types: [],
	minPrice: null,
	maxPrice: null,
	minArea: null,
	minPlot: null,
	maxPlot: null,
	maxDistKm: null,
	showHidden: false,
	hideReserved: false,
	land: [],
	utilities: [],
	stage: '',
	saved: ''
});

const num = (raw: string | null): number | null => {
	if (raw === null || raw.trim() === '') return null;
	const n = Number(raw.replace(',', '.'));
	return Number.isFinite(n) && n >= 0 ? n : null;
};

/** The known values of a comma-separated URL parameter, in the order of the `known` list. */
const knownList = (raw: string | null, known: readonly { value: string }[]): string[] => {
	const asked = (raw ?? '').split(',');
	return known.map((k) => k.value).filter((v) => asked.includes(v));
};

/** A stage parameter cleaned up: 'any', or the known stage codes, or ''. */
const parseStage = (raw: string | null): string => {
	const asked = (raw ?? '').split(',');
	if (asked.includes(STAGE_ANY)) return STAGE_ANY;
	return STAGES.map((s) => s.value as string)
		.filter((v) => asked.includes(v))
		.join(',');
};

/** Does the stage filter ask for rejected properties by name? */
export const stageAsksRejected = (stage: string): boolean => stage.split(',').includes('rejected');

export function parseFilters(params: URLSearchParams): Filters {
	return {
		q: params.get('q') ?? '',
		types: (params.get('types') ?? '')
			.split(',')
			.filter((t) => PROPERTY_TYPES.some((p) => p.value === t)),
		minPrice: num(params.get('min_price')),
		maxPrice: num(params.get('max_price')),
		minArea: num(params.get('min_area')),
		minPlot: num(params.get('min_plot')),
		maxPlot: num(params.get('max_plot')),
		maxDistKm: num(params.get('max_km')),
		showHidden: params.get('show_hidden') === '1',
		hideReserved: params.get('hide_reserved') === '1',
		land: knownList(params.get('land'), LAND_PURPOSES),
		utilities: knownList(params.get('utilities'), UTILITIES),
		stage: parseStage(params.get('stage')),
		saved: params.get('saved') ?? ''
	};
}

export function parseView(params: URLSearchParams): FeedView {
	const v = params.get('view');
	return VIEWS.find((x) => x.value === v)?.value ?? DEFAULT_VIEW;
}

export function parseSort(params: URLSearchParams): FeedSort {
	const s = params.get('sort');
	return SORTS.find((x) => x.value === s)?.value ?? DEFAULT_SORT;
}

export function parsePage(params: URLSearchParams): number {
	const p = Number(params.get('page'));
	return Number.isInteger(p) && p >= 1 ? p : 1;
}

/** Write the filters into a copy of `base` (view, sort and unknown params are kept; page is dropped). */
export function filtersToParams(filters: Filters, base: URLSearchParams): URLSearchParams {
	const out = new URLSearchParams(base);
	const set = (key: string, value: string | number | null) => {
		if (value === null || value === '') out.delete(key);
		else out.set(key, String(value));
	};
	set('q', filters.q.trim());
	set('types', filters.types.join(','));
	set('min_price', filters.minPrice);
	set('max_price', filters.maxPrice);
	set('min_area', filters.minArea);
	set('min_plot', filters.minPlot);
	set('max_plot', filters.maxPlot);
	set('max_km', filters.maxDistKm);
	set('show_hidden', filters.showHidden ? '1' : null);
	set('hide_reserved', filters.hideReserved ? '1' : null);
	set('land', filters.land.join(','));
	set('utilities', filters.utilities.join(','));
	set('stage', filters.stage);
	set('saved', filters.saved);
	out.delete('page');
	return out;
}

/** The filters as one comparable string, to tell "the same filters" from "changed". */
export const filterKey = (f: Filters) => filtersToParams(f, new URLSearchParams()).toString();

/** How many of the toolbar's filters are on (the count on the "Filtrai" button). */
export function activeFilterCount(f: Filters): number {
	return [
		f.q.trim() !== '',
		f.types.length > 0,
		f.minPrice !== null || f.maxPrice !== null,
		f.minArea !== null,
		f.minPlot !== null || f.maxPlot !== null,
		f.maxDistKm !== null,
		f.showHidden,
		f.hideReserved,
		f.land.length > 0,
		f.utilities.length > 0,
		f.stage !== '',
		f.saved !== ''
	].filter(Boolean).length;
}

/**
 * The one place the filters become the API's field names (the feed and the map endpoint take the
 * same `FeedFilters`). `view`, `sort`, `page` and whatever else a page adds are not its business.
 */
function filtersToApi(f: Filters): FeedQuery {
	return {
		q: f.q.trim() || undefined,
		property_types: f.types.length ? f.types.join(',') : undefined,
		min_price: f.minPrice ?? undefined,
		max_price: f.maxPrice ?? undefined,
		min_area_sqm: f.minArea ?? undefined,
		min_plot_ares: f.minPlot ?? undefined,
		max_plot_ares: f.maxPlot ?? undefined,
		max_home_distance_m: f.maxDistKm !== null ? Math.round(f.maxDistKm * 1000) : undefined,
		show_hidden: f.showHidden || undefined,
		hide_reserved: f.hideReserved || undefined,
		land_purpose: f.land.length ? f.land.join(',') : undefined,
		utilities: f.utilities.length ? f.utilities.join(',') : undefined,
		stage: f.stage || undefined,
		// Rejected properties stay off every tab but their own ("Atmesta"). A stage filter that
		// names "rejected" brings them back (the API ANDs the two, so both cannot be sent).
		hide_rejected: stageAsksRejected(f.stage) ? undefined : true,
		saved_search: f.saved ? Number(f.saved) : undefined
	};
}

/** The query of the list, triage and the export: the filters plus the tab, the sort and the page. */
export function toFeedQuery(
	view: FeedView,
	sort: FeedSort,
	page: number,
	f: Filters
): FeedPageQuery {
	return { view, sort, page, ...filtersToApi(f) };
}

/**
 * The query of the map: the same filters, no sort and no page (it loads every matching pin), and
 * its own switch for ads that left their portal. A saved filter id that is not a number narrows
 * nothing (the map has always ignored a stale link's `saved`; the list sends it and is refused).
 */
export function toMapQuery(view: FeedView, includeInactive: boolean, f: Filters): FeedQuery {
	const saved = Number.isFinite(Number(f.saved)) ? f.saved : '';
	return { view, ...filtersToApi({ ...f, saved }), include_inactive: includeInactive };
}

/**
 * The filters the map has no control for: what is left of `f` when its own controls are off. The
 * type switch offers one type or none, so one type is its control; several types (the list's
 * `types=house,plot`, which leaves the other property types out) are a filter it cannot show.
 */
export function listOnlyFilters(f: Filters): Filters {
	return { ...f, types: f.types.length > 1 ? f.types : [], showHidden: false, saved: '' };
}

/** The URL parameters of `listOnlyFilters`: the ones the map's "Valyti" removes, and nothing else. */
export const LIST_ONLY_PARAMS = [
	'q',
	'min_price',
	'max_price',
	'min_area',
	'min_plot',
	'max_plot',
	'max_km',
	'hide_reserved',
	'land',
	'utilities',
	'stage',
	// Present only when it names several types (one type is turned into the map's `type`).
	'types'
] as const;
