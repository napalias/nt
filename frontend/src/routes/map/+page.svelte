<script lang="ts">
	/**
	 * /map: every matching ad as a pin, the disliked areas shaded, the home point marked.
	 *
	 * What is in the URL (so a reload or a shared link returns to the same place):
	 *   view=new|favourites   (absent = Visi)      saved=<saved filter id>     type=<property type>
	 *   hidden=1 (show hidden ads)                 inactive=1 (show inactive ads)
	 *   at=lat,lng,zoom       the camera
	 *   and every filter of the list under the list's own name (`q`, `min_price`, `max_price`,
	 *   `min_area`, `min_plot`, `max_plot`, `max_km`, `hide_reserved`, `land`, `utilities`, `stage`;
	 *   `parseFilters` in `lib/listings/query.ts` reads them): the map has no control for these, so
	 *   the bar says how many are on and "Valyti" removes just those.
	 * The list's names `types` and `show_hidden` are accepted for `type` and `hidden` and rewritten
	 * to them before the page opens (`+page.ts`); when both names arrive the list's name wins.
	 * Several types in `types` (`house,plot`) are a filter, not a type: they stay under that name
	 * (the switch shows "Visi", the bar counts them, "Valyti" removes them); next to one known
	 * `type` they give way to it. `type` narrows only when it is exactly `house` or `plot`.
	 *
	 * Loading: the points endpoint is light and capped (settings.FEED_MAP_MAX_POINTS), so every
	 * matching ad is loaded once per filter change; the map is not re-queried while panning.
	 */
	import { onDestroy, tick, untrack } from 'svelte';
	import { goto, replaceState } from '$app/navigation';
	import { page } from '$app/stores';
	import {
		createDislikedLocation,
		getDislikedLocations,
		getMapPoints,
		getSavedFilters,
		getSettings,
		patchDislikedLocation,
		type DislikedLocation,
		type FeedQuery,
		type FeedView,
		type MapPoint,
		type SavedFilter,
		type Settings
	} from '$lib/api/app';
	import { errorMessage } from '$lib/api/http';
	import {
		ActionBar,
		Button,
		Chip,
		EmptyState,
		ErrorNotice,
		Icon,
		SegmentedControl,
		Select,
		Skeleton,
		formatNumber,
		plural,
		toast
	} from '$lib/ui';
	import AdMap from '$lib/map/AdMap.svelte';
	import ListingSheet from '$lib/map/ListingSheet.svelte';
	import PinLegend from '$lib/map/PinLegend.svelte';
	import { formatView, parseView, type ViewState } from '$lib/map/geo';
	import {
		LIST_ONLY_PARAMS,
		PROPERTY_TYPES,
		activeFilterCount,
		listOnlyFilters,
		toMapQuery
	} from '$lib/listings/query';
	import { mapFilters } from '$lib/map/params';

	const VIEW_OPTIONS = [
		{ value: 'all', label: 'Visi' },
		{ value: 'new', label: 'Nauji' },
		{ value: 'favourites', label: 'Mėgstami' }
	];
	// A switch, like the view tabs: both types, houses only or plots only (`?type=house|plot`).
	const TYPE_OPTIONS = [{ value: 'all', label: 'Visi' }, ...PROPERTY_TYPES];
	/** Shown when there is neither a home point nor an ad to centre on: all of Lithuania. */
	const FALLBACK_VIEW: ViewState = { lat: 55.2, lng: 23.9, zoom: 6.5 };
	const HOME_ZOOM = 11;

	// --- Filters, read from the URL ---------------------------------------------------------

	const params = $derived($page.url.searchParams);
	const view = $derived<FeedView>(
		params.get('view') === 'new' || params.get('view') === 'favourites'
			? (params.get('view') as FeedView)
			: 'all'
	);
	const inactiveOn = $derived(params.get('inactive') === '1');
	// Every filter of the list's vocabulary, the map's own controls (type, hidden, saved) among
	// them. A type the switch does not offer (a stale link) narrows nothing, as in the list.
	const filters = $derived(mapFilters(params));
	const hiddenOn = $derived(filters.showHidden);
	const savedParam = $derived(filters.saved);

	// The list's mapping, so a filter works here as it does there. Like the list, a property the
	// owner rejected is off the map unless the stage filter asks for rejected ones.
	const query = $derived(toMapQuery(view, inactiveOn, filters));
	// The filters in force that the map has no control for, counted the way the list counts them.
	const listOnlyCount = $derived(activeFilterCount(listOnlyFilters(filters)));
	const narrowed = $derived(view !== 'all' || inactiveOn || activeFilterCount(filters) > 0);

	// The controls hold their own state (they are bound) and follow the URL when it changes.
	let hiddenChip = $state(false);
	let inactiveChip = $state(false);
	let savedValue = $state('');
	$effect(() => {
		hiddenChip = hiddenOn;
		inactiveChip = inactiveOn;
		savedValue = savedParam;
	});

	function setParam(key: string, value: string | null): void {
		// From the address as it is now: the camera is written with a shallow replaceState, which
		// leaves `$page.url` at what it was when the page loaded.
		const url = new URL(window.location.href);
		if (value) url.searchParams.set(key, value);
		else url.searchParams.delete(key);
		void goto(url, { replaceState: true, keepFocus: true, noScroll: true });
	}

	/** Removes the list-only filters and nothing else: view, type, chips, saved filter and camera stay. */
	let controlsRow = $state<HTMLElement>();
	async function clearListFilters(): Promise<void> {
		const url = new URL(window.location.href);
		for (const key of LIST_ONLY_PARAMS) url.searchParams.delete(key);
		await goto(url, { replaceState: true, keepFocus: true, noScroll: true });
		// The button removes itself with the note; keyboard focus would fall to the page. Put it
		// on the control just above, the last one of the bar.
		await tick();
		const controls = controlsRow?.querySelectorAll<HTMLElement>('button, a[href], select');
		controls?.[controls.length - 1]?.focus();
	}

	// --- Data -------------------------------------------------------------------------------

	let points = $state.raw<MapPoint[]>([]);
	let truncated = $state(false);
	let limit = $state(0);
	let loading = $state(true);
	let pointsDone = $state(false);
	let loadError = $state<unknown>(undefined);
	let pointsController: AbortController | undefined;

	async function loadPoints(q: FeedQuery): Promise<void> {
		pointsController?.abort();
		pointsController = new AbortController();
		const { signal } = pointsController;
		loading = true;
		loadError = undefined;
		try {
			const result = await getMapPoints(q, { signal });
			if (signal.aborted) return;
			points = result.points;
			truncated = result.truncated;
			limit = result.limit;
		} catch (error) {
			if (signal.aborted) return;
			loadError = error;
		} finally {
			if (!signal.aborted) {
				loading = false;
				pointsDone = true;
			}
		}
	}

	// Reload whenever a filter changes (panning and zooming do not change `query`).
	// It follows the query's content, not its identity: a click on the option that is already
	// selected builds an equal query again and must not close the open card or reload the pins.
	const queryKey = $derived(JSON.stringify(query));
	$effect(() => {
		queryKey;
		untrack(() => {
			clearSelection();
			void loadPoints(query);
		});
	});

	let settings = $state.raw<Settings | null>(null);
	let disliked = $state.raw<DislikedLocation[]>([]);
	let savedFilters = $state.raw<SavedFilter[]>([]);
	let auxFailed = $state<string[]>([]);
	let auxError = $state<unknown>(undefined);
	let auxDone = $state(false);

	/** The home point, the disliked areas and the saved filters: the map works without them. */
	async function loadAux(): Promise<void> {
		const [home, zones, filters] = await Promise.allSettled([
			getSettings(),
			getDislikedLocations(),
			getSavedFilters()
		]);
		const failed: string[] = [];
		let firstError: unknown = undefined;
		if (home.status === 'fulfilled') {
			settings = home.value;
		} else {
			failed.push('namų tašką');
			firstError = home.reason;
		}
		if (zones.status === 'fulfilled') {
			disliked = zones.value;
		} else {
			failed.push('nemėgstamas vietas');
			firstError ??= zones.reason;
		}
		if (filters.status === 'fulfilled') {
			savedFilters = filters.value;
		} else {
			failed.push('išsaugotus filtrus');
			firstError ??= filters.reason;
		}
		auxFailed = failed;
		auxError = firstError;
		auxDone = true;
	}
	void loadAux();

	const savedOptions = $derived(savedFilters.map((f) => ({ value: String(f.id), label: f.name })));
	const home = $derived(settings?.home ?? null);

	// --- The camera -------------------------------------------------------------------------

	const urlView = parseView($page.url.searchParams.get('at'));
	const initialView = urlView ?? FALLBACK_VIEW;
	let positioned = urlView !== null;
	let map = $state<ReturnType<typeof AdMap>>();

	// Without `at` in the URL the first view shows the ads, and the home point with them when
	// there is one (a fixed zoom on the home point could leave most ads off a phone's screen while
	// the bar counts them all). With a home point and no ads, start on the home point.
	$effect(() => {
		if (positioned || !map || !auxDone || !pointsDone) return;
		positioned = true;
		untrack(() => {
			if (home && points.length === 0) {
				map?.jumpTo({ lat: home.lat, lng: home.lng, zoom: HOME_ZOOM });
			} else {
				map?.fitTo(home ? [...points, home] : points);
			}
		});
	});

	let writeTimer: ReturnType<typeof setTimeout> | undefined;
	// A write still waiting when he leaves would land on the next page's address.
	onDestroy(() => clearTimeout(writeTimer));
	function onviewchange(next: ViewState): void {
		clearTimeout(writeTimer);
		writeTimer = setTimeout(() => {
			const url = new URL(window.location.href);
			url.searchParams.set('at', formatView(next));
			replaceState(url, $page.state);
		}, 300);
	}

	// --- Selection --------------------------------------------------------------------------

	let picked = $state<number[]>([]);
	let activeId = $state<number | null>(null);
	const selectedIds = $derived(activeId !== null ? [activeId] : picked);
	const pointsById = $derived(new Map(points.map((p) => [p.id, p])));

	function onpick(ids: number[]): void {
		picked = ids;
		activeId = ids.length === 1 ? ids[0] : null;
	}

	function clearSelection(): void {
		picked = [];
		activeId = null;
	}

	function onfavourite(id: number, value: boolean): void {
		points = points.map((p) => (p.id === id ? { ...p, is_favourite: value } : p));
	}

	async function ondislike(id: number): Promise<void> {
		try {
			const zone = await createDislikedLocation({ listing_id: id, note: '' });
			disliked = [...disliked, zone];
			clearSelection();
			const hiddenNow = zone.hidden_count
				? `: paslėpta ${zone.hidden_count} ${plural(zone.hidden_count, 'skelbimas', 'skelbimai', 'skelbimų')}`
				: '';
			toast.show(`Vieta pažymėta kaip nemėgstama${hiddenNow}`, {
				actionLabel: 'Atšaukti',
				onaction: () => void undoDislike(zone.id)
			});
			void loadPoints(query);
		} catch (error) {
			toast.error(errorMessage(error, 'Nepavyko pažymėti vietos'));
		}
	}

	/** Undo is a flag (`is_active: false`), never a delete. */
	async function undoDislike(zoneId: number): Promise<void> {
		try {
			await patchDislikedLocation(zoneId, { is_active: false });
			disliked = disliked.filter((zone) => zone.id !== zoneId);
			void loadPoints(query);
		} catch (error) {
			toast.error(errorMessage(error, 'Nepavyko atšaukti'));
		}
	}

	function onWindowKeydown(event: KeyboardEvent): void {
		if (event.key === 'Escape' && picked.length) clearSelection();
	}

	// --- Map state reported by the map ------------------------------------------------------

	let tilesFailed = $state(false);
	let unavailable = $state(false);
	const hasSelection = $derived(picked.length > 0);
	const showEmpty = $derived(pointsDone && !loading && !loadError && points.length === 0);
