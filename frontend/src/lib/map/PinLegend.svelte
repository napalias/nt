<script lang="ts">
	/**
	 * The legend of the ad map. Swatches come from the same table the map paints with, so the
	 * two always match. Open on a desktop; a phone starts with it folded away (it is a button).
	 */
	import { onMount } from 'svelte';
	import { Icon, cx } from '$lib/ui';
	import { HOME_COLOUR, PIN_ORDER, PIN_STYLES, SHAPE_LABELS, ZONE_COLOUR } from './pins';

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
			<!-- The shape says what is for sale; the colours below say its status. -->
			<li class="flex items-center gap-2.5">
				<span
					aria-hidden="true"
					class="inline-block size-3.5 shrink-0 rounded-full border-2"
					style:background={PIN_STYLES.plain.fill}
					style:border-color={PIN_STYLES.plain.stroke}
					style:box-shadow="0 0 0 1px #cdd2db"
				></span>
				{SHAPE_LABELS.round}
			</li>
			<li class="flex items-center gap-2.5 border-b border-line pb-2">
				<span
					aria-hidden="true"
					class="inline-block size-3.5 shrink-0 rounded-[2px] border-2"
					style:background={PIN_STYLES.plain.fill}
					style:border-color={PIN_STYLES.plain.stroke}
					style:box-shadow="0 0 0 1px #cdd2db"
				></span>
				{SHAPE_LABELS.square}
			</li>
			{#each PIN_ORDER as kind (kind)}
				{@const pin = PIN_STYLES[kind]}
				<li class="flex items-center gap-2.5">
					<span
						aria-hidden="true"
						class="inline-block size-3.5 shrink-0 rounded-full border-2"
						style:background={pin.fill}
						style:border-color={pin.stroke}
						style:box-shadow={pin.stroke === '#ffffff' ? '0 0 0 1px #cdd2db' : 'none'}
					></span>
					{pin.label}
				</li>
			{/each}
			<li class="flex items-center gap-2.5">
				<span
					aria-hidden="true"
					class="inline-block size-3.5 shrink-0 rounded-full border-[3px] border-ink-muted bg-surface"
				></span>
				Tiksli vieta nežinoma
			</li>
			<li class="flex items-center gap-2.5">
				<span
					aria-hidden="true"
					class="inline-block size-3.5 shrink-0 rounded-full border"
					style:background={`${ZONE_COLOUR}29`}
					style:border-color={ZONE_COLOUR}
				></span>
				Nemėgstama zona
			</li>
			<li class="flex items-center gap-2.5">
				<span
					aria-hidden="true"
					class="inline-block size-3.5 shrink-0 rounded-full border-2 border-white"
					style:background={HOME_COLOUR}
					style:box-shadow="0 0 0 1px #cdd2db"
				></span>
				Namų taškas
			</li>
		</ul>
	{/if}
</div>
