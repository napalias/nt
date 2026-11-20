<script lang="ts">
	import type { HTMLSelectAttributes } from 'svelte/elements';
	import Icon from './Icon.svelte';
	import { cx } from './cx';
	import type { SelectOption } from './types';

	interface Props extends Omit<HTMLSelectAttributes, 'value' | 'class'> {
		options: SelectOption[];
		/** Selected option value ('' when nothing is chosen). */
		value?: string;
		/** Text of an empty first option ("Visi tipai"). Omit when a value is always required. */
		placeholder?: string;
		invalid?: boolean;
		class?: string;
	}

	let {
		options,
		value = $bindable(''),
		placeholder,
		invalid = false,
		class: className = '',
		...rest
	}: Props = $props();
</script>

<div class={cx('relative', className)}>
	<select bind:value aria-invalid={invalid || undefined} class="control cursor-pointer appearance-none pr-9" {...rest}>
		{#if placeholder !== undefined}
			<option value="">{placeholder}</option>
		{/if}
		{#each options as option (option.value)}
			<option value={option.value} disabled={option.disabled}>{option.label}</option>
		{/each}
	</select>
	<Icon name="chevron-down" class="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-ink-subtle" />
</div>
