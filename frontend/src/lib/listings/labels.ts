/** Lithuanian names for the feed's enum-like strings. Unknown values pass through unchanged. */
import { formatArea, formatNumber, formatPlot, formatRelativeDate } from '$lib/ui/format';

const PROPERTY_TYPES: Record<string, string> = {
	house: 'Namas',
	flat: 'Butas',
	plot: 'Sklypas',
	commercial: 'Komercinis',
	cottage: 'Sodyba',
	part_of_house: 'Namo dalis'
};

export const propertyTypeLabel = (value: string): string => PROPERTY_TYPES[value] ?? value;

const INACTIVE_REASONS: Record<string, string> = {
	not_seen: 'neberasta nuskaitant',
	gone: 'pašalintas iš svetainės',
	stale: 'nebegalioja',
	manual: 'išjungta rankiniu būdu'
};

export const inactiveReasonLabel = (value: string): string => INACTIVE_REASONS[value] ?? '';

/** "Kretinga, Kretingos r. sav." without repeating a part the city and municipality share. */
export const placeLine = (city: string, municipality: string): string =>
	[city, municipality].filter((part, i, all) => part && all.indexOf(part) === i).join(', ');

/** The fields the shared card helpers read: a feed ad and a detail ad both fit. */
export interface FactsSource {
	property_type: string;
	area_sqm?: number | null;
	plot_area_ares?: number | null;
	rooms?: number | null;
	year_built?: number | null;
	land_purpose_label: string;
	utility_labels: string[];
}

/**
 * The facts line of a card or of triage: type, floor area, plot, rooms, year. On a plot the type
 * already says "plot", so its area reads "Sklypas · 25 a"; on a house it is "20 a sklypas".
 */
export function factsLine(item: FactsSource): string {
	const isPlot = item.property_type === 'plot';
	return [
		propertyTypeLabel(item.property_type),
		item.area_sqm ? formatArea(item.area_sqm) : '',
		item.plot_area_ares
			? isPlot
				? formatPlot(item.plot_area_ares)
				: `${formatPlot(item.plot_area_ares)} sklypas`
			: '',
		item.rooms ? `${item.rooms} kamb.` : '',
		item.year_built ? `${item.year_built} m.` : ''
	]
		.filter(Boolean)
		.join(' · ');
}

/** Land: the purpose and the utilities as one quiet line ('' when the scan found neither). */
export const landLine = (item: Pick<FactsSource, 'land_purpose_label' | 'utility_labels'>): string =>
	[item.land_purpose_label, item.utility_labels.join(', ')].filter(Boolean).join(' · ');

/**
 * How long an ad has been on the market, worded one way everywhere (card, triage, compare, print
 * sheet). `value` is what a table cell under "Skelbiama" prints, `text` the whole phrase for a
 * line of text. Under a day the days count says nothing: the line says when the ad was found
 * ("Rastas prieš 7 min."), while a table cell says "šiandien" (a moment would be stale on paper).
 */
export function marketAge(
	item: { days_on_market: number; first_seen_at: string },
	now: Date = new Date()
): { value: string; text: string } {
	if (item.days_on_market >= 1) {
		const value = `${formatNumber(item.days_on_market)} d.`;
		return { value, text: `Skelbiama ${value}` };
	}
	const found = formatRelativeDate(item.first_seen_at, now) || 'šiandien';
	return { value: 'šiandien', text: `Rastas ${found}` };
}
