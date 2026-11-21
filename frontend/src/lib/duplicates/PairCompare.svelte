<script lang="ts">
	import { getListing, type FeedListingDetail } from '$lib/api/app';
	import type { DedupPair } from '$lib/api/dedup';
	import ListingPanel from './ListingPanel.svelte';
	import { hesitationLine } from './reasons';

	interface Props {
		pair: DedupPair;
	}

	let { pair }: Props = $props();

	// Photos and the year are not in the pair payload: fetch both ads' details together. A
	// failure only costs the photos; the verdict buttons stay usable.
	let details = $state<{ a: FeedListingDetail | null; b: FeedListingDetail | null }>({ a: null, b: null });
	let loading = $state(true);
	let failed = $state(false);

	$effect(() => {
		const ids = [pair.listing_a.id, pair.listing_b.id];
		const controller = new AbortController();
		loading = true;
		failed = false;
		details = { a: null, b: null };
		Promise.allSettled(ids.map((id) => getListing(id, { signal: controller.signal }))).then(([a, b]) => {
			if (controller.signal.aborted) return;
			details = {
				a: a.status === 'fulfilled' ? a.value : null,
				b: b.status === 'fulfilled' ? b.value : null
			};
			failed = a.status === 'rejected' || b.status === 'rejected';
			loading = false;
		});
		return () => controller.abort();
	});
</script>

<div class="flex flex-col gap-4">
	<p class="max-w-prose text-sm text-ink">
		<span class="font-medium">Kodėl neaišku.</span>
		{hesitationLine(pair.signals)}
	</p>
	<div class="grid gap-4 lg:grid-cols-2">
		<ListingPanel
			listing={pair.listing_a}
			other={pair.listing_b}
			detail={details.a}
			otherDetail={details.b}
			{loading}
			{failed}
			side="A"
		/>
		<ListingPanel
			listing={pair.listing_b}
			other={pair.listing_a}
			detail={details.b}
			otherDetail={details.a}
			{loading}
			{failed}
			side="B"
		/>
	</div>
</div>
