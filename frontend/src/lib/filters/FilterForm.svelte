<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import {
		createSavedFilter,
		patchSavedFilter,
		type SavedFilter,
		type SavedFilterInput,
		type Settings
	} from '$lib/api/app';
	import { geocode, type GeocodeResult } from '$lib/api/app';
	import { geocodeFailure } from '$lib/locations/geo';
	import { getDigestStatus } from '$lib/api/digest';
	import { ApiError, errorMessage } from '$lib/api/http';
	import {
		ActionBar,
		Button,
		Chip,
		ConfirmDialog,
		ErrorNotice,
		Field,
		Icon,
		NumberInput,
		Switch,
		TagInput,
		TextInput,
		UnsavedGuard,
		unsavedDialog
	} from '$lib/ui';
	import RangeField from './RangeField.svelte';
	import { PROPERTY_TYPES, filterTypes, slotErrors, type SlotErrors } from './summary';

	interface Props {
		/** The filter being edited; leave out for a new one. */
		initial?: SavedFilter;
		/** The owner's home point (or null). The distance-from-home limit needs it. */
		home: Settings['home'];
		/** Called with the saved filter once the API accepted it. */
		onsaved: (saved: SavedFilter) => void;
		oncancel: () => void;
	}

	let { initial, home, onsaved, oncancel }: Props = $props();

	// The form edits a copy: nothing is sent until "Išsaugoti".
	const start = untrack(() => initial);

	const toKm = (m: number | null | undefined) => (m ? Math.round((m / 1000) * 10) / 10 : null);
	const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

	let name = $state(start?.name ?? '');
	let types = $state<Record<string, boolean>>(
		Object.fromEntries(PROPERTY_TYPES.map((t) => [t.value, filterTypes(start ?? { property_types: [], property_type: '' }).includes(t.value)]))
	);
	let minPrice = $state<number | null>(start?.min_price ?? null);
	let maxPrice = $state<number | null>(start?.max_price ?? null);
	let minArea = $state<number | null>(start?.min_area_sqm ?? null);
	let maxArea = $state<number | null>(start?.max_area_sqm ?? null);
	let minPlot = $state<number | null>(start?.min_plot_ares ?? null);
	let maxPlot = $state<number | null>(start?.max_plot_ares ?? null);
	let rooms = $state<number | null>(start?.rooms ?? null);
	let newOnly = $state(start?.is_new_construction === true);
	let keywords = $state<string[]>([...(start?.keywords ?? [])]);
	let point = $state<{ lat: number; lng: number; label: string } | null>(
		start && start.lat !== null && start.lng !== null
			? { lat: start.lat, lng: start.lng, label: `${start.lat.toFixed(4)}, ${start.lng.toFixed(4)}` }
			: null
	);
	let radiusKm = $state<number | null>(toKm(start?.radius_m) ?? 5);
	let homeKm = $state<number | null>(toKm(start?.max_home_distance_m));
	let hideDisliked = $state(start?.hide_disliked ?? true);
	let inDigest = $state(start?.include_in_digest ?? true);
	let alertOn = $state(start?.instant_alert ?? false);
	let alertScore = $state<number | null>(start?.alert_min_score ?? null);

	// Which channels can carry a message. Only asked about when the alert is on: with none set up
	// the switch saves fine but nothing would be sent, and the form says what to set.
	let channels = $state<string[] | null>(null);
	let channelsFailed = $state(false);
	onMount(async () => {
		try {
			channels = (await getDigestStatus()).channels;
		} catch {
			channelsFailed = true;
		}
	});

	let errors = $state<SlotErrors>({});
	let saving = $state(false);

	// An error stays until its field is touched again, then goes away on its own.
	function clearWhenChanged(slot: keyof SlotErrors, ...watched: unknown[]) {
		void watched;
		untrack(() => {
			if (errors[slot] !== undefined) delete errors[slot];
		});
	}
	$effect(() => clearWhenChanged('name', name));
	$effect(() => clearWhenChanged('price', minPrice, maxPrice));
	$effect(() => clearWhenChanged('area', minArea, maxArea));
	$effect(() => clearWhenChanged('plot', minPlot, maxPlot));
	$effect(() => clearWhenChanged('rooms', rooms));
	$effect(() => clearWhenChanged('keywords', [...keywords]));
	$effect(() => clearWhenChanged('home', homeKm));
	$effect(() => clearWhenChanged('alert', alertScore));
	$effect(() => clearWhenChanged('location', point, radiusKm));

	// --- Place search ---
	let query = $state('');
	let results = $state<GeocodeResult[]>([]);
	let searching = $state(false);
	let searched = $state(false);
	let searchError = $state('');

	async function search() {
		const q = query.trim();
		if (!q) return;
		searching = true;
		searchError = '';
		try {
			results = (await geocode(q)).slice(0, 5);
			searched = true;
		} catch (e) {
			results = [];
			searched = false;
			searchError = `Nepavyko ieškoti vietos: ${geocodeFailure(e)}`;
		} finally {
			searching = false;
		}
	}

	function choose(r: GeocodeResult) {
		point = { lat: r.lat, lng: r.lng, label: r.display_name };
		results = [];
		searched = false;
		query = '';
		delete errors.location;
	}

	function clearPoint() {
		point = null;
	}

	// --- Save ---
	function payload(): SavedFilterInput {
		return {
			name: name.trim(),
			lat: point?.lat ?? null,
			lng: point?.lng ?? null,
			radius_m: Math.round((num(radiusKm) ?? 5) * 1000),
			min_price: num(minPrice),
			max_price: num(maxPrice),
			rooms: num(rooms),
			// The older single type is folded into the list; sending '' retires it.
			property_type: '',
			property_types: PROPERTY_TYPES.filter((t) => types[t.value]).map((t) => t.value) as SavedFilterInput['property_types'],
			listing_type: (initial?.listing_type ?? 'sale') as SavedFilterInput['listing_type'],
			is_new_construction: newOnly ? true : null,
			min_area_sqm: num(minArea),
			max_area_sqm: num(maxArea),
			min_plot_ares: num(minPlot),
			max_plot_ares: num(maxPlot),
			keywords,
			max_home_distance_m: home && num(homeKm) ? Math.round(num(homeKm)! * 1000) : null,
			hide_disliked: hideDisliked,
			include_in_digest: inDigest,
			instant_alert: alertOn,
			alert_min_score: num(alertScore),
			is_active: initial?.is_active ?? true
		};
	}

	/** Mistakes the owner can fix before the server is asked. The server checks again. */
	function precheck(p: SavedFilterInput): SlotErrors {
		const e: SlotErrors = {};
		if (!p.name) e.name = 'Įveskite filtro pavadinimą';
		const above = (lo: number | null | undefined, hi: number | null | undefined) =>
			lo !== null && lo !== undefined && hi !== null && hi !== undefined && lo > hi;
		if (above(p.min_price, p.max_price)) e.price = '„Nuo“ didesnė už „iki“';
		if (above(p.min_area_sqm, p.max_area_sqm)) e.area = '„Nuo“ didesnė už „iki“';
		if (above(p.min_plot_ares, p.max_plot_ares)) e.plot = '„Nuo“ didesnė už „iki“';
		if (p.rooms !== null && p.rooms !== undefined && (!Number.isInteger(p.rooms) || p.rooms < 1)) {
			e.rooms = 'Įveskite sveiką skaičių nuo 1';
		}
		return e;
	}

	async function save(event: SubmitEvent) {
		event.preventDefault();
		const body = payload();
		errors = precheck(body);
		if (Object.keys(errors).length) return;
		saving = true;
		try {
			const saved = initial ? await patchSavedFilter(initial.id, body) : await createSavedFilter(body);
			done = true;
			onsaved(saved);
		} catch (e) {
			errors =
				e instanceof ApiError && e.status === 422
					? slotErrors(e.body, e.detail)
					: { general: errorMessage(e, 'Nepavyko išsaugoti filtro') };
		} finally {
			saving = false;
		}
	}

	const selectedCount = $derived(PROPERTY_TYPES.filter((t) => types[t.value]).length);

	// --- Unsaved edits ---
	// The form as it was handed over: what `payload()` gives before anything is touched.
	const baseline = untrack(() => JSON.stringify(payload()));
	// Set once the API accepted it: the page then leaves on its own, without a question.
	let done = $state(false);
	const dirty = $derived(!done && JSON.stringify(payload()) !== baseline);
	const guard = new UnsavedGuard(() => dirty);
