<script lang="ts">
	/** "Kainos istorija": the recorded price steps of an ad, newest first as the API sends them. */
	import type { FeedListingDetail } from '$lib/api/app';
	import { formatDate, formatNumber, formatPrice } from '$lib/ui';

	interface Props {
		steps: FeedListingDetail['price_history'];
	}

	let { steps }: Props = $props();

	/** Change of a price step in percent, signed. */
	function change(oldPrice: number | null, newPrice: number | null): string {
		if (oldPrice === null || newPrice === null || oldPrice === 0) return '';
		const p = ((newPrice - oldPrice) / oldPrice) * 100;
		return `${p < 0 ? '−' : '+'}${formatNumber(Math.abs(Math.round(p * 10) / 10))} %`;
	}
</script>

<section aria-labelledby="history-title">
	<h2 id="history-title" class="text-lg font-semibold">Kainos istorija</h2>
	{#if steps.length}
		<table class="mt-2 w-full max-w-prose text-sm tabular-nums">
			<thead class="text-left text-xs text-ink-subtle">
				<tr>
					<th class="py-1 pr-4 font-medium">Data</th>
					<th class="py-1 pr-4 font-medium">Buvo</th>
					<th class="py-1 pr-4 font-medium">Tapo</th>
					<th class="py-1 text-right font-medium">Pokytis</th>
				</tr>
			</thead>
			<tbody>
				{#each steps as step, i (i)}
					<tr class="border-t border-line">
						<td class="py-2 pr-4">{formatDate(step.changed_at)}</td>
						<td class="py-2 pr-4 text-ink-muted">{step.old_price !== null ? formatPrice(step.old_price) : '—'}</td>
						<td class="py-2 pr-4">{step.new_price !== null ? formatPrice(step.new_price) : '—'}</td>
						<td class="py-2 text-right text-ink-muted">{change(step.old_price, step.new_price)}</td>
					</tr>
				{/each}
			</tbody>
		</table>
	{:else}
		<p class="mt-2 text-sm text-ink-muted">Kaina nesikeitė nuo tada, kai skelbimas rastas.</p>
	{/if}
</section>
