/**
 * Plain-Lithuanian reading of the matcher's score breakdown (`DedupPair.signals`,
 * `ListingCluster.signals`; written by `fuzzy.PairScore.as_dict()` in the backend).
 *
 * The owner never sees raw scores: "adresas sutampa, kaina skiriasi 12 %, nuotraukos
 * nesutampa". The input is untyped JSON from the API, so every read is defensive: a missing
 * or odd field just leaves that signal out.
 */
import type { DedupPair, DedupPairHistory, DedupVerdict } from '$lib/api/dedup';

type Json = Record<string, unknown>;

const isObject = (v: unknown): v is Json => typeof v === 'object' && v !== null && !Array.isArray(v);
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** "12 %" from a 0..1 relative difference; "1 %" at least, so "skiriasi 0 %" never appears. */
const percent = (diff: number) => `${Math.max(1, Math.round(diff * 100))} %`;

/** Differences up to this share are called "the same" in words. */
const SAME_WITHIN = 0.02;

export interface Reasons {
	/** What agrees, in the order the owner cares about (address first). */
	agree: string[];
	/** What disagrees or could not be compared. */
	differ: string[];
	/** Hard reasons the matcher gave for "different" (Lithuanian labels from the server). */
	vetoes: string[];
	/**
	 * The same two lists as bare things ("adresas", "kaina 12 %"), for a view that puts its own
	 * "Sutampa:" / "Skiriasi arba nežinoma:" in front, so the verb is not said twice.
	 */
	agreeShort: string[];
	differShort: string[];
}

/** One finding: `text` is a sentence part, `short` the bare thing for a labelled line. */
type Reason = { agree: boolean; text: string; short: string };

/**
 * What an address match means, as what agrees and what differs. A partial match is both, said
 * as two things ("gyvenvietė sutampa" and "gatvė nesutampa arba nenurodyta"), never as one
 * sentence that agrees and disagrees at once.
 */
function addressText(signal: Json): Reason[] {
	switch (signal.match) {
		case 'full':
			return [{ agree: true, text: 'adresas sutampa', short: 'adresas' }];
		case 'street':
			return [
				{ agree: true, text: 'gatvė ta pati', short: 'gatvė' },
				{ agree: false, text: 'namo numeris nesutampa arba nenurodytas', short: 'namo numeris' }
			];
		case 'settlement':
			return [
				{ agree: true, text: 'gyvenvietė ta pati', short: 'gyvenvietė' },
				{ agree: false, text: 'gatvė nesutampa arba nenurodyta', short: 'gatvė' }
			];
		case 'settlement_differs':
			return [{ agree: false, text: 'gyvenvietės skiriasi', short: 'gyvenvietė' }];
		case 'street_differs':
			return [{ agree: false, text: 'gatvės skiriasi', short: 'gatvė' }];
		default:
			return [];
	}
}

/** A compared number: the same within a hair, or off by some share ("kaina 12 %"). */
function ratioText(
	signal: Json,
	subject: string,
	same: string,
	differs: (percent: string) => string
): Reason | null {
	const diff = num(signal.diff);
	if (diff === null) return null;
	return diff <= SAME_WITHIN
		? { agree: true, text: same, short: subject }
		: { agree: false, text: differs(percent(diff)), short: `${subject} ${percent(diff)}` };
}

