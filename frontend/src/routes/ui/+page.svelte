<script lang="ts">
	// Kitchen sink: every token and primitive in its states. Not linked from the nav.
	// Open /ui to check the design system by eye; add a primitive here when you add one.
	import {
		ActionBar,
		Badge,
		Button,
		Card,
		Checkbox,
		Chip,
		ConfirmDialog,
		Dialog,
		EmptyState,
		ErrorNotice,
		Field,
		Icon,
		Lightbox,
		LiveScreen,
		NumberInput,
		PageHeader,
		SegmentedControl,
		Select,
		Skeleton,
		Switch,
		TagInput,
		TextInput,
		attention,
		formatArea,
		formatDate,
		formatDistance,
		formatPlot,
		formatPrice,
		formatRelativeDate,
		plural,
		toast
	} from '$lib/ui';
	import ExportCsvButton from '$lib/export/ExportCsvButton.svelte';
	import PrintLink from '$lib/export/PrintLink.svelte';
	import { iconNames } from '$lib/ui/Icon.svelte';
	import type { Mark, MarkInput } from '$lib/api/app';
	import StageSelect from '$lib/progress/StageSelect.svelte';
	import ViewingFields from '$lib/progress/ViewingFields.svelte';
	import { STAGES } from '$lib/progress/stages';
	import CompareToggle from '$lib/compare/CompareToggle.svelte';
	import CompareTray from '$lib/compare/CompareTray.svelte';
	import { CompareSelection } from '$lib/compare/store.svelte';
	import type { BadgeTone, LiveScreenState } from '$lib/ui';

	const liveScreenStates: LiveScreenState[] = [
		'hidden',
		'connecting',
		'connected',
		'reconnecting',
		'unavailable'
	];
	let liveViewOnly = $state(false);

	const neutral = ['50', '100', '200', '300', '400', '500', '600', '700', '800', '900'];
	const neutralBg: Record<string, string> = {
		'50': 'bg-gray-50', '100': 'bg-gray-100', '200': 'bg-gray-200', '300': 'bg-gray-300', '400': 'bg-gray-400',
		'500': 'bg-gray-500', '600': 'bg-gray-600', '700': 'bg-gray-700', '800': 'bg-gray-800', '900': 'bg-gray-900'
	};
	const brandBg: Record<string, string> = {
		'50': 'bg-brand-50', '100': 'bg-brand-100', '200': 'bg-brand-200', '300': 'bg-brand-300', '400': 'bg-brand-400',
		'500': 'bg-brand-500', '600': 'bg-brand-600', '700': 'bg-brand-700', '800': 'bg-brand-800', '900': 'bg-brand-900'
	};
	const tones: { tone: BadgeTone; label: string; use: string }[] = [
		{ tone: 'new', label: 'Naujas', use: 'new ad since last visit' },
		{ tone: 'drop', label: 'Kaina krito', use: 'price drop' },
		{ tone: 'inactive', label: 'Neaktualus', use: 'ad is gone from the source' },
		{ tone: 'hidden', label: 'Paslėptas', use: 'hidden by the owner' },
		{ tone: 'favourite', label: 'Mėgstamas', use: 'favourite' },
		{ tone: 'warning', label: 'Dėmesio', use: 'needs a look' },
		{ tone: 'error', label: 'Klaida', use: 'failed' },
		{ tone: 'success', label: 'Sėkminga', use: 'worked' },
		{ tone: 'neutral', label: 'Aruodas', use: 'plain label (source, type)' }
	];
	const toneChip: Record<string, string> = {
		new: 'bg-status-new-soft border-status-new-line',
		drop: 'bg-status-drop-soft border-status-drop-line',
		inactive: 'bg-status-inactive-soft border-status-inactive-line',
		hidden: 'bg-status-hidden-soft border-status-hidden-line',
		favourite: 'bg-status-favourite-soft border-status-favourite-line',
		warning: 'bg-status-warning-soft border-status-warning-line',
		error: 'bg-status-error-soft border-status-error-line',
		success: 'bg-status-success-soft border-status-success-line',
		neutral: 'bg-gray-100 border-line'
	};

	// Demo state
	let view = $state('all');
	let chipA = $state(true);
	let chipB = $state(false);
	let text = $state('Kretinga');
	let emptyText = $state('');
	let price = $state<number | null>(150000);
	let plot = $state<number | null>(null);
	let kind = $state('');
	let agree = $state(true);
	let notes = $state(false);
	let showHidden = $state(false);
	let dialogOpen = $state(false);
	let lightboxOpen = $state(false);
	let lightboxIndex = $state(0);
	const demoPhotos = Array.from(
		{ length: 6 },
		(_, i) => `https://photos.example.invalid/demo/${i + 1}.jpg`
	);
	let confirmOpen = $state(false);
	let dangerOpen = $state(false);
	let saving = $state(false);
	let attempts = $state(0);

	const views = [
		{ value: 'all', label: 'Visi', count: 128 },
		{ value: 'new', label: 'Nauji', count: 12 },
		{ value: 'fav', label: 'Mėgstami', count: 3 },
		{ value: 'hidden', label: 'Paslėpti', count: 41 },
		{ value: 'inactive', label: 'Neaktualūs', count: 9 },
		{ value: 'rejected', label: 'Atmesta', count: 17 }
	];
	const kinds = [
		{ value: 'house', label: 'Namas' },
		{ value: 'plot', label: 'Sklypas' },
		{ value: 'farm', label: 'Sodyba', disabled: true }
	];

	async function fakeSave() {
		saving = true;
		await new Promise((r) => setTimeout(r, 1200));
		saving = false;
		toast.success('Išsaugota');
	}

	// ErrorNotice retry: fails twice, then the "load" works.
	async function retry() {
		attempts += 1;
		await new Promise((r) => setTimeout(r, 700));
		if (attempts < 3) throw new Error('still failing');
		toast.success('Pavyko užkrauti');
	}

	let tags = $state(['miško', 'sodyba']);

	// A stand-in for the mark write, so the progress controls can be tried without saving anything.
	const blankMark = (stage = '', stage_label = ''): Mark => ({
		listing_id: 0,
		is_favourite: false,
		favourited_at: null,
		note: '',
		note_updated_at: null,
		seen_at: null,
		stage,
		stage_label,
		viewing_at: null,
		remind_at: null,
		stage_changed_at: null,
		hidden_at: null
	});
	let demoMark = $state<Mark>(blankMark());
	let demoStage2 = $state<Mark>(blankMark('viewing_planned', 'Suplanuota apžiūra'));
	async function fakeMark(_id: number, input: MarkInput): Promise<Mark> {
		await new Promise((r) => setTimeout(r, 200));
		const next = { ...demoMark };
		if ('stage' in input) {
			next.stage = input.stage ?? '';
			next.stage_label = STAGES.find((s) => s.value === next.stage)?.label ?? '';
		}
		// The real API reads a time without a zone as Lithuanian time; here the browser's zone does.
		if ('viewing_at' in input) {
			next.viewing_at = input.viewing_at ? new Date(input.viewing_at).toISOString() : null;
		}
		if ('remind_at' in input) next.remind_at = input.remind_at ?? null;
		return next;
	}
	// Its own selection, so the demo never touches the owner's real one.
	const demoCompare = new CompareSelection('nt.compare.ui-demo');

	const now = new Date();
	const ago = (ms: number) => new Date(now.getTime() - ms);
	const MIN = 60_000;
	const HOUR = 60 * MIN;
	const DAY = 24 * HOUR;
