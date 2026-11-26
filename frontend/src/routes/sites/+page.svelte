<script lang="ts">
	/*
	 * /sites, "Svetainės": the owner's site list (sites.yml) with each site's state, and a box to
	 * paste links into. Pasted links become sites waiting for a crawler; /project:add-sites in
	 * Claude Code builds them. One item per site: a site already listed is named, not added.
	 */
	import { onMount } from 'svelte';
	import {
		addSiteLinks,
		addSuggestion,
		discoverSitesNow,
		dismissSuggestion,
		getSites,
		type AddedLinks,
		type SiteList
	} from '$lib/api/sites';
	import { errorMessage } from '$lib/api/http';
	import {
		Badge,
		Button,
		Card,
		ErrorNotice,
		Field,
		PageHeader,
		Skeleton,
		formatRelativeDate,
		toast
	} from '$lib/ui';
	import type { BadgeTone } from '$lib/ui/types';

	let list = $state<SiteList | null>(null);
	let loadError = $state<unknown>(undefined);
	let text = $state('');
	let saving = $state(false);
	let saveError = $state('');
	let result = $state<AddedLinks | null>(null);

	async function load() {
		try {
			list = await getSites();
			loadError = undefined;
		} catch (e) {
			loadError = e;
		}
	}

	async function add() {
		saving = true;
		saveError = '';
		try {
			result = await addSiteLinks(text);
			if (result.added.length > 0 || result.duplicates.length > 0) text = '';
			await load();
		} catch (e) {
			saveError = errorMessage(e);
		} finally {
			saving = false;
		}
	}

	// Site discovery (Brave Search): suggestions to add to the list or dismiss.
	let discovering = $state(false);
	let busyId = $state<number | null>(null);

	async function discover() {
		discovering = true;
		try {
			await discoverSitesNow();
			await load();
		} catch (e) {
			toast.error(errorMessage(e));
		} finally {
			discovering = false;
		}
	}

	async function decide(id: number, action: 'add' | 'dismiss') {
		busyId = id;
		try {
			if (action === 'add') {
				await addSuggestion(id);
				toast.success('Svetainė pridėta į sąrašą');
			} else {
				await dismissSuggestion(id);
			}
			await load();
		} catch (e) {
			toast.error(errorMessage(e));
		} finally {
			busyId = null;
		}
	}

	onMount(load);

	const STATE: Record<string, { label: string; tone: BadgeTone }> = {
		on: { label: 'Tikrinama', tone: 'success' },
		new: { label: 'Laukia skaitytuvo', tone: 'new' },
		off: { label: 'Išjungta', tone: 'inactive' },
		skip: { label: 'Netikrinama', tone: 'neutral' },
		unknown: { label: 'Klaida', tone: 'error' }
	};
	const waiting = $derived(list?.sites.filter((s) => s.state === 'new').length ?? 0);
	const plural = (n: number, one: string, few: string, many: string) =>
		n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && (n % 100 < 10 || n % 100 >= 20) ? few : many;
</script>

<svelte:head>
	<title>Svetainės — NT Paieška</title>
</svelte:head>

<PageHeader
	sticky
	title="Svetainės"
	description="Visos svetainės, kurias programa tikrina, ir tos, kurias norite pridėti. Sąrašas saugomas faile sites.yml."
/>

