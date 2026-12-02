<script lang="ts">
	import '../app.css';
	import { page } from '$app/stores';
	import { onMount } from 'svelte';
	import { getAttentionCount } from '$lib/api/scrapes';
	import { announceNewAttention } from '$lib/attentionNotify.svelte';
	import { macOnlyShown, onLanDevice } from '$lib/lan.svelte';
	import { AttentionIndicator, Icon, Toaster, attention, cx } from '$lib/ui';

	let { children } = $props();

	// Keep the header's needs-attention count current on every page: when the app opens, on each
	// navigation, and once a minute. A failed read leaves the last count (the /scans page itself
	// shows the error and a retry). Not on a phone of the home Wi-Fi: /scans is Mac-only.
	async function refreshAttention() {
		if (await onLanDevice()) return;
		try {
			attention.count = await getAttentionCount();
		} catch {
			/* keep the last count */
		}
		// A desktop notification for each new item, when the owner switched them on.
		await announceNewAttention();
	}

	onMount(() => {
		const timer = setInterval(refreshAttention, 60_000);
		return () => clearInterval(timer);
	});

	$effect(() => {
		$page.url.pathname;
		refreshAttention();
	});

	// /search is a full-screen map with its own controls: no app header there.
	const isSearchPage = $derived($page.url.pathname === '/search');

	// Primary: what the owner uses every visit.
	// "Eiga" is the short header label of the page titled "Mano eiga" (/progress): five long
	// labels would not fit a 390 px phone next to the attention pill and the menu button.
	const primary = [
		{ href: '/listings', label: 'Skelbimai' },
		{ href: '/triage', label: 'Peržiūra' },
		{ href: '/progress', label: 'Eiga' },
		{ href: '/map', label: 'Žemėlapis' }
	];

	// Secondary: setup and upkeep, kept quiet behind "Daugiau". Saved filters come first: they
	// are used often, just not on every visit.
	const secondary = [
		{
			heading: 'Paieškos nustatymai',
			links: [
				{ href: '/filters', label: 'Filtrai' },
				{ href: '/locations', label: 'Nemėgstamos vietos' },
				{ href: '/keywords', label: 'Raktažodžiai' },
				{ href: '/duplicates', label: 'Dublikatai' }
			]
		},
		{
			heading: 'Sistema',
			links: [
				{ href: '/activity', label: 'Veikla' },
				{ href: '/scans', label: 'Nuskaitymai' },
				{ href: '/sites', label: 'Svetainės' },
				{ href: '/settings', label: 'Nustatymai' }
			]
		},
		{
			heading: 'Ankstesni puslapiai',
			links: [
				{ href: '/', label: 'Pradžia' },
				{ href: '/finder', label: 'Atranka' },
				{ href: '/search', label: 'Paieška' },
				{ href: '/searches', label: 'Paieškos' },
				{ href: '/preferences', label: 'Prioritetai' }
			]
		}
	];

	let menuOpen = $state(false);
	let menuRoot = $state<HTMLElement>();

	function isActive(href: string): boolean {
		const path = $page.url.pathname;
		return href === '/' ? path === '/' : path === href || path.startsWith(href + '/');
	}

	// "Daugiau" is highlighted when the current page lives inside it.
	const secondaryActive = $derived(
		secondary.some((group) => group.links.some((link) => isActive(link.href)))
	);

	// Close the menu after navigating.
	$effect(() => {
		$page.url.pathname;
		menuOpen = false;
	});

	function onWindowClick(event: MouseEvent) {
		if (menuOpen && menuRoot && !menuRoot.contains(event.target as Node)) menuOpen = false;
	}

	function onWindowKeydown(event: KeyboardEvent) {
		if (event.key === 'Escape' && menuOpen) {
			menuOpen = false;
			menuRoot?.querySelector('button')?.focus();
		}
	}
</script>

<svelte:window onclick={onWindowClick} onkeydown={onWindowKeydown} />

