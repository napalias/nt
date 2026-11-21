<script lang="ts">
	/**
	 * "Pakeitimų istorija": what scans found the seller changed besides the price (price steps
	 * have their own table on the page). Newest first, as the API sends it. With no change it
	 * is one quiet line, so the owner can tell "nothing changed" from "this feature is missing".
	 */
	import type { FeedListingDetail } from '$lib/api/app';
	import { formatDate } from '$lib/ui';
	import { changeFieldLabel, changeValue, isShortChange } from './changes';

	interface Props {
		changes: FeedListingDetail['change_history'];
	}

	let { changes }: Props = $props();
</script>

<section aria-labelledby="changes-title">
	<h2 id="changes-title" class="text-lg font-semibold">Pakeitimų istorija</h2>
	{#if changes.length}
		<ol class="mt-2 max-w-prose text-sm">
			{#each changes as step, i (i)}
				<li class="border-t border-line py-2.5">
					<div class="flex flex-wrap items-baseline justify-between gap-x-4">
						<span class="font-medium text-ink">{changeFieldLabel(step.field)}</span>
						<time class="text-xs tabular-nums text-ink-subtle" datetime={step.changed_at}>
							{formatDate(step.changed_at)}
						</time>
					</div>
					{#if isShortChange(step.old_value, step.new_value)}
						<p class="mt-0.5 tabular-nums">
							<span class="text-ink-muted">{changeValue(step.old_value)}</span>
							<span class="text-ink-subtle" aria-label="pakeista į">→</span>
							<span class="text-ink">{changeValue(step.new_value)}</span>
						</p>
					{:else}
						<dl class="mt-0.5 grid grid-cols-[2.5rem_minmax(0,1fr)] gap-x-3 gap-y-1">
							<dt class="text-ink-subtle">Buvo</dt>
							<dd class="break-words text-ink-muted">{changeValue(step.old_value)}</dd>
							<dt class="text-ink-subtle">Tapo</dt>
							<dd class="break-words text-ink">{changeValue(step.new_value)}</dd>
						</dl>
					{/if}
				</li>
			{/each}
		</ol>
	{:else}
		<p class="mt-2 text-sm text-ink-muted">Nuskaitymai kitų pakeitimų, be kainos, nepastebėjo.</p>
	{/if}
</section>
