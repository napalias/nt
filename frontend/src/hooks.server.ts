import type { HandleFetch } from '@sveltejs/kit';

// Server-side `fetch('/api/...')` in a load function never passes through Vite's dev proxy:
// SvelteKit answers same-origin requests itself and finds no route. Send them to the backend.
const API_TARGET = process.env.API_PROXY_TARGET ?? 'http://backend:8000';

// The mark the LAN gateway puts on every request it lets through (lan_gateway/, and
// GATEWAY_HEADER in backend/apps/personal/lan.py). The backend holds a marked request to the
// phones' allowlist and to the phone's own cookie.
const GATEWAY_HEADER = 'x-nt-lan-gateway';

export const handleFetch: HandleFetch = async ({ event, request, fetch }) => {
	const url = new URL(request.url);
	const sameOrigin = url.origin === event.url.origin;
	if (sameOrigin && (url.pathname.startsWith('/api/') || url.pathname.startsWith('/health'))) {
		const forwarded = new Request(API_TARGET + url.pathname + url.search, request);
		// A page asked for through the gateway (a phone) is built here, on the Mac. Without the
		// mark the backend would take this fetch for the Mac's own and answer with the Mac's
		// rights, and the answer would go out in the page's HTML. Pass the mark on, with the
		// phone's cookie, so the fetch is held to the phone's rules.
		const mark = event.request.headers.get(GATEWAY_HEADER);
		if (mark !== null) {
			forwarded.headers.set(GATEWAY_HEADER, mark);
			const cookie = event.request.headers.get('cookie');
			if (cookie === null) forwarded.headers.delete('cookie');
			else forwarded.headers.set('cookie', cookie);
		}
		return fetch(forwarded);
	}
	return fetch(request);
};