</script>

<svelte:head>
	<title>UI — NT Paieška</title>
</svelte:head>

<PageHeader
	title="Dizaino sistema"
	description="Visi komponentai ir žetonai būsenomis. Vidinis puslapis, neįtrauktas į meniu."
>
	{#snippet actions()}
		<Button variant="primary" onclick={() => toast.show('Pavyzdinis pranešimas')}>Pagrindinis veiksmas</Button>
	{/snippet}
</PageHeader>

<div class="page-container flex flex-col gap-12 pb-24 pt-2">
	<!-- Colour -->
	<section class="flex flex-col gap-4" aria-labelledby="colour">
		<h2 id="colour" class="text-lg font-semibold">Spalvos</h2>
		<div class="grid gap-4 sm:grid-cols-2">
			<div>
				<p class="mb-2 text-sm font-medium">Neutral (gray)</p>
				<div class="flex overflow-hidden rounded-control border border-line">
					{#each neutral as step}
						<div class="flex h-14 flex-1 items-end p-1 text-[10px] {neutralBg[step]} {Number(step) >= 500 ? 'text-white' : 'text-ink'}">{step}</div>
					{/each}
				</div>
			</div>
			<div>
				<p class="mb-2 text-sm font-medium">Brand (blue)</p>
				<div class="flex overflow-hidden rounded-control border border-line">
					{#each neutral as step}
						<div class="flex h-14 flex-1 items-end p-1 text-[10px] {brandBg[step]} {Number(step) >= 500 ? 'text-white' : 'text-ink'}">{step}</div>
					{/each}
				</div>
			</div>
		</div>
		<div class="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
			<div class="rounded-control border border-line bg-canvas p-3 text-sm">canvas<br /><span class="text-xs text-ink-subtle">page background</span></div>
			<div class="rounded-control border border-line bg-surface p-3 text-sm">surface<br /><span class="text-xs text-ink-subtle">cards, header, inputs</span></div>
			<div class="rounded-control border-2 border-line p-3 text-sm">line<br /><span class="text-xs text-ink-subtle">borders</span></div>
			<div class="rounded-control border-2 border-line-strong p-3 text-sm">line-strong<br /><span class="text-xs text-ink-subtle">control borders</span></div>
			<div class="rounded-control border border-line p-3 text-sm"><span class="text-ink">ink</span> · <span class="text-ink-muted">muted</span> · <span class="text-ink-subtle">subtle</span></div>
		</div>
		<div class="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
			{#each tones as t}
				<div class="flex items-center gap-3 rounded-control border p-2.5 {toneChip[t.tone]}">
					<Badge tone={t.tone}>{t.label}</Badge>
					<span class="text-xs text-ink-muted">status-{t.tone === 'neutral' ? 'neutral (gray)' : t.tone} · {t.use}</span>
				</div>
			{/each}
		</div>
	</section>

	<!-- Type -->
	<section class="flex flex-col gap-3" aria-labelledby="type">
		<h2 id="type" class="text-lg font-semibold">Tipografija</h2>
		<Card class="flex flex-col gap-3">
			<p class="text-2xl font-semibold tracking-tight">text-2xl semibold: Puslapio antraštė</p>
			<p class="text-lg font-semibold">text-lg semibold: Skyriaus antraštė</p>
			<p class="text-base">text-base: Skaitomas tekstas, aprašymai, pastabos. Ąčęėįšųūž ĄČĘĖĮŠŲŪŽ.</p>
			<p class="text-sm">text-sm: Valdikliai, lentelės, sąrašai, pagrindinis sąsajos tekstas.</p>
			<p class="text-sm text-ink-muted">text-sm ink-muted: antrinis tekstas.</p>
			<p class="text-xs text-ink-subtle">text-xs ink-subtle: antraštės, ženklai, pagalbinis tekstas.</p>
			<p class="text-sm tabular-nums">tabular-nums: 1 111 € · 8 888 € · 125 000 €</p>
		</Card>
	</section>

	<!-- Shape -->
	<section class="flex flex-col gap-3" aria-labelledby="shape">
		<h2 id="shape" class="text-lg font-semibold">Kampai, šešėliai, fokusas</h2>
		<div class="flex flex-wrap gap-4">
			<div class="flex h-16 w-32 items-center justify-center rounded-control border border-line-strong bg-surface text-xs">rounded-control</div>
			<div class="flex h-16 w-32 items-center justify-center rounded-card border border-line bg-surface text-xs">rounded-card</div>
			<div class="flex h-16 w-32 items-center justify-center rounded-full border border-line bg-surface text-xs">rounded-full</div>
			<div class="flex h-16 w-32 items-center justify-center rounded-control bg-surface text-xs shadow-raised">shadow-raised</div>
			<div class="flex h-16 w-32 items-center justify-center rounded-card bg-surface text-xs shadow-overlay">shadow-overlay</div>
			<button type="button" class="h-16 w-32 rounded-control border border-line-strong bg-surface text-xs">Tab čia: fokuso žiedas</button>
		</div>
	</section>

	<!-- Buttons -->
	<section class="flex flex-col gap-3" aria-labelledby="buttons">
		<h2 id="buttons" class="text-lg font-semibold">Mygtukai</h2>
		<Card class="flex flex-col gap-4">
			<div class="flex flex-wrap items-center gap-3">
				<Button variant="primary">Pagrindinis</Button>
				<Button variant="secondary">Antrinis</Button>
				<Button variant="quiet">Tylus</Button>
				<Button variant="danger">Pavojingas</Button>
				<Button variant="primary" icon="plus">Su ikona</Button>
				<Button variant="secondary" href="/scans" icon="external-link">Nuoroda</Button>
			</div>
			<div class="flex flex-wrap items-center gap-3">
				<Button variant="primary" disabled>Išjungtas</Button>
				<Button variant="secondary" disabled>Išjungtas</Button>
				<Button variant="quiet" disabled>Išjungtas</Button>
				<Button variant="primary" loading={saving} onclick={fakeSave}>{saving ? 'Saugoma' : 'Išsaugoti (spustelėkite)'}</Button>
				<Button variant="secondary" loading>Kraunama</Button>
			</div>
			<div class="flex flex-wrap items-center gap-3">
				<Button size="sm" variant="primary">sm pagrindinis</Button>
				<Button size="sm">sm antrinis</Button>
				<Button size="sm" variant="quiet">sm tylus</Button>
				<Button size="sm" variant="danger">sm pavojingas</Button>
			</div>
			<Button block variant="primary" class="sm:hidden">block (tik telefone)</Button>
		</Card>
	</section>

	<!-- Export and print (lib/export) -->
	<section class="flex flex-col gap-3" aria-labelledby="export">
		<h2 id="export" class="text-lg font-semibold">Eksportas ir spausdinimas</h2>
		<Card class="flex flex-col gap-3">
			<p class="text-sm text-ink-muted">
				<code>ExportCsvButton</code> (prop <code>query</code>: tai, ką grąžina
				<code>toFeedQuery</code>) ir <code>PrintLink</code> (prop <code>id</code>). Abu tylūs.
			</p>
			<div class="flex flex-wrap items-center gap-3">
				<ExportCsvButton query={{ view: 'all', sort: 'newest' }} />
				<ExportCsvButton query={{ view: 'favourites', sort: 'price_asc' }} size="sm" />
				<ExportCsvButton query={{}} disabled />
				<PrintLink id={1} />
				<PrintLink id={1} size="sm" />
			</div>
		</Card>
	</section>

	<!-- Badges & chips -->
	<section class="flex flex-col gap-3" aria-labelledby="badges">
		<h2 id="badges" class="text-lg font-semibold">Ženklai, žetonai, rodiniai</h2>
		<Card class="flex flex-col gap-5">
			<div class="flex flex-wrap items-center gap-2">
				{#each tones as t}<Badge tone={t.tone}>{t.label}</Badge>{/each}
				<Badge tone="favourite" icon="star">Mėgstamas</Badge>
				<Badge tone="hidden" icon="eye-off">Paslėptas</Badge>
				<Badge tone="drop">−12 000 €</Badge>
			</div>
			<div class="flex flex-wrap items-center gap-2">
				<Chip bind:pressed={chipA} count={12}>Nauji</Chip>
				<Chip bind:pressed={chipB}>Rodyti paslėptus</Chip>
				<Chip disabled>Išjungtas</Chip>
			</div>
			<div class="flex flex-col gap-2">
				<p class="text-xs text-ink-subtle">SegmentedControl, vidinė būsena (bind:value). Siaurame ekrane (telefone) parinktys keliamos į antrą eilutę, o ne slepiamos; telefone elementai 40 px aukščio</p>
				<SegmentedControl options={views} label="Skelbimų rodinys" bind:value={view} />
				<p class="mt-2 text-xs text-ink-subtle">SegmentedControl, URL režimas (?view=...): paspauskite ir pažiūrėkite į adresą</p>
				<SegmentedControl options={views} label="Skelbimų rodinys, URL" param="view" defaultValue="all" />
			</div>
		</Card>
	</section>

	<!-- Forms -->
	<section class="flex flex-col gap-3" aria-labelledby="forms">
		<h2 id="forms" class="text-lg font-semibold">Formos</h2>
		<Card>
			<div class="grid gap-5 sm:grid-cols-2">
				<Field label="Vietovė" hint="Miestas, rajonas ar adresas">
					{#snippet children(a)}<TextInput {...a} bind:value={text} placeholder="Pvz. Kretinga" />{/snippet}
				</Field>
				<Field label="Raktažodis" required error="Įveskite bent vieną raktažodį">
					{#snippet children(a)}<TextInput {...a} bind:value={emptyText} placeholder="Pvz. ežeras" />{/snippet}
				</Field>
				<Field label="Didžiausia kaina">
					{#snippet children(a)}<NumberInput {...a} bind:value={price} unit="€" min={0} step={1000} />{/snippet}
				</Field>
				<Field label="Sklypo plotas nuo" hint="Arais; 100 a = 1 ha">
					{#snippet children(a)}<NumberInput {...a} bind:value={plot} unit="a" min={0} placeholder="Bet koks" />{/snippet}
				</Field>
				<Field label="Atstumas nuo namų" error="Per didelis atstumas">
					{#snippet children(a)}<NumberInput {...a} value={900} unit="km" />{/snippet}
				</Field>
				<Field label="Plotas">
					{#snippet children(a)}<NumberInput {...a} value={null} unit="m²" disabled />{/snippet}
				</Field>
				<Field label="Raktažodžiai" hint="Enter, kablelis ar tarpas prideda žodį; Backspace pašalina paskutinį" class="sm:col-span-2">
					{#snippet children(a)}<TagInput {...a} bind:value={tags} minLength={3} />{/snippet}
				</Field>
				<Field label="Tipas">
					{#snippet children(a)}<Select {...a} bind:value={kind} options={kinds} placeholder="Visi tipai" />{/snippet}
				</Field>
				<Field label="Tipas (klaida)" error="Pasirinkite tipą">
					{#snippet children(a)}<Select {...a} value="" options={kinds} placeholder="Pasirinkite" />{/snippet}
				</Field>
			</div>
			<div class="mt-6 flex flex-col gap-4 border-t border-line pt-5">
				<Checkbox bind:checked={agree} label="Rodyti tik aktualius" description="Slėpti skelbimus, kurių šaltinyje nebėra" />
				<Checkbox checked={false} label="Neįjungta" />
				<Checkbox checked disabled label="Išjungta" />
				<Switch bind:checked={showHidden} label="Rodyti paslėptus" />
				<Switch bind:checked={notes} label="Pastabos" description="Rodyti mano pastabas kortelėse" />
				<Switch checked disabled label="Išjungtas jungiklis" />
			</div>
		</Card>
	</section>

	<!-- Feedback -->
	<section class="flex flex-col gap-3" aria-labelledby="feedback">
		<h2 id="feedback" class="text-lg font-semibold">Būsenos ir atsiliepimas</h2>
		<ErrorNotice
			title="Nepavyko užkrauti skelbimų"
			error={new Error('Nepavyko susisiekti su serveriu')}
			onretry={retry}
		/>
		<ErrorNotice title="Nepavyko išsaugoti" message="Kaina turi būti teigiama." />
		<Card class="flex flex-col gap-3">
			<p class="text-xs text-ink-subtle">Skeleton: tos pačios formos kaip turinys, ne apskritimas viduryje</p>
			<div class="flex gap-4">
				<Skeleton variant="block" width="8rem" height="6rem" />
				<div class="flex flex-1 flex-col gap-2">
					<Skeleton width="40%" />
					<Skeleton lines={3} />
				</div>
			</div>
		</Card>
		<div class="flex flex-wrap gap-2">
			<Button onclick={() => toast.show('Informacija')}>Toast</Button>
			<Button onclick={() => toast.success('Išsaugota')}>Toast: pavyko</Button>
			<Button onclick={() => toast.error('Nepavyko paslėpti vietos')}>Toast: klaida</Button>
			<Button onclick={() => toast.show('Vieta paslėpta', { actionLabel: 'Atšaukti', onaction: () => toast.success('Atšaukta') })}>Toast su atšaukimu</Button>
			<Button onclick={() => (attention.count = attention.count ? 0 : 3)}>Antraštės indikatorius</Button>
		</div>
		<p class="max-w-prose text-sm text-ink-muted">
			Toastas su veiksmu laukia, kol ant jo žymeklis ar fokusas, ir nelieka po prisegta apatine juosta
			(čia: „ActionBar“ puslapio apačioje). Alt+Z perkelia fokusą į naujausio toasto veiksmą, Esc jį
			uždaro.
		</p>
		<Card padding="none">
			<EmptyState title="Nieko nerasta" description="Pakeiskite filtrus arba rodykite paslėptus skelbimus.">
				{#snippet actions()}<Button>Išvalyti filtrus</Button>{/snippet}
			</EmptyState>
		</Card>
		<p class="text-xs text-ink-subtle">EmptyState be piktogramos (icon=&#123;null&#125;): kai piktograma nieko nepapildytų</p>
		<Card padding="none">
			<EmptyState
				icon={null}
				title="Eigoje dar nieko nėra"
				description="Čia atsiranda skelbimai, kuriems nustatėte etapą."
			/>
		</Card>
	</section>

	<!-- The live browser's screen. Every state is drawn with `preview`, which never connects. -->
	<section class="flex flex-col gap-3" aria-labelledby="live-screen">
		<h2 id="live-screen" class="text-lg font-semibold">Gyvos naršyklės ekranas (LiveScreen)</h2>
		<p class="max-w-prose text-sm text-ink-muted">
			Tikra naršyklė serveryje: rodoma sumažinta, pelė ir klaviatūra keliauja į ją (nebent
			įjungta „Tik žiūrėti“). Klientas užkraunamas tik pirmą kartą parodžius ekraną; kol
			ekranas rodomas, ryšys atsikuria kas 1,5 s. Būsena „hidden“ nieko nerodo.
		</p>
		<div class="grid gap-6 lg:grid-cols-2">
			{#each liveScreenStates as screenState (screenState)}
				<Card class="flex flex-col gap-2">
					<p class="text-xs text-ink-subtle">{screenState}</p>
					<LiveScreen shown={screenState !== 'hidden'} preview={screenState} bind:viewOnly={liveViewOnly} />
					{#if screenState === 'hidden'}
						<p class="text-sm text-ink-muted">(paslėptas ekranas: nieko nepiešiama, niekas nejungiama)</p>
					{/if}
				</Card>
			{/each}
		</div>
	</section>

	<!-- Overlays -->
	<section class="flex flex-col gap-3" aria-labelledby="overlays">
		<h2 id="overlays" class="text-lg font-semibold">Dialogai</h2>
		<div class="flex flex-wrap gap-2">
			<Button onclick={() => (dialogOpen = true)}>Dialogas (pastaba)</Button>
			<Button onclick={() => (confirmOpen = true)}>Patvirtinimas</Button>
			<Button onclick={() => (dangerOpen = true)}>Patvirtinimas, nepavyksta</Button>
		</div>
		<p class="text-xs text-ink-subtle">Telefone dialogas yra apatinis lapas.</p>
		<div class="flex flex-wrap items-center gap-2">
			<Button onclick={() => (lightboxOpen = true)}>Nuotraukos per visą ekraną</Button>
			<span class="text-xs text-ink-subtle">
				Lightbox: rodyklės, Esc, braukimas, miniatiūros; fono spustelėjimas uždaro.
			</span>
		</div>
	</section>

	<!-- Cards -->
	<section class="flex flex-col gap-3" aria-labelledby="cards">
		<h2 id="cards" class="text-lg font-semibold">Kortelės</h2>
		<div class="grid gap-3 sm:grid-cols-2">
			<Card>
				<div class="flex items-start justify-between gap-3">
					<div>
						<p class="font-medium">Sodyba su 1,5 ha sklypu</p>
						<p class="text-sm text-ink-muted">Kretingos r., Pryšmančių sen.</p>
					</div>
					<Badge tone="new">Naujas</Badge>
				</div>
				<p class="mt-3 text-lg font-semibold tabular-nums">{formatPrice(139000)}</p>
			</Card>
			<Card muted>
				<div class="flex items-start justify-between gap-3">
					<div>
						<p class="font-medium text-ink-muted">Namas Palangoje</p>
						<p class="text-sm text-ink-subtle">Palangos m.</p>
					</div>
					<Badge tone="inactive">Neaktualus</Badge>
				</div>
				<p class="mt-3 text-lg font-semibold tabular-nums text-ink-subtle">{formatPrice(210000)}</p>
			</Card>
		</div>
	</section>

	<!-- Progress controls -->
	<section class="flex flex-col gap-3" aria-labelledby="progress">
		<h2 id="progress" class="text-lg font-semibold">Eigos valdikliai</h2>
		<p class="max-w-prose text-sm text-ink-muted">
			Vietoj API: čia niekas neišsaugoma. Pakeiskite reikšmę, tada paspauskite „Atšaukti“ pranešime.
		</p>
		<div class="grid gap-4 sm:grid-cols-2">
			<Card class="flex flex-col gap-3">
				<h3 class="text-sm font-medium">StageSelect: be etapo</h3>
				<StageSelect listingId={0} stage={demoMark.stage} stageLabel={demoMark.stage_label} save={fakeMark} onsaved={(m) => (demoMark = m)} />
				<h3 class="text-sm font-medium">StageSelect: su etapu</h3>
				<StageSelect listingId={1} stage={demoStage2.stage} stageLabel={demoStage2.stage_label} save={fakeMark} onsaved={(m) => (demoStage2 = m)} />
			</Card>
			<Card>
				<h3 class="mb-3 text-sm font-medium">ViewingFields</h3>
				<ViewingFields
					listingId={0}
					viewingAt={demoMark.viewing_at}
					remindAt={demoMark.remind_at}
					save={fakeMark}
					onsaved={(m) => (demoMark = m)}
				/>
			</Card>
		</div>
	</section>

	<!-- Format -->
	<section class="flex flex-col gap-3" aria-labelledby="format">
		<h2 id="format" class="text-lg font-semibold">Formatavimas (format.ts)</h2>
		<Card>
			<dl class="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-[14rem_1fr]">
				<dt class="text-ink-muted">formatPrice(125000)</dt><dd class="tabular-nums">{formatPrice(125000)}</dd>
				<dt class="text-ink-muted">formatArea(85.5)</dt><dd>{formatArea(85.5)}</dd>
				<dt class="text-ink-muted">formatPlot(12)</dt><dd>{formatPlot(12)}</dd>
				<dt class="text-ink-muted">formatPlot(100)</dt><dd>{formatPlot(100)}</dd>
				<dt class="text-ink-muted">formatPlot(150)</dt><dd>{formatPlot(150)}</dd>
				<dt class="text-ink-muted">formatDistance(850)</dt><dd>{formatDistance(850)}</dd>
				<dt class="text-ink-muted">formatDistance(1200)</dt><dd>{formatDistance(1200)}</dd>
				<dt class="text-ink-muted">formatDistance(12400)</dt><dd>{formatDistance(12400)}</dd>
				<dt class="text-ink-muted">formatRelativeDate (-30 s, -5 min, -3 val., -2 d., -3 sav.)</dt>
				<dd>{[30_000, 5 * MIN, 3 * HOUR, 2 * DAY, 21 * DAY, 90 * DAY].map((ms) => formatRelativeDate(ago(ms), now)).join(' · ')}</dd>
				<dt class="text-ink-muted">formatDate(now)</dt><dd>{formatDate(now)}</dd>
				<dt class="text-ink-muted">plural(n, skelbimas…)</dt>
				<dd>{[1, 2, 10, 11, 21, 32].map((n) => `${n} ${plural(n, 'skelbimas', 'skelbimai', 'skelbimų')}`).join(' · ')}</dd>
				<dt class="text-ink-muted">missing value</dt><dd>“{formatPrice(null)}” “{formatPlot(undefined)}”</dd>
			</dl>
		</Card>
	</section>

	<!-- Compare -->
	<section class="flex flex-col gap-4" aria-labelledby="compare">
		<h2 id="compare" class="text-lg font-semibold">Palyginimas</h2>
		<Card class="flex flex-col gap-4">
			<p class="text-sm text-ink-muted">
				CompareToggle (penki skelbimai, daugiausia keturi pasirenkami) ir CompareTray, kuris atsiranda
				pasirinkus bent vieną. Pavyzdys turi savo pasirinkimą, tikrojo neliečia.
			</p>
			<div class="flex flex-wrap items-center gap-2">
				{#each [101, 102, 103, 104, 105] as id (id)}
					<CompareToggle listingId={id} selection={demoCompare} />
				{/each}
			</div>
			<div>
				<p class="mb-2 text-sm font-medium">CompareTray (prisegta apačioje; čia mažame lange)</p>
				<div class="h-40 overflow-auto rounded-control border border-line">
					<p class="h-56 p-3 text-sm text-ink-subtle">Puslapio turinys, po juo prisegta juosta.</p>
					<CompareTray selection={demoCompare} />
				</div>
			</div>
		</Card>
	</section>

	<!-- Icons -->
	<section class="flex flex-col gap-3" aria-labelledby="icons">
		<h2 id="icons" class="text-lg font-semibold">Ikonos</h2>
		<Card class="flex flex-wrap gap-5">
			{#each iconNames as name}
				<div class="flex w-20 flex-col items-center gap-1.5 text-xs text-ink-muted">
					<Icon {name} size={20} class="text-ink" />
					{name}
				</div>
			{/each}
		</Card>
	</section>
</div>

<!-- Pinned bottom bar: stays while the page scrolls. -->
<ActionBar>
	<span class="text-sm text-ink-muted">ActionBar: prisegta apačioje</span>
	<div class="ml-auto flex gap-2">
		<Button variant="quiet">Atšaukti</Button>
		<Button variant="primary" loading={saving} onclick={fakeSave}>Išsaugoti</Button>
	</div>
</ActionBar>

<Lightbox
	bind:open={lightboxOpen}
	bind:index={lightboxIndex}
	photos={demoPhotos}
	title="Pavyzdinis skelbimas"
/>
<Dialog bind:open={dialogOpen} title="Pastaba skelbimui" description="Matote tik jūs.">
	<Field label="Pastaba">
		{#snippet children(a)}<TextInput {...a} bind:value={text} />{/snippet}
	</Field>
	{#snippet actions()}
		<Button variant="quiet" onclick={() => (dialogOpen = false)}>Atšaukti</Button>
		<Button variant="primary" onclick={() => { dialogOpen = false; toast.success('Pastaba išsaugota'); }}>Išsaugoti</Button>
	{/snippet}
</Dialog>

<ConfirmDialog
	bind:open={confirmOpen}
	title="Paslėpti šią vietą?"
	message="Skelbimai iš čia bus paslėpti. Galėsite grąžinti puslapyje „Nemėgstamos vietos“."
	confirmLabel="Paslėpti"
	onconfirm={async () => {
		await new Promise((r) => setTimeout(r, 600));
		toast.success('Vieta paslėpta');
	}}
/>

<ConfirmDialog
	bind:open={dangerOpen}
	title="Pašalinti filtrą?"
	message="Filtro atkurti nepavyks."
	confirmLabel="Pašalinti"
	tone="danger"
	onconfirm={async () => {
		await new Promise((r) => setTimeout(r, 600));
		throw new Error('Serveris neatsakė');
	}}
/>
