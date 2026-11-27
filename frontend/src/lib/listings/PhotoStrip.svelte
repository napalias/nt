<script lang="ts">
	import { Icon, cx } from '$lib/ui';
	import Photo from './Photo.svelte';

	// The row of thumbnails under the big photo. The selected one is kept in view whenever the
	// photo changes, and when the row is wider than the screen small arrows at its ends scroll it
	// (they replace the native scrollbar, which is hidden). Thumbnails are hot-linked, lazy.
	interface Props {
		photos: string[];
		index: number;
		onselect: (index: number) => void;
	}

	let { photos, index, onselect }: Props = $props();

	let list = $state<HTMLUListElement | null>(null);
	let canBack = $state(false);
	let canForward = $state(false);

	const behavior = (): ScrollBehavior =>
		typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches
			? 'auto'
			: 'smooth';

	function measure() {
		if (!list) return;
		canBack = list.scrollLeft > 1;
		canForward = list.scrollLeft + list.clientWidth < list.scrollWidth - 1;
	}

	// Scroll the row itself, never the page: scrollIntoView could move the page up or down too.
	$effect(() => {
		index;
		if (!list) return;
		const thumb = list.children[index];
		if (!(thumb instanceof HTMLElement)) return;
		const box = list.getBoundingClientRect();
		const at = thumb.getBoundingClientRect();
		const delta = at.left - box.left - (box.width - at.width) / 2;
		if (Math.abs(delta) > 1) list.scrollBy({ left: delta, behavior: behavior() });
	});

	// Measure again when the row changes size (a resize) or holds other photos (another ad).
	$effect(() => {
		photos.length;
		if (!list) return;
		measure();
		const observer = new ResizeObserver(measure);
		observer.observe(list);
		return () => observer.disconnect();
	});

	function page(direction: 1 | -1) {
		list?.scrollBy({ left: direction * list.clientWidth * 0.8, behavior: behavior() });
	}

	const arrow =
		'absolute top-1/2 z-10 inline-flex size-8 -translate-y-1/2 items-center justify-center rounded-full border border-line bg-surface/95 text-ink hover:bg-surface';
</script>

<div class="relative mt-2">
	<ul
		bind:this={list}
		onscroll={measure}
		class="flex gap-2 overflow-x-auto p-0.5 [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
		aria-label="Nuotraukos"
	>
		{#each photos as photo, i (i)}
			<li class="shrink-0">
				<button
					type="button"
					aria-label="Nuotrauka {i + 1}"
					aria-current={i === index ? 'true' : undefined}
					onclick={() => onselect(i)}
					class={cx(
						'block h-14 w-[4.5rem] overflow-hidden rounded-control border bg-gray-100',
						i === index ? 'border-brand-600 ring-1 ring-brand-600' : 'border-line hover:border-line-strong'
					)}
				>
					<Photo src={photo} compact class="size-full" />
				</button>
			</li>
		{/each}
	</ul>
	{#if canBack}
		<button
			type="button"
			aria-label="Ankstesnės miniatiūros"
			onclick={() => page(-1)}
			class={cx(arrow, 'left-1')}
		>
			<Icon name="chevron-left" size={16} />
		</button>
	{/if}
	{#if canForward}
		<button
			type="button"
			aria-label="Kitos miniatiūros"
			onclick={() => page(1)}
			class={cx(arrow, 'right-1')}
		>
			<Icon name="chevron-right" size={16} />
		</button>
	{/if}
</div>
