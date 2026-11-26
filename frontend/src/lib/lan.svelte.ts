/**
 * Where this page runs: on the Mac, or on a phone or other device of the home Wi-Fi that came
 * in through the LAN gateway (README "Telefonas ir kiti įrenginiai").
 *
 * On a device the app hides the links and buttons to what only the Mac may do (settings, scans,
 * filters editing, duplicates, the CSV export, ...) and does not tick the visit clock. That is
 * only tidiness: the gateway is what refuses those pages and API calls.
 *
 *   import { device, macOnlyShown } from '$lib/lan.svelte';
 *   {#if macOnlyShown()}<a href="/settings">…</a>{/if}
 *
 * Asked once per page load. Until the answer comes, Mac-only things stay hidden (so a phone
 * never flashes them); a failed question means the Mac (the gateway always answers it).
 */
import { browser } from '$app/environment';
import { getLanMe } from '$lib/api/lan';

type Where = 'unknown' | 'mac' | 'lan';

class Device {
	where = $state<Where>('unknown');
}

export const device = new Device();

let asked: Promise<boolean> | undefined;

/** Resolves true on a device of the home Wi-Fi, false on the Mac. One request per page load. */
export function onLanDevice(): Promise<boolean> {
	if (!browser) return Promise.resolve(false);
	asked ??= getLanMe()
		.then((answer) => answer.lan === true)
		.catch(() => false)
		.then((lan) => {
			device.where = lan ? 'lan' : 'mac';
			return lan;
		});
	return asked;
}

/** Show a link or button to something only the Mac may do. Reactive (reads `device`). */
export const macOnlyShown = (): boolean => device.where === 'mac';
