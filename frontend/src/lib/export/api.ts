/**
 * Client for the CSV export (GET /api/export/listings.csv). It takes the same parameters as the
 * list, so pass it what `toFeedQuery` (lib/listings/query.ts) builds for the list; `page` and
 * `page_size` are dropped because the file holds every match up to the server's row cap.
 */
import type { FeedPageQuery } from '$lib/api/app';
import { ApiError, buildQuery, type QueryValue } from '$lib/api/http';

export const EXPORT_CSV_PATH = '/api/export/listings.csv';

/** The export URL for a list query (no page, no page size). */
export function exportCsvUrl(query: FeedPageQuery = {}): string {
	const { page: _page, page_size: _pageSize, ...filters } = query;
	return EXPORT_CSV_PATH + buildQuery(filters as Record<string, QueryValue>);
}

/** The file name the server proposed (`skelbimai-2026-11-21.csv`), or a fallback. */
function fileName(response: Response): string {
	const header = response.headers.get('Content-Disposition') ?? '';
	const match = /filename="?([^";]+)"?/.exec(header);
	return match?.[1] ?? 'skelbimai.csv';
}

/**
 * Fetch the file and hand it to the browser as a download. Fetching (rather than navigating to
 * the URL) lets a failure be shown as a message instead of a broken download. Throws `ApiError`.
 */
export async function downloadListingsCsv(query: FeedPageQuery = {}): Promise<string> {
	let response: Response;
	try {
		response = await fetch(exportCsvUrl(query), { headers: { Accept: 'text/csv' } });
	} catch {
		throw new ApiError(0, 'Nepavyko susisiekti su serveriu');
	}
	if (!response.ok) {
		let detail = response.statusText || `Klaida ${response.status}`;
		try {
			const body = await response.json();
			if (body && typeof body.detail === 'string') detail = body.detail;
		} catch {
			/* keep the status text */
		}
		throw new ApiError(response.status, detail);
	}
	const name = fileName(response);
	const url = URL.createObjectURL(await response.blob());
	const link = document.createElement('a');
	link.href = url;
	link.download = name;
	document.body.appendChild(link);
	link.click();
	link.remove();
	setTimeout(() => URL.revokeObjectURL(url), 10_000);
	return name;
}
