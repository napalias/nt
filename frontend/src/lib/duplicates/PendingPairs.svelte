<script lang="ts">
	import { onMount } from 'svelte';
	import { getDedupPairs, sendVerdict, type DedupPair, type DedupVerdict } from '$lib/api/dedup';
	import { errorMessage } from '$lib/api/http';
	import { ActionBar, Button, EmptyState, ErrorNotice, Skeleton, plural, toast } from '$lib/ui';
	import PairCompare from './PairCompare.svelte';
	import { decisionLabel } from './reasons';

	/** How many waiting pairs one load fetches. */
	const QUEUE_LIMIT = 50;
	/**
	 * How long a verdict waits before it is sent. The API can replace a manual verdict but
	 * cannot put a pair back to "unsure", so "Atšaukti" works by not sending it yet. Leaving
	 * the page or closing the tab sends every waiting verdict at once.
	 */
	const UNDO_WINDOW_MS = 6000;

	interface Waiting {
		pair: DedupPair;
		decision: DedupVerdict;
		timer: ReturnType<typeof setTimeout>;
		toastId: number;
	}

	let queue = $state<DedupPair[]>([]);
	let loading = $state(true);
	let loadError = $state<unknown>(undefined);
	const waiting = new Set<Waiting>();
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

	onMount(() => {
		void load();
		return flush;
	});

	function decide(decision: DedupVerdict) {
		const pair = queue[0];
		if (!pair) return;
		queue = queue.slice(1);
		const entry: Waiting = {
			pair,
			decision,
			timer: setTimeout(() => void commit(entry), UNDO_WINDOW_MS),
			toastId: 0
		};
		entry.toastId = toast.show(`Pažymėta: ${decisionLabel(decision).toLowerCase()}`, {
			actionLabel: 'Atšaukti',
			duration: UNDO_WINDOW_MS,
			onaction: () => undo(entry)
		});
		waiting.add(entry);
	}

	function undo(entry: Waiting) {
		if (!waiting.delete(entry)) return;
		clearTimeout(entry.timer);
		queue = [entry.pair, ...queue];
		toast.show('Sprendimas atšauktas, pora vėl laukia.', { duration: 3000 });
	}

	/** Send one waiting verdict. A failure puts the pair back in front with the reason. */
	async function commit(entry: Waiting, keepalive = false) {
		if (!waiting.delete(entry)) return;
		clearTimeout(entry.timer);
		try {
			await sendVerdict(entry.pair.listing_a.id, entry.pair.listing_b.id, entry.decision, { keepalive });
		} catch (e) {
			queue = [entry.pair, ...queue];
			toast.error(`Sprendimas neišsaugotas: ${errorMessage(e)}`);
		}
	}

	/** Leaving the page: send what is still waiting now, and take down the toasts offering undo. */
	function flush() {
		for (const entry of [...waiting]) {
			toast.dismiss(entry.toastId);
			void commit(entry, true);
		}
	}

	/** Move this pair to the end of the line; nothing is recorded. */
	function skip() {
		if (queue.length > 1) queue = [...queue.slice(1), queue[0]];
	}

	const position = $derived(queue.length ? `1 iš ${queue.length}${queue.length >= QUEUE_LIMIT ? '+' : ''}` : '');
</script>

<svelte:window onpagehide={flush} />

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
			Nieko netrinama: sprendimas tik sugrupuoja arba išskiria skelbimus.
			{#if queue.length > 1}Dar {queue.length - 1} {plural(queue.length - 1, 'pora', 'poros', 'porų')}.{/if}
		</p>
		<div class="grid w-full grid-cols-2 gap-2 sm:w-auto">
			<Button class="sm:w-48" onclick={() => decide('different')}>Skirtingi objektai</Button>
			<Button class="sm:w-48" onclick={() => decide('same')}>Tas pats objektas</Button>
		</div>
	</ActionBar>
{/if}