{#if !isSearchPage}
	<a
		href="#content"
		class="sr-only z-50 rounded-control bg-surface px-3 py-2 text-sm font-medium text-ink shadow-overlay focus:not-sr-only focus:fixed focus:left-4 focus:top-4"
	>
		Pereiti prie turinio
	</a>

	<header class="sticky top-0 z-40 h-header border-b border-line bg-surface">
		<div class="page-container flex h-full items-center gap-1 sm:gap-6">
			<a href="/listings" class="shrink-0 text-base font-semibold tracking-tight text-ink">
				NT<span class="hidden sm:inline">&nbsp;Paieška</span>
			</a>

			<nav aria-label="Pagrindinė" class="flex h-full min-w-0 flex-1 items-stretch sm:gap-1">
				{#each primary as link (link.href)}
					<a
						href={link.href}
						aria-current={isActive(link.href) ? 'page' : undefined}
						class={cx(
							'relative inline-flex min-w-10 items-center justify-center px-1 text-xs font-medium transition-colors duration-150 sm:px-3 sm:text-sm',
							isActive(link.href) ? 'text-ink' : 'text-ink-muted hover:text-ink'
						)}
					>
						{link.label}
						{#if isActive(link.href)}
							<span class="absolute inset-x-1 bottom-0 h-0.5 rounded-full bg-brand-600 sm:inset-x-3"></span>
						{/if}
					</a>
				{/each}
			</nav>

			<!-- On a phone of the home Wi-Fi (lib/lan.svelte.ts) every page behind "Daugiau" is
			     Mac-only, and so is the needs-attention indicator: neither is shown there. -->
			{#if macOnlyShown()}
			<!-- Slot for the small "needs attention" indicator. It renders nothing until
			     `attention.count` (lib/ui/attention.svelte.ts) is above 0. -->
			<AttentionIndicator />

			<div bind:this={menuRoot} class="sm:relative">
				<button
					type="button"
					aria-expanded={menuOpen}
					aria-controls="more-nav"
					aria-label="Daugiau"
					onclick={() => (menuOpen = !menuOpen)}
					class={cx(
						'inline-flex h-10 min-w-10 items-center justify-center gap-1 rounded-control px-2 text-sm font-medium hover:bg-gray-100 hover:text-ink sm:px-2.5',
						secondaryActive || menuOpen ? 'text-ink' : 'text-ink-muted'
					)}
				>
					<span class="hidden sm:inline">Daugiau</span>
					<Icon name="menu" size={18} class="sm:hidden" />
					<Icon name="chevron-down" class="hidden sm:block" />
				</button>

				{#if menuOpen}
					<nav
						id="more-nav"
						aria-label="Daugiau"
						class="absolute inset-x-0 top-header z-50 max-h-[calc(100dvh-var(--header-h))] overflow-y-auto border-b border-line bg-surface p-3 shadow-overlay sm:inset-x-auto sm:right-0 sm:top-full sm:mt-2 sm:max-h-[80dvh] sm:w-64 sm:rounded-card sm:border"
					>
						{#each secondary as group, i (group.heading)}
							<p class={cx('px-3 pb-1 text-xs font-medium text-ink-subtle', i > 0 && 'mt-3 border-t border-line pt-3')}>
								{group.heading}
							</p>
							{#each group.links as link (link.href)}
								<a
									href={link.href}
									aria-current={isActive(link.href) ? 'page' : undefined}
									class={cx(
										'flex h-10 items-center rounded-control px-3 text-sm',
										isActive(link.href)
											? 'bg-brand-50 font-medium text-brand-800'
											: 'text-ink-muted hover:bg-gray-100 hover:text-ink'
									)}
								>
									{link.label}
								</a>
							{/each}
						{/each}
					</nav>
				{/if}
			</div>
			{/if}
		</div>
	</header>
{/if}

<div id="content">
	{@render children()}
</div>

<Toaster />
