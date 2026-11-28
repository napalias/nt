<script lang="ts">
	/**
	 * The viewing date and time and the reminder day of one property, as native inputs. A finished
	 * edit is saved once and answered with a toast whose "Atšaukti" puts the previous value back;
	 * "Išvalyti" clears one. An edit is finished when the field is left (blur, Enter) or left alone
	 * for a moment: the native inputs fire a change for every part edited, and an emptied part makes
	 * the whole value empty, so saving each change would send one request per keystroke and take a
	 * half-entered date for "clear". Only "Išvalyti" clears.
	 *
	 * Saves of one field go one after another (never two in flight; of several waiting, the latest
	 * wins; the value already requested is not sent again). A field that is being typed in is never
	 * repainted from outside: an answer, a failure, an undo or a change of the saved value leaves it
	 * alone while its timer is armed or it has focus and holds other text. A save belongs to the ad it
	 * was started for, whatever the page shows by the time it is answered. Times are Lithuanian time.
	 * Place it on the ad page and the card; the board opens it under a card.
	 */
	import { untrack } from 'svelte';
	import { setMark, type Mark, type MarkInput } from '$lib/api/app';
	import { errorMessage } from '$lib/api/http';
	import { TextInput, cx, toast } from '$lib/ui';
	import { formatDay, formatViewing, toDateTimeInput } from './when';

	interface Props {
		/** The property: the id of any of its listings. */
		listingId: number;
		/** The saved viewing instant (ISO), or null. */
		viewingAt: string | null;
		/** The saved reminder day ("YYYY-MM-DD"), or null. */
		remindAt: string | null;
		/** Called with the saved mark after a change and after an undo. */
		onsaved?: (mark: Mark) => void;
		/** The write. Defaults to the API; the /ui page passes a stand-in so it changes no data. */
		save?: (listingId: number, input: MarkInput) => Promise<Mark>;
		class?: string;
	}

	let { listingId, viewingAt, remindAt, onsaved, save = setMark, class: className = '' }: Props = $props();

	/** How long a field must be left alone before what is in it counts as a finished edit. */
	const SETTLE_MS = 800;
	/** A year typed digit by digit passes through 0002, 0020 and 0203 on its way to 2031. */
	const MIN_YEAR = 2000;
	const MAX_YEAR = 2099;
	/** What a whole value looks like: "2026-12-20T14:30" for the viewing, "2026-12-18" for the reminder. */
	const WHOLE = /^(\d{4})-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?$/;

	const uid = $props.id();
	let viewing = $state('');
	let remind = $state('');

	type Field = 'viewing_at' | 'remind_at';

	/** What the server holds for each field, as the input shows it ('' is none). */
	const known: Record<Field, string> = { viewing_at: '', remind_at: '' };
	/** The value last asked of the server and not answered yet; undefined when nothing waits. */
	const requested: Record<Field, string | null | undefined> = {
		viewing_at: undefined,
		remind_at: undefined
	};
	const timers: Partial<Record<Field, ReturnType<typeof setTimeout>>> = {};
	const chain: Record<Field, Promise<void>> = {
		viewing_at: Promise.resolve(),
		remind_at: Promise.resolve()
	};
	const newest: Record<Field, number> = { viewing_at: 0, remind_at: 0 };

	const entered = (field: Field): string => (field === 'viewing_at' ? viewing : remind);
	const inputId = (field: Field) => `${uid}-${field === 'viewing_at' ? 'viewing' : 'remind'}`;
	function show(field: Field, value: string) {
		if (field === 'viewing_at') viewing = value;
		else remind = value;
	}

	/** Is the owner in the middle of an edit of this field that `value` would overwrite? */
	function typing(field: Field, value: string): boolean {
		if (timers[field] !== undefined) return true;
		const focused = typeof document !== 'undefined' && document.activeElement?.id === inputId(field);
		return focused && entered(field) !== value;
	}

	// Follow the saved values (they change after a save, an undo or a reload of the page's data),
	// unless the owner is typing in the field or a newer value of it is still waiting for its
	// answer (an older answer must not repaint the field in between).
	$effect.pre(() => {
		const next = toDateTimeInput(viewingAt);
		known.viewing_at = next;
		untrack(() => {
			if (requested.viewing_at === undefined && !typing('viewing_at', next)) viewing = next;
		});
	});
	$effect.pre(() => {
		const next = remindAt ?? '';
		known.remind_at = next;
		untrack(() => {
			if (requested.remind_at === undefined && !typing('remind_at', next)) remind = next;
		});
	});

	/** A whole date (or date and time) with a plausible year, not one still being typed. */
	function whole(value: string): boolean {
		const match = WHOLE.exec(value);
		if (!match) return false;
		const year = Number(match[1]);
		return year >= MIN_YEAR && year <= MAX_YEAR;
	}

	function stop(field: Field) {
		clearTimeout(timers[field]);
		delete timers[field];
	}

	/** The field was edited: save it once it has been left alone for a moment. */
	function typed(field: Field) {
		stop(field);
		timers[field] = setTimeout(() => settle(field), SETTLE_MS);
	}

	/**
	 * The edit is finished. A whole date that differs from what the server holds (or is about to
	 * hold) is saved. An empty or part-typed value is never sent; when the field is being left it
	 * shows the saved value again.
	 */
	function settle(field: Field, leaving = false) {
		stop(field);
		const value = entered(field);
		if (whole(value)) {
			request(field, value);
		} else if (leaving) {
			show(field, requested[field] !== undefined ? (requested[field] ?? '') : known[field]);
		}
	}

	// Leaving the page with an edit still waiting to be saved saves it.
	$effect(() => () => {
		for (const field of Object.keys(timers) as Field[]) untrack(() => settle(field));
	});

	const describe = (mark: Mark, field: Field): string =>
		field === 'viewing_at'
			? mark.viewing_at
				? `Apžiūra: ${formatViewing(mark.viewing_at)}`
				: 'Apžiūros laikas išvalytas'
			: mark.remind_at
				? `Priminimas: ${formatDay(mark.remind_at)}`
				: 'Priminimas išvalytas';

	const asInput = (mark: Mark, field: Field): string =>
		field === 'viewing_at' ? toDateTimeInput(mark.viewing_at) : (mark.remind_at ?? '');

	/**
	 * Ask the server for `next` (null clears). Requests of one field go one after another; one that
	 * is overtaken by a newer wish before its turn is dropped; asking for what is already held or
	 * already requested sends nothing. The ad and the parent's callback are those of now, not of
	 * whenever the answer arrives.
	 */
	function request(field: Field, next: string | null, undoing = false) {
		stop(field);
		const basis = requested[field] !== undefined ? (requested[field] ?? '') : known[field];
		if ((next ?? '') === basis) return;
		const id = listingId;
		const notify = onsaved;
		const write = save;
		const mine = ++newest[field];
		requested[field] = next;
		chain[field] = chain[field].then(() => send(field, next, mine, id, notify, write, undoing));
	}

	async function send(
		field: Field,
		next: string | null,
		mine: number,
		id: number,
		notify: ((mark: Mark) => void) | undefined,
		write: (listingId: number, input: MarkInput) => Promise<Mark>,
		undoing: boolean
	) {
		if (mine !== newest[field]) return; // a newer wish took its place
		const previous = known[field];
		const patch: MarkInput = { [field]: next || null };
		try {
			const mark = await write(id, patch);
			known[field] = asInput(mark, field);
			if (mine === newest[field]) {
				requested[field] = undefined;
				if (!typing(field, known[field])) show(field, known[field]);
			}
			notify?.(mark);
			if (undoing) {
				toast.success('Grąžinta, kaip buvo');
			} else {
				toast.show(describe(mark, field), {
					actionLabel: 'Atšaukti',
					onaction: () => undo(field, previous, id, notify, write)
				});
			}
		} catch (e) {
			if (mine === newest[field]) {
				requested[field] = undefined;
				// Put the input back to what is saved.
				if (!typing(field, next ?? '')) show(field, known[field]);
			}
			toast.error(`${undoing ? 'Nepavyko atšaukti' : 'Nepavyko išsaugoti'}: ${errorMessage(e)}`);
		}
	}

	/** Put `previous` back on the ad the save was made for. */
	function undo(
		field: Field,
		previous: string,
		id: number,
		notify: ((mark: Mark) => void) | undefined,
		write: (listingId: number, input: MarkInput) => Promise<Mark>
	) {
		stop(field);
		const mine = ++newest[field];
		requested[field] = previous || null;
		chain[field] = chain[field].then(() => send(field, previous || null, mine, id, notify, write, true));
	}
