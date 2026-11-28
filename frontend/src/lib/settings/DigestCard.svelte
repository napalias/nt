<script lang="ts">
	import { onMount } from 'svelte';
	import {
		getDigestStatus,
		previewDigest,
		sendDigestNow,
		type DigestSendResult,
		type DigestStatus
	} from '$lib/api/digest';
	import { errorMessage } from '$lib/api/http';
	import { Button, Dialog, ErrorNotice, Skeleton, formatDate, plural, toast } from '$lib/ui';

	/** The channel names the API uses, as the owner reads them. */
	const CHANNELS: Record<string, string> = { email: 'El. paštas', telegram: 'Telegram' };
	const channelName = (name: string) => CHANNELS[name] ?? name;

	let status = $state<DigestStatus | null>(null);
	let loading = $state(true);
	let loadError = $state<unknown>(undefined);

	async function load() {
		loading = true;
		loadError = undefined;
		try {
			status = await getDigestStatus();
		} catch (e) {
			loadError = e;
		} finally {
			loading = false;
		}
	}

	onMount(load);

	const configured = $derived(status?.channels ?? []);
	const lastSent = $derived(status?.recent.find((log) => log.status === 'sent'));
	const lastFailed = $derived(status?.recent[0]?.status === 'failed' ? status.recent[0] : undefined);
	const hour = $derived(status ? `${String(status.digest_hour).padStart(2, '0')}:00` : '');

	// --- Preview (a dry run: nothing is sent or recorded) ---

	let previewOpen = $state(false);
	let previewing = $state(false);
	let preview = $state<DigestSendResult | null>(null);

	async function openPreview() {
		previewing = true;
		try {
			preview = await previewDigest();
			previewOpen = true;
		} catch (e) {
			toast.error(`Nepavyko paruošti peržiūros: ${errorMessage(e)}`);
		} finally {
			previewing = false;
		}
	}

	// --- Send now ---

	let sending = $state(false);
	let sendResult = $state<{ ok: boolean; lines: string[] } | null>(null);

	const CHANNEL_STATUS: Record<string, string> = {
		sent: 'išsiųsta',
		empty: 'nebuvo ką siųsti',
		failed: 'nepavyko',
		skipped_today: 'šiandien jau siųsta'
	};

	/** What a send answered, in words: never "sent" unless the server said so. */
	function describe(result: DigestSendResult): { ok: boolean; lines: string[] } {
		switch (result.status) {
			case 'no_channels':
				return { ok: false, lines: ['Nieko neišsiųsta: nėra nustatytų kanalų.'] };
			case 'busy':
				return { ok: false, lines: ['Nieko neišsiųsta: suvestinė jau ruošiama kitos užduoties. Bandykite po minutės.'] };
			case 'skipped':
				return { ok: true, lines: ['Nieko neišsiųsta: šiandienos suvestinė jau išsiųsta.'] };
		}
		const lines = Object.entries(result.channels).map(([name, c]) => {
			const counts = `naujų ${c.new}, kainų kritimų ${c.price_drops}`;
			const text = `${channelName(name)}: ${CHANNEL_STATUS[c.status] ?? c.status}`;
			if (c.status === 'failed') return `${text}${c.error ? ` (${c.error})` : ''}`;
			if (c.status === 'sent') return `${text} (${counts})`;
			return text;
		});
		return { ok: result.status === 'sent' || result.status === 'empty', lines };
	}

	async function sendNow() {
		sending = true;
		sendResult = null;
		try {
			sendResult = describe(await sendDigestNow());
			await load();
		} catch (e) {
			sendResult = { ok: false, lines: [`Nepavyko išsiųsti: ${errorMessage(e)}`] };
		} finally {
			sending = false;
		}
	}
</script>

