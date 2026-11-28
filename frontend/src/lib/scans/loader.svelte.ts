/**
 * One loadable piece of a page: its data, whether the first load is still going, and the error.
 * Each section of /scans owns one, so a failing section shows its own ErrorNotice with a retry
 * and the rest of the page stays up.
 */
export class Loader<T> {
	data = $state<T | undefined>(undefined);
	/** True until the first answer (or failure). A background refresh does not set it again. */
	loading = $state(true);
	error = $state<unknown>(undefined);
	/**
	 * The failure of the latest refresh when data is already on screen (a timer refresh or a
	 * click), so a page can say "this is older than it looks". Cleared by the next answer.
	 */
	staleError = $state<unknown>(undefined);

	#seq = 0;
	#fetcher: () => Promise<T>;

	constructor(fetcher: () => Promise<T>) {
		this.#fetcher = fetcher;
	}

	/**
	 * Fetch. `quiet` is for the timer refresh: it keeps what is on screen, and a failure then
	 * only shows when there is nothing else to show. A slow older answer never overwrites a newer one.
	 */
	async load(quiet = false): Promise<void> {
		const seq = ++this.#seq;
		if (!quiet) {
			this.loading = this.data === undefined;
			this.error = undefined;
		}
		try {
			const result = await this.#fetcher();
			if (seq !== this.#seq) return;
			this.data = result;
			this.error = undefined;
			this.staleError = undefined;
		} catch (e) {
			if (seq !== this.#seq) return;
			if (this.data !== undefined) this.staleError = e;
			if (!quiet || this.data === undefined) this.error = e;
		} finally {
			if (seq === this.#seq) this.loading = false;
		}
	}

	/** Forget the data, so the next load shows the skeleton (a different filter, say). */
	reset(): void {
		this.data = undefined;
		this.loading = true;
	}
}
