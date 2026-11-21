<script lang="ts">
	import type { FeedListing } from '$lib/api/app';
	import Badges from '$lib/listings/Badges.svelte';
	import { readKeywordHits } from '$lib/listings/keywords';
	import { placeLine, propertyTypeLabel } from '$lib/listings/labels';
	import {
		Badge,
		Button,
		Icon,
		formatArea,
		formatDate,
		formatDistance,
		formatNumber,
		formatPlot,
		formatPrice,
		formatRelativeDate,
		plural
	} from '$lib/ui';
	import { KEY_HINTS } from './keys';

	interface Props {
		item: FeedListing;
		/** Which photo is showing; the page changes it with the arrow keys. */
		photoIndex: number;
		onphoto: (step: 1 | -1) => void;
		/** A city-level (or unknown) pin: no zone may be drawn there. */
		approximate: boolean;
		now?: Date;
	}

	let { item, photoIndex, onphoto, approximate, now = new Date() }: Props = $props();

	let failed = $state<Record<string, boolean>>({});

	const photos = $derived(item.photo_urls);
	const photo = $derived(photos[photoIndex] ?? photos[0]);
	const primary = $derived(item.sources[0]);
	const others = $derived(item.sources.slice(1));
	const hits = $derived(readKeywordHits(item.keyword_hits));

	const facts = $derived(
		[
			propertyTypeLabel(item.property_type),
			item.area_sqm ? formatArea(item.area_sqm) : '',
			item.plot_area_ares ? `${formatPlot(item.plot_area_ares)} sklypas` : '',
			item.rooms ? `${item.rooms} kamb.` : '',
			item.year_built ? `${item.year_built} m.` : ''
		].filter(Boolean)
	);

	const place = $derived(placeLine(item.city, item.municipality) || item.address_raw);

	const onMarket = $derived(
		item.days_on_market > 0
			? `Skelbiama ${item.days_on_market} ${plural(item.days_on_market, 'diena', 'dienos', 'dienų')}`
			: 'Skelbiama nuo šiandien'
	);
	const cuts = $derived(
		item.price_drop_count > 0
			? `Kaina mažinta ${item.price_drop_count} ${plural(item.price_drop_count, 'kartą', 'kartus', 'kartų')}` +
					(item.price_drop_total_pct ? `, iš viso −${formatNumber(item.price_drop_total_pct)} %` : '')
			: ''
	);
</script>

<article class="grid gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] lg:gap-8">
	<!-- The photo: as large as the screen allows, arrows to browse. -->
	<div
		class="relative aspect-[4/3] max-h-[65dvh] w-full overflow-hidden rounded-card bg-gray-100 lg:aspect-auto lg:max-h-none lg:h-[max(20rem,calc(100dvh-19rem))]"
	>
		{#if photo && !failed[photo]}
			<img
				src={photo}
				alt="{item.title}, nuotrauka {photoIndex + 1} iš {photos.length}"
				decoding="async"
				onerror={() => (failed[photo] = true)}
				class="absolute inset-0 size-full object-cover"
			/>
		{:else}
			<span class="absolute inset-0 flex items-center justify-center text-sm text-ink-subtle">
				Nėra nuotraukos
			</span>
		{/if}
		{#if photos.length > 1}
			<span
				class="absolute bottom-2 left-2 rounded-full bg-gray-900/70 px-2.5 py-0.5 text-xs tabular-nums text-white"
			>
				{photoIndex + 1} / {photos.length}
			</span>
			<button
				type="button"
				aria-label="Ankstesnė nuotrauka"
				onclick={() => onphoto(-1)}
				class="absolute left-2 top-1/2 inline-flex size-10 -translate-y-1/2 items-center justify-center rounded-full border border-line bg-surface/90 text-ink hover:bg-surface"
			>
				<Icon name="chevron-left" size={20} />
			</button>
			<button
				type="button"
				aria-label="Kita nuotrauka"
				onclick={() => onphoto(1)}
				class="absolute right-2 top-1/2 inline-flex size-10 -translate-y-1/2 items-center justify-center rounded-full border border-line bg-surface/90 text-ink hover:bg-surface"
			>
				<Icon name="chevron-right" size={20} />
			</button>
		{/if}
	</div>

	<div class="min-w-0">
		<div class="flex flex-wrap items-center gap-1.5 empty:hidden">
			<Badges {item} />
			{#if item.is_reserved}<Badge tone="warning">Rezervuotas</Badge>{/if}
		</div>

		<h2 class="mt-2 text-xl font-semibold leading-snug text-ink">{item.title}</h2>

		<p class="mt-2 flex flex-wrap items-baseline gap-x-3 tabular-nums">
			<span class="text-2xl font-semibold tracking-tight text-ink">
				{item.price !== null ? formatPrice(item.price) : 'Kaina nenurodyta'}
			</span>
			{#if item.price_drop}
				<span class="text-sm text-ink-subtle line-through">{formatPrice(item.price_drop.previous_price)}</span>
			{/if}
			{#if item.price_per_sqm}
				<span class="text-sm text-ink-subtle">{formatPrice(item.price_per_sqm)}/m²</span>
			{/if}
		</p>

		<p class="mt-2 text-sm text-ink">{facts.join(' · ')}</p>

		<p class="mt-1 text-sm text-ink-muted">
			{place}{#if approximate}{' '}<span class="text-ink-subtle">(apytikslė vieta)</span>{/if}
			{#if item.home_distance_m !== null && !(approximate && item.home_distance_m < 1000)}
				<span class="text-ink-subtle">
					· {approximate ? 'apie ' : ''}{formatDistance(item.home_distance_m)} nuo namų</span
				>
			{/if}
		</p>

		<p class="mt-3 text-sm text-ink-muted">
			<span title={formatDate(item.first_seen_at)}>{onMarket}</span>
			· rastas {formatRelativeDate(item.first_seen_at, now)}
			{#if cuts}<br />{cuts}{/if}
		</p>

		{#if hits.length}
			<p class="mt-3 text-sm text-ink-muted">
				<span class="font-medium text-ink">Atitinka:</span>
				{hits.map((h) => h.label).join(', ')}
			</p>
		{/if}

		{#if item.note}
			<p class="mt-3 line-clamp-3 whitespace-pre-line text-sm text-ink">
				<span class="font-medium">Pastaba:</span>
				{item.note}
			</p>
		{/if}

		<div class="mt-4 flex flex-wrap items-center gap-2">
			{#if primary}
				<Button
					href={primary.source_url}
					target="_blank"
					rel="noopener noreferrer"
					icon="external-link"
					aria-keyshortcuts="o"
				>
					Atidaryti originalą
					<kbd class="hidden rounded border border-line px-1 font-sans text-xs font-medium text-ink-subtle lg:inline" aria-hidden="true">{KEY_HINTS.open}</kbd>
				</Button>
			{/if}
			<Button variant="quiet" href="/listings/{item.id}" target="_blank" rel="noopener">
				Skelbimo puslapis
			</Button>
		</div>
		{#if primary}
			<p class="mt-2 text-xs text-ink-subtle">Šaltinis: {primary.source_label}</p>
		{/if}
		{#if others.length}
			<p class="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm text-ink-muted">
				<span>Taip pat:</span>
				{#each others as source (source.listing_id)}
					<a
						href={source.source_url}
						target="_blank"
						rel="noopener noreferrer"
						class="rounded-sm text-brand-700 underline-offset-2 hover:underline"
					>
						{source.source_label}
					</a>
				{/each}
			</p>
		{/if}
	</div>
</article>
