/**
 * Turn a failed save into messages that sit next to the field they belong to.
 *
 * Django Ninja answers a bad body with 422 and `detail: [{ type, loc, msg, ctx }]`, or
 * with a plain `detail` string for a rule it checks itself. `ApiError.body` keeps the parsed
 * answer, so `loc` can still tell which field it was after `http.ts` flattened it to one line.
 */
import { ApiError } from '$lib/api/http';
import { formatDistance } from '$lib/ui';

interface Entry {
	type?: string;
	loc?: unknown[];
	msg?: string;
	ctx?: Record<string, unknown>;
}

/**
 * @param fields maps an API field name (`radius_m`, `lat`, ...) to the form field it shows on.
 * @returns messages by form field; `form` holds what belongs to no field (also a network error).
 */
export function fieldErrors<K extends string>(
	e: unknown,
	fields: Record<string, K>
): Partial<Record<K | 'form', string>> {
	const out: Partial<Record<K | 'form', string>> = {};
	if (!(e instanceof ApiError)) {
		out.form = e instanceof Error && e.message ? e.message : 'Nepavyko išsaugoti';
		return out;
	}
	const detail = (e.body as { detail?: unknown } | undefined)?.detail;
	if (e.status === 422 && Array.isArray(detail)) {
		for (const raw of detail as Entry[]) {
			const loc = (raw.loc ?? []).map(String);
			const apiField = [...loc].reverse().find((part) => part in fields);
			const target: K | 'form' = apiField ? fields[apiField] : 'form';
			if (!(target in out)) out[target] = describe(raw, apiField);
		}
		if (Object.keys(out).length) return out;
	}
	out.form = e.detail || 'Nepavyko išsaugoti';
	return out;
}

function describe(entry: Entry, apiField: string | undefined): string {
	const { type, ctx, msg } = entry;
	if (apiField === 'lat' || apiField === 'lng') return 'Taškas turi būti Lietuvoje';
	if (type === 'greater_than_equal' && typeof ctx?.ge === 'number') {
		return `Per mažai: mažiausia reikšmė ${formatDistance(ctx.ge)}`;
	}
	if (type === 'less_than_equal' && typeof ctx?.le === 'number') {
		return `Per daug: didžiausia reikšmė ${formatDistance(ctx.le)}`;
	}
	if (type === 'string_too_long' && typeof ctx?.max_length === 'number') {
		return `Per ilgas tekstas: ne daugiau kaip ${ctx.max_length} ženklų`;
	}
	return msg || 'Netinkama reikšmė';
}
