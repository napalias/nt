<script lang="ts">
	import { Button } from '$lib/ui';

	interface Props {
		/** The ad's id (`FeedListing.id`, the listing that stands for the property). */
		id: number;
		size?: 'md' | 'sm';
	}

	let { id, size = 'md' }: Props = $props();
</script>

<!-- Quiet link to the one-sheet print version of an ad, to take to a viewing. -->
<Button variant="quiet" {size} href="/listings/{id}/print">Spausdinimo lapas</Button>
