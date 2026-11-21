/**
 * Ground geometry shared by the list, the map and the location pages: the distance between
 * two points, a circle of a given radius as a polygon, and a circle's bounding box. Pure
 * functions, no DOM, no MapLibre.
 */

/** Distance in metres between two points on the earth (haversine). */
export function distanceM(lat1: number, lng1: number, lat2: number, lng2: number): number {
	const rad = Math.PI / 180;
	const dLat = (lat2 - lat1) * rad;
	const dLng = (lng2 - lng1) * rad;
	const a =
		Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLng / 2) ** 2;
	return 6371000 * 2 * Math.asin(Math.min(1, Math.sqrt(a)));
}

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

const METERS_PER_DEGREE = 111_320;

/** `[[west, south], [east, north]]` of a circle. */
export function circleBounds(lat: number, lng: number, radiusM: number): [[number, number], [number, number]] {
	const dLat = radiusM / METERS_PER_DEGREE;
	const dLng = radiusM / (METERS_PER_DEGREE * Math.cos((lat * Math.PI) / 180));
	return [
		[lng - dLng, lat - dLat],
		[lng + dLng, lat + dLat]
	];
}
