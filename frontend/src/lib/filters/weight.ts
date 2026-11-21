/** Helpers for keyword rule weights: the signed text and the colour class that go with it. */
import { formatNumber } from '$lib/ui/format';

/** +2, −1, 0 (a real minus sign, so the sign is as wide as the plus). */
export function formatWeight(weight: number): string {
	if (weight > 0) return `+${formatNumber(weight)}`;
	if (weight < 0) return `−${formatNumber(Math.abs(weight))}`;
	return '0';
}

/** Green for a rule that lifts an ad, red for one that sinks it, grey for a rule that does nothing. */
export function weightTone(weight: number): string {
	if (weight > 0) return 'text-status-success';
	if (weight < 0) return 'text-status-error';
	return 'text-ink-subtle';
}
