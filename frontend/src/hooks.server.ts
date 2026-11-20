import type { HandleFetch } from '@sveltejs/kit';

// Server-side `fetch('/api/...')` in a load function never passes through Vite's dev proxy:
// SvelteKit answers same-origin requests itself and finds no route. Send them to the backend.
const API_TARGET = process.env.API_PROXY_TARGET ?? 'http://backend:8000';

export const handleFetch: HandleFetch = async ({ event, request, fetch }) => {
	const url = new URL(request.url);
	const sameOrigin = url.origin === event.url.origin;
	if (sameOrigin && (url.pathname.startsWith('/api/') || url.pathname.startsWith('/health'))) {
		return fetch(new Request(API_TARGET + url.pathname + url.search, request));
	}
	return fetch(request);
};
