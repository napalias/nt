/**
 * The rows of the comparison table: one per fact, each turning an ad into text. Pure functions,
 * so the page only lays them out. A row is hidden when no ad has a value for it; "Tik skirtumai"
 * hides a row whose ads all print the same.
 */
import type { FeedListingDetail } from '$lib/api/app';
import { formatScore, readKeywordHits } from '$lib/listings/keywords';
import { placeLine, propertyTypeLabel } from '$lib/listings/labels';
import {
	formatArea,
	formatDate,
	formatDistance,
	formatNumber,
	formatPlot,
	formatPrice,
	plural
} from '$lib/ui';

/** What a cell prints: a main line and optional smaller lines under it. '' means no value. */
export interface CellText {
	text: string;
	sub?: string[];
}

export interface RowDef {
	key: string;
	label: string;
	cell: (item: FeedListingDetail) => CellText;
	/**
	 * Only for facts where smaller or larger is plainly better for a buyer. The best value is
	 * marked; nothing is marked when all ads tie or fewer than two have a value.
	 */
	best?: { pick: 'min' | 'max'; value: (item: FeedListingDetail) => number | null };
}

const none: CellText = { text: '' };
const t = (text: string, sub?: string[]): CellText => ({ text, sub });

const positive = (n: number | null | undefined): number | null =>
	typeof n === 'number' && Number.isFinite(n) && n > 0 ? n : null;

export const isPlot = (item: FeedListingDetail) => item.property_type === 'plot';

/** Price per m² for anything with a floor area. */
const perSqm = (item: FeedListingDetail) =>
	isPlot(item) ? null : positive(item.price_per_sqm);

/** Price per are (1 a = 100 m²) for plots, where m² of floor means nothing. */
const perAre = (item: FeedListingDetail) =>
	isPlot(item) && positive(item.price) && positive(item.plot_area_ares)
		? (item.price as number) / (item.plot_area_ares as number)
		: null;

/** "2025-11-20 14:30" in the viewer's zone. */
function formatDateTime(value: string | null): string {
	if (!value) return '';
	const d = new Date(value);
	if (Number.isNaN(d.getTime())) return '';
	const time = d.toLocaleTimeString('lt-LT', { hour: '2-digit', minute: '2-digit' });
	return `${formatDate(d)} ${time}`;
}

const days = (n: number) => `${n} ${plural(n, 'diena', 'dienos', 'dienų')}`;

