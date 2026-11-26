/**
 * Typed client for the owner's site list (/api/sites/*): every site in sites.yml with its
 * state, pasting links into it, and the suggestions of site discovery. Types come from the
 * generated `schema.d.ts`.
 */
import { getJson, sendJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type SiteList = S['SitesOut'];
export type SiteRow = S['SiteOut'];
export type AddedLinks = S['LinksOut'];
export type Discovery = S['DiscoveryOut'];
export type DiscoveryRun = S['DiscoveryRunOut'];
export type Suggestion = S['SuggestionOut'];
export type SuggestionResult = S['SuggestionActionOut'];

/** Every site in sites.yml with its state (on, off, skip, new) and any mismatch with the registry. */
export const getSites = (init?: RequestInit) => getJson<SiteList>('/api/sites/', undefined, init);

/**
 * Add the links found in pasted text. A site already listed (or pasted twice) is reported in
 * `duplicates`, not added. 409: sites.yml has a problem and was not changed.
 */
export const addSiteLinks = (text: string) => sendJson<AddedLinks>('/api/sites/links', { text });

/**
 * Search for new sites now (about ten seconds: one request a second to the Brave Search API).
 * 409 while BRAVE_SEARCH_API_KEY is not set. A rejected key or a rate limit is not an HTTP
 * error: it comes back in the run's `error`.
 */
export const discoverSitesNow = () => sendJson<DiscoveryRun>('/api/sites/discover');

/**
 * Put a suggested site into sites.yml (waiting for a crawler). 409: already decided, or
 * sites.yml has a problem and was not changed.
 */
export const addSuggestion = (id: number) =>
	sendJson<SuggestionResult>(`/api/sites/suggestions/${id}/add`);

/** "Nedomina": the site is not suggested again. */
export const dismissSuggestion = (id: number) =>
	sendJson<SuggestionResult>(`/api/sites/suggestions/${id}/dismiss`);
