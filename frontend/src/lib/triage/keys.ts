/**
 * Keyboard of the triage page: one key per decision. Keys are read by `event.code` (the
 * physical key), so a Lithuanian layout works like an English one. They never fire while a
 * dialog is open or a text field has focus (the note editor, the filter select).
 */

export type TriageAction =
	| 'like'
	| 'skip'
	| 'reject'
	| 'note'
	| 'place'
	| 'open'
	| 'back'
	| 'photo-prev'
	| 'photo-next';

const CODES: Record<string, TriageAction> = {
	KeyF: 'like',
	KeyS: 'skip',
	KeyX: 'reject',
	KeyN: 'note',
	KeyV: 'place',
	KeyO: 'open',
	KeyZ: 'back',
	Backspace: 'back',
	ArrowLeft: 'photo-prev',
	ArrowRight: 'photo-next'
};

/** The shortcut letters shown on the buttons. */
export const KEY_HINTS = {
	like: 'F',
	skip: 'S',
	reject: 'X',
	note: 'N',
	place: 'V',
	open: 'O'
} as const;

export function actionForKey(event: KeyboardEvent): TriageAction | null {
	if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey || event.repeat) return null;
	return CODES[event.code] ?? null;
}

/** Is the key meant for a text control (so a shortcut must stay out of its way)? */
export function isTyping(target: EventTarget | null): boolean {
	if (!(target instanceof HTMLElement)) return false;
	if (target.isContentEditable) return true;
	return ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName);
}

/** A modal dialog is open: the page behind it is inert and must not react. */
export const dialogOpen = (): boolean => document.querySelector('dialog[open]') !== null;
