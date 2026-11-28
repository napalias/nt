<script lang="ts">
	/*
	 * What the owner can do with one needs-attention item, the same on /scans and on /activity:
	 * "Sutvarkyta, nuskaityti" (queues a new scan), "Atmesti" (asks first, queues
	 * nothing), and optionally a first action of the page's own (`before`, the live browser).
	 */
	import type { Snippet } from 'svelte';
	import { ApiError, errorMessage } from '$lib/api/http';
	import { dismissAttentionItem, resolveAttentionItem } from '$lib/api/scrapes';
	import { Button, ConfirmDialog, toast } from '$lib/ui';

	interface Props {
		id: number;
		/** The source's name, for the messages: "Capital.lt: atmesta." */
		label: string;
		/** Called after the item was closed (or turned out to be closed already): reload the lists. */
		onchanged: () => void;
		/**
		 * Another action in front of the two. It is called with `true` while "resolve" is
		 * running, so it can disable itself too (the page cannot see that state).
		 */
		before?: Snippet<[boolean]>;
		/** True while something else of the page's own is working on this item: disables both. */
		disabled?: boolean;
	}

	let { id, label, onchanged, before, disabled = false }: Props = $props();

	let resolving = $state(false);
	let confirmDismiss = $state(false);

	/** The item was closed meanwhile (409): say so, and refresh. */
	function alreadyClosed(e: unknown): boolean {
		if (e instanceof ApiError && e.status === 409) {
			toast.error(`${label}: jau sutvarkyta.`);
			onchanged();
			return true;
		}
		return false;
	}

	async function resolve() {
		resolving = true;
		try {
			await resolveAttentionItem(id);
			toast.success(`${label}: pažymėta kaip sutvarkyta. Paleistas naujas nuskaitymas.`);
			onchanged();
		} catch (e) {
			if (!alreadyClosed(e)) toast.error(`Nepavyko pažymėti: ${errorMessage(e)}`);
		} finally {
			resolving = false;
		}
	}

	async function dismiss() {
		try {
			await dismissAttentionItem(id);
		} catch (e) {
			if (alreadyClosed(e)) return; // closes the dialog: the item is gone
			throw e; // the dialog shows it and stays open
		}
		toast.success(`${label}: atmesta. Nuskaitymas nepaleistas.`);
		onchanged();
	}
</script>

<!-- Resolve queues a new scan; dismiss queues nothing. -->
<div class="flex flex-wrap items-center gap-2">
	{@render before?.(resolving)}
	<Button loading={resolving} {disabled} onclick={resolve}>Sutvarkyta, nuskaityti</Button>
	<Button variant="quiet" disabled={resolving || disabled} onclick={() => (confirmDismiss = true)}>
		Atmesti
	</Button>
</div>

<ConfirmDialog
	bind:open={confirmDismiss}
	title="Atmesti šį įspėjimą?"
	message="Nuskaitymas nebus paleistas. Įspėjimas liks sąraše „Sutvarkyta ir atmesta“."
	confirmLabel="Atmesti"
	onconfirm={dismiss}
/>