/** Split a pair's or a group's signals into what agrees and what differs. */
export function readReasons(signals: unknown): Reasons {
	const out: Reasons = { agree: [], differ: [], vetoes: [], agreeShort: [], differShort: [] };
	if (!isObject(signals)) return out;

	if (Array.isArray(signals.vetoes)) {
		for (const veto of signals.vetoes) {
			if (isObject(veto) && typeof veto.label === 'string' && veto.label) out.vetoes.push(veto.label);
		}
	}

	const parts = isObject(signals.signals) ? signals.signals : {};
	// A manual verdict stores no breakdown: say nothing rather than "could not compare".
	if (Object.keys(parts).length === 0) return out;
	// With a hard veto the veto is the reason; the partial matches would only muddy it.
	if (out.vetoes.length) return out;
	const put = (item: Reason | Reason[] | null) => {
		for (const one of Array.isArray(item) ? item : item ? [item] : []) {
			(one.agree ? out.agree : out.differ).push(one.text);
			(one.agree ? out.agreeShort : out.differShort).push(one.short);
		}
	};
	const part = (key: string): Json | null => (isObject(parts[key]) ? (parts[key] as Json) : null);

	const cadastral = part('cadastral');
	if (cadastral) put({ agree: true, text: 'kadastro numeris sutampa', short: 'kadastro numeris' });

	const address = part('address');
	if (address) put(addressText(address));
	else put({ agree: false, text: 'adreso palyginti nepavyko', short: 'adresas (palyginti nepavyko)' });

	const distance = part('distance');
	const meters = distance ? num(distance.meters) : null;
	if (meters !== null) {
		put(
			meters <= 50
				? { agree: true, text: 'taškai žemėlapyje sutampa', short: 'taškai žemėlapyje' }
				: {
						agree: meters <= 250,
						text: `taškai žemėlapyje ${Math.round(meters)} m vienas nuo kito`,
						short: `taškai žemėlapyje (${Math.round(meters)} m vienas nuo kito)`
					}
		);
	}

	const photo = part('photo');
	if (photo) {
		const matches = num(photo.matches) ?? 0;
		put(
			matches > 0
				? {
						agree: true,
						text: matches === 1 ? 'viena nuotrauka sutampa' : `${matches} nuotraukos sutampa`,
						short: matches === 1 ? 'viena nuotrauka' : `${matches} nuotraukos`
					}
				: { agree: false, text: 'nuotraukos nesutampa', short: 'nuotraukos' }
		);
	}

	const price = part('price');
	if (price) put(ratioText(price, 'kaina', 'kaina ta pati', (p) => `kaina skiriasi ${p}`));
	const area = part('area');
	if (area) put(ratioText(area, 'plotas', 'plotas toks pats', (p) => `plotas skiriasi ${p}`));
	const plot = part('plot');
	if (plot) {
		put(ratioText(plot, 'sklypo dydis', 'sklypo dydis toks pats', (p) => `sklypo dydis skiriasi ${p}`));
	}

	const rooms = part('rooms');
	if (rooms) {
		const a = num(rooms.a);
		const b = num(rooms.b);
		if (a !== null && b !== null) {
			put(
				a === b
					? { agree: true, text: 'kambarių skaičius toks pats', short: 'kambarių skaičius' }
					: { agree: false, text: `kambarių ${a} ir ${b}`, short: `kambarių skaičius (${a} ir ${b})` }
			);
		}
	}
	const year = part('year');
	if (year) {
		const a = num(year.a);
		const b = num(year.b);
		if (a !== null && b !== null) {
			put(
				a === b
					? { agree: true, text: 'statybos metai tokie patys', short: 'statybos metai' }
					: { agree: false, text: `statybos metai ${a} ir ${b}`, short: `statybos metai (${a} ir ${b})` }
			);
		}
	}
	return out;
}

const sentence = (parts: string[]) => {
	const text = parts.join(', ');
	return text.charAt(0).toUpperCase() + text.slice(1);
};

/**
 * One line for the "why unsure" place on a pair, in the order the owner reads it: what agrees,
 * then what differs. Falls back to a plain sentence when the matcher left nothing to quote.
 */
export function hesitationLine(signals: unknown): string {
	const { agree, differ, vetoes } = readReasons(signals);
	const parts = [...agree, ...differ];
	if (vetoes.length) parts.push(...vetoes.map((v) => v.toLowerCase()));
	return parts.length ? `${sentence(parts)}.` : 'Automatinis palyginimas neturėjo pakankamai požymių nuspręsti.';
}

/** The same breakdown for a decided pair or a group: what the matcher saw when it decided. */
export function evidenceLine(signals: unknown): string {
	const { agree, differ, vetoes } = readReasons(signals);
	const parts = [...agree, ...differ, ...vetoes.map((v) => v.toLowerCase())];
	return parts.length ? `${sentence(parts)}.` : '';
}

export const decisionLabel = (decision: string): string =>
	decision === 'same' ? 'Tas pats objektas' : decision === 'different' ? 'Skirtingi objektai' : 'Neaišku';

