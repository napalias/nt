<script lang="ts">
	import { untrack } from 'svelte';
	import { ApiError, errorMessage } from '$lib/api/http';
	import {
		createKeywordRule,
		patchKeywordRule,
		previewKeywordTerms,
		type KeywordPreview,
		type KeywordRule
	} from '$lib/api/keywords';
	import { Button, ErrorNotice, Field, Skeleton, TagInput, TextInput, formatNumber, plural } from '$lib/ui';
	import WeightStepper from './WeightStepper.svelte';

	interface Props {
		/** The rule being edited; leave out for a new one. */
		initial?: KeywordRule;
		onsaved: (saved: KeywordRule) => void;
		oncancel: () => void;
		/** Bindable, read only: true while the form holds changes that are not saved. */
		dirty?: boolean;
	}

	let { initial, onsaved, oncancel, dirty = $bindable(false) }: Props = $props();

	const start = untrack(() => initial);

	let label = $state(start?.label ?? '');
	let terms = $state<string[]>([...(start?.terms ?? [])]);
	let weight = $state(start?.weight ?? 1);

	// The form as it was handed over, to tell whether the owner changed anything.
	const asText = () => JSON.stringify([label.trim(), terms, weight]);
	const baseline = untrack(asText);
	$effect(() => {
		dirty = asText() !== baseline;
	});

	type Slot = 'label' | 'terms' | 'weight' | 'general';
	let errors = $state<Partial<Record<Slot, string>>>({});
	let saving = $state(false);

	// An error stays until its field is touched again, then goes away on its own.
	function clearWhenChanged(slot: Slot, ...watched: unknown[]) {
		void watched;
		untrack(() => {
			if (errors[slot] !== undefined) delete errors[slot];
		});
	}
	$effect(() => clearWhenChanged('label', label));
	$effect(() => clearWhenChanged('terms', [...terms]));
	$effect(() => clearWhenChanged('weight', weight));

	// --- Live preview: how many active ads the stems match, before anything is saved ---
	let preview = $state<KeywordPreview | null>(null);
	let previewing = $state(false);
	let previewError = $state('');

	$effect(() => {
		const current = [...terms];
		if (!current.length) {
			preview = null;
			previewError = '';
			previewing = false;
			return;
		}
		previewing = true;
		const controller = new AbortController();
		const timer = setTimeout(async () => {
			try {
				const result = await previewKeywordTerms(current, { signal: controller.signal });
				preview = result;
				previewError = '';
			} catch (e) {
				if (e instanceof DOMException && e.name === 'AbortError') return;
				preview = null;
				previewError = errorMessage(e, 'Nepavyko suskaičiuoti');
			} finally {
				if (!controller.signal.aborted) previewing = false;
			}
		}, 350);
		return () => {
			clearTimeout(timer);
			controller.abort();
		};
	});

	const SHOWN_SAMPLES = 5;

	// --- Save ---

	/** Put a 422 on the field it is about; the duplicate-label message names the label. */
	function mapErrors(e: ApiError): Partial<Record<Slot, string>> {
		const out: Partial<Record<Slot, string>> = {};
		const put = (slot: Slot, msg: string) => {
			out[slot] = out[slot] ? `${out[slot]}; ${msg}` : msg;
		};
		const detail = e.body && typeof e.body === 'object' && 'detail' in e.body ? (e.body as { detail: unknown }).detail : e.detail;
		if (Array.isArray(detail)) {
			for (const item of detail) {
				const loc = (item && typeof item === 'object' && 'loc' in item ? (item as { loc: unknown[] }).loc : []) ?? [];
				const msg = item && typeof item === 'object' && 'msg' in item ? String((item as { msg: unknown }).msg) : String(item);
				const field = [...loc].reverse().find((l) => l === 'label' || l === 'terms' || l === 'weight') as Slot | undefined;
				put(field ?? 'general', msg);
			}
		} else {
			const text = String(detail);
			put(/pavadinim/i.test(text) ? 'label' : 'general', text);
		}
		return out;
	}

	async function save(event: SubmitEvent) {
		event.preventDefault();
		const body = { label: label.trim(), terms, weight, is_active: initial?.is_active ?? true };
		const problems: typeof errors = {};
		if (!body.label) problems.label = 'Įveskite taisyklės pavadinimą';
		if (!body.terms.length) problems.terms = 'Pridėkite bent vieną žodžio kamieną';
		errors = problems;
		if (Object.keys(problems).length) return;

		saving = true;
		try {
			const saved = initial ? await patchKeywordRule(initial.id, body) : await createKeywordRule(body);
			onsaved(saved);
		} catch (e) {
			errors = e instanceof ApiError && e.status === 422 ? mapErrors(e) : { general: errorMessage(e, 'Nepavyko išsaugoti taisyklės') };
		} finally {
			saving = false;
		}
	}
