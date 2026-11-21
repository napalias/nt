<script lang="ts">
	import { onMount, tick } from 'svelte';
	import {
		createDislikedLocation,
		getDislikedLocations,
		getSettings,
		patchDislikedLocation,
		type DislikedLocation,
		type DislikedLocationPatch
	} from '$lib/api/app';
	import type { GeocodeResult } from '$lib/api/client';
	import { errorMessage } from '$lib/api/http';
	import {
		Button,
		Card,
		EmptyState,
		ErrorNotice,
		Field,
		NumberInput,
		PageHeader,
		Skeleton,
		TextInput,
		formatDistance,
		plural,
		toast
	} from '$lib/ui';
	import AddressSearch from '$lib/locations/AddressSearch.svelte';
	import AreaMap, { type MapCircle } from '$lib/locations/AreaMap.svelte';
	import LocationRow from '$lib/locations/LocationRow.svelte';
	import { fieldErrors } from '$lib/locations/errors';
	import {
		AREA_RADIUS_MAX_M,
		AREA_RADIUS_MIN_M,
		formatCoords,
		kmToM,
		mToKm,
		shortLabel,
		validRadiusKm,
		type LatLng
	} from '$lib/locations/geo';

	// --- The list ---

	let locations = $state<DislikedLocation[]>([]);
	let loading = $state(true);
	let loadError = $state<unknown>(undefined);
	let selectedId = $state<number | null>(null);
	/** The radius being typed in an open edit form, so the map shows it before it is saved. */
	let preview = $state<{ id: number; radiusM: number } | null>(null);
	/** The settings' default radius, pre-filled in the add form. Null: let the server decide. */
	let defaultRadiusM = $state<number | null>(null);

	const active = $derived(locations.filter((l) => l.is_active));
	const switchedOff = $derived(locations.filter((l) => !l.is_active));

	async function load() {
		loading = true;
		loadError = undefined;
		try {
			locations = await getDislikedLocations(true);
		} catch (e) {
			loadError = e;
		} finally {
			loading = false;
		}
	}

	onMount(() => {
		load();
		// Best effort: the add form works without it (an empty radius means the default).
		getSettings()
			.then((s) => (defaultRadiusM = s.default_dislike_radius_m))
			.catch(() => {});
	});

	function replace(updated: DislikedLocation) {
		locations = locations.map((l) => (l.id === updated.id ? updated : l));
	}

	async function save(location: DislikedLocation, patch: DislikedLocationPatch) {
		const updated = await patchDislikedLocation(location.id, patch);
		replace(updated);
		toast.success(
			`Išsaugota: ${updated.label || 'vieta be pavadinimo'}, spindulys ${formatDistance(updated.radius_m)}`
		);
	}

	async function toggle(location: DislikedLocation, makeActive: boolean) {
		let updated: DislikedLocation;
		try {
			updated = await patchDislikedLocation(location.id, { is_active: makeActive });
		} catch (e) {
			toast.error(`Nepavyko ${makeActive ? 'grąžinti' : 'atšaukti'} vietos: ${errorMessage(e)}`);
			throw e;
		}
		replace(updated);
		if (makeActive) {
			toast.success(
				`Grąžinta: ${updated.label || 'vieta'} vėl slepia ${updated.hidden_count} ${plural(updated.hidden_count, 'skelbimą', 'skelbimus', 'skelbimų')}`
			);
		} else {
			toast.show(`Atšaukta: ${updated.label || 'vieta'}. Jos skelbimai vėl rodomi sąraše.`, {
				actionLabel: 'Grąžinti',
				onaction: () => {
					toggle(updated, true).catch(() => {});
				}
			});
		}
	}

	async function select(id: number, scroll = false) {
		selectedId = id;
		if (scroll) {
			await tick();
			document.getElementById(`location-${id}`)?.scrollIntoView({ block: 'nearest' });
		}
	}

	// --- Adding by hand ---

	let adding = $state(false);
	let newPoint = $state<LatLng | null>(null);
	let newLabel = $state('');
	let newRadiusKm = $state<number | null>(null);
	let newNote = $state('');
	let creating = $state(false);
	let addErrors = $state<Partial<Record<'point' | 'label' | 'radius' | 'note' | 'form', string>>>({});

	function openAdd() {
		adding = true;
		selectedId = null;
		preview = null;
		newPoint = null;
		newLabel = '';
		newNote = '';
		newRadiusKm = defaultRadiusM !== null ? mToKm(defaultRadiusM) : null;
		addErrors = {};
	}

	function closeAdd() {
		adding = false;
	}

	function pickFromSearch(result: GeocodeResult) {
		newPoint = { lat: result.lat, lng: result.lng };
		newLabel = shortLabel(result.display_name);
		addErrors = { ...addErrors, point: undefined };
	}

	function pickOnMap(lat: number, lng: number) {
		newPoint = { lat, lng };
		addErrors = { ...addErrors, point: undefined };
	}

	async function create() {
		addErrors = {};
		if (!newPoint) {
			addErrors = { point: 'Pasirinkite tašką: suraskite adresą arba spustelėkite žemėlapyje' };
			return;
		}
		if (newRadiusKm !== null && !validRadiusKm(newRadiusKm)) {
			addErrors = {
				radius: `Spindulys turi būti nuo ${formatDistance(AREA_RADIUS_MIN_M)} iki ${formatDistance(AREA_RADIUS_MAX_M)}`
			};
			return;
		}
		creating = true;
		try {
			const created = await createDislikedLocation({
				lat: newPoint.lat,
				lng: newPoint.lng,
				radius_m: newRadiusKm === null ? null : kmToM(newRadiusKm),
				label: newLabel.trim() || null,
				note: newNote.trim()
			});
			locations = [created, ...locations];
			adding = false;
			selectedId = created.id;
			toast.success(
				`Pridėta: ${created.label || 'vieta be pavadinimo'}, spindulys ${formatDistance(created.radius_m)}`
			);
		} catch (e) {
			addErrors = fieldErrors(e, {
				lat: 'point',
				lng: 'point',
				radius_m: 'radius',
				label: 'label',
				note: 'note'
			});
		} finally {
			creating = false;
		}
	}

	// --- The map ---

	const circles = $derived<MapCircle[]>([
		...locations.map((l) => ({
			id: l.id,
			lat: l.lat,
			lng: l.lng,
			radius_m: preview?.id === l.id ? preview.radiusM : l.radius_m,
			kind: l.is_active ? ('active' as const) : ('inactive' as const)
		})),
		...(adding && newPoint
			? [
					{
						id: 'new',
						lat: newPoint.lat,
						lng: newPoint.lng,
						radius_m: validRadiusKm(newRadiusKm) ? kmToM(newRadiusKm) : (defaultRadiusM ?? AREA_RADIUS_MIN_M),
						kind: 'draft' as const
					}
				]
			: [])
	]);
