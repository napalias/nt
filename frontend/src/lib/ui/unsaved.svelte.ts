/**
 * Edits that are not saved yet are not thrown away without a word. A page with a form makes one
 * guard and puts one ConfirmDialog next to it:
 *
 *     const guard = new UnsavedGuard(() => dirty);
 *     <ConfirmDialog bind:open={guard.open} {...unsavedDialog} onconfirm={guard.proceed} />
 *
 * While `dirty()` is true:
 * - leaving the page inside the app (a link, the back button, `goto`) is held and the dialog asks;
 *   agreeing carries on to where the owner was going, "stay" keeps the form as it is;
 * - closing or reloading the tab raises the browser's own prompt (SvelteKit routes the
 *   `beforeunload` event through the same `beforeNavigate` hook, so one hook serves both);
 * - `ask(action)` guards an in-page step that would replace the form (opening another one).
 * With nothing changed nothing asks. Create it while a component is being set up (it registers
 * `beforeNavigate`).
 */
import { beforeNavigate, goto } from '$app/navigation';

/** The words of the dialog, for `<ConfirmDialog {...unsavedDialog} />`. */
export const unsavedDialog = {
	title: 'Atmesti neišsaugotus pakeitimus?',
	message: 'Pakeitimai, kurių neišsaugojote, bus prarasti.',
	confirmLabel: 'Atmesti pakeitimus',
	cancelLabel: 'Grįžti prie redagavimo',
	tone: 'danger'
} as const;

export class UnsavedGuard {
	/** Bind the dialog's `open` to this. */
	open = $state(false);

	readonly #dirty: () => boolean;
	#pending: (() => void | Promise<void>) | null = null;
	#agreed = false;

	constructor(dirty: () => boolean) {
		this.#dirty = dirty;
		beforeNavigate((navigation) => {
			if (this.#agreed || !this.#dirty()) return;
			// Stop it. For closing or reloading the tab this is what raises the browser's prompt.
			navigation.cancel();
			if (navigation.type === 'leave' || !navigation.to) return;
			const target = navigation.to.url;
			this.#pending = () => goto(target);
			this.open = true;
		});
	}

	/** Run `action` now when nothing is unsaved, otherwise after the owner agrees to lose it. */
	ask = (action: () => void | Promise<void>): void => {
		if (!this.#dirty()) {
			void action();
			return;
		}
		this.#pending = action;
		this.open = true;
	};

	/** The dialog's `onconfirm`: the owner agreed to lose the edits. */
	proceed = async (): Promise<void> => {
		const action = this.#pending;
		this.#pending = null;
		this.#agreed = true;
		try {
			await action?.();
		} finally {
			this.#agreed = false;
		}
	};
}
