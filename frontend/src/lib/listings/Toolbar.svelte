<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import type { FeedCounts, SavedFilter } from '$lib/api/app';
	import {
		ActionBar,
		Button,
		Chip,
		Field,
		NumberInput,
		SegmentedControl,
		Select,
		Switch,
		TextInput,
		cx
	} from '$lib/ui';
	import {
		DEFAULT_SORT,
		PROPERTY_TYPES,
		SORTS,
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

	function toggleType(value: string) {
		form.types = form.types.includes(value)
			? form.types.filter((t) => t !== value)
			: [...form.types, value];
	}
</script>

<ActionBar position="top">
	<SegmentedControl label="Skelbimų rodinys" param="view" defaultValue="all" options={viewOptions} />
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
	<div class="page-container grid gap-x-4 gap-y-4 py-4 sm:grid-cols-2 lg:grid-cols-4">
		<Field label="Išsaugotas filtras">
			{#snippet children(a)}
				<Select {...a} placeholder="Nepasirinktas" options={savedOptions} bind:value={form.saved} />
			{/snippet}
		</Field>

		<Field label="Raktažodis">
			{#snippet children(a)}
				<TextInput {...a} type="search" placeholder="pvz. sodyba tvenkinys" bind:value={form.q} />
			{/snippet}
		</Field>

		<div class="flex flex-col gap-1.5">
			<span class="text-sm font-medium text-ink" id="type-label">Tipas</span>
			<div role="group" aria-labelledby="type-label" class="flex h-10 flex-wrap items-center gap-2">
				{#each PROPERTY_TYPES as type (type.value)}
					<Chip pressed={form.types.includes(type.value)} onclick={() => toggleType(type.value)}>
						{type.label}
					</Chip>
				{/each}
			</div>
		</div>

		<div class="flex items-end sm:col-span-2 lg:col-span-1">
			<Switch bind:checked={form.showHidden} label="Rodyti paslėptus" class="h-10 items-center" />
		</div>

		<Field label="Kaina">
			{#snippet children(a)}
				<div class="flex items-center gap-2">
					<NumberInput {...a} unit="€" min={0} placeholder="Nuo" bind:value={form.minPrice} />
					<NumberInput unit="€" min={0} placeholder="Iki" aria-label="Kaina iki" bind:value={form.maxPrice} />
				</div>
			{/snippet}
		</Field>

		<Field label="Sklypo dydis">
			{#snippet children(a)}
				<div class="flex items-center gap-2">
					<NumberInput {...a} unit="a" min={0} placeholder="Nuo" bind:value={form.minPlot} />
					<NumberInput unit="a" min={0} placeholder="Iki" aria-label="Sklypo dydis iki" bind:value={form.maxPlot} />
				</div>
			{/snippet}
		</Field>

		<Field label="Atstumas nuo namų">
			{#snippet children(a)}
				<NumberInput
					{...a}
					unit="km"
					min={0}
					placeholder="Iki"
					disabled={homeSet === false}
					bind:value={form.maxDistKm}
				/>
				{#if homeSet === false}
					<p class="text-xs text-ink-subtle">
						Namų taškas nenustatytas.
						<a href="/settings" class="text-brand-700 underline underline-offset-2">Nustatyti nustatymuose</a>
					</p>
				{/if}
			{/snippet}
		</Field>

		<div class="flex items-end">
			{#if activeCount > 0}
				<Button variant="quiet" icon="x" onclick={() => (form = emptyFilters())}>Išvalyti filtrus</Button>
			{/if}
		</div>
	</div>
</section>
