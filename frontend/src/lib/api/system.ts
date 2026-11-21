/**
 * Typed client for the system API (/api/system/*): how much room the Docker disk has left.
 * Types come from the generated `schema.d.ts`, never hand-written.
 */
import { getJson } from './http';
import type { components } from './schema';

type S = components['schemas'];

/**
 * Free and total space (GB) of the disk the backend writes to, the warning threshold
 * (`DISK_WARN_FREE_GB`) and `warning`: free space is below it.
 */
export type DiskStatus = S['DiskOut'];

/** Read-only. A database on a full disk stops accepting writes, hence the warning flag. */
export const getDiskStatus = (init?: RequestInit) =>
	getJson<DiskStatus>('/api/system/disk', undefined, init);
