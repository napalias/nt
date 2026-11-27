<script lang="ts">
	/**
	 * Two quiet facts under the price: how long the ad has been up and how often its price was
	 * cut ("Skelbiama 12 d.", "Kaina mažinta 2 kartus, −7,4 %"). Renders nothing when there is
	 * nothing to say (a fresh ad, a price that never fell).
	 */
	import { formatNumber, plural } from '$lib/ui';
	import { marketAge } from '../labels';

	interface Props {
		daysOnMarket: number;
		priceDropCount: number;
		/** Per cent below the first recorded price; null when the price is not lower. */
		priceDropTotalPct: number | null;
	}

	let { daysOnMarket, priceDropCount, priceDropTotalPct }: Props = $props();

	const lines = $derived.by(() => {
		const out: string[] = [];
		// One wording with the card, triage, compare and print (marketAge). A fresh ad says nothing.
		if (daysOnMarket > 0) {
			out.push(marketAge({ days_on_market: daysOnMarket, first_seen_at: '' }).text);
		}
		if (priceDropCount > 0) {
			const times = plural(priceDropCount, 'kartą', 'kartus', 'kartų');
			const total = priceDropTotalPct ? `, −${formatNumber(priceDropTotalPct)}\u00a0%` : '';
			out.push(`Kaina mažinta ${priceDropCount} ${times}${total}`);
		}
		return out;
	});
</script>

{#if lines.length}
	<div class="flex flex-col text-sm tabular-nums text-ink-muted">
		{#each lines as line (line)}<p>{line}</p>{/each}
	</div>
{/if}
