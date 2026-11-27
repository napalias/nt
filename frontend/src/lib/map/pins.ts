/**
 * How each pin kind looks. MapLibre paints with plain colour strings, not Tailwind classes, so
 * the values are mirrored here from `tailwind.config.js` (status colours, DESIGN.md "Status
 * vocabulary"). The legend reads the same table, so the legend and the map cannot drift apart.
 */
import type { PinKind, PinShape } from './geo';

export interface PinStyle {
	label: string;
	fill: string;
	stroke: string;
	radius: number;
	/** Colour of the hollow ring used when the position is only city-level. */
	ring: string;
}

export const PIN_STYLES: Record<PinKind, PinStyle> = {
	// gray-600: an ordinary active ad with no status. ("Skelbimas" would read like the shape key
	// above it, which draws the same grey.)
	plain: { label: 'Be žymos', fill: '#4f5667', stroke: '#ffffff', radius: 6, ring: '#4f5667' },
	// status-new
	new: { label: 'Naujas', fill: '#2347a0', stroke: '#ffffff', radius: 7.5, ring: '#2347a0' },
	// status-drop
	drop: { label: 'Kaina krito', fill: '#146c3a', stroke: '#ffffff', radius: 7.5, ring: '#146c3a' },
	// status-favourite: pale gold fill with the dark gold ring, larger than the rest.
	favourite: { label: 'Mėgstamas', fill: '#f2d98b', stroke: '#8a5a00', radius: 9, ring: '#8a5a00' },
	// status-inactive: ghosted grey.
	inactive: { label: 'Neaktualus', fill: '#cdd2db', stroke: '#5f6677', radius: 6, ring: '#5f6677' },
	// status-hidden: ghosted violet; these pins sit inside the shaded zones.
	hidden: { label: 'Paslėptas', fill: '#dcd5ec', stroke: '#5b4f78', radius: 6, ring: '#5b4f78' }
};

/** The shaded disliked areas use the hidden-status violet, so hidden pins read as "inside". */
export const ZONE_COLOUR = '#5b4f78';

/** Home marker colour: brand-700. */
export const HOME_COLOUR = '#2347a0';

/** The house drawn inside the home marker (24 px grid, white stroke), on the map and in the legend. */
export const HOME_ICON_PATHS = '<path d="m3 11 9-8 9 8"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/>';

/** Map background shown under the tiles (and instead of them when they cannot load). */
export const MAP_BACKGROUND = '#eef0f4';

/** Order of the kinds in the legend. */
export const PIN_ORDER: PinKind[] = ['new', 'favourite', 'drop', 'inactive', 'hidden', 'plain'];

/** What each shape stands for (the legend's first rows). Buildings other than houses are round too. */
export const SHAPE_LABELS: Record<PinShape, string> = { round: 'Namas', square: 'Sklypas' };

/** Stroke width of a pin, as the round pins are painted. */
export const PIN_STROKE = 2;

/**
 * Outer side of a square pin, in CSS pixels. A square of a circle's full width looks heavier
 * than the circle, so it is drawn a little narrower: the two then read as the same size.
 */
export const squareSide = (radius: number): number => Math.round(2 * radius + PIN_STROKE + 1);

/** The hollow square of a plot whose position is only known to the town (as the hollow ring). */
export const APPROX_SQUARE = { side: 19, stroke: 3 };
