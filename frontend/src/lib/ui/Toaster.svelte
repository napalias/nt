<script lang="ts">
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
</script>

<!-- Mounted once in +layout.svelte. Sits above any sticky bottom bar (z-50). -->
<div
	aria-live="polite"
	class="pointer-events-none fixed inset-x-0 bottom-0 z-50 flex flex-col items-center gap-2 px-4 pb-4 sm:items-start sm:pl-6"
>
	{#each toast.items as item (item.id)}
		<div
			role={item.tone === 'error' ? 'alert' : 'status'}
			class="pointer-events-auto flex w-full max-w-md items-center gap-3 rounded-card border border-line bg-surface py-2.5 pl-3.5 pr-2 shadow-overlay"
		>
			<Icon name={icons[item.tone]} size={18} class={iconColor[item.tone]} />
			<p class="min-w-0 flex-1 text-sm text-ink">{item.message}</p>
			{#if item.actionLabel}
				<button
					type="button"
					class={cx('h-8 rounded-control px-2.5 text-sm font-medium text-brand-700 hover:bg-brand-50')}
					onclick={() => {
						item.onaction?.();
						toast.dismiss(item.id);
					}}
				>
					{item.actionLabel}
				</button>
			{/if}
			<button
				type="button"
				aria-label="Uždaryti pranešimą"
				class="inline-flex size-8 items-center justify-center rounded-control text-ink-subtle hover:bg-gray-100 hover:text-ink"
				onclick={() => toast.dismiss(item.id)}
			>
				<Icon name="x" />
			</button>
		</div>
	{/each}
</div>
