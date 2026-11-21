<script lang="ts">
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { getListing, type FeedListingDetail } from '$lib/api/app';
	import { ApiError, errorMessage } from '$lib/api/http';
	import { buildRows, type CellText } from '$lib/compare/rows';
	import { compare, compareHref, MAX_COMPARE, parseIds } from '$lib/compare/store.svelte';
	import { Badge, Button, cx, EmptyState, Icon, PageHeader, Skeleton, Switch } from '$lib/ui';

	// One state per ad id. An id that does not exist or failed to load fills its own column and
	// leaves the others alone.
	type Col =
		| { state: 'loading' }
		| { state: 'ok'; item: FeedListingDetail }
		| { state: 'missing' }
		| { state: 'error'; error: unknown };

	let cols = $state<Record<number, Col>>({});
	let region = $state<HTMLElement>();

	// The URL is the source of truth: `?ids=12,15,31` (at most four) and `?diff=1`.
	const requested = $derived(parseIds($page.url.searchParams.get('ids')));
	const ids = $derived(requested.slice(0, MAX_COMPARE));
	const diffOnly = $derived($page.url.searchParams.get('diff') === '1');

	async function load(id: number) {
		cols[id] = { state: 'loading' };
		try {
			cols[id] = { state: 'ok', item: await getListing(id) };
		} catch (e) {
			cols[id] = e instanceof ApiError && e.status === 404 ? { state: 'missing' } : { state: 'error', error: e };
		}
	}

	$effect(() => {
		for (const id of ids) {
			if (!untrack(() => cols[id])) void load(id);
		}
	});

	const items = $derived(
		ids.flatMap((id) => {
			const col = cols[id];
			return col?.state === 'ok' ? [col.item] : [];
		})
	);
	// Which column of the rows belongs to which ad (failed columns have none).
	const slot = $derived(new Map(items.map((item, i) => [item.id, i])));
	const rows = $derived(buildRows(items));
	// With fewer than two ads loaded there is nothing to differ from: show every row.
	const shown = $derived(diffOnly && items.length >= 2 ? rows.filter((r) => !r.same) : rows);

	function urlFor(next: number[], diff = diffOnly): string {
		const base = compareHref(next);
		return diff && next.length ? `${base}&diff=1` : base;
	}

	function removeAd(id: number) {
		compare.remove(id);
		void goto(urlFor(ids.filter((x) => x !== id)), { noScroll: true }).then(() => region?.focus());
	}

	function setDiff(on: boolean) {
		void goto(urlFor(ids, on), { replaceState: true, noScroll: true, keepFocus: true });
	}

	const description = $derived(
		requested.length > MAX_COMPARE
			? `Rodomi pirmi ${MAX_COMPARE} skelbimai iš ${requested.length}.`
			: undefined
	);
</script>

<svelte:head>
	<title>Palyginimas — NT Paieška</title>
</svelte:head>

