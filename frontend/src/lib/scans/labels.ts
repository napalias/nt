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

/** Registry state of a source that is not on the schedule. */
const SOURCE_STATE: Record<string, string> = {
	paused: 'Sustabdyta',
	not_built: 'Dar nesukurta',
	needs_login: 'Reikia prisijungimo'
};
export const sourceStateLabel = (key: string): string => SOURCE_STATE[key] ?? key;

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
