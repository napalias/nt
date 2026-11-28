<script lang="ts">
	import { onMount } from 'svelte';
	import { errorMessage } from '$lib/api/http';
	import {
		getKeywordRules,
		patchKeywordRule,
		rescoreKeywords,
		type KeywordRule
	} from '$lib/api/keywords';
	import RuleForm from '$lib/filters/RuleForm.svelte';
	import { formatWeight, weightTone } from '$lib/filters/weight';
	import {
		Badge,
		Button,
		Card,
		ConfirmDialog,
		EmptyState,
		ErrorNotice,
		PageHeader,
		Skeleton,
		UnsavedGuard,
		unsavedDialog,
		cx,
		formatNumber,
		plural,
		toast
	} from '$lib/ui';

	let rules = $state<KeywordRule[] | null>(null);
	let loadError = $state<unknown>(undefined);
	// 'new', a rule id being edited, or null when no form is open.
	let formFor = $state<'new' | number | null>(null);
	// True while the open rule form holds changes that are not saved (the form reports it).
	let formDirty = $state(false);
	let busy = $state<number[]>([]);
	let rescoring = $state(false);

	// Leaving the page, opening another form or closing this one with changes in it asks first.
	const guard = new UnsavedGuard(() => formFor !== null && formDirty);
	function openForm(target: 'new' | number) {
		guard.ask(() => {
			formDirty = false;
			formFor = target;
		});
	}
	// The form's own "Atšaukti" is the owner saying discard: no second question.
	function closeForm() {
		formDirty = false;
		formFor = null;
	}

	// Heaviest weight first, then by name, so the order stays steady after an edit.
	const sorted = (list: KeywordRule[]) =>
		[...list].sort((a, b) => b.weight - a.weight || a.label.localeCompare(b.label, 'lt'));

	const active = $derived((rules ?? []).filter((r) => r.is_active));
	const inactive = $derived((rules ?? []).filter((r) => !r.is_active));

	async function load() {
		loadError = undefined;
		try {
			rules = sorted(await getKeywordRules(true));
		} catch (e) {
			loadError = e;
		}
	}

	onMount(load);

	function saved(rule: KeywordRule) {
		const list = rules ?? [];
		const exists = list.some((r) => r.id === rule.id);
		rules = sorted(exists ? list.map((r) => (r.id === rule.id ? rule : r)) : [...list, rule]);
		formFor = null;
		toast.success(exists ? 'Taisyklė atnaujinta' : 'Taisyklė išsaugota');
	}

	async function setActive(rule: KeywordRule, isActive: boolean, announce = true) {
		busy = [...busy, rule.id];
		try {
			const updated = await patchKeywordRule(rule.id, { is_active: isActive });
			rules = sorted((rules ?? []).map((r) => (r.id === updated.id ? updated : r)));
			if (!isActive && announce) {
				toast.show(`Taisyklė „${rule.label}“ išjungta`, {
					actionLabel: 'Atšaukti',
					onaction: () => setActive(rule, true, false)
				});
			}
		} catch (e) {
			toast.error(errorMessage(e, isActive ? 'Nepavyko įjungti taisyklės' : 'Nepavyko išjungti taisyklės'));
		} finally {
			busy = busy.filter((id) => id !== rule.id);
		}
	}

	async function rescore() {
		rescoring = true;
		try {
			const r = await rescoreKeywords();
			toast.success(
				`Perskaičiuota: ${formatNumber(r.listings)} ${plural(r.listings, 'skelbimas', 'skelbimai', 'skelbimų')}, ` +
					`pasikeitė ${formatNumber(r.changed)}`
			);
		} catch (e) {
			toast.error(errorMessage(e, 'Nepavyko perskaičiuoti balų'));
		} finally {
			rescoring = false;
		}
	}

	// A rule can carry dozens of stems; the list shows the first few, the edit form all of them.
	const MAX_STEMS = 8;

	const countText = (n: number) => `${formatNumber(n)} ${plural(n, 'skelbimas', 'skelbimai', 'skelbimų')}`;
</script>

<svelte:head>
	<title>Raktažodžiai — NT Paieška</title>
</svelte:head>

<PageHeader
	title="Raktažodžiai"
	description="Skelbimo balas yra jį atitinkančių taisyklių svorių suma. Pagal balą galima rūšiuoti skelbimų sąrašą."
