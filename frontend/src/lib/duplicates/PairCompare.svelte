<script lang="ts">
	import type { DedupPair } from '$lib/api/dedup';
	import ListingPanel from './ListingPanel.svelte';
	import { sourceLabel } from './labels';
	import { historyLine, pairWhyLine, sameSourceLabel } from './reasons';

	interface Props {
		pair: DedupPair;
	}

	let { pair }: Props = $props();

	const sameSource = $derived(pair.listing_a.source === pair.listing_b.source);
	const sourceWhy = $derived(sameSourceLabel(pair.signals));
	const earlier = $derived(historyLine(pair.history));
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
		<p>
			<span class="font-medium">Kodėl neaišku.</span>
			{pairWhyLine(pair)}
		</p>
		{#if earlier}<p class="text-ink-muted">{earlier}</p>{/if}
	</div>
	<div class="grid gap-4 lg:grid-cols-2">
		<ListingPanel listing={pair.listing_a} other={pair.listing_b} side="A" />
		<ListingPanel listing={pair.listing_b} other={pair.listing_a} side="B" />
	</div>
</div>
