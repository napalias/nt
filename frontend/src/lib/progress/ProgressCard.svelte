<script lang="ts">
	/** One property on the progress board: what the owner needs to act on it, and its controls. */
	import type { FeedListing, Mark } from '$lib/api/app';
	import { Badge, Card, cx, formatPrice } from '$lib/ui';
	import { inactiveReasonLabel, placeLine } from '$lib/listings/labels';
	import StageSelect from './StageSelect.svelte';
	import ViewingFields from './ViewingFields.svelte';
	import { dayDiff, formatDay, formatViewing } from './when';

	interface Props {
		item: FeedListing;
		/** Today in Vilnius, so an overdue reminder reads the same on every card. */
		today: string;
		/** Ring the card for a moment (a click in the strip above brought you here). */
		highlighted?: boolean;
		onsaved: (item: FeedListing, mark: Mark) => void;
	}

	let { item, today, highlighted = false, onsaved }: Props = $props();

	let editing = $state(false);
	let imageFailed = $state(false);

	const photo = $derived(item.photo_urls[0]);
	const place = $derived(placeLine(item.city, item.municipality) || item.address_raw);
	const overdue = $derived(item.remind_at ? dayDiff(item.remind_at, today) > 0 : false);
	const reason = $derived(inactiveReasonLabel(item.inactive_reason));
</script>

<div id="card-{item.id}" class={cx('rounded-card', highlighted && 'ring-2 ring-brand-500 ring-offset-2 ring-offset-canvas')}>
	<Card as="article" padding="none" muted={!item.is_active} class="overflow-hidden">
		<a href="/listings/{item.id}" tabindex="-1" aria-hidden="true" class="relative block h-24 bg-gray-100">
			{#if photo && !imageFailed}
				<img
					src={photo}
					alt=""
					loading="lazy"
					decoding="async"
					onerror={() => (imageFailed = true)}
					class={cx('absolute inset-0 size-full object-cover', !item.is_active && 'opacity-60')}
				/>
			{:else}
				<span class="absolute inset-0 flex items-center justify-center text-xs text-ink-subtle">Nėra nuotraukos</span>
			{/if}
		</a>

		<div class="flex flex-col gap-2 p-3">
			{#if !item.is_active}
				<p class="flex flex-wrap items-center gap-x-2 gap-y-1">
					<Badge tone="inactive">Neaktualus</Badge>
					{#if reason}<span class="text-xs text-ink-muted">{reason}</span>{/if}
				</p>
			{/if}

			<div class="min-w-0">
				<h3 class="text-sm font-medium leading-snug">
					<a href="/listings/{item.id}" class="line-clamp-2 text-ink hover:underline">{item.title}</a>
				</h3>
				<p class="mt-1 text-base font-semibold tabular-nums text-ink">
					{item.price !== null ? formatPrice(item.price) : 'Kaina nenurodyta'}
				</p>
				{#if place}<p class="mt-0.5 truncate text-xs text-ink-muted">{place}</p>{/if}
			</div>

			{#if item.viewing_at || item.remind_at}
				<dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-0.5 text-xs tabular-nums">
					{#if item.viewing_at}
						<dt class="text-ink-muted">Apžiūra</dt>
						<dd class="text-ink">{formatViewing(item.viewing_at)}</dd>
					{/if}
					{#if item.remind_at}
						<dt class="text-ink-muted">Priminti</dt>
						<dd class={overdue ? 'font-medium text-status-warning' : 'text-ink'}>
							{formatDay(item.remind_at)}{overdue ? ' (vėluoja)' : ''}
						</dd>
					{/if}
				</dl>
			{/if}

			{#if item.note}
				<p class="line-clamp-2 break-words text-xs text-ink-muted" title={item.note}>{item.note}</p>
			{/if}

			<StageSelect
				listingId={item.id}
				stage={item.stage}
				stageLabel={item.stage_label}
				onsaved={(mark) => onsaved(item, mark)}
			/>
			<button
				type="button"
				aria-expanded={editing}
				onclick={() => (editing = !editing)}
				class="-my-1 self-start py-2 text-xs text-ink-muted underline underline-offset-2 hover:text-ink"
			>
				{editing ? 'Uždaryti datas' : item.viewing_at || item.remind_at ? 'Keisti datas' : 'Pridėti datas'}
			</button>

			{#if editing}
				<ViewingFields
					listingId={item.id}
					viewingAt={item.viewing_at}
					remindAt={item.remind_at}
					onsaved={(mark) => onsaved(item, mark)}
				/>
			{/if}
		</div>
	</Card>
</div>
