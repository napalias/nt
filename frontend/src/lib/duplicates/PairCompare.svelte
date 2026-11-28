<script lang="ts">
	import type { DedupPair } from '$lib/api/dedup';
	import ListingPanel from './ListingPanel.svelte';
	import { sourceLabel } from './labels';
	import { historyLine, pairReasonLines, sameSourceLabel } from './reasons';

	interface Props {
		pair: DedupPair;
	}

	let { pair }: Props = $props();

	const sameSource = $derived(pair.listing_a.source === pair.listing_b.source);
	const sourceWhy = $derived(sameSourceLabel(pair));
	const earlier = $derived(historyLine(pair.history));
	const why = $derived(pairReasonLines(pair));
</script>

<div class="flex flex-col gap-4">
	<div class="flex max-w-prose flex-col gap-1.5 text-sm text-ink">
		{#if sameSource}
			<p>
				<span class="font-medium">Abu skelbimai iš to paties portalo</span>
				({sourceLabel(pair.listing_a.source)}).
				{#if sourceWhy}{sourceWhy}{/if}
			</p>
		{/if}
		<div class="flex flex-col gap-0.5">
			<p class="font-medium">Kodėl neaišku.</p>
			{#if why.fallback}
				<p>{why.fallback}</p>
			{:else}
				{#if why.agree}
					<p><span class="text-ink-muted">Sutampa:</span> {why.agree}</p>
				{/if}
				{#if why.differ}
					<p><span class="text-ink-muted">Skiriasi arba nežinoma:</span> {why.differ}</p>
				{/if}
			{/if}
		</div>
		{#if earlier}<p class="text-ink-muted">{earlier}</p>{/if}
	</div>
	<div class="grid gap-4 lg:grid-cols-2">
		<ListingPanel listing={pair.listing_a} other={pair.listing_b} side="A" />
		<ListingPanel listing={pair.listing_b} other={pair.listing_a} side="B" />
	</div>
</div>
