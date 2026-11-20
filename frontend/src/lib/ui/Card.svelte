<script lang="ts">
	import type { Snippet } from 'svelte';
	import { cx } from './cx';

	interface Props {
		/** HTML element, so a list of cards can be `<li>` or `<article>`. */
		as?: 'div' | 'section' | 'article' | 'li';
		/** Inner padding: md 16px (20px from sm), none for cards that bring their own layout (photo + body). */
		padding?: 'md' | 'none';
		/** Quiet look for a de-emphasised card (inactive ad, hidden ad): flat fill, no white. */
		muted?: boolean;
		children?: Snippet;
		class?: string;
	}

	let { as = 'div', padding = 'md', muted = false, children, class: className = '' }: Props = $props();
</script>

<svelte:element
	this={as}
	class={cx(
		'rounded-card border border-line',
		muted ? 'bg-gray-50' : 'bg-surface',
		padding === 'md' && 'p-4 sm:p-5',
		className
	)}
>
	{@render children?.()}
</svelte:element>
