/**
 * Typed client for /api/lan: sharing the app with phones and other devices on the home Wi-Fi.
 * The policy (what a device may open and mark) lives in `backend/apps/personal/lan.py`; the
 * LAN gateway (nginx, `lan_gateway/`) asks it about every request. Types come from the
 * generated `schema.d.ts`.
 *
 * - `getLanMe`: whether this page runs on such a device (through the gateway).
 * - `getLanShare`, `setLanShare`, `newLanKey`: the owner's card on /settings. Mac only: the
 *   gateway refuses them.
 */
import { getJson, sendJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type LanMe = S['LanMeOut'];
export type LanShare = S['LanShareOut'];

export const getLanMe = (init?: RequestInit) => getJson<LanMe>('/api/lan/me', undefined, init);

export const getLanShare = (init?: RequestInit) =>
	getJson<LanShare>('/api/lan/settings', undefined, init);

export const setLanShare = (enabled: boolean) =>
	sendJson<LanShare>('/api/lan/settings', { enabled }, 'PATCH');

/** A new key: every device that joined is signed out. Only while sharing is on (else 409). */
export const newLanKey = () => sendJson<LanShare>('/api/lan/settings/new-key');
