<script lang="ts">
	import { errorMessage } from '$lib/api/http';
	import { runScansNow, type ManualScan, type SourceHealth } from '$lib/api/scrapes';
	import { Badge, Button, Card, cx, formatRelativeDate, plural, toast } from '$lib/ui';
	import { propertyTypeLabel, sessionStatus, sourceHealth, sourceStateLabel } from './labels';
	import { formatClock, formatDateTime, formatDayClock, formatUntil } from './time';

	interface Props {
		rows: SourceHealth[];
		/** The page's clock, so relative times stay current. */
		now: Date;
		/** Where "history of this source" goes. */
		historyHref: (spider: string) => string;
		/** A scan was started by hand: reload what it changes. */
		onstarted?: () => void | Promise<void>;
	}

	let { rows, now, historyHref, onstarted }: Props = $props();

	// A source that is off or not built is not a failure: it goes in a quiet list below.
	const active = $derived(rows.filter((r) => r.enabled && r.state === 'scheduled'));
	const inactive = $derived(rows.filter((r) => !(r.enabled && r.state === 'scheduled')));

	let expanded = $state<Record<string, boolean>>({});

	/** "Bandys po 12 min." for a queued retry, "Nebandys iki 14:05" while backing off, else ''. */
	function retryText(row: SourceHealth): string {
		if (row.next_retry_at) return `Bandys ${formatUntil(row.next_retry_at, now)}`;
		if (row.backoff_until && new Date(row.backoff_until).getTime() > now.getTime()) {
			return `Nebandys iki ${formatClock(row.backoff_until, now)}`;
		}
		return '';
	}

	interface Next {
		text: string;
		/** A second, quieter line ("po 8 val."), or ''. */
		sub: string;
		/** The moment, for the tooltip. */
		at: string | null;
		/** Running or waiting: no second scan can be started. */
		busy: boolean;
	}

	/** What comes next for the source, most pressing first. */
	function nextText(row: SourceHealth): Next {
		if (row.running_since) {
			return { text: 'Vyksta dabar', sub: '', at: row.running_since, busy: true };
		}
		if (row.manual_queued_at) {
			return { text: 'Eilėje', sub: '', at: row.manual_queued_at, busy: true };
		}
		const retry = retryText(row);
		if (retry) {
			return { text: retry, sub: '', at: row.next_retry_at ?? row.backoff_until, busy: false };
		}
		if (row.next_scan_at) {
			return {
				text: formatDayClock(row.next_scan_at, now),
				sub: formatUntil(row.next_scan_at, now),
				at: row.next_scan_at,
				busy: false
			};
		}
		return { text: '—', sub: '', at: null, busy: false };
	}

	// --- "Skenuoti dabar" ---

	/** Sources whose start request is on its way ('*' = all of them). */
	let starting = $state<Set<string>>(new Set());

	const SKIP_TEXT: Record<string, string> = {
		running: 'jau vyksta',
		queued: 'jau eilėje',
		not_scheduled: 'išjungtas'
	};

	function report(results: ManualScan[]) {
		const queued = results.filter((r) => r.queued);
		const skipped = results.filter((r) => !r.queued);
		if (results.length === 1) {
			const [r] = results;
			if (r.queued) toast.success(`${r.label}: nuskaitymas paleistas.`);
			else toast.show(`${r.label}: ${SKIP_TEXT[r.skipped] ?? 'nepaleista'}.`);
			return;
		}
		if (queued.length > 0) {
			toast.success(
				`Paleista ${queued.length} ${plural(queued.length, 'šaltinis', 'šaltiniai', 'šaltinių')}.` +
					(skipped.length > 0 ? ` ${skipped.length} jau vyksta arba eilėje.` : '')
			);
		} else {
			toast.show('Visi šaltiniai jau vyksta arba laukia eilėje.');
		}
	}

	async function start(spider?: string) {
		const key = spider ?? '*';
		starting = new Set([...starting, key]);
		try {
			report(await runScansNow(spider));
			await onstarted?.();
		} catch (e) {
			toast.error(`Nepavyko paleisti: ${errorMessage(e)}`);
		} finally {
			const next = new Set(starting);
			next.delete(key);
			starting = next;
		}
	}

	const allBusy = $derived(active.length > 0 && active.every((r) => nextText(r).busy));

	// A table from xl up: nine columns do not fit narrower screens, where each row is a card.
	const COLUMNS =
		'xl:grid xl:grid-cols-[minmax(7rem,1.1fr)_8rem_6.5rem_6.5rem_4.5rem_9rem_minmax(9rem,2fr)_7.5rem] xl:gap-x-3';
	const label = 'text-xs text-ink-subtle xl:hidden';
