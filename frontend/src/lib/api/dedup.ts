/**
 * Typed client for the duplicate pages (/duplicates and the ad detail): the same property
 * advertised on several portals, as the matcher in `apps/classifier/dedup.py` sees it.
 *
 * Nothing here deletes anything: a verdict records a decision and regroups ads. Types come
 * from the generated `schema.d.ts`, never hand-written.
 */
import { getJson, sendJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type DedupPair = S['DedupPairOut'];
export type DedupListing = S['ListingBriefOut'];
export type DedupCluster = S['ClusterOut'];
export type ClusterMember = S['ClusterMemberOut'];
export type DedupVerdict = S['VerdictIn']['decision'];
export type VerdictResult = S['VerdictOut'];
export type DedupRun = S['DedupRunOut'];

/** Who decided a pair or a group: the matcher's own comparison, the AI judge or the owner. */
export type DecidedBy = 'fuzzy' | 'ai' | 'manual';

export interface PairQuery {
	decision?: 'same' | 'different' | 'unsure';
	decided_by?: DecidedBy;
	listing_id?: number;
	limit?: number;
	offset?: number;
}

/** Pair verdicts, newest first. `decision: 'unsure'` lists the pairs waiting for the owner. */
export const getDedupPairs = (query: PairQuery = {}, init?: RequestInit) =>
	getJson<DedupPair[]>('/api/classifier/dedup/pairs', { ...query }, init);

/** The owner's verdict on two ads. A manual verdict replaces any earlier one for the pair. */
export const sendVerdict = (
	listingA: number,
	listingB: number,
	decision: DedupVerdict,
	init: RequestInit = {}
) =>
	sendJson<VerdictResult>(
		'/api/classifier/dedup/verdict',
		{ listing_a: listingA, listing_b: listingB, decision },
		'POST',
		init
	);

/** Groups of ads that are one property, newest change first (groups of one are left out). */
export const getClusters = (query: { limit?: number; offset?: number } = {}, init?: RequestInit) =>
	getJson<DedupCluster[]>('/api/classifier/clusters', { ...query }, init);

/**
 * Take one ad out of a group. It is recorded as a different property from every other member,
 * so no later run puts it back. Nothing is deleted.
 */
export const removeFromCluster = (clusterId: number, listingId: number) =>
	sendJson<DedupCluster>(`/api/classifier/clusters/${clusterId}/remove`, { listing_id: listingId });

/** Queue a dedup run now. Answers 202 when started; an `ApiError` with status 503 when the queue is down. */
export const runDedup = () => sendJson<DedupRun>('/api/classifier/dedup');
