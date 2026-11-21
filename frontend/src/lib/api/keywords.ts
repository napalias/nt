/**
 * Client for the keyword scoring rules (/api/keywords, backend/apps/personal/keywords_api.py).
 *
 * Types come from the generated `schema.d.ts`, like `lib/api/app.ts`. Rules are never deleted:
 * switch one off with `is_active: false`. Creating, editing or switching off a rule re-scores
 * every ad on the server.
 */
import { getJson, sendJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

/** One rule: an ad that matches any of its stems gets `weight` added to its score. */
export type KeywordRule = S['KeywordRuleOut'];
export type KeywordRuleInput = S['KeywordRuleIn'];
/** Any subset of the input. An explicit null is a 422, so leave a field out instead. */
export type KeywordRulePatch = S['KeywordRulePatch'];
export type KeywordPreview = S['KeywordPreviewOut'];
export type RescoreResult = S['RescoreOut'];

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
