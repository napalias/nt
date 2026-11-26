<script lang="ts">
	/*
	 * "Gyva naršyklė": what the live browser does now, its screen, and the one main action
	 * (open a source's profile there, or close the one that is open).
	 */
	import {
		closeLiveBrowser,
		openLiveBrowser,
		type LiveBrowser,
		type LiveBrowserSession,
		type SourceOption
	} from '$lib/api/activity';
	import { errorMessage } from '$lib/api/http';
	import { Badge, Button, Card, Field, LiveScreen, Select, TextInput, toast } from '$lib/ui';
	import { formatDateTime } from '$lib/scans/time';
	import { siteOf, stateLine, waitingLine } from './labels';

	interface Props {
		live: LiveBrowser;
		sources: SourceOption[];
		sessions: LiveBrowserSession[];
		now: Date;
		/** Show the screen (the page decides: by itself while something happens on it). */
		screenShown: boolean;
		/** The owner showed or hid the screen, or opened a browser (shown). */
		onscreen: (shown: boolean) => void;
		/** Called after an open or close: reload the page's data. */
		onchanged: () => void;
	}

	let { live, sources, sessions, now, screenShown, onscreen, onchanged }: Props = $props();

	let source = $state('');
	let url = $state('');
	let opening = $state(false);
	let closing = $state(false);
	let viewOnly = $state(false);

	const sourceOptions = $derived(sources.map((s) => ({ value: s.spider, label: s.label })));
	const chosen = $derived(sources.find((s) => s.spider === source));
	const busy = $derived(live.session_id !== null);
	const waiting = $derived(waitingLine(live));

	async function open(event: SubmitEvent) {
		event.preventDefault();
		if (!source) return;
		opening = true;
		try {
			const session = await openLiveBrowser({ source, url: url.trim() || null });
			toast.success(`Atidaroma: ${session.label}`);
			url = '';
			onscreen(true);
			onchanged();
		} catch (e) {
			toast.error(`Nepavyko atidaryti: ${errorMessage(e)}`);
			onchanged();
		} finally {
			opening = false;
		}
	}

	async function close() {
		closing = true;
		try {
			await closeLiveBrowser();
			toast.success('Naršyklė uždaroma');
		} catch (e) {
			toast.error(`Nepavyko uždaryti: ${errorMessage(e)}`);
		} finally {
			closing = false;
			onchanged();
		}
	}

	const SESSION_TONE: Record<string, 'new' | 'success' | 'neutral' | 'error'> = {
		queued: 'new',
		open: 'success',
		closed: 'neutral',
		failed: 'error'
	};
</script>

<section aria-labelledby="live-title">
	<Card class="flex flex-col gap-4">
		<div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
			<div class="min-w-0">
				<h2 id="live-title" class="text-lg font-semibold text-ink">Gyva naršyklė</h2>
				<p class="mt-1 text-base text-ink" data-testid="live-state">{stateLine(live, now)}</p>
				{#if waiting}
					<p class="mt-1 text-sm text-ink-muted">{waiting}</p>
				{/if}
				{#if live.state === 'offline'}
					<p class="mt-1 max-w-prose text-sm text-ink-muted">
						Naršyklė veikia atskirame konteineryje (live_browser). Kol jo nėra, naršyklės
						šaltiniai nenuskaitomi.
					</p>
				{/if}
			</div>
			{#if live.available}
				<Button variant="quiet" size="sm" onclick={() => onscreen(!screenShown)}>
					{screenShown ? 'Slėpti ekraną' : 'Rodyti ekraną'}
				</Button>
			{/if}
		</div>

		<LiveScreen shown={live.available && screenShown} available={live.available} bind:viewOnly />

		{#if busy}
			<div class="flex flex-wrap items-center gap-3">
				<Button variant="primary" loading={closing} onclick={close}>Uždaryti</Button>
				<p class="text-sm text-ink-muted">
					{#if live.purpose === 'block'}
						Išsprendę patikrą uždarykite: šaltinis bus nuskaitytas iš naujo.
					{:else}
						Uždarius profilis išsaugomas, kitas nuskaitymas jį naudos.
					{/if}
				</p>
			</div>
		{:else}
			<form class="flex flex-col gap-2" onsubmit={open}>
				<div class="flex flex-col gap-3 sm:flex-row sm:items-end">
					<Field label="Šaltinis" class="sm:w-56">
						{#snippet children(a)}
							<Select
								{...a}
								options={sourceOptions}
								placeholder="Pasirinkite šaltinį"
								bind:value={source}
							/>
						{/snippet}
					</Field>
					<Field label="Adresas (nebūtina)" class="min-w-0 flex-1">
						{#snippet children(a)}
							<TextInput {...a} type="url" inputmode="url" placeholder="https://…" bind:value={url} />
						{/snippet}
					</Field>
					<Button type="submit" variant="primary" loading={opening} disabled={!live.available || !source}>
						Atidaryti naršyklę
					</Button>
				</div>
				<p class="text-xs text-ink-subtle">
					{#if chosen}
						Be adreso atsidarys {siteOf(chosen.start_url)} pradinis puslapis. Galima tik šio
						šaltinio svetainė.
					{:else}
						Atsidarys šaltinio naršyklės profilis: ten galite prisijungti ar išspręsti patikrą.
					{/if}
				</p>
			</form>
		{/if}

		{#if sessions.length > 0}
			<details class="text-sm">
				<summary class="cursor-pointer text-ink-muted hover:text-ink">Ankstesni atidarymai</summary>
				<ul class="mt-2 divide-y divide-line">
					{#each sessions as session (session.id)}
						<li class="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
							<span class="font-medium text-ink">{session.label}</span>
							<Badge tone={SESSION_TONE[session.status] ?? 'neutral'}>{session.status_label}</Badge>
							<span class="text-ink-muted">{session.purpose_label}</span>
							<span class="text-ink-muted tabular-nums">{formatDateTime(session.requested_at)}</span>
							{#if session.note}
								<span class="text-ink-subtle">{session.note}</span>
							{/if}
						</li>
					{/each}
				</ul>
			</details>
		{/if}
	</Card>
</section>
