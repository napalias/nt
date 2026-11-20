/**
 * Small typed fetch helpers for the page code: `getJson`, `sendJson`, `buildQuery`.
 *
 * They throw `ApiError` (status + the server's `detail`) instead of returning a half-empty
 * result, so a page can show the failure with `<ErrorNotice error={e} />` and offer a retry.
 * The older `client.ts` stays as it is; new code should prefer these.
 */

export class ApiError extends Error {
	/** HTTP status, or 0 when the request never got an answer (backend down, offline). */
	readonly status: number;
	/** The server's `detail` field (Django Ninja / DRF style), as text when it can be. */
	readonly detail: string;
	/** The parsed JSON error body, when there was one. */
	readonly body: unknown;

	constructor(status: number, detail: string, body?: unknown) {
		super(detail);
		this.name = 'ApiError';
		this.status = status;
		this.detail = detail;
		this.body = body;
	}
}

export type QueryValue = string | number | boolean | null | undefined | (string | number)[];

/**
 * Build `?a=1&b=2` (or an empty string). Skips undefined, null and '' values; an array becomes
 * a repeated key (`tag=a&tag=b`); booleans become `true` / `false`.
 */
export function buildQuery(params: Record<string, QueryValue> = {}): string {
	const search = new URLSearchParams();
	for (const [key, value] of Object.entries(params)) {
		if (value === undefined || value === null || value === '') continue;
		if (Array.isArray(value)) {
			for (const item of value) search.append(key, String(item));
		} else {
			search.append(key, String(value));
		}
	}
	const text = search.toString();
	return text ? `?${text}` : '';
}

/** Turn whatever the server put in `detail` into one readable line. */
function detailText(detail: unknown, fallback: string): string {
	if (typeof detail === 'string' && detail) return detail;
	if (Array.isArray(detail) && detail.length) {
		// Validation errors: [{ loc: [...], msg: '...' }, ...]
		return detail
			.map((d) => (d && typeof d === 'object' && 'msg' in d ? String((d as { msg: unknown }).msg) : String(d)))
			.join('; ');
	}
	return fallback;
}

async function request<T>(url: string, init: RequestInit): Promise<T> {
	let response: Response;
	try {
		response = await fetch(url, init);
	} catch (e) {
		if (e instanceof DOMException && e.name === 'AbortError') throw e;
		throw new ApiError(0, 'Nepavyko susisiekti su serveriu');
	}

	const text = await response.text();
	let body: unknown = undefined;
	if (text) {
		try {
			body = JSON.parse(text);
		} catch {
			body = text;
		}
	}

	if (!response.ok) {
		const detail =
			body && typeof body === 'object' && 'detail' in body
				? detailText((body as { detail: unknown }).detail, response.statusText)
				: response.statusText || `Klaida ${response.status}`;
		throw new ApiError(response.status, detail, body);
	}
	return body as T;
}

/** GET `path` (with optional query params) and parse the JSON answer. */
export function getJson<T>(
	path: string,
	query?: Record<string, QueryValue>,
	init: RequestInit = {}
): Promise<T> {
	return request<T>(path + buildQuery(query), {
		...init,
		method: 'GET',
		headers: { Accept: 'application/json', ...init.headers }
	});
}

/** Send `body` as JSON with POST (default), PUT, PATCH or DELETE and parse the JSON answer. */
export function sendJson<T>(
	path: string,
	body?: unknown,
	method: 'POST' | 'PUT' | 'PATCH' | 'DELETE' = 'POST',
	init: RequestInit = {}
): Promise<T> {
	return request<T>(path, {
		...init,
		method,
		headers: {
			Accept: 'application/json',
			...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
			...init.headers
		},
		body: body !== undefined ? JSON.stringify(body) : undefined
	});
}

/** One readable line for any thrown value, for toasts and `ErrorNotice`. */
export function errorMessage(e: unknown, fallback = 'Įvyko klaida'): string {
	if (e instanceof ApiError) return e.detail || fallback;
	if (e instanceof Error && e.message) return e.message;
	return fallback;
}
