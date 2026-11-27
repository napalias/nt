<script lang="ts">
	import { tick, type Snippet } from 'svelte';
	import Icon from './Icon.svelte';
	import { cx } from './cx';

	interface Props {
		/** Bindable. Set true to open; the dialog sets it false when it closes (Esc, backdrop, close button). */
		open?: boolean;
		title: string;
		description?: string;
		/** md 28rem, lg 40rem. On a phone every dialog is a bottom sheet. */
		size?: 'md' | 'lg';
		/** Called after it closed, whatever the reason. */
		onclose?: () => void;
		children?: Snippet;
		/** Footer buttons, right-aligned: cancel first (quiet), the primary action last. */
		actions?: Snippet;
		class?: string;
	}

	let {
		open = $bindable(false),
		title,
		description,
		size = 'md',
		onclose,
		children,
		actions,
		class: className = ''
	}: Props = $props();

	let dialog = $state<HTMLDialogElement>();
	const uid = $props.id();

	// A text field in the body that should take the typing the moment the dialog opens.
	const FIELD =
		'textarea:not(:disabled), select:not(:disabled), ' +
		'input:not(:disabled):not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=file])';

	/**
	 * The browser focuses the first focusable thing in a dialog, and that is the close button (it
	 * comes first in the markup). A dialog with a field must open with focus in the field: a Space
	 * typed into the close button closes the dialog and the letters after it reach the page. A
	 * dialog without a field keeps the browser's pick, so a stray Enter or Space on a
	 * confirmation only closes it. The caret goes after any text already there.
	 */
	async function focusField() {
		await tick();
		if (!dialog?.open) return;
		const field = dialog.querySelector<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
			`[data-dialog-body] :is(${FIELD})`
		);
		if (!field) return;
		field.focus();
		if (field instanceof HTMLTextAreaElement || field instanceof HTMLInputElement) {
			try {
				field.setSelectionRange(field.value.length, field.value.length);
			} catch {
				// Some input types (number, date) have no selection to move.
			}
		}
	}

	// Native <dialog>: focus trap, Esc, inert background and top-layer stacking come from the browser.
	$effect(() => {
		if (!dialog) return;
		if (open && !dialog.open) {
			dialog.showModal();
			void focusField();
		}
		if (!open && dialog.open) dialog.close();
	});

	// Page behind must not scroll while a dialog is open.
	$effect(() => {
		if (!open) return;
		const root = document.documentElement;
		const before = root.style.overflow;
		root.style.overflow = 'hidden';
		return () => {
			root.style.overflow = before;
		};
	});

	function handleClose() {
		open = false;
		onclose?.();
	}

	function handleBackdrop(event: MouseEvent) {
		// A click on the <dialog> element itself (not its content) is a click on the backdrop.
		if (event.target === dialog) dialog?.close();
	}
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
<dialog
	bind:this={dialog}
	aria-labelledby="{uid}-title"
	aria-describedby={description ? `${uid}-desc` : undefined}
	onclose={handleClose}
	onclick={handleBackdrop}
	class={cx(
		'm-0 mt-auto w-full max-w-none rounded-b-none rounded-t-card bg-surface p-0 text-ink shadow-overlay backdrop:bg-gray-900/40',
		'sm:m-auto sm:rounded-card',
		size === 'md' ? 'sm:max-w-md' : 'sm:max-w-2xl',
		className
	)}
>
	<div class="flex max-h-[85dvh] flex-col">
		<div class="flex items-start justify-between gap-4 px-5 pb-2 pt-5">
			<div class="min-w-0">
				<h2 id="{uid}-title" class="text-lg font-semibold">{title}</h2>
				{#if description}<p id="{uid}-desc" class="mt-1 text-sm text-ink-muted">{description}</p>{/if}
			</div>
			<button
				type="button"
				aria-label="Uždaryti"
				onclick={() => dialog?.close()}
				class="-mr-2 -mt-1 inline-flex size-9 shrink-0 items-center justify-center rounded-control text-ink-subtle hover:bg-gray-100 hover:text-ink"
			>
				<Icon name="x" size={18} />
			</button>
		</div>
		{#if children}
			<div data-dialog-body class="overflow-y-auto px-5 py-3 text-sm">{@render children()}</div>
		{/if}
		{#if actions}
			<div class="flex flex-wrap justify-end gap-2 px-5 pb-5 pt-4">{@render actions()}</div>
		{:else}
			<div class="pb-3"></div>
		{/if}
	</div>
</dialog>
