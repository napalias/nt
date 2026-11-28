/**
 * "Seen" tracking: a card counts as seen once it has been on screen for a moment, not when it
 * flashes past. Ids are batched into one `markSeen` call.
 *
 *   const tracker = createSeenTracker((ids, { leaving }) =>
 *     markSeen(ids, leaving ? { keepalive: true } : undefined));
 *   <article use:trackSeen={{ tracker, id, active: !item.seen_at }}>
 */

const DWELL_MS = 700; // visible this long before it counts
const BATCH_MS = 600; // wait this long to collect a batch

export interface SeenTracker {
	observe(node: Element, id: number): void;
	unobserve(node: Element): void;
	destroy(): void;
}

/** `leaving`: the page is going away, so the request must be one that survives it (keepalive). */
export type SeenFlush = (ids: number[], options: { leaving: boolean }) => void | Promise<void>;

export function createSeenTracker(flush: SeenFlush): SeenTracker {
	const idOf = new WeakMap<Element, number>();
	const dwell = new Map<Element, ReturnType<typeof setTimeout>>();
	const sent = new Set<number>(); // never ask twice for the same id in one page view
	let batch = new Set<number>();
	let batchTimer: ReturnType<typeof setTimeout> | undefined;

	/** Send what is waiting. `leaving`: the page is going away, so the request must outlive it. */
	function sendNow(leaving = false) {
		if (batchTimer) clearTimeout(batchTimer);
		batchTimer = undefined;
		const ids = [...batch];
		batch = new Set();
		if (ids.length) void flush(ids, { leaving });
	}

	function schedule() {
		if (batchTimer) return;
		batchTimer = setTimeout(() => sendNow(), BATCH_MS);
	}

	// Closing the tab or reloading does not destroy the page's components: send the batch then too.
	const onPageHide = () => sendNow(true);
	if (typeof window !== 'undefined') window.addEventListener('pagehide', onPageHide);

	function onIntersect(entries: IntersectionObserverEntry[]) {
		for (const entry of entries) {
			const id = idOf.get(entry.target);
			if (id === undefined) continue;
			const timer = dwell.get(entry.target);
			if (entry.isIntersecting) {
				if (timer || sent.has(id)) continue;
				dwell.set(
					entry.target,
					setTimeout(() => {
						dwell.delete(entry.target);
						sent.add(id);
						batch.add(id);
						schedule();
					}, DWELL_MS)
				);
			} else if (timer) {
				clearTimeout(timer);
				dwell.delete(entry.target);
			}
		}
	}

	// Created on first use: the server render has no IntersectionObserver.
	let observer: IntersectionObserver | null | undefined;
	const getObserver = () => {
		if (observer === undefined) {
			observer =
				typeof IntersectionObserver === 'undefined'
					? null
					: new IntersectionObserver(onIntersect, { threshold: 0.5 });
		}
		return observer;
	};

	return {
		observe(node, id) {
			idOf.set(node, id);
			getObserver()?.observe(node);
		},
		unobserve(node) {
			observer?.unobserve(node);
			const timer = dwell.get(node);
			if (timer) clearTimeout(timer);
			dwell.delete(node);
		},
		destroy() {
			observer?.disconnect();
			for (const t of dwell.values()) clearTimeout(t);
			dwell.clear();
			// Cards that had their moment on screen but whose batch was still waiting: send it now.
			sendNow(true);
			if (typeof window !== 'undefined') {
				window.removeEventListener('pagehide', onPageHide);
			}
		}
	};
}

interface TrackParams {
	tracker: SeenTracker;
	id: number;
	/** False for a card that is already seen: nothing to observe. */
	active: boolean;
}

/** Svelte action: report this card to the tracker while it is unseen. */
export function trackSeen(node: HTMLElement, params: TrackParams) {
	let current = params;
	const sync = () => {
		if (current.active) current.tracker.observe(node, current.id);
		else current.tracker.unobserve(node);
	};
	sync();
	return {
		update(next: TrackParams) {
			current = next;
			sync();
		},
		destroy() {
			current.tracker.unobserve(node);
		}
	};
}
