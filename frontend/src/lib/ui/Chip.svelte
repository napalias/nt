<script lang="ts">
	import type { Snippet } from 'svelte';
	import { cx } from './cx';

	interface Props {
		/** On/off state. Bind it: `<Chip bind:pressed={showHidden}>Rodyti paslėptus</Chip>` */
		pressed?: boolean;
		disabled?: boolean;
		/** Small count shown after the label. */
		count?: number | null;
		onclick?: (event: MouseEvent) => void;
		children?: Snippet;
		class?: string;
	}

	let {
		pressed = $bindable(false),
		disabled = false,
		count = null,
		onclick,
		children,
		class: className = ''
	}: Props = $props();

	function toggle(event: MouseEvent) {
		pressed = !pressed;
		onclick?.(event);
	}
</script>

<button
	type="button"
	aria-pressed={pressed}
	{disabled}
	onclick={toggle}
	class={cx(
		'inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-full border px-3 text-sm font-medium transition-colors duration-150',
		pressed
			? 'border-brand-300 bg-brand-50 text-brand-800 hover:bg-brand-100'
			: 'border-line-strong bg-surface text-ink-muted hover:bg-gray-50 hover:text-ink',
		disabled && 'cursor-not-allowed opacity-50',
		className
	)}
>
	{@render children?.()}
	{#if count !== null}
		<span class="tabular-nums text-xs {pressed ? 'text-brand-700' : 'text-ink-subtle'}">{count}</span>
	{/if}
</button>
