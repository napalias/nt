<script lang="ts">
	/**
	 * The stage of one property in the viewing process, as a native select: "Eiga" while it has
	 * none, the stage label once set. A change is saved at once and answered with a toast whose
	 * "Atšaukti" puts the previous stage back. "Išimti iš eigos" clears the stage; the property
	 * stays in the list. Place it on the card and the ad page; the board uses it too.
	 */
	import { setMark, type Mark, type MarkInput } from '$lib/api/app';
	import { errorMessage } from '$lib/api/http';
	import { Select, cx, toast, type SelectOption } from '$lib/ui';
	import { STAGES, isStage } from './stages';

	interface Props {
		/** The property: the id of any of its listings (the mark covers every portal's copy). */
		listingId: number;
		/** The saved stage: '' or a stage value, as the API returns it. */
		stage: string;
		/** The saved `stage_label`, so the select shows the API's wording. */
		stageLabel?: string;
		/** Called with the saved mark after a change and after an undo. */
		onsaved?: (mark: Mark) => void;
		/** The write. Defaults to the API; the /ui page passes a stand-in so it changes no data. */
		save?: (listingId: number, input: MarkInput) => Promise<Mark>;
		disabled?: boolean;
		class?: string;
	}

	let {
		listingId,
		stage,
		stageLabel = '',
		onsaved,
		save = setMark,
		disabled = false,
		class: className = ''
	}: Props = $props();

	const CLEAR = 'clear';

	let value = $state('');
	// The property a save is in flight for (null: none), so another ad opened meanwhile is not held up.
	let savingFor = $state<number | null>(null);
	const saving = $derived(savingFor === listingId);
	// Follow the saved stage (it changes after a save, an undo or a reload of the page's data).
	$effect.pre(() => {
		value = stage;
	});

	const options = $derived<SelectOption[]>([
		...STAGES.map((s) => ({
			value: s.value as string,
			label: s.value === stage && stageLabel ? stageLabel : s.label
		})),
		...(stage ? [{ value: CLEAR, label: 'Išimti iš eigos' }] : [])
	]);

	/**
	 * A save belongs to the property it was started for: the id, the callback and the write are
	 * captured here, so an answer that arrives after another ad opened on the same component is
	 * applied to the ad that was saved and never repaints the select, which now shows another ad.
	 */
	async function change() {
		const next = value === CLEAR ? '' : value;
		const previous = stage;
		if (next === previous || saving) return;
		const id = listingId;
		const notify = onsaved;
		const write = save;
		savingFor = id;
		try {
			const mark = await write(id, { stage: isStage(next) ? next : null });
			if (listingId === id) value = mark.stage;
			notify?.(mark);
			const message = !mark.stage
				? 'Išimta iš eigos. Skelbimas liko sąraše.'
				: previous
					? `Perkelta į „${mark.stage_label}“`
					: `Įtraukta į eigą: „${mark.stage_label}“`;
			toast.show(message, {
				actionLabel: 'Atšaukti',
				onaction: () => undo(previous, id, notify, write)
			});
		} catch (e) {
			if (listingId === id) value = previous;
			toast.error(`Nepavyko pakeisti eigos: ${errorMessage(e)}`);
		} finally {
			if (savingFor === id) savingFor = null;
		}
	}

	/** Put `previous` back on the property the change was made for. */
	async function undo(
		previous: string,
		id: number,
		notify: ((mark: Mark) => void) | undefined,
		write: (listingId: number, input: MarkInput) => Promise<Mark>
	) {
		try {
			const mark = await write(id, { stage: isStage(previous) ? previous : null });
			if (listingId === id) value = mark.stage;
			notify?.(mark);
			toast.success('Grąžinta, kaip buvo');
		} catch (e) {
			toast.error(`Nepavyko atšaukti: ${errorMessage(e)}`);
		}
	}
</script>

<Select
	id="stage-{listingId}"
	aria-label="Eigos etapas"
	bind:value
	{options}
	placeholder={stage ? undefined : 'Eiga'}
	{disabled}
	aria-busy={saving || undefined}
	onchange={change}
	class={cx(!stage && '[&_select]:text-ink-muted', stage && '[&_select]:font-medium', className)}
/>
