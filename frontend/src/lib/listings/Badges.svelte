<script lang="ts">
	import type { FeedListing } from '$lib/api/app';
	import { Badge, formatDate, formatNumber } from '$lib/ui';
	import { formatScore, readKeywordHits } from './keywords';

	interface Props {
		item: Pick<
			FeedListing,
			| 'is_new'
			| 'price_drop'
			| 'is_active'
			| 'inactive_since'
			| 'is_hidden'
			| 'is_favourite'
			| 'keyword_score'
			| 'keyword_hits'
		>;
	}

	let { item }: Props = $props();

	const hits = $derived(readKeywordHits(item.keyword_hits));
	const hasScore = $derived(item.keyword_score !== 0 || hits.length > 0);
</script>

<!-- The status vocabulary of DESIGN.md: one tone per meaning, the same on every screen. -->
{#if item.is_new}<Badge tone="new">Naujas</Badge>{/if}
{#if item.price_drop}
	<Badge tone="drop">Kaina krito −{formatNumber(item.price_drop.percent)} %</Badge>
{/if}
{#if !item.is_active}
	<Badge tone="inactive">
		Neaktualus{item.inactive_since ? ` nuo ${formatDate(item.inactive_since)}` : ''}
	</Badge>
{/if}
{#if item.is_hidden}<Badge tone="hidden" icon="eye-off">Paslėptas</Badge>{/if}
{#if item.is_favourite}<Badge tone="favourite" icon="star">Mėgstamas</Badge>{/if}
{#if hasScore}
	<Badge tone="neutral">Raktažodžiai {formatScore(item.keyword_score)}</Badge>
{/if}
