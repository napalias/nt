<script lang="ts">
	/* "Dabar": the scans running now and what waits in the queues. */
	import type { QueuedTask, RunningScan } from '$lib/api/activity';
	import { Badge, Card, formatNumber } from '$lib/ui';
	import { TRIGGER, propertyTypeLabel } from '$lib/scans/labels';
	import { formatClock, formatDuration } from '$lib/scans/time';
	import { queuedWhen, taskLabel } from './labels';

	interface Props {
		running: RunningScan[];
		queued: QueuedTask[];
		queueKnown: boolean;
		now: Date;
		runHref: (spider: string, runId: number) => string;
	}

	let { running, queued, queueKnown, now, runHref }: Props = $props();
</script>

<section aria-labelledby="now-title" class="flex flex-col gap-3">
	<h2 id="now-title" class="text-lg font-semibold text-ink">Dabar</h2>
	<Card padding="none">
		{#if running.length === 0 && queued.length === 0}
			<p class="p-4 text-sm text-ink-muted sm:p-5">
				Šiuo metu niekas nenuskaitoma{queueKnown ? ' ir eilėje nieko nėra' : ''}.
			</p>
		{:else}
			<ul class="divide-y divide-line">
				{#each running as run (run.id)}
					<li class="flex flex-col gap-1 p-4 sm:p-5">
						<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
							<a
								href={runHref(run.spider, run.id)}
								class="font-medium text-ink underline-offset-2 hover:underline">{run.label}</a
							>
							<Badge tone="new">Vykdoma</Badge>
							{#if run.in_browser}
								<Badge>Naršyklėje</Badge>
							{/if}
						</div>
						<p class="text-sm text-ink-muted">
							{[
								run.property_type ? propertyTypeLabel(run.property_type) : '',
								TRIGGER[run.trigger] ?? run.trigger,
								run.attempt > 1 ? `bandymas ${run.attempt}` : ''
							]
								.filter(Boolean)
								.join(' · ')}
							· nuo {formatClock(run.started_at, now)} ({formatDuration(run.started_at, null, now)})
						</p>
						<p class="text-sm text-ink tabular-nums">
							{formatNumber(run.pages_crawled)} psl. · rasta {formatNumber(run.items_found)} · nauji
							{formatNumber(run.items_new)} · atnaujinti {formatNumber(run.items_updated)}
						</p>
					</li>
				{/each}
				{#each queued as task, i (i)}
					<li class="flex flex-wrap items-center gap-x-3 gap-y-1 p-4 sm:p-5">
						<span class="font-medium text-ink">{taskLabel(task)}</span>
						<span class="text-sm text-ink-muted">{queuedWhen(task, now)}</span>
					</li>
				{/each}
			</ul>
		{/if}
		{#if !queueKnown}
			<p class="border-t border-line px-4 py-3 text-xs text-ink-subtle sm:px-5">
				Eilės perskaityti nepavyko: nuskaitymų darbuotojai neatsako.
			</p>
		{/if}
	</Card>
</section>
