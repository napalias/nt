/**
 * Reads the API's `what_to_do` text of a needs-attention item into steps the page can show.
 *
 * The text is written for a terminal and a chat message: "1. Do this", "2. Then that:", an
 * indented shell command on its own line, then more words of step 2, then "3. ...". Reading it
 * line by line (every line a paragraph, or "every line numbered or it is not a list") broke
 * such a step apart, so a step here is a numbered line plus every line that follows it up to the
 * next number. A shell command inside a step becomes its own block (shown with a copy button),
 * and an address inside a line becomes a link.
 */

/** One run of a line: plain words, or an address to open. */
export type Piece = { kind: 'text'; text: string } | { kind: 'link'; text: string; href: string };

/** One block inside a step: a sentence (as pieces) or a shell command. */
export type Block = { kind: 'text'; pieces: Piece[] } | { kind: 'command'; command: string };

export interface Step {
	blocks: Block[];
}

export interface ParsedSteps {
	/** True when the text is "1. ... 2. ..." (shown as a numbered list); false for plain lines. */
	numbered: boolean;
	steps: Step[];
}

const NUMBERED = /^\d+\.\s+/;
// A command the owner would paste in a terminal: what the app's own messages print.
const COMMAND = /^(docker|docker-compose|pnpm|bash|sh|uv|python3?|cd|manage\.py|\.\/\S+)\s/;
const ADDRESS = /https?:\/\/[^\s<>"„“”]+/g;
const TRAILING = /[.,;:!?)\]»]+$/;

/** Split a sentence into text and links. Punctuation right after an address is not part of it. */
export function linkify(text: string): Piece[] {
	const pieces: Piece[] = [];
	let from = 0;
	for (const match of text.matchAll(ADDRESS)) {
		const index = match.index ?? 0;
		const href = match[0].replace(TRAILING, '');
		if (index > from) pieces.push({ kind: 'text', text: text.slice(from, index) });
		pieces.push({ kind: 'link', text: href, href });
		from = index + href.length;
	}
	if (from < text.length) pieces.push({ kind: 'text', text: text.slice(from) });
	return pieces.length ? pieces : [{ kind: 'text', text }];
}

/** True for a line that is a terminal command (not a sentence that mentions one). */
export function isCommand(line: string): boolean {
	return COMMAND.test(line.trim() + ' ');
}

function block(line: string): Block {
	const text = line.trim();
	return isCommand(text) ? { kind: 'command', command: text } : { kind: 'text', pieces: linkify(text) };
}

/** Read the steps text. Empty lines are dropped; an empty text gives no steps. */
export function parseSteps(whatToDo: string): ParsedSteps {
	const lines = whatToDo.split('\n').filter((l) => l.trim());
	if (lines.length === 0) return { numbered: false, steps: [] };

	// Plain text: every line stands alone.
	if (!NUMBERED.test(lines[0].trim())) {
		return { numbered: false, steps: lines.map((l) => ({ blocks: [block(l)] })) };
	}

	const steps: Step[] = [];
	for (const line of lines) {
		const trimmed = line.trim();
		// A new step starts at a number that is not indented; an indented "1. x" belongs to the
		// step above (it is a sub-line of a command or an example). The first line always
		// starts a step, indented or not: there is no step above it to join.
		if (steps.length === 0 || (NUMBERED.test(trimmed) && !/^\s/.test(line))) {
			steps.push({ blocks: [block(trimmed.replace(NUMBERED, ''))] });
		} else {
			steps[steps.length - 1].blocks.push(block(trimmed));
		}
	}
	return { numbered: true, steps };
}
