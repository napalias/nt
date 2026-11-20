<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { cx } from './cx';

	interface Props extends Omit<HTMLInputAttributes, 'value' | 'class'> {
		value?: string;
		/** Red border and aria-invalid. `Field` passes this for you. */
		invalid?: boolean;
		class?: string;
	}

	let {
		value = $bindable(''),
		invalid = false,
		type = 'text',
		class: className = '',
		...rest
	}: Props = $props();
</script>

<input {type} bind:value aria-invalid={invalid || undefined} class={cx('control', className)} {...rest} />
