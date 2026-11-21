/**
 * Typed client for the scan health API (/api/scrapes/*): per-source health, the needs-attention
 * list, and the run history. Types come from the generated `schema.d.ts`, never hand-written,
 * with one exception: see `ScrapeRun` below.
 */
import { getJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type SourceHealth = S['SourceHealthOut'];
export type AttentionProblem = S['AttentionOut'];
export type RunNewListing = S['NewListingOut'];

/** Fields the model has but `ScrapeRunOut` does not expose yet (see `ScrapeRun`). */
type RunExtras = {
	attempt?: number;
	retry_of?: number | null;
	property_type?: string;
};

/**
 * A run as the API sends it, plus three fields the model has (`attempt`, `retry_of`,
 * `property_type`) that `ScrapeRunOut` does not expose yet. They are optional here so the page
 * shows them as soon as the backend adds them to the schema, and shows nothing until then.
 * Once `schema.d.ts` carries them, drop `RunExtras`.
 */
export type ScrapeRun = S['ScrapeRunOut'] & RunExtras;
export type ScrapeRunDetail = S['ScrapeRunDetailOut'] & RunExtras;

/** One row per registry source: is it working, and when is the next try. */
export const getSourceHealth = (init?: RequestInit) =>
	getJson<SourceHealth[]>('/api/scrapes/health', undefined, init);

/** Open scan problems, one per source, with what a person should do about each. */
export const getAttentionProblems = (init?: RequestInit) =>
	getJson<AttentionProblem[]>('/api/scrapes/attention', undefined, init);

/** The run history, newest first. `spider` filters to one source; the server caps `limit` at 500. */
export const getScrapeRuns = (query: { spider?: string; limit?: number } = {}, init?: RequestInit) =>
	getJson<ScrapeRun[]>('/api/scrapes/runs', query, init);

/** One run with its log tail (kept for runs started by the scheduler). */
export const getScrapeRun = (id: number, init?: RequestInit) =>
	getJson<ScrapeRunDetail>(`/api/scrapes/runs/${id}`, undefined, init);

/** Ads first seen while the run was going. */
export const getRunNewListings = (id: number, init?: RequestInit) =>
	getJson<RunNewListing[]>(`/api/scrapes/runs/${id}/new`, undefined, init);

/**
 * How many sources need the owner: the ones in the attention list plus the ones with an open
 * attention item. A source in both counts once, so the header indicator never double counts.
 */
export function countNeedingAttention(problems: AttentionProblem[], health: SourceHealth[]): number {
	const spiders = new Set(problems.map((p) => p.spider));
	for (const row of health) if (row.open_attention > 0) spiders.add(row.spider);
	return spiders.size;
}

/** The same count from the server, for pages that have not loaded the lists (the app shell). */
export async function getAttentionCount(init?: RequestInit): Promise<number> {
	const [problems, health] = await Promise.all([getAttentionProblems(init), getSourceHealth(init)]);
	return countNeedingAttention(problems, health);
}
