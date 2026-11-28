/**
 * The triage queue: the unseen ads of the list's "Nauji" view, newest first, shown one at a
 * time. Everything the page does to the server goes through here, so the decisions, their
 * undo and the paging stay in one place.
 *
 * Nothing is deleted: "Atmesti" is the `rejected` stage, "Patinka" the favourite flag, and
 * "Atgal" sets them back to what the ad had before the decision.
 */
import {
	getFeed,
	markSeen,
	patchDislikedLocation,
	recordVisit,
	setMark,
	type DislikedLocation,
	type FeedListing,
	type MarkInput
} from '$lib/api/app';
import { errorMessage } from '$lib/api/http';
import { dislikePlace, isInside } from '$lib/listings/actions';
import { toFeedQuery, type Filters } from '$lib/listings/query';
import { toast } from '$lib/ui';

/** Ads per request. A page is fetched again when fewer than AHEAD are left to look at. */
const PAGE_SIZE = 50;
const AHEAD = 8;

export type Decision = 'like' | 'skip' | 'reject';
type EntryKind = Decision | 'place';

interface Entry {
	kind: EntryKind;
	/** Position in `items`, so "Atgal" returns to this very ad. */
	index: number;
	id: number;
	before: { favourite: boolean; stage: string };
	/** The server write; never rejects (a failure is reported when it happens). */
	pending: Promise<void>;
	/** The write was refused and has not been saved since: the decision is not counted. */
	failed?: boolean;
	/** "Atgal" is taking this decision back (or has): a retry of its write must send nothing. */
	abandoned?: boolean;
	/** The failure toast with "Bandyti dar kartą", dismissed when the decision is taken back. */
	toastId?: number;
	/** For a disliked place: the area, and whether the toast's "Atšaukti" already undid it. */
	location?: DislikedLocation;
	undone?: boolean;
}

const stageOf = (stage: string) => (stage || null) as MarkInput['stage'];

export class TriageSession {
	items = $state<FeedListing[]>([]);
	index = $state(0);
	status = $state<'loading' | 'ready' | 'error'>('loading');
	error = $state<unknown>(null);
	loadingMore = $state(false);
	moreError = $state<unknown>(null);
	/** True while "Atgal" is talking to the server: decisions wait for it. */
	undoing = $state(false);

	liked = $state(0);
	skipped = $state(0);
	rejected = $state(0);
	placesHidden = $state(0);

	// Raw on purpose: an entry is shared with the write that outlives it (its failure, its retry), and
	// a deep $state copy would not see a flag set on the other side. Replaced, never mutated in place.
	history = $state.raw<Entry[]>([]);

	#page = $state(0);
	#pages = $state(1);
	/** The server's count of "Nauji" on the first answer, and the rows read so far (seen ones
	 * included): their difference is what has not been loaded yet. */
	#firstCount = $state(0);
	#rawLoaded = $state(0);
	#filters: Filters | null = null;
	#visit: Promise<unknown> | undefined;
	#controller: AbortController | undefined;
	#sequence = 0;

	// --- What the page shows ---

