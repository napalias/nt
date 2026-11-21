<script lang="ts">
	import { Button } from '$lib/ui';
	import { compare, CompareSelection, MAX_COMPARE } from './store.svelte';

	interface Props {
		/** The listing this toggle puts in or takes out of the comparison. */
		listingId: number;
		size?: 'md' | 'sm';
		/** A separate selection (the /ui demo). Leave out for the shared one. */
		selection?: CompareSelection;
		class?: string;
	}

	let { listingId, size = 'md', selection = compare, class: className = '' }: Props = $props();

	const chosen = $derived(selection.has(listingId));
	// Four are chosen and this is not one of them: say so instead of doing nothing.
	const blocked = $derived(!chosen && selection.isFull);
</script>

<Button
	variant={chosen ? 'secondary' : 'quiet'}
	{size}
	class={className}
	aria-pressed={chosen}
	disabled={blocked}
	title={blocked
		? `Palyginime gali būti ne daugiau kaip ${MAX_COMPARE} skelbimai. Pašalinkite vieną.`
		: undefined}
	onclick={() => selection.toggle(listingId)}
>
	{chosen ? 'Lyginama' : blocked ? `Jau ${MAX_COMPARE} lyginami` : 'Lyginti'}
</Button>
