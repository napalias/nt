/** Lithuanian names for the feed's enum-like strings. Unknown values pass through unchanged. */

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
