<script lang="ts">
	import { onMount } from 'svelte';
	import { getSettings, patchSettings, type Settings, type SettingsPatch } from '$lib/api/app';
	import {
		ActionBar,
		Button,
		ConfirmDialog,
		ErrorNotice,
		Field,
		NumberInput,
		PageHeader,
		Skeleton,
		Switch,
		UnsavedGuard,
		unsavedDialog,
		formatDistance,
		toast
	} from '$lib/ui';
	import PointPicker from '$lib/locations/PointPicker.svelte';
	import DigestCard from '$lib/settings/DigestCard.svelte';
	import LanCard from '$lib/settings/LanCard.svelte';
	import type { MapCircle } from '$lib/locations/AreaMap.svelte';
	import { fieldErrors } from '$lib/locations/errors';
	import {
		AREA_RADIUS_MAX_M,
		AREA_RADIUS_MIN_M,
		DEFAULT_LIMIT_KM,
		HOME_DISTANCE_MAX_M,
		kmToM,
		mToKm,
		type LatLng
	} from '$lib/locations/geo';

	let loading = $state(true);
	let loadError = $state<unknown>(undefined);

	// The form: what the owner sees and edits.
	let radiusKm = $state<number | null>(null);
	let home = $state<LatLng | null>(null);
	let homeLabel = $state('');
	let limitOn = $state(false);
	let limitKm = $state<number | null>(null);

	/** The form as text: equal to `baseline` means nothing to save. */
	const current = $derived(JSON.stringify([radiusKm, home, homeLabel.trim(), limitOn, limitKm]));
	let baseline = $state('');
	const dirty = $derived(current !== baseline);

	let saving = $state(false);
	// Leaving with changes in the form asks first (not while the form is still loading).
	const guard = new UnsavedGuard(() => !loading && !loadError && dirty);
	let errors = $state<Partial<Record<'radius' | 'home' | 'limit' | 'form', string>>>({});
	let savedSummary = $state('');

	function fill(s: Settings) {
		radiusKm = mToKm(s.default_dislike_radius_m);
		home = s.home ? { lat: s.home.lat, lng: s.home.lng } : null;
		homeLabel = s.home?.label ?? '';
		limitOn = s.max_home_distance_m !== null;
		limitKm = s.max_home_distance_m !== null ? mToKm(s.max_home_distance_m) : null;
		baseline = current;
	}

	async function load() {
		loading = true;
		loadError = undefined;
		try {
			fill(await getSettings());
		} catch (e) {
			loadError = e;
		} finally {
			loading = false;
		}
	}

	onMount(load);

	function limitChanged(on: boolean) {
		if (on && limitKm === null) limitKm = DEFAULT_LIMIT_KM;
	}

	function inRange(km: number | null, maxM: number): km is number {
		if (typeof km !== 'number' || !Number.isFinite(km)) return false;
		const m = kmToM(km);
		return m >= AREA_RADIUS_MIN_M && m <= maxM;
	}

	async function save() {
		errors = {};
		if (!inRange(radiusKm, AREA_RADIUS_MAX_M)) {
			errors.radius = `Spindulys turi būti nuo ${formatDistance(AREA_RADIUS_MIN_M)} iki ${formatDistance(AREA_RADIUS_MAX_M)}`;
		}
		if (limitOn && !inRange(limitKm, HOME_DISTANCE_MAX_M)) {
			errors.limit = `Atstumas turi būti nuo ${formatDistance(AREA_RADIUS_MIN_M)} iki ${formatDistance(HOME_DISTANCE_MAX_M)}`;
		}
		if (errors.radius || errors.limit || radiusKm === null) return;

		const patch: SettingsPatch = {
			default_dislike_radius_m: kmToM(radiusKm),
			home: home ? { lat: home.lat, lng: home.lng, label: homeLabel.trim() } : null,
			max_home_distance_m: limitOn && limitKm !== null ? kmToM(limitKm) : null
		};
		saving = true;
		try {
			const saved = await patchSettings(patch);
			fill(saved);
			const homeText = saved.home ? saved.home.label || 'taškas be pavadinimo' : 'nenustatyti';
			const limitText =
				saved.max_home_distance_m !== null ? formatDistance(saved.max_home_distance_m) : 'be ribos';
			savedSummary = `Išsaugota: numatytasis spindulys ${formatDistance(saved.default_dislike_radius_m)}, namai: ${homeText}, atstumas nuo namų: ${limitText}`;
			toast.success(savedSummary);
		} catch (e) {
			errors = fieldErrors(e, {
				default_dislike_radius_m: 'radius',
				home: 'home',
				lat: 'home',
				lng: 'home',
				label: 'home',
				max_home_distance_m: 'limit'
			});
			if (errors.form) toast.error(errors.form);
		} finally {
			saving = false;
		}
	}

	const circles = $derived<MapCircle[]>(
		limitOn && home && inRange(limitKm, HOME_DISTANCE_MAX_M)
			? [{ id: 'limit', lat: home.lat, lng: home.lng, radius_m: kmToM(limitKm), kind: 'limit' }]
			: []
	);
