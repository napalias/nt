<script lang="ts">
	import Icon from './Icon.svelte';
	import { cx } from './cx';

	interface Props {
		/** The photo URLs (hot-linked). May grow while the lightbox is open: `index` stays put. */
		photos: string[];
		/** Which photo shows. Bindable: it follows the browsing, so the page behind can follow too. */
		index?: number;
		/** Bindable. Set true to open; the lightbox sets it false when it closes (Esc, backdrop, button). */
		open?: boolean;
		/** The ad's title: the picture's alt text is "{title}, nuotrauka 3 iš 12". */
		title: string;
		/** Called after it closed, whatever the reason. */
		onclose?: () => void;
	}

	let { photos, index = $bindable(0), open = $bindable(false), title, onclose }: Props = $props();

	let dialog = $state<HTMLDialogElement>();
	let strip = $state<HTMLUListElement | null>(null);
	let failed = $state<Record<string, boolean>>({});

	const count = $derived(photos.length);
	// An index past the end (the list got shorter) shows the last photo; the bound value is
	// not rewritten when the list merely grows.
	const shown = $derived(Math.max(0, Math.min(index, count - 1)));
	const photo = $derived(photos[shown]);

	// Native <dialog>: focus trap, inert page behind, Esc, top-layer stacking, and focus going
	// back to the element that opened it all come from the browser. The close button is first
	// in the DOM, so it is where the focus lands.
	$effect(() => {
		if (!dialog) return;
		if (open && !dialog.open) dialog.showModal();
		if (!open && dialog.open) dialog.close();
	});

	// The page behind must not scroll while it is open.
	$effect(() => {
		if (!open) return;
		const root = document.documentElement;
		const before = root.style.overflow;
		root.style.overflow = 'hidden';
		return () => {
			root.style.overflow = before;
		};
	});

	function handleClose() {
		open = false;
		onclose?.();
	}

	function step(by: 1 | -1) {
		if (count < 2) return;
		index = (shown + by + count) % count;
	}

	function onkeydown(event: KeyboardEvent) {
		if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
		if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
		event.preventDefault();
		step(event.key === 'ArrowRight' ? 1 : -1);
	}

	// The dialog fills the screen, so a click on the dialog itself or on the bare stage is a
	// click on the backdrop. The photo, the buttons and the thumbnail row keep their clicks.
	function onclick(event: MouseEvent) {
		const target = event.target;
		if (target instanceof Element && target.closest('img, button, [data-keep]')) return;
		dialog?.close();
	}

	// Swipe (touch and pen): a mostly horizontal move of at least SWIPE_MIN_PX.
	const SWIPE_MIN_PX = 40;
	let start: { id: number; x: number; y: number } | null = null;

	function onpointerdown(event: PointerEvent) {
		if (count < 2 || event.pointerType === 'mouse' || !event.isPrimary) return;
		start = { id: event.pointerId, x: event.clientX, y: event.clientY };
	}

	function onpointerup(event: PointerEvent) {
		if (!start || start.id !== event.pointerId) return;
		const dx = event.clientX - start.x;
		const dy = event.clientY - start.y;
		start = null;
		if (Math.abs(dx) >= SWIPE_MIN_PX && Math.abs(dx) > Math.abs(dy) * 1.5) step(dx < 0 ? 1 : -1);
	}

	// Keep the selected thumbnail in view (the row is scrolled, never the page).
	$effect(() => {
		shown;
		if (!open || !strip) return;
		const thumb = strip.children[shown];
		if (!(thumb instanceof HTMLElement)) return;
		const box = strip.getBoundingClientRect();
		const at = thumb.getBoundingClientRect();
		const delta = at.left - box.left - (box.width - at.width) / 2;
		if (Math.abs(delta) > 1) {
			const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
			strip.scrollBy({ left: delta, behavior: calm ? 'auto' : 'smooth' });
		}
	});

	const round =
		'inline-flex size-10 items-center justify-center rounded-full border border-line bg-surface/90 text-ink hover:bg-surface';
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions, a11y_click_events_have_key_events -->
<dialog
	bind:this={dialog}
	aria-modal="true"
	aria-label="{title}, nuotraukos"
	onclose={handleClose}
	{onclick}
	{onkeydown}
	{onpointerdown}
	{onpointerup}
	onpointercancel={() => (start = null)}
	class="m-0 size-full max-h-none max-w-none touch-pan-y overflow-hidden border-0 bg-transparent p-0 text-white backdrop:bg-gray-950/90"
>
	{#if open}
		<div class="flex size-full flex-col">
			<div class="flex shrink-0 items-center justify-between gap-3 px-3 py-2 sm:px-4">
				<button type="button" aria-label="Uždaryti" onclick={() => dialog?.close()} class={cx(round, 'order-2')}>
					<Icon name="x" size={20} />
				</button>
				{#if count > 1}
					<span
						class="order-1 rounded-full bg-gray-900/70 px-2.5 py-0.5 text-xs tabular-nums text-white"
					>
						{shown + 1} / {count}
					</span>
				{/if}
			</div>

			<div class="relative flex min-h-0 flex-1 items-center justify-center px-2 sm:px-16">
				{#if photo && !failed[photo]}
					<img
						src={photo}
						alt="{title}, nuotrauka {shown + 1} iš {count}"
						decoding="async"
						draggable="false"
						onerror={() => (failed[photo] = true)}
						class="max-h-full max-w-full select-none object-contain"
					/>
				{:else}
					<span class="text-sm text-gray-300">Nėra nuotraukos</span>
				{/if}
				{#if count > 1}
					<button
						type="button"
						aria-label="Ankstesnė nuotrauka"
						onclick={() => step(-1)}
						class={cx(round, 'absolute left-2 top-1/2 -translate-y-1/2 sm:left-4')}
					>
						<Icon name="chevron-left" size={20} />
					</button>
					<button
						type="button"
						aria-label="Kita nuotrauka"
						onclick={() => step(1)}
						class={cx(round, 'absolute right-2 top-1/2 -translate-y-1/2 sm:right-4')}
					>
						<Icon name="chevron-right" size={20} />
					</button>
				{/if}
			</div>

			{#if count > 1}
				<div class="shrink-0 px-3 py-3 sm:px-4" data-keep>
					<ul
						bind:this={strip}
						aria-label="Nuotraukos"
						class="mx-auto flex w-fit max-w-full gap-2 overflow-x-auto p-0.5 [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
					>
						{#each photos as url, i (i)}
							<li class="shrink-0">
								<button
									type="button"
									aria-label="Nuotrauka {i + 1}"
									aria-current={i === shown ? 'true' : undefined}
									onclick={() => (index = i)}
									class={cx(
										'block h-12 w-16 overflow-hidden rounded-control border bg-gray-800',
										i === shown ? 'border-white ring-1 ring-white' : 'border-gray-600 opacity-70 hover:opacity-100'
									)}
								>
									<img src={url} alt="" loading="lazy" class="size-full object-cover" />
								</button>
							</li>
						{/each}
					</ul>
				</div>
			{/if}
		</div>
	{/if}
</dialog>
