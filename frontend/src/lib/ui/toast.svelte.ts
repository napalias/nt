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
	/** Milliseconds before it disappears. 0 keeps it until dismissed. Default 5000 (errors and toasts with an action: 8000). */
	duration?: number;
}

class ToastStore {
	items = $state<ToastItem[]>([]);
	#next = 1;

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
		const duration = options.duration ?? (tone === 'error' || options.actionLabel ? 8000 : 5000);
		if (duration > 0 && typeof window !== 'undefined') {
			setTimeout(() => this.dismiss(id), duration);
		}
		return id;
	}

	success(message: string, options: Omit<ToastOptions, 'tone'> = {}): number {
		return this.show(message, { ...options, tone: 'success' });
	}

	error(message: string, options: Omit<ToastOptions, 'tone'> = {}): number {
		return this.show(message, { ...options, tone: 'error' });
	}

	dismiss(id: number): void {
		this.items = this.items.filter((t) => t.id !== id);
	}
}

export const toast = new ToastStore();
