<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { getFeed, type FeedListing, type Mark } from '$lib/api/app';
	import { Button, EmptyState, ErrorNotice, Icon, PageHeader, Skeleton, cx } from '$lib/ui';
	import ProgressCard from '$lib/progress/ProgressCard.svelte';
	import { STAGES } from '$lib/progress/stages';
	import { dayDiff, formatDay, relativeDay, todayVilnius, vilniusParts } from '$lib/progress/when';

	// --- Data: every property that has a stage, active or not, hidden or not ---

	let items = $state<FeedListing[]>([]);
	let loading = $state(true);
	let loadError = $state<unknown>(undefined);
	/** The clock of this load: "today" and the seven-day window are read once, not per card. */
	let now = $state(new Date());

	async function load() {
		loading = true;
		loadError = undefined;
		try {
			const query = {
				view: 'all',
				include_inactive: true,
				show_hidden: true,
				stage: 'any',
				page_size: 200
			} as const;
			const first = await getFeed({ ...query, page: 1 });
			const all = [...first.results];
			for (let page = 2; page <= first.pages; page++) {
				all.push(...(await getFeed({ ...query, page })).results);
			}
			items = all;
			now = new Date();
		} catch (e) {
			loadError = e;
		} finally {
			loading = false;
		}
	}

	onMount(load);

	/** A saved mark (a stage change, a date, an undo) updates the card in place. */
	async function saved(item: FeedListing, mark: Mark) {
		const moved = item.stage !== mark.stage;
		items = items.map((i) =>
			i.id === item.id
				? {
						...i,
						stage: mark.stage,
						stage_label: mark.stage_label,
						viewing_at: mark.viewing_at,
						remind_at: mark.remind_at,
						stage_changed_at: mark.stage_changed_at
					}
				: i
		);
		if (moved) {
			// The card was rebuilt in its new column: give the keyboard its control back.
			await tick();
			if (document.activeElement === document.body) {
				document.getElementById(`stage-${item.id}`)?.focus();
			}
		}
	}

	// --- Columns ---

	const today = $derived(todayVilnius(now));
	const inProgress = $derived(items.filter((i) => i.stage));

	/** "Suplanuota apžiūra" by viewing time (soonest first); the rest by latest move first. */
	function ordered(stage: string): FeedListing[] {
		const list = inProgress.filter((i) => i.stage === stage);
		if (stage === 'viewing_planned') {
			return list.sort((a, b) => (a.viewing_at ?? '9999').localeCompare(b.viewing_at ?? '9999'));
		}
		return list.sort((a, b) => (b.stage_changed_at ?? '').localeCompare(a.stage_changed_at ?? ''));
	}

	const columns = $derived(STAGES.map((s) => ({ ...s, items: ordered(s.value) })));

	/** Open or collapsed per stage. "Atmesta" starts collapsed. */
	let open = $state<Record<string, boolean>>({
		call: true,
		viewing_planned: true,
		viewed: true,
		negotiating: true,
		rejected: false
	});

	// On a wide screen the sections become columns; a collapsed one shrinks to its header.
	const cols = $derived(STAGES.map((s) => (open[s.value] ? 'minmax(0,1fr)' : '9rem')).join(' '));

	// --- The strip: viewings in the next seven days, reminders due or overdue ---

	interface Upcoming {
		key: string;
		id: number;
		stage: string;
		kind: 'viewing' | 'reminder';
		when: string;
		detail: string;
		late: boolean;
		title: string;
	}

	const upcoming = $derived.by<Upcoming[]>(() => {
		const until = now.getTime() + 7 * 86_400_000;
		const rows: Upcoming[] = [];
		for (const i of inProgress) {
			const view = i.viewing_at ? new Date(i.viewing_at) : null;
			if (view && view.getTime() >= now.getTime() && view.getTime() <= until) {
				const p = vilniusParts(view)!;
				const rel = relativeDay(p.date, today);
				rows.push({
					key: `${p.date}T${p.time}`,
					id: i.id,
					stage: i.stage,
					kind: 'viewing',
					when: `${rel.charAt(0).toUpperCase()}${rel.slice(1)}, ${p.time}`,
					detail: formatDay(p.date),
					late: false,
					title: i.title
				});
			}
			// A rejected property needs no nudge.
			if (i.remind_at && i.stage !== 'rejected' && i.remind_at <= today) {
				const late = dayDiff(i.remind_at, today);
				rows.push({
					key: `${i.remind_at}T00:00`,
					id: i.id,
					stage: i.stage,
					kind: 'reminder',
					when: late === 0 ? 'Šiandien' : `Vėluoja ${late} d.`,
					detail: formatDay(i.remind_at),
					late: late > 0,
					title: i.title
				});
			}
		}
		return rows.sort((a, b) => a.key.localeCompare(b.key));
	});

	// --- Going to a card from the strip ---

	let highlightId = $state<number | null>(null);
	let highlightTimer: ReturnType<typeof setTimeout> | undefined;

	async function goTo(event: MouseEvent, row: Upcoming) {
		event.preventDefault();
		open[row.stage] = true;
		await tick();
		const card = document.getElementById(`card-${row.id}`);
		if (!card) return;
		card.scrollIntoView({
			block: 'center',
			behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
		});
		card.querySelector<HTMLElement>('h3 a')?.focus({ preventScroll: true });
		highlightId = row.id;
		clearTimeout(highlightTimer);
		highlightTimer = setTimeout(() => (highlightId = null), 2200);
	}
