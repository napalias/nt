<script lang="ts">
	// Print sheet for one ad: one or two A4 pages to take to a viewing. On screen it is a paper
	// preview with one primary action ("Spausdinti"); on paper the app's header, toasts and the
	// toolbar are hidden by the print rules in <svelte:head> below (they are removed again when
	// the owner leaves this route, so no other page loses its navigation).
	import { untrack } from 'svelte';
	import { page } from '$app/stores';
	import { getListing, type FeedListingDetail } from '$lib/api/app';
	import { readKeywordHits } from '$lib/listings/keywords';
	import { placeLine, propertyTypeLabel } from '$lib/listings/labels';
	import {
		Button,
		ErrorNotice,
		Skeleton,
		formatArea,
		formatDate,
		formatDistance,
		formatNumber,
		formatPlot,
		formatPrice
	} from '$lib/ui';

	let item = $state<FeedListingDetail | null>(null);
	let loading = $state(true);
	let error = $state<unknown>(null);
	let photoFailed = $state(false);

	const id = $derived(Number($page.params.id));

	async function load() {
		loading = true;
		error = null;
		try {
			item = await getListing(id);
			photoFailed = false;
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

	const hits = $derived(readKeywordHits(item?.keyword_hits));
	const photo = $derived(item?.photo_urls[0]);

	/** "160 000 € (2026-10-01) → 150 000 € (2026-11-12)": oldest first, one line. */
	const historyLine = $derived.by(() => {
		if (!item) return '';
		const steps = [...item.price_history].reverse();
		if (!steps.length) return 'Kaina nesikeitė nuo tada, kai skelbimas rastas.';
		const parts: string[] = [];
		steps.forEach((step, i) => {
			if (i === 0 && step.old_price !== null) {
				parts.push(formatPrice(step.old_price));
			}
			if (step.new_price !== null) {
				parts.push(`${formatPrice(step.new_price)} (${formatDate(step.changed_at)})`);
			}
		});
		const total = item.price_drop_total_pct;
		return parts.join(' → ') + (total ? `; iš viso −${formatNumber(total)} %` : '');
	});

	const perUnit = $derived.by(() => {
		if (!item?.price) return '';
		if (item.property_type === 'plot') {
			return item.plot_area_ares ? `${formatPrice(item.price / item.plot_area_ares)} už arą` : '';
		}
		return item.price_per_sqm ? `${formatPrice(item.price_per_sqm)} už m²` : '';
	});

	const facts = $derived(
		item
			? [
					['Tipas', propertyTypeLabel(item.property_type)],
					['Gyvenamasis plotas', item.area_sqm ? formatArea(item.area_sqm) : ''],
					['Sklypas', item.plot_area_ares ? formatPlot(item.plot_area_ares) : ''],
					['Paskirtis', item.land_purpose_label],
					['Komunikacijos', item.utility_labels.join(', ')],
					['Kambariai', item.rooms ? String(item.rooms) : ''],
					['Statybos metai', item.year_built ? String(item.year_built) : ''],
					['Atstumas nuo namų', item.home_distance_m !== null ? formatDistance(item.home_distance_m) : ''],
					['Rastas', formatDate(item.first_seen_at)],
					['Dienos rinkoje', String(item.days_on_market)],
					['Rezervuotas', item.is_reserved ? 'Taip' : ''],
					['Neaktualus', item.is_active ? '' : 'Taip']
				].filter(([, value]) => value)
			: []
	);

	// Neutral prompts for a walk-through; nothing here is about this particular house.
	const checklist = [
		['Stogas', 'danga, latakai'],
		['Pamatai', 'įtrūkimai, drėgmė'],
		['Šildymas', 'katilas, radiatoriai'],
		['Vanduo', 'šulinys ar vandentiekis'],
		['Nuotekos', 'kanalizacija ar kauptuvas'],
		['Sklypo ribos', 'tvora, ženklai'],
		['Privažiavimas', 'kelio danga, žiema'],
		['Dokumentai', 'nuosavybė, planai']
	];

	/** The address, and the place after it unless the address already names it. */
	const where = $derived.by(() => {
		if (!item) return '';
		const place = placeLine(item.city, item.municipality);
		const address = item.address_raw;
		const named = item.city && address.toLowerCase().includes(item.city.toLowerCase());
		return [address, named ? '' : place].filter(Boolean).join(' · ');
	});

	// Eight fit under a typical sheet on page 1; a long note or many keyword hits push them over.
	const RULED_LINES = 8;
</script>

<svelte:head>
	<title>{item ? `${item.title} — ` : ''}Spausdinimo lapas — NT Paieška</title>
	{@html `<style>
		@page { size: A4; margin: 14mm; }
		@media print {
			html, body { background: #fff !important; }
			header, a[href="#content"], [aria-live] { display: none !important; }
		}
	</style>`}
</svelte:head>

<div class="page-container py-4 sm:py-6 print:max-w-none print:p-0">
	<div class="mx-auto flex max-w-[210mm] items-center justify-between gap-3 pb-3 print:hidden">
		<a href="/listings/{id}" class="text-sm text-ink-muted underline-offset-2 hover:text-ink hover:underline">
			← Atgal į skelbimą
		</a>
		<Button variant="primary" disabled={!item} onclick={() => window.print()}>Spausdinti</Button>
	</div>

	{#if error}
		<div class="mx-auto max-w-[210mm]">
			<ErrorNotice title="Nepavyko užkrauti skelbimo" {error} onretry={load} />
		</div>
	{:else if loading || !item}
		<div class="mx-auto max-w-[210mm] rounded-card border border-line bg-surface p-[14mm]" aria-busy="true">
			<Skeleton lines={6} />
		</div>
	{:else}
		<article
			class="mx-auto max-w-[210mm] rounded-card border border-line bg-surface p-[14mm] text-ink print:rounded-none print:border-0 print:p-0"
		>
			<div class="flex items-start gap-5">
				<div class="min-w-0 flex-1">
					<h1 class="text-2xl font-semibold leading-tight tracking-tight">{item.title}</h1>
					<p class="mt-1 text-sm text-ink-muted">{where}</p>

					<p class="mt-4 flex flex-wrap items-baseline gap-x-3 tabular-nums">
						<span class="text-3xl font-semibold tracking-tight">
							{item.price !== null ? formatPrice(item.price) : 'Kaina nenurodyta'}
						</span>
						{#if perUnit}<span class="text-sm text-ink-muted">{perUnit}</span>{/if}
					</p>
					<p class="mt-1 text-sm tabular-nums text-ink-muted">{historyLine}</p>
				</div>

				{#if photo && !photoFailed}
					<!-- First photo only, hot-linked from the portal (never re-hosted), small. -->
					<img
						src={photo}
						alt=""
						onerror={() => (photoFailed = true)}
						class="h-[36mm] w-[48mm] shrink-0 rounded-control border border-line object-cover"
					/>
				{/if}
			</div>

			<section class="mt-6 grid grid-cols-[auto_minmax(0,1fr)_auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm max-sm:grid-cols-[auto_minmax(0,1fr)]" aria-label="Pagrindiniai faktai">
				{#each facts as [label, value] (label)}
					<span class="text-ink-muted">{label}</span>
					<span class="font-medium">{value}</span>
				{/each}
			</section>

			{#if hits.length}
				<section class="mt-5 text-sm" aria-labelledby="hits">
					<h2 id="hits" class="font-semibold">Rasti raktažodžiai</h2>
					<p class="mt-0.5 text-ink-muted">
						{hits.map((hit) => hit.label).join(', ')}
					</p>
				</section>
			{/if}

			{#if item.stage_label || item.viewing_at || item.note}
				<section class="mt-5 text-sm" aria-labelledby="mine">
					<h2 id="mine" class="font-semibold">Mano žymos</h2>
					{#if item.stage_label || item.viewing_at}
						<p class="mt-0.5 text-ink-muted">
							{[
								item.stage_label ? `Etapas: ${item.stage_label}` : '',
								item.viewing_at ? `Apžiūra: ${formatDate(item.viewing_at)}` : ''
							]
								.filter(Boolean)
								.join(' · ')}
						</p>
					{/if}
					{#if item.note}
						<p class="mt-0.5 whitespace-pre-line">{item.note}</p>
					{/if}
				</section>
			{/if}

			<section class="mt-5 text-sm" aria-labelledby="link">
				<h2 id="link" class="font-semibold">Skelbimas</h2>
				{#each item.sources as source (source.listing_id)}
					<p class="mt-0.5 break-all">
						<span class="text-ink-muted">{source.source_label}:</span>
						{source.source_url}
					</p>
				{/each}
			</section>

			<section class="mt-7 break-inside-avoid" aria-labelledby="check">
				<h2 id="check" class="text-base font-semibold">Ką pažiūrėti</h2>
				<ul class="mt-2 grid grid-cols-2 gap-x-6 gap-y-2 text-sm">
					{#each checklist as [name, hint] (name)}
						<li class="flex items-start gap-2">
							<span class="mt-0.5 size-3.5 shrink-0 border border-ink" aria-hidden="true"></span>
							<span><span class="font-medium">{name}</span> <span class="text-ink-muted">· {hint}</span></span>
						</li>
					{/each}
				</ul>
			</section>

			<!-- The lines may run onto the second page; the heading stays with its first line. -->
			<section class="mt-7" aria-labelledby="notes">
				<h2 id="notes" class="break-after-avoid text-base font-semibold">Apžiūros pastabos</h2>
				<div class="mt-1">
					{#each Array(RULED_LINES) as _, i (i)}
						<div class="break-inside-avoid border-b border-ink-subtle" style="height: 9mm"></div>
					{/each}
				</div>
			</section>
		</article>
	{/if}
</div>
