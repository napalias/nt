<script lang="ts">
	import { onDestroy, untrack } from 'svelte';
	import { page } from '$app/stores';
	import {
		getFeed,
		getSavedFilters,
		getSettings,
		markSeen,
		recordVisit,
		type DislikedLocation,
		type FeedCounts,
		type FeedListing,
		type Mark,
		type SavedFilter,
		type Settings
	} from '$lib/api/app';
	import { errorMessage } from '$lib/api/http';
	import CompareTray from '$lib/compare/CompareTray.svelte';
	import ExportCsvButton from '$lib/export/ExportCsvButton.svelte';
	import {
		dislikePlace,
		isInside,
		saveNote,
		setHidden,
		setRejected,
		toggleFavourite
	} from '$lib/listings/actions';
	import ListingCard from '$lib/listings/ListingCard.svelte';
	import NoteDialog from '$lib/listings/NoteDialog.svelte';
	import {
		activeFilterCount,
		emptyFilters,
		filtersToParams,
		parsePage,
		parseFilters,
		parseSort,
		parseView,
		toFeedQuery
	} from '$lib/listings/query';
	import { createSeenTracker } from '$lib/listings/seen';
	import { macOnlyShown } from '$lib/lan.svelte';
	import Toolbar from '$lib/listings/Toolbar.svelte';
	import {
		Button,
		Card,
		EmptyState,
		ErrorNotice,
		PageHeader,
		Skeleton,
		formatNumber,
		plural,
		toast
	} from '$lib/ui';

	// --- What the URL says ---
	const view = $derived(parseView($page.url.searchParams));
	const sort = $derived(parseSort($page.url.searchParams));
	const pageNumber = $derived(parsePage($page.url.searchParams));
	const filters = $derived(parseFilters($page.url.searchParams));
	const queryKey = $derived($page.url.searchParams.toString());
	const filtersOn = $derived(activeFilterCount(filters) > 0);
	/** The one query the list, the export and the load all use. */
	const query = $derived(toFeedQuery(view, sort, pageNumber, filters));
	/** The triage page reads the same filter parameters; the view and sort are its own. */
	const triageHref = $derived.by(() => {
		const params = filtersToParams(filters, new URLSearchParams()).toString();
		return '/triage' + (params ? `?${params}` : '');
	});

	// --- What the server said ---
	let items = $state<FeedListing[]>([]);
	let counts = $state<FeedCounts | null>(null);
	let total = $state(0);
	let pages = $state(1);
	let loading = $state(true);
	let error = $state<unknown>(null);
	let now = $state(new Date());
	let settings = $state<Settings | null>(null);
	let savedFilters = $state<SavedFilter[]>([]);

	const homeSet = $derived(settings ? settings.home !== null : null);

	// The visit clock ticks once per page open, before the first feed request, so "new" means
	// "since the last time the owner was here".
	let visit: Promise<unknown> | undefined;
	const ensureVisit = () =>
		(visit ??= recordVisit().catch((e) =>
			toast.error(`Nepavyko užfiksuoti apsilankymo: ${errorMessage(e)}`)
		));

	let controller: AbortController | undefined;
	let sequence = 0;

	/** Load the page. `silent` keeps the list on screen (used after an action). */
	async function load(silent = false): Promise<void> {
		controller?.abort();
		controller = new AbortController();
		const mine = ++sequence;
		if (!silent) {
			loading = true;
			error = null;
		}
		try {
			await ensureVisit();
			const data = await getFeed(query, { signal: controller.signal });
			if (mine !== sequence) return;
			items = data.results;
			counts = data.counts;
			total = data.count;
			pages = data.pages;
			now = new Date();
			error = null;
		} catch (e) {
			if (e instanceof DOMException && e.name === 'AbortError') return;
			if (mine !== sequence) return;
			if (silent && items.length) toast.error(`Nepavyko atnaujinti sąrašo: ${errorMessage(e)}`);
			else error = e;
		} finally {
			if (mine === sequence) loading = false;
		}
	}

	// Reload whenever the URL's query changes (view, sort, page or any filter).
	$effect(() => {
		queryKey;
		untrack(() => void load());
	});

	// Settings (home point) and saved filters: loaded once; the list works without them.
	$effect(() => {
		untrack(() => {
			getSettings()
				.then((s) => (settings = s))
				.catch((e) => toast.error(`Nepavyko užkrauti nustatymų: ${errorMessage(e)}`));
			getSavedFilters()
				.then((f) => (savedFilters = f))
				.catch((e) => toast.error(`Nepavyko užkrauti išsaugotų filtrų: ${errorMessage(e)}`));
		});
	});

	// --- Seen tracking ---
	const tracker = createSeenTracker(async (ids, { leaving }) => {
		try {
			await markSeen(ids, leaving ? { keepalive: true } : undefined);
			const stamp = new Date().toISOString();
			const set = new Set(ids);
			items = items.map((i) => (set.has(i.id) ? { ...i, seen_at: i.seen_at ?? stamp } : i));
		} catch (e) {
			// Seen marks are background bookkeeping: the card simply stays "unseen".
			console.warn('markSeen failed', e);
		}
	});
	onDestroy(() => tracker.destroy());

	// --- Actions on a card ---
	const patchItem = (id: number, patch: Partial<FeedListing>) =>
		(items = items.map((i) => (i.id === id ? { ...i, ...patch } : i)));

	async function onfavourite(item: FeedListing) {
		const before = item.is_favourite;
		await toggleFavourite(item, (patch) => patchItem(item.id, patch));
		const after = items.find((i) => i.id === item.id)?.is_favourite ?? before;
		if (after !== before && counts) {
			counts = { ...counts, favourites: counts.favourites + (after ? 1 : -1) };
		}
	}

	let noteTarget = $state<FeedListing | null>(null);
	let noteOpen = $state(false);

	function onnote(item: FeedListing) {
		noteTarget = item;
		noteOpen = true;
	}

	async function onsaveNote(note: string) {
		const target = noteTarget;
		if (target) await saveNote(target, note, (patch) => patchItem(target.id, patch));
	}

	/** The ads inside a new disliked area leave the list at once (they stay, flagged, in the
	 * views that show hidden ads). A quiet reload then brings the real counts and refills. */
	function hideInside(location: DislikedLocation) {
		const stays = view === 'favourites' || view === 'hidden' || filters.showHidden;
		if (stays) {
			items = items.map((i) =>
				isInside(location, i)
					? { ...i, is_hidden: true, hidden_by: [...i.hidden_by, location.id] }
					: i
			);
		} else {
			items = items.filter((i) => !isInside(location, i));
		}
		void load(true);
	}

	/** A stage was saved on a card (or an undo put it back). A property that is now rejected leaves
	 * the default list at once; a quiet reload then brings the real counts. The same reload runs
	 * when a stage filter is on (the card may no longer match) and when an undo returns a card the
	 * list had already dropped. */
	function onstage(item: FeedListing, mark: Mark) {
		// In "Atmesta" a property leaves once it is no longer rejected; elsewhere once it is.
		const rejectedAway =
			view === 'rejected'
				? mark.stage !== 'rejected'
				: mark.stage === 'rejected' && query.hide_rejected === true;
		const onScreen = items.some((i) => i.id === item.id);
		if (rejectedAway) {
			items = items.filter((i) => i.id !== item.id);
		} else if (onScreen) {
			patchItem(item.id, {
				stage: mark.stage,
				stage_label: mark.stage_label,
				viewing_at: mark.viewing_at,
				remind_at: mark.remind_at,
				stage_changed_at: mark.stage_changed_at
			});
		}
		if (rejectedAway || !onScreen || filters.stage !== '') void load(true);
	}

	const ondislike = (item: FeedListing) =>
		dislikePlace(item, { onhidden: hideInside, onundone: () => void load(true) });

	const onreject = (item: FeedListing) =>
		setRejected(item, item.stage === 'rejected', (mark) => onstage(item, mark));

	/** "Slėpti" / "Rodyti" was saved (or undone). A card leaves the view it no longer belongs
	 * to at once (hidden off the main lists; shown again off "Paslėpti", unless a disliked place
	 * still hides it); elsewhere it only updates. A quiet reload brings the real counts. */
	function onhidden(item: FeedListing, mark: Mark) {
		const hidden = mark.hidden_at !== null || item.hidden_by.length > 0;
		const showsHidden = view === 'favourites' || filters.showHidden;
		const away = view === 'hidden' ? !hidden : hidden && !showsHidden && view !== 'rejected';
		if (away) {
			items = items.filter((i) => i.id !== item.id);
		} else {
			patchItem(item.id, { hidden_at: mark.hidden_at, is_hidden: hidden });
		}
		void load(true);
	}

	const onhide = (item: FeedListing) =>
		setHidden(item, item.hidden_at === null, (mark) => onhidden(item, mark));

	// --- Paging and empty states ---
	function pageHref(n: number): string {
		const url = new URL($page.url);
		if (n <= 1) url.searchParams.delete('page');
		else url.searchParams.set('page', String(n));
		return url.pathname + url.search;
	}

	const clearHref = $derived.by(() => {
		const query = filtersToParams(emptyFilters(), $page.url.searchParams).toString();
		return $page.url.pathname + (query ? `?${query}` : '');
	});

	const EMPTY: Record<string, { title: string; description: string }> = {
		all: {
			title: 'Skelbimų dar nėra',
			description: 'Jie atsiras po pirmo nuskaitymo. Nuskaitymų būseną rasite skiltyje „Nuskaitymai“.'
		},
		new: {
			title: 'Nuo paskutinio apsilankymo naujų skelbimų nėra',
			description: 'Kai nuskaitymai atras ką nors naujo, tai atsiras čia.'
		},
		favourites: {
			title: 'Mėgstamų skelbimų dar nėra',
			description: 'Spustelėkite „Pamėgti“ prie skelbimo, kad jis atsirastų čia.'
		},
		hidden: {
			title: 'Paslėptų skelbimų nėra',
			description:
				'Paspauskite „Slėpti“ prie skelbimo, kurio dabar nenorite matyti: jis lauks čia. Čia taip pat atsiranda skelbimai iš vietų, kurios jums nepatinka.'
		},
		inactive: {
			title: 'Neaktualių skelbimų nėra',
			description: 'Skelbimai, kurie dingo iš svetainių, bus rodomi čia, ne ištrinti.'
		},
		rejected: {
			title: 'Atmestų skelbimų nėra',
			description:
				'Paspauskite „Atmesti“ prie skelbimo: jis dings iš visų sąrašų ir bus rodomas tik čia.'
		}
	};

	const heading = $derived(
		`${formatNumber(total)} ${plural(total, 'skelbimas', 'skelbimai', 'skelbimų')}`
	);
