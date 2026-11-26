<script lang="ts" module>
	/** What the screen is doing. `hidden`: not shown, no connection. */
	export type LiveScreenState = 'hidden' | 'connecting' | 'connected' | 'reconnecting' | 'unavailable';
</script>

<script lang="ts">
	/*
	 * The live browser's screen (docs/BROWSER_SESSIONS.md): a real Chromium on the server's
	 * virtual screen, drawn here scaled to fit, with the owner's mouse and keyboard sent back
	 * unless "Tik žiūrėti" is on. The remote-screen client (@novnc/novnc, core only) is loaded
	 * the first time the screen is shown. While shown it reconnects by itself every 1.5 s. The
	 * socket is the app's own `/live-browser/socket` (the dev server checks Origin and Host).
	 */
	import { untrack } from 'svelte';
	import type RFB from '@novnc/novnc';
	import Button from './Button.svelte';
	import Switch from './Switch.svelte';
	import { cx } from './cx';

	interface Props {
		/** Show the screen and keep it connected. False: nothing is drawn, nothing connects. */
		shown: boolean;
		/** False: the live browser does not run; a notice is shown instead, nothing connects. */
		available?: boolean;
		/** Watch only: no clicks or keys reach the browser. Off by default. Bindable. */
		viewOnly?: boolean;
		/** The screen's websocket path on this app's own origin. */
		socketPath?: string;
		/** Draw this state without connecting (for the /ui page only). */
		preview?: LiveScreenState;
		/** The region's name for screen readers. */
		label?: string;
		class?: string;
	}

	let {
		shown,
		available = true,
		viewOnly = $bindable(false),
		socketPath = '/live-browser/socket',
		preview,
		label = 'Naršyklės ekranas',
		class: className = ''
	}: Props = $props();

	const RETRY_MS = 1500;
	const SCREEN_BG = '#151a24'; // the `ink` token: the screen's letterbox

	let frame = $state<HTMLDivElement>();
	let screen = $state<HTMLDivElement>();
	let connection = $state<LiveScreenState>('connecting');
	let full = $state(false);
	let client: RFB | undefined; // not reactive: the effects below own it

	const live = $derived(preview === undefined && shown && available);
	const view = $derived<LiveScreenState>(
		preview ?? (!shown ? 'hidden' : !available ? 'unavailable' : connection)
	);

	const STATUS: Record<Exclude<LiveScreenState, 'hidden'>, { text: string; dot: string }> = {
		connecting: { text: 'Jungiamasi prie naršyklės…', dot: 'bg-ink-subtle' },
		connected: { text: 'Prisijungta', dot: 'bg-status-success' },
		reconnecting: { text: 'Ryšys nutrūko, jungiamasi iš naujo…', dot: 'bg-status-warning' },
		unavailable: { text: 'Gyva naršyklė neprieinama', dot: 'bg-status-error' }
	};

	function socketUrl(path: string): string {
		const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
		return `${scheme}://${window.location.host}${path}`;
	}

	$effect(() => {
		if (!live || !screen) return;
		const target = screen;
		const url = socketUrl(socketPath);
		let stopped = false;
		let retry: ReturnType<typeof setTimeout> | undefined;
		connection = 'connecting';

		function again() {
			if (stopped) return;
			connection = 'reconnecting';
			retry = setTimeout(connect, RETRY_MS);
		}

		async function connect() {
			try {
				const { default: Client } = await import('@novnc/novnc');
				if (stopped) return;
				const rfb = new Client(target, url);
				rfb.scaleViewport = true;
				rfb.resizeSession = false;
				rfb.focusOnClick = true;
				rfb.background = SCREEN_BG;
				rfb.viewOnly = untrack(() => viewOnly);
				rfb.addEventListener('connect', () => {
					if (!stopped) connection = 'connected';
				});
				rfb.addEventListener('disconnect', () => {
					if (client === rfb) client = undefined;
					again();
				});
				client = rfb;
			} catch {
				again();
			}
		}

		connect();
		return () => {
			stopped = true;
			clearTimeout(retry);
			client?.disconnect();
			client = undefined;
		};
	});

	// Switching "Tik žiūrėti" applies at once, without a reconnect.
	$effect(() => {
		const watchOnly = viewOnly;
		if (client) client.viewOnly = watchOnly;
	});

	$effect(() => {
		const onChange = () => (full = document.fullscreenElement === frame && frame !== undefined);
		document.addEventListener('fullscreenchange', onChange);
		return () => document.removeEventListener('fullscreenchange', onChange);
	});

	function enlarge() {
		frame?.requestFullscreen().catch(() => {
			/* the browser refused (no user gesture, or not allowed): stay as it is */
		});
	}
</script>

{#if view !== 'hidden'}
	<section aria-label={label} class={cx('flex flex-col gap-3', className)}>
		<div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
			<p class="flex items-center gap-2 text-sm text-ink-muted" role="status">
				<span class={cx('h-2 w-2 shrink-0 rounded-full', STATUS[view].dot)} aria-hidden="true"></span>
				{STATUS[view].text}{#if view === 'connected'}{viewOnly
						? ': tik žiūrite'
						: ': galite spausti ir rašyti'}{/if}
			</p>
			{#if view !== 'unavailable'}
				<div class="flex flex-wrap items-center gap-4">
					<Switch bind:checked={viewOnly} label="Tik žiūrėti" />
					<Button size="sm" onclick={enlarge}>Visas ekranas</Button>
				</div>
			{/if}
		</div>

		{#if view === 'unavailable'}
			<div
				class="flex aspect-[1366/900] w-full items-center justify-center rounded-control border border-line bg-canvas p-4 text-center text-sm text-ink-muted"
			>
				Ekrano nėra: gyva naršyklė nepaleista.
			</div>
		{:else}
			<div bind:this={frame} class={cx('relative', full && 'bg-ink')}>
				<div
					bind:this={screen}
					class={cx(
						'w-full overflow-hidden bg-ink',
						full ? 'h-screen' : 'aspect-[1366/900] rounded-control'
					)}
				></div>
				{#if view !== 'connected'}
					<div
						class="pointer-events-none absolute inset-0 flex items-center justify-center text-sm text-surface"
					>
						{STATUS[view].text}
					</div>
				{/if}
			</div>
		{/if}
	</section>
{/if}
