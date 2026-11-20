<script lang="ts">
	import { errorMessage } from '$lib/api/http';
	import Button from './Button.svelte';
	import Icon from './Icon.svelte';
	import { cx } from './cx';

	interface Props {
		/** What failed, in the owner's words: "Nepavyko užkrauti skelbimų". */
		title?: string;
		/** The thrown value (ApiError, Error, anything). Its message is shown under the title. */
		error?: unknown;
		/** Overrides the text derived from `error`. */
		message?: string;
		/** Adds a "Bandyti dar kartą" button. Return the promise so the button shows it is working. */
		onretry?: () => void | Promise<void>;
		class?: string;
	}

	let { title = 'Nepavyko užkrauti duomenų', error, message, onretry, class: className = '' }: Props = $props();

	let retrying = $state(false);
	const detail = $derived(message ?? (error !== undefined ? errorMessage(error, '') : ''));

	async function retry() {
		retrying = true;
		try {
			await onretry?.();
		} finally {
			retrying = false;
		}
	}
</script>

<div
	role="alert"
	class={cx(
		'flex flex-wrap items-center gap-x-4 gap-y-3 rounded-card border border-status-error-line bg-status-error-soft p-4',
		className
	)}
>
	<Icon name="alert-circle" size={20} class="text-status-error" />
	<div class="min-w-[12rem] flex-1">
		<p class="text-sm font-medium text-status-error">{title}</p>
		{#if detail}<p class="mt-0.5 break-words text-sm text-ink-muted">{detail}</p>{/if}
	</div>
	{#if onretry}
		<Button size="sm" icon="refresh" loading={retrying} onclick={retry}>Bandyti dar kartą</Button>
	{/if}
</div>
