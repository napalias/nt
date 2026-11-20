<script lang="ts">
	import type { Snippet } from 'svelte';
	import Icon, { type IconName } from './Icon.svelte';
	import { cx } from './cx';
	import type { BadgeTone } from './types';

	interface Props {
		tone?: BadgeTone;
		/** Optional leading icon; skip it unless it adds meaning (star for favourite, eye-off for hidden). */
		icon?: IconName;
		children?: Snippet;
		class?: string;
	}

	let { tone = 'neutral', icon, children, class: className = '' }: Props = $props();

	const tones: Record<BadgeTone, string> = {
		neutral: 'bg-gray-100 text-ink-muted ring-line',
		new: 'bg-status-new-soft text-status-new ring-status-new-line',
		drop: 'bg-status-drop-soft text-status-drop ring-status-drop-line',
		inactive: 'bg-status-inactive-soft text-status-inactive ring-status-inactive-line',
		hidden: 'bg-status-hidden-soft text-status-hidden ring-status-hidden-line',
		favourite: 'bg-status-favourite-soft text-status-favourite ring-status-favourite-line',
		warning: 'bg-status-warning-soft text-status-warning ring-status-warning-line',
		error: 'bg-status-error-soft text-status-error ring-status-error-line',
		success: 'bg-status-success-soft text-status-success ring-status-success-line'
	};
</script>

<span
	class={cx(
		'inline-flex h-5 items-center gap-1 whitespace-nowrap rounded-full px-2 text-xs font-medium ring-1 ring-inset',
		tones[tone],
		className
	)}
>
	{#if icon}<Icon name={icon} size={12} filled={icon === 'star'} />{/if}
	{@render children?.()}
</span>
