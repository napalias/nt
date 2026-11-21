/**
 * What an owner verdict did, in plain Lithuanian, for the toasts and notices of the duplicate
 * pages and the ad page.
 *
 * The undo ("unsure") answers `pair.signals.undo = { from, regrouped }`: `from` is the decision
 * it replaced, `regrouped` says what became of the groups. Every value is told honestly: the
 * pair is back in the queue in all of them, but the groups were not always put back, and the
 * owner is told which and why.
 */
import type { DedupPair } from '$lib/api/dedup';
import { ApiError } from '$lib/api/http';

type Json = Record<string, unknown>;
const isObject = (v: unknown): v is Json => typeof v === 'object' && v !== null && !Array.isArray(v);

export interface UndoReport {
	/** What to tell the owner. */
	text: string;
	/** False when the pair is back but the groups were not (the owner should read the text). */
	groupsRestored: boolean;
}

/** The `regrouped` values the server can answer (apps/classifier/dedup.py, `_undo`). */
export type Regrouped = 'restored' | 'nothing' | 'already_split' | 'cluster_gone' | 'blocked' | 'elsewhere';

export function readUndo(signals: unknown): { from: string | null; regrouped: string | null } {
	const undo = isObject(signals) && isObject(signals.undo) ? signals.undo : null;
	return {
		from: typeof undo?.from === 'string' ? undo.from : null,
		regrouped: typeof undo?.regrouped === 'string' ? undo.regrouped : null
	};
}

const BACK = 'Pora vėl laukia sprendimo.';

/** The answer to an "unsure" verdict, as one message. `pair` is the `pair` of the 200 answer. */
export function undoReport(pair: DedupPair): UndoReport {
	const { from, regrouped } = readUndo(pair.signals);
	// The state the undo replaced is the last entry of the pair's history.
	const before = pair.history.at(-1);
	const byMatcher = before !== undefined && before.decided_by !== 'manual';

	switch (regrouped) {
		case 'restored':
			return {
				groupsRestored: true,
				text:
					from === 'different'
						? `Sprendimas atšauktas: skelbimas grįžo į savo grupę. ${BACK}`
						: `Sprendimas atšauktas: sujungimas panaikintas. ${BACK}`
			};
		case 'already_split':
			return {
				groupsRestored: false,
				text: `${BACK} Šie skelbimai jau nebuvo vienoje grupėje, todėl grupių nekeitėme.`
			};
		case 'cluster_gone':
			return {
				groupsRestored: false,
				text: `${BACK} Grupės, kurios sprendimas lietė, nebėra, todėl grupių nekeitėme.`
			};
		case 'blocked':
			return {
				groupsRestored: false,
				text: `${BACK} Skelbimas į grupę negrįžo: jūs jau pažymėjote jį kaip kitą objektą nei kitas tos grupės skelbimas. Pakeiskite ir tą sprendimą (skiltis „Istorija“, „Keisti sprendimą“).`
			};
		case 'elsewhere':
			return {
				groupsRestored: false,
				text: `${BACK} Skelbimas dabar yra kitoje grupėje, todėl į ankstesnę negrąžintas.`
			};
		default: {
			// "nothing": there was no group change of the owner's to take back.
			if (byMatcher && from === 'same') {
				return {
					groupsRestored: true,
					text: `${BACK} Automatinis sujungimas liko, kol nuspręsite kitaip; grupę galima išskirti skiltyje „Sujungti“.`
				};
			}
			return { groupsRestored: true, text: `Sprendimas atšauktas. ${BACK}` };
		}
	}
}

/** Why a "same" was refused (409). The server's text names raw ad numbers, so it is not shown. */
export const CONFLICT_TEXT =
	'Nesujungta: bent vienas iš šių skelbimų jau pažymėtas kaip kitas objektas nei kitas tos grupės skelbimas. Pirmiau pakeiskite tą sprendimą (skiltis „Istorija“, „Keisti sprendimą“).';

export const isConflict = (e: unknown): boolean => e instanceof ApiError && e.status === 409;
