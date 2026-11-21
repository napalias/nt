<script lang="ts">
	import type { FeedPageQuery } from '$lib/api/app';
	import { errorMessage } from '$lib/api/http';
	import { Button, toast } from '$lib/ui';
	import { downloadListingsCsv } from './api';

	interface Props {
		/**
		 * The list's current query, the object `toFeedQuery(view, sort, page, filters)` from
		 * `$lib/listings/query` returns (view, sort, filters, saved filter). `page` and `page_size`
		 * are ignored: the file holds every match up to the server's row cap.
		 */
		query: FeedPageQuery;
		size?: 'md' | 'sm';
		disabled?: boolean;
	}

	let { query, size = 'md', disabled = false }: Props = $props();

	let loading = $state(false);

	async function run() {
		if (loading) return;
		loading = true;
		try {
			await downloadListingsCsv(query);
		} catch (e) {
			toast.error(`Nepavyko eksportuoti: ${errorMessage(e)}`);
		} finally {
			loading = false;
		}
	}
</script>

<!-- Quiet on purpose: the list's one primary action stays elsewhere. -->
<Button variant="quiet" {size} {loading} {disabled} onclick={run}>Eksportuoti CSV</Button>