</script>

<svelte:head>
	<title>Žemėlapis — NT Paieška</title>
</svelte:head>

<svelte:window onkeydown={onWindowKeydown} />

{#snippet notice(text: string)}
	<p
		class="pointer-events-auto flex items-start gap-2 rounded-card border border-status-warning-line bg-status-warning-soft px-3 py-2 text-sm text-status-warning shadow-overlay"
	>
		<Icon name="alert-triangle" class="mt-0.5" />
		<span>{text}</span>
	</p>
{/snippet}

<!-- The page does not scroll: toolbar on top, the map takes the rest under the sticky header. -->
<div class="flex h-[calc(100dvh-var(--header-h))] flex-col">
	<h1 class="sr-only">Žemėlapis</h1>

	<ActionBar position="top">
		<SegmentedControl
			class="order-1"
			label="Skelbimų rodinys"
			options={VIEW_OPTIONS}
			param="view"
			defaultValue="all"
		/>
		<p class="order-2 ml-auto text-sm tabular-nums text-ink-muted sm:order-3" aria-live="polite">
			{#if loading}
				Kraunama…
			{:else if !loadError}
				{formatNumber(points.length)}
				{plural(points.length, 'skelbimas', 'skelbimai', 'skelbimų')}
			{/if}
		</p>
		<div
			bind:this={controlsRow}
			class="order-3 flex min-w-0 basis-full flex-wrap items-center gap-2 sm:order-2 sm:basis-auto"
		>
			<Select
				class="w-36 shrink-0 sm:w-44"
				aria-label="Išsaugotas filtras"
				placeholder="Visi skelbimai"
				options={savedOptions}
				bind:value={savedValue}
				onchange={(event: Event) =>
					setParam('saved', (event.currentTarget as HTMLSelectElement).value || null)}
			/>
			<SegmentedControl
				class="shrink-0"
				label="Turto tipas"
				options={TYPE_OPTIONS}
				param="type"
				defaultValue="all"
			/>
			<Chip bind:pressed={hiddenChip} onclick={() => setParam('hidden', hiddenOn ? null : '1')}>
				Rodyti paslėptus
			</Chip>
			<Chip
				bind:pressed={inactiveChip}
				onclick={() => setParam('inactive', inactiveOn ? null : '1')}
			>
				Rodyti neaktualius
			</Chip>
		</div>
		{#if listOnlyCount > 0}
			<!-- Filters carried by the list's address that the map has no control for: one row of
			     their own under the controls, so the row above stays as it is. -->
			<div class="order-4 flex basis-full items-center gap-1">
				<span class="text-sm text-ink-muted">Sąrašo filtrai: {listOnlyCount}</span>
				<Button
					variant="quiet"
					size="sm"
					class="max-sm:h-10"
					aria-label="Valyti sąrašo filtrus, kurių žemėlapis neturi"
					onclick={clearListFilters}>Valyti</Button
				>
			</div>
		{/if}
	</ActionBar>

	<div class="relative min-h-0 flex-1 bg-gray-100">
		<div class="absolute inset-0">
			<AdMap
				bind:this={map}
				{points}
				{disliked}
				{home}
				{selectedIds}
				{initialView}
				{onpick}
				onclear={clearSelection}
				{onviewchange}
				bind:tilesFailed
				bind:unavailable
			/>
		</div>

		<!-- Things the owner must know, quiet and on top; they never block the map. -->
		<div class="pointer-events-none absolute inset-x-3 top-3 right-14 z-10 flex flex-col gap-2">
			{#if loadError}
				<ErrorNotice
					class="pointer-events-auto shadow-overlay"
					title="Nepavyko užkrauti skelbimų žemėlapiui"
					error={loadError}
					onretry={() => loadPoints(query)}
				/>
			{/if}
			{#if auxFailed.length}
				<ErrorNotice
					class="pointer-events-auto shadow-overlay"
					title={`Nepavyko užkrauti: ${auxFailed.join(', ')}`}
					error={auxError}
					onretry={loadAux}
				/>
			{/if}
			{#if truncated}
				{@render notice(
					`Rodoma tik pirmi ${formatNumber(limit)} skelbimų. Susiaurinkite filtrus, kad matytumėte visus.`
				)}
			{/if}
			{#if tilesFailed && !unavailable}
				{@render notice(
					'Nepavyko užkrauti žemėlapio plytelių (nėra ryšio?). Skelbimai ir zonos rodomi be pagrindo.'
				)}
			{/if}
		</div>

		{#if loading && !pointsDone}
			<div class="absolute inset-0 z-10 flex items-center justify-center bg-canvas/70">
				<div class="w-60 space-y-2 rounded-card border border-line bg-surface p-4 shadow-overlay">
					<p class="text-sm font-medium text-ink">Kraunami skelbimai…</p>
					<Skeleton lines={2} />
				</div>
			</div>
		{/if}

		{#if showEmpty && !unavailable}
			<div class="pointer-events-none absolute inset-0 z-10 flex items-center justify-center p-4">
				<div class="pointer-events-auto rounded-card border border-line bg-surface shadow-overlay">
					<EmptyState
						icon="map-pin"
						title="Skelbimų nerasta"
						description={narrowed
							? 'Pagal pasirinktus filtrus žemėlapyje skelbimų nėra.'
							: 'Žemėlapyje dar nėra skelbimų su vieta.'}
					>
						{#snippet actions()}
							{#if narrowed}<Button href="/map">Pašalinti filtrus</Button>{/if}
						{/snippet}
					</EmptyState>
				</div>
			</div>
		{/if}

		{#if unavailable}
			<div class="absolute inset-0 z-10 flex items-center justify-center bg-canvas p-4">
				<EmptyState
					icon="map-pin"
					title="Žemėlapio paleisti nepavyko"
					description="Naršyklė nepalaiko žemėlapio brėžimo (WebGL). Skelbimus galima peržiūrėti sąraše."
				>
					{#snippet actions()}
						<Button href="/listings">Atidaryti skelbimų sąrašą</Button>
					{/snippet}
				</EmptyState>
			</div>
		{/if}

		<PinLegend class={`absolute bottom-8 right-3 z-10 ${hasSelection ? 'max-sm:hidden' : ''}`} />

		{#if hasSelection}
			<div
				class="absolute inset-x-0 bottom-0 z-20 flex max-h-[55%] flex-col pb-[env(safe-area-inset-bottom)] sm:pb-0 sm:inset-x-auto sm:bottom-auto sm:left-3 sm:top-3 sm:max-h-[calc(100%-1.5rem)] sm:w-[22rem]"
			>
				<ListingSheet
					ids={picked}
					{activeId}
					{pointsById}
					onselect={(id) => (activeId = id)}
					onclose={clearSelection}
					{onfavourite}
					{ondislike}
				/>
			</div>
		{/if}
	</div>
</div>
