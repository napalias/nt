<script lang="ts">
	import { cx } from './cx';

	interface Props {
		/** On/off, bindable: `<Switch bind:checked={showHidden} label="Rodyti paslėptus" />` */
		checked?: boolean;
		label: string;
		description?: string;
		disabled?: boolean;
		onchange?: (checked: boolean) => void;
		class?: string;
	}

	let {
		checked = $bindable(false),
		label,
		description,
		disabled = false,
		onchange,
		class: className = ''
	}: Props = $props();

	const uid = $props.id();

	function toggle() {
		checked = !checked;
		onchange?.(checked);
	}
</script>

<div class={cx('flex items-start gap-3', className)}>
	<button
		type="button"
		role="switch"
		aria-checked={checked}
		id="{uid}-switch"
		aria-label={label}
		{disabled}
		onclick={toggle}
		class={cx(
			'relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors duration-150',
			checked ? 'bg-brand-600' : 'bg-gray-300',
			disabled && 'cursor-not-allowed opacity-50'
		)}
	>
		<span
			class={cx(
				'inline-block size-4 rounded-full bg-white shadow-raised transition-transform duration-150',
				checked ? 'translate-x-[18px]' : 'translate-x-0.5'
			)}
		></span>
	</button>
	<label for="{uid}-switch" class="flex cursor-pointer flex-col text-sm">
		<span class="text-ink">{label}</span>
		{#if description}<span class="text-xs text-ink-subtle">{description}</span>{/if}
	</label>
</div>
