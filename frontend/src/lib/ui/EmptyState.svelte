<script lang="ts">
	import type { Snippet } from 'svelte';
	import Icon, { type IconName } from './Icon.svelte';
	import { cx } from './cx';

	interface Props {
		/** One line saying what is missing. */
		title: string;
		/** One or two lines saying why and what to do next. */
		description?: string;
		/** The tile above the title (an inbox when left out). `null` draws none: use it where no
		 * icon would add meaning to the title (DESIGN.md: an icon must add meaning). */
		icon?: IconName | null;
		/** The way out: usually one Button (primary or secondary). */
		actions?: Snippet;
		class?: string;
	}

	let { title, description, icon = 'inbox', actions, class: className = '' }: Props = $props();
</script>

<div class={cx('flex flex-col items-center px-4 py-16 text-center', className)}>
	{#if icon !== null}
		<span class="flex size-11 items-center justify-center rounded-full bg-gray-100 text-ink-subtle">
			<Icon name={icon} size={20} />
		</span>
	{/if}
	<h2 class={cx('text-lg font-semibold text-ink', icon !== null && 'mt-4')}>{title}</h2>
	{#if description}
		<p class="mt-1 max-w-md text-sm text-ink-muted">{description}</p>
	{/if}
	{#if actions}
		<div class="mt-5 flex flex-wrap justify-center gap-2">{@render actions()}</div>
	{/if}
</div>
