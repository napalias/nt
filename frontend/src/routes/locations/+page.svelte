<script lang="ts">
	import { EmptyState, PageHeader } from '$lib/ui';
</script>

<svelte:head>
	<title>Nemėgstamos vietos — NT Paieška</title>
</svelte:head>

<PageHeader title="Nemėgstamos vietos" description="Vietos, kurių nenorite matyti sąraše." />

<div class="page-container">
	<EmptyState title="Skyrius dar kuriamas" description="Jis atsiras čia, kai bus paruoštas." />
</div>
