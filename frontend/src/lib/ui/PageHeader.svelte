<script lang="ts">
	import type { Snippet } from 'svelte';
	import Icon from './Icon.svelte';
	import { cx } from './cx';

	interface Props {
		/** The page's h1. */
		title: string;
		description?: string;
		/** A "back" link above the title: { href, label }. */
		back?: { href: string; label: string };
		/** The page's actions, right-aligned (wraps under the title on a phone). Put ONE primary button here at most. */
		actions?: Snippet;
		/** Pin the header under the app header while the page scrolls. */
		sticky?: boolean;
		class?: string;
	}

	let { title, description, back, actions, sticky = false, class: className = '' }: Props = $props();
</script>

<header
	class={cx(
		'bg-canvas',
		sticky && 'sticky top-header z-20 border-b border-line',
		className
	)}
>
	<div class="page-container flex flex-wrap items-end justify-between gap-x-6 gap-y-3 py-5 sm:py-6">
		<div class="min-w-0">
			{#if back}
				<a href={back.href} class="mb-2 inline-flex items-center gap-1 text-sm text-ink-muted hover:text-ink">
					<Icon name="chevron-left" />{back.label}
				</a>
			{/if}
			<h1 class="text-2xl font-semibold tracking-tight text-ink">{title}</h1>
			{#if description}
				<p class="mt-1 max-w-prose text-sm text-ink-muted">{description}</p>
			{/if}
		</div>
		{#if actions}
			<div class="flex flex-wrap items-center gap-2">{@render actions()}</div>
		{/if}
	</div>
</header>
