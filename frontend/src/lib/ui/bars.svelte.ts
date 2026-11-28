/**
 * The height of the pinned bottom bars (`ActionBar` position bottom) now on the page, so the
 * toasts stack above them instead of over them. A bar registers its element while it is mounted
 * and the store follows its size; the tallest one counts (two bars on one page are rare, and
 * they pin at the same edge).
 */
class BottomBars {
	/** Pixels the toasts are lifted by: 0 when no bottom bar is mounted. */
	height = $state(0);
	#bars = new Map<HTMLElement, number>();

	#update() {
		this.height = Math.max(0, ...this.#bars.values());
	}

	/** Track `el` until the returned function is called. */
	track(el: HTMLElement): () => void {
		const measure = () => {
			this.#bars.set(el, el.getBoundingClientRect().height);
			this.#update();
		};
		measure();
		const observer = new ResizeObserver(measure);
		observer.observe(el);
		return () => {
			observer.disconnect();
			this.#bars.delete(el);
			this.#update();
		};
	}
}

export const bottomBars = new BottomBars();
