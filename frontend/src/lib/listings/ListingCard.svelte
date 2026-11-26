<script lang="ts">
	import { getListing, type FeedListing, type Mark } from '$lib/api/app';
	import CompareToggle from '$lib/compare/CompareToggle.svelte';
	import { formatViewing } from '$lib/progress/when';
	import StageSelect from '$lib/progress/StageSelect.svelte';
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
		formatRelativeDate,
		Lightbox,
		plural
	} from '$lib/ui';
	import Badges from './Badges.svelte';
	import { readKeywordHits } from './keywords';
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
		/** The stage was saved (or an undo put it back): the page updates the item. */
		onstage: (item: FeedListing, mark: Mark) => void;
		/** "Atmesti" (or "Grąžinti" on a rejected property). Return the promise, like ondislike. */
		onreject: (item: FeedListing) => Promise<void>;
		/** "Slėpti" (or "Rodyti" on a property the owner hid). Return the promise. */
		onhide: (item: FeedListing) => Promise<void>;
		/** One clock for the whole list ("prieš 2 d."). */
		now?: Date;
	}

	let {
		item,
		tracker,
		onfavourite,
		onnote,
		ondislike,
		onstage,
		onreject,
		onhide,
		now = new Date()
	}: Props = $props();

	let imageFailed = $state(false);
	let disliking = $state(false);

	// The photo opens a lightbox, not the ad ("Plačiau" opens the ad). The list sends only the
	// first few photos: they show at once, and the ad's full list replaces them once loaded.
	let lightboxOpen = $state(false);
	let lightboxIndex = $state(0);
	let allPhotos = $state<string[] | null>(null);
	const lightboxPhotos = $derived(allPhotos ?? item.photo_urls);

	async function openPhotos() {
		lightboxIndex = 0;
		lightboxOpen = true;
		if (allPhotos === null && item.photo_count > item.photo_urls.length) {
			try {
				allPhotos = (await getListing(item.id)).photo_urls;
			} catch {
				// The first photos stay; the full list is a nicety, not worth an error.
			}
		}
	}
	let rejecting = $state(false);
	const rejected = $derived(item.stage === 'rejected');

	async function reject() {
		rejecting = true;
		try {
			await onreject(item);
		} finally {
			rejecting = false;
		}
	}

	let hiding = $state(false);
	const hiddenByMe = $derived(item.hidden_at !== null);

	async function hide() {
		hiding = true;
		try {
			await onhide(item);
		} finally {
			hiding = false;
		}
	}

	const photo = $derived(item.photo_urls[0]);
	const canZoom = $derived(Boolean(photo) && !imageFailed);
	const photoBox =
		'relative block min-h-[7.5rem] w-full bg-gray-100 text-left sm:row-span-3 lg:col-start-1 lg:row-span-2 lg:row-start-1';
	const unseen = $derived(!item.seen_at);
	const muted = $derived(!item.is_active || item.is_hidden);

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

	// Some sources give no city: the address as the portal wrote it is the next best thing.
	const place = $derived(placeLine(item.city, item.municipality) || item.address_raw);
	// A city-level (or unknown) pin is the town centre: a zone drawn there would hide the whole
	// town. The map card refuses it the same way (lib/map/ListingSheet.svelte).
	const approximate = $derived(
		item.location_precision === 'city' || item.location_precision === ''
	);

	// Land: the purpose and the utilities as one quiet line (nothing when the scan found neither).
	const landLine = $derived(
		[item.land_purpose_label, item.utility_labels.join(', ')].filter(Boolean).join(' · ')
	);

	// How long it has been on the market, and how often the price was cut. Under a day the
	// "found" wording says it; from a day on "Skelbiama N d." (the age counts to the day the ad
	// went inactive, so it stays right for a gone ad).
	const ageText = $derived(
		item.days_on_market >= 1
			? `Skelbiama ${item.days_on_market} d.`
			: `Rastas ${formatRelativeDate(item.first_seen_at, now)}`
	);
	const cutsText = $derived(
		item.price_drop_count > 0
			? `Kaina mažinta ${item.price_drop_count} ${plural(item.price_drop_count, 'kartą', 'kartus', 'kartų')}` +
					(item.price_drop_total_pct ? `, −${formatNumber(item.price_drop_total_pct)} %` : '')
			: ''
	);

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