</script>

{#snippet clear(field: Field, label: string)}
	<button
		type="button"
		class="-my-2 py-2 text-xs text-ink-muted underline underline-offset-2 hover:text-ink"
		aria-label={label}
		onclick={() => request(field, null)}
	>
		Išvalyti
	</button>
{/snippet}

<div class={cx('flex flex-col gap-3', className)}>
	<div class="flex flex-col gap-1.5">
		<div class="flex items-center justify-between gap-2">
			<label for="{uid}-viewing" class="text-sm font-medium text-ink">Apžiūra</label>
			<!-- Offered while a viewing is saved, not while the field is half edited. -->
			{#if viewingAt}{@render clear('viewing_at', 'Išvalyti apžiūros laiką')}{/if}
		</div>
		<TextInput
			id="{uid}-viewing"
			type="datetime-local"
			bind:value={viewing}
			oninput={() => typed('viewing_at')}
			onblur={() => settle('viewing_at', true)}
			onkeydown={(e: KeyboardEvent) => e.key === 'Enter' && settle('viewing_at')}
		/>
	</div>
	<div class="flex flex-col gap-1.5">
		<div class="flex items-center justify-between gap-2">
			<label for="{uid}-remind" class="text-sm font-medium text-ink">Priminti</label>
			{#if remindAt}{@render clear('remind_at', 'Išvalyti priminimo dieną')}{/if}
		</div>
		<TextInput
			id="{uid}-remind"
			type="date"
			bind:value={remind}
			oninput={() => typed('remind_at')}
			onblur={() => settle('remind_at', true)}
			onkeydown={(e: KeyboardEvent) => e.key === 'Enter' && settle('remind_at')}
		/>
	</div>
</div>