	current = $derived<FeedListing | undefined>(this.items[this.index]);
	hasMore = $derived(this.#page < this.#pages);

	/** Ads in the queue that are not hidden by a place the owner just turned down. */
	visibleCount = $derived(this.items.filter((i) => !i.is_hidden).length);
	/** "3" in "3 iš 12". */
	position = $derived(this.items.slice(0, this.index + 1).filter((i) => !i.is_hidden).length);
	/** "12" in "3 iš 12": exact once every page is loaded, an upper bound before. */
	total = $derived(this.visibleCount + Math.max(0, this.#firstCount - this.#rawLoaded));

	decided = $derived(this.liked + this.skipped + this.rejected + this.placesHidden);
	/** Nothing left to look at and nothing more to load. */
	finished = $derived(
		this.status === 'ready' && !this.current && !this.hasMore && !this.loadingMore && !this.moreError
	);

	// --- Loading ---

	/** (Re)start the queue for these filters. Counts of this session stay; the history goes. */
	async start(filters: Filters): Promise<void> {
		this.#controller?.abort();
		const controller = (this.#controller = new AbortController());
		const mine = ++this.#sequence;
		this.#filters = filters;
		this.status = 'loading';
		this.error = null;
		this.moreError = null;
		this.loadingMore = false;
		this.items = [];
		this.index = 0;
		this.history = [];
		this.#page = 0;
		this.#pages = 1;
		this.#firstCount = 0;
		this.#rawLoaded = 0;
		try {
			// The visit clock ticks once per page open, before the first feed request, as it
			// does on the list: "new" means "since the last time the owner was here".
			await (this.#visit ??= recordVisit().catch((e) =>
				toast.error(`Nepavyko užfiksuoti apsilankymo: ${errorMessage(e)}`)
			));
			const first = await this.#fetch(1, controller.signal);
			if (mine !== this.#sequence) return;
			this.#firstCount = first.count;
			this.#take(first.page, first.pages, first.results);
			// A first page whose ads were all seen already: look further until one shows.
			while (this.items.length === 0 && this.hasMore) {
				const next = await this.#fetch(this.#page + 1, controller.signal);
				if (mine !== this.#sequence) return;
				this.#take(next.page, next.pages, next.results);
			}
			this.status = 'ready';
			void this.ensureAhead();
		} catch (e) {
			if (e instanceof DOMException && e.name === 'AbortError') return;
			if (mine !== this.#sequence) return;
			this.error = e;
			this.status = 'error';
		}
	}

	#fetch(page: number, signal: AbortSignal) {
		return getFeed(
			{ ...toFeedQuery('new', 'newest', page, this.#filters as Filters), page_size: PAGE_SIZE },
			{ signal }
		);
	}

	/** Add a page of rows: ads already seen (here or on the list) are not part of the queue. */
	#take(page: number, pages: number, rows: FeedListing[]) {
		this.#page = page;
		this.#pages = pages;
		this.#rawLoaded += rows.length;
		const known = new Set(this.items.map((i) => i.id));
		const fresh = rows.filter((r) => !r.seen_at && !known.has(r.id));
		if (fresh.length) this.items = [...this.items, ...fresh];
	}

	#ahead(): number {
		return this.items.slice(this.index).filter((i) => !i.is_hidden).length;
	}

	/** Keep a few ads loaded ahead of the one on screen. */
	async ensureAhead(): Promise<void> {
		if (this.loadingMore || !this.hasMore || this.status !== 'ready') return;
		if (this.#ahead() >= AHEAD) return;
		const mine = this.#sequence;
		const signal = this.#controller?.signal as AbortSignal;
		this.loadingMore = true;
		this.moreError = null;
		try {
			while (this.hasMore && this.#ahead() < AHEAD) {
				const data = await this.#fetch(this.#page + 1, signal);
				if (mine !== this.#sequence) return;
				this.#take(data.page, data.pages, data.results);
			}
		} catch (e) {
			if (e instanceof DOMException && e.name === 'AbortError') return;
			if (mine === this.#sequence) this.moreError = e;
		} finally {
			if (mine === this.#sequence) this.loadingMore = false;
		}
	}

	retryMore(): Promise<void> {
		this.moreError = null;
		return this.ensureAhead();
	}

	// --- Changing an ad on screen ---

	patch(id: number, patch: Partial<FeedListing>) {
		this.items = this.items.map((i) => (i.id === id ? { ...i, ...patch } : i));
	}

	/** Called once the ad has been on screen long enough (the list's dwell rule). */
	async markSeenOnScreen(id: number): Promise<void> {
		const item = this.items.find((i) => i.id === id);
		if (!item || item.seen_at) return;
		try {
			await markSeen([id]);
			this.patch(id, { seen_at: new Date().toISOString() });
		} catch (e) {
			// Background bookkeeping, as on the list: the ad just stays unseen.
			console.warn('markSeen failed', e);
		}
	}

	#advance() {
		let next = this.index + 1;
		while (next < this.items.length && this.items[next].is_hidden) next++;
		this.index = next;
		void this.ensureAhead();
	}

	// --- Decisions ---

	/** Take a decision on the ad on screen and move on at once; the server write follows. */
	decide(kind: Decision): void {
		const item = this.current;
		if (!item || this.undoing) return;
		const stamp = new Date().toISOString();
		const entry: Entry = {
			kind,
			index: this.index,
			id: item.id,
			before: { favourite: item.is_favourite, stage: item.stage },
			pending: Promise.resolve()
		};
		let send: () => Promise<unknown>;
		let failure: string;
		if (kind === 'like') {
			send = () => setMark(item.id, { is_favourite: true, seen: true });
			failure = 'Nepavyko išsaugoti „Patinka“';
			this.patch(item.id, { is_favourite: true, seen_at: item.seen_at ?? stamp });
			this.liked++;
		} else if (kind === 'reject') {
			send = () => setMark(item.id, { stage: 'rejected', seen: true });
			failure = 'Nepavyko atmesti skelbimo';
			this.patch(item.id, { stage: 'rejected', seen_at: item.seen_at ?? stamp });
			this.rejected++;
		} else {
			send = () => markSeen([item.id]);
			failure = 'Nepavyko pažymėti kaip peržiūrėto';
			this.patch(item.id, { seen_at: item.seen_at ?? stamp });
			this.skipped++;
		}
		// A refused write is not counted, and its ad shows what the server holds; a retry that
		// succeeds counts it. A retry of a decision that "Atgal" has taken back sends nothing.
		const count = (delta: 1 | -1) => {
			if (kind === 'like') this.liked += delta;
			else if (kind === 'reject') this.rejected += delta;
			else this.skipped += delta;
		};
		const run = (): Promise<void> => {
			if (entry.abandoned) return Promise.resolve();
			return send().then(
				() => {
					if (!entry.failed) return; // also while Back is taking it back: it landed, so Back undoes it
					entry.failed = false;
					count(1);
					if (kind === 'like') this.patch(item.id, { is_favourite: true });
					else if (kind === 'reject') this.patch(item.id, { stage: 'rejected' });
				},
				(e) => {
					if (!entry.failed) {
						entry.failed = true;
						count(-1);
						if (kind === 'like') this.patch(item.id, { is_favourite: entry.before.favourite });
						else if (kind === 'reject') this.patch(item.id, { stage: entry.before.stage });
					}
					if (entry.abandoned) return; // being taken back: nothing left to retry
					entry.toastId = toast.error(`${failure}: ${errorMessage(e)}`, {
						actionLabel: 'Bandyti dar kartą',
						onaction: () => {
							entry.pending = run();
						}
					});
				}
			);
		};
		entry.pending = run();
		this.history = [...this.history, entry];
		this.#advance();
	}

	/** "Nepatinka ši vieta": the existing dislike action, then on to the next ad. */
	async dislike(): Promise<void> {
		const item = this.current;
		if (!item || this.undoing) return;
		const index = this.index;
		await dislikePlace(item, {
			onhidden: (location) => {
				this.items = this.items.map((i) =>
					isInside(location, i)
						? { ...i, is_hidden: true, hidden_by: [...i.hidden_by, location.id] }
						: i
				);
				this.placesHidden++;
				this.history = [
					...this.history,
					{
						kind: 'place',
						index,
						id: item.id,
						before: { favourite: item.is_favourite, stage: item.stage },
						pending: Promise.resolve(),
						location
					}
				];
				if (this.index === index) this.#advance();
			},
			onundone: (location) => {
				const entry = this.history.find((e) => e.location?.id === location.id);
				if (entry && !entry.undone) {
					entry.undone = true;
					this.placesHidden--;
				}
				this.#unhide(location.id);
				// The queue had run out because of this place: go back to the ad, so the ones
				// it hid are ahead of the owner again.
				if (entry && !this.current) this.index = entry.index;
			}
		});
	}

	#unhide(locationId: number) {
		this.items = this.items.map((i) => {
			if (!i.hidden_by.includes(locationId)) return i;
			const hidden_by = i.hidden_by.filter((h) => h !== locationId);
			return { ...i, hidden_by, is_hidden: hidden_by.length > 0 || i.hidden_at !== null };
		});
	}

	// --- Back ---

	get canGoBack(): boolean {
		return this.history.length > 0 && !this.undoing;
	}

	/** Go back one ad and undo the decision taken on it. A failure keeps everything as it was. */
	async back(): Promise<void> {
		const entry = this.history.at(-1);
		if (!entry || this.undoing) return;
		this.undoing = true;
		entry.abandoned = true; // from now on a retry of its write sends nothing
		try {
			await entry.pending;
			if (entry.failed) {
				// The write never reached the server and was not counted: nothing to undo there.
				// (The ad on screen already shows what the server holds.)
			} else if (entry.kind === 'like') {
				await setMark(entry.id, { is_favourite: entry.before.favourite });
				this.patch(entry.id, { is_favourite: entry.before.favourite });
				this.liked--;
			} else if (entry.kind === 'reject') {
				await setMark(entry.id, { stage: stageOf(entry.before.stage) });
				this.patch(entry.id, { stage: entry.before.stage });
				this.rejected--;
			} else if (entry.kind === 'skip') {
				this.skipped--;
			} else if (entry.location && !entry.undone) {
				await patchDislikedLocation(entry.location.id, { is_active: false });
				this.#unhide(entry.location.id);
				this.placesHidden--;
				toast.success('Vieta vėl rodoma');
			}
			if (entry.toastId !== undefined) toast.dismiss(entry.toastId);
			this.history = this.history.slice(0, -1);
			this.index = entry.index;
		} catch (e) {
			entry.abandoned = false; // everything stays as it was, the retry too
			toast.error(`Nepavyko atšaukti: ${errorMessage(e)}`);
		} finally {
			this.undoing = false;
		}
	}
}
