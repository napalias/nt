<script lang="ts">
	/**
	 * The card for what was tapped on the map. Three shapes in one frame:
	 * - one ad: photo, title, price, size, links to the ad page and to the source, quiet actions;
	 * - several ads on one spot (a town centre, a stack): a short list to choose from;
	 * - nothing: not rendered (the page does not mount it).
	 *
	 * The page positions it (a panel on a desktop, a bottom sheet on a phone) and owns what
	 * happens after an action; this component loads the detail and asks the page to act.
	 */
	import { getListing, setMark, type FeedListingDetail, type MapPoint } from '$lib/api/app';
	import { errorMessage } from '$lib/api/http';
	import {
		Badge,
		Button,
		ErrorNotice,
		Icon,
		Skeleton,
		formatArea,
		formatDistance,
		formatNumber,
		formatPlot,
		formatPrice,
		plural,
		toast
	} from '$lib/ui';
	import { googleMapsUrl } from '$lib/listings/googleMaps';
	import PhotoMissing from '$lib/listings/PhotoMissing.svelte';
	import { isApproximate } from './geo';
	import { propertyTypeLabel } from './labels';

	interface Props {
		/** Every ad on the tapped spot. One id: straight to its card. */
		ids: number[];
		/** The ad shown in full (null while the list of a group is shown). */
		activeId: number | null;
		pointsById: Map<number, MapPoint>;
		onselect: (id: number | null) => void;
		onclose: () => void;
		/** The favourite flag changed (the page recolours the pin). Called again to revert. */
		onfavourite: (id: number, value: boolean) => void;
		/** Mark the place of this ad as disliked; the page creates it, shades it and offers undo. */
		ondislike: (id: number) => Promise<void>;
	}

	let { ids, activeId, pointsById, onselect, onclose, onfavourite, ondislike }: Props = $props();

	const point = $derived(activeId === null ? undefined : pointsById.get(activeId));
	const grouped = $derived(ids.length > 1);

	// --- The detail (photo, sizes, source links), fetched when an ad is opened --------------

	let detail = $state<FeedListingDetail | null>(null);
	let loadError = $state<unknown>(undefined);
	let loading = $state(false);
	let photoFailed = $state(false);
	let controller: AbortController | undefined;

	async function load(id: number): Promise<void> {
		controller?.abort();
		controller = new AbortController();
		const { signal } = controller;
		loading = true;
		loadError = undefined;
		try {
			const result = await getListing(id, { signal });
			if (signal.aborted) return;
			detail = result;
		} catch (error) {
			if (signal.aborted) return;
			loadError = error;
		} finally {
			if (!signal.aborted) loading = false;
		}
	}

	$effect(() => {
		const id = activeId;
		detail = null;
		loadError = undefined;
		photoFailed = false;
		if (id === null) {
			loading = false;
			return;
		}
		void load(id);
		return () => controller?.abort();
	});

	// --- Derived facts ----------------------------------------------------------------------

	const favourite = $derived(point ? point.is_favourite : (detail?.is_favourite ?? false));
	const approximate = $derived(point ? isApproximate(point) : false);
	const photo = $derived(detail?.photo_urls?.[0] ?? '');
	const facts = $derived(
		detail
			? [
					propertyTypeLabel(detail.property_type),
					formatArea(detail.area_sqm),
					detail.plot_area_ares ? `sklypas ${formatPlot(detail.plot_area_ares)}` : '',
					detail.rooms ? `${detail.rooms} kamb.` : ''
				].filter(Boolean)
			: point
				? [propertyTypeLabel(point.property_type)]
				: []
	);
	const mapsUrl = $derived(detail ? googleMapsUrl(detail) : null);

	// The raw address usually already names the town: add the city only when it does not.
	const place = $derived.by(() => {
		if (!detail) return '';
		const { address_raw: address, city, municipality } = detail;
		const parts = [address];
		if (city && !address.toLowerCase().includes(city.toLowerCase())) parts.push(city);
		return parts.filter(Boolean).join(', ') || city || municipality;
	});

	const placeLine = $derived(
		[
			place,
			detail?.home_distance_m != null && !(approximate && detail.home_distance_m < 1000)
				? `${approximate ? 'apie ' : ''}${formatDistance(detail.home_distance_m)} nuo namų`
				: ''
		]
			.filter(Boolean)
			.join(' · ')
	);

	// --- Actions ----------------------------------------------------------------------------

	let dislikeBusy = $state(false);

	async function toggleFavourite(): Promise<void> {
		if (activeId === null) return;
		const id = activeId;
		const next = !favourite;
		onfavourite(id, next);
		try {
			await setMark(id, { is_favourite: next });
		} catch (error) {
			onfavourite(id, !next);
			toast.error(errorMessage(error, 'Nepavyko pakeisti mėgstamo žymėjimo'));
		}
	}

	async function dislike(): Promise<void> {
		if (activeId === null) return;
		dislikeBusy = true;
		try {
			await ondislike(activeId);
		} finally {
			dislikeBusy = false;
		}
	}
