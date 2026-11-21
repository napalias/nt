/**
 * Small geometry and unit helpers for the location pages. Pure functions, no DOM.
 * The limits mirror `AREA_RADIUS_MIN_M`, `AREA_RADIUS_MAX_M` and `HOME_DISTANCE_MAX_M` in the
 * backend settings. They only set the min/max of the inputs; the API stays the judge and its
 * 422 answer is shown next to the field.
 */

export const AREA_RADIUS_MIN_M = 100;
export const AREA_RADIUS_MAX_M = 100_000;
export const HOME_DISTANCE_MAX_M = 500_000;

/** Where the map opens when nothing is selected: Kretinga, the owner's current search area. */
export const DEFAULT_CENTER = { lat: 55.8835, lng: 21.242 };

/** Pre-filled when the owner switches the distance limit on and has not typed one yet. */
export const DEFAULT_LIMIT_KM = 20;

export interface LatLng {
	lat: number;
	lng: number;
}

const METERS_PER_DEGREE = 111_320;

/** The ring of a circle on the ground as `[lng, lat]` pairs, closed (first point repeated). */
export function circleRing(lat: number, lng: number, radiusM: number, steps = 72): [number, number][] {
	const dLat = radiusM / METERS_PER_DEGREE;
	const dLng = radiusM / (METERS_PER_DEGREE * Math.cos((lat * Math.PI) / 180));
	const ring: [number, number][] = [];
	for (let i = 0; i < steps; i++) {
		const a = (i / steps) * 2 * Math.PI;
		ring.push([lng + dLng * Math.cos(a), lat + dLat * Math.sin(a)]);
	}
	ring.push(ring[0]);
	return ring;
}

/** `[[west, south], [east, north]]` of a circle. */
export function circleBounds(lat: number, lng: number, radiusM: number): [[number, number], [number, number]] {
	const dLat = radiusM / METERS_PER_DEGREE;
	const dLng = radiusM / (METERS_PER_DEGREE * Math.cos((lat * Math.PI) / 180));
	return [
		[lng - dLng, lat - dLat],
		[lng + dLng, lat + dLat]
	];
}

export const mToKm = (m: number): number => m / 1000;

/** Km typed by the owner to whole metres (the API stores integers). */
export const kmToM = (km: number): number => Math.round(km * 1000);

/** True for a finite number inside the API's radius bounds. */
export function validRadiusKm(km: number | null | undefined): km is number {
	if (typeof km !== 'number' || !Number.isFinite(km)) return false;
	const m = kmToM(km);
	return m >= AREA_RADIUS_MIN_M && m <= AREA_RADIUS_MAX_M;
}

const coordFormat = new Intl.NumberFormat('lt-LT', { minimumFractionDigits: 4, maximumFractionDigits: 4 });

/** "55,8835; 21,2420" */
export function formatCoords(p: LatLng): string {
	return `${coordFormat.format(p.lat)}; ${coordFormat.format(p.lng)}`;
}

/** The first two parts of a geocoder's long name: "Kretinga, Kretingos rajono savivaldybė". */
export function shortLabel(displayName: string): string {
	return displayName
		.split(',')
		.map((part) => part.trim())
		.filter(Boolean)
		.slice(0, 2)
		.join(', ');
}
