/** Lithuanian names of the property types the API knows (backend `Listing.PropertyType`). */
export const PROPERTY_TYPE_LABELS: Record<string, string> = {
	house: 'Namas',
	flat: 'Butas',
	plot: 'Sklypas',
	commercial: 'Komercinis',
	cottage: 'Sodyba',
	part_of_house: 'Namo dalis'
};

export function propertyTypeLabel(value: string): string {
	return PROPERTY_TYPE_LABELS[value] ?? value;
}
