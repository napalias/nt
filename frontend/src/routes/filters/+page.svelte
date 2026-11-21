<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import {
		getSavedFilters,
		getSettings,
		patchSavedFilter,
		switchOffSavedFilter,
		type SavedFilter,
		type Settings
	} from '$lib/api/app';
	import { errorMessage } from '$lib/api/http';
	import FilterForm from '$lib/filters/FilterForm.svelte';
	import { summarizeFilter } from '$lib/filters/summary';
	import {
		Badge,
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

	let filters = $state<SavedFilter[] | null>(null);
	let settings = $state<Settings | null>(null);
	let loadError = $state<unknown>(undefined);
	// Ids whose switch is in flight, so a double click cannot send twice.
	let busy = $state<number[]>([]);

	// The URL is the state: /filters is the list, ?new the empty form, ?edit=<id> the form for one filter.
	const creating = $derived($page.url.searchParams.has('new'));
	const editId = $derived(Number($page.url.searchParams.get('edit')) || null);
	const editing = $derived(editId !== null ? (filters?.find((f) => f.id === editId) ?? null) : null);
	const inForm = $derived(creating || editId !== null);

	const active = $derived((filters ?? []).filter((f) => f.is_active));
	const inactive = $derived((filters ?? []).filter((f) => !f.is_active));

	async function load() {
		loadError = undefined;
		try {
			const [list, mine] = await Promise.all([getSavedFilters(true), getSettings()]);
			filters = list;
			settings = mine;
		} catch (e) {
			loadError = e;
		}
	}

	onMount(load);

	function replace(updated: SavedFilter) {
		filters = (filters ?? []).map((f) => (f.id === updated.id ? updated : f));
	}

	function saved(filter: SavedFilter) {
		const exists = (filters ?? []).some((f) => f.id === filter.id);
		filters = exists ? (filters ?? []).map((f) => (f.id === filter.id ? filter : f)) : [filter, ...(filters ?? [])];
		toast.success(exists ? 'Filtras atnaujintas' : 'Filtras išsaugotas');
		goto('/filters');
	}

	async function switchOff(filter: SavedFilter) {
		busy = [...busy, filter.id];
		try {
			replace(await switchOffSavedFilter(filter.id));
			toast.show(`Filtras „${filter.name}“ išjungtas`, {
				actionLabel: 'Atšaukti',
				onaction: () => switchOn(filter, false)
			});
		} catch (e) {
			toast.error(errorMessage(e, 'Nepavyko išjungti filtro'));
		} finally {
			busy = busy.filter((id) => id !== filter.id);
		}
	}

	async function switchOn(filter: SavedFilter, announce = true) {
		busy = [...busy, filter.id];
		try {
			replace(await patchSavedFilter(filter.id, { is_active: true }));
			if (announce) toast.success(`Filtras „${filter.name}“ vėl įjungtas`);
		} catch (e) {
			toast.error(errorMessage(e, 'Nepavyko įjungti filtro'));
		} finally {
			busy = busy.filter((id) => id !== filter.id);
		}
	}

	const countText = (n: number) => `${formatNumber(n)} ${plural(n, 'skelbimas', 'skelbimai', 'skelbimų')}`;
</script>

<svelte:head>
	<title>{inForm ? (creating ? 'Naujas filtras' : 'Redaguoti filtrą') : 'Filtrai'} — NT Paieška</title>
</svelte:head>

{#if inForm}
	<PageHeader
		title={creating ? 'Naujas filtras' : 'Redaguoti filtrą'}
		description="Visos sąlygos nebūtinos: ko nenurodysite, to neribosime."
		back={{ href: '/filters', label: 'Visi filtrai' }}
	/>
	{#if loadError}
		<div class="page-container"><ErrorNotice title="Nepavyko užkrauti filtrų" error={loadError} onretry={load} /></div>
	{:else if !filters || !settings}
		<div class="page-container flex max-w-2xl flex-col gap-5">
			<Skeleton variant="block" height="2.5rem" />
			<Skeleton variant="block" height="2.5rem" />
			<Skeleton variant="block" height="8rem" />
		</div>
	{:else if creating}
		<FilterForm home={settings.home} onsaved={saved} oncancel={() => goto('/filters')} />
	{:else if editing}
		{#key editing.id}
			<FilterForm initial={editing} home={settings.home} onsaved={saved} oncancel={() => goto('/filters')} />
		{/key}
	{:else}
		<div class="page-container">
			<EmptyState title="Tokio filtro nėra" description="Gal jis buvo kito adreso nuoroda. Grįžkite į filtrų sąrašą.">
				{#snippet actions()}<Button href="/filters">Visi filtrai</Button>{/snippet}
			</EmptyState>
		</div>
	{/if}
{:else}
	<PageHeader
		title="Filtrai"
		description="Išsaugotos paieškos sąlygos skelbimų sąrašui ir dienos suvestinei. Filtrai niekada netrinami, tik išjungiami."
	>
		{#snippet actions()}
			<Button variant="primary" icon="plus" href="/filters?new">Naujas filtras</Button>
		{/snippet}
	</PageHeader>

	<div class="page-container flex flex-col gap-10 pb-12">
		{#if loadError}
			<ErrorNotice title="Nepavyko užkrauti filtrų" error={loadError} onretry={load} />
		{:else if !filters}
			<Card padding="none">
				<ul class="divide-y divide-line" aria-label="Kraunama">
					{#each [0, 1, 2] as i (i)}
						<li class="flex flex-col gap-3 p-4 sm:p-5">
							<Skeleton width="30%" />
							<Skeleton width="70%" />
							<Skeleton width="20%" />
						</li>
					{/each}
				</ul>
			</Card>
		{:else}
			{#if active.length}
				<section aria-label="Aktyvūs filtrai">
					<Card padding="none">
						<ul class="divide-y divide-line">
							{#each active as f (f.id)}
								<li class="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between sm:gap-6 sm:p-5">
									<div class="min-w-0">
										<h2 class="break-words text-base font-semibold text-ink">{f.name}</h2>
										<p class="mt-0.5 break-words text-sm text-ink-muted">{summarizeFilter(f)}</p>
										<p class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm text-ink-muted">
											<span class="tabular-nums">{countText(f.match_count)} dabar</span>
											{#if f.include_in_digest}
												<Badge>Dienos suvestinėje</Badge>
											{:else}
												<span class="text-ink-subtle">Ne suvestinėje</span>
											{/if}
											{#if f.instant_alert}<Badge>Pranešimas iškart</Badge>{/if}
										</p>
									</div>
									<div class="grid shrink-0 grid-cols-2 gap-2 sm:flex sm:items-center">
										<Button class="col-span-2 sm:col-span-1" href="/listings?saved={f.id}">Atidaryti sąrašą</Button>
										<Button variant="quiet" href="/filters?edit={f.id}">Redaguoti</Button>
										<Button variant="quiet" loading={busy.includes(f.id)} onclick={() => switchOff(f)}>Išjungti</Button>
									</div>
								</li>
							{/each}
						</ul>
					</Card>
				</section>
			{:else if !inactive.length}
				<EmptyState
					title="Dar nėra išsaugotų filtrų"
					description="Filtras įsimena kainą, tipą, sklypo dydį ir raktažodžius, kad sąrašą atidarytumėte vienu paspaudimu."
				>
					{#snippet actions()}<Button href="/filters?new">Sukurti pirmą filtrą</Button>{/snippet}
				</EmptyState>
			{:else}
				<p class="text-sm text-ink-muted">Visi filtrai išjungti.</p>
			{/if}

			{#if inactive.length}
				<section aria-labelledby="off-title" class="flex flex-col gap-3">
					<h2 id="off-title" class="text-lg font-semibold text-ink">Išjungti</h2>
					<Card padding="none" muted>
						<ul class="divide-y divide-line">
							{#each inactive as f (f.id)}
								<li class="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between sm:gap-6 sm:p-5">
									<div class="min-w-0">
										<h3 class="break-words text-sm font-medium text-ink-muted">{f.name}</h3>
										<p class="mt-0.5 break-words text-sm text-ink-subtle">{summarizeFilter(f)}</p>
									</div>
									<div class="grid shrink-0 grid-cols-2 gap-2 sm:flex sm:items-center">
										<Button loading={busy.includes(f.id)} onclick={() => switchOn(f)}>Įjungti</Button>
										<Button variant="quiet" href="/filters?edit={f.id}">Redaguoti</Button>
									</div>
								</li>
							{/each}
						</ul>
					</Card>
				</section>
			{/if}
		{/if}
	</div>
{/if}
