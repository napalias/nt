<script lang="ts">
	import { getListing } from '$lib/api/app';
	import type { DedupListing } from '$lib/api/dedup';
	import { errorMessage } from '$lib/api/http';
	import { Badge, Button, Card, cx, formatArea, formatPlot, formatPrice, Icon } from '$lib/ui';
	import { sourceLabel } from './labels';

	interface Props {
		listing: DedupListing;
		/** The other ad of the pair: a row is shown on both sides when either has a value. */
		other: DedupListing;
		/** "A" / "B", so the screen reader can tell the two columns apart. */
		side: string;
	}

	let { listing, other, side }: Props = $props();

	/** Gallery thumbnails shown after "Daugiau nuotraukų". */
	const GALLERY_MAX = 8;

	let photoFailed = $state(false);
	// The pair payload has the first photo; the rest is fetched only when the owner asks.
	let gallery = $state<string[] | null>(null);
	let galleryLoading = $state(false);
	let galleryError = $state('');

	$effect(() => {
		listing.id;
		photoFailed = false;
		gallery = null;
		galleryError = '';
	});

	async function openGallery() {
		galleryLoading = true;
		galleryError = '';
		try {
			const detail = await getListing(listing.id);
			gallery = detail.photo_urls.slice(1, 1 + GALLERY_MAX);
		} catch (e) {
			galleryError = errorMessage(e);
		} finally {
			galleryLoading = false;
		}
	}

	const portal = $derived(sourceLabel(listing.source));

	const place = (l: DedupListing) =>
		[l.address_raw, l.city].filter((p, i, all) => p && all.indexOf(p) === i).join(', ');

	/** [label, mine, theirs]: shown on both sides when either has a value ("—" for the gap). */
	const rows = $derived(
		(
			[
				['Kaina', listing.price !== null ? formatPrice(listing.price) : '', other.price !== null ? formatPrice(other.price) : ''],
				['Plotas', listing.area_sqm ? formatArea(listing.area_sqm) : '', other.area_sqm ? formatArea(other.area_sqm) : ''],
				['Sklypas', listing.plot_area_ares ? formatPlot(listing.plot_area_ares) : '', other.plot_area_ares ? formatPlot(other.plot_area_ares) : ''],
				['Kambariai', listing.rooms ? String(listing.rooms) : '', other.rooms ? String(other.rooms) : ''],
				['Statybos metai', listing.year_built ? String(listing.year_built) : '', other.year_built ? String(other.year_built) : ''],
				['Adresas', place(listing), place(other)]
			] as [string, string, string][]
		).filter(([, mine, theirs]) => mine || theirs)
	);
</script>

<Card as="article" muted={!listing.is_active} class="flex min-w-0 flex-col gap-4">
	<div class="flex min-w-0 flex-col gap-1.5">
		<div class="flex flex-wrap items-center gap-1.5">
			<Badge>{portal}</Badge>
			{#if !listing.is_active}<Badge tone="inactive">Neaktualus</Badge>{/if}
		</div>
		<h3 class="text-base font-medium leading-snug text-ink">{listing.title}</h3>
	</div>

	<!-- Photo beside the facts when the panel is wide (full width from 640 px, half width from 1280 px). -->
	<div class="grid min-w-0 gap-4 sm:max-lg:grid-cols-[13rem_minmax(0,1fr)] xl:grid-cols-[13rem_minmax(0,1fr)]">
		<div class="min-w-0">
			<div class="relative aspect-[16/9] overflow-hidden rounded-control bg-gray-100 sm:max-lg:aspect-[4/3] xl:aspect-[4/3]">
				{#if listing.photo_url && !photoFailed}
					<img
						src={listing.photo_url}
						alt="{side} skelbimas: {listing.title}"
						decoding="async"
						onerror={() => (photoFailed = true)}
						class={cx('size-full object-cover', !listing.is_active && 'opacity-60')}
					/>
				{:else}
					<p class="flex size-full items-center justify-center px-3 text-center text-sm text-ink-subtle">
						{listing.photo_url ? 'Nuotraukos užkrauti nepavyko' : 'Nėra nuotraukų'}
					</p>
				{/if}
			</div>
			{#if gallery && gallery.length}
				<ul class="mt-1 grid grid-cols-4 gap-1">
					{#each gallery as photo, i (i)}
						<li class="aspect-[4/3] overflow-hidden rounded bg-gray-100">
							<img src={photo} alt="{side} skelbimas, {i + 2}-a nuotrauka" loading="lazy" class="size-full object-cover" />
						</li>
					{/each}
				</ul>
			{:else if gallery}
				<p class="mt-1 text-sm text-ink-subtle">Daugiau nuotraukų nėra.</p>
			{:else if listing.photo_url}
				<div class="mt-1">
					<Button variant="quiet" size="sm" class="-ml-3" loading={galleryLoading} onclick={openGallery}>
						{galleryError ? 'Bandyti dar kartą' : 'Daugiau nuotraukų'}
					</Button>
					{#if galleryError}
						<p class="text-sm text-status-error" role="alert">Nepavyko užkrauti: {galleryError}</p>
					{/if}
				</div>
			{/if}
		</div>

		<div class="flex min-w-0 flex-col gap-3">
			<dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm tabular-nums">
				{#each rows as [label, mine] (label)}
					<dt class="text-ink-subtle">{label}</dt>
					<dd class="min-w-0 text-ink">{mine || '—'}</dd>
				{/each}
			</dl>
			<a
				href={listing.source_url}
				target="_blank"
				rel="noopener noreferrer"
				class="inline-flex w-fit items-center gap-1 text-sm text-brand-700 underline-offset-2 hover:underline"
			>
				Originalus skelbimas<Icon name="external-link" size={14} />
			</a>
		</div>
	</div>
</Card>
