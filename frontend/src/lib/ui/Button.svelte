<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { HTMLAnchorAttributes, HTMLButtonAttributes } from 'svelte/elements';
	import Icon, { type IconName } from './Icon.svelte';
	import { cx } from './cx';

	type Variant = 'primary' | 'secondary' | 'quiet' | 'danger';

	interface Props {
		/** primary: the one main action of a screen. secondary: default. quiet: low emphasis. danger: destructive confirm. */
		variant?: Variant;
		/** md is 40px tall (touch-safe), sm is 32px for dense toolbars. */
		size?: 'md' | 'sm';
		/** Shows a spinner, keeps the width and ignores clicks. Set it while the action runs. */
		loading?: boolean;
		disabled?: boolean;
		/** Leading icon (hidden while loading, replaced by the spinner). */
		icon?: IconName;
		/** Renders a link instead of a button. */
		href?: string;
		type?: 'button' | 'submit' | 'reset';
		/** Stretch to the container width. */
		block?: boolean;
		onclick?: (event: MouseEvent) => void;
		children?: Snippet;
		class?: string;
		[key: string]: unknown;
	}

	let {
		variant = 'secondary',
		size = 'md',
		loading = false,
		disabled = false,
		icon,
		href,
		type = 'button',
		block = false,
		onclick,
		children,
		class: className = '',
		...rest
	}: Props = $props();

	const inactive = $derived(disabled || loading);

	const base =
		'inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-control border text-sm font-medium transition-colors duration-150';
	const sizes = { md: 'h-10 px-4', sm: 'h-8 px-3' };
	const variants: Record<Variant, string> = {
		primary: 'border-transparent bg-brand-600 text-white hover:bg-brand-700 active:bg-brand-800',
		secondary: 'border-line-strong bg-surface text-ink hover:bg-gray-50 active:bg-gray-100',
		quiet: 'border-transparent bg-transparent text-ink-muted hover:bg-gray-100 hover:text-ink active:bg-gray-200',
		danger: 'border-transparent bg-status-error text-white hover:brightness-90 active:brightness-75'
	};

	const classes = $derived(
		cx(
			base,
			sizes[size],
			variants[variant],
			block && 'w-full',
			disabled && 'cursor-not-allowed opacity-50 hover:bg-inherit',
			loading && 'cursor-progress',
			className
		)
	);

	function handleClick(event: MouseEvent) {
		if (inactive) {
			event.preventDefault();
			return;
		}
		onclick?.(event);
	}
</script>

{#snippet content()}
	{#if loading}
		<Icon name="loader" />
	{:else if icon}
		<Icon name={icon} />
	{/if}
	{@render children?.()}
{/snippet}

{#if href && !inactive}
	<a {href} class={classes} onclick={handleClick} {...rest as HTMLAnchorAttributes}>
		{@render content()}
	</a>
{:else}
	<button
		{type}
		class={classes}
		disabled={disabled}
		aria-busy={loading || undefined}
		aria-disabled={loading || undefined}
		onclick={handleClick}
		{...rest as HTMLButtonAttributes}
	>
		{@render content()}
	</button>
{/if}
