<script lang="ts">
	import { getSimilarAds, type SimilarAd, type SimilarAds } from '$lib/api/market';
	import { placeLine, propertyTypeLabel } from '$lib/listings/labels';
	import {
		Card,
		ErrorNotice,
		Skeleton,
		formatDistance,
		formatPlot,
		formatPrice,
		formatArea
	} from '$lib/ui';

	interface Props {
		/** The ad to find similar ads for. Changing it loads the new list. */
		listingId: number;
		/** How many rows to ask for; the server's own default when left out. */
		limit?: number;
	}

	let { listingId, limit }: Props = $props();

	let data = $state<SimilarAds | null>(null);
	let loading = $state(true);
	let error = $state<unknown>(undefined);
	let failedPhotos = $state<Record<number, boolean>>({});
	// Only the newest request may write: a slow answer for the previous ad must not show.
	let latest = 0;

	async function load(id: number, rows: number | undefined) {
		const mine = ++latest;
		loading = true;
		error = undefined;
		try {
			const answer = await getSimilarAds(id, rows);
			if (mine === latest) {
				data = answer;
				failedPhotos = {};
			}
		} catch (e) {
			if (mine === latest) error = e;
		} finally {
			if (mine === latest) loading = false;
		}
	}

	$effect(() => {
		load(listingId, limit);
	});

	/** Living area for a building, plot size for a plot. */
	const size = (ad: SimilarAd) =>
		ad.property_type === 'plot' ? formatPlot(ad.plot_area_ares) : formatArea(ad.area_sqm);

	const place = (ad: SimilarAd) => placeLine(ad.city, ad.municipality) || ad.address_raw;

	/** A town-centre pin says "somewhere in this town": its distance is only about right. */
	const approximate = (ad: SimilarAd) =>
		ad.location_precision === 'city' || ad.location_precision === '';
</script>

<section aria-labelledby="similar-ads-title" aria-busy={loading}>
	<h2 id="similar-ads-title" class="text-lg font-semibold text-ink">Panašūs skelbimai</h2>

	{#if loading && !data}
		<Card padding="none" class="mt-3 divide-y divide-line">
			{#each Array(3) as _}
				<div class="flex gap-3 p-3">
					<Skeleton variant="block" width="4.5rem" height="4.5rem" class="shrink-0" />
					<div class="flex min-w-0 flex-1 flex-col gap-2">
						<Skeleton width="70%" />
						<Skeleton width="40%" />
						<Skeleton width="55%" height="0.75rem" />
					</div>
				</div>
			{/each}
		</Card>
	{:else if error !== undefined}
		<ErrorNotice
			class="mt-3"
			title="Nepavyko užkrauti panašių skelbimų"
			{error}
			onretry={() => load(listingId, limit)}
		/>
	{:else if data && data.results.length === 0}
		<p class="mt-2 text-sm text-ink-muted">
			{data.reason_text || 'Panašių skelbimų nerasta.'}
		</p>
		<p class="mt-1 text-xs text-ink-subtle">{data.rule.text}</p>
	{:else if data}
		<Card padding="none" class="mt-3 divide-y divide-line overflow-hidden">
			{#each data.results as ad (ad.id)}
				<article class="relative flex gap-3 p-3 hover:bg-gray-50">
					<span class="relative block size-[4.5rem] shrink-0 overflow-hidden rounded-control bg-gray-100">
						{#if ad.photo_urls[0] && !failedPhotos[ad.id]}
							<img
								src={ad.photo_urls[0]}
								alt=""
								loading="lazy"
								decoding="async"
								onerror={() => (failedPhotos[ad.id] = true)}
								class="absolute inset-0 size-full object-cover"
							/>
						{:else}
							<span class="absolute inset-0 flex items-center justify-center px-1 text-center text-xs text-ink-subtle">
								Nėra nuotraukos
							</span>
						{/if}
					</span>
					<div class="min-w-0 flex-1">
						<h3 class="text-sm font-medium leading-snug">
							<!-- One link per row; its pseudo-element stretches it over the whole row. -->
							<a
								href="/listings/{ad.id}"
								class="line-clamp-2 text-ink after:absolute after:inset-0 hover:underline"
							>
								{ad.title}
							</a>
						</h3>
						<p class="mt-0.5 flex flex-wrap items-baseline gap-x-2 text-sm tabular-nums">
							<span class="font-semibold text-ink">
								{ad.price !== null ? formatPrice(ad.price) : 'Kaina nenurodyta'}
							</span>
							{#if size(ad)}<span class="text-ink-muted">{size(ad)}</span>{/if}
						</p>
						<p class="mt-0.5 text-xs text-ink-subtle">
							{propertyTypeLabel(ad.property_type)} · {place(ad)} ·
							<span class="tabular-nums">
								{approximate(ad) ? 'apie ' : ''}{formatDistance(ad.distance_m)} nuo šio
							</span>
						</p>
					</div>
				</article>
			{/each}
		</Card>
		<p class="mt-2 text-xs text-ink-subtle">{data.rule.text}</p>
	{/if}
</section>