export const verdictLabel = (decision: DedupVerdict): string => decisionLabel(decision);

export const decidedByLabel = (by: string): string =>
	by === 'manual' ? 'Jūs' : by === 'ai' ? 'AI' : 'automatinis palyginimas';

/** Cluster `method` uses the same three values as `decided_by`. */
export const methodLabel = (method: string): string =>
	method === 'manual' ? 'Nustatyta jūsų' : method === 'ai' ? 'Nustatė AI' : 'Nustatyta automatiškai';

/** Why the matcher did not decide two ads of one portal by itself (`signals.same_source.label`, Lithuanian). */
function ownSameSourceLabel(signals: unknown): string {
	const part = isObject(signals) && isObject(signals.same_source) ? signals.same_source : null;
	const label = typeof part?.label === 'string' ? part.label.trim() : '';
	return label && !/[.!?]$/.test(label) ? `${label}.` : label;
}

/**
 * The pair's own label, else the latest earlier state's (a pair the owner sent back to the
 * queue is a manual row and keeps what the matcher said only in its history).
 */
export function sameSourceLabel(pair: DedupPair): string {
	const own = ownSameSourceLabel(pair.signals);
	if (own) return own;
	for (const entry of earlierStates(pair).reverse()) {
		const label = ownSameSourceLabel(entry.signals);
		if (label) return label;
	}
	return '';
}

/** The earlier states with their signals (`signals.history`; the typed `history` has none). */
function earlierStates(pair: DedupPair): Json[] {
	const raw = isObject(pair.signals) && Array.isArray(pair.signals.history) ? pair.signals.history : [];
	return raw.filter(isObject);
}

const hasBreakdown = (signals: unknown) => {
	const { agree, differ, vetoes } = readReasons(signals);
	return agree.length + differ.length + vetoes.length > 0;
};

const listed = (parts: string[]) => (parts.length ? `${parts.join(', ')}.` : '');

/**
 * The "why unsure" reading of a waiting pair as two lines, so what agrees and what differs are
 * never one sentence. A pair the owner sent back to the queue carries no score of its own (a
 * manual row), so the breakdown is taken from the latest earlier state that had one. The
 * items are bare things, because the view puts the label in front: `agree` ("adresas, taškai
 * žemėlapyje.", after "Sutampa:") and `differ` ("kaina 12 %.", after "Skiriasi arba
 * nežinoma:"). Either is '' when empty; both are '' when the matcher left nothing to quote, and
 * `fallback` says so.
 */
export function pairReasonLines(pair: DedupPair): { agree: string; differ: string; fallback: string } {
	let signals: unknown = pair.signals;
	if (!hasBreakdown(signals)) {
		signals = earlierStates(pair)
			.reverse()
			.map((entry) => entry.signals)
			.find(hasBreakdown);
	}
	const { agreeShort, differShort, vetoes } = readReasons(signals);
	const lines = {
		agree: listed(agreeShort),
		differ: listed([...differShort, ...vetoes.map((v) => v.toLowerCase())]),
		fallback: ''
	};
	if (!lines.agree && !lines.differ) lines.fallback = hesitationLine(null);
	return lines;
}

/** One earlier decision: who, and what. A manual "unsure" is the owner sending the pair back. */
const historyStep = (h: DedupPairHistory): string => {
	const who = h.decided_by === 'manual' ? 'jūs' : h.decided_by === 'ai' ? 'AI' : 'automatiškai';
	if (h.decision === 'unsure') return h.decided_by === 'manual' ? 'jūs grąžinote į eilę' : `${who}: neaišku`;
	return `${who}: ${decisionLabel(h.decision).toLowerCase()}`;
};

/**
 * The pair's earlier decisions, oldest first, in one line: "Anksčiau: automatiškai: neaišku →
 * jūs: tas pats objektas". Empty when the pair has no history.
 */
export function historyLine(history: DedupPairHistory[]): string {
	if (!history.length) return '';
	// A pair flipped many times shows only the last few steps.
	const shown = history.slice(-HISTORY_STEPS).map(historyStep).join(' → ');
	return `Anksčiau: ${history.length > HISTORY_STEPS ? '… → ' : ''}${shown}.`;
}

const HISTORY_STEPS = 4;