<div class="page-container flex flex-col gap-8 pb-12 pt-6">
	<Card class="flex flex-col gap-4">
		<Field
			label="Įklijuokite nuorodas"
			hint="Bet koks tekstas: programa ras visas nuorodas jame. Svetainė, kuri jau sąraše, nepridedama antrą kartą."
			error={saveError}
		>
			{#snippet children(a)}
				<textarea
					id={a.id}
					aria-describedby={a['aria-describedby']}
					aria-invalid={a.invalid || undefined}
					bind:value={text}
					rows="5"
					placeholder={'https://www.naujas-nt.lt/namai\nkita-agentura.lt'}
					class="control h-auto min-h-28 resize-y py-2 font-mono text-sm leading-relaxed"
				></textarea>
			{/snippet}
		</Field>
		<div class="flex flex-wrap items-center gap-3">
			<Button loading={saving} disabled={text.trim() === ''} onclick={add}>Pridėti į sąrašą</Button>
			{#if result}
				<p class="text-sm text-ink-muted" role="status">
					{#if result.found === 0}
						Nuorodų nerasta.
					{:else}
						Pridėta {result.added.length}
						{plural(result.added.length, 'svetainė', 'svetainės', 'svetainių')}{#if result.duplicates.length > 0}, {result.duplicates.length} jau buvo sąraše{/if}.
					{/if}
				</p>
			{/if}
		</div>
		{#if result && result.duplicates.length > 0}
			<ul class="flex flex-col gap-1 text-sm text-ink-muted">
				{#each result.duplicates as d (d.url)}
					<li><span class="break-all">{d.url}</span> jau sąraše kaip „{d.existing}“</li>
				{/each}
			</ul>
		{/if}
	</Card>

	{#if list}
		{@const found = list.discovery}
		<Card class="flex flex-col gap-4">
			<h2 class="text-lg font-semibold text-ink">Pasiūlymai iš paieškos</h2>
			{#if !found.enabled}
				<p class="text-sm text-ink-muted">
					Įsijungs, kai į .env pridėsite BRAVE_SEARCH_API_KEY ir paleisite pnpm restart.
					<a
						href="https://brave.com/search/api/"
						target="_blank"
						rel="noopener noreferrer"
						class="underline hover:text-ink">Gauti raktą</a
					>
				</p>
			{:else}
				<div class="flex flex-wrap items-center gap-x-4 gap-y-2">
					<p class="min-w-0 flex-1 text-sm text-ink-muted" data-testid="discovery-last-run">
						{#if found.last_run}
							{@const run = found.last_run}
							Paskutinė paieška: {formatRelativeDate(run.started_at)}, rasta {run.new_sites}
							{plural(run.new_sites, 'nauja svetainė', 'naujos svetainės', 'naujų svetainių')}.
							{#if run.error}<span class="text-status-error">{run.error}.</span>{/if}
						{:else}
							Paieška dar nebuvo paleista. Automatiškai ji vyksta kartą per savaitę.
						{/if}
					</p>
					<Button variant="quiet" size="sm" loading={discovering} onclick={discover}>
						Ieškoti dabar
					</Button>
				</div>
				<div>
					<p class="text-sm font-medium">Paieškos frazės</p>
					{#if found.searches.length > 0}
						<ul class="mt-1 list-disc pl-5 text-sm text-ink-muted">
							{#each found.searches as phrase (phrase)}<li>{phrase}</li>{/each}
						</ul>
					{/if}
					<p class="mt-1 text-sm text-ink-subtle">Paieškos frazės keičiamos faile sites.yml</p>
				</div>
				{#if found.suggestions.length === 0}
					<p class="text-sm text-ink-muted">Naujų svetainių nerasta.</p>
				{:else}
					<ul class="divide-y divide-line rounded-card border border-line" data-testid="suggestions">
						{#each found.suggestions as s (s.id)}
							<li class="flex flex-wrap items-start gap-x-4 gap-y-3 px-4 py-3">
								<div class="min-w-0 flex-1">
									<p class="font-medium">{s.title || s.host}</p>
									<p class="break-all text-sm text-ink-muted">{s.host}</p>
									{#if s.description}
										<p class="mt-1 line-clamp-2 text-sm text-ink-subtle">{s.description}</p>
									{/if}
									{#if s.examples.length > 0}
										<ul class="mt-2 flex flex-col gap-1 text-sm">
											{#each s.examples as ex (ex.url)}
												<li>
													<a
														href={ex.url}
														target="_blank"
														rel="noopener noreferrer"
														class="break-all text-ink-muted underline hover:text-ink"
														>{ex.title || ex.url}</a
													>
												</li>
											{/each}
										</ul>
									{/if}
								</div>
								<div class="flex shrink-0 flex-wrap items-center gap-2">
									<Button
										size="sm"
										loading={busyId === s.id}
										disabled={busyId !== null && busyId !== s.id}
										onclick={() => decide(s.id, 'add')}>Pridėti į sąrašą</Button
									>
									<Button
										variant="quiet"
										size="sm"
										disabled={busyId !== null}
										onclick={() => decide(s.id, 'dismiss')}>Nedomina</Button
									>
								</div>
							</li>
						{/each}
					</ul>
				{/if}
			{/if}
		</Card>
	{/if}

	{#if waiting > 0}
		<p class="text-sm">
			{waiting}
			{plural(waiting, 'svetainė laukia', 'svetainės laukia', 'svetainių laukia')} skaitytuvo. Claude Code
			parašykite <code class="rounded bg-gray-100 px-1">/project:add-sites</code>: jis patikrins
			svetainės taisykles ir sukurs skaitytuvą arba pažymės, kodėl jos tikrinti negalima.
		</p>
	{/if}

	{#if loadError !== undefined && !list}
		<ErrorNotice title="Nepavyko užkrauti sąrašo" error={loadError} onretry={load} />
	{:else if !list}
		<Skeleton class="h-64" />
	{:else}
		{#if list.errors.length > 0}
			<Card padding="md" class="border-status-drop-line">
				<p class="font-medium">sites.yml ir skaitytuvų sąrašas nesutampa:</p>
				<ul class="mt-2 list-disc pl-5 text-sm">
					{#each list.errors as error (error)}<li>{error}</li>{/each}
				</ul>
			</Card>
		{/if}
		<Card padding="none">
			<ul class="divide-y divide-line">
				{#each list.sites as site (site.url)}
					<li class="flex flex-wrap items-start gap-x-4 gap-y-1 px-4 py-3">
						<div class="min-w-0 flex-1">
							<p class="font-medium">{site.name}</p>
							<a
								href={site.url}
								target="_blank"
								rel="noopener noreferrer"
								class="break-all text-sm text-ink-muted hover:underline">{site.url}</a
							>
							{#if site.note}<p class="mt-1 text-sm text-ink-subtle">{site.note}</p>{/if}
						</div>
						<Badge tone={STATE[site.state]?.tone ?? 'neutral'}>
							{STATE[site.state]?.label ?? site.state}
						</Badge>
					</li>
				{/each}
			</ul>
		</Card>
	{/if}
</div>
