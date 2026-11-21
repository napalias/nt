<script lang="ts">
	import { onMount } from 'svelte';
	import {
		getClusters,
		removeFromCluster,
		sendVerdict,
		type ClusterMember,
		type DedupCluster
	} from '$lib/api/dedup';
	import { errorMessage } from '$lib/api/http';
	import {
		Badge,
		Button,
		Card,
		ConfirmDialog,
		EmptyState,
		ErrorNotice,
		Icon,
		Skeleton,
		formatArea,
		formatDate,
		formatPlot,
		formatPrice,
		plural,
		toast
	} from '$lib/ui';
	import { sourceLabel } from './labels';
	import { evidenceLine, methodLabel } from './reasons';

	/** Groups per page; "Rodyti daugiau" fetches the next page. */
	const PAGE_SIZE = 20;

	let clusters = $state<DedupCluster[]>([]);
	let loading = $state(true);
	let loadError = $state<unknown>(undefined);
	let hasMore = $state(false);
	let loadingMore = $state(false);
	let moreError = $state<unknown>(undefined);
	/** The member whose "Atskirti" is running. */
	let separating = $state<number | null>(null);

	async function load() {
		loading = true;
		loadError = undefined;
		try {
			const batch = await getClusters({ limit: PAGE_SIZE, offset: 0 });
			clusters = batch;
			hasMore = batch.length === PAGE_SIZE;
		} catch (e) {
			loadError = e;
		} finally {
			loading = false;
		}
	}

	async function more() {
		loadingMore = true;
		moreError = undefined;
		try {
			const batch = await getClusters({ limit: PAGE_SIZE, offset: clusters.length });
			const known = new Set(clusters.map((c) => c.id));
			clusters = [...clusters, ...batch.filter((c) => !known.has(c.id))];
			hasMore = batch.length === PAGE_SIZE;
		} catch (e) {
			moreError = e;
		} finally {
			loadingMore = false;
		}
	}

	onMount(load);

	/**
	 * "Atskirti" records the ad as different from every other member. Putting it back means
	 * recording "same" against each of them, and the server refuses that while two or more
	 * members remain (it would join an ad with a member it was just marked different from). So
	 * a group of two can be undone with a toast; a bigger group asks first, because it cannot.
	 */
	const reversible = (cluster: DedupCluster) => cluster.members.length === 2;

	let confirmTarget = $state<{ cluster: DedupCluster; member: ClusterMember } | null>(null);
	let confirmOpen = $state(false);

	function ask(cluster: DedupCluster, member: ClusterMember) {
		if (reversible(cluster)) {
			separate(cluster, member).catch((e) => toast.error(`Nepavyko atskirti: ${errorMessage(e)}`));
		} else {
			confirmTarget = { cluster, member };
			confirmOpen = true;
		}
	}

	async function separate(cluster: DedupCluster, member: ClusterMember) {
		separating = member.id;
		try {
			const updated = await removeFromCluster(cluster.id, member.id);
			// A group left with one ad is not a group any more; the list hides it.
			clusters =
				updated.members.length >= 2
					? clusters.map((c) => (c.id === updated.id ? updated : c))
					: clusters.filter((c) => c.id !== updated.id);
			const message = `Atskirta: ${sourceLabel(member.source)}. Skelbimas ištrintas nebuvo.`;
			if (updated.members.length === 1) {
				toast.show(message, { actionLabel: 'Atšaukti', onaction: () => void rejoin(updated.members, member) });
			} else {
				toast.show(message);
			}
		} finally {
			separating = null;
		}
	}

	/** Undo of "Atskirti": the ad is recorded as the same property as each member it was taken from. */
	async function rejoin(rest: ClusterMember[], member: ClusterMember) {
		try {
			for (const other of rest) await sendVerdict(other.id, member.id, 'same');
			toast.success(`Grąžinta į grupę: ${sourceLabel(member.source)}`);
		} catch (e) {
			toast.error(`Nepavyko grąžinti: ${errorMessage(e)}`);
		}
		await load();
	}

	const facts = (m: ClusterMember) =>
		[
			m.price !== null ? formatPrice(m.price) : '',
			m.area_sqm ? formatArea(m.area_sqm) : '',
			m.plot_area_ares ? `${formatPlot(m.plot_area_ares)} sklypas` : '',
			m.rooms ? `${m.rooms} kamb.` : ''
		].filter(Boolean);

	const place = (m: ClusterMember) =>
		[m.address_raw, m.city].filter((p, i, all) => p && all.indexOf(p) === i).join(', ');
