/**
 * Typed client for the daily digest card on /settings: which channels are set up, how the last
 * digests went, and a preview / send-now button. Types come from the generated `schema.d.ts`.
 */
import { getJson, sendJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type DigestStatus = S['DigestStatusOut'];
export type DigestLog = S['DigestLogOut'];
export type DigestSendResult = S['DigestSendOut'];
export type DigestChannelResult = S['DigestChannelOut'];

export const getDigestStatus = (init?: RequestInit) =>
	getJson<DigestStatus>('/api/digest/status', undefined, init);

/** Build today's digest and return its text; nothing is sent or recorded. */
export const previewDigest = () =>
	sendJson<DigestSendResult>('/api/digest/send', { dry_run: true, force: false });

/**
 * Send the digest now on every configured channel. `force` is never set from the UI: the
 * server already sends each ad once per channel, and once a day unless forced.
 */
export const sendDigestNow = () =>
	sendJson<DigestSendResult>('/api/digest/send', { dry_run: false, force: false });