>
	{#snippet actions()}
		<Button variant="quiet" icon="refresh" loading={rescoring} onclick={rescore}>Perskaičiuoti</Button>
		{#if formFor === null}
			<Button variant="primary" icon="plus" onclick={() => openForm('new')}>Nauja taisyklė</Button>
		{/if}
	{/snippet}
</PageHeader>

{#snippet ruleRow(rule: KeywordRule, off: boolean)}
	<li class="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:gap-5 sm:p-5">
		<div class="flex min-w-0 flex-1 items-start gap-4 sm:items-center">
			<span
				class={cx('w-12 shrink-0 text-2xl font-semibold tabular-nums', off ? 'text-ink-subtle' : weightTone(rule.weight))}
			>
				{formatWeight(rule.weight)}
			</span>
			<div class="min-w-0 flex-1">
				<h3 class={cx('break-words text-base font-semibold', off ? 'text-ink-muted' : 'text-ink')}>{rule.label}</h3>
				<ul class="mt-1.5 flex flex-wrap gap-1.5" aria-label="Kamienai">
					{#each rule.terms.slice(0, MAX_STEMS) as term (term)}
						<li><Badge>{term}</Badge></li>
					{/each}
					{#if rule.terms.length > MAX_STEMS}
						<li class="self-center text-xs text-ink-subtle">ir dar {rule.terms.length - MAX_STEMS}</li>
					{/if}
				</ul>
				{#if !off}
					<p class="mt-2 text-sm tabular-nums text-ink-muted">{countText(rule.match_count)} dabar</p>
				{/if}
			</div>
		</div>
		<div class="flex shrink-0 flex-wrap items-center gap-2">
			{#if off}
				<Button loading={busy.includes(rule.id)} onclick={() => setActive(rule, true)}>Įjungti</Button>
			{/if}
			<Button variant="quiet" onclick={() => openForm(rule.id)}>Redaguoti</Button>
			{#if !off}
				<Button variant="quiet" loading={busy.includes(rule.id)} onclick={() => setActive(rule, false)}>Išjungti</Button>
			{/if}
		</div>
	</li>
{/snippet}

<div class="page-container flex flex-col gap-8 pb-12">
	{#if formFor === 'new'}
		<Card class="max-w-2xl">
			<RuleForm onsaved={saved} oncancel={closeForm} bind:dirty={formDirty} />
		</Card>
	{/if}

	{#if loadError}
		<ErrorNotice title="Nepavyko užkrauti taisyklių" error={loadError} onretry={load} />
	{:else if !rules}
		<Card padding="none">
			<ul class="divide-y divide-line" aria-label="Kraunama">
				{#each [0, 1, 2] as i (i)}
					<li class="flex flex-col gap-3 p-4 sm:p-5">
						<Skeleton width="30%" />
						<Skeleton width="50%" />
					</li>
				{/each}
			</ul>
		</Card>
	{:else}
		{#if active.length}
			<section aria-label="Aktyvios taisyklės">
				<Card padding="none">
					<ul class="divide-y divide-line">
						{#each active as rule (rule.id)}
							{#if formFor === rule.id}
								<li class="p-4 sm:p-5">
									{#key rule.id}
										<RuleForm initial={rule} onsaved={saved} oncancel={closeForm} bind:dirty={formDirty} />
									{/key}
								</li>
							{:else}
								{@render ruleRow(rule, false)}
							{/if}
						{/each}
					</ul>
				</Card>
			</section>
		{:else if !inactive.length}
			{#if formFor !== 'new'}
				<EmptyState
					title="Dar nėra taisyklių"
					description="Taisyklė skiria balą skelbimams, kuriuose yra jos žodžių kamienų: pavyzdžiui, +2 už „mišk“ ir −3 už „kelio“."
				/>
			{/if}
		{:else}
			<p class="text-sm text-ink-muted">Visos taisyklės išjungtos.</p>
		{/if}

		{#if inactive.length}
			<section aria-labelledby="off-title" class="flex flex-col gap-3">
				<h2 id="off-title" class="text-lg font-semibold text-ink">Išjungtos</h2>
				<Card padding="none" muted>
					<ul class="divide-y divide-line">
						{#each inactive as rule (rule.id)}
							{#if formFor === rule.id}
								<li class="p-4 sm:p-5">
									{#key rule.id}
										<RuleForm initial={rule} onsaved={saved} oncancel={closeForm} bind:dirty={formDirty} />
									{/key}
								</li>
							{:else}
								{@render ruleRow(rule, true)}
							{/if}
						{/each}
					</ul>
				</Card>
			</section>
		{/if}
	{/if}
</div>

<ConfirmDialog bind:open={guard.open} {...unsavedDialog} onconfirm={guard.proceed} />
