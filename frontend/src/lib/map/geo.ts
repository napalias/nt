/**
 * Pure helpers for the ad map: geodesic circles, the `at=lat,lng,zoom` URL value, how a map
 * point is classified (which pin it gets) and how city-level points are grouped. No DOM, no
 * MapLibre, so everything here can be reasoned about without a browser.
 */
import type { MapPoint } from '$lib/api/app';

const EARTH_RADIUS_M = 6371008.8;

/**
 * A circle of `radiusM` metres around a point, as a GeoJSON polygon. Every vertex is the
 * destination of a great-circle bearing from the centre, so the shape is right at every
 * zoom and latitude (a pixel-radius circle layer would not be).
 */
export function circlePolygon(
	lng: number,
	lat: number,
	radiusM: number,
	steps = 72
): GeoJSON.Polygon {
	const angular = radiusM / EARTH_RADIUS_M;
	const lat1 = (lat * Math.PI) / 180;
	const lng1 = (lng * Math.PI) / 180;
	const ring: [number, number][] = [];
	for (let i = 0; i < steps; i++) {
		const bearing = (2 * Math.PI * i) / steps;
		const lat2 = Math.asin(
			Math.sin(lat1) * Math.cos(angular) + Math.cos(lat1) * Math.sin(angular) * Math.cos(bearing)
		);
		const lng2 =
			lng1 +
			Math.atan2(
				Math.sin(bearing) * Math.sin(angular) * Math.cos(lat1),
				Math.cos(angular) - Math.sin(lat1) * Math.sin(lat2)
			);
		ring.push([(((lng2 * 180) / Math.PI + 540) % 360) - 180, (lat2 * 180) / Math.PI]);
	}
	ring.push(ring[0]);
	return { type: 'Polygon', coordinates: [ring] };
}

// --- The map position in the URL: ?at=55.8835,21.242,12.5 -------------------------------------

export interface ViewState {
	lat: number;
	lng: number;
	zoom: number;
}

export function parseView(raw: string | null): ViewState | null {
	if (!raw) return null;
	const parts = raw.split(',').map(Number);
	if (parts.length !== 3 || parts.some((n) => !Number.isFinite(n))) return null;
	const [lat, lng, zoom] = parts;
	if (Math.abs(lat) > 90 || Math.abs(lng) > 180 || zoom < 0 || zoom > 22) return null;
	return { lat, lng, zoom };
}

export function formatView(view: ViewState): string {
	return `${view.lat.toFixed(5)},${view.lng.toFixed(5)},${view.zoom.toFixed(2)}`;
}

// --- Pins -------------------------------------------------------------------------------------

/**
 * Which pin an ad gets. One kind per ad, the first that applies: a favourite is a decision
 * the owner already made, so it wins; hidden and inactive come next because they must read as
 * "set aside"; then new, then price dropped.
 */
export type PinKind = 'favourite' | 'hidden' | 'inactive' | 'new' | 'drop' | 'plain';

export function pinKind(point: MapPoint): PinKind {
	if (point.is_favourite) return 'favourite';
	if (point.is_hidden) return 'hidden';
	if (!point.is_active) return 'inactive';
	if (point.is_new) return 'new';
	if (point.price_dropped) return 'drop';
	return 'plain';
}

/**
 * City-level (or unknown) precision means the point is the town centre, not the ad: it must
 * not look exact. Street-level and exact points are drawn as real positions.
 */
export function isApproximate(point: MapPoint): boolean {
	return point.location_precision === 'city' || point.location_precision === '';
}

export interface ApproxGroup {
	lat: number;
	lng: number;
	ids: number[];
}

/** City-level ads share one coordinate per town: fold them into one group per coordinate. */
export function groupApproximate(points: MapPoint[]): ApproxGroup[] {
	const groups = new Map<string, ApproxGroup>();
	for (const point of points) {
		const key = `${point.lat.toFixed(5)},${point.lng.toFixed(5)}`;
		const group = groups.get(key);
		if (group) group.ids.push(point.id);
		else groups.set(key, { lat: point.lat, lng: point.lng, ids: [point.id] });
	}
	return [...groups.values()];
}

/** [[west, south], [east, north]] around the points, or null when there are none. */
export function boundsOf(
	points: { lat: number; lng: number }[]
): [[number, number], [number, number]] | null {
	if (!points.length) return null;
	let west = Infinity;
	let south = Infinity;
	let east = -Infinity;
	let north = -Infinity;
	for (const p of points) {
		west = Math.min(west, p.lng);
		east = Math.max(east, p.lng);
		south = Math.min(south, p.lat);
		north = Math.max(north, p.lat);
	}
	return [
		[west, south],
		[east, north]
	];
}
