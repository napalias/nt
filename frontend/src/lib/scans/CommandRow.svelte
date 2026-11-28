<script lang="ts">
	/* A shell command, wrapped so all of it can be read, with its "Kopijuoti" button. */
	import { Button, toast } from '$lib/ui';

	interface Props {
		command: string;
		class?: string;
	}

	let { command, class: className = '' }: Props = $props();

	async function copy() {
		try {
			await navigator.clipboard.writeText(command);
			toast.success('Komanda nukopijuota');
		} catch {
			toast.error('Nepavyko nukopijuoti. Pažymėkite tekstą ir nukopijuokite rankiniu būdu.');
		}
	}
</script>

<div class="flex max-w-prose items-start gap-2 {className}">
	<!-- pre-wrap keeps the text exactly as given and wraps at its spaces; break-words splits a
	     word only when one flag or path is longer than the row. -->
	<code
		class="min-w-0 flex-1 whitespace-pre-wrap break-words rounded-control bg-gray-100 px-3 py-2 font-mono text-sm text-ink">{command}</code
	>
	<Button size="sm" class="shrink-0" onclick={copy}>Kopijuoti</Button>
</div>
