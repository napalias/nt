<script lang="ts">
	import { errorMessage } from '$lib/api/http';
	import { Button, Dialog, Field, toast } from '$lib/ui';

	interface Props {
		open?: boolean;
		/** The ad's title, shown as the description so the owner knows which ad this note is for. */
		title: string;
		/** The saved note when the dialog opens. */
		note: string;
		/** Save the text. Throw to keep the dialog open and show the error inside it. */
		onsave: (note: string) => Promise<void>;
	}

	let { open = $bindable(false), title, note, onsave }: Props = $props();

	let text = $state('');
	let saving = $state(false);
	let error = $state('');

	// Each time it opens, start from the saved note.
	$effect(() => {
		if (open) {
			text = note;
			error = '';
		}
	});

	async function save() {
		saving = true;
		error = '';
		try {
			await onsave(text.trim());
			toast.success(text.trim() ? 'Pastaba išsaugota' : 'Pastaba pašalinta');
			open = false;
		} catch (e) {
			error = errorMessage(e, 'Nepavyko išsaugoti pastabos');
		} finally {
			saving = false;
		}
	}
</script>

<Dialog bind:open title="Pastaba" description={title}>
	<Field label="Jūsų pastaba" hint="Ją matote tik jūs. Palikus tuščią, pastaba bus pašalinta." {error}>
		{#snippet children(a)}
			<textarea
				id={a.id}
				aria-describedby={a['aria-describedby']}
				aria-invalid={a.invalid || undefined}
				bind:value={text}
				rows="6"
				maxlength="5000"
				placeholder="pvz. paskambinti pirmadienį, patikrinti kelią iki sklypo"
				class="control h-auto min-h-32 resize-y py-2 leading-relaxed"
			></textarea>
		{/snippet}
	</Field>
	{#snippet actions()}
		<Button variant="quiet" onclick={() => (open = false)}>Atšaukti</Button>
		<Button variant="primary" loading={saving} onclick={save}>Išsaugoti</Button>
	{/snippet}
</Dialog>
