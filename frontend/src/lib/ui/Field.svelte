<script lang="ts">
	import type { Snippet } from 'svelte';
	import { cx } from './cx';

	interface Props {
		label: string;
		/** Helper text under the control. */
		hint?: string;
		/** Error text. Setting it marks the control invalid (red border, announced by screen readers). */
		error?: string;
		required?: boolean;
		/**
		 * The control. It receives what to put on it so label, hint and error are wired up:
		 * `{#snippet children(a)}<TextInput {...a} bind:value />{/snippet}`
		 */
		children: Snippet<[{ id: string; 'aria-describedby': string | undefined; invalid: boolean }]>;
		class?: string;
	}

	let { label, hint, error, required = false, children, class: className = '' }: Props = $props();

	const uid = $props.id();
	const id = `${uid}-control`;
	const describedby = $derived(
		[error ? `${uid}-error` : null, hint ? `${uid}-hint` : null].filter(Boolean).join(' ') || undefined
	);
</script>

<div class={cx('flex flex-col gap-1.5', className)}>
	<label for={id} class="text-sm font-medium text-ink">
		{label}
		{#if required}<span class="text-status-error" aria-hidden="true">*</span>{/if}
	</label>
	{@render children({ id, 'aria-describedby': describedby, invalid: Boolean(error) })}
	{#if error}
		<p id="{uid}-error" class="text-xs text-status-error" role="alert">{error}</p>
	{/if}
	{#if hint}
		<p id="{uid}-hint" class="text-xs text-ink-subtle">{hint}</p>
	{/if}
</div>
