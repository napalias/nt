/**
 * Typed client for the duplicate pages (/duplicates and the ad detail): the same property
 * advertised on several portals (or on one), as the matcher in `apps/classifier/dedup.py` sees it.
 *
 * Nothing here deletes anything: a verdict records a decision and regroups ads, and every
 * verdict has a real undo ("unsure": the pair goes back to the owner's queue and the groups are
 * put back as far as that is still knowable). Types come from the generated `schema.d.ts`,
 * never hand-written.
 */
import { getJson, sendJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type DedupPair = S['DedupPairOut'];
export type DedupPairHistory = S['PairHistoryOut'];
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

/**
 * The owner's verdict on two ads: "same", "different" or "unsure". "unsure" is the undo of an
 * earlier verdict and also sends a pair the matcher decided back to the owner's queue. Answers
 * 409 (an `ApiError`) when "same" would join ads the owner marked different.
 */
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
 * Take one ad out of a group of any size. It is recorded as a different property from every
 * other member, so no later run puts it back, and the removal is remembered: one "same" between
 * that ad and any member of the group puts it back. Nothing is deleted.
 */
export const removeFromCluster = (clusterId: number, listingId: number) =>
	sendJson<DedupCluster>(`/api/classifier/clusters/${clusterId}/remove`, { listing_id: listingId });

/**
 * The group that holds all of these ads, or null. The ad page needs it to take a source out
 * properly, and the ad detail does not carry its group's id, so this walks the group list
 * (200 a page; a private tool has a few dozen groups).
 */
export async function findClusterWith(listingIds: number[]): Promise<DedupCluster | null> {
	const PAGE = 200;
	for (let offset = 0; offset < 5000; offset += PAGE) {
		const batch = await getClusters({ limit: PAGE, offset });
		const hit = batch.find((c) => listingIds.every((id) => c.listing_ids.includes(id)));
		if (hit) return hit;
		if (batch.length < PAGE) break;
	}
	return null;
}

/** Queue a dedup run now. Answers 202 when started; an `ApiError` with status 503 when the queue is down. */
export const runDedup = () => sendJson<DedupRun>('/api/classifier/dedup');
