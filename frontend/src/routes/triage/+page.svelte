<script lang="ts">
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { getSavedFilters, type SavedFilter } from '$lib/api/app';
	import { errorMessage } from '$lib/api/http';
	import { saveNote } from '$lib/listings/actions';
	import NoteDialog from '$lib/listings/NoteDialog.svelte';
	import { PROPERTY_TYPES, activeFilterCount, parseFilters } from '$lib/listings/query';
	import AdView from '$lib/triage/AdView.svelte';
	import DecisionBar from '$lib/triage/DecisionBar.svelte';
	import { actionForKey, dialogOpen, isTyping, type TriageAction } from '$lib/triage/keys';
	import { TriageSession } from '$lib/triage/session.svelte';
	import {
		ActionBar,
		Button,
		Chip,
		EmptyState,
		ErrorNotice,
		Select,
		Skeleton,
		formatNumber,
		plural,
		toast
	} from '$lib/ui';

	const session = new TriageSession();

	// The filters come from the URL, like on the list: `?saved=<id>` and `?types=house,plot`
	// are the same parameters, and so is anything else a link from the list carries.
	const filters = $derived(parseFilters($page.url.searchParams));
	const queryKey = $derived($page.url.searchParams.toString());
	const narrowed = $derived(activeFilterCount(filters) > 0);

	$effect(() => {
		queryKey;
		untrack(() => void session.start(filters));
	});

	let savedFilters = $state<SavedFilter[]>([]);
	$effect(() => {
		untrack(() => {
			getSavedFilters()
				.then((f) => (savedFilters = f))
				.catch((e) => toast.error(`Nepavyko užkrauti išsaugotų filtrų: ${errorMessage(e)}`));
		});
	});

	function setParam(name: string, value: string) {
		const url = new URL($page.url);
		if (value) url.searchParams.set(name, value);
		else url.searchParams.delete(name);
		goto(url.pathname + url.search, { replaceState: true, keepFocus: true, noScroll: true });
	}

	function toggleType(value: string) {
		const types = filters.types.includes(value)
			? filters.types.filter((t) => t !== value)
			: [...filters.types, value];
		setParam('types', types.join(','));
	}

	const savedOptions = $derived(savedFilters.map((s) => ({ value: String(s.id), label: s.name })));

	// --- The ad on screen ---
	const item = $derived(session.current);
	const approximate = $derived(
		item ? item.location_precision === 'city' || item.location_precision === '' : false
	);
	let photoIndex = $state(0);
	$effect.pre(() => {
		item?.id;
		photoIndex = 0;
	});

	function stepPhoto(step: 1 | -1) {
		const n = item?.photo_urls.length ?? 0;
		if (n > 1) photoIndex = (photoIndex + step + n) % n;
	}

	// Seen after it has been on screen as long as the list requires (see lib/listings/seen.ts).
	const DWELL_MS = 700;
	$effect(() => {
		const id = item?.id;
		if (id === undefined) return;
		const timer = setTimeout(() => void session.markSeenOnScreen(id), DWELL_MS);
		return () => clearTimeout(timer);
	});

	// The next ad's first photo is fetched while this one is looked at.
	$effect(() => {
		const next = session.items[session.index + 1]?.photo_urls[0];
		if (next) new Image().src = next;
	});

	// --- Note and place ---
	let noteOpen = $state(false);
	let placing = $state(false);

	async function onsaveNote(note: string) {
		const target = item;
		if (target) await saveNote(target, note, (patch) => session.patch(target.id, patch));
	}

	async function dislike() {
		if (!item || approximate || placing) return;
		placing = true;
		try {
			await session.dislike();
		} finally {
			placing = false;
		}
	}

	function openOriginal() {
		const url = item?.sources[0]?.source_url;
		if (url) window.open(url, '_blank', 'noopener,noreferrer');
	}

	// --- Keyboard ---
	let announce = $state('');

	function run(action: TriageAction) {
		if (action === 'back') {
			void session.back();
			return;
		}
		if (!item) return;
		switch (action) {
			case 'like':
				announce = 'Pamėgta';
				return session.decide('like');
			case 'skip':
				announce = 'Praleista';
				return session.decide('skip');
			case 'reject':
				announce = 'Atmesta';
				return session.decide('reject');
			case 'note':
				noteOpen = true;
				return;
			case 'place':
				return void dislike();
			case 'open':
				return openOriginal();
			case 'photo-prev':
				return stepPhoto(-1);
			case 'photo-next':
				return stepPhoto(1);
		}
	}

	function onkeydown(event: KeyboardEvent) {
		if (event.defaultPrevented || session.status !== 'ready') return;
		if (isTyping(event.target) || noteOpen || dialogOpen()) return;
		const action = actionForKey(event);
		if (!action) return;
		event.preventDefault();
		run(action);
	}

	// One clock for the ad on screen ("rastas prieš 2 d.").
	const now = new Date();
</script>

<svelte:head>
	<title>Peržiūra — NT Paieška</title>
</svelte:head>

<svelte:window {onkeydown} />

<h1 class="sr-only">Peržiūra</h1>
<p class="sr-only" aria-live="polite">{announce}</p>