</script>

<svelte:head>
	<title>Nemėgstamos vietos — NT Paieška</title>
</svelte:head>

<PageHeader
	title="Nemėgstamos vietos"
	description="Vietos, kurių skelbimų nenorite matyti sąraše. Nieko netrinama: atšaukta vieta lieka apačioje ir ją galima grąžinti."
>
	{#snippet actions()}
		<Button variant={adding || preview ? 'secondary' : 'primary'} icon="plus" onclick={openAdd}>
			Pridėti vietą
		</Button>
	{/snippet}
</PageHeader>

<div class="page-container pb-12">
	<div class="grid gap-6 lg:grid-cols-[minmax(0,1fr)_26rem] lg:items-start">
		<div class="order-2 flex min-w-0 flex-col gap-6 lg:order-1">
			{#if adding}
				<Card>
					<h2 class="text-lg font-semibold text-ink">Nauja vieta</h2>
					<p class="mt-1 text-sm text-ink-muted">
						Suraskite adresą arba spustelėkite žemėlapyje. Skelbimai šio apskritimo viduje bus slepiami.
					</p>
					<div class="mt-4 flex flex-col gap-4">
						<AddressSearch onpick={pickFromSearch} />
						<div>
							{#if newPoint}
								<p class="text-sm text-ink tabular-nums">Taškas: {formatCoords(newPoint)}</p>
							{:else}
								<p class="text-sm text-ink-muted">Taškas dar nepasirinktas.</p>
							{/if}
							{#if addErrors.point}
								<p class="mt-1 text-xs text-status-error" role="alert">{addErrors.point}</p>
							{/if}
						</div>
						<div class="grid gap-4 sm:grid-cols-[minmax(0,1fr)_11rem]">
							<Field label="Pavadinimas" error={addErrors.label}>
								{#snippet children(a)}
									<TextInput {...a} bind:value={newLabel} maxlength={200} placeholder="pvz. Kretingos pramoninė zona" />
								{/snippet}
							</Field>
							<Field
								label="Spindulys"
								error={addErrors.radius}
								hint={defaultRadiusM === null ? 'Tuščias: numatytasis iš nustatymų' : undefined}
							>
								{#snippet children(a)}
									<NumberInput
										{...a}
										bind:value={newRadiusKm}
										oninput={() => (addErrors = { ...addErrors, radius: undefined })}
										unit="km"
										step={0.5}
										min={mToKm(AREA_RADIUS_MIN_M)}
										max={mToKm(AREA_RADIUS_MAX_M)}
									/>
								{/snippet}
							</Field>
						</div>
						<Field label="Pastaba" error={addErrors.note} hint="Kodėl ši vieta nemėgstama. Neprivaloma.">
							{#snippet children(a)}
								<TextInput {...a} bind:value={newNote} />
							{/snippet}
						</Field>
						{#if addErrors.form}
							<p class="text-sm text-status-error" role="alert">{addErrors.form}</p>
						{/if}
						<div class="flex flex-wrap justify-end gap-2">
							<Button variant="quiet" onclick={closeAdd} disabled={creating}>Uždaryti</Button>
							<Button variant="primary" onclick={create} loading={creating}>Išsaugoti vietą</Button>
						</div>
					</div>
				</Card>
			{/if}

			{#if loading}
				<div class="divide-y divide-line overflow-hidden rounded-card border border-line bg-surface" aria-busy="true">
					{#each [0, 1, 2] as i (i)}
						<div class="flex flex-col gap-2 p-4">
							<Skeleton width="40%" />
							<Skeleton width="65%" height="0.75rem" />
						</div>
					{/each}
				</div>
			{:else if loadError}
				<ErrorNotice title="Nepavyko užkrauti nemėgstamų vietų" error={loadError} onretry={load} />
			{:else if locations.length === 0}
				<Card padding="none">
					<EmptyState
						title="Nemėgstamų vietų dar nėra"
						description="Pridėkite vietą ir jos apskritime esantys skelbimai bus paslėpti. Taip pat galite paslėpti vietą iš skelbimo kortelės."
						icon="map-pin"
					>
						{#snippet actions()}
							<Button icon="plus" onclick={openAdd}>Pridėti vietą</Button>
						{/snippet}
					</EmptyState>
				</Card>
			{:else}
				<section aria-labelledby="active-title">
					<h2 id="active-title" class="mb-3 text-lg font-semibold text-ink">
						Aktyvios vietos <span class="font-normal text-ink-subtle tabular-nums">{active.length}</span>
					</h2>
					{#if active.length === 0}
						<p class="text-sm text-ink-muted">Aktyvių vietų nėra: sąraše rodomi visi skelbimai.</p>
					{:else}
						<ul class="divide-y divide-line overflow-hidden rounded-card border border-line bg-surface">
							{#each active as location (location.id)}
								<LocationRow
									{location}
									selected={selectedId === location.id}
									onselect={() => select(location.id)}
									onpreview={(radiusM) => (preview = radiusM === null ? null : { id: location.id, radiusM })}
									onsave={(patch) => save(location, patch)}
									ontoggle={(makeActive) => toggle(location, makeActive)}
								/>
							{/each}
						</ul>
					{/if}
				</section>

				{#if switchedOff.length > 0}
					<section aria-labelledby="off-title">
						<h2 id="off-title" class="mb-1 text-sm font-medium text-ink-muted">
							Atšauktos <span class="font-normal text-ink-subtle tabular-nums">{switchedOff.length}</span>
						</h2>
						<p class="mb-3 text-xs text-ink-subtle">Šios vietos skelbimų neslepia. Grąžinus, slėpimas vėl įsijungia.</p>
						<ul class="divide-y divide-line overflow-hidden rounded-card border border-line bg-surface">
							{#each switchedOff as location (location.id)}
								<LocationRow
									{location}
									selected={selectedId === location.id}
									onselect={() => select(location.id)}
									onsave={(patch) => save(location, patch)}
									ontoggle={(makeActive) => toggle(location, makeActive)}
								/>
							{/each}
						</ul>
					</section>
				{/if}
			{/if}
		</div>

		<div class="order-1 lg:sticky lg:top-20 lg:order-2">
			<AreaMap
				{circles}
				{selectedId}
				point={adding ? newPoint : null}
				pickable={adding}
				onpick={pickOnMap}
				onselect={(id) => typeof id === 'number' && select(id, true)}
				class="h-64 lg:h-[calc(100vh_-_9rem)] lg:max-h-[40rem]"
			/>
			<p class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-muted">
				<span class="inline-flex items-center gap-1.5">
					<span class="size-3 rounded-full bg-status-hidden/25 ring-1 ring-status-hidden"></span>Aktyvi
				</span>
				<span class="inline-flex items-center gap-1.5">
					<span class="size-3 rounded-full border border-dashed border-gray-500 bg-gray-500/10"></span>Atšaukta
				</span>
				{#if adding}
					<span class="inline-flex items-center gap-1.5">
						<span class="size-3 rounded-full bg-brand-600/20 ring-1 ring-brand-600"></span>Nauja
					</span>
				{/if}
			</p>
		</div>
	</div>
</div>
