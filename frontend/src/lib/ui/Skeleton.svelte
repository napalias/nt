<script lang="ts">
	import { cx } from './cx';

	interface Props {
		/** line: one text line (default). block: a rectangle (thumbnail, card). circle: avatar. */
		variant?: 'line' | 'block' | 'circle';
		/** CSS width, e.g. "60%" or "8rem". Default full width. */
		width?: string;
		/** CSS height. Defaults: line 1rem, block 6rem, circle = width. */
		height?: string;
		/** Several stacked lines (line variant); the last one is shorter. */
		lines?: number;
		class?: string;
	}

	let { variant = 'line', width, height, lines = 1, class: className = '' }: Props = $props();

	const fill = 'bg-gray-200 motion-safe:animate-pulse';
</script>

{#if variant === 'line' && lines > 1}
	<div class={cx('flex flex-col gap-2', className)} aria-hidden="true">
		{#each Array(lines) as _, i}
			<span class={cx(fill, 'block h-4 rounded')} style:width={i === lines - 1 ? '60%' : (width ?? '100%')}></span>
		{/each}
	</div>
{:else}
	<span
		aria-hidden="true"
		class={cx(fill, 'block', variant === 'circle' ? 'rounded-full' : variant === 'block' ? 'rounded-card' : 'rounded', className)}
		style:width={width ?? (variant === 'circle' ? '2.5rem' : '100%')}
		style:height={height ?? (variant === 'block' ? '6rem' : variant === 'circle' ? (width ?? '2.5rem') : '1rem')}
	></span>
{/if}
