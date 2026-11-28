/**
 * Toast store. Call from anywhere (a click handler, a catch block):
 *
 *   toast.success('Išsaugota');
 *   toast.error('Nepavyko paslėpti vietos');
 *   toast.show('Vieta paslėpta', { actionLabel: 'Atšaukti', onaction: undo });
 *
 * `<Toaster />` (mounted once in +layout.svelte) renders the list.
 */

export type ToastTone = 'info' | 'success' | 'error';

export interface ToastItem {
	id: number;
	message: string;
	tone: ToastTone;
	actionLabel?: string;
	onaction?: () => void;
}

export interface ToastOptions {
	tone?: ToastTone;
	/** Button on the toast, e.g. "Atšaukti" for an undo. Clicking it also dismisses the toast. */
	actionLabel?: string;
	onaction?: () => void;
	/**
	 * Milliseconds before it disappears. 0 keeps it until dismissed. Default 5000; errors 8000;
	 * a toast with an action (an undo) 10000. The clock of a toast with an action stops while the pointer or the keyboard
	 * focus is on the toast (`hold`) and runs on from where it stopped when both leave (`release`).
	 */
	duration?: number;
}

/** After the pointer and the focus have left a toast, it stays at least this long. */
const MIN_AFTER_RELEASE_MS = 3000;

interface Clock {
	timer: ReturnType<typeof setTimeout> | undefined;
	/** Milliseconds still to run, as of `since`. */
	left: number;
	since: number;
	/** Who is holding the clock: 'pointer' and/or 'focus'. */
	holds: Set<string>;
}

class ToastStore {
	items = $state<ToastItem[]>([]);
	#next = 1;
	#clocks = new Map<number, Clock>();

	show(message: string, options: ToastOptions = {}): number {
		const tone = options.tone ?? 'info';
		const id = this.#next++;
		this.items.push({
			id,
			message,
			tone,
			actionLabel: options.actionLabel,
			onaction: options.onaction
		});
		const duration =
			options.duration ?? (options.actionLabel ? 10000 : tone === 'error' ? 8000 : 5000);
		if (duration > 0 && typeof window !== 'undefined') {
			const clock: Clock = { timer: undefined, left: duration, since: Date.now(), holds: new Set() };
			clock.timer = setTimeout(() => this.dismiss(id), duration);
			this.#clocks.set(id, clock);
		}
		return id;
	}

	/** The pointer or the focus is on the toast: stop its clock until `release`. */
	hold(id: number, who: 'pointer' | 'focus'): void {
		const clock = this.#clocks.get(id);
		if (!clock) return;
		if (clock.holds.size === 0 && clock.timer !== undefined) {
			clearTimeout(clock.timer);
			clock.timer = undefined;
			clock.left = Math.max(0, clock.left - (Date.now() - clock.since));
		}
		clock.holds.add(who);
	}

	/** The pointer or the focus left the toast; when neither is on it, the clock runs on. */
	release(id: number, who: 'pointer' | 'focus'): void {
		const clock = this.#clocks.get(id);
		if (!clock) return;
		clock.holds.delete(who);
		if (clock.holds.size > 0 || clock.timer !== undefined) return;
		clock.left = Math.max(clock.left, MIN_AFTER_RELEASE_MS);
		clock.since = Date.now();
		clock.timer = setTimeout(() => this.dismiss(id), clock.left);
	}

	success(message: string, options: Omit<ToastOptions, 'tone'> = {}): number {
		return this.show(message, { ...options, tone: 'success' });
	}

	error(message: string, options: Omit<ToastOptions, 'tone'> = {}): number {
		return this.show(message, { ...options, tone: 'error' });
	}

	dismiss(id: number): void {
		const clock = this.#clocks.get(id);
		if (clock) {
			clearTimeout(clock.timer);
			this.#clocks.delete(id);
		}
		this.items = this.items.filter((t) => t.id !== id);
	}
}

export const toast = new ToastStore();
