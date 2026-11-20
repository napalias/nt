<script lang="ts">
	import type { FeedListing } from '$lib/api/app';
	import {
		Badge,
		Button,
		Card,
		cx,
		formatArea,
		formatDate,
		formatDistance,
		formatNumber,
		formatPlot,
		formatPrice,
		formatRelativeDate
	} from '$lib/ui';
	import { formatScore, readKeywordHits } from './keywords';
	import { inactiveReasonLabel, placeLine, propertyTypeLabel } from './labels';
	import { trackSeen, type SeenTracker } from './seen';

	interface Props {
		item: FeedListing;
		/** Reports this card as seen once it has been on screen a moment. */
		tracker: SeenTracker;
		onfavourite: (item: FeedListing) => void;
		onnote: (item: FeedListing) => void;
		/** Return the promise: the button shows it is working until it settles. */
		ondislike: (item: FeedListing) => Promise<void>;
		/** One clock for the whole list ("prieš 2 d."). */
		now?: Date;
	}

	let { item, tracker, onfavourite, onnote, ondislike, now = new Date() }: Props = $props();

	let imageFailed = $state(false);
	let disliking = $state(false);

	const photo = $derived(item.photo_urls[0]);
	const unseen = $derived(!item.seen_at);
	const muted = $derived(!item.is_active || item.is_hidden);

	const primary = $derived(item.sources[0]);
	const others = $derived(item.sources.slice(1));

	const hits = $derived(readKeywordHits(item.keyword_hits));
	const hasScore = $derived(item.keyword_score !== 0 || hits.length > 0);

	const facts = $derived(
		[
			propertyTypeLabel(item.property_type),
			item.area_sqm ? formatArea(item.area_sqm) : '',
			item.plot_area_ares ? `${formatPlot(item.plot_area_ares)} sklypas` : '',
			item.rooms ? `${item.rooms} kamb.` : '',
			item.year_built ? `${item.year_built} m.` : ''
		].filter(Boolean)
	);

	const place = $derived(placeLine(item.city, item.municipality));

	/** A portal's own price is worth showing only when it is not the card's price. */
	const otherPrice = (price: number | null) =>
		price !== null && price !== item.price ? formatPrice(price) : '';

	async function dislike() {
		disliking = true;
		try {
			await ondislike(item);
		} finally {
			disliking = false;
		}
	}
</script>

