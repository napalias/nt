<script lang="ts">
	import type { AttentionItem } from '$lib/api/scrapes';
	import { Badge, formatRelativeDate } from '$lib/ui';
	import { itemHref } from '$lib/attentionNotify.svelte';
	import AttentionActions from './AttentionActions.svelte';
	import CommandRow from './CommandRow.svelte';
	import { parseSteps, type Block } from './steps';
	import { formatDateTime } from './time';

	interface Props {
		item: AttentionItem;
		now: Date;
		runHref: (spider: string, runId: number) => string;
		/** Called after the item was closed (or turned out to be closed already): reload the lists. */
		onchanged: () => void;
		/** Set on the first item of a source: the "N laukia" link of the source list jumps here. */
		anchor?: boolean;
	}

	let { item, now, runHref, onchanged, anchor = false }: Props = $props();

	// "1. Do this\n2. Then that" renders as a numbered list; a step goes on over the indented
	// lines under it, a shell command in it gets the copy row, an address is a link.
	const steps = $derived(parseSteps(item.what_to_do));
</script>

{#snippet blocks(list: Block[])}
	{#each list as b, i (i)}
		{#if b.kind === 'command'}
			<CommandRow command={b.command} class="my-1.5" />
		{:else}
			<span class="block">
				{#each b.pieces as piece, j (j)}
					{#if piece.kind === 'link'}
						<a
							href={piece.href}
							target="_blank"
							rel="noopener noreferrer"
							class="break-all text-brand-700 underline underline-offset-2 hover:text-brand-800"
							>{piece.text}</a
						>
					{:else}{piece.text}{/if}
				{/each}
			</span>
		{/if}
	{/each}
{/snippet}

<li
	id={anchor ? `attention-${item.spider}` : undefined}
	class="flex scroll-mt-20 flex-col gap-4 p-4 sm:p-5"
>
	<div class="min-w-0">
		<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
			<h3 class="text-base font-medium text-ink">{item.source_label}</h3>
			<Badge tone="error">{item.kind_label}</Badge>
		</div>
		{#if item.message}
			<p class="mt-2 max-w-prose break-words text-sm text-ink-muted">{item.message}</p>
		{/if}

		{#if steps.numbered}
			<ol class="mt-3 max-w-prose list-decimal space-y-2 pl-5 text-sm text-ink" data-testid="steps">
				{#each steps.steps as step, i (i)}
					<li>{@render blocks(step.blocks)}</li>
				{/each}
			</ol>
		{:else if steps.steps.length > 0}
			<div class="mt-3 max-w-prose space-y-1 text-sm text-ink" data-testid="steps">
				{#each steps.steps as step, i (i)}
					<div>{@render blocks(step.blocks)}</div>
				{/each}
			</div>
		{/if}

		{#if item.session_command}
			<CommandRow command={item.session_command} class="mt-3" />
		{/if}
		{#if item.session_url}
			<!-- Opens the source's profile at the blocked page in the live browser (/activity). -->
			<p class="mt-3 text-sm">
				<a
					href={itemHref(item)}
					class="font-medium text-brand-700 underline-offset-2 hover:underline"
					data-testid="solve-link"
				>
					Atidaryti naršyklėje ir išspręsti
				</a>
			</p>
		{/if}

		<p class="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-muted">
			<span title={formatDateTime(item.created_at)}>
				Atsirado {formatRelativeDate(item.created_at, now)}
			</span>
			<span title={formatDateTime(item.notified_at)}>
				{#if item.notified_at}
					Pranešta {formatRelativeDate(item.notified_at, now)}
				{:else}
					Dar nepranešta
				{/if}
			</span>
			{#if item.scrape_run_id}
				<a
					href={runHref(item.spider, item.scrape_run_id)}
					class="text-brand-700 underline-offset-2 hover:underline"
				>
					Nuskaitymas Nr. {item.scrape_run_id}
				</a>
			{/if}
		</p>
	</div>

	<AttentionActions id={item.id} label={item.source_label} {onchanged} />
</li>