</script>

<form onsubmit={save} novalidate class="flex flex-col">
	<div class="page-container pb-8">
		<div class="flex max-w-2xl flex-col gap-8">
			<section class="flex flex-col gap-5" aria-label="Pagrindinė informacija">
				<Field label="Pavadinimas" required error={errors.name}>
					{#snippet children(a)}
						<TextInput {...a} bind:value={name} maxlength={200} placeholder="Pvz. Sklypai prie jūros" autocomplete="off" />
					{/snippet}
				</Field>

				<fieldset class="flex flex-col gap-2" aria-describedby="types-hint">
					<legend class="mb-1.5 text-sm font-medium text-ink">Turto tipai</legend>
					<div class="flex flex-wrap gap-2">
						{#each PROPERTY_TYPES as t (t.value)}
							<Chip bind:pressed={types[t.value]}>{t.label}</Chip>
						{/each}
					</div>
					<p id="types-hint" class="text-xs text-ink-subtle">
						{selectedCount ? 'Rodomi pasirinkti tipai.' : 'Nepasirinkus nieko, tinka visi tipai.'}
					</p>
					{#if errors.types}<p class="text-xs text-status-error" role="alert">{errors.types}</p>{/if}
				</fieldset>
			</section>

			<section class="flex flex-col gap-5 border-t border-line pt-6" aria-labelledby="f-size">
				<h2 id="f-size" class="text-lg font-semibold text-ink">Kaina ir dydis</h2>
				<div class="grid gap-5 sm:grid-cols-2">
					<RangeField label="Kaina" bind:min={minPrice} bind:max={maxPrice} unit="€" step={1000} error={errors.price} />
					<RangeField label="Gyvenamasis plotas" bind:min={minArea} bind:max={maxArea} unit="m²" error={errors.area} />
					<RangeField
						label="Sklypo dydis"
						bind:min={minPlot}
						bind:max={maxPlot}
						unit="a"
						hint="Arais; 100 a = 1 ha"
						error={errors.plot}
					/>
					<Field label="Kambarių skaičius" hint="Tikslus skaičius; tuščia reiškia bet kiek" error={errors.rooms}>
						{#snippet children(a)}<NumberInput {...a} bind:value={rooms} min={1} step={1} placeholder="Bet kiek" />{/snippet}
					</Field>
				</div>
				<Switch bind:checked={newOnly} label="Tik nauja statyba" />
			</section>

			<section class="flex flex-col gap-5 border-t border-line pt-6" aria-labelledby="f-words">
				<h2 id="f-words" class="text-lg font-semibold text-ink">Raktažodžiai</h2>
				<Field
					label="Žodžiai skelbime"
					hint="Kiekvienas žodis turi būti pavadinime, aprašyme ar adrese. Ieškoma pagal žodžio pradžią ir be diakritikų: „mišk“ randa miškas, miško, miške."
					error={errors.keywords}
				>
					{#snippet children(a)}<TagInput {...a} bind:value={keywords} placeholder="Pvz. mišk, ežer" maxItems={20} maxLength={50} />{/snippet}
				</Field>
			</section>

			<section class="flex flex-col gap-5 border-t border-line pt-6" aria-labelledby="f-place">
				<h2 id="f-place" class="text-lg font-semibold text-ink">Vieta</h2>

				<div class="flex flex-col gap-3">
					<Field
						label="Adresas ar vietovė"
						hint={point ? undefined : 'Palikite tuščią, jei ieškote visoje Lietuvoje.'}
						error={errors.location}
					>
						{#snippet children(a)}
							<div class="flex gap-2">
								<TextInput
									{...a}
									bind:value={query}
									placeholder={point ? 'Ieškoti kito taško' : 'Pvz. Kretinga, Vilniaus g.'}
									autocomplete="off"
									onkeydown={(e: KeyboardEvent) => {
										if (e.key === 'Enter') {
											e.preventDefault();
											search();
										}
									}}
								/>
								<Button class="shrink-0" loading={searching} disabled={!query.trim()} onclick={search}>Ieškoti</Button>
							</div>
						{/snippet}
					</Field>

					{#if searchError}
						<p class="text-xs text-status-error" role="alert">{searchError}</p>
					{:else if searched && !results.length}
						<p class="text-sm text-ink-muted" role="status">Tokios vietos nerasta. Pabandykite tikslesnį adresą.</p>
					{/if}

					{#if results.length}
						<ul class="divide-y divide-line overflow-hidden rounded-control border border-line-strong bg-surface" aria-label="Rastos vietos">
							{#each results as r (r.lat + ',' + r.lng + r.display_name)}
								<li>
									<button
										type="button"
										class="flex min-h-10 w-full items-start gap-2 px-3 py-2 text-left text-sm text-ink transition-colors duration-150 hover:bg-gray-50"
										onclick={() => choose(r)}
									>
										<Icon name="map-pin" class="mt-0.5 shrink-0 text-ink-subtle" />
										<span class="min-w-0 break-words">{r.display_name}</span>
									</button>
								</li>
							{/each}
						</ul>
					{/if}

					{#if point}
						<div class="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-control bg-gray-50 px-3 py-2">
							<Icon name="map-pin" class="shrink-0 text-brand-600" />
							<p class="min-w-0 flex-1 break-words text-sm text-ink" aria-live="polite">{point.label}</p>
							<Button size="sm" variant="quiet" onclick={clearPoint}>Pašalinti tašką</Button>
						</div>
						<Field class="max-w-xs" label="Spindulys" hint="Skelbimai ne toliau nei tiek nuo taško">
							{#snippet children(a)}<NumberInput {...a} bind:value={radiusKm} unit="km" min={0.1} max={100} step={0.5} />{/snippet}
						</Field>
					{/if}
				</div>

				<Field
					class="max-w-xs"
					label="Didžiausias atstumas nuo namų"
					hint={home
						? `Namai: ${home.label || 'nustatyti'}. Tuščia reiškia be apribojimo.`
						: 'Pirmiausia nustatykite namų tašką nustatymuose.'}
					error={errors.home}
				>
					{#snippet children(a)}
						<NumberInput {...a} bind:value={homeKm} unit="km" min={0.1} max={500} step={1} disabled={!home} placeholder="Be apribojimo" />
					{/snippet}
				</Field>
				{#if !home}
					<p class="-mt-3 text-sm"><a href="/settings" class="text-brand-700 underline underline-offset-2 hover:text-brand-800">Atidaryti nustatymus</a></p>
				{/if}
			</section>

			<section class="flex flex-col gap-4 border-t border-line pt-6" aria-labelledby="f-show">
				<h2 id="f-show" class="text-lg font-semibold text-ink">Rodymas ir suvestinė</h2>
				<Switch
					bind:checked={hideDisliked}
					label="Slėpti nemėgstamas vietas"
					description="Neberodo skelbimų iš vietų, kurias pažymėjote kaip nemėgstamas."
				/>
				<Switch
					bind:checked={inDigest}
					label="Įtraukti į dienos suvestinę"
					description="Nauji ir atpigę skelbimai pagal šį filtrą ateina į kasdienę suvestinę."
				/>
				<Switch
					bind:checked={alertOn}
					label="Pranešti iškart"
					description="Apie naują atitinkantį skelbimą pranešama per kelias minutes, nelaukiant suvestinės."
				/>
				{#if alertOn}
					<Field
						class="max-w-xs pl-12"
						label="Mažiausias raktažodžių balas"
						hint="Tuščia reiškia, kad pranešama apie kiekvieną naują skelbimą. Balą skelbimui duoda raktažodžių taisyklės."
						error={errors.alert}
					>
						{#snippet children(a)}<NumberInput {...a} bind:value={alertScore} step={0.5} placeholder="Be ribos" />{/snippet}
					</Field>
					{#if channels !== null && !channels.length}
						<p class="pl-12 text-sm text-status-warning" role="status">
							Pranešimų kanalas nenustatytas, todėl niekas nebus siunčiama. Nustatykite aplinkos kintamuosius
							<code class="text-ink">NOTIFY_EMAIL</code> arba
							<code class="text-ink">TELEGRAM_BOT_TOKEN</code> ir
							<code class="text-ink">TELEGRAM_CHAT_ID</code>.
						</p>
					{:else if channelsFailed}
						<p class="pl-12 text-sm text-ink-muted" role="status">Nepavyko patikrinti, ar nustatytas pranešimų kanalas.</p>
					{/if}
				{/if}
			</section>

			{#if errors.general}
				<ErrorNotice title="Nepavyko išsaugoti filtro" message={errors.general} />
			{/if}
		</div>
	</div>

	<ActionBar>
		{#if Object.keys(errors).some((k) => k !== 'general')}
			<p class="mr-auto text-sm text-status-error" role="status">Pataisykite pažymėtus laukus.</p>
		{/if}
		<div class="ml-auto flex items-center gap-3">
			<Button variant="quiet" onclick={() => guard.bypass(oncancel)} disabled={saving}>Atšaukti</Button>
			<Button variant="primary" type="submit" loading={saving}>
				{initial ? 'Išsaugoti pakeitimus' : 'Išsaugoti filtrą'}
			</Button>
		</div>
	</ActionBar>
</form>

<ConfirmDialog bind:open={guard.open} {...unsavedDialog} onconfirm={guard.proceed} />
