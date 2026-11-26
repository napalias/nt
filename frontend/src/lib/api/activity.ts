/**
 * Typed client for the activity page (/api/activity/) and the live browser
 * (/api/live-browser/*): what runs, what waits, what needs the owner, what got done, and the
 * real browser he watches and drives. Types come from the generated `schema.d.ts`.
 */
import { getJson, sendJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

export type Activity = S['ActivityOut'];
export type LiveBrowser = S['LiveBrowserOut'];
export type LiveBrowserSession = S['SessionOut'];
export type RunningScan = S['RunningOut'];
export type QueuedTask = S['QueuedOut'];
export type OpenAttentionItem = S['AttentionOpenOut'];
export type RecentRun = S['RecentRunOut'];
export type TodayCounts = S['TodayOut'];
export type SourceOption = S['SourceOptionOut'];
export type OpenLiveBrowser = S['OpenIn'];

/** Everything /activity shows, in one answer. */
export const getActivity = (init?: RequestInit) =>
	getJson<Activity>('/api/activity/', undefined, init);

/** What the live browser's screen shows, and whether the live browser runs at all. */
export const getLiveBrowser = (init?: RequestInit) =>
	getJson<LiveBrowser>('/api/live-browser/', undefined, init);

/**
 * Open a source's profile in the live browser. 422: unknown source, a page off its site or a
 * closed item; 409: a session already holds the screen; 503: no live browser runs.
 */
export const openLiveBrowser = (body: OpenLiveBrowser) =>
	sendJson<LiveBrowserSession>('/api/live-browser/open', body);

/** Close the session that holds the screen. 409 when none does. */
export const closeLiveBrowser = () => sendJson<LiveBrowserSession>('/api/live-browser/close');
