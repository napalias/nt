<script lang="ts" module>
	/** One shaded circle on the map. `kind` decides how it looks (see KIND_STYLE). */
	export interface MapCircle {
		id: string | number;
		lat: number;
		lng: number;
		radius_m: number;
		/** active: a disliked area in force. inactive: switched off. draft: the one being made or
		 * edited. limit: the "at most this far from home" ring. */
		kind: 'active' | 'inactive' | 'draft' | 'limit';
	}
</script>

<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import type { Map as MlMap, Marker, GeoJSONSource } from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import Icon from '$lib/ui/Icon.svelte';
	import { cx } from '$lib/ui';
	import { DEFAULT_CENTER, circleBounds, circleRing, type LatLng } from './geo';

	interface Props {
		circles?: MapCircle[];
		/** The highlighted circle (a click on a list row). */
		selectedId?: string | number | null;
		/** A pin: the point being picked, or the home point. */
		point?: LatLng | null;
		/** Clicking the map calls `onpick` with the clicked spot. Off: clicking a circle calls `onselect`. */
		pickable?: boolean;
		onpick?: (lat: number, lng: number) => void;
		onselect?: (id: string | number) => void;
		/** Size it with a height class: the map fills its parent. */
		class?: string;
	}

	let {
		circles = [],
		selectedId = null,
		point = null,
		pickable = false,
		onpick,
		onselect,
		class: className = ''
	}: Props = $props();

	// MapLibre paints with raw colours, it cannot read Tailwind classes. These mirror the tokens in
	// tailwind.config.js: status-hidden (an area in force), gray-500, brand-600.
	const COLOR = { active: '#5b4f78', inactive: '#6b7385', draft: '#2a58c4', limit: '#2a58c4' };

	let container = $state<HTMLDivElement>();
	let map: MlMap | undefined;
	let marker: Marker | undefined;
	let MarkerCtor: typeof import('maplibre-gl').Marker | undefined;
	let ready = $state(false);
	let failed = $state(false);
	let tilesFailed = $state(false);
	let skipNextFit = false;

	/** Pure data for the circle layers: rebuilt when `circles` or `selectedId` change. */
	const areaData = $derived({
		type: 'FeatureCollection' as const,
		features: circles.map((c) => ({
			type: 'Feature' as const,
			properties: { id: c.id, kind: c.kind, selected: c.id === selectedId },
			geometry: { type: 'Polygon' as const, coordinates: [circleRing(c.lat, c.lng, c.radius_m)] }
		}))
	});
	const centerData = $derived({
		type: 'FeatureCollection' as const,
		features: circles.map((c) => ({
			type: 'Feature' as const,
			properties: { id: c.id, kind: c.kind, selected: c.id === selectedId },
			geometry: { type: 'Point' as const, coordinates: [c.lng, c.lat] }
		}))
	});

	/** The view the map should show now, as a key (so unrelated changes do not move the map)
	 * plus a function that computes the bounds only when the key changed. */
	const focusKey = $derived.by(() => {
		const sel = selectedId !== null ? circles.find((c) => c.id === selectedId) : undefined;
		// The radius is part of the key so an edited radius re-frames the circle.
		if (sel) return `sel:${selectedId}:${sel.radius_m}`;
		if (point) return `pt:${point.lat.toFixed(5)},${point.lng.toFixed(5)}`;
		return `all:${circles.map((c) => c.id).join(',')}`;
	});

	onMount(() => {
		let disposed = false;
		(async () => {
			try {
				const maplibregl = (await import('maplibre-gl')).default;
				if (disposed || !container) return;
				MarkerCtor = maplibregl.Marker;
				map = new maplibregl.Map({
					container,
					style: {
						version: 8,
						sources: {
							osm: {
								type: 'raster',
								tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
								tileSize: 256,
								maxzoom: 19,
								attribution:
									'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
							}
						},
						layers: [{ id: 'osm', type: 'raster', source: 'osm' }]
					},
					center: [DEFAULT_CENTER.lng, DEFAULT_CENTER.lat],
					zoom: 11
				});
				map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');

				// A tile that cannot load must not leave the map half-built: 'load' may never fire
				// without a network, so the layers go in as soon as the style is there.
				map.on('style.load', () => {
					const m = map!;
					const colorOf = ['match', ['get', 'kind'], 'active', COLOR.active, 'inactive', COLOR.inactive, COLOR.draft];
					m.addSource('areas', { type: 'geojson', data: untrack(() => areaData) });
					m.addSource('centers', { type: 'geojson', data: untrack(() => centerData) });
					m.addLayer({
						id: 'areas-fill',
						type: 'fill',
						source: 'areas',
						paint: {
							'fill-color': colorOf as never,
							'fill-opacity': [
								'case',
								['get', 'selected'],
								0.36,
								['match', ['get', 'kind'], 'active', 0.2, 'inactive', 0.06, 'limit', 0.03, 0.16]
							] as never
						}
					});
					m.addLayer({
						id: 'areas-line',
						type: 'line',
						source: 'areas',
						filter: ['in', ['get', 'kind'], ['literal', ['active', 'draft']]],
						paint: {
							'line-color': colorOf as never,
							'line-width': ['case', ['get', 'selected'], 3, 1.5] as never
						}
					});
					m.addLayer({
						id: 'areas-line-dashed',
						type: 'line',
						source: 'areas',
						filter: ['in', ['get', 'kind'], ['literal', ['inactive', 'limit']]],
						paint: {
							'line-color': colorOf as never,
							'line-width': ['case', ['get', 'selected'], 3, 1.5] as never,
							'line-dasharray': [3, 2]
						}
					});
					m.addLayer({
						id: 'centers-dot',
						type: 'circle',
						source: 'centers',
						filter: ['!=', ['get', 'kind'], 'limit'],
						paint: {
							'circle-radius': 3.5,
							'circle-color': colorOf as never,
							'circle-stroke-color': '#ffffff',
							'circle-stroke-width': 1.5
						}
					});
					m.on('click', 'areas-fill', (e) => {
						if (pickable) return;
						const id = e.features?.[0]?.properties?.id;
						if (id !== undefined) onselect?.(id);
					});
					m.on('mouseenter', 'areas-fill', () => {
						if (!pickable) m.getCanvas().style.cursor = 'pointer';
					});
					m.on('mouseleave', 'areas-fill', () => {
						m.getCanvas().style.cursor = pickable ? 'crosshair' : '';
					});
					ready = true;
				});

				map.on('click', (e) => {
					if (!pickable) return;
					skipNextFit = true;
					onpick?.(e.lngLat.lat, e.lngLat.lng);
				});

				map.on('error', (e) => {
					const sourceId = (e as unknown as { sourceId?: string }).sourceId;
					if (sourceId === 'osm') tilesFailed = true;
				});
				map.on('sourcedata', (e) => {
					if (e.sourceId === 'osm' && 'tile' in e && e.tile) tilesFailed = false;
				});
			} catch {
				// No WebGL, or the map library did not load: the page works without the map.
				failed = true;
			}
		})();
		return () => {
			disposed = true;
			marker?.remove();
			map?.remove();
			map = undefined;
		};
	});

	$effect(() => {
		const areas = areaData;
		const centers = centerData;
		// `ready` is read first: an effect that returned before reading it would never re-run.
		if (!ready || !map) return;
		(map.getSource('areas') as GeoJSONSource | undefined)?.setData(areas as never);
		(map.getSource('centers') as GeoJSONSource | undefined)?.setData(centers as never);
	});

	$effect(() => {
		const p = point;
		if (!ready || !map || !MarkerCtor) return;
		if (!p) {
			marker?.remove();
			marker = undefined;
			return;
		}
		if (!marker) {
			const el = document.createElement('div');
			el.className = 'area-map-pin';
			marker = new MarkerCtor({ element: el }).setLngLat([p.lng, p.lat]).addTo(map);
		} else {
			marker.setLngLat([p.lng, p.lat]);
		}
	});

	$effect(() => {
		const canvas = map?.getCanvas();
		if (ready && canvas) canvas.style.cursor = pickable ? 'crosshair' : '';
	});

	$effect(() => {
		focusKey;
		if (!ready || !map) return;
		if (skipNextFit) {
			skipNextFit = false;
			return;
		}
		const m = map;
		untrack(() => {
			const sel = circles.find((c) => c.id === selectedId);
			const own = sel ?? circles.find((c) => c.kind === 'draft' || c.kind === 'limit');
			if (sel || (point && own)) {
				const c = own!;
				m.fitBounds(circleBounds(c.lat, c.lng, c.radius_m), { padding: 40, maxZoom: 15, duration: 400 });
			} else if (point) {
				m.flyTo({ center: [point.lng, point.lat], zoom: Math.max(m.getZoom(), 12), duration: 400 });
			} else if (circles.length) {
				const bounds = circles.map((c) => circleBounds(c.lat, c.lng, c.radius_m));
				const west = Math.min(...bounds.map((b) => b[0][0]));
				const south = Math.min(...bounds.map((b) => b[0][1]));
				const east = Math.max(...bounds.map((b) => b[1][0]));
				const north = Math.max(...bounds.map((b) => b[1][1]));
				m.fitBounds([[west, south], [east, north]], { padding: 40, maxZoom: 13, duration: 0 });
			}
		});
	});
