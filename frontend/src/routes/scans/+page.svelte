<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import {
		countNeedingAttention,
		getAttentionProblems,
		getScrapeRuns,
		getSourceHealth,
		type AttentionProblem,
		type ScrapeRun,
		type SourceHealth
	} from '$lib/api/scrapes';
	import { Badge, Button, Card, ErrorNotice, PageHeader, Skeleton, attention } from '$lib/ui';
	import AttentionSection from '$lib/scans/AttentionSection.svelte';
	import HealthSection from '$lib/scans/HealthSection.svelte';
	import HistorySection from '$lib/scans/HistorySection.svelte';
	import { Loader } from '$lib/scans/loader.svelte';

	const PAGE_SIZE = 50;
	const MAX_RUNS = 500; // the API's own cap

	// --- The three sections, each loaded and failing on its own ---

	const problems = new Loader<AttentionProblem[]>(() => getAttentionProblems());
	const health = new Loader<SourceHealth[]>(() => getSourceHealth());
	const history = new Loader<ScrapeRun[]>(() => getScrapeRuns({ spider: spider || undefined, limit }));

	// --- URL state: /scans?spider=alio&run=12 ---

	const spider = $derived($page.url.searchParams.get('spider') ?? '');
	const openRun = $derived.by(() => {
		const raw = Number($page.url.searchParams.get('run'));
		return Number.isInteger(raw) && raw > 0 ? raw : null;
	});
	let limit = $state(PAGE_SIZE);
	let loadingMore = $state(false);

	function href(params: { spider?: string; run?: number | null }): string {
		const query = new URLSearchParams();
		if (params.spider) query.set('spider', params.spider);
		if (params.run) query.set('run', String(params.run));
		const text = query.toString();
		return `/scans${text ? `?${text}` : ''}#istorija`;
	}

	function setQuery(changes: { spider?: string; run?: number | null }) {
		const target = new URL(href(changes), $page.url);
		goto(target.pathname + target.search, { replaceState: true, noScroll: true, keepFocus: true });
	}

	// --- Clock and refresh ---

	let now = $state(new Date());
	let refreshing = $state(false);

	const anyRunning = $derived(history.data?.some((r) => r.status === 'running') ?? false);

	async function refreshAll(quiet: boolean) {
		now = new Date();
		await Promise.all([problems.load(quiet), health.load(quiet), history.load(quiet)]);
	}

	async function refreshByHand() {
		refreshing = true;
		try {
			await refreshAll(false);
		} finally {
			refreshing = false;
		}
	}

	onMount(() => {
		problems.load();
		health.load();
		// Every 10 s while a scan is running, otherwise every minute.
		let ticks = 0;
		const timer = setInterval(() => {
			ticks += 1;
			if (anyRunning || ticks % 6 === 0) refreshAll(true);
			else now = new Date();
		}, 10_000);
		return () => clearInterval(timer);
	});

	// The history reloads when the source or the page size changes; a different source starts
	// from a skeleton, a bigger page keeps the rows on screen.
	let loadedSpider: string | null = null;
	$effect(() => {
		const current = spider;
		void limit;
		untrack(() => {
			if (loadedSpider !== null && loadedSpider !== current) {
				limit = PAGE_SIZE;
				history.reset();
			}
			loadedSpider = current;
			history.load().finally(() => (loadingMore = false));
		});
	});

	// The header indicator shows the same count this page is built from.
	$effect(() => {
		if (problems.data && health.data) {
			attention.count = countNeedingAttention(problems.data, health.data);
		}
	});

	const sourceOptions = $derived(
		health.data?.map((r) => ({ value: r.spider, label: r.label })) ??
			(spider ? [{ value: spider, label: spider }] : [])
	);
	const labels = $derived(Object.fromEntries(sourceOptions.map((o) => [o.value, o.label])));
	const labelOf = (name: string) => labels[name] ?? name;

	const canLoadMore = $derived(
		(history.data?.length ?? 0) >= limit && limit < MAX_RUNS
	);

	function more() {
		loadingMore = true;
		limit = Math.min(limit + PAGE_SIZE, MAX_RUNS);
	}
</script>

<svelte:head>
	<title>Nuskaitymai — NT Paieška</title>
</svelte:head>

<PageHeader
	title="Nuskaitymai"
	description="Ar kiekvienas šaltinis veikia, kam reikia jūsų dėmesio ir ką rado paskutiniai nuskaitymai."
>
	{#snippet actions()}
		{#if anyRunning}
			<Badge tone="new">Vyksta nuskaitymas</Badge>
		{/if}
		<Button icon="refresh" loading={refreshing} onclick={refreshByHand}>Atnaujinti</Button>
	{/snippet}
</PageHeader>

<div class="page-container flex flex-col gap-8 pb-12">
	<!-- 1. Needs attention: only when there is something. -->
	{#if problems.error !== undefined}
		<ErrorNotice
			title="Nepavyko užkrauti sąrašo „Reikia dėmesio“"
			error={problems.error}
			onretry={() => problems.load()}
		/>
	{:else if problems.data && problems.data.length > 0}
		<AttentionSection
			problems={problems.data}
			{now}
			runHref={(name, runId) => href({ spider: name, run: runId })}
		/>
	{/if}

	<!-- 2. Source health. -->
	{#if health.error !== undefined}
		<ErrorNotice
			title="Nepavyko užkrauti šaltinių būklės"
			error={health.error}
			onretry={() => health.load()}
		/>
	{:else if health.loading || !health.data}
		<section aria-label="Šaltiniai" aria-busy="true">
			<h2 class="text-lg font-semibold text-ink">Šaltiniai</h2>
			<Card class="mt-3">
				<div class="flex flex-col gap-5">
					{#each Array(4) as _, i (i)}
						<div class="flex flex-col gap-2">
							<Skeleton width="30%" />
							<Skeleton width="60%" />
						</div>
					{/each}
				</div>
			</Card>
		</section>
	{:else}
		<HealthSection rows={health.data} {now} historyHref={(name) => href({ spider: name })} />
	{/if}

	<!-- 3. History. -->
	{#if history.error !== undefined}
		<section id="istorija" aria-label="Nuskaitymų istorija" class="scroll-mt-20">
			<h2 class="text-lg font-semibold text-ink">Nuskaitymų istorija</h2>
			<ErrorNotice
				class="mt-3"
				title="Nepavyko užkrauti nuskaitymų istorijos"
				error={history.error}
				onretry={() => history.load()}
			/>
		</section>
	{:else if history.loading || !history.data}
		<section id="istorija" aria-label="Nuskaitymų istorija" aria-busy="true" class="scroll-mt-20">
			<h2 class="text-lg font-semibold text-ink">Nuskaitymų istorija</h2>
			<Card class="mt-3">
				<div class="flex flex-col gap-4">
					{#each Array(6) as _, i (i)}
						<Skeleton />
					{/each}
				</div>
			</Card>
		</section>
	{:else}
		<HistorySection
			runs={history.data}
			sources={sourceOptions}
			{spider}
			{openRun}
			{now}
			{canLoadMore}
			{loadingMore}
			{labelOf}
			runHref={(runId) => href({ spider, run: runId })}
			onfilter={(name) => setQuery({ spider: name })}
			ontoggle={(runId) => setQuery({ spider, run: openRun === runId ? null : runId })}
			onmore={more}
		/>
	{/if}
</div>
