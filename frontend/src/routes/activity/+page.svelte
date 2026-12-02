<script lang="ts">
	/*
	 * /activity, "Veikla": what does what, what is active, what is done. The live browser (a
	 * real Chromium the owner watches and drives), the scans running and queued, what needs
	 * him, and today's results. One API answer, polled every 3 s while the tab is visible.
	 */
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { getActivity, type Activity } from '$lib/api/activity';
	import { Button, Card, ErrorNotice, PageHeader, Skeleton } from '$lib/ui';
	import { Loader } from '$lib/scans/loader.svelte';
	import DoneSection from '$lib/activity/DoneSection.svelte';
	import LiveBrowserCard from '$lib/activity/LiveBrowserCard.svelte';
	import NeedsYouSection from '$lib/activity/NeedsYouSection.svelte';
	import NowSection from '$lib/activity/NowSection.svelte';
	import { BUSY_STATES } from '$lib/activity/labels';

	const POLL_MS = 3000;

	const activity = new Loader<Activity>(() => getActivity());
	let now = $state(new Date());
	let refreshing = $state(false);

	// The screen shows by itself while something happens on it; the owner's own choice wins.
	let screenChoice = $state<boolean | null>(null);
	const busy = $derived(BUSY_STATES.has(activity.data?.live_browser.state ?? ''));
	const screenShown = $derived(screenChoice ?? busy);

	function refresh() {
		now = new Date();
		return activity.load(true);
	}

	/** "Bandyti dar kartą" on the notices: a refresh whose failure is shown, not kept quiet. */
	function retry() {
		now = new Date();
		return activity.load(false);
	}

	async function refreshByHand() {
		refreshing = true;
		try {
			await activity.load(false);
			now = new Date();
		} finally {
			refreshing = false;
		}
	}

	onMount(() => {
		activity.load();
		const tick = () => {
			if (document.visibilityState === 'visible') refresh();
		};
		const timer = setInterval(tick, POLL_MS);
		document.addEventListener('visibilitychange', tick);
		return () => {
			clearInterval(timer);
			document.removeEventListener('visibilitychange', tick);
		};
	});

	// /activity?spresti=<id>: the link of a notification, a message or a /scans card. The
	// section opens that item's page in the live browser once, then it leaves the address.
	const solveId = $derived.by(() => {
		const raw = Number($page.url.searchParams.get('spresti'));
		return Number.isInteger(raw) && raw > 0 ? raw : null;
	});

	function dropSolveParam() {
		const url = new URL($page.url);
		url.searchParams.delete('spresti');
		void goto(url.pathname + url.search, { replaceState: true, noScroll: true, keepFocus: true });
	}

	const runHref = (spider: string, runId: number) =>
		`/scans?${new URLSearchParams({ spider, run: String(runId) })}#istorija`;
</script>

<svelte:head>
	<title>Veikla — NT Paieška</title>
</svelte:head>

<PageHeader
	sticky
	title="Veikla"
	description="Kas dabar vyksta, ko reikia iš jūsų ir kas jau padaryta. Gyva naršyklė rodo, ką daro nuskaitymas, ir leidžia jums įsikišti."
>
	{#snippet actions()}
		<Button icon="refresh" loading={refreshing} onclick={refreshByHand}>Atnaujinti</Button>
	{/snippet}
</PageHeader>

<div class="page-container flex flex-col gap-8 pb-12 pt-6">
	{#if activity.error !== undefined && !activity.data}
		<ErrorNotice
			title="Nepavyko užkrauti veiklos"
			error={activity.error}
			onretry={() => activity.load()}
		/>
	{:else if !activity.data}
		<div aria-busy="true" class="flex flex-col gap-8">
			<Card>
				<div class="flex flex-col gap-3">
					<Skeleton width="30%" />
					<Skeleton width="50%" />
					<Skeleton variant="block" height="12rem" />
				</div>
			</Card>
			{#each Array(3) as _, i (i)}
				<Card>
					<div class="flex flex-col gap-3">
						<Skeleton width="20%" />
						<Skeleton />
						<Skeleton width="70%" />
					</div>
				</Card>
			{/each}
		</div>
	{:else}
		{@const data = activity.data}
		{#if activity.staleError !== undefined}
			<!-- The page keeps the last answer on screen: say that it is not current. -->
			<ErrorNotice
				title="Nepavyko atnaujinti veiklos: rodoma paskutinė gauta būsena"
				error={activity.staleError}
				onretry={retry}
			/>
		{/if}
		<LiveBrowserCard
			live={data.live_browser}
			sources={data.sources}
			sessions={data.sessions}
			{now}
			{screenShown}
			onscreen={(shown) => (screenChoice = shown)}
			onchanged={refresh}
		/>
		<NowSection
			running={data.running}
			queued={data.queued}
			queueKnown={data.queue_known}
			{now}
			{runHref}
			onretry={retry}
		/>
		<NeedsYouSection
			items={data.attention_open}
			live={data.live_browser}
			{now}
			onchanged={refresh}
			onopened={() => (screenChoice = true)}
			{solveId}
			onsolvehandled={dropSolveParam}
		/>
		<DoneSection today={data.today} recent={data.recent} {now} {runHref} />
	{/if}
</div>