</script>

<form onsubmit={save} novalidate class="flex flex-col gap-5">
		<h2 class="text-lg font-semibold text-ink">{initial ? 'Redaguoti taisyklę' : 'Nauja taisyklė'}</h2>

		<Field label="Pavadinimas" required error={errors.label}>
			{#snippet children(a)}
				<TextInput {...a} bind:value={label} maxlength={100} placeholder="Pvz. Miškas šalia" autocomplete="off" />
			{/snippet}
		</Field>

		<Field
			label="Žodžių kamienai"
			required
			hint="Pakanka žodžio pradžios, be diakritikų: „mišk“ randa miškas, miško, miške. Taisyklė veikia, jei skelbime yra bent vienas iš kamienų."
			error={errors.terms}
		>
			{#snippet children(a)}
				<TagInput {...a} bind:value={terms} minLength={3} maxLength={60} maxItems={30} placeholder="Pvz. mišk, ežer" />
			{/snippet}
		</Field>

		<div class="flex flex-col gap-1.5" aria-live="polite">
			{#if !terms.length}
				<p class="text-sm text-ink-subtle">Pridėjus kamienus, čia matysite, kiek skelbimų jie atitinka.</p>
			{:else if previewError}
				<ErrorNotice title="Nepavyko suskaičiuoti atitikmenų" message={previewError} />
			{:else if preview}
				<p class="text-sm text-ink {previewing ? 'opacity-60' : ''}">
					Atitinka <strong class="font-semibold tabular-nums">{formatNumber(preview.count)}</strong>
					{plural(preview.count, 'skelbimą', 'skelbimus', 'skelbimų')}
				</p>
				{#if preview.samples.length}
					<ul class="flex flex-col gap-1 text-sm text-ink-muted {previewing ? 'opacity-60' : ''}">
						{#each preview.samples.slice(0, SHOWN_SAMPLES) as s (s.id)}
							<li class="truncate">{s.title}</li>
						{/each}
						{#if preview.count > SHOWN_SAMPLES}
							<li class="text-ink-subtle">ir kiti</li>
						{/if}
					</ul>
				{:else}
					<p class="text-sm text-ink-muted">Nė vienas aktyvus skelbimas neatitinka. Pabandykite trumpesnį kamieną.</p>
				{/if}
			{:else}
				<Skeleton width="40%" />
			{/if}
		</div>

		<Field
			label="Svoris"
			hint="Teigiamas svoris kelia atitinkantį skelbimą aukščiau, neigiamas nuleidžia."
			error={errors.weight}
		>
			{#snippet children(a)}
				<div id={a.id} aria-describedby={a['aria-describedby']}><WeightStepper bind:value={weight} /></div>
			{/snippet}
		</Field>

		{#if errors.general}
			<ErrorNotice title="Nepavyko išsaugoti taisyklės" message={errors.general} />
		{/if}

		<div class="flex flex-wrap items-center justify-end gap-3 border-t border-line pt-4">
			<Button variant="quiet" onclick={oncancel} disabled={saving}>Atšaukti</Button>
			<Button variant="primary" type="submit" loading={saving}>{initial ? 'Išsaugoti pakeitimus' : 'Išsaugoti taisyklę'}</Button>
		</div>
</form>
