<script lang="ts">
	import { getDiskStatus, type DiskStatus } from '$lib/api/system';
	import { cx, formatNumber, Icon } from '$lib/ui';

	interface Props {
		/** How often to look again, in minutes. Free space changes slowly. */
		refreshMinutes?: number;
		class?: string;
	}

	let { refreshMinutes = 5, class: className = '' }: Props = $props();

	let disk = $state<DiskStatus | undefined>(undefined);

	// Quiet by design: nothing while all is well, and nothing if the answer cannot be read
	// (a missing hint is no reason to show an error on a page that is about something else).
	$effect(() => {
		const controller = new AbortController();
		const look = async () => {
			try {
				disk = await getDiskStatus({ signal: controller.signal });
			} catch {
				// keep what is on screen
			}
		};
		look();
		const timer = setInterval(look, refreshMinutes * 60_000);
		return () => {
			controller.abort();
			clearInterval(timer);
		};
	});
</script>

{#if disk?.warning}
	<p
		role="status"
		class={cx(
			'flex items-start gap-2 rounded-card border border-status-warning-line bg-status-warning-soft px-3 py-2 text-sm text-ink',
			className
		)}
	>
		<Icon name="alert-triangle" size={16} class="mt-0.5 shrink-0 text-status-warning" />
		<span>
			Docker diske liko tik {formatNumber(disk.free_gb)} GB laisvos vietos (įspėjama žemiau
			{formatNumber(disk.threshold_gb)} GB): duomenų bazė pilname diske nebepriima įrašų.
		</span>
	</p>
{/if}
