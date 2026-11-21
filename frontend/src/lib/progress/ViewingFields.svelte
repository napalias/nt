<script lang="ts">
	/**
	 * The viewing date and time and the reminder day of one property, as native inputs. Each
	 * change is saved at once and answered with a toast whose "Atšaukti" puts the previous
	 * value back; "Išvalyti" clears one. Times are Lithuanian time. Place it on the ad page
	 * and the card; the board opens it under a card.
	 */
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

	const describe = (mark: Mark, field: Field): string =>
		field === 'viewing_at'
			? mark.viewing_at
				? `Apžiūra: ${formatViewing(mark.viewing_at)}`
				: 'Apžiūros laikas išvalytas'
			: mark.remind_at
				? `Priminimas: ${formatDay(mark.remind_at)}`
				: 'Priminimas išvalytas';

	async function commit(field: Field, next: string | null) {
		const previous = field === 'viewing_at' ? viewingAt : remindAt;
		const patch: MarkInput = { [field]: next || null };
		try {
			const mark = await save(listingId, patch);
			if (field === 'viewing_at') viewing = toDateTimeInput(mark.viewing_at);
			else remind = mark.remind_at ?? '';
			onsaved?.(mark);
			toast.show(describe(mark, field), {
				actionLabel: 'Atšaukti',
				onaction: () => undo(field, previous)
			});
		} catch (e) {
			// Put the input back to what is saved.
			viewing = toDateTimeInput(viewingAt);
			remind = remindAt ?? '';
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
			{#if viewing}{@render clear('viewing_at', 'Išvalyti apžiūros laiką')}{/if}
		</div>
		<TextInput
			id="{uid}-viewing"
			type="datetime-local"
			bind:value={viewing}
			onchange={() => commit('viewing_at', viewing)}
		/>
	</div>
	<div class="flex flex-col gap-1.5">
		<div class="flex items-center justify-between gap-2">
			<label for="{uid}-remind" class="text-sm font-medium text-ink">Priminti</label>
			{#if remind}{@render clear('remind_at', 'Išvalyti priminimo dieną')}{/if}
		</div>
		<TextInput
			id="{uid}-remind"
			type="date"
			bind:value={remind}
			onchange={() => commit('remind_at', remind)}
		/>
	</div>
</div>