<div use:trackSeen={{ tracker, id: item.id, active: unseen }}>
	<Card as="article" padding="none" {muted} class="grid grid-cols-[7.5rem_minmax(0,1fr)] overflow-hidden sm:grid-cols-[13rem_minmax(0,1fr)]">
		<!-- Photo: the same link as the title, so it stays out of the tab order. -->
		<a
			href="/listings/{item.id}"
			tabindex="-1"
			aria-hidden="true"
			class="relative block min-h-[7.5rem] bg-gray-100 sm:row-span-2"
		>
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
				<span class="absolute inset-0 flex items-center justify-center px-2 text-center text-xs text-ink-subtle">
					Nėra nuotraukos
				</span>
			{/if}
			{#if item.photo_count > 1}
				<span class="absolute bottom-1.5 left-1.5 rounded-full bg-gray-900/70 px-2 py-0.5 text-xs tabular-nums text-white">
					{item.photo_count} nuotr.
				</span>
			{/if}
		</a>

		<div class="min-w-0 p-3 sm:p-4">
			<div class="flex flex-wrap items-center gap-1.5">
				{#if item.is_new}<Badge tone="new">Naujas</Badge>{/if}
				{#if item.price_drop}
					<Badge tone="drop">Kaina krito −{formatNumber(item.price_drop.percent)} %</Badge>
				{/if}
				{#if !item.is_active}
					<Badge tone="inactive">
						Neaktualus{item.inactive_since ? ` nuo ${formatDate(item.inactive_since)}` : ''}
					</Badge>
				{/if}
				{#if item.is_hidden}<Badge tone="hidden" icon="eye-off">Paslėptas</Badge>{/if}
				{#if item.is_favourite}<Badge tone="favourite" icon="star">Mėgstamas</Badge>{/if}
				{#if hasScore}
					<Badge tone="neutral">Raktažodžiai {formatScore(item.keyword_score)}</Badge>
				{/if}
			</div>

			<h2 class="mt-1.5 flex items-start gap-2 text-base leading-snug">
				{#if unseen}
					<span class="mt-[0.45rem] size-2 shrink-0 rounded-full bg-brand-600" role="img" aria-label="Neperžiūrėtas"></span>
				{/if}
				<a
					href="/listings/{item.id}"
					class={cx(
						'line-clamp-2 hover:underline',
						unseen ? 'font-semibold text-ink' : 'font-medium text-ink-muted'
					)}
				>
					{item.title}
				</a>
			</h2>

			<p class="mt-1 flex flex-wrap items-baseline gap-x-2 tabular-nums">
				<span class="text-lg font-semibold text-ink">
					{item.price !== null ? formatPrice(item.price) : 'Kaina nenurodyta'}
				</span>
				{#if item.price_drop}
					<span class="text-sm text-ink-subtle line-through">{formatPrice(item.price_drop.previous_price)}</span>
				{/if}
				{#if item.price_per_sqm}
					<span class="text-sm text-ink-subtle">{formatPrice(item.price_per_sqm)}/m²</span>
				{/if}
			</p>

			<p class="mt-0.5 text-sm text-ink-muted">{facts.join(' · ')}</p>

			<p class="mt-0.5 text-sm text-ink-muted">
				{place}{#if item.location_precision === 'city'}<span class="text-ink-subtle"> (apytikslė vieta)</span>{/if}
				{#if item.home_distance_m !== null}
					<span class="text-ink-subtle"> · {formatDistance(item.home_distance_m)} nuo namų</span>
				{/if}
			</p>

			<p class="mt-0.5 text-xs text-ink-subtle">
				<span title={formatDate(item.first_seen_at)}>Rastas {formatRelativeDate(item.first_seen_at, now)}</span>
				{#if !item.is_active && inactiveReasonLabel(item.inactive_reason)}
					<span> · {inactiveReasonLabel(item.inactive_reason)}</span>
				{/if}
			</p>

			{#if hits.length}
				<p class="mt-1 text-xs text-ink-muted">
					Atitinka: {hits.slice(0, 4).map((h) => h.label).join(', ')}{hits.length > 4 ? ` ir dar ${hits.length - 4}` : ''}
				</p>
			{/if}

			{#if item.note}
				<p class="mt-2 line-clamp-2 whitespace-pre-line text-sm text-ink">
					<span class="font-medium">Pastaba:</span>
					{item.note}
				</p>
			{/if}
		</div>

		<div class="col-span-2 px-3 pb-3 sm:col-span-1 sm:px-4 sm:pb-4">
			{#if others.length}
				<p class="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm text-ink-muted">
					<span>Taip pat:</span>
					{#each others as source (source.listing_id)}
						<a
							href={source.source_url}
							target="_blank"
							rel="noopener noreferrer"
							class="rounded-sm text-brand-700 underline-offset-2 hover:underline"
						>
							{source.source_label}{!source.is_active ? ' (neaktualus)' : ''}
							{#if otherPrice(source.price)}
								<span class="tabular-nums text-ink-muted"> {otherPrice(source.price)}</span>
							{/if}
						</a>
					{/each}
				</p>
			{/if}

			<div class="flex flex-wrap items-center gap-2">
				<!-- The one action that matters on a card: open the original ad. -->
				{#if primary}
					<Button
						href={primary.source_url}
						target="_blank"
						rel="noopener noreferrer"
						icon="external-link"
						class="max-sm:w-full"
					>
						Atidaryti {primary.source_label}
					</Button>
				{/if}
				<Button
					variant={item.is_favourite ? 'secondary' : 'quiet'}
					icon="star"
					aria-pressed={item.is_favourite}
					onclick={() => onfavourite(item)}
				>
					{item.is_favourite ? 'Mėgstamas' : 'Į mėgstamus'}
				</Button>
				<Button variant="quiet" onclick={() => onnote(item)}>
					{item.note ? 'Keisti pastabą' : 'Pastaba'}
				</Button>
				<Button variant="quiet" icon="map-pin" loading={disliking} onclick={dislike}>
					Nepatinka ši vieta
				</Button>
			</div>
		</div>
	</Card>
</div>
