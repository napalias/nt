<script lang="ts">
	/**
	 * The viewing date and time and the reminder day of one property, as native inputs. A finished
	 * edit is saved once and answered with a toast whose "Atšaukti" puts the previous value back;
	 * "Išvalyti" clears one. An edit is finished when the field is left (blur, Enter) or left alone
	 * for a moment: the native inputs fire a change for every part edited, and an emptied part makes
	 * the whole value empty, so saving each change would send one request per keystroke and take a
	 * half-entered date for "clear". Only "Išvalyti" clears. Times are Lithuanian time. Place it on
	 * the ad page and the card; the board opens it under a card.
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

	const uid = $props.id();
	let viewing = $state('');
	let remind = $state('');
	// Follow the saved values (they change after a save, an undo or a reload of the page's data).
	$effect.pre(() => {
		viewing = toDateTimeInput(viewingAt);
	});
	$effect.pre(() => {
		remind = remindAt ?? '';
	});

	type Field = 'viewing_at' | 'remind_at';

	const timers: Partial<Record<Field, ReturnType<typeof setTimeout>>> = {};
	// The newest save per field: an older answer that arrives late must not repaint the field.
	const newest: Record<Field, number> = { viewing_at: 0, remind_at: 0 };

	const entered = (field: Field): string => (field === 'viewing_at' ? viewing : remind);
	const savedValue = (field: Field): string =>
		field === 'viewing_at' ? toDateTimeInput(viewingAt) : (remindAt ?? '');
	function show(field: Field, value: string) {
		if (field === 'viewing_at') viewing = value;
		else remind = value;
	}

	/** A whole date (or date and time) with a plausible year, not one still being typed. */
	function whole(value: string): boolean {
		if (!value) return false;
		const year = Number(value.slice(0, 4));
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
	 * The edit is finished. A whole date that differs from the saved one is saved. An empty or
	 * part-typed value is never sent; when the field is being left it shows the saved value again.
	 */
	function settle(field: Field, leaving = false) {
		stop(field);
		const value = entered(field);
		if (whole(value)) {
			if (value !== savedValue(field)) void commit(field, value);
		} else if (leaving) {
			show(field, savedValue(field));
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

	async function commit(field: Field, next: string | null) {
		stop(field);
		const mine = ++newest[field];
		const previous = field === 'viewing_at' ? viewingAt : remindAt;
		const patch: MarkInput = { [field]: next || null };
		try {
			const mark = await save(listingId, patch);
			if (mine !== newest[field]) return; // a newer save of this field decides what shows
			if (field === 'viewing_at') viewing = toDateTimeInput(mark.viewing_at);
			else remind = mark.remind_at ?? '';
			onsaved?.(mark);
			toast.show(describe(mark, field), {
				actionLabel: 'Atšaukti',
				onaction: () => undo(field, previous)
			});
		} catch (e) {
			if (mine !== newest[field]) return;
			// Put the input back to what is saved.
			show(field, savedValue(field));
			toast.error(`Nepavyko išsaugoti: ${errorMessage(e)}`);
		}
	}

	async function undo(field: Field, previous: string | null) {
		try {
			const mark = await save(listingId, { [field]: previous });
			if (field === 'viewing_at') viewing = toDateTimeInput(mark.viewing_at);
			else remind = mark.remind_at ?? '';
			onsaved?.(mark);
			toast.success('Grąžinta, kaip buvo');
		} catch (e) {
			toast.error(`Nepavyko atšaukti: ${errorMessage(e)}`);
		}
	}
</script>

{#snippet clear(field: Field, label: string)}
	<button
		type="button"
		class="-my-2 py-2 text-xs text-ink-muted underline underline-offset-2 hover:text-ink"
		aria-label={label}
		onclick={() => commit(field, null)}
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
