/**
 * The "needs attention" indicator in the app header (see AttentionIndicator.svelte).
 *
 * It renders nothing while `count` is 0. The scans work that builds the needs-attention queue
 * sets it, for example after loading the queue:
 *
 *   import { attention } from '$lib/ui/attention.svelte';
 *   attention.count = queue.length;
 *
 * `href` is where the indicator links to; `label` is the accessible name (singular/plural is the
 * setter's job).
 */
class Attention {
	count = $state(0);
	href = $state('/scans');
	label = $state('Reikia dėmesio');
}

export const attention = new Attention();
