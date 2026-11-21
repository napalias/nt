/**
 * Typed client for the market endpoints (/api/market): where an ad's asking price sits among
 * similar ads the database holds, and the closest similar ads. The rule behind "similar" and
 * what the numbers are (asking prices of ads online now, not sale prices) is explained in
 * `backend/apps/personal/market.py`. Types come from the generated `schema.d.ts`.
 */
import { getJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type MarketContext = S['MarketContextOut'];
export type MarketRule = S['MarketRuleOut'];
/** ok: numbers and verdict; not_enough: only the count; cannot_compare: no price or no size. */
export type MarketStatus = MarketContext['status'];
export type MarketVerdict = NonNullable<MarketContext['verdict']>;
/** A list item (the same fields as the listing feed) plus its distance and score. */
export type SimilarAd = S['SimilarAdOut'];
export type SimilarAds = S['SimilarOut'];

export const getMarketContext = (listingId: number, init?: RequestInit) =>
	getJson<MarketContext>(`/api/market/context/${listingId}`, undefined, init);

export const getSimilarAds = (listingId: number, limit?: number, init?: RequestInit) =>
	getJson<SimilarAds>(`/api/market/similar/${listingId}`, { limit }, init);
