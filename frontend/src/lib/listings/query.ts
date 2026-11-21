/**
 * The list page's state lives in the URL. This module turns `?view=new&sort=price_asc&q=...`
 * into a typed `Filters` object and back, and into the query the feed API takes.
 * Pure functions, no DOM: the page and the toolbar share them.
 */
import type { FeedPageQuery, FeedSort, FeedView } from '$lib/api/app';

export const VIEWS: { value: FeedView; label: string }[] = [
	{ value: 'all', label: 'Visi' },
	{ value: 'new', label: 'Nauji' },
	{ value: 'favourites', label: 'Mėgstami' },
	{ value: 'hidden', label: 'Paslėpti' },
	{ value: 'inactive', label: 'Neaktualūs' }
];
export const DEFAULT_VIEW: FeedView = 'all';

export const SORTS: { value: FeedSort; label: string }[] = [
	{ value: 'newest', label: 'Naujausi' },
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

export interface Filters {
	q: string;
	types: string[];
	minPrice: number | null;
	maxPrice: number | null;
	/** Plot size in ares (the API's unit). */
	minPlot: number | null;
	maxPlot: number | null;
	/** Max distance from home in km; null: no limit from the page (the settings limit applies). */
	maxDistKm: number | null;
	showHidden: boolean;
	/** Saved filter id as text, '' for none. */
	saved: string;
}

export const emptyFilters = (): Filters => ({
	q: '',
	types: [],
	minPrice: null,
	maxPrice: null,
	minPlot: null,
	maxPlot: null,
	maxDistKm: null,
	showHidden: false,
	saved: ''
});

const num = (raw: string | null): number | null => {
	if (raw === null || raw.trim() === '') return null;
	const n = Number(raw.replace(',', '.'));
	return Number.isFinite(n) && n >= 0 ? n : null;
};

export function parseFilters(params: URLSearchParams): Filters {
	return {
		q: params.get('q') ?? '',
		types: (params.get('types') ?? '')
			.split(',')
			.filter((t) => PROPERTY_TYPES.some((p) => p.value === t)),
		minPrice: num(params.get('min_price')),
		maxPrice: num(params.get('max_price')),
		minPlot: num(params.get('min_plot')),
		maxPlot: num(params.get('max_plot')),
		maxDistKm: num(params.get('max_km')),
		showHidden: params.get('show_hidden') === '1',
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
	set('min_plot', filters.minPlot);
	set('max_plot', filters.maxPlot);
	set('max_km', filters.maxDistKm);
	set('show_hidden', filters.showHidden ? '1' : null);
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
		f.minPlot !== null || f.maxPlot !== null,
		f.maxDistKm !== null,
		f.showHidden,
		f.saved !== ''
	].filter(Boolean).length;
}

export function toFeedQuery(
	view: FeedView,
	sort: FeedSort,
	page: number,
	f: Filters
): FeedPageQuery {
	return {
		view,
		sort,
		page,
		q: f.q.trim() || undefined,
		property_types: f.types.length ? f.types.join(',') : undefined,
		min_price: f.minPrice ?? undefined,
		max_price: f.maxPrice ?? undefined,
		min_plot_ares: f.minPlot ?? undefined,
		max_plot_ares: f.maxPlot ?? undefined,
		max_home_distance_m: f.maxDistKm !== null ? Math.round(f.maxDistKm * 1000) : undefined,
		show_hidden: f.showHidden || undefined,
		saved_search: f.saved ? Number(f.saved) : undefined
	};
}