</script>

<svelte:head>
	<title>Nustatymai — NT Paieška</title>
</svelte:head>

<PageHeader
	title="Nustatymai"
	description="Numatytasis spindulys, namų taškas, atstumo riba, dienos suvestinė ir telefono prieiga."
/>

<ConfirmDialog bind:open={guard.open} {...unsavedDialog} onconfirm={guard.proceed} />

<div class="page-container pb-10">
	{#if loading}
		<div class="flex max-w-2xl flex-col gap-4" aria-busy="true">
			<Skeleton width="30%" height="1.25rem" />
			<Skeleton variant="block" height="2.5rem" width="12rem" />
			<Skeleton variant="block" height="16rem" />
		</div>
	{:else if loadError}
		<ErrorNotice title="Nepavyko užkrauti nustatymų" error={loadError} onretry={load} />
	{:else}
		<div class="flex max-w-2xl flex-col gap-8">
			<section aria-labelledby="radius-title" class="flex flex-col gap-3">
				<h2 id="radius-title" class="text-lg font-semibold text-ink">Numatytasis spindulys</h2>
				<p class="max-w-prose text-sm text-ink-muted">
					Tiek aplink naują nemėgstamą vietą slepiami skelbimai, kai spindulio nenurodote patys.
					Jau sukurtų vietų tai nekeičia.
				</p>
				<Field label="Spindulys" error={errors.radius} class="w-full max-w-[14rem]">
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
			</section>

			<section aria-labelledby="home-title" class="flex flex-col gap-3 border-t border-line pt-8">
				<h2 id="home-title" class="text-lg font-semibold text-ink">Namų taškas</h2>
				<p class="max-w-prose text-sm text-ink-muted">
					Nuo šio taško skaičiuojami atstumai. Be jo skelbimų sąrašo atstumo filtras neveikia.
				</p>
				<PointPicker
					bind:point={home}
					bind:label={homeLabel}
					{circles}
					clearable
					error={errors.home}
					mapClass="h-72"
				/>
			</section>

			<section aria-labelledby="limit-title" class="flex flex-col gap-3 border-t border-line pt-8">
				<h2 id="limit-title" class="text-lg font-semibold text-ink">Didžiausias atstumas nuo namų</h2>
				<Switch
					bind:checked={limitOn}
					onchange={limitChanged}
					disabled={!home}
					label="Riboti atstumą"
					description={!home
						? 'Pirmiausia nustatykite namų tašką.'
						: limitOn
							? 'Įjungta: rodomi tik skelbimai ne toliau nuo namų.'
							: 'Išjungta: atstumas neribojamas.'}
				/>
				<Field
					label="Atstumas"
					error={errors.limit}
					hint={!home ? 'Neprieinama be namų taško.' : undefined}
					class="w-full max-w-[14rem]"
				>
					{#snippet children(a)}
						<NumberInput
							{...a}
							bind:value={limitKm}
							oninput={() => (errors = { ...errors, limit: undefined })}
							unit="km"
							step={5}
							min={mToKm(AREA_RADIUS_MIN_M)}
							max={mToKm(HOME_DISTANCE_MAX_M)}
							disabled={!home || !limitOn}
						/>
					{/snippet}
				</Field>
			</section>

			{#if errors.form}
				<p class="text-sm text-status-error" role="alert">{errors.form}</p>
			{/if}
		</div>
	{/if}

	<div class="mt-8 max-w-2xl border-t border-line pt-8">
		<DigestCard />
	</div>

	<div class="mt-8 max-w-2xl border-t border-line pt-8">
		<LanCard />
	</div>
</div>

{#if !loading && !loadError}
	<ActionBar>
		<p class="min-w-0 flex-1 text-sm {dirty ? 'text-ink' : 'text-ink-muted'}" role="status">
			{#if dirty}
				Yra neišsaugotų pakeitimų.
			{:else if savedSummary}
				{savedSummary}
			{:else}
				Pakeitimų nėra.
			{/if}
		</p>
		<Button variant="primary" onclick={save} loading={saving} disabled={!dirty}>Išsaugoti</Button>
	</ActionBar>
{/if}
