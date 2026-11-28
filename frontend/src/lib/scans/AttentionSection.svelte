<script lang="ts">
	import type { AttentionItem, AttentionProblem } from '$lib/api/scrapes';
	import { Badge, Card, formatRelativeDate } from '$lib/ui';
	import AttentionItemRow from './AttentionItemRow.svelte';
	import { blockKindLabel, problemLabel } from './labels';
	import { formatDateTime } from './time';

	interface Props {
		/** Open queue items: the owner can act on these. */
		items: AttentionItem[];
		/** Scan problems whose source has no open item: information only, no actions. */
		problems: AttentionProblem[];
		/** The page's clock, so relative times stay current. */
		now: Date;
		/** Where "show this run" goes for a source and run id. */
		runHref: (spider: string, runId: number) => string;
		/** An item was closed: reload the lists. */
		onchanged: () => void;
	}

	let { items, problems, now, runHref, onchanged }: Props = $props();
</script>

<Card padding="none" class="mt-3">
	<ul class="divide-y divide-line">
		{#each items as item, i (item.id)}
			<AttentionItemRow
				{item}
				{now}
				{runHref}
				{onchanged}
				anchor={items.findIndex((other) => other.spider === item.spider) === i}
			/>
		{/each}

		{#each problems as problem (problem.spider)}
			<li class="p-4 sm:p-5">
				<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
					<h3 class="text-base font-medium text-ink">{problem.label}</h3>
					<Badge tone={problem.severity === 'error' ? 'error' : 'warning'}>
						{problemLabel(problem.problem)}
					</Badge>
					{#if problem.run.block_kind}
						<span class="text-sm text-ink-subtle">{blockKindLabel(problem.run.block_kind)}</span>
					{/if}
				</div>
				<p class="mt-2 max-w-prose text-sm text-ink">{problem.what_to_do}</p>
				<p class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-muted">
					<span title={formatDateTime(problem.run.started_at)}>
						Nuskaityta {formatRelativeDate(problem.run.started_at, now)}
					</span>
					<span title={formatDateTime(problem.notified_at)}>
						{#if problem.notified_at}
							Pranešta {formatRelativeDate(problem.notified_at, now)}
						{:else}
							Dar nepranešta
						{/if}
					</span>
					<a
						href={runHref(problem.spider, problem.run.id)}
						class="text-brand-700 underline-offset-2 hover:underline"
					>
						Nuskaitymas Nr. {problem.run.id}
					</a>
				</p>
			</li>
		{/each}
	</ul>
</Card>
