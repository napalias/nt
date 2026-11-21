<script lang="ts">
	import { NumberInput } from '$lib/ui';

	interface Props {
		/** What the range measures: "Kaina", "Sklypo dydis". */
		label: string;
		min?: number | null;
		max?: number | null;
		unit: string;
		step?: number;
		hint?: string;
		error?: string;
	}

	let { label, min = $bindable(null), max = $bindable(null), unit, step = 1, hint, error }: Props = $props();

	const uid = $props.id();
</script>

<fieldset class="flex min-w-0 flex-col gap-1.5" aria-describedby={error ? `${uid}-error` : hint ? `${uid}-hint` : undefined}>
	<legend class="mb-1.5 text-sm font-medium text-ink">{label}</legend>
	<div class="grid grid-cols-2 gap-3">
		<NumberInput bind:value={min} {unit} {step} min={0} placeholder="Nuo" aria-label="{label}: nuo" invalid={Boolean(error)} />
		<NumberInput bind:value={max} {unit} {step} min={0} placeholder="Iki" aria-label="{label}: iki" invalid={Boolean(error)} />
	</div>
	{#if error}
		<p id="{uid}-error" class="text-xs text-status-error" role="alert">{error}</p>
	{/if}
	{#if hint}
		<p id="{uid}-hint" class="text-xs text-ink-subtle">{hint}</p>
	{/if}
</fieldset>
