<script lang="ts">
	import { untrack } from 'svelte';
	import { page } from '$app/stores';
	import {
		getDislikedLocations,
		getListing,
		markSeen,
		type DislikedLocation,
		type FeedListingDetail,
		type FeedSource,
		type Mark
	} from '$lib/api/app';
	import { findClusterWith, removeFromCluster, sendVerdict } from '$lib/api/dedup';
	import { errorMessage } from '$lib/api/http';
	import CompareToggle from '$lib/compare/CompareToggle.svelte';
	import CompareTray from '$lib/compare/CompareTray.svelte';
	import { CONFLICT_TEXT, isConflict } from '$lib/duplicates/outcome';
	import PrintLink from '$lib/export/PrintLink.svelte';
	import {
		dislikePlace,
		saveNote,
		setHidden,
		setRejected,
		toggleFavourite
	} from '$lib/listings/actions';
	import Badges from '$lib/listings/Badges.svelte';
	import ChangeLog from '$lib/listings/detail/ChangeLog.svelte';
	import MarketFacts from '$lib/listings/detail/MarketFacts.svelte';
	import PriceHistory from '$lib/listings/detail/PriceHistory.svelte';
	import { googleMapsUrl } from '$lib/listings/googleMaps';
	import { inactiveReasonLabel, placeLine, propertyTypeLabel } from '$lib/listings/labels';
	import { readKeywordHits } from '$lib/listings/keywords';
	import NoteDialog from '$lib/listings/NoteDialog.svelte';
	import PhotoStrip from '$lib/listings/PhotoStrip.svelte';
	import PhotoViewer from '$lib/listings/PhotoViewer.svelte';
	import MarketContext from '$lib/market/MarketContext.svelte';
	import SimilarAds from '$lib/market/SimilarAds.svelte';
	import StageSelect from '$lib/progress/StageSelect.svelte';
	import { macOnlyShown } from '$lib/lan.svelte';
	import ViewingFields from '$lib/progress/ViewingFields.svelte';
	import {
		Badge,
		Button,
		Card,
		ErrorNotice,
		Icon,
		Lightbox,
		PageHeader,
		Skeleton,
		formatArea,
		formatDate,
		formatDistance,
		formatNumber,
		formatPlot,
		formatPrice,
		formatRelativeDate,
		toast
	} from '$lib/ui';

	let item = $state<FeedListingDetail | null>(null);
	let locations = $state<DislikedLocation[]>([]);
	let loading = $state(true);
	let error = $state<unknown>(null);
	let photoIndex = $state(0);
	let lightboxOpen = $state(false);
	let noteOpen = $state(false);
	let disliking = $state(false);

	const id = $derived(Number($page.params.id));

	/** Previous / next photo, round the ends. */
	function stepPhoto(step: 1 | -1) {
		const n = item?.photo_urls.length ?? 0;
		if (n > 1) photoIndex = (photoIndex + step + n) % n;
	}

	/** The newest load: the answer for an ad he has already left is dropped. */
	let loadSeq = 0;

	async function load() {
		const mine = ++loadSeq;
		loading = true;
		error = null;
		try {
			const [detail, places] = await Promise.all([getListing(id), getDislikedLocations(true)]);
			if (mine !== loadSeq) return;
			item = detail;
			locations = places;
			photoIndex = 0;
			// Opening an ad's page counts as seeing it.
			if (!detail.seen_at) {
				markSeen([detail.id])
					.then(() => {
						if (mine === loadSeq && item?.id === detail.id) {
							item = { ...item, seen_at: new Date().toISOString() };
						}
					})
					.catch((e) => console.warn('markSeen failed', e));
			}
		} catch (e) {
			if (mine === loadSeq) error = e;
		} finally {
			if (mine === loadSeq) loading = false;
		}
	}

	$effect(() => {
		id;
		untrack(() => void load());
	});

	const apply = (patch: Partial<FeedListingDetail>) => {
		if (item) item = { ...item, ...patch };
	};

	/** The same, but only while the page still shows the ad the action was started on: a rollback
	 *  or an answer that comes after another ad opened is not painted on that one. */
	const applyFor = (forId: number) => (patch: Partial<FeedListingDetail>) => {
		if (item?.id === forId) apply(patch);
	};

	/** The stage, dates and hidden flag were saved on the property: show them without reloading. */
	const applyMark = (mark: Mark) =>
		apply({
			stage: mark.stage,
			stage_label: mark.stage_label,
			viewing_at: mark.viewing_at,
			remind_at: mark.remind_at,
			stage_changed_at: mark.stage_changed_at,
			hidden_at: mark.hidden_at,
			// Hidden by the owner, or still inside a disliked place (the same rule as the list).
			is_hidden: mark.hidden_at !== null || (item?.hidden_by.length ?? 0) > 0
		});

	// "Slėpti" and "Atmesti" are the list card's own actions (lib/listings/actions.ts): saved at
	// once through the same helpers, a refusal leaves the page as it was and says so, and the
	// toast's "Atšaukti" reverses it. The buttons show they are working until the save settles.
	let hiding = $state(false);
	let rejecting = $state(false);
	const hiddenByMe = $derived(item?.hidden_at != null);
	const rejected = $derived(item?.stage === 'rejected');

	// This component is reused when another ad opens (a similar ad's link) while the undo toast is
	// still up (8 s): a mark is painted only while the page still shows the ad it was saved for.
	const applyMarkFor = (forId: number) => (mark: Mark) => {
		if (item?.id === forId) applyMark(mark);
	};

	async function hide() {
		if (!item) return;
		hiding = true;
		try {
			await setHidden(item, !hiddenByMe, applyMarkFor(item.id));
		} finally {
			hiding = false;
		}
	}

	async function reject() {
		if (!item) return;
		rejecting = true;
		try {
			await setRejected(item, rejected, applyMarkFor(item.id));
		} finally {
			rejecting = false;
		}
	}

	const primary = $derived(item?.sources[0]);
	const mapsUrl = $derived(item ? googleMapsUrl(item) : null);
	const hiders = $derived(
		(item?.hidden_by ?? []).map((hid) => ({
			id: hid,
			location: locations.find((l) => l.id === hid)
		}))
	);
	const hits = $derived(readKeywordHits(item?.keyword_hits));

	async function dislike() {
		if (!item) return;
		disliking = true;
		try {
			await dislikePlace(item, {
				onhidden: (loc) => {
					locations = [...locations, loc];
					apply({ is_hidden: true, hidden_by: [...(item?.hidden_by ?? []), loc.id] });
				},
				onundone: () => void load()
			});
		} finally {
			disliking = false;
		}
	}

	// "Ne tas pats objektas": take one source out of this property (the same as "Atskirti" on
	// /duplicates), whatever the number of sources. The server remembers the removal, so the
	// toast's "Atšaukti" puts the source back with one "same" against this ad; no confirm step.
	let separatingId = $state<number | null>(null);

	async function separate(target: FeedSource) {
		if (!item || separatingId !== null) return;
		const keep = item.id;
		separatingId = target.listing_id;
		try {
			// The ad detail does not carry its group's id, so find the group that holds both.
			const cluster = await findClusterWith([keep, target.listing_id]);
			if (!cluster) throw new Error('grupė nerasta, gal ji jau pasikeitė; atnaujinkite puslapį');
			await removeFromCluster(cluster.id, target.listing_id);
			toast.show(`Atskirta: ${target.source_label}. Skelbimas ištrintas nebuvo.`, {
				actionLabel: 'Atšaukti',
				duration: 10000,
				onaction: () => void rejoin(keep, target)
			});
			await load();
		} catch (e) {
			toast.error(`Nepavyko atskirti: ${errorMessage(e)}`);
		} finally {
			separatingId = null;
		}
	}

	async function rejoin(keep: number, target: FeedSource) {
		try {
			await sendVerdict(keep, target.listing_id, 'same');
			toast.success(`Grąžinta: ${target.source_label} vėl laikomas tuo pačiu objektu`);
		} catch (e) {
			toast.error(isConflict(e) ? CONFLICT_TEXT : `Nepavyko grąžinti: ${errorMessage(e)}`);
		}
		// Only reload what is on screen when the owner is still on this ad.
		if (item?.id === keep) await load();
	}

	const facts = $derived(
		item
			? [
					['Tipas', propertyTypeLabel(item.property_type)],
					['Plotas', item.area_sqm ? formatArea(item.area_sqm) : ''],
					['Sklypas', item.plot_area_ares ? formatPlot(item.plot_area_ares) : ''],
					['Paskirtis', item.land_purpose_label],
					['Komunikacijos', item.utility_labels.join(', ')],
					['Kambariai', item.rooms ? String(item.rooms) : ''],
					['Statybos metai', item.year_built ? String(item.year_built) : ''],
					['Vieta', item.address_raw || placeLine(item.city, item.municipality)],
					['Nuo namų', item.home_distance_m !== null ? formatDistance(item.home_distance_m) : ''],
					['Rastas', `${formatDate(item.first_seen_at)} (${formatRelativeDate(item.first_seen_at)})`],
					['Matytas paskutinį kartą', formatDate(item.last_seen_at)]
				].filter(([, value]) => value)
			: []
	);
