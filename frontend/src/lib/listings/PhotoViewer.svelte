<script lang="ts">
	import { Icon, cx } from '$lib/ui';
	import PhotoMissing from './PhotoMissing.svelte';

	// The big photo of an ad with the means to browse: previous / next arrows, a quiet counter,
	// the arrow keys and a swipe. Photos are hot-linked from the portals, never re-hosted. The
	// parent owns which photo shows (`index`) and wraps it round at the ends in `onstep`, so the
	// triage page and the ad page keep their own state. One photo or none: no arrows, no counter.
	interface Props {
		photos: string[];
		index: number;
		onstep: (step: 1 | -1) => void;
		/** The ad's title; the picture's alt text adds "nuotrauka 3 iš 12". */
		title: string;
		/** Size and shape of the box (aspect ratio, max height, border); the viewer adds the rest. */
		class?: string;
		/** `cover` fills the box and crops; `contain` shows the whole photo. */
		fit?: 'cover' | 'contain';
		/** An ad that left its portal: the photo is shown paler. */
		dimmed?: boolean;
		/** ArrowLeft / ArrowRight change the photo. Off where the page handles those keys itself. */
		keys?: boolean;
		/** A swipe on a touch screen changes the photo. */
		swipe?: boolean;
		/** Given: a click on the photo calls it (the page opens the lightbox). */
		onopen?: () => void;
	}

	let {
		photos,
		index,
		onstep,
		title,
		class: className,
		fit = 'cover',
		dimmed = false,
		keys = true,
		swipe = true,
		onopen
	}: Props = $props();

	let failed = $state<Record<string, boolean>>({});

	const photo = $derived(photos[index] ?? photos[0]);
	const showing = $derived(Boolean(photo) && !failed[photo]);
	// Browsing makes sense while some photo may still load; when every one failed there is
	// nothing to browse (and no "1 / 2" over an empty tile).
	const several = $derived(photos.length > 1 && photos.some((p) => !failed[p]));

	// --- keyboard ---
	/** Typing in a field, picking from a select or working inside a dialog keeps its arrow keys. */
	function takesArrowKeys(target: EventTarget | null): boolean {
		if (!(target instanceof Element)) return false;
		if (target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])')) {
			return true;
		}
		return target.closest('[role="dialog"], dialog') !== null;
	}

	function onkeydown(event: KeyboardEvent) {
		if (!keys || !several || event.defaultPrevented) return;
		if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
		if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
		if (takesArrowKeys(event.target)) return;
		event.preventDefault();
		onstep(event.key === 'ArrowRight' ? 1 : -1);
	}

	// --- swipe (touch and pen; a mouse has the arrows) ---
	const SWIPE_MIN_PX = 40;
	let start: { id: number; x: number; y: number } | null = null;

	function onpointerdown(event: PointerEvent) {
		if (!swipe || !several || event.pointerType === 'mouse' || !event.isPrimary) return;
		start = { id: event.pointerId, x: event.clientX, y: event.clientY };
	}

	function onpointerup(event: PointerEvent) {
		if (!start || start.id !== event.pointerId) return;
		const dx = event.clientX - start.x;
		const dy = event.clientY - start.y;
		start = null;
		// A mostly horizontal move of at least SWIPE_MIN_PX: left shows the next photo.
		if (Math.abs(dx) >= SWIPE_MIN_PX && Math.abs(dx) > Math.abs(dy) * 1.5) {
			onstep(dx < 0 ? 1 : -1);
		}
	}

	const oncancel = () => (start = null);
</script>

<svelte:window {onkeydown} />

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
	class={cx('relative overflow-hidden', swipe && several && 'touch-pan-y', className)}
	{onpointerdown}
	{onpointerup}
	onpointercancel={oncancel}
>
	{#if showing}
		<img
			src={photo}
			alt="{title}, nuotrauka {index + 1} iš {photos.length}"
			decoding="async"
			draggable="false"
			onerror={() => (failed[photo] = true)}
			class={cx(
				'absolute inset-0 size-full select-none',
				fit === 'cover' ? 'object-cover' : 'object-contain',
				dimmed && 'opacity-60'
			)}
		/>
		{#if onopen}
			<!-- Over the photo, under the arrows; a sibling so the picture keeps its own role. -->
			<button
				type="button"
				aria-label="Atidaryti nuotrauką per visą ekraną"
				onclick={onopen}
				class="absolute inset-0 cursor-zoom-in"
			></button>
		{/if}
	{:else}
		<PhotoMissing />
	{/if}
	{#if several}
		{#if showing}
			<span
				class="absolute bottom-2 left-2 rounded-full bg-gray-900/70 px-2.5 py-0.5 text-xs tabular-nums text-white"
			>
				{index + 1} / {photos.length}
			</span>
		{/if}
		<button
			type="button"
			aria-label="Ankstesnė nuotrauka"
			onclick={() => onstep(-1)}
			class="absolute left-2 top-1/2 inline-flex size-10 -translate-y-1/2 items-center justify-center rounded-full border border-line bg-surface/90 text-ink hover:bg-surface"
		>
			<Icon name="chevron-left" size={20} />
		</button>
		<button
			type="button"
			aria-label="Kita nuotrauka"
			onclick={() => onstep(1)}
			class="absolute right-2 top-1/2 inline-flex size-10 -translate-y-1/2 items-center justify-center rounded-full border border-line bg-surface/90 text-ink hover:bg-surface"
		>
			<Icon name="chevron-right" size={20} />
		</button>
	{/if}
</div>
