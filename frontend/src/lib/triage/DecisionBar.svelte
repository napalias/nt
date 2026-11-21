<script lang="ts">
	import { ActionBar, Button, cx } from '$lib/ui';
	import { KEY_HINTS } from './keys';
	import type { Decision } from './session.svelte';

	interface Props {
		hasNote: boolean;
		/** A city-level pin: "Nepatinka ši vieta" is refused, as on the list. */
		approximate: boolean;
		placing: boolean;
		/** "Atgal" is talking to the server: the buttons wait for it. */
		busy: boolean;
		ondecide: (decision: Decision) => void;
		onnote: () => void;
		onplace: () => void;
	}

	let { hasNote, approximate, placing, busy, ondecide, onnote, onplace }: Props = $props();

	// The three decisions share one width and one height; only "Patinka" is filled.
	const decision = 'max-sm:h-12 max-sm:flex-1 max-sm:text-base sm:w-36';
</script>

{#snippet key(letter: string, light = false)}
	<kbd
		aria-hidden="true"
		class={cx(
			'rounded border px-1 font-sans text-xs font-medium max-sm:hidden',
			light ? 'border-white/40 text-white/80' : 'border-line text-ink-subtle'
		)}>{letter}</kbd
	>
{/snippet}

<ActionBar>
	<div class="flex w-full flex-col gap-2 sm:flex-row-reverse sm:items-center sm:justify-between">
		<div class="flex gap-2">
			<Button
				class={decision}
				disabled={busy}
				aria-keyshortcuts="x"
				onclick={() => ondecide('reject')}
			>
				Atmesti {@render key(KEY_HINTS.reject)}
			</Button>
			<Button
				class={decision}
				disabled={busy}
				aria-keyshortcuts="s"
				onclick={() => ondecide('skip')}
			>
				Praleisti {@render key(KEY_HINTS.skip)}
			</Button>
			<Button
				variant="primary"
				class={decision}
				disabled={busy}
				aria-keyshortcuts="f"
				onclick={() => ondecide('like')}
			>
				Patinka {@render key(KEY_HINTS.like, true)}
			</Button>
		</div>
		<div class="flex gap-2 max-sm:[&>*]:flex-1">
			<Button variant="quiet" aria-keyshortcuts="n" onclick={onnote}>
				{hasNote ? 'Keisti pastabą' : 'Pastaba'}
				{@render key(KEY_HINTS.note)}
			</Button>
			<Button
				variant="quiet"
				loading={placing}
				disabled={approximate || busy}
				aria-keyshortcuts="v"
				title={approximate ? 'Vieta apytikslė, todėl zonos čia žymėti negalima.' : undefined}
				onclick={onplace}
			>
				Nepatinka ši vieta
				{@render key(KEY_HINTS.place)}
			</Button>
		</div>
	</div>
	<p class="hidden w-full text-xs text-ink-subtle sm:block">
		← → nuotraukos · Z arba Backspace: atgal ir atšaukti sprendimą · O: originalas
	</p>
	{#if approximate}
		<p class="w-full text-xs text-ink-subtle">Vieta apytikslė, todėl zonos čia žymėti negalima.</p>
	{/if}
</ActionBar>
