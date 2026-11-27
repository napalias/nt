<script lang="ts">
	import { cx } from '$lib/ui';
	import PhotoMissing from './PhotoMissing.svelte';

	// One hot-linked photo with its failed state: a missing URL or a picture that does not load
	// shows the shared "Nėra nuotraukos" tile. `class` sizes the box; the picture fills it.
	interface Props {
		src: string | undefined;
		class?: string;
		/** An ad that left its portal: the photo is shown paler. */
		dimmed?: boolean;
		compact?: boolean;
	}

	let { src, class: className, dimmed = false, compact = false }: Props = $props();

	let failedSrc = $state<string | null>(null);
	const ok = $derived(Boolean(src) && failedSrc !== src);
</script>

<!-- A span, not a div: the thumbnail strip puts this inside a <button> (phrasing content only). -->
<span class={cx('relative block overflow-hidden bg-gray-100', className)}>
	{#if ok}
		<img
			{src}
			alt=""
			loading="lazy"
			decoding="async"
			onerror={() => (failedSrc = src ?? null)}
			class={cx('absolute inset-0 size-full object-cover', dimmed && 'opacity-60')}
		/>
	{:else}
		<PhotoMissing {compact} />
	{/if}
</span>
