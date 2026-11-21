<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import type { FeedCounts, SavedFilter } from '$lib/api/app';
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
		<Switch bind:checked={form.showHidden} label="Rodyti paslėptus" class="items-center sm:ml-2" />
		{#if activeCount > 0}
			<Button variant="quiet" icon="x" onclick={() => (form = emptyFilters())}>Išvalyti</Button>
		{/if}
	</div>
	{#if homeSet === false}
		<p class="page-container pb-3 text-xs text-ink-subtle">
			Atstumo filtras išjungtas: namų taškas nenustatytas.
			<a href="/settings" class="text-brand-700 underline underline-offset-2">Nustatyti nustatymuose</a>
		</p>
	{/if}
</section>
