<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { cx } from './cx';

	interface Props extends Omit<HTMLInputAttributes, 'checked' | 'class' | 'type' | 'children'> {
		checked?: boolean;
		/** Label text (or use the children snippet for richer content). */
		label?: string;
		/** Secondary line under the label. */
		description?: string;
		children?: Snippet;
		class?: string;
	}

	let {
		checked = $bindable(false),
		label,
		description,
		children,
		class: className = '',
		...rest
	}: Props = $props();
</script>

<label class={cx('flex cursor-pointer items-start gap-2.5 text-sm text-ink', className)}>
	<input type="checkbox" bind:checked class="mt-0.5 size-4 shrink-0 cursor-pointer rounded border-line-strong" {...rest} />
	<span class="flex flex-col">
		<span>{#if children}{@render children()}{:else}{label}{/if}</span>
		{#if description}<span class="text-xs text-ink-subtle">{description}</span>{/if}
	</span>
</label>