</script>

<svelte:head>
	<title>{item ? `${item.title} — ` : ''}Skelbimas — NT Paieška</title>
</svelte:head>

<PageHeader
	title={item?.title ?? 'Skelbimas'}
	description={item ? placeLine(item.city, item.municipality) : undefined}
	back={{ href: '/listings', label: 'Visi skelbimai' }}
>
	{#snippet actions()}
		{#if primary}
			<Button
				variant="primary"
				href={primary.source_url}
				target="_blank"
				rel="noopener noreferrer"
				icon="external-link"
			>
				Atidaryti {primary.source_label}
			</Button>
		{/if}
		{#if mapsUrl}
			<Button
				href={mapsUrl}
				target="_blank"
				rel="noopener noreferrer"
				icon="external-link"
				title="Atidaryti vietą Google Maps naujame skirtuke"
			>
				Google Maps
			</Button>
		{/if}
	{/snippet}
</PageHeader>

<div class="page-container pb-12">
	{#if error}
		<ErrorNotice title="Nepavyko užkrauti skelbimo" {error} onretry={load} />
	{:else if loading || !item}
		<div class="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]" aria-busy="true">
			<div class="flex flex-col gap-3">
				<Skeleton variant="block" height="22rem" />
				<Skeleton lines={4} />
			</div>
			<Skeleton variant="block" height="24rem" />
		</div>
	{:else}
		{@const photos = item.photo_urls}
		<!-- Three blocks in reading order: photos, the card (price, facts, my own stage and notes),
		     then the rest. On a laptop the card sits beside the photos and the rest under them;
		     on a phone they stack in that order, so the price comes before the long text. -->
		<div class="grid gap-x-6 gap-y-8 lg:grid-cols-[minmax(0,1fr)_22rem] lg:grid-rows-[auto_1fr]">
			<div class="min-w-0 lg:col-start-1 lg:row-start-1">
				<!-- Photos: hot-linked from the portals, never re-hosted. -->
				<PhotoViewer
					{photos}
					index={photoIndex}
					onstep={stepPhoto}
					title={item.title}
					fit="contain"
					dimmed={!item.is_active}
					onopen={() => (lightboxOpen = true)}
					class="aspect-[4/3] rounded-card border border-line bg-gray-100 md:aspect-[16/10] lg:aspect-[4/3]"
				/>
				{#if photos.length > 1}
					<PhotoStrip {photos} index={photoIndex} onselect={(i) => (photoIndex = i)} />
				{/if}
				<Lightbox {photos} bind:index={photoIndex} bind:open={lightboxOpen} title={item.title} />
			</div>

			<aside class="flex min-w-0 flex-col gap-4 lg:col-start-2 lg:row-span-2 lg:row-start-1 lg:self-start">
				<Card class="flex flex-col gap-4">
					<div class="flex flex-wrap items-center gap-1.5 empty:hidden">
						<Badges {item} />
						{#if item.is_reserved}<Badge tone="warning">Rezervuotas</Badge>{/if}
					</div>

					<div class="flex flex-col gap-1 tabular-nums">
						<p class="flex flex-wrap items-baseline gap-x-2">
							<span class="text-2xl font-semibold">{item.price !== null ? formatPrice(item.price) : 'Kaina nenurodyta'}</span>
							{#if item.price_drop}
								<span class="text-sm text-ink-subtle line-through">{formatPrice(item.price_drop.previous_price)}</span>
							{/if}
						</p>
						{#if item.price_per_sqm}
							<p class="text-sm text-ink-muted">{formatPrice(item.price_per_sqm)}/m²</p>
						{/if}
						<MarketFacts
							daysOnMarket={item.days_on_market}
							priceDropCount={item.price_drop_count}
							priceDropTotalPct={item.price_drop_total_pct}
						/>
					</div>

					{#if !item.is_active}
						<p class="text-sm text-ink-muted">
							Neaktualus{item.inactive_since ? ` nuo ${formatDate(item.inactive_since)}` : ''}{inactiveReasonLabel(item.inactive_reason)
								? `: ${inactiveReasonLabel(item.inactive_reason)}`
								: ''}. Skelbimas nėra ištrintas, jį galite matyti čia.
						</p>
					{/if}

					<dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 border-t border-line pt-4 text-sm">
						{#each facts as [label, value] (label)}
							<dt class="text-ink-subtle">{label}</dt>
							<dd class="text-ink">{value}</dd>
						{/each}
					</dl>

					{#if hits.length}
						<div class="border-t border-line pt-4 text-sm">
							<h3 class="font-medium">Rasti raktažodžiai</h3>
							<ul class="mt-1 text-ink-muted">
								{#each hits as hit, i (i)}
									<li>{hit.label}{hit.weight !== null ? ` (${hit.weight > 0 ? '+' : ''}${formatNumber(hit.weight)})` : ''}</li>
								{/each}
							</ul>
						</div>
					{/if}

					<div class="border-t border-line pt-4">
						<h3 class="text-sm font-medium">Šaltiniai</h3>
						<ul class="mt-1 flex flex-col">
							{#each item.sources as source (source.listing_id)}
								<li class="flex flex-wrap items-center justify-between gap-x-3 py-1.5 text-sm">
									<a
										href={source.source_url}
										target="_blank"
										rel="noopener noreferrer"
										class="inline-flex min-w-0 items-center gap-1 text-brand-700 underline-offset-2 hover:underline"
									>
										{source.source_label}<Icon name="external-link" size={14} />
									</a>
									<span class="shrink-0 text-right tabular-nums text-ink-muted">
										{source.price !== null ? formatPrice(source.price) : ''}
										{#if !source.is_active}<span class="text-ink-subtle"> neaktualus</span>{/if}
									</span>
									{#if source.listing_id !== item.id && macOnlyShown()}
										<div class="-ml-4 basis-full">
											<Button
											variant="quiet"
											loading={separatingId === source.listing_id}
											disabled={separatingId !== null}
											onclick={() => separate(source)}
										>
											Ne tas pats objektas
										</Button>
										</div>
									{/if}
								</li>
							{/each}
						</ul>
					</div>

					{#if item.is_hidden}
						<div class="border-t border-line pt-4 text-sm">
							<h3 class="font-medium">Kodėl paslėptas</h3>
							<p class="mt-1 text-ink-muted">Skelbimas patenka į nemėgstamą vietą:</p>
							<ul class="mt-1 text-ink">
								{#each hiders as hider (hider.id)}
									<li>
										{hider.location
											? `${hider.location.label || 'Be pavadinimo'}, spindulys ${formatDistance(hider.location.radius_m)}`
											: `Vieta Nr. ${hider.id}`}
									</li>
								{/each}
							</ul>
							{#if macOnlyShown()}<a href="/locations" class="mt-1 inline-block text-brand-700 underline underline-offset-2">Tvarkyti nemėgstamas vietas</a>{/if}
						</div>
					{/if}

					<!-- My own side of this property: where it stands in the viewing process. -->
					<div class="flex flex-col gap-3 border-t border-line pt-4">
						<div class="flex items-baseline justify-between gap-2">
							<h3 class="text-sm font-medium">Mano eiga</h3>
							<a
								href="/progress"
								class="-my-3 py-3 text-xs text-ink-muted underline underline-offset-2 hover:text-ink"
							>
								Visa eiga
							</a>
						</div>
						<StageSelect
							listingId={item.id}
							stage={item.stage}
							stageLabel={item.stage_label}
							onsaved={applyMarkFor(item.id)}
						/>
						<ViewingFields
							listingId={item.id}
							viewingAt={item.viewing_at}
							remindAt={item.remind_at}
							onsaved={applyMarkFor(item.id)}
						/>
					</div>

					<div class="border-t border-line pt-4">
						<!-- The one way in to the note: this link (the pattern of "Visa eiga" above). -->
						<div class="flex items-baseline justify-between gap-2">
							<h3 class="text-sm font-medium">Pastaba</h3>
							<button
								type="button"
								onclick={() => (noteOpen = true)}
								class="-mx-2 -my-3 min-w-10 px-2 py-3 text-right text-xs text-ink-muted underline underline-offset-2 hover:text-ink"
							>
								{item.note ? 'Keisti' : 'Rašyti'}
							</button>
						</div>
						{#if item.note}
							<p class="mt-1 whitespace-pre-line text-sm">{item.note}</p>
						{:else}
							<p class="mt-1 text-sm text-ink-muted">Pastabos nėra.</p>
						{/if}
					</div>

					<!-- Two equal columns, so the rows wrap evenly: the four everyday actions as pairs, the
					     two longer ones on a row of their own. -->
					<div class="grid grid-cols-2 gap-2 border-t border-line pt-4 md:grid-cols-4 lg:grid-cols-2 [&>*]:w-full">
						<Button
							variant={item.is_favourite ? 'secondary' : 'quiet'}
							icon="star"
							aria-pressed={item.is_favourite}
							onclick={() => item && toggleFavourite(item, applyFor(item.id))}
						>
							{item.is_favourite ? 'Mėgstamas' : 'Pamėgti'}
						</Button>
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
						<CompareToggle listingId={item.id} />
						<Button
							variant="quiet"
							icon="map-pin"
							class="col-span-2"
							loading={disliking}
							disabled={item.location_precision === 'city' || item.location_precision === ''}
							onclick={dislike}
						>
							Nepatinka ši vieta
						</Button>
						{#if macOnlyShown()}<div class="col-span-2 [&>*]:w-full"><PrintLink id={item.id} /></div>{/if}
					</div>
					{#if item.location_precision === 'city' || item.location_precision === ''}
						<p class="text-xs text-ink-subtle">
							Vieta tik miesto lygio, todėl zonos čia žymėti negalima. Nemėgstamas vietas galima
							pridėti skiltyje „Nemėgstamos vietos“.
						</p>
					{/if}
				</Card>
			</aside>

			<!-- The ad's own text first, then what to compare it with, then how it changed. -->
			<div class="flex min-w-0 flex-col gap-8 lg:col-start-1 lg:row-start-2">
				<section aria-labelledby="desc-title">
					<h2 id="desc-title" class="text-lg font-semibold">Aprašymas</h2>
					{#if item.description.trim()}
						<p class="mt-2 max-w-prose whitespace-pre-line text-base">{item.description.trim()}</p>
					{:else}
						<p class="mt-2 text-sm text-ink-muted">Aprašymo skelbime nėra.</p>
					{/if}
				</section>

				<MarketContext listingId={item.id} />
				<SimilarAds listingId={item.id} />

				<PriceHistory steps={item.price_history} />

				<ChangeLog changes={item.change_history} />
			</div>
		</div>
	{/if}
</div>

<NoteDialog
	bind:open={noteOpen}
	title={item?.title ?? ''}
	note={item?.note ?? ''}
	onsave={async (note) => {
		if (item) await saveNote(item, note, applyFor(item.id));
	}}
/>

<!-- Last on the page: the tray pins to the bottom and covers content, never another bar. -->
<CompareTray />
