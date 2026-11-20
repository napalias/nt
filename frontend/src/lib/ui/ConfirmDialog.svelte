<script lang="ts">
	import Button from './Button.svelte';
	import Dialog from './Dialog.svelte';
	import ErrorNotice from './ErrorNotice.svelte';

	interface Props {
		open?: boolean;
		title: string;
		/** What will happen, in one or two sentences. Say if it can be undone. */
		message?: string;
		confirmLabel?: string;
		cancelLabel?: string;
		/** danger: the confirm button is red. Use only for things that cannot be undone. */
		tone?: 'primary' | 'danger';
		/**
		 * Runs on confirm. While its promise is pending the button spins; if it throws, the error is
		 * shown inside the dialog and the dialog stays open. Resolve to close.
		 */
		onconfirm: () => void | Promise<void>;
	}

	let {
		open = $bindable(false),
		title,
		message,
		confirmLabel = 'Patvirtinti',
		cancelLabel = 'Atšaukti',
		tone = 'primary',
		onconfirm
	}: Props = $props();

	let busy = $state(false);
	let failure = $state<unknown>(undefined);

	async function confirm() {
		busy = true;
		failure = undefined;
		try {
			await onconfirm();
			open = false;
		} catch (e) {
			failure = e;
		} finally {
			busy = false;
		}
	}

	$effect(() => {
		if (!open) failure = undefined;
	});
</script>

<Dialog bind:open {title} description={message}>
	{#if failure !== undefined}
		<ErrorNotice title="Nepavyko" error={failure} />
	{/if}
	{#snippet actions()}
		<Button variant="quiet" onclick={() => (open = false)} disabled={busy}>{cancelLabel}</Button>
		<Button variant={tone === 'danger' ? 'danger' : 'primary'} loading={busy} onclick={confirm}>{confirmLabel}</Button>
	{/snippet}
</Dialog>
