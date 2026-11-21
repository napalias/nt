<script lang="ts">
	import { onMount } from 'svelte';
	import { getDedupPairs, sendVerdict, type DedupPair, type DedupVerdict } from '$lib/api/dedup';
	import { errorMessage } from '$lib/api/http';
	import { ActionBar, Button, EmptyState, ErrorNotice, Skeleton, plural, toast } from '$lib/ui';
	import { CONFLICT_TEXT, isConflict, undoReport } from './outcome';
	import PairCompare from './PairCompare.svelte';
	import { decisionLabel } from './reasons';

	/** How many waiting pairs one load fetches. */
	const QUEUE_LIMIT = 50;

	let queue = $state<DedupPair[]>([]);
	let loading = $state(true);
	let loadError = $state<unknown>(undefined);
	/** The verdict being sent; both answers are off while it runs. */
	let sending = $state<DedupVerdict | null>(null);
	/** Why the server refused the last "same" (409). Stays until the next answer or the next pair. */
	let refusal = $state('');
	/** Pairs whose undo is running, so a double click sends it once. */
	const undoing = new Set<number>();
	const current = $derived(queue[0]);

	async function load() {
		loading = true;
		loadError = undefined;
		try {
			queue = await getDedupPairs({ decision: 'unsure', limit: QUEUE_LIMIT });
		} catch (e) {
			loadError = e;
		} finally {
			loading = false;
		}
	}

	onMount(() => void load());

	/** Send the verdict at once. "Atšaukti" on the toast sends "unsure" for the pair. */
	async function decide(decision: DedupVerdict) {
		const pair = queue[0];
		if (!pair || sending) return;
		sending = decision;
		refusal = '';
		try {
			await sendVerdict(pair.listing_a.id, pair.listing_b.id, decision);
			queue = queue.filter((p) => p.id !== pair.id);
			toast.show(`Pažymėta: ${decisionLabel(decision).toLowerCase()}`, {
				actionLabel: 'Atšaukti',
				onaction: () => void undo(pair)
			});
		} catch (e) {
			// The pair stays in front: nothing was recorded.
			if (isConflict(e)) refusal = CONFLICT_TEXT;
			else toast.error(`Sprendimas neišsaugotas: ${errorMessage(e)}`);
		} finally {
			sending = null;
		}
	}

	/** The pair goes back in front of the owner, and the message says what became of the groups. */
	async function undo(pair: DedupPair) {
		if (undoing.has(pair.id)) return;
		undoing.add(pair.id);
		try {
			const result = await sendVerdict(pair.listing_a.id, pair.listing_b.id, 'unsure');
			queue = [result.pair, ...queue.filter((p) => p.id !== result.pair.id)];
			refusal = '';
			const report = undoReport(result.pair);
			// A message that tells the owner something went differently stays longer.
			toast.show(report.text, { duration: report.groupsRestored ? 5000 : 12000 });
		} catch (e) {
			toast.error(`Atšaukti nepavyko, sprendimas liko galioti: ${errorMessage(e)}`);
		} finally {
			undoing.delete(pair.id);
		}
	}

	/** Move this pair to the end of the line; nothing is recorded. */
	function skip() {
		if (queue.length > 1) {
			queue = [...queue.slice(1), queue[0]];
			refusal = '';
		}
	}

	const position = $derived(queue.length ? `1 iš ${queue.length}${queue.length >= QUEUE_LIMIT ? '+' : ''}` : '');
</script>

<!-- On a tall screen the content is padded down so the bar with the answers sits at the bottom edge. -->
<div class="page-container pb-8 pt-5 lg:min-h-[calc(100dvh-19rem)]">
{#if loadError}
	<ErrorNotice title="Nepavyko užkrauti porų, laukiančių sprendimo" error={loadError} onretry={load} />
{:else if loading}
	<div class="flex flex-col gap-4" aria-busy="true">
		<Skeleton width="60%" />
		<div class="grid gap-4 lg:grid-cols-2">
			<Skeleton variant="block" height="26rem" />
			<Skeleton variant="block" height="26rem" />
		</div>
	</div>
{:else if !current}
	<EmptyState
		title="Nėra porų, laukiančių sprendimo"
		description="Aiškūs sutapimai sujungiami patys, o aiškiai skirtingi lieka atskirai. Čia atsiras tik tos poros, dėl kurių automatinis palyginimas neapsisprendė."
	/>
{:else}
	<section aria-labelledby="pending-title" class="flex flex-col gap-4">
		<div class="flex items-center justify-between gap-3">
			<h2 id="pending-title" class="text-lg font-semibold text-ink">
				Pora <span class="tabular-nums">{position}</span>
			</h2>
			{#if queue.length > 1}
				<Button variant="quiet" size="sm" onclick={skip}>Praleisti</Button>
			{/if}
		</div>
		{#if refusal}
			<p role="alert" class="max-w-prose text-sm text-status-error">{refusal}</p>
		{/if}
		{#key current.id}
			<PairCompare pair={current} />
		{/key}
	</section>
{/if}
</div>

{#if current}
	<!-- The two answers weigh the same: equal buttons, neither is a danger button. -->
	<ActionBar>
		<p class="hidden min-w-0 flex-1 text-sm text-ink-muted sm:block">
			Nieko netrinama: sprendimas tik sugrupuoja arba išskiria skelbimus, ir jį galima atšaukti.
			{#if queue.length > 1}Dar {queue.length - 1} {plural(queue.length - 1, 'pora', 'poros', 'porų')}.{/if}
		</p>
		<div class="grid w-full grid-cols-2 gap-2 sm:w-auto">
			<Button class="sm:w-48" loading={sending === 'different'} disabled={sending !== null} onclick={() => decide('different')}>
				Skirtingi objektai
			</Button>
			<Button class="sm:w-48" loading={sending === 'same'} disabled={sending !== null} onclick={() => decide('same')}>
				Tas pats objektas
			</Button>
		</div>
	</ActionBar>
{/if}