<section aria-labelledby="digest-title" class="flex max-w-2xl flex-col gap-3">
	<h2 id="digest-title" class="text-lg font-semibold text-ink">Dienos suvestinė</h2>
	<p class="max-w-prose text-sm text-ink-muted">
		Kartą per dieną atsiunčia naujus skelbimus ir kainų kritimus. Tas pats skelbimas į tą patį kanalą siunčiamas tik
		kartą.
	</p>
	<p class="max-w-prose text-xs text-ink-subtle">„Peržiūrėti“ ir „Siųsti dabar“ veikia iš karto.</p>

	{#if loadError}
		<ErrorNotice title="Nepavyko užkrauti suvestinės būsenos" error={loadError} onretry={load} />
	{:else if loading && !status}
		<div class="flex flex-col gap-2" aria-busy="true">
			<Skeleton width="45%" />
			<Skeleton width="60%" />
			<Skeleton width="35%" />
		</div>
	{:else if status}
		<dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-1.5 text-sm">
			<dt class="text-ink-subtle">Kanalai</dt>
			<dd class="text-ink">{configured.length ? configured.map(channelName).join(', ') : 'Nenustatyti'}</dd>
			<dt class="text-ink-subtle">Siunčiama</dt>
			<dd class="text-ink tabular-nums">kasdien apie {hour}</dd>
			<dt class="text-ink-subtle">Paskutinė</dt>
			<dd class="text-ink tabular-nums">
				{#if lastSent}
					{formatDate(lastSent.created_at)}
					{new Date(lastSent.created_at).toLocaleTimeString('lt-LT', { hour: '2-digit', minute: '2-digit' })},
					{lastSent.listing_count}
					{plural(lastSent.listing_count, 'skelbimas', 'skelbimai', 'skelbimų')} ({channelName(lastSent.channel)})
				{:else}
					Dar nesiųsta
				{/if}
			</dd>
		</dl>

		{#if lastFailed}
			<p class="text-sm text-status-error" role="status">
				Paskutinis bandymas ({channelName(lastFailed.channel)}) nepavyko{lastFailed.error ? `: ${lastFailed.error}` : ''}.
			</p>
		{/if}

		{#if configured.length === 0}
			<p class="max-w-prose text-sm text-ink-muted">
				Nėra nustatyto kanalo. Faile <code class="rounded bg-gray-100 px-1 text-ink">.env</code> užpildykite
				<code class="rounded bg-gray-100 px-1 text-ink">NOTIFY_EMAIL</code> (el. paštui) arba
				<code class="rounded bg-gray-100 px-1 text-ink">TELEGRAM_BOT_TOKEN</code> ir
				<code class="rounded bg-gray-100 px-1 text-ink">TELEGRAM_CHAT_ID</code> (Telegram) ir paleiskite programą iš
				naujo. Jei naudojate
				<code class="rounded bg-gray-100 px-1 text-ink">DIGEST_CHANNELS</code>, jame turi būti ir to kanalo pavadinimas.
			</p>
		{/if}

		<div class="-ml-4 flex flex-wrap gap-2">
			<Button variant="quiet" loading={previewing} onclick={openPreview}>Peržiūrėti</Button>
			<Button variant="quiet" loading={sending} onclick={sendNow}>Siųsti dabar</Button>
		</div>

		{#if sendResult}
			<div role="status" class="text-sm {sendResult.ok ? 'text-ink' : 'text-status-error'}">
				{#each sendResult.lines as line (line)}<p>{line}</p>{/each}
			</div>
		{/if}
	{/if}
</section>

<Dialog
	bind:open={previewOpen}
	title="Suvestinės peržiūra"
	description={configured.length
		? 'Taip atrodytų suvestinė dabar. Niekas nesiunčiama ir nieko nepažymima kaip išsiųsta.'
		: 'Kanalų nėra, todėl rodoma kaip el. laiškas. Niekas nesiunčiama.'}
	size="lg"
>
	{#if preview}
		<pre class="max-h-[55vh] overflow-auto whitespace-pre-wrap break-words text-sm text-ink">{preview.preview || 'Nėra ką siųsti.'}</pre>
	{/if}
	{#snippet actions()}
		<Button onclick={() => (previewOpen = false)}>Uždaryti</Button>
	{/snippet}
</Dialog>
