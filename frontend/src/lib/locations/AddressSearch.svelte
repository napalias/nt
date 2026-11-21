<script lang="ts">
	import { geocode, type GeocodeResult } from '$lib/api/client';
	import { errorMessage } from '$lib/api/http';
	import { Button, TextInput } from '$lib/ui';

	interface Props {
		/** Called with the chosen match. The list closes after it. */
		onpick: (result: GeocodeResult) => void;
		placeholder?: string;
		class?: string;
	}

	let { onpick, placeholder = 'Adresas, miestas ar vietovė', class: className = '' }: Props = $props();

	let query = $state('');
	let searching = $state(false);
	let results = $state<GeocodeResult[] | null>(null);
	let failure = $state('');

	async function search(event: SubmitEvent) {
		event.preventDefault();
		const q = query.trim();
		if (!q) return;
		searching = true;
		failure = '';
		try {
			results = await geocode(q);
		} catch (e) {
			results = null;
			failure = errorMessage(e, 'Paieška nepavyko');
		} finally {
			searching = false;
		}
	}

	function choose(result: GeocodeResult) {
		results = null;
		query = '';
		onpick(result);
	}
</script>

<div class={className}>
	<form class="flex gap-2" onsubmit={search} role="search">
		<TextInput
			type="search"
			bind:value={query}
			{placeholder}
			aria-label="Ieškoti adreso"
			autocomplete="off"
			class="min-w-0 flex-1"
		/>
		<Button type="submit" loading={searching} disabled={!query.trim()}>Ieškoti</Button>
	</form>

	{#if failure}
		<p class="mt-2 text-sm text-status-error" role="alert">
			Paieška nepavyko: {failure}. Galite spustelėti žemėlapyje.
		</p>
	{:else if results && results.length === 0}
		<p class="mt-2 text-sm text-ink-muted" role="status">
			Nieko nerasta. Pabandykite tikslesnį adresą arba spustelėkite žemėlapyje.
		</p>
	{:else if results}
		<ul class="mt-2 divide-y divide-line overflow-hidden rounded-control border border-line bg-surface">
			{#each results as result}
				<li>
					<button
						type="button"
						class="flex min-h-10 w-full items-center px-3 py-2 text-left text-sm text-ink hover:bg-gray-50"
						onclick={() => choose(result)}
					>
						{result.display_name}
					</button>
				</li>
			{/each}
		</ul>
	{/if}
</div>
