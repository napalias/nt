<script lang="ts">
	import { untrack } from 'svelte';
	import { page } from '$app/stores';
	import {
		getDislikedLocations,
		getListing,
		markSeen,
		type DislikedLocation,
		type FeedListingDetail,
		type FeedSource
	} from '$lib/api/app';
	import { sendVerdict } from '$lib/api/dedup';
	import { errorMessage } from '$lib/api/http';
	import { dislikePlace, saveNote, toggleFavourite } from '$lib/listings/actions';
	import Badges from '$lib/listings/Badges.svelte';
	import { inactiveReasonLabel, placeLine, propertyTypeLabel } from '$lib/listings/labels';
	import { readKeywordHits } from '$lib/listings/keywords';
	import NoteDialog from '$lib/listings/NoteDialog.svelte';
	import {
		Button,
		Card,
		ConfirmDialog,
		cx,
		ErrorNotice,
		Icon,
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
	let noteOpen = $state(false);
	let disliking = $state(false);

	const id = $derived(Number($page.params.id));

	async function load() {
		loading = true;
		error = null;
		try {
			const [detail, places] = await Promise.all([getListing(id), getDislikedLocations(true)]);
			item = detail;
			locations = places;
			photoIndex = 0;
			// Opening an ad's page counts as seeing it.
			if (!detail.seen_at) {
				markSeen([detail.id])
					.then(() => item && (item = { ...item, seen_at: new Date().toISOString() }))
					.catch((e) => console.warn('markSeen failed', e));
			}
		} catch (e) {
			error = e;
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		id;
		untrack(() => void load());
	});

	const apply = (patch: Partial<FeedListingDetail>) => {
		if (item) item = { ...item, ...patch };
	};

	const primary = $derived(item?.sources[0]);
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
	// /duplicates). It is recorded as different from every other source, so it stays out.
	let separateTarget = $state<FeedSource | null>(null);
	let separateOpen = $state(false);

	function askSeparate(source: FeedSource) {
		separateTarget = source;
		separateOpen = true;
	}

	async function separate() {
		const target = separateTarget;
		if (!item || !target) return;
		const rest = item.sources.filter((s) => s.listing_id !== target.listing_id);
		for (const other of rest) await sendVerdict(other.listing_id, target.listing_id, 'different');
		const message = `Atskirta: ${target.source_label}. Skelbimas ištrintas nebuvo.`;
		// Undo needs the server to accept "same" against every other source; it refuses that
		// when two or more remain, so only a property of two ads offers it.
		if (rest.length === 1) toast.show(message, { actionLabel: 'Atšaukti', onaction: () => void rejoin(rest, target) });
		else toast.show(message);
		await load();
	}

	async function rejoin(rest: FeedSource[], target: FeedSource) {
		try {
			for (const other of rest) await sendVerdict(other.listing_id, target.listing_id, 'same');
			toast.success(`Grąžinta: ${target.source_label} vėl laikomas tuo pačiu objektu`);
		} catch (e) {
			toast.error(`Nepavyko grąžinti: ${errorMessage(e)}`);
		}
		await load();
	}

	/** Change of a price step in percent, signed, for the history list. */
	function change(oldPrice: number | null, newPrice: number | null): string {
		if (oldPrice === null || newPrice === null || oldPrice === 0) return '';
		const p = ((newPrice - oldPrice) / oldPrice) * 100;
		return `${p < 0 ? '−' : '+'}${formatNumber(Math.abs(Math.round(p * 10) / 10))} %`;
	}

	const facts = $derived(
		item
			? [
					['Tipas', propertyTypeLabel(item.property_type)],
					['Plotas', item.area_sqm ? formatArea(item.area_sqm) : ''],
					['Sklypas', item.plot_area_ares ? formatPlot(item.plot_area_ares) : ''],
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
		<div class="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
			<div class="min-w-0">
				<!-- Photos: hot-linked from the portals, never re-hosted. -->
				<div class="relative aspect-[4/3] overflow-hidden rounded-card border border-line bg-gray-100">
					{#if photos.length}
						<img
							src={photos[photoIndex]}
							alt="{item.title}, nuotrauka {photoIndex + 1} iš {photos.length}"
							class={cx('size-full object-contain', !item.is_active && 'opacity-60')}
						/>
					{:else}
						<p class="flex size-full items-center justify-center text-sm text-ink-subtle">Nėra nuotraukų</p>
					{/if}
				</div>
				{#if photos.length > 1}
					<ul class="mt-2 flex gap-2 overflow-x-auto pb-1" aria-label="Nuotraukos">
						{#each photos as photo, i (i)}
							<li class="shrink-0">
								<button
									type="button"
									aria-label="Nuotrauka {i + 1}"
									aria-current={i === photoIndex ? 'true' : undefined}
									onclick={() => (photoIndex = i)}
									class={cx(
										'block h-14 w-[4.5rem] overflow-hidden rounded-control border bg-gray-100',
										i === photoIndex ? 'border-brand-600 ring-1 ring-brand-600' : 'border-line hover:border-line-strong'
									)}
								>
									<img src={photo} alt="" loading="lazy" class="size-full object-cover" />
								</button>
							</li>
						{/each}
					</ul>
				{/if}

				<section class="mt-8" aria-labelledby="desc-title">
					<h2 id="desc-title" class="text-lg font-semibold">Aprašymas</h2>
					{#if item.description.trim()}
						<p class="mt-2 max-w-prose whitespace-pre-line text-base">{item.description.trim()}</p>
					{:else}
						<p class="mt-2 text-sm text-ink-muted">Aprašymo skelbime nėra.</p>
					{/if}
				</section>

				<section class="mt-8" aria-labelledby="history-title">
					<h2 id="history-title" class="text-lg font-semibold">Kainos istorija</h2>
					{#if item.price_history.length}
						<table class="mt-2 w-full max-w-prose text-sm tabular-nums">
							<thead class="text-left text-xs text-ink-subtle">
								<tr>
									<th class="py-1 pr-4 font-medium">Data</th>
									<th class="py-1 pr-4 font-medium">Buvo</th>
									<th class="py-1 pr-4 font-medium">Tapo</th>
									<th class="py-1 text-right font-medium">Pokytis</th>
								</tr>
							</thead>
							<tbody>
								{#each item.price_history as step, i (i)}
									<tr class="border-t border-line">
										<td class="py-2 pr-4">{formatDate(step.changed_at)}</td>
										<td class="py-2 pr-4 text-ink-muted">{step.old_price !== null ? formatPrice(step.old_price) : '—'}</td>
										<td class="py-2 pr-4">{step.new_price !== null ? formatPrice(step.new_price) : '—'}</td>
										<td class="py-2 text-right text-ink-muted">{change(step.old_price, step.new_price)}</td>
									</tr>
								{/each}
							</tbody>
						</table>
					{:else}
						<p class="mt-2 text-sm text-ink-muted">Kaina nesikeitė nuo tada, kai skelbimas rastas.</p>
					{/if}
				</section>
			</div>

			<aside class="flex flex-col gap-4 lg:self-start">
				<Card class="flex flex-col gap-4">
					<div class="flex flex-wrap items-center gap-1.5 empty:hidden">
						<Badges {item} />
					</div>

					<div class="tabular-nums">
						<p class="flex flex-wrap items-baseline gap-x-2">
							<span class="text-2xl font-semibold">{item.price !== null ? formatPrice(item.price) : 'Kaina nenurodyta'}</span>
							{#if item.price_drop}
								<span class="text-sm text-ink-subtle line-through">{formatPrice(item.price_drop.previous_price)}</span>
							{/if}
						</p>
						{#if item.price_per_sqm}
							<p class="text-sm text-ink-muted">{formatPrice(item.price_per_sqm)}/m²</p>
						{/if}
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
									{#if source.listing_id !== item.id}
										<div class="-ml-4 basis-full">
											<Button variant="quiet" onclick={() => askSeparate(source)}>Ne tas pats objektas</Button>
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
							<a href="/locations" class="mt-1 inline-block text-brand-700 underline underline-offset-2">Tvarkyti nemėgstamas vietas</a>
						</div>
					{/if}

					<div class="border-t border-line pt-4">
						<h3 class="text-sm font-medium">Pastaba</h3>
						{#if item.note}
							<p class="mt-1 whitespace-pre-line text-sm">{item.note}</p>
						{:else}
							<p class="mt-1 text-sm text-ink-muted">Pastabos nėra.</p>
						{/if}
					</div>

					<div class="flex flex-wrap gap-2 border-t border-line pt-4">
						<Button
							variant={item.is_favourite ? 'secondary' : 'quiet'}
							icon="star"
							aria-pressed={item.is_favourite}
							onclick={() => item && toggleFavourite(item, apply)}
						>
							{item.is_favourite ? 'Mėgstamas' : 'Pamėgti'}
						</Button>
						<Button variant="quiet" onclick={() => (noteOpen = true)}>{item.note ? 'Keisti pastabą' : 'Pastaba'}</Button>
						<Button
							variant="quiet"
							icon="map-pin"
							loading={disliking}
							disabled={item.location_precision === 'city' || item.location_precision === ''}
							onclick={dislike}
						>
							Nepatinka ši vieta
						</Button>
					</div>
					{#if item.location_precision === 'city' || item.location_precision === ''}
						<p class="text-xs text-ink-subtle">
							Vieta tik miesto lygio, todėl zonos čia žymėti negalima. Nemėgstamas vietas galima
							pridėti skiltyje „Nemėgstamos vietos“.
						</p>
					{/if}
				</Card>
			</aside>
		</div>
	{/if}
</div>

<ConfirmDialog
	bind:open={separateOpen}
	title="Atskirti šį skelbimą?"
	message="{separateTarget?.source_label ?? 'Šis skelbimas'} bus laikomas kitu objektu ir nebebus rodomas kartu su šiuo. Skelbimas nebus ištrintas. {(item?.sources.length ?? 0) > 2
		? 'Šio sprendimo atšaukti nebus galima.'
		: 'Pasikeitus nuomonei, sprendimą galėsite atšaukti iš karto po to.'}"
	confirmLabel="Atskirti"
	onconfirm={separate}
/>

<NoteDialog
	bind:open={noteOpen}
	title={item?.title ?? ''}
	note={item?.note ?? ''}
	onsave={async (note) => {
		if (item) await saveNote(item, note, apply);
	}}
/>
