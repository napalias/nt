<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { cx } from './cx';

	interface Props extends Omit<HTMLInputAttributes, 'value' | 'class' | 'type' | 'min' | 'max' | 'step'> {
		/** The number, or null when the field is empty. */
		value?: number | null;
		/** Unit shown inside the field after the number: "€", "m²", "a", "km". */
		unit?: string;
		min?: number;
		max?: number;
		step?: number | 'any';
		invalid?: boolean;
		class?: string;
	}

	let {
		value = $bindable(null),
		unit,
		min,
		max,
		step = 'any',
		invalid = false,
		class: className = '',
		...rest
	}: Props = $props();
</script>

<div
	class={cx(
		'control flex items-center gap-2 p-0 pr-3 has-[:disabled]:cursor-not-allowed has-[:disabled]:bg-gray-100 has-[:disabled]:text-ink-subtle has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-brand-500',
		className
	)}
	aria-invalid={invalid || undefined}
>
	<input
		type="number"
		inputmode="decimal"
		bind:value
		{min}
		{max}
		{step}
		aria-invalid={invalid || undefined}
		class="h-full min-w-0 flex-1 rounded-control bg-transparent px-3 text-sm text-ink outline-none placeholder:text-ink-subtle disabled:cursor-not-allowed disabled:text-ink-subtle"
		{...rest}
	/>
	{#if unit}
		<span class="shrink-0 text-sm text-ink-subtle">{unit}</span>
	{/if}
</div>
