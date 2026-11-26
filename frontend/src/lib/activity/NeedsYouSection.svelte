<script lang="ts">
	/*
	 * "Reikia jūsų": open attention items. "Spręsti naršyklėje" opens the item's page in the live
	 * browser (for a CAPTCHA, check or login, closing it there resolves the item and scans
	 * again); "Išspręsta" resolves it here and queues the scan.
	 */
	import { openLiveBrowser, type LiveBrowser, type OpenAttentionItem } from '$lib/api/activity';
	import { ApiError, errorMessage } from '$lib/api/http';
	import { resolveAttentionItem } from '$lib/api/scrapes';
	import { Badge, Button, Card, formatRelativeDate, toast } from '$lib/ui';
	import { formatDateTime } from '$lib/scans/time';

	interface Props {
		items: OpenAttentionItem[];
		live: LiveBrowser;
		now: Date;
		/** Called after an action: reload the page's data. */
		onchanged: () => void;
		/** The item's page is opening in the live browser: show its screen. */
		onopened: () => void;
	}

	let { items, live, now, onchanged, onopened }: Props = $props();

	let working = $state<Record<number, 'open' | 'resolve' | undefined>>({});

	const screenBusy = $derived(live.session_id !== null);

	function why(item: OpenAttentionItem): string | undefined {
		if (!live.available) return 'Gyva naršyklė neprieinama';
		if (screenBusy && live.attention_item_id !== item.id) return 'Naršyklėje jau atidarytas kitas puslapis';
		return undefined;
	}

	async function solveInBrowser(item: OpenAttentionItem) {
		working[item.id] = 'open';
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
			working[item.id] = undefined;
			onchanged();
		}
	}

	async function resolve(item: OpenAttentionItem) {
		working[item.id] = 'resolve';
		try {
			await resolveAttentionItem(item.id);
			toast.success(`${item.label}: išspręsta. Paleistas naujas nuskaitymas.`);
		} catch (e) {
			if (e instanceof ApiError && e.status === 409) toast.error(`${item.label}: jau sutvarkyta.`);
			else toast.error(`Nepavyko pažymėti: ${errorMessage(e)}`);
		} finally {
			working[item.id] = undefined;
			onchanged();
		}
	}
</script>

<section aria-labelledby="needs-title" class="flex flex-col gap-3">
	<h2 id="needs-title" class="text-lg font-semibold text-ink">
		Reikia jūsų
		{#if items.length > 0}
			<span class="ml-1 text-base font-normal text-ink-muted tabular-nums">{items.length}</span>
		{/if}
	</h2>
	<Card padding="none">
		{#if items.length === 0}
			<p class="p-4 text-sm text-ink-muted sm:p-5">Niekas nelaukia jūsų.</p>
		{:else}
			<ul class="divide-y divide-line">
				{#each items as item (item.id)}
					{@const open = live.attention_item_id === item.id}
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
							<p class="mt-2 text-sm text-ink-muted" title={formatDateTime(item.opened_at)}>
								Atsirado {formatRelativeDate(item.opened_at, now)}
							</p>
						</div>
						<div class="flex flex-wrap items-center gap-2">
							{#if item.browser_url && !open}
								<Button
									loading={working[item.id] === 'open'}
									disabled={why(item) !== undefined || working[item.id] !== undefined}
									title={why(item)}
									onclick={() => solveInBrowser(item)}
								>
									Spręsti naršyklėje
								</Button>
							{/if}
							<Button
								variant="quiet"
								loading={working[item.id] === 'resolve'}
								disabled={working[item.id] !== undefined}
								onclick={() => resolve(item)}
							>
								Išspręsta
							</Button>
							{#if item.browser_url && why(item) && !open}
								<span class="text-xs text-ink-subtle">{why(item)}</span>
							{/if}
						</div>
					</li>
				{/each}
			</ul>
		{/if}
	</Card>
</section>
