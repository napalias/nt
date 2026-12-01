/**
 * A Google Maps link for an ad, opened in a new tab from the card, the ad page, triage and
 * the map sheet. Google gets the place as precise as we know it:
 *
 * - an exact pin (the portal gave coordinates): the coordinates;
 * - otherwise (a street or town-centre pin, or none): the address as the portal wrote it, with
 *   the town and municipality added when it does not name them, so Google finds the street or
 *   the town itself instead of our approximate pin;
 * - no address at all: the pin we have, whatever its precision.
 */

export interface MapsPlace {
	address_raw: string;
	city: string;
	municipality: string;
	lat: number | null;
	lng: number | null;
	location_precision: string;
}

const SEARCH = 'https://www.google.com/maps/search/?api=1&query=';

/** "Penkininkų g., Kretingos m., Kretingos r. sav., Lietuva"; '' when nothing is known. */
export function placeQuery(place: Pick<MapsPlace, 'address_raw' | 'city' | 'municipality'>): string {
	const parts: string[] = [];
	for (const part of [place.address_raw, place.city, place.municipality]) {
		const text = part.trim();
		if (!text) continue;
		const known = parts.join(', ').toLowerCase();
		// "Kretingos m." already names Kretinga: compare on the stem.
		const stem = text.toLowerCase().slice(0, Math.max(4, text.length - 3));
		if (!known.includes(stem)) parts.push(text);
	}
	return parts.length ? `${parts.join(', ')}, Lietuva` : '';
}

/** The link, or null when the ad names no place and has no pin. */
export function googleMapsUrl(place: MapsPlace): string | null {
	const hasPin = place.lat !== null && place.lng !== null;
	const coords = hasPin ? `${place.lat},${place.lng}` : '';
	const query =
		place.location_precision === 'exact' && coords ? coords : placeQuery(place) || coords;
	return query ? SEARCH + encodeURIComponent(query) : null;
}
