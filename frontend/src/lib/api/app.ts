/**
 * Typed client for the personal list API: the feed (/api/listings), the owner's settings,
 * disliked locations and marks (/api/me) and saved filters (/api/searches).
 *
 * One shared module on purpose: the list, the map, the locations and the filter pages all
 * need the same calls. Types come from the generated `schema.d.ts`, never hand-written.
 * Add a call here when a page needs one that is missing; do not make a second copy in a page.
 */
import { onLanDevice } from '$lib/lan.svelte';
import { getJson, sendJson, type QueryValue } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type FeedListing = S['FeedListingOut'];
export type FeedListingDetail = S['FeedListingDetailOut'];
export type FeedPage = S['FeedPageOut'];
export type FeedCounts = S['FeedCountsOut'];
export type FeedSource = S['FeedSourceOut'];
export type PriceDrop = S['PriceDropOut'];
export type PriceHistoryEntry = S['PriceHistoryOut'];
export type MapPoint = S['MapPointOut'];
export type MapPoints = S['MapOut'];
export type Settings = S['SettingsOut'];
export type SettingsPatch = S['SettingsPatch'];
export type Visit = S['VisitOut'];
export type DislikedLocation = S['DislikedLocationOut'];
export type DislikedLocationInput = S['DislikedLocationIn'];
export type DislikedLocationPatch = S['DislikedLocationPatch'];
export type Mark = S['MarkOut'];
export type MarkInput = S['MarkIn'];
export type SeenResult = S['SeenOut'];
export type SavedFilter = S['SavedSearchOut'];
export type SavedFilterInput = S['SavedSearchIn'];
export type SavedFilterPatch = S['SavedSearchPatch'];

export type FeedView = S['FeedFilters']['view'];
export type FeedSort = NonNullable<S['FeedPageParams']['sort']>;

/** Every filter the feed and the map accept. All optional; see /api/docs for meanings. */
export type FeedQuery = Partial<S['FeedFilters']> & {
	saved_search?: number | null;
	bbox?: string | null;
	max_home_distance_m?: number | null;
};
export type FeedPageQuery = FeedQuery & Partial<S['FeedPageParams']>;

const asQuery = (query: object) => query as Record<string, QueryValue>;

// --- Feed ---

export const getFeed = (query: FeedPageQuery = {}, init?: RequestInit) =>
	getJson<FeedPage>('/api/listings/', asQuery(query), init);

export const getMapPoints = (query: FeedQuery = {}, init?: RequestInit) =>
	getJson<MapPoints>('/api/listings/map', asQuery(query), init);

export const getListing = (id: number, init?: RequestInit) =>
	getJson<FeedListingDetail>(`/api/listings/${id}`, undefined, init);

// --- Settings and the visit clock ---

export const getSettings = (init?: RequestInit) =>
	getJson<Settings>('/api/me/settings', undefined, init);

export const patchSettings = (patch: SettingsPatch) =>
	sendJson<Settings>('/api/me/settings', patch, 'PATCH');

/**
 * Call once when the list opens, before loading the feed. On a phone of the home Wi-Fi nothing
 * is recorded (null): "new since the last visit" is the owner's clock on the Mac, and the LAN
 * gateway refuses it anyway.
 */
export const recordVisit = async (): Promise<Visit | null> =>
	(await onLanDevice()) ? null : sendJson<Visit>('/api/me/visit');

// --- Disliked locations (never deleted: undo is `is_active: false`) ---

export const getDislikedLocations = (includeInactive = false, init?: RequestInit) =>
	getJson<DislikedLocation[]>(
		'/api/me/disliked-locations',
		{ include_inactive: includeInactive },
		init
	);

export const createDislikedLocation = (input: DislikedLocationInput) =>
	sendJson<DislikedLocation>('/api/me/disliked-locations', input);

export const patchDislikedLocation = (id: number, patch: DislikedLocationPatch) =>
	sendJson<DislikedLocation>(`/api/me/disliked-locations/${id}`, patch, 'PATCH');

// --- Marks: seen, favourite, note. A mark belongs to the property (all its portals). ---

export const setMark = (listingId: number, mark: MarkInput) =>
	sendJson<Mark>(`/api/me/listings/${listingId}/mark`, mark, 'PUT');

export const markSeen = (ids: number[], init?: RequestInit) =>
	sendJson<SeenResult>('/api/me/listings/seen', { ids }, 'POST', init);

// --- Saved filters (DELETE switches a filter off; it is never removed) ---

export const getSavedFilters = (includeInactive = false, init?: RequestInit) =>
	getJson<SavedFilter[]>('/api/searches', { include_inactive: includeInactive }, init);

export const createSavedFilter = (input: SavedFilterInput) =>
	sendJson<SavedFilter>('/api/searches', input);

export const patchSavedFilter = (id: number, patch: SavedFilterPatch) =>
	sendJson<SavedFilter>(`/api/searches/${id}`, patch, 'PATCH');

export const switchOffSavedFilter = (id: number) =>
	sendJson<SavedFilter>(`/api/searches/${id}`, undefined, 'DELETE');

// --- Address search (Nominatim behind the backend) ---

export type GeocodeResult = S['GeocodeResult'];

/**
 * The best matches for an address, city or district. An empty list means nothing was found; a
 * geocoder that does not answer is an `ApiError` (503), so a page can tell the two apart (say
 * it with `geocodeFailure` in `$lib/locations/geo`).
 */
export const geocode = (q: string, init?: RequestInit) =>
	getJson<GeocodeResult[]>('/api/geocode', { q }, init);