</script>

<svelte:head>
	<title>Mano eiga — NT Paieška</title>
</svelte:head>

<PageHeader
	title="Mano eiga"
	description="Kur yra kiekvienas jūsų nagrinėjamas turtas: skambutis, apžiūra, derybos. Etapą pasirenkate skelbimo kortelėje arba skelbimo puslapyje."
/>

<div class="page-container pb-12">
	{#if loading}
		<div aria-busy="true" aria-label="Kraunama">
			<Skeleton width="16rem" height="1.25rem" />
			<Skeleton variant="block" height="7rem" class="mt-3" />
			<div class="mt-8 grid gap-6 sm:grid-cols-2 xl:grid-cols-4 xl:gap-4">
				{#each [0, 1, 2, 3] as c (c)}
					<div class="flex flex-col gap-3">
						<Skeleton width="8rem" />
						<Skeleton variant="block" height="16rem" />
						<Skeleton variant="block" height="16rem" class="hidden sm:block" />
					</div>
				{/each}
			</div>
		</div>
	{:else if loadError}
		<ErrorNotice title="Nepavyko užkrauti eigos" error={loadError} onretry={load} />
	{:else if inProgress.length === 0}
		<div class="rounded-card border border-line bg-surface">
			<EmptyState
				title="Eigoje dar nieko nėra"
				description="Čia atsiranda skelbimai, kuriems nustatėte etapą. Atidarykite skelbimą, pasirinkite „Eiga“ ir etapą, pavyzdžiui „Skambinti“. Skelbimas sąraše niekur nedingsta."
				icon="map-pin"
			>
				{#snippet actions()}
					<Button variant="primary" href="/listings">Eiti į skelbimus</Button>
				{/snippet}
			</EmptyState>
		</div>
	{:else}
		<section aria-labelledby="upcoming-title">
			<h2 id="upcoming-title" class="text-lg font-semibold text-ink">Artimiausios apžiūros ir priminimai</h2>
			{#if upcoming.length === 0}
				<p class="mt-2 text-sm text-ink-muted">
					Per artimiausias 7 dienas apžiūrų nėra, o priminimų šiandien ir vėluojančių nėra.
				</p>
			{:else}
				<ul class="mt-3 divide-y divide-line overflow-hidden rounded-card border border-line bg-surface">
					{#each upcoming as row (row.kind + row.id)}
						<li>
							<a
								href="#card-{row.id}"
								onclick={(e) => goTo(e, row)}
								class="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 gap-y-0.5 px-4 py-3 text-sm hover:bg-gray-50 sm:grid-cols-[10rem_13rem_minmax(0,1fr)]"
							>
								<span class={cx('font-medium tabular-nums', row.late ? 'text-status-warning' : 'text-ink')}>
									{row.when}
								</span>
								<span class="text-right text-ink-muted tabular-nums sm:text-left">
									{row.kind === 'viewing' ? 'Apžiūra' : 'Priminimas'}, {row.detail}
								</span>
								<span class="col-span-2 min-w-0 truncate text-ink sm:col-span-1">{row.title}</span>
							</a>
						</li>
					{/each}
				</ul>
			{/if}
		</section>

		<div
			class="mt-8 grid gap-6 xl:items-start xl:gap-4 xl:[grid-template-columns:var(--cols)]"
			style:--cols={cols}
		>
			{#each columns as column (column.value)}
				{@const isOpen = open[column.value]}
				<section aria-labelledby="col-{column.value}" class="min-w-0">
					<h2
						id="col-{column.value}"
						class="sticky top-header z-10 border-b border-line bg-canvas"
					>
						<button
							type="button"
							aria-expanded={isOpen}
							aria-controls="col-body-{column.value}"
							onclick={() => (open[column.value] = !isOpen)}
							class="flex min-h-10 w-full items-center justify-between gap-2 py-2 text-left text-sm font-semibold text-ink"
						>
							<span class="min-w-0 truncate">
								{column.label}
								<span class="font-normal text-ink-subtle tabular-nums">{column.items.length}</span>
							</span>
							<Icon name={isOpen ? 'chevron-down' : 'chevron-right'} class="text-ink-subtle" />
						</button>
					</h2>
					{#if isOpen}
						<div id="col-body-{column.value}" class="pt-3">
							{#if column.items.length === 0}
								<p class="py-2 text-sm text-ink-subtle">Čia dar nieko nėra.</p>
							{:else}
								<ul class="grid gap-3 sm:grid-cols-2 xl:grid-cols-1">
									{#each column.items as item (item.id)}
										<li class="min-w-0">
											<ProgressCard
												{item}
												{today}
												highlighted={highlightId === item.id}
												onsaved={saved}
											/>
										</li>
									{/each}
								</ul>
							{/if}
						</div>
					{/if}
				</section>
			{/each}
		</div>
	{/if}
</div>
