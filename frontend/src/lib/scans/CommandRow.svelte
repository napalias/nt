<script lang="ts">
	/* A shell command on one scrollable line with its "Kopijuoti" button. */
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

<div class="flex max-w-prose items-center gap-2 {className}">
	<code
		class="min-w-0 flex-1 overflow-x-auto whitespace-nowrap rounded-control bg-gray-100 px-3 py-2 font-mono text-sm text-ink"
	>
		{command}
	</code>
	<Button size="sm" onclick={copy}>Kopijuoti</Button>
</div>
