/*
 * Browser notifications for the needs-attention queue. While a tab of the app is open (on the
 * Mac: the browser asks for permission, and only a secure origin such as localhost may show
 * them), every check of the header's count also looks for open items it has not announced:
 * each new one shows one notification. A click opens the item's link: the live browser at
 * the blocked page (/activity?spresti=<id>) for what a browser can solve, otherwise its steps
 * on /scans. The ids already announced are kept in localStorage, so a reload or a second tab
 * does not announce them again.
 */
import { goto } from '$app/navigation';
import { getAttentionItems, type AttentionItem } from '$lib/api/scrapes';

const SEEN_KEY = 'nt.attention.announced';
/** Up to this many new items get a notification each; more get one summary. */
const MAX_SEPARATE = 3;

type Permission = NotificationPermission | 'unsupported';

function readPermission(): Permission {
	if (typeof window === 'undefined' || !('Notification' in window) || !window.isSecureContext) {
		return 'unsupported';
	}
	return Notification.permission;
}

export const browserNotify = $state<{ permission: Permission }>({ permission: readPermission() });

/** Where a click on an item's notification (or its card link) leads, inside the app. */
export function itemHref(item: AttentionItem): string {
	if (item.session_url) return `/activity?spresti=${item.id}`;
	return `/scans#attention-${item.spider}`;
}

function readSeen(): Set<number> {
	try {
		const raw = JSON.parse(localStorage.getItem(SEEN_KEY) ?? '[]');
		return new Set(Array.isArray(raw) ? raw.filter((n) => typeof n === 'number') : []);
	} catch {
		return new Set();
	}
}

/** Show one notification per open item not announced yet. Quiet when it cannot or may not. */
export async function announceNewAttention(): Promise<void> {
	browserNotify.permission = readPermission();
	if (browserNotify.permission !== 'granted') return;
	let items: AttentionItem[];
	try {
		items = await getAttentionItems('open');
	} catch {
		return; // the header's count and /scans show the error
	}
	const seen = readSeen();
	const fresh = items.filter((item) => !seen.has(item.id));
	if (fresh.length > MAX_SEPARATE) {
		// More at once (the first time, say): one summary instead of a pile of pop-ups.
		const note = new Notification(`Laukia jūsų: ${fresh.length}`, {
			body: fresh.map((i) => `${i.source_label}: ${i.kind_label}`).join('\n'),
			tag: 'nt-attention-summary'
		});
		note.onclick = () => {
			window.focus();
			note.close();
			goto('/activity');
		};
	}
	for (const item of fresh.length > MAX_SEPARATE ? [] : fresh) {
		const note = new Notification(`${item.source_label}: ${item.kind_label}`, {
			body: item.session_url
				? `${item.message}\nSpauskite: atidarysiu naršyklę su užblokuotu puslapiu.`
				: item.message,
			tag: `nt-attention-${item.id}`, // a second tab replaces it instead of adding one
			requireInteraction: true
		});
		note.onclick = () => {
			window.focus();
			note.close();
			goto(itemHref(item));
		};
	}
	// Only the open ones are kept: a closed item never comes back under the same id.
	localStorage.setItem(SEEN_KEY, JSON.stringify(items.map((i) => i.id)));
}

/** Ask the browser for permission (needs a click), then announce what is open now. */
export async function enableBrowserNotifications(): Promise<Permission> {
	if (readPermission() === 'unsupported') return 'unsupported';
	browserNotify.permission = await Notification.requestPermission();
	await announceNewAttention();
	return browserNotify.permission;
}
