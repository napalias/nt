<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { getDedupPairs, sendVerdict, type DedupListing, type DedupPair } from '$lib/api/dedup';
	import { errorMessage } from '$lib/api/http';
	import { Button, Card, EmptyState, ErrorNotice, Icon, Skeleton, formatDate, formatRelativeDate, toast } from '$lib/ui';
	import { sourceLabel } from './labels';
	import { undoReport } from './outcome';
	import { decidedByLabel, decisionLabel, evidenceLine, historyLine, sameSourceLabel } from './reasons';

	/** The newest decided pairs shown; older ones stay in the database, not on this page. */
	const SHOWN = 15;

	let pairs = $state<DedupPair[]>([]);
	let loading = $state(true);
	let loadError = $state<unknown>(undefined);
	/** The pair whose "Keisti sprendimą" is running. */
	let changing = $state<number | null>(null);

	async function load() {
		loading = true;
		loadError = undefined;
		try {
			// The endpoint filters on one decision at a time; "unsure" pairs are not decisions.
			const [same, different] = await Promise.all([
				getDedupPairs({ decision: 'same', limit: SHOWN }),
				getDedupPairs({ decision: 'different', limit: SHOWN })
			]);
			pairs = [...same, ...different]
				.sort((a, b) => b.updated_at.localeCompare(a.updated_at))
				.slice(0, SHOWN);
		} catch (e) {
			loadError = e;
		} finally {
			loading = false;
		}
	}

	onMount(load);

	/**
	 * "Keisti sprendimą": the pair goes back to undecided and into the queue. An owner verdict
	 * also puts the groups back as far as that is still knowable; an automatic one leaves the
	 * groups as they are. The message says which.
	 */
	async function change(pair: DedupPair) {
		changing = pair.id;
		try {
			const result = await sendVerdict(pair.listing_a.id, pair.listing_b.id, 'unsure');
			pairs = pairs.filter((p) => p.id !== pair.id);
			const report = undoReport(result.pair);
			toast.show(report.text, {
				actionLabel: 'Atidaryti eilę',
				duration: report.groupsRestored ? 8000 : 12000,
				onaction: () => void goto('/duplicates')
			});
		} catch (e) {
			toast.error(`Sprendimo pakeisti nepavyko: ${errorMessage(e)}`);
		} finally {
			changing = null;
		}
	}
</script>

{#snippet ad(listing: DedupListing)}
	<a
		href={listing.source_url}
		target="_blank"
		rel="noopener noreferrer"
		class="inline-flex min-w-0 max-w-full items-center gap-1 text-brand-700 underline-offset-2 hover:underline"
	>
		<span class="truncate"><span class="font-medium">{sourceLabel(listing.source)}</span>: {listing.title}</span>
		<Icon name="external-link" size={14} class="shrink-0" />
	</a>
{/snippet}

<h2 class="text-lg font-semibold text-ink">Sprendimų istorija</h2>
<p class="mb-4 mt-1 max-w-prose text-sm text-ink-muted">
	Naujausi pasiekti sprendimai ir kas juos priėmė. „Keisti sprendimą“ grąžina porą į skiltį „Laukia sprendimo“.
</p>

{#if loadError}
	<ErrorNotice title="Nepavyko užkrauti sprendimų istorijos" error={loadError} onretry={load} />
{:else if loading}
	<div class="flex flex-col gap-3" aria-busy="true">
		<Skeleton lines={3} />
		<Skeleton lines={3} />
	</div>
{:else if pairs.length === 0}
	<EmptyState
		title="Sprendimų dar nėra"
		description="Čia matysite kiekvieną porą, dėl kurios jau nuspręsta, ir kas nusprendė: automatinis palyginimas, AI ar jūs."
	/>
{:else}
	<Card padding="none">
		<ul class="divide-y divide-line">
			{#each pairs as pair (pair.id)}
				{@const why = evidenceLine(pair.signals)}
				{@const earlier = historyLine(pair.history)}
				{@const sameSource = pair.listing_a.source === pair.listing_b.source}
				<li class="flex flex-col gap-1 px-4 py-3 text-sm sm:flex-row sm:items-start sm:gap-x-4 sm:px-5">
					<div class="flex min-w-0 flex-1 flex-col gap-1">
						<p class="flex flex-wrap items-baseline gap-x-2">
							<span class="font-medium text-ink">{decisionLabel(pair.decision)}</span>
							<span class="text-ink-muted">Nusprendė: {decidedByLabel(pair.decided_by)}</span>
							<span class="text-ink-subtle" title={formatDate(pair.updated_at)}>{formatRelativeDate(pair.updated_at)}</span>
						</p>
						<div class="flex min-w-0 flex-col gap-0.5 sm:flex-row sm:gap-x-4">
							{@render ad(pair.listing_a)}
							{@render ad(pair.listing_b)}
						</div>
						{#if sameSource}
							<p class="max-w-prose text-ink-muted">
								Abu skelbimai iš to paties portalo.{#if sameSourceLabel(pair.signals)} {sameSourceLabel(pair.signals)}{/if}
							</p>
						{/if}
						{#if why}<p class="max-w-prose text-ink-muted">{why}</p>{/if}
						{#if earlier}<p class="max-w-prose text-ink-subtle">{earlier}</p>{/if}
					</div>
					<Button
						variant="quiet"
						class="shrink-0 max-sm:-ml-4 max-sm:self-start"
						loading={changing === pair.id}
						disabled={changing !== null}
						onclick={() => change(pair)}
					>
						Keisti sprendimą
					</Button>
				</li>
			{/each}
		</ul>
	</Card>
	<p class="mt-3 text-sm text-ink-subtle">
		{#if pairs.length >= SHOWN}Rodoma {SHOWN} naujausių sprendimų. {/if}Sujungtą grupę galima išskirti skiltyje „Sujungti objektai“.
	</p>
{/if}
