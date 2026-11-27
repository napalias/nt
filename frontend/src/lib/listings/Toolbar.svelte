<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import type { FeedCounts, SavedFilter } from '$lib/api/app';
	import { macOnlyShown } from '$lib/lan.svelte';
	import {
		ActionBar,
		Button,
		Chip,
		NumberInput,
		SegmentedControl,
		Select,
		Switch,
		TextInput,
		cx
	} from '$lib/ui';
	import {
		DEFAULT_SORT,
		LAND_PURPOSES,
		PROPERTY_TYPES,
		SORTS,
		STAGE_FILTER_OPTIONS,
		UTILITIES,
		VIEWS,
		activeFilterCount,
		emptyFilters,
		filterKey,
		filtersToParams,
		parseFilters,
		parseSort,
		type Filters
	} from './query';

	interface Props {
		/** What each view tab returns under the current filters. Null until the first answer. */
		counts: FeedCounts | null;
		savedFilters: SavedFilter[];
		/** Is a home point set? Null while the settings are loading. */
		homeSet: boolean | null;
	}

	let { counts, savedFilters, homeSet }: Props = $props();

	// The URL is the truth. `form` is what the inputs show while the owner types; it is pushed
	// to the URL a moment after the last keystroke, and reset when the URL changes from outside
	// (back button, a link, a saved filter).
	let form = $state<Filters>(parseFilters($page.url.searchParams));
	let pushedKey = filterKey(parseFilters($page.url.searchParams));
	let panelOpen = $state(false);

	$effect(() => {
		const fromUrl = parseFilters($page.url.searchParams);
		const key = filterKey(fromUrl);
		if (key !== pushedKey) {
			pushedKey = key;
			form = fromUrl;
		}
	});

	$effect(() => {
		const key = filterKey(form);
		if (key === pushedKey) return;
		const timer = setTimeout(() => {
			pushedKey = key;
			const params = filtersToParams(form, $page.url.searchParams);
			const query = params.toString();
			goto($page.url.pathname + (query ? `?${query}` : ''), {
				replaceState: true,
				keepFocus: true,
				noScroll: true
			});
		}, 400);
		return () => clearTimeout(timer);
	});

	const sort = $derived(parseSort($page.url.searchParams));
	const activeCount = $derived(activeFilterCount(form));

	const viewOptions = $derived(
		VIEWS.map((v) => ({ value: v.value, label: v.label, count: counts ? counts[v.value] : null }))
	);
	const sortOptions = $derived(
		SORTS.map((s) => ({ value: s.value, label: s.label, disabled: s.value === 'distance' && homeSet === false }))
	);
	const savedOptions = $derived(
		savedFilters.map((s) => ({ value: String(s.id), label: s.name }))
	);

	function setSort(value: string) {
		const url = new URL($page.url);
		if (value === DEFAULT_SORT) url.searchParams.delete('sort');
		else url.searchParams.set('sort', value);
		url.searchParams.delete('page');
		goto(url.pathname + url.search, { keepFocus: true, noScroll: true });
	}

	const toggled = (list: string[], value: string) =>
		list.includes(value) ? list.filter((v) => v !== value) : [...list, value];

	function toggleType(value: string) {
		form.types = toggled(form.types, value);
		// Land filters only make sense with plots: dropping them with the plots keeps a hidden
		// control from narrowing the list.
		if (form.types.length > 0 && !form.types.includes('plot')) {
			form.land = [];
			form.utilities = [];
		}
		// The same for the living area when only plots are left: a plot has none.
		if (form.types.length > 0 && form.types.every((t) => t === 'plot')) form.minArea = null;
	}

	// The living-area filter judges buildings: shown unless only plots are chosen, and kept
	// while it is set so it can be cleared.
	const areaFilter = $derived(
		form.types.length === 0 || form.types.some((t) => t !== 'plot') || form.minArea !== null
	);

	// Land purpose and utilities show when plots are in the list (plots chosen, or no type
	// chosen), and stay while one of them is set so it can be turned off.
	const plotFilters = $derived(
		form.types.length === 0 ||
			form.types.includes('plot') ||
			form.land.length > 0 ||
			form.utilities.length > 0
	);

	// The plot block is closed until asked for, and open from the start (or when a link or a saved
	// filter sets one) while a land or utility filter is on, so a narrowed list never hides why.
	const plotCount = $derived((form.land.length > 0 ? 1 : 0) + (form.utilities.length > 0 ? 1 : 0));
	const opened = parseFilters($page.url.searchParams);
	let plotOpen = $state(opened.land.length > 0 || opened.utilities.length > 0);
	$effect(() => {
		if (plotCount > 0) plotOpen = true;
	});

	// A stage filter written by hand in the URL ("call,viewed") is not one of the single options:
	// show it as its own option instead of an empty select.
	const stageOptions = $derived(
		form.stage && !STAGE_FILTER_OPTIONS.some((o) => o.value === form.stage)
			? [
					...STAGE_FILTER_OPTIONS,
					{
						value: form.stage,
						label: form.stage
							.split(',')
							.map((s) => STAGE_FILTER_OPTIONS.find((o) => o.value === s)?.label ?? s)
							.join(', ')
					}
				]
			: STAGE_FILTER_OPTIONS
	);
