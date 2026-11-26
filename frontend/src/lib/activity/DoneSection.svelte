<script lang="ts">
	/* "Atlikta": today's numbers and the latest finished scans, each linked to its detail. */
	import type { RecentRun, TodayCounts } from '$lib/api/activity';
	import { Badge, Card, formatNumber, plural } from '$lib/ui';
	import { propertyTypeLabel, runStatus } from '$lib/scans/labels';
	import { formatClock, formatDuration } from '$lib/scans/time';

	interface Props {
		today: TodayCounts;
		recent: RecentRun[];
		now: Date;
		runHref: (spider: string, runId: number) => string;
	}

	let { today, recent, now, runHref }: Props = $props();

	const stats = $derived([
		{ label: 'Nuskaitymai', value: today.runs },
		{ label: 'Sėkmingi', value: today.ok },
		{ label: 'Nepavyko', value: today.failed },
		{ label: 'Reikėjo jūsų', value: today.needs_human },
		{ label: 'Nauji skelbimai', value: today.new_ads }
	]);
</script>

<section aria-labelledby="done-title" class="flex flex-col gap-3">
	<h2 id="done-title" class="text-lg font-semibold text-ink">Atlikta</h2>
	<Card>
		<p class="text-sm text-ink-muted">Šiandien</p>
		<dl class="mt-2 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-5" aria-label="Šiandien">
			{#each stats as stat (stat.label)}
				<div>
					<dt class="text-xs text-ink-subtle">{stat.label}</dt>
					<dd class="text-xl font-semibold text-ink tabular-nums">{formatNumber(stat.value)}</dd>
				</div>
			{/each}
		</dl>
	</Card>

	<Card padding="none">
		{#if recent.length === 0}
			<p class="p-4 text-sm text-ink-muted sm:p-5">Baigtų nuskaitymų dar nėra.</p>
		{:else}
			<ul class="divide-y divide-line" aria-label="Paskutiniai nuskaitymai">
				{#each recent as run (run.id)}
					{@const status = runStatus(run.status)}
					<li>
						<a
							href={runHref(run.spider, run.id)}
							class="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 hover:bg-canvas sm:px-5"
						>
							<span class="font-medium text-ink">{run.label}</span>
							<Badge tone={status.tone}>{status.label}</Badge>
							{#if run.needs_human}
								<Badge tone="warning">Reikėjo jūsų</Badge>
							{/if}
							<span class="text-sm text-ink-muted">
								{run.property_type ? `${propertyTypeLabel(run.property_type)} · ` : ''}{formatClock(
									run.started_at,
									now
								)} · {formatDuration(run.started_at, run.finished_at, now)}
							</span>
							<span class="ml-auto text-sm text-ink tabular-nums">
								{#if run.items_new > 0}
									{formatNumber(run.items_new)}
									{plural(run.items_new, 'naujas', 'nauji', 'naujų')}
								{:else}
									rasta {formatNumber(run.items_found)}
								{/if}
							</span>
						</a>
					</li>
				{/each}
			</ul>
		{/if}
	</Card>
</section>