</script>

<h2 class="text-lg font-semibold text-ink">Sujungti objektai</h2>
<p class="mb-4 mt-1 max-w-prose text-sm text-ink-muted">
	Skelbimai, kurie laikomi tuo pačiu objektu. „Atskirti“ išima vieną skelbimą iš grupės ir įrašo, kad tai kitas objektas.
</p>

{#if loadError}
	<ErrorNotice title="Nepavyko užkrauti sujungtų objektų" error={loadError} onretry={load} />
{:else if loading}
	<div class="flex flex-col gap-4" aria-busy="true">
		<Skeleton variant="block" height="11rem" />
		<Skeleton variant="block" height="11rem" />
	</div>
{:else if clusters.length === 0}
	<EmptyState
		title="Dar nėra sujungtų objektų"
		description="Kai tas pats objektas rastas keliuose portaluose ir palyginimas tuo įsitikina, skelbimai atsiranda čia, po vieną grupę."
	/>
{:else}
	<ul class="flex flex-col gap-4">
		{#each clusters as cluster (cluster.id)}
			{@const why = evidenceLine(cluster.signals)}
			<li>
				<Card as="div" class="flex flex-col gap-3">
					<div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
						<h3 class="text-base font-semibold text-ink">
							<span class="tabular-nums">{cluster.members.length}</span>
							{plural(cluster.members.length, 'skelbimas', 'skelbimai', 'skelbimų')} apie tą patį objektą
						</h3>
						<p class="text-sm text-ink-muted">
							{methodLabel(cluster.method)}<span class="text-ink-subtle">, {formatDate(cluster.updated_at)}</span>
						</p>
					</div>
					{#if why}
						<p class="max-w-prose text-sm text-ink-muted">{why}</p>
					{:else if cluster.reasoning.trim()}
						<p class="line-clamp-3 max-w-prose text-sm text-ink-muted">{cluster.reasoning.trim()}</p>
					{/if}

					<ul class="flex flex-col border-t border-line">
						{#each cluster.members as member (member.id)}
							<li class="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-line py-3 last:border-b-0 last:pb-0">
								<div class="min-w-0 flex-1 basis-64">
									<div class="flex flex-wrap items-center gap-1.5">
										<span class="text-sm font-medium text-ink">{sourceLabel(member.source)}</span>
										{#if member.is_canonical}<Badge>Pagrindinis</Badge>{/if}
										{#if !member.is_active}<Badge tone="inactive">Neaktualus</Badge>{/if}
									</div>
									<a
										href={member.source_url}
										target="_blank"
										rel="noopener noreferrer"
										class="mt-1 inline-flex max-w-full items-center gap-1 text-sm text-brand-700 underline-offset-2 hover:underline"
									>
										<span class="truncate">{member.title}</span><Icon name="external-link" size={14} class="shrink-0" />
									</a>
									{#if facts(member).length}
										<p class="text-sm tabular-nums text-ink-muted">{facts(member).join(' · ')}</p>
									{/if}
									{#if place(member)}<p class="text-sm text-ink-subtle">{place(member)}</p>{/if}
								</div>
								<Button
									variant="quiet"
									class="max-sm:-ml-4"
									loading={separating === member.id}
									disabled={separating !== null}
									onclick={() => ask(cluster, member)}
								>
									Atskirti
								</Button>
							</li>
						{/each}
					</ul>
				</Card>
			</li>
		{/each}
	</ul>

	<div class="mt-4 flex flex-col items-center gap-3">
		{#if moreError}
			<ErrorNotice title="Nepavyko užkrauti daugiau grupių" error={moreError} onretry={more} class="w-full" />
		{:else if hasMore}
			<Button loading={loadingMore} onclick={more}>Rodyti daugiau</Button>
		{:else}
			<p class="text-sm text-ink-subtle">Rodomos visos grupės ({clusters.length}).</p>
		{/if}
	</div>
{/if}

<ConfirmDialog
	bind:open={confirmOpen}
	title="Atskirti šį skelbimą?"
	message="{confirmTarget ? sourceLabel(confirmTarget.member.source) : 'Šis skelbimas'} bus laikomas kitu objektu nei likusieji grupės skelbimai. Skelbimas nebus ištrintas, bet šio sprendimo atšaukti nebus galima."
	confirmLabel="Atskirti"
	onconfirm={async () => {
		if (confirmTarget) await separate(confirmTarget.cluster, confirmTarget.member);
	}}
/>
