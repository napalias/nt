<script lang="ts">
	/**
	 * One disliked area in the list: a summary row, or the edit form for radius, label and note.
	 * It owns its edit state; the page owns the data and gets `onsave` / `ontoggle` calls.
	 */
	import type { DislikedLocation, DislikedLocationPatch } from '$lib/api/app';
	import { Badge, Button, Field, NumberInput, TextInput, cx, formatDate, formatDistance, plural, toast } from '$lib/ui';
	import { fieldErrors } from './errors';
	import { AREA_RADIUS_MAX_M, AREA_RADIUS_MIN_M, kmToM, mToKm, validRadiusKm } from './geo';

	interface Props {
		location: DislikedLocation;
		/** Highlighted: its circle is the selected one on the map. */
		selected?: boolean;
		onselect?: () => void;
		/** While editing: the radius (metres) to preview on the map, or null when the edit ends. */
		onpreview?: (radiusM: number | null) => void;
		/** Saves the changed fields. Resolve when saved; a throw is shown next to its field. */
		onsave: (patch: DislikedLocationPatch) => Promise<void>;
		/** Switches the area off (`false`, the undo) or back on (`true`). */
		ontoggle: (active: boolean) => Promise<void>;
	}

	let { location, selected = false, onselect, onpreview, onsave, ontoggle }: Props = $props();

	let editing = $state(false);
	let label = $state('');
	let radiusKm = $state<number | null>(null);
	let note = $state('');
	let saving = $state(false);
	let toggling = $state(false);
	let errors = $state<Partial<Record<'label' | 'radius' | 'note' | 'form', string>>>({});

	const active = $derived(location.is_active);
	const hidden = $derived(location.hidden_count);

	function startEdit() {
		label = location.label;
		radiusKm = mToKm(location.radius_m);
		note = location.note;
		errors = {};
		editing = true;
		onselect?.();
	}

	function closeEdit() {
		editing = false;
		onpreview?.(null);
	}

	$effect(() => {
		if (editing) onpreview?.(validRadiusKm(radiusKm) ? kmToM(radiusKm) : null);
	});

	async function save() {
		errors = {};
		if (!validRadiusKm(radiusKm)) {
			errors = {
				radius: `Spindulys turi būti nuo ${formatDistance(AREA_RADIUS_MIN_M)} iki ${formatDistance(AREA_RADIUS_MAX_M)}`
			};
			return;
		}
		const patch: DislikedLocationPatch = {};
		if (kmToM(radiusKm) !== location.radius_m) patch.radius_m = kmToM(radiusKm);
		if (label.trim() !== location.label) patch.label = label.trim();
		if (note.trim() !== location.note) patch.note = note.trim();
		if (Object.keys(patch).length === 0) {
			closeEdit();
			return;
		}
		saving = true;
		try {
			await onsave(patch);
			closeEdit();
		} catch (e) {
			errors = fieldErrors(e, { radius_m: 'radius', label: 'label', note: 'note' });
		} finally {
			saving = false;
		}
	}

	async function toggle(next: boolean) {
		toggling = true;
		try {
			await ontoggle(next);
		} catch {
			// The page shows the failure as a toast; the row stays as it was.
		} finally {
			toggling = false;
		}
	}

	// A save that fails shows its message inline; a stray form-level one also goes to a toast so
	// it is not missed when the form is scrolled out of view.
	$effect(() => {
		if (errors.form) toast.error(errors.form);
	});
</script>

<li
	id="location-{location.id}"
	class={cx(selected ? 'bg-brand-50' : !active && 'bg-gray-50')}
	aria-current={selected || undefined}
>
	{#if editing}
		<div class="flex flex-col gap-4 p-4">
			<div class="grid gap-4 sm:grid-cols-[minmax(0,1fr)_11rem]">
				<Field label="Pavadinimas" error={errors.label}>
					{#snippet children(a)}
						<TextInput {...a} bind:value={label} maxlength={200} placeholder="pvz. Kretingos pramoninė zona" />
					{/snippet}
				</Field>
				<Field
					label="Spindulys"
					error={errors.radius}
					hint="Nuo {formatDistance(AREA_RADIUS_MIN_M)} iki {formatDistance(AREA_RADIUS_MAX_M)}"
				>
					{#snippet children(a)}
						<NumberInput
							{...a}
							bind:value={radiusKm}
							oninput={() => (errors = { ...errors, radius: undefined })}
							unit="km"
							step={0.5}
							min={mToKm(AREA_RADIUS_MIN_M)}
							max={mToKm(AREA_RADIUS_MAX_M)}
						/>
					{/snippet}
				</Field>
			</div>
			<Field label="Pastaba" error={errors.note} hint="Kodėl ši vieta nemėgstama. Matoma tik jums.">
				{#snippet children(a)}
					<TextInput {...a} bind:value={note} />
				{/snippet}
			</Field>
			<div class="flex flex-wrap justify-end gap-2">
				<Button variant="quiet" onclick={closeEdit} disabled={saving}>Uždaryti</Button>
				<Button variant="primary" onclick={save} loading={saving}>Išsaugoti</Button>
			</div>
		</div>
	{:else}
		<div class="p-4">
			<div class="flex items-center justify-between gap-3">
				<button
					type="button"
					class="min-w-0 flex-1 rounded-control text-left"
					onclick={onselect}
					aria-pressed={selected}
					aria-label="Rodyti žemėlapyje: {location.label || 'vieta be pavadinimo'}"
				>
					<span class="flex flex-wrap items-center gap-x-2 gap-y-1">
						<span
							class={cx(
								active ? 'text-base font-semibold text-ink' : 'text-sm font-medium text-ink-muted'
							)}
						>
							{location.label || 'Vieta be pavadinimo'}
						</span>
						{#if active}
							{#if hidden > 0}
								<Badge tone="hidden" icon="eye-off">
									Slepia {hidden} {plural(hidden, 'skelbimą', 'skelbimus', 'skelbimų')}
								</Badge>
							{:else}
								<Badge>Kol kas nieko neslepia</Badge>
							{/if}
						{/if}
					</span>
				</button>
				<div class="flex shrink-0 gap-1">
					{#if active}
						<Button variant="quiet" onclick={startEdit} disabled={toggling}>Redaguoti</Button>
						<Button variant="quiet" onclick={() => toggle(false)} loading={toggling}>Išjungti</Button>
					{:else}
						<Button onclick={() => toggle(true)} loading={toggling}>Įjungti</Button>
					{/if}
				</div>
			</div>
			<p class="mt-1 text-xs text-ink-muted tabular-nums">
				Spindulys {formatDistance(location.radius_m)}
				<span aria-hidden="true">·</span>
				Pridėta {formatDate(location.created_at)}
				{#if !active && location.deactivated_at}
					<span aria-hidden="true">·</span> Išjungta {formatDate(location.deactivated_at)}
				{/if}
				{#if location.listing_id !== null}
					<span aria-hidden="true">·</span>
					<a href="/listings/{location.listing_id}" class="text-brand-700 underline underline-offset-2 hover:text-brand-800">
						Iš skelbimo #{location.listing_id}
					</a>
				{/if}
			</p>
			{#if location.note}
				<p class="mt-1.5 max-w-prose text-sm text-ink-muted">{location.note}</p>
			{/if}
		</div>
	{/if}
</li>
