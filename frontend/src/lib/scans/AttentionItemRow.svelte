<script lang="ts">
	import {
		dismissAttentionItem,
		resolveAttentionItem,
		type AttentionItem
	} from '$lib/api/scrapes';
	import { ApiError, errorMessage } from '$lib/api/http';
	import { Badge, Button, ConfirmDialog, formatRelativeDate, toast } from '$lib/ui';
	import { formatDateTime } from './time';

	interface Props {
		item: AttentionItem;
		now: Date;
		runHref: (spider: string, runId: number) => string;
		/** Called after the item was closed (or turned out to be closed already): reload the lists. */
		onchanged: () => void;
	}

	let { item, now, runHref, onchanged }: Props = $props();

	let resolving = $state(false);
	let confirmDismiss = $state(false);

	// "1. Do this\n2. Then that" renders as a numbered list; anything else as plain lines.
	const lines = $derived(item.what_to_do.split('\n').filter((l) => l.trim()));
	const numbered = $derived(lines.length > 0 && lines.every((l) => /^\d+\.\s/.test(l)));

	/** The item was closed meanwhile (409): say so, and refresh. */
	function alreadyClosed(e: unknown): boolean {
		if (e instanceof ApiError && e.status === 409) {
			toast.error(`${item.source_label}: jau sutvarkyta.`);
			onchanged();
			return true;
		}
		return false;
	}

	async function resolve() {
		resolving = true;
		try {
			await resolveAttentionItem(item.id);
			toast.success(
				`${item.source_label}: pažymėta kaip sutvarkyta. Paleistas naujas nuskaitymas.`
			);
			onchanged();
		} catch (e) {
			if (!alreadyClosed(e)) toast.error(`Nepavyko pažymėti: ${errorMessage(e)}`);
		} finally {
			resolving = false;
		}
	}

	async function dismiss() {
		try {
			await dismissAttentionItem(item.id);
		} catch (e) {
			if (alreadyClosed(e)) return; // closes the dialog: the item is gone
			throw e; // the dialog shows it and stays open
		}
		toast.success(`${item.source_label}: atmesta. Nuskaitymas nepaleistas.`);
		onchanged();
	}

	async function copy(text: string) {
		try {
			await navigator.clipboard.writeText(text);
			toast.success('Komanda nukopijuota');
		} catch {
			toast.error('Nepavyko nukopijuoti. Pažymėkite tekstą ir nukopijuokite rankiniu būdu.');
		}
	}
</script>

<li class="flex flex-col gap-4 p-4 sm:p-5">
	<div class="min-w-0">
		<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
			<h3 class="text-base font-medium text-ink">{item.source_label}</h3>
			<Badge tone="error">{item.kind_label}</Badge>
		</div>
		{#if item.message}
			<p class="mt-2 max-w-prose break-words text-sm text-ink-muted">{item.message}</p>
		{/if}

		{#if numbered}
			<ol class="mt-3 max-w-prose list-decimal space-y-1 pl-5 text-sm text-ink">
				{#each lines as line, i (i)}
					<li>{line.replace(/^\d+\.\s+/, '')}</li>
				{/each}
			</ol>
		{:else}
			<div class="mt-3 max-w-prose space-y-1 text-sm text-ink">
				{#each lines as line, i (i)}
					<p>{line}</p>
				{/each}
			</div>
		{/if}

		{#if item.session_command}
			<div class="mt-3 flex max-w-prose items-center gap-2">
				<code
					class="min-w-0 flex-1 overflow-x-auto whitespace-nowrap rounded-control bg-gray-100 px-3 py-2 font-mono text-sm text-ink"
				>
					{item.session_command}
				</code>
				<Button size="sm" onclick={() => copy(item.session_command ?? '')}>Kopijuoti</Button>
			</div>
		{/if}
		{#if item.session_url}
			<!-- The live browser on /activity shows the source's profile, opened at the blocked page. -->
			<p class="mt-3 text-sm">
				<a
					href="/activity"
					class="font-medium text-brand-700 underline-offset-2 hover:underline"
				>
					Spręsti gyvoje naršyklėje (Veikla)
				</a>
			</p>
		{/if}

		<p class="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-muted">
			<span title={formatDateTime(item.created_at)}>
				Atsirado {formatRelativeDate(item.created_at, now)}
			</span>
			<span title={formatDateTime(item.notified_at)}>
				{#if item.notified_at}
					Pranešta {formatRelativeDate(item.notified_at, now)}
				{:else}
					Dar nepranešta
				{/if}
			</span>
			{#if item.scrape_run_id}
				<a
					href={runHref(item.spider, item.scrape_run_id)}
					class="text-brand-700 underline-offset-2 hover:underline"
				>
					Nuskaitymas Nr. {item.scrape_run_id}
				</a>
			{/if}
		</p>
	</div>

	<!-- Resolve queues a new scan; dismiss queues nothing. -->
	<div class="flex flex-wrap items-center gap-2">
		<Button loading={resolving} onclick={resolve}>Sutvarkyta, tęsti skenavimą</Button>
		<Button variant="quiet" disabled={resolving} onclick={() => (confirmDismiss = true)}>
			Atmesti
		</Button>
	</div>

	<ConfirmDialog
		bind:open={confirmDismiss}
		title="Atmesti šį įspėjimą?"
		message="Nuskaitymas nebus paleistas. Įspėjimas liks sąraše „Sutvarkyta ir atmesta“."
		confirmLabel="Atmesti"
		onconfirm={dismiss}
	/>
</li>
