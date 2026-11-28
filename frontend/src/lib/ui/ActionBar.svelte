<script lang="ts">
	import type { Snippet } from 'svelte';
	import { bottomBars } from './bars.svelte';
	import { cx } from './cx';

	interface Props {
		/** Where it pins: bottom (default; save bars, bulk actions) or top (toolbar under the app header, e.g. filters). */
		position?: 'bottom' | 'top';
		children?: Snippet;
		class?: string;
	}

	let { position = 'bottom', children, class: className = '' }: Props = $props();

	let bar = $state<HTMLElement>();
	// A bottom bar tells the toasts how high it is, so they stack above it.
	$effect(() => {
		if (position === 'bottom' && bar) return bottomBars.track(bar);
	});
</script>

<!-- The pinned strip of a page: stays on screen while the content scrolls under it. -->
<div
	bind:this={bar}
	class={cx(
		'sticky z-20 border-line bg-surface',
		position === 'bottom' ? 'bottom-0 border-t pb-[env(safe-area-inset-bottom)]' : 'top-header border-b',
		className
	)}
>
	<div class="page-container flex flex-wrap items-center gap-x-3 gap-y-2 py-3">
		{@render children?.()}
	</div>
</div>
