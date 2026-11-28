<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { cx } from './cx';
	import type { SegmentOption } from './types';

	interface Props {
		options: SegmentOption[];
		/** Accessible name of the group, e.g. "Skelbimų rodinys". */
		label: string;
		/**
		 * Selected value (bindable). Ignored when `param` is set: then the URL decides.
		 */
		value?: string;
		/**
		 * URL-driven mode: the selected option lives in `?param=value`, each option is a real link
		 * (back button, reload and shared URL all work). Other query params are kept.
		 */
		param?: string;
		/** In URL mode, the option that is selected when the param is absent; its link drops the param. */
		defaultValue?: string;
		onchange?: (value: string) => void;
		class?: string;
	}

	let {
		options,
		label,
		value = $bindable(''),
		param,
		defaultValue,
		onchange,
		class: className = ''
	}: Props = $props();

	const fallback = $derived(defaultValue ?? options[0]?.value ?? '');
	/** The URL's value when it is one of the options, else the default (a mistyped or stale link). */
	const known = (raw: string | null): string =>
		raw !== null && options.some((o) => o.value === raw) ? raw : fallback;
	const current = $derived(
		param ? known($page.url.searchParams.get(param)) : value
	);

	function hrefFor(optionValue: string, base: URL = $page.url): string {
		const url = new URL(base);
		if (optionValue === fallback) url.searchParams.delete(param!);
		else url.searchParams.set(param!, optionValue);
		// A different view starts at the first page again.
		url.searchParams.delete('page');
		return url.pathname + url.search;
	}

	/**
	 * A page may rewrite its own address without SvelteKit's `$page.url` hearing of it (the map
	 * writes its camera with a shallow replaceState). So a plain click builds the link again from
	 * the address as it is now; the href in the markup stays the one for a new tab or a copy.
	 */
	function follow(event: MouseEvent, optionValue: string) {
		if (event.defaultPrevented || event.button !== 0) return;
		if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
		const fresh = hrefFor(optionValue, new URL(window.location.href));
		if (fresh === hrefFor(optionValue)) return;
		event.preventDefault();
		event.stopPropagation(); // SvelteKit's own link handler would follow the stale href
		void goto(fresh, { noScroll: true });
	}

	function select(optionValue: string) {
		value = optionValue;
		onchange?.(optionValue);
	}

	const item =
		'inline-flex h-8 items-center justify-center gap-1.5 whitespace-nowrap rounded-[6px] px-2.5 text-sm font-medium transition-colors duration-150 max-sm:h-10 sm:px-3';
	const on = 'bg-surface text-ink shadow-raised';
	const off = 'text-ink-muted hover:text-ink';
</script>

<div
	role="group"
	aria-label={label}
	class={cx(
		// Wraps onto a second row where the options do not fit (a phone), so none is ever cut off
		// or hidden behind a sideways scroll.
		'inline-flex max-w-full flex-wrap gap-0.5 rounded-control bg-gray-100 p-0.5',
		className
	)}
>
	{#each options as option (option.value)}
		{@const active = option.value === current}
		{#if param}
			<a
				href={hrefFor(option.value)}
				onclickcapture={(e) => follow(e, option.value)}
				aria-current={active ? 'true' : undefined}
				data-sveltekit-noscroll
				class={cx(item, active ? on : off)}
			>
				{option.label}
				{#if option.count !== undefined && option.count !== null}
					<span class="text-xs tabular-nums {active ? 'text-ink-muted' : 'text-ink-subtle'}">{option.count}</span>
				{/if}
			</a>
		{:else}
			<button
				type="button"
				aria-pressed={active}
				onclick={() => select(option.value)}
				class={cx(item, active ? on : off)}
			>
				{option.label}
				{#if option.count !== undefined && option.count !== null}
					<span class="text-xs tabular-nums {active ? 'text-ink-muted' : 'text-ink-subtle'}">{option.count}</span>
				{/if}
			</button>
		{/if}
	{/each}
</div>
