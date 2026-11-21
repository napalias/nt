<script lang="ts">
	import { getAttentionItems, type AttentionItem } from '$lib/api/scrapes';
	import { Badge, Card, ErrorNotice, Icon, Skeleton, cx, formatRelativeDate } from '$lib/ui';
	import { Loader } from './loader.svelte';
	import { formatDateTime } from './time';

	interface Props {
		now: Date;
		/** Bump to reload (an item was just closed). */
		reloadKey: number;
	}

	let { now, reloadKey }: Props = $props();

	/** The newest this many are shown; the list is read-only and nothing in it is ever deleted. */
	const SHOWN = 20;

	let open = $state(false);

	const closed = new Loader<AttentionItem[]>(async () => {
		const [resolved, dismissed] = await Promise.all([
			getAttentionItems('resolved'),
			getAttentionItems('dismissed')
		]);
		const when = (i: AttentionItem) => new Date(i.resolved_at ?? i.last_seen_at).getTime();
		return [...resolved, ...dismissed].sort((a, b) => when(b) - when(a)).slice(0, SHOWN);
	});

	let loadedOnce = false;
	$effect(() => {
		void reloadKey;
		if (!open) return;
		// First open shows a skeleton; later reloads keep the rows on screen.
		closed.load(loadedOnce);
		loadedOnce = true;
	});
</script>

<section aria-labelledby="closed-title">
	<h2 id="closed-title" class="text-lg font-semibold text-ink">
		<button
			type="button"
			aria-expanded={open}
			onclick={() => (open = !open)}
			class="inline-flex items-center gap-1.5 rounded-control hover:text-brand-700"
		>
			<Icon name="chevron-right" class={cx('transition-transform duration-150', open && 'rotate-90')} />
			Sutvarkyta ir atmesta
		</button>
	</h2>

	{#if open}
		<Card padding="none" class="mt-3">
			{#if closed.error !== undefined}
				<div class="p-4">
					<ErrorNotice
						title="Nepavyko užkrauti istorijos"
						error={closed.error}
						onretry={() => closed.load()}
					/>
				</div>
			{:else if closed.loading || !closed.data}
				<div class="flex flex-col gap-3 p-4 sm:p-5"><Skeleton /><Skeleton width="70%" /></div>
			{:else if closed.data.length === 0}
				<p class="p-4 text-sm text-ink-muted sm:p-5">Dar nieko nesutvarkyta ir neatmesta.</p>
			{:else}
				<ul class="divide-y divide-line">
					{#each closed.data as item (item.id)}
						<li class="flex flex-col gap-1 px-4 py-3 sm:px-5">
							<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
								<span class="text-sm font-medium text-ink">{item.source_label}</span>
								<span class="text-sm text-ink-muted">{item.kind_label}</span>
								<Badge tone={item.status === 'resolved' ? 'success' : 'neutral'}>
									{item.status_label}
								</Badge>
							</div>
							<p class="flex flex-wrap gap-x-4 text-sm text-ink-muted">
								<span title={formatDateTime(item.resolved_at)}>
									{item.resolved_at ? formatRelativeDate(item.resolved_at, now) : '—'}
								</span>
								{#if item.resume_requested_at}
									<span>Paleistas naujas nuskaitymas</span>
								{/if}
								{#if item.resolution_note}<span>{item.resolution_note}</span>{/if}
							</p>
						</li>
					{/each}
				</ul>
				<p class="border-t border-line px-4 py-2 text-xs text-ink-subtle sm:px-5">
					Rodoma ne daugiau kaip {SHOWN} naujausių. Nieko netrinama.
				</p>
			{/if}
		</Card>
	{/if}
</section>
