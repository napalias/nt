<script lang="ts">
	import { Button, cx } from '$lib/ui';
	import { formatWeight, weightTone } from './weight';

	interface Props {
		/** The weight. Bind it. */
		value?: number;
		/** Offered range. Widened on its own when the stored weight is outside it. */
		min?: number;
		max?: number;
		/** Names the control for screen readers; the visible label is the Field's. */
		label?: string;
		class?: string;
	}

	let { value = $bindable(1), min = -3, max = 3, label = 'Svoris', class: className = '' }: Props = $props();

	const lo = $derived(Math.min(min, value));
	const hi = $derived(Math.max(max, value));

	function step(delta: number) {
		value = Math.min(hi, Math.max(lo, Math.round((value + delta) * 100) / 100));
	}
</script>

<div role="group" aria-label={label} class={cx('inline-flex items-center gap-2', className)}>
	<Button icon="minus" aria-label="Sumažinti svorį" class="w-10 !px-0" disabled={value <= lo} onclick={() => step(-1)} />
	<output
		aria-live="polite"
		class={cx('w-14 text-center text-xl font-semibold tabular-nums', weightTone(value))}
	>
		{formatWeight(value)}
	</output>
	<Button icon="plus" aria-label="Padidinti svorį" class="w-10 !px-0" disabled={value >= hi} onclick={() => step(1)} />
</div>
