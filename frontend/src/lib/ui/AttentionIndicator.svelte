<script lang="ts">
	import Icon from './Icon.svelte';
	import { attention } from './attention.svelte';
</script>

{#if attention.count > 0}
	<a
		href={attention.href}
		aria-label="{attention.label}: {attention.count}"
		class="inline-flex h-8 items-center gap-1.5 rounded-full bg-status-warning-soft px-2.5 text-sm font-medium text-status-warning ring-1 ring-inset ring-status-warning-line hover:brightness-95"
	>
		<Icon name="alert-triangle" size={14} />
		<span class="tabular-nums">{attention.count}</span>
	</a>
{/if}
