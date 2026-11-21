<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { AttentionProblem } from '$lib/api/scrapes';
	import { Badge, Card, formatRelativeDate, plural } from '$lib/ui';
	import { blockKindLabel, problemLabel } from './labels';
	import { formatDateTime } from './time';

	interface Props {
		problems: AttentionProblem[];
		/** The page's clock, so relative times stay current. */
		now: Date;
		/** Where "show this run" goes for a source and run id. */
		runHref: (spider: string, runId: number) => string;
		/**
		 * Per-row actions ("Pažymėti sutvarkyta", "Tęsti skenavimą"). Another task builds the
		 * backend for them; until it lands the page passes nothing and no button is drawn.
		 */
		actions?: Snippet<[AttentionProblem]>;
	}

	let { problems, now, runHref, actions }: Props = $props();
</script>

<section aria-labelledby="attention-title">
	<h2 id="attention-title" class="text-lg font-semibold text-ink">
		Reikia dėmesio
		<span class="ml-1 text-base font-normal text-ink-muted tabular-nums">
			{problems.length}
			{plural(problems.length, 'šaltinis', 'šaltiniai', 'šaltinių')}
		</span>
	</h2>

	<Card padding="none" class="mt-3">
		<ul class="divide-y divide-line">
			{#each problems as problem (problem.spider)}
				<li class="flex flex-col gap-3 p-4 sm:p-5 md:flex-row md:items-start md:justify-between md:gap-6">
					<div class="min-w-0 flex-1">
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
					</div>

					<!-- Reserved place for the row's actions (see the `actions` prop). Nothing is drawn
					     while the page passes no snippet. -->
					{#if actions}
						<div class="flex shrink-0 flex-wrap items-center gap-2">
							{@render actions(problem)}
						</div>
					{/if}
				</li>
			{/each}
		</ul>
	</Card>
</section>