</script>

<ActionBar position="top">
	<!-- On a phone the six tabs are two even rows of three equal tabs (no empty grey area). -->
	<SegmentedControl
		class="max-sm:grid max-sm:w-full max-sm:grid-cols-3"
		label="Skelbimų rodinys"
		param="view"
		defaultValue="all"
		options={viewOptions}
	/>
	<div class="ml-auto flex items-center gap-2 max-sm:w-full">
		<Select
			aria-label="Rikiavimas"
			class="min-w-0 flex-1 sm:w-56 sm:flex-none"
			options={sortOptions}
			value={sort}
			onchange={(e: Event) => setSort((e.currentTarget as HTMLSelectElement).value)}
		/>
		<Button
			class="lg:hidden"
			aria-expanded={panelOpen}
			aria-controls="listing-filters"
			icon={panelOpen ? 'chevron-down' : 'plus'}
			onclick={() => (panelOpen = !panelOpen)}
		>
			Filtrai{activeCount ? ` (${activeCount})` : ''}
		</Button>
	</div>
</ActionBar>

<!-- Quick filters. Not pinned: they scroll away with the list once set. -->
<section
	id="listing-filters"
	aria-label="Filtrai"
	class={cx('border-b border-line bg-surface', panelOpen ? 'block' : 'hidden', 'lg:block')}
