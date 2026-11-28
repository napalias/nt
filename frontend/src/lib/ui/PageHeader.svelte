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
		/**
		 * Pin the header under the app header while the page scrolls. On a laptop and a tablet the
		 * whole header is pinned. On a phone a pinned title, paragraph and button would take a
		 * third of the screen, so only one compact row stays (the title and the actions), and
		 * only when there are actions to keep within reach; the paragraph scrolls away under it.
		 */
		sticky?: boolean;
		class?: string;
	}

	let { title, description, back, actions, sticky = false, class: className = '' }: Props = $props();

	// A pinned header with actions is a compact row on a phone.
	const compact = $derived(sticky && actions !== undefined);
</script>

<header
	class={cx(
		'bg-canvas',
		sticky && 'sm:sticky sm:top-header sm:z-20 sm:border-b sm:border-line',
		compact && 'sticky top-header z-20 border-b border-line',
		className
	)}
>
	<div
		class={cx(
			'page-container flex justify-between gap-x-6 gap-y-3',
			compact
				? 'flex-nowrap items-center py-2 sm:flex-wrap sm:items-end sm:py-6'
				: 'flex-wrap items-end py-5 sm:py-6'
		)}
	>
		<div class="min-w-0">
			{#if back}
				<a href={back.href} class="mb-2 inline-flex items-center gap-1 text-sm text-ink-muted hover:text-ink">
					<Icon name="chevron-left" />{back.label}
				</a>
			{/if}
			<h1
				class={cx(
					'font-semibold tracking-tight text-ink',
					compact ? 'truncate text-lg sm:text-2xl' : 'text-2xl'
				)}
			>
				{title}
			</h1>
			{#if description}
				<p class={cx('mt-1 max-w-prose text-sm text-ink-muted', compact && 'hidden sm:block')}>
					{description}
				</p>
			{/if}
		</div>
		{#if actions}
			<div class="flex shrink-0 flex-wrap items-center gap-2">{@render actions()}</div>
		{/if}
	</div>
</header>
{#if compact && description}
	<!-- The paragraph of a compact pinned header, below it on a phone, where it scrolls away. -->
	<div class="page-container pb-4 sm:hidden">
		<p class="max-w-prose text-sm text-ink-muted">{description}</p>
	</div>
{/if}
