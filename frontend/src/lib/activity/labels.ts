/**
 * What the activity page says, in Lithuanian: the live browser's state line, queue names and
 * session words. Pure functions over the API's answers.
 */
import type { LiveBrowser, QueuedTask } from '$lib/api/activity';
import { formatClock, formatUntil } from '$lib/scans/time';

/** "skelbiu.lt" from "https://www.skelbiu.lt/paieska/…"; '' when there is no address. */
export function siteOf(url: string | null | undefined): string {
	if (!url) return '';
	try {
		return new URL(url).hostname.replace(/^www\./, '');
	} catch {
		return '';
	}
}

/** States in which the screen shows something worth watching. */
export const BUSY_STATES = new Set(['scan', 'manual', 'block']);

/** The live browser's state, in one plain line: "Dabar nuskaito: Infostatyba". */
export function stateLine(live: LiveBrowser, now: Date = new Date()): string {
	const until = live.ends_at ? `, iki ${formatClock(live.ends_at, now)}` : '';
	const site = siteOf(live.url) || live.label || '';
	switch (live.state) {
		case 'offline':
			return 'Neprieinama: paleiskite pnpm restart';
		case 'idle':
			return 'Laisva';
		case 'scan':
			return `Dabar nuskaito: ${live.label ?? live.source ?? ''}`;
		case 'manual':
			return `Atidaryta jums: ${site}${until}`;
		case 'block':
			return `Laukia jūsų: ${live.label ?? site} prašo patikros${until}`;
		case 'queued':
			return `Atidaroma: ${site}`;
		default:
			return live.state;
	}
}

/** A second line when the owner's session waits for a scan on the screen to end. */
export function waitingLine(live: LiveBrowser): string | null {
	if (live.session_status === 'queued' && live.state === 'scan') {
		return 'Jūsų naršyklė atsidarys, kai baigsis šis nuskaitymas.';
	}
	return null;
}

const QUEUE: Record<string, string> = { browser: 'naršyklėje', scraping: 'nuskaitymų eilėje' };
export const queueLabel = (queue: string): string => QUEUE[queue] ?? queue;

/** "eilėje naršyklėje" or "po 12 min., nuskaitymų eilėje" for a held retry. */
export function queuedWhen(task: QueuedTask, now: Date = new Date()): string {
	const where = queueLabel(task.queue);
	return task.eta ? `${formatUntil(task.eta, now)}, ${where}` : `laukia ${where}`;
}

/** The kinds of task in the queue. */
export const taskLabel = (task: QueuedTask): string =>
	task.task === 'live_browser' ? `Naršyklė jums: ${task.label}` : task.label;