</script>

<section
	aria-label={activeId === null ? 'Skelbimai šioje vietoje' : 'Skelbimo kortelė'}
	class="flex min-h-0 flex-col overflow-hidden rounded-t-card border border-line bg-surface shadow-overlay sm:rounded-card"
>
	{#if activeId === null && grouped}
		<!-- Several ads on one spot: choose one. -->
		<div class="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
			<div class="min-w-0">
				<h2 class="text-base font-semibold text-ink">
					{ids.length}
					{plural(ids.length, 'skelbimas', 'skelbimai', 'skelbimų')} šioje vietoje
				</h2>
				{#if ids.some((id) => pointsById.get(id) && isApproximate(pointsById.get(id)!))}
					<p class="mt-0.5 text-sm text-ink-muted">
						Tiksli vieta nežinoma: taškas rodo tik miesto ar gyvenvietės centrą.
					</p>
				{/if}
			</div>
			<Button
				variant="quiet"
				icon="x"
				class="-mr-2 -mt-2 shrink-0"
				onclick={onclose}
				aria-label="Uždaryti"
			></Button>
		</div>
		<ul class="divide-y divide-line overflow-y-auto">
			{#each ids as id (id)}
				{@const item = pointsById.get(id)}
				{#if item}
					<li>
						<button
							type="button"
							onclick={() => onselect(id)}
							class="flex min-h-11 w-full items-center gap-3 px-4 py-2 text-left hover:bg-gray-50"
						>
							<span class="min-w-0 flex-1">
								<span class="block truncate text-sm font-medium text-ink">{item.title}</span>
								<span class="block text-xs text-ink-subtle">{propertyTypeLabel(item.property_type)}</span>
							</span>
							{#if item.is_new}<Badge tone="new">Naujas</Badge>{/if}
							{#if item.price_dropped}<Badge tone="drop">Kaina krito</Badge>{/if}
							<span class="shrink-0 text-sm font-medium tabular-nums text-ink">
								{formatPrice(item.price) || '—'}
							</span>
						</button>
					</li>
				{/if}
			{/each}
		</ul>
	{:else if activeId !== null}
		<div class="overflow-y-auto">
			{#if grouped}
				<div class="px-2 pt-2">
					<Button variant="quiet" size="sm" icon="chevron-left" onclick={() => onselect(null)}>
						Visi šioje vietoje ({ids.length})
					</Button>
				</div>
			{/if}

			<div class="flex gap-3 p-4 sm:block">
				<!-- The photo is hot-linked from the source, never copied (CLAUDE.md "Data principles"). -->
				{#if photo && !photoFailed}
					<img
						src={photo}
						alt=""
						loading="lazy"
						referrerpolicy="no-referrer"
						onerror={() => (photoFailed = true)}
						class="h-24 w-28 shrink-0 rounded-control bg-gray-100 object-cover sm:h-44 sm:w-full"
					/>
				{:else if loading}
					<Skeleton variant="block" class="h-24 w-28 shrink-0 sm:h-44 sm:w-full" />
				{:else}
					<span class="relative block h-24 w-28 shrink-0 overflow-hidden rounded-control sm:h-28 sm:w-full">
						<PhotoMissing />
					</span>
				{/if}

				<div class="min-w-0 flex-1 sm:mt-3">
					<div class="flex items-start justify-between gap-2">
						<h2 class="text-base font-semibold leading-snug text-ink">
							{point?.title ?? detail?.title ?? 'Skelbimas'}
						</h2>
						{#if !grouped}
							<Button
				variant="quiet"
				icon="x"
				class="-mr-2 -mt-2 shrink-0"
				onclick={onclose}
				aria-label="Uždaryti"
			></Button>
						{/if}
					</div>
					<p class="mt-1 text-lg font-semibold tabular-nums text-ink">
						{formatPrice(point?.price ?? detail?.price) || 'Kaina nenurodyta'}
					</p>
					{#if facts.length}
						<p class="mt-0.5 text-sm text-ink-muted">{facts.join(' · ')}</p>
					{/if}
					{#if placeLine}
						<p class="mt-0.5 text-sm text-ink-muted">{placeLine}</p>
					{/if}
				</div>
			</div>

			<div class="space-y-3 px-4 pb-4">
				<div class="flex flex-wrap gap-1.5">
					{#if point?.is_new}<Badge tone="new">Naujas</Badge>{/if}
					{#if detail?.price_drop}
						<Badge tone="drop">
							Kaina krito {formatPrice(detail.price_drop.previous_price)} → {formatPrice(detail.price_drop.price)}
							(−{formatNumber(detail.price_drop.percent)} %)
						</Badge>
					{:else if point?.price_dropped}
						<Badge tone="drop">Kaina krito</Badge>
					{/if}
					{#if favourite}<Badge tone="favourite" icon="star">Mėgstamas</Badge>{/if}
					{#if point?.is_hidden}<Badge tone="hidden" icon="eye-off">Paslėptas</Badge>{/if}
					{#if point && !point.is_active}<Badge tone="inactive">Neaktualus</Badge>{/if}
					{#if approximate}<Badge>Vieta tik miesto lygio</Badge>{/if}
				</div>

				{#if loadError}
					<ErrorNotice
						title="Nepavyko užkrauti skelbimo"
						error={loadError}
						onretry={() => load(activeId!)}
					/>
				{:else if detail}
					{@const sources = detail.sources}
					{#if sources.length}
						<p class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
							<span class="text-ink-subtle">Šaltinis:</span>
							{#each sources as source (source.listing_id)}
								<a
									href={source.source_url}
									target="_blank"
									rel="noopener noreferrer"
									class="inline-flex items-center gap-1 text-brand-700 underline underline-offset-2 hover:text-brand-800"
								>
									{source.source_label}
									<Icon name="external-link" size={14} />
								</a>
							{/each}
						</p>
					{/if}
				{/if}

				<div class="flex flex-wrap gap-2">
					<Button size="sm" href={`/listings/${activeId}`} icon="chevron-right">Visa informacija</Button>
					{#if mapsUrl}
						<Button
							size="sm"
							href={mapsUrl}
							target="_blank"
							rel="noopener noreferrer"
							icon="external-link"
							title="Atidaryti vietą Google Maps naujame skirtuke"
						>
							Google Maps
						</Button>
					{/if}
					<Button size="sm" onclick={toggleFavourite} icon="star" aria-pressed={favourite}>
						{favourite ? 'Mėgstamas' : 'Į mėgstamus'}
					</Button>
					<Button
						size="sm"
						variant="quiet"
						icon="map-pin"
						loading={dislikeBusy}
						disabled={approximate}
						onclick={dislike}
					>
						Nepatinka ši vieta
					</Button>
				</div>
				{#if approximate}
					<p class="text-xs text-ink-subtle">
						Vieta tik miesto lygio, todėl zonos čia žymėti negalima. Nemėgstamas vietas galima pridėti
						skiltyje „Nemėgstamos vietos“.
					</p>
				{/if}
			</div>
		</div>
	{/if}
</section>
