/** Types shared by the UI primitives. */

/** The status vocabulary of the app. Same tone = same colour everywhere (see DESIGN.md). */
export type BadgeTone =
	| 'neutral'
	| 'new'
	| 'drop'
	| 'inactive'
	| 'hidden'
	| 'favourite'
	| 'warning'
	| 'error'
	| 'success';

export interface SelectOption {
	value: string;
	label: string;
	disabled?: boolean;
}

export interface SegmentOption {
	value: string;
	label: string;
	/** Count shown after the label, e.g. number of new ads. */
	count?: number | null;
}
