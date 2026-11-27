<script lang="ts">
	/**
	 * The legend of the ad map. Swatches come from the same table the map paints with, so the
	 * two always match. Open on a desktop; a phone starts with it folded away (it is a button).
	 */
	import { onMount, type Snippet } from 'svelte';
	import { Icon, cx } from '$lib/ui';
	import { HOME_COLOUR, HOME_ICON_PATHS, PIN_ORDER, PIN_STYLES, SHAPE_LABELS, ZONE_COLOUR } from './pins';

	interface Props {
		class?: string;
	}

	let { class: className = '' }: Props = $props();

	// Open from tablet width up, folded on a phone. Decided once, after the first paint, so the
	// server-rendered and client markup agree.
	let open = $state(true);
	onMount(() => {
		if (window.innerWidth < 640) open = false;
	});
</script>

<!-- Every key sits in the same 20 px cell, so the labels line up whatever the key's own size. -->
{#snippet key(children: Snippet)}
	<span aria-hidden="true" class="flex w-5 shrink-0 items-center justify-center">
		{@render children()}
	</span>
{/snippet}

<div class={cx('rounded-card border border-line bg-surface text-sm shadow-overlay', className)}>
	<button
		type="button"
		aria-expanded={open}
		aria-controls="map-legend-list"
		onclick={() => (open = !open)}
		class="flex h-10 w-full items-center justify-between gap-3 rounded-card px-3 font-medium text-ink"
	>
		Legenda
		<Icon name="chevron-down" class={open ? 'rotate-180' : ''} />
	</button>

	{#if open}
		<ul id="map-legend-list" class="space-y-1.5 border-t border-line px-3 py-2.5 text-ink-muted">
			<!-- Two keys: the shape says what is for sale, the colour says its status. The shape key is
			     drawn in plain ink with no ring, so it cannot be mistaken for a status row. -->
			<li class="text-xs text-ink-subtle">Forma</li>
			<li class="flex items-center gap-2.5">
				{#snippet round()}<span class="size-3.5 rounded-full bg-ink"></span>{/snippet}
				{@render key(round)}
				{SHAPE_LABELS.round}
			</li>
			<li class="flex items-center gap-2.5 border-b border-line pb-2">
				{#snippet square()}<span class="size-3.5 rounded-[2px] bg-ink"></span>{/snippet}
				{@render key(square)}
				{SHAPE_LABELS.square}
			</li>
			<li class="text-xs text-ink-subtle">Spalva</li>
			{#each PIN_ORDER as kind (kind)}
				{@const pin = PIN_STYLES[kind]}
				<li class="flex items-center gap-2.5">
					{#snippet swatch()}
						<span
							class="size-3.5 rounded-full border-2"
							style:background={pin.fill}
							style:border-color={pin.stroke}
							style:box-shadow={pin.stroke === '#ffffff' ? '0 0 0 1px #cdd2db' : 'none'}
						></span>
					{/snippet}
					{@render key(swatch)}
					{pin.label}
				</li>
			{/each}
			<!-- Not colours any more: where the pin is, an area and the home point. -->
			<li class="flex items-center gap-2.5 border-t border-line pt-2">
				{#snippet approx()}
					<span class="size-3.5 rounded-full border-[3px] border-ink-muted bg-surface"></span>
				{/snippet}
				{@render key(approx)}
				Tiksli vieta nežinoma
			</li>
			<li class="flex items-center gap-2.5">
				{#snippet zone()}
					<span
						class="size-3.5 rounded-full border"
						style:background={`${ZONE_COLOUR}29`}
						style:border-color={ZONE_COLOUR}
					></span>
				{/snippet}
				{@render key(zone)}
				Nemėgstama zona
			</li>
			<li class="flex items-center gap-2.5">
				<!-- The same disc and house as the marker on the map. -->
				{#snippet homeKey()}
					<span
						class="inline-flex size-5 items-center justify-center rounded-full border-2 border-white"
						style:background={HOME_COLOUR}
						style:box-shadow="0 0 0 1px #cdd2db"
					>
						<svg
							xmlns="http://www.w3.org/2000/svg"
							viewBox="0 0 24 24"
							width="12"
							height="12"
							fill="none"
							stroke="#ffffff"
							stroke-width="2"
							stroke-linecap="round"
							stroke-linejoin="round"
						>
							{@html HOME_ICON_PATHS}
						</svg>
					</span>
				{/snippet}
				{@render key(homeKey)}
				Namų taškas
			</li>
		</ul>
	{/if}
</div>
