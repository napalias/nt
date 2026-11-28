<script lang="ts">
	import Icon from './Icon.svelte';
	import { attention } from './attention.svelte';
</script>

{#if attention.count > 0}
	<!-- The link is the 40 px touch target; the pill inside it stays 32 px so the header keeps its look. -->
	<a
		href={attention.href}
		aria-label="{attention.label}: {attention.count}"
		class="group inline-flex h-10 min-w-10 items-center justify-center"
	>
		<span
			class="inline-flex h-8 items-center gap-1.5 rounded-full bg-status-warning-soft px-2 text-sm sm:px-2.5 font-medium text-status-warning ring-1 ring-inset ring-status-warning-line group-hover:brightness-95"
		>
			<Icon name="alert-triangle" size={14} />
			<span class="tabular-nums">{attention.count}</span>
		</span>
	</a>
{/if}
