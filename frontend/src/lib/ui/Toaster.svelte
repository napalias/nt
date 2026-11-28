<script lang="ts">
	import { bottomBars } from './bars.svelte';
	import { isTyping } from './typing';
	import Icon, { type IconName } from './Icon.svelte';
	import { toast, type ToastTone } from './toast.svelte';
	import { cx } from './cx';

	const icons: Record<ToastTone, IconName> = {
		info: 'info',
		success: 'check-circle',
		error: 'alert-circle'
	};
	const iconColor: Record<ToastTone, string> = {
		info: 'text-brand-600',
		success: 'text-status-success',
		error: 'text-status-error'
	};

	/** Where focus was before a key took it to a toast, so it goes back there afterwards. */
	let before: HTMLElement | null = null;

	function giveFocusBack() {
		const target = before;
		before = null;
		if (target?.isConnected) target.focus();
	}

	// Alt+Z: jump to the newest toast that offers an action (an undo), from anywhere on the page.
	// The key is read by its position (`code`), since Alt changes the letter on a Mac.
	function onwindowkeydown(e: KeyboardEvent) {
		if (e.code !== 'KeyZ' || !e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
		// Not while he types: Option+Z there is his, never an undo.
		if (isTyping(e.target)) return;
		const buttons = document.querySelectorAll<HTMLElement>('[data-toast-action]');
		const target = buttons[buttons.length - 1];
		if (!target) return;
		e.preventDefault();
		const active = document.activeElement;
		if (active instanceof HTMLElement && !target.closest('[data-toast]')?.contains(active)) {
			before = active;
		}
		target.focus();
	}

	// Escape on a toast closes it and puts focus back where it was.
	function onkeydown(e: KeyboardEvent, id: number) {
		if (e.key !== 'Escape') return;
		e.stopPropagation();
		toast.dismiss(id);
		giveFocusBack();
	}
</script>

<svelte:window onkeydown={onwindowkeydown} />

<!-- Mounted once in +layout.svelte. Only a toast with an action holds its clock for the pointer or the focus: a plain
     one must never stay up under a pointer that is waiting to click what it covers.  Sits above any sticky bottom bar (z-50) and above the pinned
     bottom ActionBar of the page, whose height the bar reports (bottomBars). -->
<div
	aria-live="polite"
	style:bottom="{bottomBars.height}px"
	class="pointer-events-none fixed inset-x-0 z-50 flex flex-col items-center gap-2 px-4 py-3 sm:items-start sm:pl-6"
>
	{#each toast.items as item (item.id)}
		<div
			role={item.tone === 'error' ? 'alert' : 'status'}
			data-toast={item.id}
			class="pointer-events-auto flex w-full max-w-md items-center gap-3 rounded-card border border-line bg-surface py-2.5 pl-3.5 pr-2 shadow-overlay"
			onpointerenter={item.actionLabel ? () => toast.hold(item.id, 'pointer') : undefined}
			onpointerleave={item.actionLabel ? () => toast.release(item.id, 'pointer') : undefined}
			onfocusin={item.actionLabel ? () => toast.hold(item.id, 'focus') : undefined}
			onfocusout={item.actionLabel ? () => toast.release(item.id, 'focus') : undefined}
			onkeydown={(e) => onkeydown(e, item.id)}
		>
			<Icon name={icons[item.tone]} size={18} class={iconColor[item.tone]} />
			<p class="min-w-0 flex-1 text-sm text-ink">{item.message}</p>
			{#if item.actionLabel}
				<button
					type="button"
					data-toast-action={item.id}
					title="{item.actionLabel} (Alt+Z)"
					aria-keyshortcuts="Alt+Z"
					class={cx('h-10 rounded-control px-2.5 text-sm font-medium text-brand-700 hover:bg-brand-50')}
					onclick={() => {
						item.onaction?.();
						toast.dismiss(item.id);
						giveFocusBack();
					}}
				>
					{item.actionLabel}
				</button>
			{/if}
			<button
				type="button"
				aria-label="Uždaryti pranešimą"
				class="inline-flex size-10 items-center justify-center rounded-control text-ink-subtle hover:bg-gray-100 hover:text-ink"
				onclick={() => {
					toast.dismiss(item.id);
					giveFocusBack();
				}}
			>
				<Icon name="x" />
			</button>
		</div>
	{/each}
</div>