>
	<!-- One compact block of controls; each has an accessible name instead of a visible label. -->
	<div class="page-container flex flex-wrap items-center gap-2 py-3">
		<Select
			aria-label="Išsaugotas filtras"
			class="w-full sm:w-52"
			placeholder="Išsaugotas filtras"
			options={savedOptions}
			bind:value={form.saved}
		/>
		<TextInput
			type="search"
			aria-label="Raktažodis"
			placeholder="Raktažodis"
			class="w-full sm:w-44"
			bind:value={form.q}
		/>
		<div role="group" aria-label="Turto tipas" class="flex items-center gap-2">
			{#each PROPERTY_TYPES as type (type.value)}
				<Chip pressed={form.types.includes(type.value)} onclick={() => toggleType(type.value)}>
					{type.label}
				</Chip>
			{/each}
		</div>
		<div role="group" aria-label="Kaina" class="flex w-full gap-2 sm:w-auto">
			<NumberInput unit="€" min={0} placeholder="Kaina nuo" aria-label="Kaina nuo" class="min-w-0 flex-1 sm:w-40 sm:flex-none" bind:value={form.minPrice} />
			<NumberInput unit="€" min={0} placeholder="iki" aria-label="Kaina iki" class="min-w-0 flex-1 sm:w-32 sm:flex-none" bind:value={form.maxPrice} />
		</div>
		{#if areaFilter}
			<NumberInput
				unit="m²"
				min={0}
				placeholder="Namo plotas nuo"
				aria-label="Gyvenamasis plotas nuo, m²"
				class="w-full sm:w-48"
				bind:value={form.minArea}
			/>
		{/if}
		<div role="group" aria-label="Sklypo dydis" class="flex w-full gap-2 sm:w-auto">
			<NumberInput unit="a" min={0} placeholder="Sklypas nuo" aria-label="Sklypo dydis nuo, arais" class="min-w-0 flex-1 sm:w-40 sm:flex-none" bind:value={form.minPlot} />
			<NumberInput unit="a" min={0} placeholder="iki" aria-label="Sklypo dydis iki, arais" class="min-w-0 flex-1 sm:w-32 sm:flex-none" bind:value={form.maxPlot} />
		</div>
		<NumberInput
			unit="km"
			min={0}
			placeholder="Atstumas iki"
			aria-label="Didžiausias atstumas nuo namų, km"
			disabled={homeSet === false}
			class="w-full sm:w-40"
			bind:value={form.maxDistKm}
		/>
		<Select
			aria-label="Filtruoti pagal eigos etapą"
			class="w-full sm:w-48"
			placeholder="Eigos etapas"
			options={stageOptions}
			bind:value={form.stage}
		/>
	</div>

	<!-- What the list leaves out by default or on request: the switches share one line, with the
	     plot filters (land purpose, utilities) one click away instead of a block of their own. -->
	<div class="page-container flex flex-wrap items-center gap-x-6 gap-y-2 pb-3">
		<Switch bind:checked={form.showHidden} label="Rodyti paslėptus" class="items-center" />
		<Switch bind:checked={form.hideReserved} label="Slėpti rezervuotus" class="items-center" />
		<div class="flex items-center gap-2 max-sm:w-full max-sm:justify-between sm:ml-auto">
			{#if plotFilters}
				<Button
					variant="quiet"
					aria-expanded={plotOpen}
					aria-controls="plot-filters"
					icon={plotOpen ? 'chevron-down' : 'plus'}
					onclick={() => (plotOpen = !plotOpen)}
				>
					Sklypo savybės{plotCount ? ` (${plotCount})` : ''}
				</Button>
			{/if}
			{#if activeCount > 0}
				<Button variant="quiet" icon="x" onclick={() => (form = emptyFilters())}>Išvalyti</Button>
			{/if}
		</div>
	</div>

	{#if plotFilters && plotOpen}
		<div id="plot-filters" class="page-container flex flex-col gap-2 pb-3">
			<div role="group" aria-label="Žemės paskirtis" class="flex flex-wrap items-center gap-2">
				<span class="w-28 text-sm text-ink-subtle">Paskirtis</span>
				{#each LAND_PURPOSES as purpose (purpose.value)}
					<Chip
						pressed={form.land.includes(purpose.value)}
						onclick={() => (form.land = toggled(form.land, purpose.value))}
					>
						{purpose.label}
					</Chip>
				{/each}
			</div>
			<div role="group" aria-label="Komunikacijos" class="flex flex-wrap items-center gap-2">
				<span class="w-28 text-sm text-ink-subtle">Komunikacijos</span>
				{#each UTILITIES as utility (utility.value)}
					<Chip
						pressed={form.utilities.includes(utility.value)}
						onclick={() => (form.utilities = toggled(form.utilities, utility.value))}
					>
						{utility.label}
					</Chip>
				{/each}
			</div>
		</div>
	{/if}
	{#if homeSet === false}
		<p class="page-container pb-3 text-xs text-ink-subtle">
			Atstumo filtras išjungtas: namų taškas nenustatytas.
			{#if macOnlyShown()}<a href="/settings" class="text-brand-700 underline underline-offset-2">Nustatyti nustatymuose</a>{/if}
		</p>
	{/if}
</section>
