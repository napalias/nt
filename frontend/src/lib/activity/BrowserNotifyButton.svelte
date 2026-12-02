<script lang="ts">
	/*
	 * Switches on the browser's desktop notifications for new needs-attention items
	 * (lib/attentionNotify). The browser asks only after a click, so this is that click. Once
	 * allowed, a short note says so; when the browser blocks them, where to change it. Nothing on
	 * a page that cannot show them (a phone on the home Wi-Fi, an older browser).
	 */
	import { Button, toast } from '$lib/ui';
	import { browserNotify, enableBrowserNotifications } from '$lib/attentionNotify.svelte';

	let asking = $state(false);

	async function enable() {
		asking = true;
		try {
			const result = await enableBrowserNotifications();
			if (result === 'granted') toast.success('Naršyklė praneš, kai reikės jūsų');
			else if (result === 'denied') toast.error('Naršyklė pranešimus užblokavo');
		} finally {
			asking = false;
		}
	}
</script>

{#if browserNotify.permission === 'default'}
	<Button variant="quiet" size="sm" icon="alert-circle" loading={asking} onclick={enable}>
		Pranešti naršyklėje
	</Button>
{:else if browserNotify.permission === 'granted'}
	<span class="text-xs text-ink-subtle" data-testid="notify-on">Naršyklė praneša apie naujus</span>
{:else if browserNotify.permission === 'denied'}
	<span class="text-xs text-ink-subtle" title="Leiskite pranešimus šiai svetainei naršyklės nustatymuose">
		Pranešimai užblokuoti naršyklėje
	</span>
{/if}
