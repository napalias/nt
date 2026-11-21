<script lang="ts">
	/**
	 * Pick a point: search an address or click the map. Shows the label and coordinates and lets
	 * the owner rename or clear it. Reusable: the home point on /settings uses it, the map page
	 * may too. Bind `point` and `label`; pass `circles` to draw context (a distance ring, areas).
	 */
	import type { GeocodeResult } from '$lib/api/client';
	import { Button, Field, TextInput, cx } from '$lib/ui';
	import AddressSearch from './AddressSearch.svelte';
	import AreaMap, { type MapCircle } from './AreaMap.svelte';
	import { formatCoords, shortLabel, type LatLng } from './geo';

	interface Props {
		point?: LatLng | null;
		label?: string;
		/** Shown under the map, next to the point (an API 422 about lat/lng). */
		error?: string;
		circles?: MapCircle[];
		/** Adds a "Išvalyti" button that sets the point to null. */
		clearable?: boolean;
		labelHint?: string;
		/** Height class of the map. */
		mapClass?: string;
		class?: string;
	}

	let {
		point = $bindable(null),
		label = $bindable(''),
		error,
		circles = [],
		clearable = false,
		labelHint,
		mapClass = 'h-72',
		class: className = ''
	}: Props = $props();

	function fromSearch(result: GeocodeResult) {
		point = { lat: result.lat, lng: result.lng };
		label = shortLabel(result.display_name);
	}

	function fromClick(lat: number, lng: number) {
		point = { lat, lng };
	}

	function clear() {
		point = null;
		label = '';
	}
</script>

<div class={cx('flex flex-col gap-3', className)}>
	<AddressSearch onpick={fromSearch} />
	<AreaMap {circles} {point} pickable onpick={fromClick} class={mapClass} />

	{#if point}
		<div class="flex flex-wrap items-end gap-3">
			<Field label="Pavadinimas" hint={labelHint} class="min-w-[14rem] flex-1">
				{#snippet children(a)}
					<TextInput {...a} bind:value={label} placeholder="pvz. Namai" maxlength={200} />
				{/snippet}
			</Field>
			{#if clearable}
				<Button variant="quiet" onclick={clear}>Išvalyti</Button>
			{/if}
		</div>
		<p class="text-xs text-ink-subtle tabular-nums">Koordinatės: {formatCoords(point)}</p>
	{:else}
		<p class="text-sm text-ink-muted">Taškas nepasirinktas. Suraskite adresą arba spustelėkite žemėlapyje.</p>
	{/if}
	{#if error}
		<p class="text-xs text-status-error" role="alert">{error}</p>
	{/if}
</div>