{#snippet photoInside()}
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
{/snippet}

<div use:trackSeen={{ tracker, id: item.id, active: unseen }}>
	<Card as="article" padding="none" {muted} class="grid grid-cols-[7.5rem_minmax(0,1fr)] overflow-hidden sm:grid-cols-[13rem_minmax(0,1fr)]">
		<!-- Photo: opens the photos full screen. With none, it is not a button. -->
		{#if canZoom}
			<button
				type="button"
				aria-label="Žiūrėti nuotraukas: {item.title}"
				onclick={openPhotos}
				class="{photoBox} cursor-zoom-in"
			>
				{@render photoInside()}
			</button>
		{:else}
			<div class={photoBox}>{@render photoInside()}</div>
		{/if}

		<div class="min-w-0 p-3 sm:p-4 lg:col-start-2 lg:row-start-1 lg:pr-56">
			<div class="flex flex-wrap items-center gap-1.5">
				<Badges {item} />
				{#if item.is_reserved}<Badge tone="warning">Rezervuotas</Badge>{/if}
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
			{#if landLine}
				<p class="mt-0.5 text-sm text-ink-muted">{landLine}</p>
			{/if}

			<p class="mt-0.5 text-sm text-ink-muted">
				{place}{#if approximate}{' '}<span class="text-ink-subtle">(apytikslė vieta)</span>{/if}
				{#if item.home_distance_m !== null && !(approximate && item.home_distance_m < 1000)}
					<span class="text-ink-subtle"> · {approximate ? 'apie ' : ''}{formatDistance(item.home_distance_m)} nuo namų</span>
				{/if}
			</p>

			<p class="mt-0.5 text-xs text-ink-subtle">
				<span title="Rastas {formatDate(item.first_seen_at)}">{ageText}</span>
				{#if cutsText}<span> · {cutsText}</span>{/if}
				{#if !item.is_active && inactiveReasonLabel(item.inactive_reason)}
					<span> · {inactiveReasonLabel(item.inactive_reason)}</span>
				{/if}
			</p>

			{#if item.viewing_at}
				<p class="mt-0.5 text-sm text-ink-muted">Apžiūra {formatViewing(item.viewing_at)}</p>
			{/if}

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

		<div class="col-span-2 px-3 pb-2 pt-2 sm:col-span-1 sm:px-4 sm:pt-0 lg:col-start-2 lg:row-start-2 lg:pb-4">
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
				<Button variant="secondary" href="/listings/{item.id}">Plačiau</Button>
				<Button
					variant={item.is_favourite ? 'secondary' : 'quiet'}
					icon="star"
					aria-pressed={item.is_favourite}
					onclick={() => onfavourite(item)}
				>
					{item.is_favourite ? 'Mėgstamas' : 'Pamėgti'}
				</Button>
				<Button variant="quiet" onclick={() => onnote(item)}>
					{item.note ? 'Keisti pastabą' : 'Pastaba'}
				</Button>
				<CompareToggle listingId={item.id} />
				<Button
					variant="quiet"
					icon={hiddenByMe ? 'eye' : 'eye-off'}
					loading={hiding}
					onclick={hide}
				>
					{hiddenByMe ? 'Rodyti' : 'Slėpti'}
				</Button>
				<Button
					variant="quiet"
					icon={rejected ? 'refresh' : 'x'}
					loading={rejecting}
					onclick={reject}
				>
					{rejected ? 'Grąžinti' : 'Atmesti'}
				</Button>
				<Button
					variant="quiet"
					icon="map-pin"
					loading={disliking}
					disabled={approximate}
					onclick={dislike}
				>
					Nepatinka ši vieta
				</Button>
			</div>
			{#if approximate}
				<p class="text-xs text-ink-subtle">
					Vieta apytikslė, todėl zonos čia žymėti negalima.
				</p>
			{/if}
		</div>

		<!-- The stage is a status, not an action, so it is not one of the buttons: on a wide screen
		     it sits top right of the card (the same select the ad page and the board use), below
		     that width in a row of its own under the buttons. -->
		<div
			class="col-span-2 px-3 pb-3 sm:col-span-1 sm:px-4 sm:pb-4 lg:col-start-2 lg:row-start-1 lg:mr-4 lg:mt-4 lg:w-48 lg:self-start lg:justify-self-end lg:p-0"
		>
			<StageSelect
				listingId={item.id}
				stage={item.stage}
				stageLabel={item.stage_label}
				onsaved={(mark) => onstage(item, mark)}
				class="w-full sm:w-48 lg:w-full"
			/>
		</div>
	</Card>
	{#if canZoom}
		<Lightbox
			bind:open={lightboxOpen}
			bind:index={lightboxIndex}
			photos={lightboxPhotos}
			title={item.title}
		/>
	{/if}
</div>
