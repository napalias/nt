<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import Icon from './Icon.svelte';
	import { cx } from './cx';

	interface Props extends Omit<HTMLInputAttributes, 'value' | 'class' | 'type' | 'minlength' | 'maxlength'> {
		/** The tags. Bind it: `<TagInput bind:value={words} />`. */
		value?: string[];
		/** Shorter words are refused with a hint under the field. */
		minLength?: number;
		/** Longer words are refused with a hint under the field. */
		maxLength?: number;
		/** Stops adding at this many tags. */
		maxItems?: number;
		/** Red border and aria-invalid. `Field` passes this for you. */
		invalid?: boolean;
		/** Accessible name of the remove button, given the tag: "Pašalinti „miškas“". */
		removeLabel?: (tag: string) => string;
		class?: string;
	}

	let {
		value = $bindable([]),
		minLength = 1,
		maxLength = 50,
		maxItems = 20,
		invalid = false,
		removeLabel = (tag: string) => `Pašalinti „${tag}“`,
		placeholder = 'Rašykite ir spauskite Enter',
		class: className = '',
		...rest
	}: Props = $props();

	let draft = $state('');
	let problem = $state('');
	let input: HTMLInputElement | undefined = $state();

	/** Words are separated by comma, semicolon or space, so a pasted list becomes several tags. */
	function commit(raw: string) {
		problem = '';
		const words = raw
			.split(/[,;\s]+/)
			.map((w) => w.trim())
			.filter(Boolean);
		const next = [...value];
		for (const word of words) {
			if (word.length < minLength) {
				problem = `„${word}“ per trumpas: bent ${minLength} raidės`;
				continue;
			}
			if (word.length > maxLength) {
				problem = `„${word.slice(0, 12)}…“ per ilgas: daugiausia ${maxLength} raidžių`;
				continue;
			}
			if (next.some((t) => t.toLowerCase() === word.toLowerCase())) continue;
			if (next.length >= maxItems) {
				problem = `Daugiausia ${maxItems} žodžių`;
				break;
			}
			next.push(word);
		}
		if (next.length !== value.length) value = next;
		// Keep a refused word in the box so it can be fixed instead of retyped.
		draft = problem ? words.filter((w) => w.length < minLength || w.length > maxLength).join(' ') : '';
	}

	function remove(index: number) {
		problem = '';
		value = value.filter((_, i) => i !== index);
		input?.focus();
	}

	function onkeydown(event: KeyboardEvent) {
		if (event.key === 'Enter' || event.key === ',' || event.key === ';') {
			if (draft.trim()) {
				event.preventDefault();
				commit(draft);
			} else if (event.key === 'Enter') {
				// An empty Enter in a form must not submit it from inside the tag box.
				event.preventDefault();
			}
		} else if (event.key === 'Backspace' && !draft && value.length) {
			value = value.slice(0, -1);
		}
	}

	function onpaste(event: ClipboardEvent) {
		const text = event.clipboardData?.getData('text') ?? '';
		if (/[,;\s]/.test(text.trim())) {
			event.preventDefault();
			commit(`${draft} ${text}`);
		}
	}
</script>

<div>
	<div
		class={cx(
			'flex min-h-10 w-full flex-wrap items-center gap-1.5 rounded-control border bg-surface px-2 py-1 has-[input:focus-visible]:outline has-[input:focus-visible]:outline-2 has-[input:focus-visible]:outline-offset-2 has-[input:focus-visible]:outline-brand-500',
			invalid ? 'border-status-error' : 'border-line-strong',
			className
		)}
	>
		{#each value as tag, i (tag)}
			<span class="inline-flex h-8 items-center gap-0.5 rounded-full bg-brand-50 pl-3 text-sm font-medium text-brand-800">
				{tag}
				<button
					type="button"
					class="flex h-8 w-8 items-center justify-center rounded-full text-brand-700 transition-colors duration-150 hover:bg-brand-100 hover:text-brand-900"
					aria-label={removeLabel(tag)}
					onclick={() => remove(i)}
				>
					<Icon name="x" size={14} />
				</button>
			</span>
		{/each}
		<input
			bind:this={input}
			bind:value={draft}
			type="text"
			autocomplete="off"
			autocapitalize="off"
			spellcheck="false"
			placeholder={value.length ? '' : placeholder}
			aria-invalid={invalid || undefined}
			class="h-8 min-w-[8rem] flex-1 bg-transparent px-1 text-sm text-ink outline-none placeholder:text-ink-subtle"
			{onkeydown}
			{onpaste}
			onblur={() => draft.trim() && commit(draft)}
			{...rest}
		/>
	</div>
	{#if problem}
		<p class="mt-1.5 text-xs text-status-error" role="status">{problem}</p>
	{/if}
</div>
