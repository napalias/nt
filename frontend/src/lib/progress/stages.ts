/**
 * The stages of the progress board, in board order. The API owns the label of a saved stage
 * (`stage_label`); this list exists for what the API cannot say before a stage is set: the
 * empty column headers and the options of the stage select.
 */
import type { components } from '$lib/api/schema';

export type StageValue = components['schemas']['Stage'];

export const STAGES: { value: StageValue; label: string }[] = [
	{ value: 'call', label: 'Skambinti' },
	{ value: 'viewing_planned', label: 'Suplanuota apžiūra' },
	{ value: 'viewed', label: 'Apžiūrėta' },
	{ value: 'negotiating', label: 'Derybos' },
	{ value: 'rejected', label: 'Atmesta' }
];

export const isStage = (value: string): value is StageValue =>
	STAGES.some((stage) => stage.value === value);