{#snippet value(cell: CellText)}
	{#if cell.text}
		<span class="whitespace-pre-line">{cell.text}</span>
	{:else}
		<span class="text-ink-subtle">—<span class="sr-only">nėra</span></span>
	{/if}
	{#each cell.sub ?? [] as line, i (i)}
		<span class="block text-xs font-normal text-ink-muted">{line}</span>
	{/each}
{/snippet}

{#if ids.length < 2}
	<PageHeader title="Palyginimas" />
	<div class="page-container pb-12">
		<EmptyState
			title="Palyginimui reikia bent dviejų skelbimų"
			description="Skelbimų sąraše prie skelbimo spauskite „Lyginti“, pasirinkite du ar daugiau (iki {MAX_COMPARE}), tada atidarykite palyginimą."
		>
			{#snippet actions()}
				<Button variant="primary" href="/listings">Atgal į skelbimus</Button>
			{/snippet}
		</EmptyState>
	</div>
{:else}
	<!-- The page does not scroll: the table does, both ways, under its own pinned header row and
	     label column. -->
	<div class="flex h-[calc(100dvh-var(--header-h))] flex-col">
		<PageHeader title="Palyginimas" {description} back={{ href: '/listings', label: 'Visi skelbimai' }}>
			{#snippet actions()}
				<Switch checked={diffOnly} label="Tik skirtumai" onchange={setDiff} />
			{/snippet}
		</PageHeader>

		<div class="mx-auto min-h-0 w-full max-w-page flex-1 sm:px-6 sm:pb-6">
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<div
				bind:this={region}
				role="region"
				aria-label="Palyginimo lentelė"
				tabindex="0"
				class="relative h-full overflow-auto overscroll-x-contain border-y border-line bg-surface [--col-w:13.5rem] [--label-w:7rem] sm:rounded-card sm:border sm:[--col-w:14rem] sm:[--label-w:9rem]"
			>
				<table
					class="w-full table-fixed border-separate border-spacing-0"
					style:min-width="calc(var(--label-w) + {ids.length} * var(--col-w))"
				>
					<colgroup>
						<col style:width="var(--label-w)" />
						{#each ids as id (id)}<col />{/each}
					</colgroup>
					<thead>
						<tr>
							<th
								scope="col"
								class="sticky left-0 top-0 z-30 border-b border-r border-line bg-canvas p-3 text-left align-bottom text-xs font-medium text-ink-subtle sm:text-sm"
							>
								Skelbimas
							</th>
							{#each ids as id, c (id)}
								{@const col = cols[id]}
								<th
									scope="col"
									class={cx(
										'sticky top-0 z-20 border-b border-line bg-surface p-3 text-left align-top font-normal',
										c > 0 && 'border-l'
									)}
								>
									{#if col?.state === 'ok'}
										{@const item = col.item}
										{#if !item.is_active}
											<Badge tone="inactive" class="mb-1">
												Neaktualus
											</Badge>
										{/if}
										<a
											href="/listings/{item.id}"
											class="line-clamp-2 text-sm font-semibold text-ink underline-offset-2 hover:underline"
										>
											{item.title}
										</a>
										<div class="mt-1 flex flex-wrap items-center justify-between gap-x-2">
											<span class="flex flex-wrap gap-x-3">
												{#each item.sources as source (source.listing_id)}
													<a
														href={source.source_url}
														target="_blank"
														rel="noopener noreferrer"
														class="inline-flex items-center gap-1 text-xs text-brand-700 underline-offset-2 hover:underline"
													>
														{source.source_label}<Icon name="external-link" size={12} />
													</a>
												{/each}
											</span>
											<Button variant="quiet" class="-mx-3" aria-label="Pašalinti: {item.title}" onclick={() => removeAd(id)}>
												Pašalinti
											</Button>
										</div>
									{:else if col?.state === 'missing'}
										<p class="text-sm font-medium text-ink">Skelbimas nerastas</p>
										<p class="mt-0.5 text-xs text-ink-muted">Nr. {id}. Gal jis ištrintas arba numeris neteisingas.</p>
										<Button variant="quiet" class="-mx-3" aria-label="Pašalinti: skelbimas Nr. {id}" onclick={() => removeAd(id)}>
											Pašalinti
										</Button>
									{:else if col?.state === 'error'}
										<p class="text-sm font-medium text-status-error">Nepavyko užkrauti</p>
										<p class="mt-0.5 text-xs text-ink-muted">Skelbimas Nr. {id}: {errorMessage(col.error)}</p>
										<div class="flex flex-wrap items-center justify-between">
											<Button variant="quiet" class="-mx-3" onclick={() => load(id)}>Bandyti dar kartą</Button>
											<Button variant="quiet" class="-mx-3" aria-label="Pašalinti: skelbimas Nr. {id}" onclick={() => removeAd(id)}>
												Pašalinti
											</Button>
										</div>
									{:else}
										<div aria-busy="true"><Skeleton lines={2} /></div>
									{/if}
								</th>
							{/each}
						</tr>
					</thead>
					<tbody>
						<!-- The photo: hot-linked from the portal, never re-hosted. -->
						<tr>
							<th
								scope="row"
								class="sticky left-0 z-10 border-r border-line bg-canvas p-3 text-left align-top text-xs font-medium text-ink-subtle sm:text-sm"
							>
								Nuotrauka
							</th>
							{#each ids as id, c (id)}
								{@const col = cols[id]}
								<td class={cx('p-3 align-top', c > 0 && 'border-l border-line')}>
									{#if col?.state === 'ok'}
										{@const photo = col.item.photo_urls[0]}
										{#if photo}
											<img
												src={photo}
												alt={col.item.title}
												loading="lazy"
												class={cx(
													'h-32 w-full rounded-control bg-gray-100 object-cover',
													!col.item.is_active && 'opacity-60'
												)}
											/>
										{:else}
											<p class="flex h-32 w-full items-center justify-center rounded-control bg-gray-100 text-xs text-ink-subtle">
												Nėra nuotraukų
											</p>
										{/if}
									{:else if col?.state === 'loading' || !col}
										<Skeleton variant="block" height="8rem" />
									{/if}
								</td>
							{/each}
						</tr>

						{#each shown as result (result.row.key)}
							<tr>
								<th
									scope="row"
									class="sticky left-0 z-10 border-r border-t border-line bg-canvas p-3 text-left align-top text-xs font-medium text-ink-subtle sm:text-sm"
								>
									{result.row.label}
								</th>
								{#each ids as id, c (id)}
									{@const k = slot.get(id)}
									{@const isBest = k !== undefined && result.best.includes(k)}
									<td
										class={cx(
											'border-t border-line p-3 align-top text-sm tabular-nums',
											c > 0 && 'border-l',
											isBest && 'bg-brand-50 font-semibold'
										)}
									>
										{#if k !== undefined}
											{@render value(result.cells[k])}
											{#if isBest}
												<span class="sr-only">
													({result.row.best?.pick === 'min' ? 'mažiausia' : 'didžiausia'} reikšmė)
												</span>
											{/if}
										{/if}
									</td>
								{/each}
							</tr>
						{/each}

						{#if shown.length === 0 && items.length >= 2}
							<tr>
								<td colspan={ids.length + 1} class="border-t border-line p-0">
									<p class="sticky left-0 w-fit max-w-[calc(100vw-2rem)] p-4 text-sm text-ink-muted">
										Visose eilutėse skelbimai sutampa. Išjunkite „Tik skirtumai“, kad matytumėte visus faktus.
									</p>
								</td>
							</tr>
						{/if}
					</tbody>
					<tfoot>
						<tr>
							<td colspan={ids.length + 1} class="border-t border-line p-0">
								<p class="sticky left-0 w-fit max-w-[calc(100vw-2rem)] p-3 text-xs text-ink-subtle">
									Paryškintos mažiausios kainos ir atstumo bei didžiausio ploto reikšmės. Faktai iš skelbimų, be vertinimo.
								</p>
							</td>
						</tr>
					</tfoot>
				</table>
			</div>
		</div>
	</div>
{/if}
