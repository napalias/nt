<script lang="ts">
	/**
	 * "Telefonas ir kiti įrenginiai" on /settings: let phones and other devices of the home
	 * Wi-Fi read and mark ads through the LAN gateway, show them the join link and its QR code,
	 * and sign them all out with a new key. What a device may do is decided by the backend
	 * (backend/apps/personal/lan.py), not here.
	 */
	import { onMount } from 'svelte';
	import { errorMessage } from '$lib/api/http';
	import { getLanShare, newLanKey, setLanShare, type LanShare } from '$lib/api/lan';
	import { Button, ConfirmDialog, ErrorNotice, Skeleton, Switch, toast } from '$lib/ui';

	let share = $state<LanShare | null>(null);
	let loadError = $state<unknown>(undefined);
	let switching = $state(false);
	let confirmOpen = $state(false);

	async function load() {
		loadError = undefined;
		try {
			share = await getLanShare();
		} catch (e) {
			loadError = e;
		}
	}

	onMount(load);

	async function toggle(enabled: boolean) {
		if (!share) return;
		switching = true;
		try {
			share = await setLanShare(enabled);
			toast.success(
				enabled
					? 'Bendrinimas įjungtas: nuskenuokite QR kodą telefonu'
					: 'Bendrinimas išjungtas: įrenginiai nebeprisijungs'
			);
		} catch (e) {
			toast.error(`Nepavyko pakeisti: ${errorMessage(e)}`);
			await load();
		} finally {
			switching = false;
		}
	}

	async function rotate() {
		share = await newLanKey();
		toast.success('Naujas raktas sukurtas: visi įrenginiai atjungti');
	}

	async function copy(text: string) {
		try {
			await navigator.clipboard.writeText(text);
			toast.success('Nuoroda nukopijuota');
		} catch {
			toast.error('Nepavyko nukopijuoti. Pažymėkite nuorodą ir nukopijuokite rankiniu būdu.');
		}
	}
</script>

<section aria-labelledby="lan-title" class="flex max-w-2xl flex-col gap-3">
	<h2 id="lan-title" class="text-lg font-semibold text-ink">Telefonas ir kiti įrenginiai</h2>
	<p class="max-w-prose text-sm text-ink-muted">
		Telefonu ar planšete tame pačiame namų Wi-Fi tinkle galima žiūrėti skelbimus, žemėlapį,
		palyginimą, peržiūrą ir eigą bei žymėti skelbimus. Nustatymai, filtrai, raktažodžiai,
		nuskaitymai ir dublikatai lieka tik šiame Mac kompiuteryje.
	</p>
	<p class="max-w-prose text-xs text-ink-subtle">Šie nustatymai įsigalioja iš karto.</p>

	{#if loadError}
		<ErrorNotice title="Nepavyko užkrauti bendrinimo būsenos" error={loadError} onretry={load} />
	{:else if !share}
		<div class="flex flex-col gap-2" aria-busy="true">
			<Skeleton width="50%" />
			<Skeleton width="70%" />
		</div>
	{:else}
		<Switch
			checked={share.enabled}
			label="Leisti namų Wi-Fi įrenginiams"
			description={share.enabled ? 'Įjungta' : 'Išjungta: iš tinklo niekas neprisijungia'}
			disabled={switching}
			onchange={toggle}
		/>

		{#if share.enabled}
			<p class="text-sm font-medium text-ink">
				Kiekvienas, kas yra namų Wi-Fi tinkle ir gauna šią nuorodą, gali matyti ir žymėti skelbimus.
			</p>

			{#if share.join_url}
				<div class="flex flex-col gap-4 sm:flex-row sm:items-start">
					{#if share.qr_svg}
						<img
							src={share.qr_svg}
							alt="QR kodas prisijungti telefonu"
							class="size-44 shrink-0 rounded-card border border-line bg-white p-1"
						/>
					{/if}
					<div class="flex min-w-0 flex-col gap-2 text-sm">
						<p class="text-ink-muted">Nuskenuokite QR kodą telefono kamera arba atidarykite nuorodą:</p>
						<code class="break-all rounded-control bg-gray-100 px-2 py-1 text-ink">{share.join_url}</code>
						<div>
							<Button size="sm" onclick={() => share?.join_url && copy(share.join_url)}>Kopijuoti nuorodą</Button>
						</div>
						{#if share.qr_unavailable === 'no_library'}
							<p class="text-ink-muted">
								QR kodo nėra: serverio atvaizdas senas. Perstatykite jį komanda
								<code>pnpm start --build</code>. Nuoroda veikia ir be QR kodo.
							</p>
						{/if}
					</div>
				</div>
			{:else}
				<div class="flex flex-col gap-2 text-sm">
					<p class="text-ink">
						Mac kompiuterio adresas namų tinkle nežinomas, todėl QR kodo nėra. Paleiskite
						<code>pnpm restart</code> (paleidimas adresą nuskaito pats) arba raskite jį: Sistemos
						nustatymai → Wi-Fi → Išsamiau → IP adresas. Tada telefone atidarykite
						<code>http://&lt;adresas&gt;:{share.port}</code> ir šią nuorodos dalį:
					</p>
					<code class="break-all rounded-control bg-gray-100 px-2 py-1 text-ink">{share.join_path}</code>
				</div>
			{/if}

			<p class="max-w-prose text-xs text-ink-subtle">
				Mac adresas tinkle gali pasikeisti (pvz., po maršrutizatoriaus perkrovimo). Tada pasikeičia ir
				nuoroda: paleiskite <code>pnpm restart</code> ir nuskenuokite iš naujo. Pirmą kartą macOS gali
				paklausti, ar leisti Docker priimti prisijungimus: leiskite.
			</p>

			<div class="flex flex-wrap items-center gap-3 border-t border-line pt-3">
				<Button onclick={() => (confirmOpen = true)}>Naujas raktas</Button>
				<p class="min-w-0 flex-1 text-xs text-ink-subtle">
					Atjungia visus prijungtus įrenginius. Jiems reikės nuskenuoti naują QR kodą.
				</p>
			</div>
		{/if}
	{/if}
</section>

<ConfirmDialog
	bind:open={confirmOpen}
	title="Sukurti naują raktą?"
	message="Visi prijungti telefonai ir kiti įrenginiai bus atjungti. Kad vėl prisijungtų, jiems reikės nuskenuoti naują QR kodą."
	confirmLabel="Sukurti naują raktą"
	onconfirm={rotate}
/>
