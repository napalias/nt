/** Lithuanian labels and Badge tones for the scan health page. Unknown values fall back to neutral. */
import type { BadgeTone } from '$lib/ui';

type Entry = { label: string; tone: BadgeTone };

const NEUTRAL: BadgeTone = 'neutral';

function pick(map: Record<string, Entry>, key: string): Entry {
	return map[key] ?? { label: key || '—', tone: NEUTRAL };
}

/** Run status. Labels match ScrapeRun.Status in the backend. */
const RUN_STATUS: Record<string, Entry> = {
	running: { label: 'Vykdoma', tone: 'new' },
	ok: { label: 'Sėkminga', tone: 'success' },
	partial: { label: 'Iš dalies', tone: 'warning' },
	empty: { label: 'Nieko nerasta', tone: 'warning' },
	blocked: { label: 'Užblokuota', tone: 'error' },
	failed: { label: 'Nepavyko', tone: 'error' }
};
export const runStatus = (key: string): Entry => pick(RUN_STATUS, key);

/** Source health. The label itself comes from the API (`health_label`); this gives the tone. */
const HEALTH_TONE: Record<string, BadgeTone> = {
	healthy: 'success',
	degraded: 'warning',
	failing: 'error',
	blocked: 'error',
	paused: 'neutral',
	unknown: 'neutral'
};
export const healthTone = (key: string): BadgeTone => HEALTH_TONE[key] ?? NEUTRAL;

/**
 * The state of a source as the owner reads it, one word per state on every page. /scans keys it
 * by the source registry's state, /sites by the state that sites.yml and the registry add up to;
 * the aliases point at one entry, so "Išjungta" or "Tikrinama" is never spelt two ways.
 */
const ON: Entry = { label: 'Tikrinama', tone: 'success' };
const OFF: Entry = { label: 'Išjungta', tone: 'inactive' };
const WAITING: Entry = { label: 'Laukia skaitytuvo', tone: 'new' };
const SOURCE_STATE: Record<string, Entry> = {
	scheduled: ON,
	on: ON,
	paused: OFF,
	off: OFF,
	not_built: WAITING,
	new: WAITING,
	needs_login: { label: 'Reikia prisijungimo', tone: 'warning' },
	skip: { label: 'Netikrinama', tone: 'neutral' },
	unknown: { label: 'Klaida', tone: 'error' }
};
export const sourceState = (key: string): Entry => pick(SOURCE_STATE, key);
export const sourceStateLabel = (key: string): string => sourceState(key).label;

/**
 * What the "Būklė" column of a source on the schedule says. "Tikrinama" is the green word of
 * /sites (a site that is being scanned), so a source with no run yet has its own grey word and
 * one word never has two colours. One with an open needs-attention item is never shown as
 * healthy, whatever its last run says (a scan the removed-ad guard doubts still ends "ok").
 */
export function sourceHealth(health: string, healthLabel: string, openAttention: number): Entry {
	if (openAttention > 0 && healthTone(health) !== 'error') {
		return { label: 'Reikia dėmesio', tone: 'warning' };
	}
	if (health === 'unknown') return { label: 'Dar nenuskaitytas', tone: 'neutral' };
	return { label: healthLabel, tone: healthTone(health) };
}

/** What the attention list calls a problem. */
const PROBLEM: Record<string, string> = {
	needs_human: 'Reikia žmogaus',
	blocked: 'Užblokuota',
	failed: 'Nepavyko',
	empty_twice: 'Du tušti nuskaitymai iš eilės',
	partial: 'Iš dalies'
};
export const problemLabel = (key: string): string => PROBLEM[key] ?? key;

const BLOCK_KIND: Record<string, string> = {
	captcha: 'captcha',
	challenge: 'roboto patikra',
	login: 'reikia prisijungti',
	robots: 'robots.txt draudimas',
	forbidden: '403',
	rate_limited: '429, per dažnai'
};
export const blockKindLabel = (key: string): string => BLOCK_KIND[key] ?? key;

/** Browser session of a source that keeps one (SourceState.Session). 'none' shows nothing. */
const SESSION: Record<string, Entry> = {
	ok: { label: 'Galioja', tone: 'success' },
	expired: { label: 'Pasibaigusi', tone: 'warning' },
	needs_human: { label: 'Reikia žmogaus', tone: 'error' }
};
export const sessionStatus = (key: string): Entry | null => SESSION[key] ?? null;

const PROPERTY_TYPE: Record<string, string> = {
	house: 'Namai',
	flat: 'Butai',
	plot: 'Sklypai',
	commercial: 'Komercinės patalpos',
	cottage: 'Sodybos',
	part_of_house: 'Namo dalys'
};
export const propertyTypeLabel = (key: string): string => PROPERTY_TYPE[key] ?? key;

export const TRIGGER: Record<string, string> = { beat: 'pagal grafiką', manual: 'rankinis' };

/** Fields a spider can fail to fill, as the pipelines name them. */
const FIELD: Record<string, string> = {
	url: 'nuoroda',
	source: 'šaltinis',
	title: 'pavadinimas',
	address: 'adresas',
	price: 'kaina',
	property_type: 'objekto tipas',
	listing_type: 'skelbimo tipas',
	permit_number: 'leidimo numeris',
	source_url: 'šaltinio nuoroda',
	tpdris_id: 'TPDRIS numeris'
};
const fieldLabel = (key: string): string => FIELD[key] ?? key;
const withDetail = (text: string, detail: string): string => (detail ? `${text}: ${detail}` : text);

/**
 * Known drop reasons. The pipelines record English text; `prefix` is its start and `label`
 * gets what follows it (the detail after ": ", or the bracket of a screen verdict).
 * Sources: `DropItem(` in scrapers/realestate_spiders/pipelines.py and the screen verdicts
 * in backend/apps/classifier/ingest.py.
 */
const DROP_REASONS: { prefix: string; label: (detail: string) => string }[] = [
	{
		prefix: 'Cannot geocode and no fallback for',
		label: () => 'Adreso nepavyko rasti žemėlapyje, o miesto rezervinės vietos nėra'
	},
	{ prefix: 'Permit missing required field', label: (d) => `Statybos leidimui trūksta lauko: ${fieldLabel(d)}` },
	{ prefix: 'Missing required field', label: (d) => `Trūksta privalomo lauko: ${fieldLabel(d)}` },
	{ prefix: 'Not an http(s) listing URL', label: () => 'Skelbimo nuoroda netinkama (ne http ar https)' },
	{ prefix: 'Unknown property type', label: (d) => withDetail('Nežinomas objekto tipas', d) },
	{ prefix: 'Unknown listing type', label: (d) => withDetail('Nežinomas skelbimo tipas', d) },
	{ prefix: 'Missing tpdris_id', label: () => 'Trūksta TPDRIS numerio' },
	{ prefix: 'Missing title', label: () => 'Trūksta pavadinimo' },
	{
		prefix: 'Not a house for sale',
		label: (d) =>
			/jev/i.test(d)
				? 'Ne parduodamas namas (taip nusprendė AI)'
				: /keyword/i.test(d)
					? 'Ne parduodamas namas (pagal raktažodžius)'
					: 'Ne parduodamas namas'
	}
];

/**
 * A drop reason in Lithuanian, matched by prefix. Anything the table does not know shows as
 * the pipeline recorded it, so a new reason is never hidden.
 */
export function dropReasonLabel(reason: string): string {
	const text = reason.trim();
	const known = DROP_REASONS.find((r) => text.startsWith(r.prefix));
	if (!known) return text || '—';
	return known.label(text.slice(known.prefix.length).replace(/^:\s*/, '').trim());
}