export const ROWS: RowDef[] = [
	{
		key: 'price',
		label: 'Kaina',
		cell: (i) => t(i.price !== null ? formatPrice(i.price) : ''),
		best: { pick: 'min', value: (i) => positive(i.price) }
	},
	{
		key: 'per-sqm',
		label: 'Kaina už m²',
		cell: (i) => t(perSqm(i) ? `${formatPrice(perSqm(i))}/m²` : ''),
		best: { pick: 'min', value: perSqm }
	},
	{
		key: 'per-are',
		label: 'Kaina už arą',
		cell: (i) => t(perAre(i) ? `${formatPrice(perAre(i))}/a` : ''),
		best: { pick: 'min', value: perAre }
	},
	{
		key: 'area',
		label: 'Gyvenamasis plotas',
		cell: (i) => t(positive(i.area_sqm) ? formatArea(i.area_sqm) : ''),
		best: { pick: 'max', value: (i) => positive(i.area_sqm) }
	},
	{
		key: 'plot',
		label: 'Sklypas',
		cell: (i) => t(positive(i.plot_area_ares) ? formatPlot(i.plot_area_ares) : ''),
		best: { pick: 'max', value: (i) => positive(i.plot_area_ares) }
	},
	{ key: 'rooms', label: 'Kambariai', cell: (i) => t(i.rooms ? String(i.rooms) : '') },
	{ key: 'year', label: 'Statybos metai', cell: (i) => t(i.year_built ? String(i.year_built) : '') },
	{ key: 'type', label: 'Tipas', cell: (i) => t(propertyTypeLabel(i.property_type)) },
	{
		key: 'place',
		label: 'Vieta',
		cell: (i) => t(i.address_raw || placeLine(i.city, i.municipality))
	},
	{
		key: 'distance',
		label: 'Nuo namų',
		cell: (i) => t(i.home_distance_m !== null ? formatDistance(i.home_distance_m) : ''),
		best: { pick: 'min', value: (i) => (i.home_distance_m === null ? null : i.home_distance_m) }
	},
	{ key: 'days', label: 'Skelbiama', cell: (i) => t(days(i.days_on_market)) },
	{
		key: 'cuts',
		label: 'Kainos kritimai',
		cell: (i) =>
			i.price_drop_count > 0
				? t(
						`${i.price_drop_count} ${plural(i.price_drop_count, 'kartą', 'kartus', 'kartų')}`,
						i.price_drop_total_pct !== null ? [`−${formatNumber(i.price_drop_total_pct)} %`] : []
					)
				: t('Nebuvo')
	},
	{ key: 'reserved', label: 'Rezervuotas', cell: (i) => t(i.is_reserved ? 'Taip' : 'Ne') },
	{
		key: 'keywords',
		label: 'Raktažodžiai',
		cell: (i) => {
			const hits = readKeywordHits(i.keyword_hits);
			if (i.keyword_score === 0 && !hits.length) return none;
			return t(
				formatScore(i.keyword_score),
				hits.map((h) => (h.weight !== null ? `${h.label} (${formatScore(h.weight)})` : h.label))
			);
		}
	},
	{ key: 'purpose', label: 'Paskirtis', cell: (i) => t(i.land_purpose_label) },
	{ key: 'utilities', label: 'Komunikacijos', cell: (i) => t(i.utility_labels.join(', ')) },
	{
		key: 'state',
		label: 'Būsena',
		cell: (i) =>
			t(i.is_active ? 'Aktualus' : `Neaktualus${i.inactive_since ? ` nuo ${formatDate(i.inactive_since)}` : ''}`)
	},
	{ key: 'stage', label: 'Etapas', cell: (i) => t(i.stage_label) },
	{ key: 'viewing', label: 'Apžiūra', cell: (i) => t(formatDateTime(i.viewing_at)) },
	{ key: 'note', label: 'Pastaba', cell: (i) => t(i.note.trim()) }
];

/** The same text a cell prints, as one string: two cells agree when these are equal. */
export const cellKey = (c: CellText) => `${c.text}\u0000${(c.sub ?? []).join('\u0001')}`;

export interface RowResult {
	row: RowDef;
	/** One cell per ad, in the order of `items`. */
	cells: CellText[];
	/** Indexes (into `items`) of the best cells; empty when there is nothing to mark. */
	best: number[];
	/** Every ad prints the same. */
	same: boolean;
}

/**
 * Lays the loaded ads out in rows. Rows nobody has a value for are left out. `items` are the
 * ads that loaded; a column that failed has no cell here and takes no part in "same" or "best".
 */
export function buildRows(items: FeedListingDetail[]): RowResult[] {
	const out: RowResult[] = [];
	for (const row of ROWS) {
		const cells = items.map(row.cell);
		if (cells.every((c) => !c.text)) continue;
		const keys = new Set(cells.map(cellKey));
		out.push({ row, cells, best: bestOf(row, items), same: keys.size === 1 });
	}
	return out;
}

function bestOf(row: RowDef, items: FeedListingDetail[]): number[] {
	if (!row.best) return [];
	const values = items.map(row.best.value);
	const present = values.filter((v): v is number => v !== null);
	if (present.length < 2) return [];
	const target = row.best.pick === 'min' ? Math.min(...present) : Math.max(...present);
	// Equal to the cent / the square metre: a tie among the best still marks them all, but
	// all ads equal marks nothing.
	if (present.every((v) => v === target)) return [];
	return values.flatMap((v, i) => (v === target ? [i] : []));
}
