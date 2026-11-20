/**
 * Client for the keyword scoring rules (/api/keywords).
 *
 * Hand-written types on purpose: the keywords API was built on another branch and its
 * generated types are not in `schema.d.ts` here yet. After the merge, replace the interfaces
 * below with `components['schemas'][...]` aliases (like `lib/api/app.ts`) and check the names.
 *
 * Rules are never deleted: switch one off with `is_active: false`.
 */
import { getJson, sendJson } from './http';

/** One rule: an ad that matches any of its stems gets `weight` added to its score. */
export interface KeywordRule {
	id: number;
	label: string;
	/** Word stems, folded (lower case, no diacritics) by the server. Each 3 to 60 characters. */
	terms: string[];
	/** Between -10 and +10; the page offers -3 to +3. */
	weight: number;
	is_active: boolean;
	/** Active ads that match the rule now. */
	match_count: number;
}

export interface KeywordRuleInput {
	label: string;
	terms: string[];
	weight?: number;
	is_active?: boolean;
}

/** Any subset of the input. An explicit null is a 422, so leave a field out instead. */
export type KeywordRulePatch = Partial<KeywordRuleInput>;

export interface KeywordPreview {
	/** Active ads that match at least one of the stems. */
	count: number;
	/** Up to 10 of them. */
	samples: { id: number; title: string }[];
}

export interface RescoreResult {
	listings: number;
	changed: number;
	rules: number;
}

/** Heaviest weight first, as the server returns them. */
export const getKeywordRules = (includeInactive = false, init?: RequestInit) =>
	getJson<KeywordRule[]>('/api/keywords/', { include_inactive: includeInactive }, init);

export const createKeywordRule = (input: KeywordRuleInput) =>
	sendJson<KeywordRule>('/api/keywords/', input);

export const patchKeywordRule = (id: number, patch: KeywordRulePatch) =>
	sendJson<KeywordRule>(`/api/keywords/${id}`, patch, 'PATCH');

/** How many active ads the stems would match, before the rule is saved. */
export const previewKeywordTerms = (terms: string[], init?: RequestInit) =>
	sendJson<KeywordPreview>('/api/keywords/preview', { terms }, 'POST', init);

/** Recompute every ad's score from the active rules. */
export const rescoreKeywords = () => sendJson<RescoreResult>('/api/keywords/rescore', {});
