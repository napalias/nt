<script lang="ts">
	import { getMarketContext, type MarketContext, type MarketVerdict } from '$lib/api/market';
	import { Card, ErrorNotice, Skeleton, formatNumber, plural } from '$lib/ui';

	interface Props {
		/** The ad to put in context. Changing it loads the new answer. */
		listingId: number;
	}

	let { listingId }: Props = $props();

	let data = $state<MarketContext | null>(null);
	let loading = $state(true);
	let error = $state<unknown>(undefined);
	// Only the newest request may write: a slow answer for the previous ad must not show.
	let latest = 0;

	async function load(id: number) {
		const mine = ++latest;
		loading = true;
		error = undefined;
		try {
			const answer = await getMarketContext(id);
			if (mine === latest) data = answer;
		} catch (e) {
			if (mine === latest) error = e;
		} finally {
			if (mine === latest) loading = false;
		}
	}

	$effect(() => {
		load(listingId);
	});

	const VERDICT: Record<MarketVerdict, string> = {
		cheaper: 'Pigiau už panašius',
		similar: 'Panašiai kaip panašūs',
		dearer: 'Brangiau už panašius'
	};

	/** 2000 -> "2 000 €/m²": a price per size, whole numbers, the unit as the server named it. */
	const perUnit = (value: number | null, unit: string) =>
		value === null ? '' : `${formatNumber(Math.round(value))} ${unit}`;

	function differenceLine(d: MarketContext): string {
		if (d.difference_pct === null) return '';
		const size = formatNumber(Math.abs(d.difference_pct));
		if (d.verdict === 'cheaper') return `${size} % žemiau medianos`;
		if (d.verdict === 'dearer') return `${size} % aukščiau medianos`;
		return `${d.difference_pct > 0 ? '+' : d.difference_pct < 0 ? '−' : ''}${size} % nuo medianos`;
	}

	const ads = (n: number) => plural(n, 'skelbimas', 'skelbimai', 'skelbimų');
</script>

<section aria-labelledby="market-context-title" aria-busy={loading}>
	<Card>
		<h2 id="market-context-title" class="text-lg font-semibold text-ink">
			Kaina tarp panašių skelbimų
		</h2>

		{#if loading && !data}
			<div class="mt-4 flex flex-col gap-4" aria-label="Kraunama">
				<Skeleton height="1.75rem" width="55%" />
				<div class="grid grid-cols-2 gap-4 sm:grid-cols-4">
					{#each Array(4) as _}
						<Skeleton height="2.5rem" />
					{/each}
				</div>
				<Skeleton lines={2} />
			</div>
		{:else if error !== undefined}
			<ErrorNotice
				class="mt-4"
				title="Nepavyko užkrauti kainos palyginimo"
				{error}
				onretry={() => load(listingId)}
			/>
		{:else if data}
			{@const d = data}
			{#if d.status === 'ok' && d.verdict}
				<p class="mt-3 flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
					<span class="text-lg font-semibold text-ink">{VERDICT[d.verdict]}</span>
					<span class="text-sm tabular-nums text-ink-muted">{differenceLine(d)}</span>
				</p>
				<dl class="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-4">
					<div>
						<dt class="text-xs text-ink-subtle">Šis skelbimas</dt>
						<dd class="mt-0.5 text-base font-semibold tabular-nums text-ink">
							{perUnit(d.value, d.unit)}
						</dd>
					</div>
					<div>
						<dt class="text-xs text-ink-subtle">Panašių mediana</dt>
						<dd class="mt-0.5 text-base font-semibold tabular-nums text-ink">
							{perUnit(d.median, d.unit)}
						</dd>
					</div>
					<div>
						<dt class="text-xs text-ink-subtle">Vidurinė pusė panašių</dt>
						<dd class="mt-0.5 text-base tabular-nums text-ink">
							{formatNumber(Math.round(d.q1 ?? 0))}–{perUnit(d.q3, d.unit)}
						</dd>
					</div>
					<div>
						<dt class="text-xs text-ink-subtle">Palyginta su</dt>
						<dd class="mt-0.5 text-base tabular-nums text-ink">
							{d.sample_size} {ads(d.sample_size)}
						</dd>
					</div>
				</dl>
			{:else if d.status === 'not_enough'}
				<p class="mt-3 text-base font-medium text-ink">Nepakanka panašių skelbimų</p>
				<p class="mt-1 text-sm tabular-nums text-ink-muted">
					Rasta {d.sample_size}, palyginimui reikia bent {d.min_sample}.
				</p>
			{:else}
				<p class="mt-3 text-base font-medium text-ink">Palyginti nepavyksta</p>
				<p class="mt-1 text-sm text-ink-muted">{d.reason_text}</p>
			{/if}

			<div class="mt-4 flex flex-col gap-1 text-xs text-ink-subtle">
				{#if d.status !== 'cannot_compare'}<p>{d.rule.text}</p>{/if}
				{#each d.notes as note}
					<p>{note}</p>
				{/each}
			</div>
		{/if}
	</Card>
</section>
