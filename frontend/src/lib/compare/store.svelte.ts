/**
 * The ads the owner picked for the side-by-side page: at most four listing ids, kept in
 * `localStorage` so a reload (or another tab) keeps them. The page `/compare?ids=...` reads its
 * ids from the URL, not from here; this store only feeds the toggle, the tray and the link.
 *
 * Use the shared `compare` instance. `new CompareSelection(key)` makes a separate selection
 * (the /ui demo uses one so it never touches the real choice); `null` keeps it in memory only.
 */
import { browser } from '$app/environment';

export const MAX_COMPARE = 4;
const STORAGE_KEY = 'nt.compare.ids';

/** Ids from untrusted text: positive whole numbers, no repeats. The caller caps the count. */
export function parseIds(text: string | null | undefined): number[] {
	const out: number[] = [];
	for (const part of (text ?? '').split(',')) {
		const n = Number(part.trim());
		if (part.trim() && Number.isInteger(n) && n > 0 && !out.includes(n)) out.push(n);
	}
	return out;
}

/** `/compare?ids=12,15` for a list of ids. */
export function compareHref(ids: number[]): string {
	return ids.length ? `/compare?ids=${ids.join(',')}` : '/compare';
}

export class CompareSelection {
	/** The chosen ids, in the order they were added. */
	ids = $state<number[]>([]);
	readonly #key: string | null;

	constructor(storageKey: string | null = STORAGE_KEY) {
		this.#key = storageKey;
		if (browser && storageKey) {
			this.ids = this.#read();
			// Another tab changed the choice: follow it.
			window.addEventListener('storage', (event) => {
				if (event.key === storageKey) this.ids = this.#read();
			});
		}
	}

	get count(): number {
		return this.ids.length;
	}

	get isFull(): boolean {
		return this.ids.length >= MAX_COMPARE;
	}

	/** Two ads are the least that can be compared. */
	get canCompare(): boolean {
		return this.ids.length >= 2;
	}

	/** The link to the comparison page for the chosen ads. */
	get href(): string {
		return compareHref(this.ids);
	}

	has(id: number): boolean {
		return this.ids.includes(id);
	}

	/** Adds an ad. False when it is already there or four are chosen already. */
	add(id: number): boolean {
		if (this.has(id) || this.isFull) return false;
		this.#write([...this.ids, id]);
		return true;
	}

	remove(id: number): void {
		if (this.has(id)) this.#write(this.ids.filter((x) => x !== id));
	}

	/** Adds the ad, or removes it when it is chosen. Returns whether it is chosen afterwards. */
	toggle(id: number): boolean {
		if (this.has(id)) {
			this.remove(id);
			return false;
		}
		return this.add(id);
	}

	clear(): void {
		this.#write([]);
	}

	#read(): number[] {
		try {
			const raw = localStorage.getItem(this.#key as string);
			const parsed: unknown = raw ? JSON.parse(raw) : [];
			return Array.isArray(parsed) ? parseIds(parsed.join(',')).slice(0, MAX_COMPARE) : [];
		} catch {
			return [];
		}
	}

	#write(ids: number[]): void {
		this.ids = ids;
		if (!browser || !this.#key) return;
		try {
			localStorage.setItem(this.#key, JSON.stringify(ids));
		} catch {
			/* storage full or blocked: the choice still works until the page closes */
		}
	}
}

/** The one shared selection. */
export const compare = new CompareSelection();
