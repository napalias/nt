<script lang="ts">
	/*
	 * "Reikia jūsų": open attention items. Each has the same two actions as on /scans
	 * ("Sutvarkyta, nuskaityti", "Atmesti"; lib/scans/AttentionActions). "Spręsti
	 * naršyklėje" is offered only for what a browser can solve (a CAPTCHA, a check, a login):
	 * opening the item's page in the live browser and closing it there resolves the item and
	 * scans again. The steps of any other kind (a scan that found too few ads, say) are read on
	 * /scans, where the link points.
	 */
	import { openLiveBrowser, type LiveBrowser, type OpenAttentionItem } from '$lib/api/activity';
	import { errorMessage } from '$lib/api/http';
	import { Badge, Button, Card, formatRelativeDate, toast } from '$lib/ui';
	import AttentionActions from '$lib/scans/AttentionActions.svelte';
	import BrowserNotifyButton from './BrowserNotifyButton.svelte';
	import { formatDateTime } from '$lib/scans/time';

	interface Props {
		items: OpenAttentionItem[];
		live: LiveBrowser;
		now: Date;
		/** Called after an action: reload the page's data. */
		onchanged: () => void;
		/** The item's page is opening in the live browser: show its screen. */
		onopened: () => void;
		/**
		 * An item to open in the live browser at once: the link of a notification, a message or
		 * the /scans card (/activity?spresti=<id>). Pressed for the owner once, then cleared.
		 */
		solveId?: number | null;
		/** The `solveId` was acted on (or could not be): drop it from the address. */
		onsolvehandled?: () => void;
	}

	let {
		items,
		live,
		now,
		onchanged,
		onopened,
		solveId = null,
		onsolvehandled = () => {}
	}: Props = $props();

	// One press per id, also when the poll hands the same list in again.
	let handledId: number | null = null;
	$effect(() => {
		if (solveId === null || solveId === handledId) return;
		handledId = solveId;
		const item = items.find((i) => i.id === solveId);
		if (!item) {
			toast.show('Šis dalykas jau sutvarkytas arba atmestas');
		} else if (live.attention_item_id === item.id) {
			onopened(); // already on the screen: just show it
		} else if (!(item.solves_in_browser && item.browser_url)) {
			toast.show(`${item.label}: šio dalyko naršyklėje išspręsti negalima`);
		} else if (why(item)) {
			toast.error(`Nepavyko atidaryti: ${why(item)}`);
		} else {
			void solveInBrowser(item);
		}
		onsolvehandled();
	});

	let opening = $state<number | undefined>(undefined);

	const screenBusy = $derived(live.session_id !== null);

	function why(item: OpenAttentionItem): string | undefined {
		if (!live.available) return 'Gyva naršyklė neprieinama';
		if (screenBusy && live.attention_item_id !== item.id) return 'Naršyklėje jau atidarytas kitas puslapis';
		return undefined;
	}

	async function solveInBrowser(item: OpenAttentionItem) {
		opening = item.id;
		try {
			await openLiveBrowser({
				source: item.spider,
				url: item.browser_url,
				attention_item_id: item.id
			});
			toast.success(`${item.label}: atidaroma gyvoje naršyklėje`);
			onopened();
		} catch (e) {
			toast.error(`Nepavyko atidaryti: ${errorMessage(e)}`);
		} finally {
			opening = undefined;
			onchanged();
		}
	}
</script>

<section aria-labelledby="needs-title" class="flex flex-col gap-3">
	<div class="flex flex-wrap items-center justify-between gap-2">
		<h2 id="needs-title" class="text-lg font-semibold text-ink">
			Reikia jūsų
			{#if items.length > 0}
				<span class="ml-1 text-base font-normal text-ink-muted tabular-nums">{items.length}</span>
			{/if}
		</h2>
		<BrowserNotifyButton />
	</div>
	<Card padding="none">
		{#if items.length === 0}
			<p class="p-4 text-sm text-ink-muted sm:p-5">Niekas nelaukia jūsų.</p>
		{:else}
			<ul class="divide-y divide-line">
				{#each items as item (item.id)}
					{@const open = live.attention_item_id === item.id}
					{@const inBrowser = item.solves_in_browser && !!item.browser_url}
					<li class="flex flex-col gap-3 p-4 sm:p-5">
						<div class="min-w-0">
							<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
								<h3 class="text-base font-medium text-ink">{item.label}</h3>
								<Badge tone="error">{item.kind_label}</Badge>
								{#if open}
									<Badge tone="new">Atidaryta naršyklėje</Badge>
								{/if}
							</div>
							{#if item.message}
								<p class="mt-2 max-w-prose break-words text-sm text-ink-muted">{item.message}</p>
							{/if}
							<p class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-muted">
								<span title={formatDateTime(item.opened_at)}>
									Atsirado {formatRelativeDate(item.opened_at, now)}
								</span>
								{#if !inBrowser}
									<a
										href="/scans#attention-{item.spider}"
										class="text-brand-700 underline-offset-2 hover:underline"
									>
										Ką daryti: žingsniai (Nuskaitymai)
									</a>
								{/if}
							</p>
						</div>
						<AttentionActions
							id={item.id}
							label={item.label}
							{onchanged}
							disabled={opening !== undefined}
						>
							{#snippet before(resolving)}
								{#if inBrowser && !open}
									<Button
										loading={opening === item.id}
										disabled={why(item) !== undefined || opening !== undefined || resolving}
										title={why(item)}
										onclick={() => solveInBrowser(item)}
									>
										Spręsti naršyklėje
									</Button>
								{/if}
							{/snippet}
						</AttentionActions>
						{#if inBrowser && !open && why(item)}
							<p class="-mt-1 text-xs text-ink-subtle">{why(item)}</p>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
	</Card>
</section>