<div class="flex min-h-[calc(100dvh-var(--header-h))] flex-col">
	<ActionBar position="top">
		<Button
			variant="quiet"
			icon="chevron-left"
			disabled={!session.canGoBack}
			aria-keyshortcuts="z"
			onclick={() => session.back()}
		>
			Atgal
		</Button>
		{#if session.status === 'ready' && item}
			<p class="text-sm tabular-nums text-ink-muted" aria-label="Eilė">
				{session.position} iš {session.total}
			</p>
		{/if}
		<div class="ml-auto flex flex-wrap items-center gap-2">
			<div role="group" aria-label="Turto tipas" class="flex items-center gap-2">
				{#each PROPERTY_TYPES as type (type.value)}
					<Chip pressed={filters.types.includes(type.value)} onclick={() => toggleType(type.value)}>
						{type.label}
					</Chip>
				{/each}
			</div>
			{#if savedOptions.length}
				<Select
					aria-label="Išsaugotas filtras"
					class="w-44"
					placeholder="Išsaugotas filtras"
					options={savedOptions}
					value={filters.saved}
					onchange={(e: Event) => setParam('saved', (e.currentTarget as HTMLSelectElement).value)}
				/>
			{/if}
		</div>
	</ActionBar>

	<div class="page-container flex-1 py-4 sm:py-5">
		{#if session.status === 'error'}
			<ErrorNotice
				title="Nepavyko užkrauti skelbimų peržiūrai"
				error={session.error}
				onretry={() => session.start(filters)}
			/>
		{:else if session.status === 'loading'}
			<div
				class="grid gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] lg:gap-8"
				aria-busy="true"
				aria-label="Skelbimas kraunamas"
			>
				<Skeleton variant="block" height="100%" class="aspect-[4/3] max-h-[65dvh] lg:max-h-none lg:aspect-auto lg:h-[max(20rem,calc(100dvh-19rem))]" />
				<div class="flex flex-col gap-3">
					<Skeleton width="30%" height="1.25rem" />
					<Skeleton width="90%" height="1.75rem" />
					<Skeleton width="40%" height="2rem" />
					<Skeleton width="65%" />
					<Skeleton width="50%" />
					<Skeleton lines={3} />
				</div>
			</div>
		{:else if item}
			<AdView {item} {photoIndex} onphoto={stepPhoto} {approximate} {now} />
		{:else if session.moreError}
			<ErrorNotice
				title="Nepavyko užkrauti kitų skelbimų"
				error={session.moreError}
				onretry={() => session.retryMore()}
			/>
		{:else if session.loadingMore || session.hasMore}
			<div aria-busy="true" aria-label="Skelbimai kraunami">
				<Skeleton variant="block" height="14rem" />
			</div>
		{:else if session.decided === 0}
			<EmptyState
				title="Nieko naujo"
				description={narrowed
					? 'Pagal šiuos filtrus neperžiūrėtų skelbimų nėra.'
					: 'Neperžiūrėtų skelbimų nėra. Kai nuskaitymai atras ką nors naujo, tai atsiras čia.'}
			>
				{#snippet actions()}
					<Button variant="primary" href="/listings">Į skelbimų sąrašą</Button>
				{/snippet}
			</EmptyState>
		{:else}
			<section class="mx-auto max-w-md py-10 text-center" aria-labelledby="triage-done">
				<h2 id="triage-done" class="text-lg font-semibold text-ink">Peržiūra baigta</h2>
				<p class="mt-1 text-sm text-ink-muted">
					Peržiūrėta {session.decided}
					{plural(session.decided, 'skelbimas', 'skelbimai', 'skelbimų')}.
				</p>
				<dl class="mt-6 grid grid-cols-3 gap-4">
					<div>
						<dd class="text-2xl font-semibold tabular-nums text-ink">{formatNumber(session.liked)}</dd>
						<dt class="text-sm text-ink-muted">Patiko</dt>
					</div>
					<div>
						<dd class="text-2xl font-semibold tabular-nums text-ink">{formatNumber(session.skipped)}</dd>
						<dt class="text-sm text-ink-muted">Praleista</dt>
					</div>
					<div>
						<dd class="text-2xl font-semibold tabular-nums text-ink">{formatNumber(session.rejected)}</dd>
						<dt class="text-sm text-ink-muted">Atmesta</dt>
					</div>
				</dl>
				{#if session.placesHidden > 0}
					<p class="mt-4 text-sm text-ink-muted">
						Paslėptų vietų: {session.placesHidden}
					</p>
				{/if}
				<div class="mt-8 flex flex-wrap justify-center gap-2">
					<Button variant="primary" href="/listings">Į skelbimų sąrašą</Button>
					{#if session.liked > 0}
						<Button href="/listings?view=favourites">Mėgstami</Button>
					{/if}
				</div>
			</section>
		{/if}
	</div>

	{#if session.status === 'ready' && item}
		<DecisionBar
			hasNote={!!item.note}
			{approximate}
			{placing}
			busy={session.undoing}
			ondecide={(d) => run(d)}
			onnote={() => run('note')}
			onplace={() => run('place')}
		/>
	{/if}
</div>

<NoteDialog
	bind:open={noteOpen}
	title={item?.title ?? ''}
	note={item?.note ?? ''}
	onsave={onsaveNote}
/>