</script>

<svelte:head>
	<title>Skelbimai — NT Paieška</title>
</svelte:head>

<PageHeader
	title="Skelbimai"
	description={counts && !error ? heading : 'Visi surinkti skelbimai vienoje vietoje.'}
>
	{#snippet actions()}
		<!-- Both quiet: the list's one real action is on each card (open the original ad). -->
		<Button variant="quiet" href={triageHref}>Peržiūrėti naujus</Button>
		{#if macOnlyShown()}<ExportCsvButton {query} disabled={loading || !!error} />{/if}
	{/snippet}
</PageHeader>

<Toolbar {counts} {savedFilters} {homeSet} />

<div class="page-container pb-12 pt-4">
	{#if error}
		<ErrorNotice title="Nepavyko užkrauti skelbimų" {error} onretry={() => load()} />
	{:else if loading}
		<ul class="flex flex-col gap-3" aria-label="Skelbimai kraunami" aria-busy="true">
			{#each Array(6) as _, i (i)}
				<li>
					<Card padding="none" class="grid grid-cols-[7.5rem_minmax(0,1fr)] overflow-hidden sm:grid-cols-[13rem_minmax(0,1fr)]">
						<Skeleton variant="block" height="100%" class="min-h-[10rem] rounded-none" />
						<div class="flex flex-col gap-2.5 p-3 sm:p-4">
							<Skeleton width="30%" height="1.25rem" />
							<Skeleton width="85%" />
							<Skeleton width="35%" height="1.5rem" />
							<Skeleton width="60%" />
							<Skeleton width="45%" />
						</div>
					</Card>
				</li>
			{/each}
		</ul>
	{:else if items.length === 0}
		{#if filtersOn}
			<EmptyState
				title="Pagal šiuos filtrus nieko nerasta"
				description="Pabandykite išplėsti kainos ar dydžio ribas arba išvalykite filtrus."
			>
				{#snippet actions()}
					<Button href={clearHref} icon="x">Išvalyti filtrus</Button>
				{/snippet}
			</EmptyState>
		{:else}
			<EmptyState title={EMPTY[view].title} description={EMPTY[view].description}>
				{#snippet actions()}
					{#if view === 'all' && macOnlyShown()}<Button href="/scans">Nuskaitymai</Button>{/if}
				{/snippet}
			</EmptyState>
		{/if}
	{:else}
		<ul class="flex flex-col gap-3">
			{#each items as item (item.id)}
				<li>
					<ListingCard
						{item}
						{tracker}
						{now}
						{onfavourite}
						{onnote}
						{ondislike}
						{onstage}
						{onreject}
						{onhide}
					/>
				</li>
			{/each}
		</ul>

		{#if pages > 1}
			<nav aria-label="Puslapiai" class="mt-6 flex items-center justify-between gap-3">
				<Button href={pageHref(pageNumber - 1)} icon="chevron-left" disabled={pageNumber <= 1}>Ankstesni</Button>
				<span class="text-sm tabular-nums text-ink-muted">Puslapis {pageNumber} iš {pages}</span>
				<Button href={pageHref(pageNumber + 1)} disabled={pageNumber >= pages}>Kiti</Button>
			</nav>
		{/if}
	{/if}
</div>

<NoteDialog bind:open={noteOpen} title={noteTarget?.title ?? ''} note={noteTarget?.note ?? ''} onsave={onsaveNote} />

<!-- Last on the page: it pins to the bottom and covers content, never the toolbar above. -->
<CompareTray />
