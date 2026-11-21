/**
 * Wording for the change log of an ad ("Pakeitimų istorija"): what the seller changed besides
 * the price. The field names are the model columns `CHANGE_LOG_FIELDS` in
 * backend/apps/listings/store.py can record; the values arrive already written in Lithuanian.
 */

const FIELD_LABELS: Record<string, string> = {
	title: 'Pavadinimas',
	description: 'Aprašymas',
	area_sqm: 'Plotas',
	plot_area_ares: 'Sklypas',
	rooms: 'Kambariai',
	year_built: 'Statybos metai',
	address_raw: 'Adresas',
	photo_urls: 'Nuotraukų skaičius',
	is_reserved: 'Rezervuotas',
	land_purpose: 'Paskirtis',
	utilities: 'Komunikacijos',
	property_type: 'Tipas'
};

/** The Lithuanian name of a changed field; an unknown column is shown as it is. */
export const changeFieldLabel = (field: string): string => FIELD_LABELS[field] ?? field;

/** An empty value means "none": show a dash. */
export const changeValue = (value: string): string => (value.trim() ? value : '—');

/** Values this long are stacked ("Buvo" over "Tapo") instead of set on one line with an arrow. */
const INLINE_MAX = 28;

export const isShortChange = (oldValue: string, newValue: string): boolean =>
	changeValue(oldValue).length <= INLINE_MAX && changeValue(newValue).length <= INLINE_MAX;