</script>

<section aria-labelledby="health-title">
	<div class="flex flex-wrap items-center justify-between gap-3">
		<h2 id="health-title" class="text-lg font-semibold text-ink">Šaltiniai</h2>
		{#if active.length > 0}
			<Button
				size="sm"
				icon="refresh"
				loading={starting.has('*')}
				disabled={allBusy}
				title={allBusy ? 'Visi šaltiniai jau vyksta arba laukia eilėje' : undefined}
				onclick={() => start()}
			>
				Skenuoti visus
			</Button>
		{/if}
	</div>

	<Card padding="none" class="mt-3">
		<!-- Column headers: only where the rows are a table (lg and up). -->
		<div
			class={cx(
				COLUMNS,
				'hidden items-end border-b border-line px-5 py-2 text-xs font-medium text-ink-subtle'
			)}
			aria-hidden="true"
		>
			<span>Šaltinis</span>
			<span>Būklė</span>
			<span>Paskutinis</span>
			<span>Sėkmingas</span>
			<span>Nesėkmės</span>
			<span>Kitas nuskaitymas</span>
			<span>Paskutinė klaida</span>
			<span class="sr-only">Veiksmai</span>
		</div>

		{#if active.length === 0}
			<p class="p-4 text-sm text-ink-muted sm:p-5">Nė vienas šaltinis dabar nėra įjungtas.</p>
		{:else}
			<ul class="divide-y divide-line">
				{#each active as row (row.spider)}
					{@const session = sessionStatus(row.session_status)}
					{@const next = nextText(row)}
					{@const state = sourceHealth(row.health, row.health_label, row.open_attention)}
					<li class={cx(COLUMNS, 'flex flex-col gap-3 px-4 py-4 sm:px-5 xl:items-start xl:gap-y-0')}>
						<div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 xl:contents">
							<div class="min-w-0">
								<a
									href={historyHref(row.spider)}
									class="text-sm font-medium text-ink underline-offset-2 hover:underline"
								>
									{row.label}
								</a>
								{#if session}
									<div class="mt-1 flex flex-wrap items-center gap-1.5">
										<Badge tone={session.tone}>Sesija: {session.label.toLowerCase()}</Badge>
									</div>
								{/if}
							</div>
							<div class="flex flex-col items-start gap-1 xl:pt-0.5">
								<Badge tone={state.tone}>{state.label}</Badge>
								{#if row.open_attention > 0}
									<!-- The way to the item and its steps, at the top of the page. The padding makes
									     it a 40 px target; the negative margin keeps the layout of a 16 px line. -->
									<a
										href="#attention-{row.spider}"
										class="-my-3 inline-block py-3 text-xs font-medium text-status-warning underline underline-offset-2 hover:brightness-90"
									>
										{row.open_attention} laukia
									</a>
								{/if}
							</div>
						</div>

						<dl class="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-4 xl:contents">
							<div class="xl:pt-0.5">
								<dt class={label}>Paskutinis nuskaitymas</dt>
								<dd class="text-sm text-ink" title={formatDateTime(row.last_run_at)}>
									{row.last_run_at ? formatRelativeDate(row.last_run_at, now) : '—'}
								</dd>
							</div>
							<div class="xl:pt-0.5">
								<dt class={label}>Paskutinis sėkmingas</dt>
								<dd class="text-sm text-ink" title={formatDateTime(row.last_ok_at)}>
									{row.last_ok_at ? formatRelativeDate(row.last_ok_at, now) : '—'}
								</dd>
							</div>
							<div class="xl:pt-0.5">
								<dt class={label}>Nesėkmės iš eilės</dt>
								<dd
									class={cx(
										'text-sm tabular-nums',
										row.consecutive_failures > 0 ? 'font-medium text-status-error' : 'text-ink'
									)}
								>
									{row.consecutive_failures}
								</dd>
							</div>
							<div class="xl:pt-0.5">
								<dt class={label}>Kitas nuskaitymas</dt>
								<dd class="text-sm" title={formatDateTime(next.at)}>
									{#if next.busy}
										<Badge tone="new">{next.text}</Badge>
									{:else}
										<span class="block text-ink">{next.text}</span>
										{#if next.sub}
											<span class="block text-xs text-ink-subtle">{next.sub}</span>
										{/if}
									{/if}
								</dd>
							</div>
							<div
								class={cx(
									'col-span-2 min-w-0 sm:col-span-4 xl:col-span-1 xl:block',
									!row.last_error && 'hidden'
								)}
							>
								<dt class={label}>Paskutinė klaida</dt>
								<dd class="text-sm">
									{#if row.last_error}
										<button
											type="button"
											aria-expanded={!!expanded[row.spider]}
											title={expanded[row.spider] ? 'Suskleisti' : row.last_error}
											onclick={() => (expanded[row.spider] = !expanded[row.spider])}
											class={cx(
												'block w-full rounded-control text-left text-ink-muted hover:text-ink',
												expanded[row.spider] ? 'break-words' : 'truncate'
											)}
										>
											{row.last_error}
										</button>
									{:else}
										<span class="text-ink-subtle">—</span>
									{/if}
								</dd>
							</div>
						</dl>

						<div class="xl:-mt-1 xl:flex xl:justify-end">
							<Button
								size="sm"
								variant="quiet"
								icon="refresh"
								loading={starting.has(row.spider)}
								disabled={next.busy || starting.has('*')}
								title={next.busy ? next.text : `Paleisti ${row.label} nuskaitymą dabar`}
								onclick={() => start(row.spider)}
							>
								Skenuoti
							</Button>
						</div>

						{#if row.capped.length > 0}
							<!-- The scans worked; this is about what they cannot tell the owner. -->
							<div class="flex min-w-0 flex-col gap-1 text-sm text-ink-muted xl:col-span-full xl:mt-3">
								{#each row.capped as cap (cap.property_type)}
									<p class="max-w-prose break-words">
										<Badge tone="warning">Puslapių riba</Badge>
										{#if row.capped.length > 1 && cap.property_type}
											{propertyTypeLabel(cap.property_type)}:
										{/if}
										{cap.scans_in_row}
										{plural(cap.scans_in_row, 'nuskaitymas', 'nuskaitymai', 'nuskaitymų')} iš eilės
										sustojo ties riba{cap.max_pages ? ` (${cap.max_pages} psl.)` : ''}, todėl šiame
										šaltinyje išnykę skelbimai nepastebimi. Padidinkite
										<code class="font-mono text-xs text-ink">max_pages</code> faile
										<code class="font-mono text-xs text-ink">apps/listings/sources.py</code>.
									</p>
								{/each}
							</div>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}

		{#if inactive.length > 0}
			<div class={cx('px-4 py-4 sm:px-5', active.length > 0 && 'border-t border-line')}>
				<h3 class="text-sm font-medium text-ink-muted">Nenaudojami šaltiniai</h3>
				<ul class="mt-2 flex flex-col gap-1">
					{#each inactive as row (row.spider)}
						<li class="flex flex-wrap items-baseline justify-between gap-x-4 text-sm text-ink-subtle">
							<span>{row.label}</span>
							<span>{sourceStateLabel(row.state === 'scheduled' ? 'paused' : row.state)}</span>
						</li>
					{/each}
				</ul>
			</div>
		{/if}
	</Card>
</section>
