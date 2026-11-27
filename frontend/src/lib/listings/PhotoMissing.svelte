<script lang="ts">
	// The state of a photo that is missing or did not load. Photos are hot-linked from the
	// portals, so a dead photo is normal for an older ad. It is the same quiet grey tile with the
	// same words on the card, in triage, on the ad page and in compare; never a broken-image icon
	// and never the ad's title as alt text. `compact` is for a thumbnail too small for words.
	interface Props {
		compact?: boolean;
	}

	let { compact = false }: Props = $props();
</script>

<span
	class="absolute inset-0 flex items-center justify-center bg-gray-100 px-2 text-center text-xs text-ink-subtle sm:text-sm"
>
	{#if !compact}Nėra nuotraukos{/if}
</span>
