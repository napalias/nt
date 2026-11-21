/**
 * Keyword hits are stored by the scoring job as a JSON list of `{ rule_id, label, weight }`.
 * The API types the list as `unknown[]`, so it is read defensively here (a malformed entry is
 * skipped, never thrown on).
 */

export interface KeywordHit {
	label: string;
	weight: number | null;
}

export function readKeywordHits(raw: unknown[] | null | undefined): KeywordHit[] {
	const out: KeywordHit[] = [];
	for (const hit of raw ?? []) {
		if (typeof hit === 'string' && hit.trim()) {
			out.push({ label: hit.trim(), weight: null });
		} else if (hit && typeof hit === 'object') {
			const h = hit as { label?: unknown; weight?: unknown };
			if (typeof h.label === 'string' && h.label.trim()) {
				out.push({
					label: h.label.trim(),
					weight: typeof h.weight === 'number' && Number.isFinite(h.weight) ? h.weight : null
				});
			}
		}
	}
	return out;
}

/** "+3" for a positive score, "-2" for a negative one, as the badge shows it. */
export function formatScore(score: number): string {
	const rounded = Math.round(score * 10) / 10;
	const text = new Intl.NumberFormat('lt-LT', { maximumFractionDigits: 1 }).format(rounded);
	return rounded > 0 ? `+${text}` : text;
}
