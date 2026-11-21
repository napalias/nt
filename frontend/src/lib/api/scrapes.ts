/**
 * Typed client for the scan health API (/api/scrapes/*) and the needs-attention queue
 * (/api/attention/*): per-source health, scan problems, the owner's open items, the run history.
 * Types come from the generated `schema.d.ts`, never hand-written, with one exception: see
 * `ScrapeRun` below.
 */
import { buildQuery, getJson, sendJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type SourceHealth = S['SourceHealthOut'];
export type AttentionProblem = S['AttentionOut'];
export type RunNewListing = S['NewListingOut'];
/** An item of the needs-attention queue (what only the owner can fix), from /api/attention/. */
export type AttentionItem = S['AttentionItemOut'];
export type AttentionStatus = 'open' | 'resolved' | 'dismissed' | 'all';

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

// --- The needs-attention queue ---

/** The queue, open items first. The server caps the list (ATTENTION_LIST_LIMIT). */
export const getAttentionItems = (status: AttentionStatus = 'open', init?: RequestInit) =>
	getJson<AttentionItem[]>('/api/attention/', { status }, init);

/** "Solved, carry on": closes the item and queues a new scan of the source. 409 if not open. */
export const resolveAttentionItem = (id: number, note = '') =>
	sendJson<AttentionItem>(`/api/attention/${id}/resolve${buildQuery({ note })}`);

/** Closes the item without a scan. 409 if not open. */
export const dismissAttentionItem = (id: number, note = '') =>
	sendJson<AttentionItem>(`/api/attention/${id}/dismiss${buildQuery({ note })}`);

/**
 * The scan problems the queue does not already cover: a problem whose source has an open item
 * is the same trouble, shown once, as the actionable item.
 */
export function uncoveredProblems(
	items: AttentionItem[],
	problems: AttentionProblem[]
): AttentionProblem[] {
	const covered = new Set(items.map((i) => i.spider));
	return problems.filter((p) => !covered.has(p.spider));
}

/** Rows in the "Reikia dėmesio" list: the open items plus the uncovered scan problems. */
export function countNeedingAttention(items: AttentionItem[], problems: AttentionProblem[]): number {
	return items.length + uncoveredProblems(items, problems).length;
}

/** The same count from the server, for pages that have not loaded the lists (the app shell). */
export async function getAttentionCount(init?: RequestInit): Promise<number> {
	const [items, problems] = await Promise.all([
		getAttentionItems('open', init),
		getAttentionProblems(init)
	]);
	return countNeedingAttention(items, problems);
}
