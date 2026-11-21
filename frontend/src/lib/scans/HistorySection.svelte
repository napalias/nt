<script lang="ts">
	import type { ScrapeRun } from '$lib/api/scrapes';
	import { Badge, Button, Card, EmptyState, Select, cx, formatNumber, formatRelativeDate } from '$lib/ui';
	import type { SelectOption } from '$lib/ui';
	import RunDetail from './RunDetail.svelte';
	import { propertyTypeLabel, runStatus } from './labels';
	import { formatDateTime, formatDuration } from './time';

	interface Props {
		runs: ScrapeRun[];
		/** Source choices for the filter (every registry source). */
		sources: SelectOption[];
		/** The chosen source ('' = all). */
		spider: string;
		/** The run whose detail is open, or null. */
		openRun: number | null;
		now: Date;
		/** True when the server may have more rows than shown. */
		canLoadMore: boolean;
		loadingMore: boolean;
		labelOf: (spider: string) => string;
		runHref: (runId: number) => string;
		onfilter: (spider: string) => void;
		ontoggle: (runId: number) => void;
		onmore: () => void;
	}

	let {
		runs,
		sources,
		spider,
		openRun,
		now,
		canLoadMore,
		loadingMore,
		labelOf,
		runHref,
		onfilter,
		ontoggle,
		onmore
	}: Props = $props();

	// The table needs about 1000 px; below that (a tablet at 820 px) the stacked layout holds, as in
	// the health table above it.
	const COLUMNS ='lg:grid lg:grid-cols-[8.5rem_minmax(0,1fr)_7.5rem_4rem_4rem_5.5rem_4rem_5.5rem] lg:gap-x-3';

	/** "Bandymas 2, kartoja Nr. 14" and the property type: the small line under the source. */
	function meta(run: ScrapeRun): string {
		const parts: string[] = [];
		if (run.property_type) parts.push(propertyTypeLabel(run.property_type));
		if (run.retry_of) parts.push(`kartoja Nr. ${run.retry_of}`);
		else if (run.attempt && run.attempt > 1) parts.push(`${run.attempt}-as bandymas`);
		return parts.join(' · ');
	}
</script>

<section id="istorija" aria-labelledby="history-title" class="scroll-mt-20">
	<div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
		<h2 id="history-title" class="text-lg font-semibold text-ink">Nuskaitymų istorija</h2>
		<Select
			aria-label="Šaltinis"
			class="w-full sm:w-64"
			placeholder="Visi šaltiniai"
			options={sources}
			value={spider}
			onchange={(e: Event) => onfilter((e.currentTarget as HTMLSelectElement).value)}
		/>
	</div>

	<Card padding="none" class="mt-3">
		{#if runs.length === 0}
			<EmptyState
				title="Nuskaitymų dar nėra"
				description={spider
					? `Šaltinis „${labelOf(spider)}“ dar nebuvo nuskaitytas.`
					: 'Pirmas nuskaitymas atsiras čia, kai tik jis bus paleistas.'}
			/>
		{:else}
			<div
				class={cx(COLUMNS, 'hidden items-end border-b border-line px-5 py-2 text-xs font-medium text-ink-subtle')}
				aria-hidden="true"
			>
				<span>Pradėta</span>
				<span>Šaltinis</span>
				<span>Būsena</span>
				<span class="text-right">Rasta</span>
				<span class="text-right">Nauji</span>
				<span class="text-right">Atnaujinti</span>
				<span class="text-right">Atmesti</span>
				<span class="text-right">Trukmė</span>
			</div>

			<ul class="divide-y divide-line">
				{#each runs as run (run.id)}
					{@const status = runStatus(run.status)}
					{@const open = openRun === run.id}
					{@const note = meta(run)}
					<li class={cx(open && 'bg-gray-50')}>
						<button
							type="button"
							aria-expanded={open}
							onclick={() => ontoggle(run.id)}
							class={cx(
								COLUMNS,
								'w-full items-start px-4 py-3 text-left transition-colors duration-150 hover:bg-gray-50 sm:px-5'
							)}
						>
							<!-- Phone and tablet: three short lines. -->
							<span class="flex flex-col gap-1 lg:contents">
								<span class="flex items-center justify-between gap-3 lg:contents">
									<span class="min-w-0 lg:order-2">
										<span class="block truncate text-sm font-medium text-ink">{labelOf(run.spider)}</span>
										{#if note}
											<span class="block truncate text-xs text-ink-subtle">{note}</span>
										{/if}
									</span>
									<span class="lg:order-3"><Badge tone={status.tone}>{status.label}</Badge></span>
								</span>
								<span
									class="text-xs text-ink-muted lg:order-1 lg:pt-0.5 lg:text-sm"
									title={formatDateTime(run.started_at)}
								>
									{formatDateTime(run.started_at)}
									<span class="lg:hidden">· {formatRelativeDate(run.started_at, now)} · {formatDuration(run.started_at, run.finished_at, now)}</span>
								</span>
							</span>

							<span class="mt-1 flex gap-x-4 text-sm text-ink-muted tabular-nums lg:contents">
								<span class="lg:order-4 lg:pt-0.5 lg:text-right lg:text-ink">
									<span class="mr-1 text-xs text-ink-subtle lg:hidden">Rasta</span>{formatNumber(run.items_found)}
								</span>
								<span
									class={cx(
										'lg:order-5 lg:pt-0.5 lg:text-right',
										run.items_new > 0 ? 'font-medium text-status-success' : 'lg:text-ink-subtle'
									)}
								>
									<span class="mr-1 text-xs font-normal text-ink-subtle lg:hidden">Nauji</span>{formatNumber(run.items_new)}
								</span>
								<span class="hidden lg:order-6 lg:block lg:pt-0.5 lg:text-right lg:text-ink">
									{formatNumber(run.items_updated)}
								</span>
								<span
									class={cx(
										'lg:order-7 lg:pt-0.5 lg:text-right',
										run.items_dropped > 0 ? 'text-status-warning' : 'lg:text-ink-subtle'
									)}
								>
									<span class="mr-1 text-xs text-ink-subtle lg:hidden">Atmesta</span>{formatNumber(run.items_dropped)}
								</span>
								<span class="hidden lg:order-8 lg:block lg:pt-0.5 lg:text-right lg:text-ink-muted">
									{formatDuration(run.started_at, run.finished_at, now)}
								</span>
							</span>
						</button>

						{#if open}
							<div class="border-t border-line">
								<RunDetail {run} {now} {runHref} />
							</div>
						{/if}
					</li>
				{/each}
			</ul>

			{#if canLoadMore}
				<div class="flex justify-center border-t border-line p-3">
					<Button variant="quiet" loading={loadingMore} onclick={onmore}>Rodyti daugiau</Button>
				</div>
			{/if}
		{/if}
	</Card>
</section>
