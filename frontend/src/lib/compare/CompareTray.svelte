<script lang="ts">
	import { ActionBar, Button, plural } from '$lib/ui';
	import { compare, CompareSelection } from './store.svelte';

	interface Props {
		/** A separate selection (the /ui demo). Leave out for the shared one. */
		selection?: CompareSelection;
	}

	let { selection = compare }: Props = $props();
</script>

<!-- Appears only when something is chosen. Sticky at the bottom of the page flow: put it LAST in
     the page, so it covers page content and never another pinned bar (z-20, below the app header). -->
{#if selection.count > 0}
	<ActionBar>
		<p class="min-w-0 flex-1 text-sm text-ink" aria-live="polite">
			Palyginimui: {selection.count}
			{plural(selection.count, 'skelbimas', 'skelbimai', 'skelbimų')}{#if !selection.canCompare}<span class="text-ink-muted">. Reikia bent dviejų.</span>{/if}
		</p>
		<Button variant="quiet" onclick={() => selection.clear()}>Išvalyti</Button>
		<Button variant="secondary" href={selection.href} disabled={!selection.canCompare}>Palyginti</Button>
	</ActionBar>
{/if}
