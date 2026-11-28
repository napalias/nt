<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import {
		getRunNewListings,
		getScrapeRun,
		type DroppedItem,
		type RunNewListing,
		type ScrapeRun,
		type ScrapeRunDetail
	} from '$lib/api/scrapes';
	import { ErrorNotice, Skeleton, formatPrice } from '$lib/ui';
	import { Loader } from './loader.svelte';
	import { blockKindLabel, dropReasonLabel, propertyTypeLabel, TRIGGER } from './labels';
	import { formatDateTime, formatDuration } from './time';

	interface Props {
		run: ScrapeRun;
		now: Date;
		/** Link to another run of the same list (a retry points at the run it repeats). */
		runHref: (runId: number) => string;
	}

	let { run, now, runHref }: Props = $props();

	// The list row has every number; the detail call only adds the log tail, and the new ads
	// are their own call. Each fails on its own and offers its own retry.
	// The parent keys this component by run id, so the id never changes under it.
	const runId = untrack(() => run.id);
	const detail = new Loader<ScrapeRunDetail>(() => getScrapeRun(runId));
	const fresh = new Loader<RunNewListing[]>(() => getRunNewListings(runId));

	onMount(() => {
		detail.load();
		if (run.items_new > 0) fresh.load();
	});

	const reasons = $derived(Object.entries(run.drop_reasons).sort((a, b) => b[1] - a[1]));
	const args = $derived(Object.entries(run.args));

	// The dropped ads come with the detail call (the list leaves them out). Grouped by reason,
	// the biggest group first, in the order the scan met them within a group.
	const droppedGroups = $derived.by(() => {
		const groups = new Map<string, DroppedItem[]>();
		for (const item of detail.data?.dropped_items ?? []) {
			// Grouped by the Lithuanian label, which is what the owner reads.
			const label = dropReasonLabel(item.reason);
			const list = groups.get(label);
			if (list) list.push(item);
			else groups.set(label, [item]);
		}
		return [...groups.entries()].sort((a, b) => b[1].length - a[1].length);
	});
	const droppedShown = $derived(detail.data?.dropped_items.length ?? 0);
	const droppedCut = $derived(detail.data?.dropped_items_cut ?? 0);

	const facts = $derived<[string, string][]>([
		['Paleista', TRIGGER[run.trigger] ?? run.trigger],
		['Pradėta', formatDateTime(run.started_at)],
		['Trukmė', formatDuration(run.started_at, run.finished_at, now)],
		['Puslapiai', String(run.pages_crawled)],
		['Matytos nuorodos', String(run.links_seen)],
		['Išsaugota', String(run.items_saved)],
		['Nepakitę', String(run.items_unchanged)],
		...(run.walk_stats.cut
			? ([['Sąrašas', 'sustojo ties puslapių riba']] as [string, string][])
			: []),
		...(run.finish_reason ? ([['Pabaiga', run.finish_reason]] as [string, string][]) : []),
		...(run.property_type
			? ([['Turto tipas', propertyTypeLabel(run.property_type)]] as [string, string][])
			: []),
		...(run.attempt && run.attempt > 1
			? ([['Bandymas', String(run.attempt)]] as [string, string][])
			: [])
	]);
</script>

