<script lang="ts">
	import { page } from '$app/stores';
	import { runDedup } from '$lib/api/dedup';
	import { ApiError, errorMessage } from '$lib/api/http';
	import Clusters from '$lib/duplicates/Clusters.svelte';
	import History from '$lib/duplicates/History.svelte';
	import PendingPairs from '$lib/duplicates/PendingPairs.svelte';
	import { ActionBar, Button, PageHeader, SegmentedControl } from '$lib/ui';

	const VIEWS = [
		{ value: 'pending', label: 'Laukia sprendimo' },
		// Short tab labels so all three fit a 390 px phone; each view repeats its full name as a heading.
		{ value: 'groups', label: 'Sujungti' },
		{ value: 'history', label: 'Istorija' }
	];

	const view = $derived(
		VIEWS.find((v) => v.value === $page.url.searchParams.get('view'))?.value ?? 'pending'
	);

	/** Bumped to load the current view again (after a run was queued). */
	let refreshKey = $state(0);

	let running = $state(false);
	/** What the last "Ieškoti dublikatų dabar" answered; stays until the next try. */
	let runResult = $state<{ ok: boolean; text: string } | null>(null);

	async function search() {
		running = true;
		runResult = null;
		try {
			await runDedup();
			runResult = {
				ok: true,
				text: 'Paieška įtraukta į eilę ir vyks fone. Kai baigs, atnaujinkite sąrašą: nauji sujungimai ir poros, laukiančios sprendimo, atsiras čia.'
			};
		} catch (e) {
			runResult = {
				ok: false,
				text:
					e instanceof ApiError && e.status === 503
						? 'Paieška nepradėta: užduočių eilė nepasiekiama. Bandykite vėliau.'
						: `Paieška nepradėta: ${errorMessage(e)}`
			};
		} finally {
			running = false;
		}
	}
</script>

<svelte:head>
	<title>Dublikatai — NT Paieška</title>
</svelte:head>

<PageHeader
	title="Dublikatai"
	description="Tas pats objektas, skelbtas keliuose portaluose, rodomas viena kortele. Aiškius sutapimus sistema sujungia pati, neaiškius palieka jums. Nieko netrinama."
>
	{#snippet actions()}
		<Button variant="quiet" loading={running} onclick={search}>Ieškoti dublikatų dabar</Button>
	{/snippet}
</PageHeader>

<ActionBar position="top">
	<SegmentedControl label="Dublikatų rodinys" param="view" defaultValue="pending" options={VIEWS} />
</ActionBar>

{#if runResult}
	<div class="page-container pt-5">
		<p
			role="status"
			class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm {runResult.ok ? 'text-ink' : 'text-status-error'}"
		>
			<span class="max-w-prose">{runResult.text}</span>
			{#if runResult.ok}
				<Button variant="quiet" size="sm" icon="refresh" onclick={() => (refreshKey += 1)}>Atnaujinti</Button>
			{/if}
		</p>
	</div>
{/if}

{#key `${view}:${refreshKey}`}
	{#if view === 'groups'}
		<div class="page-container pb-12 pt-5"><Clusters /></div>
	{:else if view === 'history'}
		<div class="page-container pb-12 pt-5"><History /></div>
	{:else}
		<!-- Renders its own content column and the pinned bar with the two answers. -->
		<PendingPairs />
	{/if}
{/key}
