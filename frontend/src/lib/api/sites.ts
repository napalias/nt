/**
 * Typed client for the owner's site list (/api/sites/*): every site in sites.yml with its
 * state, and pasting links into it. Types come from the generated `schema.d.ts`.
 */
import { getJson, sendJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type SiteList = S['SitesOut'];
export type SiteRow = S['SiteOut'];
export type AddedLinks = S['LinksOut'];

/** Every site in sites.yml with its state (on, off, skip, new) and any mismatch with the registry. */
export const getSites = (init?: RequestInit) => getJson<SiteList>('/api/sites/', undefined, init);

/**
 * Add the links found in pasted text. A site already listed (or pasted twice) is reported in
 * `duplicates`, not added. 409: sites.yml has a problem and was not changed.
 */
export const addSiteLinks = (text: string) => sendJson<AddedLinks>('/api/sites/links', { text });