</script>

<div class={cx('relative overflow-hidden rounded-card border border-line bg-gray-100', className)}>
	{#if failed}
		<div role="status" class="flex h-full min-h-32 items-center justify-center gap-2 p-6 text-center text-sm text-ink-muted">
			<Icon name="info" size={16} />
			<span>Žemėlapio įkelti nepavyko. Sąrašas ir formos veikia ir be jo.</span>
		</div>
	{:else}
		<!-- maplibre's own CSS sets position: relative on this element, so it is sized by height, not inset. -->
		<div bind:this={container} class="h-full w-full" role="region" aria-label="Žemėlapis"></div>
		{#if tilesFailed}
			<p
				role="status"
				class="absolute left-2 right-14 top-2 flex items-center gap-2 rounded-control bg-surface px-3 py-2 text-xs text-ink-muted shadow-overlay"
			>
				<Icon name="info" size={14} class="shrink-0" />
				Žemėlapio fono nepavyko įkelti (gal nėra interneto). Apskritimai rodomi be jo.
			</p>
		{/if}
	{/if}
</div>

<style>
	/* The pin: a brand dot with a white ring. Built by maplibre outside the component's DOM. */
	:global(.area-map-pin) {
		width: 18px;
		height: 18px;
		border-radius: 9999px;
		background: #2a58c4;
		border: 3px solid #ffffff;
		box-shadow: 0 1px 4px rgb(21 26 36 / 0.4);
	}
</style>
