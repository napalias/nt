/**
 * Edits that are not saved yet are not thrown away without a word. A page with a form makes one
 * guard and puts one ConfirmDialog next to it:
 *
 *     const guard = new UnsavedGuard(() => dirty);
 *     <ConfirmDialog bind:open={guard.open} {...unsavedDialog} onconfirm={guard.proceed} />
 *
 * While `dirty()` is true:
 * - leaving the page inside the app (a link, the back and forward buttons, `goto`) is held and the
 *   dialog asks; agreeing carries on to where the owner was going (Back and Forward really step
 *   through the history, a link to another site really leaves), "stay" keeps the form as it is;
 * - closing or reloading the tab raises the browser's own prompt (SvelteKit routes the
 *   `beforeunload` event through the same `beforeNavigate` hook, so one hook serves both);
 * - `ask(action)` guards an in-page step that would replace the form (opening another one);
 * - `bypass(action)` runs a step the owner chose to discard with, such as the form's own
 *   "Atšaukti" button, without asking.
 * A link to the page he is already on is not a way out, so it does not ask. With nothing changed
 * nothing asks. Create it while a component is being set up (it registers `beforeNavigate`).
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

/** How long a "he agreed" stays good when no navigation uses it. */
const AGREED_LAPSES_MS = 5000;

interface Pending {
	run: () => void | Promise<void>;
	/** True when running it starts a navigation that will come back through the hook. */
	navigates: boolean;
}

export class UnsavedGuard {
	/** Bind the dialog's `open` to this. */
	open = $state(false);

	readonly #dirty: () => boolean;
	#pending: Pending | null = null;
	// The owner agreed to lose the edits: the next navigation that reaches the hook passes once.
	#agreed = false;
	#agreedTimer: ReturnType<typeof setTimeout> | undefined;

	/**
	 * Let the next navigation through, once. A confirmed step whose navigation never reaches the
	 * hook (a `history.go` with nowhere to go, a `goto` that fails before SvelteKit looks at it)
	 * would leave this set and wave through a later navigation unasked: so it also lapses on its
	 * own after a few seconds, long after any real navigation has come through.
	 */
	#agree(): void {
		this.#agreed = true;
		clearTimeout(this.#agreedTimer);
		this.#agreedTimer = setTimeout(() => (this.#agreed = false), AGREED_LAPSES_MS);
	}

	#consumeAgreed(): boolean {
		if (!this.#agreed) return false;
		this.#agreed = false;
		clearTimeout(this.#agreedTimer);
		return true;
	}

	constructor(dirty: () => boolean) {
		this.#dirty = dirty;
		beforeNavigate((navigation) => {
			if (this.#consumeAgreed()) return;
			if (!this.#dirty()) return;
			const { type, to, from } = navigation;
			// A link to the page he is on goes nowhere: nothing to lose, nothing to ask.
			if ((type === 'link' || type === 'goto') && to && from && to.url.href === from.url.href) {
				return;
			}
			// Stop it. For closing or reloading the tab this is what raises the browser's prompt.
			navigation.cancel();
			if (type === 'leave' || !to) return;
			const target = to.url;
			let run: () => void | Promise<void>;
			if (type === 'popstate' && navigation.delta !== undefined) {
				// SvelteKit has put the history back where it was; step the way he asked to go.
				const delta = navigation.delta;
				run = () => history.go(delta);
			} else if (navigation.willUnload) {
				// Another site, or a link that reloads: `goto` cannot go there.
				run = () => location.assign(target.href);
			} else {
				run = () => goto(target);
			}
			this.#pending = { run, navigates: true };
			this.open = true;
		});
	}

	/** Run `action` now when nothing is unsaved, otherwise after the owner agrees to lose it. */
	ask = (action: () => void | Promise<void>): void => {
		if (!this.#dirty()) {
			void action();
			return;
		}
		this.#pending = { run: action, navigates: false };
		this.open = true;
	};

	/** Run `action`, a navigation the owner chose to discard with, without asking. */
	bypass = async (action: () => void | Promise<void>): Promise<void> => {
		this.#agree();
		try {
			await action();
		} finally {
			this.#consumeAgreed();
		}
	};

	/** The dialog's `onconfirm`: the owner agreed to lose the edits. */
	proceed = async (): Promise<void> => {
		const pending = this.#pending;
		this.#pending = null;
		if (!pending) return;
		if (pending.navigates) this.#agree();
		await pending.run();
	};
}
