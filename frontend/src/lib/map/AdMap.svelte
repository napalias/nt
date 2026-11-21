<script lang="ts">
	/**
	 * The ad map: one pin per ad, clustered, with the disliked areas shaded and the home point.
	 *
	 * Pins are a MapLibre GeoJSON source (cheap, thousands at once). Counts on clusters and on
	 * town-centre groups are HTML buttons, not map text, because map text needs a glyph server
	 * and the app must not call one. City-level ads (all on the town centre) are drawn as hollow
	 * rings and grouped per coordinate: they are never drawn as if they were exact.
	 *
	 * The component only draws and reports: the page owns the data, the selection and the URL.
	 */
	import { onMount } from 'svelte';
	import maplibregl from 'maplibre-gl';
	import type {
		GeoJSONSource,
		Map as MapLibreMap,
		MapMouseEvent,
		Marker,
		Popup,
		StyleSpecification
	} from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import type { DislikedLocation, MapPoint } from '$lib/api/app';
	import { formatDistance, formatPrice, plural } from '$lib/ui';
	import { circlePolygon } from '$lib/geo';
	import {
		boundsOf,
		groupApproximate,
		isApproximate,
		pinKind,
		pinShape,
		type PinKind,
		type ViewState
	} from './geo';
	import {
		APPROX_SQUARE,
		HOME_COLOUR,
		MAP_BACKGROUND,
		PIN_STROKE,
		PIN_STYLES,
		ZONE_COLOUR,
		squareSide
	} from './pins';

	interface Props {
		points: MapPoint[];
		disliked: DislikedLocation[];
		home: { lat: number; lng: number; label: string } | null;
		/** Ads whose pins are drawn with the selection ring. */
		selectedIds: number[];
		/** Where the map starts; moving it afterwards goes through `jumpTo` / `fitTo`. */
		initialView: ViewState;
		/** A pin, a town-centre group or a cluster that cannot be split further was chosen. */
		onpick: (ids: number[]) => void;
		/** The empty map was tapped. */
		onclear: () => void;
		/** The camera stopped (user or program). */
		onviewchange: (view: ViewState) => void;
		/** Bindable: the base tiles could not be loaded (offline). Pins still work. */
		tilesFailed?: boolean;
		/** Bindable: the map could not start at all (no WebGL). */
		unavailable?: boolean;
	}

	let {
		points,
		disliked,
		home,
		selectedIds,
		initialView,
		onpick,
		onclear,
		onviewchange,
		tilesFailed = $bindable(false),
		unavailable = $bindable(false)
	}: Props = $props();

	const ADS = 'ads';
	const APPROX = 'approx';
	const ZONES = 'zones';
	/** Above this zoom the pins are no longer clustered. */
	const CLUSTER_MAX_ZOOM = 15;
	/** Tapping a cluster never zooms in past this. */
	const MAX_EXPAND_ZOOM = 17;
	/** Two pins closer than this (about 5 m) count as the same spot. */
	const SAME_SPOT_DEG = 0.00005;

	// MapLibre expressions are loosely typed arrays; the strict spec types are not worth fighting.
	/* eslint-disable @typescript-eslint/no-explicit-any */
	type Expr = any;
	/* eslint-enable @typescript-eslint/no-explicit-any */

	let container: HTMLDivElement;
	let map: MapLibreMap | undefined;
	let ready = $state(false);
	let popup: Popup | undefined;
	let homeMarker: Marker | undefined;
	const clusterMarkers = new Map<number, Marker>();
	let groupMarkers: Marker[] = [];

	const pointsById = $derived(new Map(points.map((p) => [p.id, p])));

	// --- Camera, for the page ---------------------------------------------------------------

	export function jumpTo(view: ViewState): void {
		map?.jumpTo({ center: [view.lng, view.lat], zoom: view.zoom });
	}

	/** Fit the camera around the pins (nothing happens when there are none). */
	export function fitTo(items: { lat: number; lng: number }[]): void {
		const bounds = boundsOf(items);
		if (!map || !bounds) return;
		map.fitBounds(bounds, { padding: 48, maxZoom: 15, duration: 0 });
	}

	// --- Style and layers -------------------------------------------------------------------

	const style: StyleSpecification = {
		version: 8,
		sources: {
			osm: {
				type: 'raster',
				tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
				tileSize: 256,
				maxzoom: 19,
				attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
			}
		},
		layers: [
			{ id: 'background', type: 'background', paint: { 'background-color': MAP_BACKGROUND } },
			{ id: 'osm', type: 'raster', source: 'osm' }
		]
	};

	const kinds = Object.keys(PIN_STYLES) as PinKind[];
	function byKind(pick: (kind: PinKind) => string | number, fallback: string | number): Expr {
		return ['match', ['get', 'kind'], ...kinds.flatMap((k) => [k, pick(k)]), fallback];
	}
	const empty = { type: 'FeatureCollection', features: [] } as GeoJSON.FeatureCollection;

	// Land is drawn as a square, buildings as the round pins below. A circle layer cannot draw
	// a square, so the squares are small images made here, one per status colour, and shown
	// by symbol layers. Drawn at twice the size so they stay sharp on a dense screen.
	const IMAGE_SCALE = 2;
	const isSquare: Expr = ['==', ['get', 'shape'], 'square'];
	const notSquare: Expr = ['!=', ['get', 'shape'], 'square'];

	function squareImage(side: number, stroke: number, fill: string, line: string): ImageData {
		const pad = 1; // room for the anti-aliased edge
		const size = (side + 2 * pad) * IMAGE_SCALE;
		const canvas = document.createElement('canvas');
		canvas.width = size;
		canvas.height = size;
		const ctx = canvas.getContext('2d')!;
		ctx.scale(IMAGE_SCALE, IMAGE_SCALE);
		const inset = pad + stroke / 2;
		ctx.beginPath();
		ctx.roundRect(inset, inset, side - stroke, side - stroke, 2);
		ctx.fillStyle = fill;
		ctx.fill();
		ctx.lineWidth = stroke;
		ctx.strokeStyle = line;
		ctx.stroke();
		return ctx.getImageData(0, 0, size, size);
	}

	function addSquareImages(m: MapLibreMap): void {
		for (const kind of kinds) {
			const style = PIN_STYLES[kind];
			m.addImage(
				`plot-${kind}`,
				squareImage(squareSide(style.radius), PIN_STROKE, style.fill, style.stroke),
				{ pixelRatio: IMAGE_SCALE }
			);
			m.addImage(
				`plot-approx-${kind}`,
				squareImage(APPROX_SQUARE.side, APPROX_SQUARE.stroke, '#ffffff', style.ring),
				{ pixelRatio: IMAGE_SCALE }
			);
		}
	}

	function addLayers(m: MapLibreMap): void {
		addSquareImages(m);
		m.addSource(ZONES, { type: 'geojson', data: empty });
		m.addSource(ADS, {
			type: 'geojson',
			data: empty,
			cluster: true,
			clusterRadius: 44,
			clusterMaxZoom: CLUSTER_MAX_ZOOM
		});
		m.addSource(APPROX, { type: 'geojson', data: empty });

		m.addLayer({
			id: 'zones-fill',
			type: 'fill',
			source: ZONES,
			paint: { 'fill-color': ZONE_COLOUR, 'fill-opacity': 0.16 }
		});
		m.addLayer({
			id: 'zones-line',
			type: 'line',
			source: ZONES,
			paint: { 'line-color': ZONE_COLOUR, 'line-opacity': 0.7, 'line-width': 1.5 }
		});
		// A city-level ad on its own: a hollow ring (groups of several are HTML buttons).
		m.addLayer({
			id: 'approx-ring',
			type: 'circle',
			source: APPROX,
			filter: ['all', ['==', ['get', 'count'], 1], notSquare],
			paint: {
				'circle-radius': 8,
				'circle-color': '#ffffff',
				'circle-stroke-width': 3,
				'circle-stroke-color': byKind((k) => PIN_STYLES[k].ring, '#4f5667')
			}
		});
		// The same for a plot: a hollow square.
		m.addLayer({
			id: 'approx-plot',
			type: 'symbol',
			source: APPROX,
			filter: ['all', ['==', ['get', 'count'], 1], isSquare],
			layout: {
				'icon-image': ['concat', 'plot-approx-', ['get', 'kind']],
				'icon-allow-overlap': true,
				'icon-ignore-placement': true
			}
		});
		m.addLayer({
			id: 'ads-pin',
			type: 'circle',
			source: ADS,
			filter: ['all', ['!', ['has', 'point_count']], notSquare],
			paint: {
				'circle-radius': byKind((k) => PIN_STYLES[k].radius, 6),
				'circle-color': byKind((k) => PIN_STYLES[k].fill, '#4f5667'),
				'circle-stroke-width': PIN_STROKE,
				'circle-stroke-color': byKind((k) => PIN_STYLES[k].stroke, '#ffffff')
			}
		});
		// Land: the same colours as squares.
		m.addLayer({
			id: 'ads-plot',
			type: 'symbol',
			source: ADS,
			filter: ['all', ['!', ['has', 'point_count']], isSquare],
			layout: {
				'icon-image': ['concat', 'plot-', ['get', 'kind']],
				'icon-allow-overlap': true,
				'icon-ignore-placement': true
			}
		});
		for (const [id, source] of [
			['ads-selected', ADS],
			['approx-selected', APPROX]
		] as const) {
			m.addLayer({
				id,
				type: 'circle',
				source,
				filter: ['in', ['get', 'id'], ['literal', []]],
				paint: {
					// A square reaches further out at its corners than a round pin of the same size.
					'circle-radius': ['case', isSquare, 16, 13],
					'circle-color': '#ffffff',
					'circle-opacity': 0,
					'circle-stroke-width': 2.5,
					'circle-stroke-color': '#151a24'
				}
			});
		}
	}

	// --- Feeding the sources ----------------------------------------------------------------

	function pointFeature(p: MapPoint, extra: Record<string, unknown> = {}): GeoJSON.Feature {
		return {
			type: 'Feature',
			geometry: { type: 'Point', coordinates: [p.lng, p.lat] },
			properties: { id: p.id, kind: pinKind(p), shape: pinShape(p), ...extra }
		};
	}

	function clearClusterMarkers(): void {
		for (const marker of clusterMarkers.values()) marker.remove();
		clusterMarkers.clear();
	}

	function clusterButton(count: number): HTMLButtonElement {
		const size = count < 10 ? 40 : count < 100 ? 46 : 54;
		const el = document.createElement('button');
		el.type = 'button';
		el.className =
			'flex items-center justify-center rounded-full border-2 border-white bg-gray-700 text-sm font-semibold tabular-nums text-white shadow-raised hover:bg-gray-800';
		el.style.width = `${size}px`;
		el.style.height = `${size}px`;
		el.textContent = String(count);
		return el;
	}

	function groupButton(count: number): HTMLButtonElement {
		const el = document.createElement('button');
		el.type = 'button';
		el.className =
			'flex size-10 items-center justify-center rounded-full border-[3px] border-ink-muted bg-surface text-sm font-semibold tabular-nums text-ink hover:bg-gray-50';
		el.textContent = String(count);
		return el;
	}

	/**
	 * Put an HTML element on the map. The label is set after the marker is added: MapLibre
	 * gives every marker element its own generic aria-label, which would hide ours.
	 */
	function addMarker(m: MapLibreMap, el: HTMLElement, lng: number, lat: number, label: string) {
		const marker = new maplibregl.Marker({ element: el }).setLngLat([lng, lat]).addTo(m);
		el.setAttribute('aria-label', label);
		return marker;
	}

	/** Cluster bubbles for whatever is on screen now (map text would need a glyph server). */
	function syncClusters(): void {
		const m = map;
		if (!m || !m.getSource(ADS) || !m.isSourceLoaded(ADS)) return;
		const seen = new Set<number>();
		for (const feature of m.querySourceFeatures(ADS, { filter: ['has', 'point_count'] })) {
			const id = Number(feature.properties?.cluster_id);
			if (!Number.isFinite(id) || seen.has(id)) continue;
			seen.add(id);
			if (clusterMarkers.has(id)) continue;
			const count = Number(feature.properties?.point_count);
			const [lng, lat] = (feature.geometry as GeoJSON.Point).coordinates;
			const el = clusterButton(count);
			el.addEventListener('click', (event) => {
				event.stopPropagation(); // else the map sees an empty-map click and closes the card
				void expandCluster(id, [lng, lat]);
			});
			const label = `${count} ${plural(count, 'skelbimas', 'skelbimai', 'skelbimų')}, priartinti`;
			clusterMarkers.set(id, addMarker(m, el, lng, lat, label));
		}
		for (const [id, marker] of clusterMarkers) {
			if (!seen.has(id)) {
				marker.remove();
				clusterMarkers.delete(id);
			}
		}
	}

	async function expandCluster(id: number, center: [number, number]): Promise<void> {
		const m = map;
		if (!m) return;
		const source = m.getSource(ADS) as GeoJSONSource;
		try {
			const zoom = await source.getClusterExpansionZoom(id);
			if (zoom > CLUSTER_MAX_ZOOM) {
				// Past the last clustering zoom the pins are drawn one by one. If they all sit on
				// (nearly) the same spot they never separate: list them instead of zooming in vain.
				const leaves = await source.getClusterLeaves(id, 100, 0);
				const spots = leaves.map((leaf) => (leaf.geometry as GeoJSON.Point).coordinates);
				const spread = (axis: 0 | 1) =>
					Math.max(...spots.map((s) => s[axis])) - Math.min(...spots.map((s) => s[axis]));
				if (spread(0) < SAME_SPOT_DEG && spread(1) < SAME_SPOT_DEG) {
					onpick(leaves.map((leaf) => Number(leaf.properties?.id)));
					return;
				}
			}
			m.easeTo({ center, zoom: Math.min(zoom, MAX_EXPAND_ZOOM) });
		} catch {
			// The source was replaced while the question was in flight; the next tap works.
		}
	}

	// Points: exact ones feed the clustered source, city-level ones are grouped per coordinate.
	$effect(() => {
		const m = map;
		if (!ready || !m) return;
		const exact = points.filter((p) => !isApproximate(p));
		const groups = groupApproximate(points.filter(isApproximate));

		(m.getSource(ADS) as GeoJSONSource).setData({
			type: 'FeatureCollection',
			features: exact.map((p) => pointFeature(p))
		});
		(m.getSource(APPROX) as GeoJSONSource).setData({
			type: 'FeatureCollection',
			features: groups.map((g) => {
				const first = pointsById.get(g.ids[0]);
				const feature: GeoJSON.Feature = {
					type: 'Feature',
					geometry: { type: 'Point', coordinates: [g.lng, g.lat] },
					properties: {
						id: g.ids[0],
						count: g.ids.length,
						kind: first ? pinKind(first) : 'plain',
						shape: first ? pinShape(first) : 'round'
					}
				};
				return feature;
			})
		});

		clearClusterMarkers();
		for (const marker of groupMarkers) marker.remove();
		groupMarkers = groups
			.filter((g) => g.ids.length > 1)
			.map((g) => {
				const el = groupButton(g.ids.length);
				el.addEventListener('click', (event) => {
					event.stopPropagation();
					onpick(g.ids);
				});
				const n = g.ids.length;
				const label = `${n} ${plural(n, 'skelbimas', 'skelbimai', 'skelbimų')}, vieta tiksliai nežinoma`;
				return addMarker(m, el, g.lng, g.lat, label);
			});
	});

	// The shaded disliked areas, as real-radius polygons.
	$effect(() => {
		const m = map;
		if (!ready || !m) return;
		(m.getSource(ZONES) as GeoJSONSource).setData({
			type: 'FeatureCollection',
			features: disliked.map((zone) => ({
				type: 'Feature',
				geometry: circlePolygon(zone.lng, zone.lat, zone.radius_m),
				properties: { id: zone.id }
			}))
		});
	});

	// The selection ring.
	$effect(() => {
		const m = map;
		if (!ready || !m) return;
		const filter: Expr = ['in', ['get', 'id'], ['literal', selectedIds]];
		m.setFilter('ads-selected', filter);
		m.setFilter('approx-selected', filter);
	});

	// The home point: a distinct marker, never clustered.
	$effect(() => {
		const m = map;
		homeMarker?.remove();
		homeMarker = undefined;
		if (!ready || !m || !home) return;
		const el = document.createElement('div');
		el.className =
			'flex size-9 items-center justify-center rounded-full border-2 border-white shadow-raised';
		el.style.background = HOME_COLOUR;
		const homeLabel = home.label ? `Namų taškas: ${home.label}` : 'Namų taškas';
		el.setAttribute('role', 'img');
		el.title = homeLabel;
		el.innerHTML =
			'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="#ffffff" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m3 11 9-8 9 8"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/></svg>';
		homeMarker = addMarker(m, el, home.lng, home.lat, homeLabel);
	});

	// --- Popups and clicks ------------------------------------------------------------------

	function showPopup(lngLat: [number, number], title: string, detail: string): void {
		const m = map;
		if (!m) return;
		const node = document.createElement('div');
		const strong = document.createElement('p');
		strong.className = 'ad-map-popup-title';
		strong.textContent = title;
		node.append(strong);
		if (detail) {
			const rest = document.createElement('p');
			rest.className = 'ad-map-popup-detail';
			rest.textContent = detail;
			node.append(rest);
		}
		popup ??= new maplibregl.Popup({
			closeButton: false,
			closeOnClick: false,
			offset: 12,
			maxWidth: '260px'
		});
		popup.setLngLat(lngLat).setDOMContent(node).addTo(m);
	}

	function hidePopup(): void {
		popup?.remove();
	}

	function pinsAt(e: MapMouseEvent): GeoJSON.Feature[] {
		const m = map!;
		const reach = window.matchMedia('(pointer: coarse)').matches ? 20 : 10;
		const box: [[number, number], [number, number]] = [
			[e.point.x - reach, e.point.y - reach],
			[e.point.x + reach, e.point.y + reach]
		];
		return m.queryRenderedFeatures(box, {
			layers: ['ads-pin', 'ads-plot', 'approx-ring', 'approx-plot']
		});
	}

	function zoneAt(e: MapMouseEvent): DislikedLocation | undefined {
		const [feature] = map!.queryRenderedFeatures(e.point, { layers: ['zones-fill'] });
		const id = Number(feature?.properties?.id);
		return disliked.find((zone) => zone.id === id);
	}

	function describePin(id: number): [string, string] {
		const p = pointsById.get(id);
		if (!p) return ['Skelbimas', ''];
		return [p.title, formatPrice(p.price)];
	}

	function describeZone(zone: DislikedLocation): [string, string] {
		const parts = [`spindulys ${formatDistance(zone.radius_m)}`];
		if (zone.hidden_count > 0) {
			parts.push(
				`paslėpta ${zone.hidden_count} ${plural(zone.hidden_count, 'skelbimas', 'skelbimai', 'skelbimų')}`
			);
		}
		return [zone.label || 'Nemėgstama vieta', parts.join(' · ')];
	}

	function onMouseMove(e: MapMouseEvent): void {
		if (!ready || !map) return;
		const m = map;
		const [pin] = pinsAt(e);
		if (pin) {
			m.getCanvas().style.cursor = 'pointer';
			const [lng, lat] = (pin.geometry as GeoJSON.Point).coordinates;
			const [title, detail] = describePin(Number(pin.properties?.id));
			showPopup([lng, lat], title, detail);
			return;
		}
		m.getCanvas().style.cursor = '';
		const zone = zoneAt(e);
		if (zone) {
			const [title, detail] = describeZone(zone);
			showPopup([e.lngLat.lng, e.lngLat.lat], title, detail);
		} else {
			hidePopup();
		}
	}

	function onClick(e: MapMouseEvent): void {
		if (!ready || !map) return;
		const m = map;
		const [pin] = pinsAt(e);
		if (pin) {
			hidePopup();
			const [lng, lat] = (pin.geometry as GeoJSON.Point).coordinates;
			// Pins stacked on exactly the same spot are picked together (a list, not a guess).
			const stacked = pinsAt(e)
				.filter((f) => {
					const [x, y] = (f.geometry as GeoJSON.Point).coordinates;
					return Math.abs(x - lng) < SAME_SPOT_DEG && Math.abs(y - lat) < SAME_SPOT_DEG;
				})
				.map((f) => Number(f.properties?.id));
			onpick([...new Set(stacked)]);
			// On a phone the card is a bottom sheet: lift the pin clear of it.
			if (window.innerWidth < 640) {
				m.easeTo({ center: [lng, lat], offset: [0, -container.clientHeight * 0.18], duration: 300 });
			}
			return;
		}
		const zone = zoneAt(e);
		if (zone) {
			// No hover on a touch screen: a tap on a zone shows its label and stays.
			const [title, detail] = describeZone(zone);
			showPopup([e.lngLat.lng, e.lngLat.lat], title, detail);
			return;
		}
		hidePopup();
		onclear();
	}

	// --- Lifecycle --------------------------------------------------------------------------

	onMount(() => {
		let m: MapLibreMap;
		try {
			m = new maplibregl.Map({
				container,
				style,
				center: [initialView.lng, initialView.lat],
				zoom: initialView.zoom,
				maxZoom: 19,
				dragRotate: false,
				attributionControl: { compact: true }
			});
		} catch {
			// No WebGL (or a blocked context): the page shows its fallback instead of breaking.
			unavailable = true;
			return;
		}
		map = m;
		m.touchZoomRotate.disableRotation();
		m.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');

		m.on('load', () => {
			addLayers(m);
			ready = true;
		});
		m.on('render', syncClusters);
		m.on('mousemove', onMouseMove);
		m.on('click', onClick);
		m.on('moveend', () => {
			const center = m.getCenter();
			onviewchange({ lat: center.lat, lng: center.lng, zoom: m.getZoom() });
		});

		// Base tiles: a failed tile means offline (pins and zones still draw on the plain background).
		m.on('error', (event) => {
			if ((event as unknown as { sourceId?: string }).sourceId === 'osm') tilesFailed = true;
		});
		m.on('data', (event) => {
			const data = event as unknown as { sourceId?: string; tile?: unknown };
			if (data.sourceId === 'osm' && data.tile) tilesFailed = false;
		});

		return () => {
			clearClusterMarkers();
			for (const marker of groupMarkers) marker.remove();
			homeMarker?.remove();
			popup?.remove();
			m.remove();
			map = undefined;
		};
	});
</script>

<div bind:this={container} class="ad-map h-full w-full"></div>

<style>
	/* The popup is browser-default MapLibre chrome: bring it into the app's look. */
	:global(.ad-map .maplibregl-popup-content) {
		padding: 0.5rem 0.75rem;
		border-radius: 0.5rem;
		font-family: inherit;
		font-size: 0.875rem;
		color: #151a24;
		box-shadow:
			0 2px 6px rgb(21 26 36 / 0.08),
			0 14px 32px -8px rgb(21 26 36 / 0.22);
		pointer-events: none;
	}
	:global(.ad-map .ad-map-popup-title) {
		margin: 0;
		font-weight: 500;
		overflow-wrap: anywhere;
	}
	:global(.ad-map .ad-map-popup-detail) {
		margin: 0.125rem 0 0;
		color: #4f5667;
		font-variant-numeric: tabular-nums;
	}
	:global(.ad-map .maplibregl-ctrl-attrib) {
		font-size: 0.75rem;
	}
</style>