<div class="flex flex-col gap-5 px-4 py-4 sm:px-5">
	{#if run.retry_of}
		<p class="text-sm text-ink-muted">
			Kartoja nuskaitymą
			<a href={runHref(run.retry_of)} class="text-brand-700 underline-offset-2 hover:underline">
				Nr. {run.retry_of}
			</a>.
		</p>
	{/if}

	<dl class="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3 lg:grid-cols-4">
		{#each facts as [name, value] (name)}
			<div>
				<dt class="text-xs text-ink-subtle">{name}</dt>
				<dd class="text-sm text-ink tabular-nums">{value}</dd>
			</div>
		{/each}
	</dl>

	{#if run.start_url}
		<div class="min-w-0 text-sm">
			<p class="text-xs text-ink-subtle">Nuskaityta</p>
			<a
				href={run.start_url}
				target="_blank"
				rel="noopener"
				class="break-all text-brand-700 underline-offset-2 hover:underline"
			>
				{run.start_url}
			</a>
			{#if args.length}
				<div class="mt-1.5 flex flex-wrap gap-1.5">
					{#each args as [key, value] (key)}
						<span class="break-all rounded bg-surface px-1.5 py-0.5 font-mono text-xs text-ink-muted ring-1 ring-inset ring-line">
							{key}={value}
						</span>
					{/each}
				</div>
			{/if}
		</div>
	{/if}

	{#if run.status === 'blocked' || run.block_kind || run.needs_human}
		<p class="text-sm text-status-error">
			Portalas atmetė užklausas{run.block_kind ? ` (${blockKindLabel(run.block_kind)})` : ''}.
			{#if run.needs_human}Reikia žmogaus.{/if}
		</p>
	{/if}

	<!-- The counts alone, for runs without the list of ads (older runs, or while it loads). -->
	{#if reasons.length && droppedGroups.length === 0}
		<div>
			<p class="text-xs text-ink-subtle">Kodėl nepriimta</p>
			<ul class="mt-1 text-sm text-ink">
				{#each reasons as [reason, count] (reason)}
					<li class="break-words">
						<span class="font-medium tabular-nums">{count}×</span>
						{dropReasonLabel(reason)}
					</li>
				{/each}
			</ul>
		</div>
	{/if}

	{#if droppedGroups.length > 0}
		<div>
			<p class="text-xs text-ink-subtle">Nepriimti skelbimai</p>
			<div class="mt-1 divide-y divide-line text-sm">
				{#each droppedGroups as [reason, ads] (reason)}
					<details class="pb-2" open={droppedGroups.length === 1}>
						<summary class="cursor-pointer break-words py-2.5 text-ink hover:text-ink-muted">
							<span class="font-medium tabular-nums">{ads.length}×</span>
							{reason}
						</summary>
						<ul class="mt-1 flex flex-col gap-1.5 pl-4">
							{#each ads as ad (ad.url)}
								<li class="min-w-0">
									<a
										href={ad.url}
										target="_blank"
										rel="noopener"
										class="break-words text-brand-700 underline-offset-2 hover:underline"
									>
										{ad.title || ad.url}
									</a>
								</li>
							{/each}
						</ul>
					</details>
				{/each}
			</div>
			{#if droppedCut > 0}
				<p class="mt-1 text-xs text-ink-subtle">
					Rodoma {droppedShown} iš {droppedShown + droppedCut} nepriimtų skelbimų; likusieji tik
					suskaičiuoti.
				</p>
			{/if}
		</div>
	{/if}

	{#if run.errors > 0}
		<p class="text-sm text-status-error">
			Klaidų žurnale: <span class="tabular-nums">{run.errors}</span>
		</p>
	{/if}

	{#if run.notified_at}
		<p class="text-sm text-ink-muted">Laiškas išsiųstas {formatDateTime(run.notified_at)}.</p>
	{/if}

	<div>
		<p class="text-xs text-ink-subtle">Nauji skelbimai</p>
		{#if run.items_new === 0}
			<p class="mt-1 text-sm text-ink-muted">Šis nuskaitymas naujų skelbimų neatnešė.</p>
		{:else if fresh.error !== undefined}
			<ErrorNotice
				class="mt-2"
				title="Nepavyko užkrauti naujų skelbimų"
				error={fresh.error}
				onretry={() => fresh.load()}
			/>
		{:else if fresh.loading || fresh.data === undefined}
			<div class="mt-2"><Skeleton lines={3} /></div>
		{:else if fresh.data.length === 0}
			<p class="mt-1 text-sm text-ink-muted">Sąrašas tuščias (skelbimai galėjo būti pašalinti).</p>
		{:else}
			<ul class="mt-1 divide-y divide-line text-sm">
				{#each fresh.data as l (l.id)}
					<li class="flex items-baseline justify-between gap-4 py-2">
						<a
							href={l.source_url}
							target="_blank"
							rel="noopener"
							class="min-w-0 break-words text-brand-700 underline-offset-2 hover:underline"
						>
							{l.title}
						</a>
						<span class="whitespace-nowrap text-ink-muted tabular-nums">{formatPrice(l.price)}</span>
					</li>
				{/each}
			</ul>
			{#if run.items_new > fresh.data.length}
				<p class="mt-1 text-xs text-ink-subtle">
					Rodoma {fresh.data.length} iš {run.items_new}.
				</p>
			{/if}
		{/if}
	</div>

	<div>
		{#if detail.error !== undefined}
			<ErrorNotice
				title={run.items_dropped > 0
					? 'Nepavyko užkrauti žurnalo ir nepriimtų skelbimų'
					: 'Nepavyko užkrauti žurnalo'}
				error={detail.error}
				onretry={() => detail.load()}
			/>
		{:else if detail.loading}
			<Skeleton width="10rem" />
		{:else if detail.data?.log_tail}
			<details>
				<summary class="cursor-pointer text-sm text-ink-muted hover:text-ink">Žurnalo pabaiga</summary>
				<pre class="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-control bg-surface p-3 font-mono text-xs text-ink-muted ring-1 ring-inset ring-line">{detail.data.log_tail}</pre>
			</details>
		{:else}
			<p class="text-sm text-ink-subtle">Žurnalo šiam nuskaitymui nėra.</p>
		{/if}
	</div>
</div>
