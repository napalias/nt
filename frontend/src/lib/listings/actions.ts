/**
 * What the owner does to an ad, shared by the list and the detail page: favourite, note and
 * "Nepatinka ši vieta". Each function talks to the API and reports failures as toasts (or
 * throws, where a dialog wants to show the error itself). Nothing here deletes anything:
 * undo is `is_active: false` on the disliked location.
 */
import {
	createDislikedLocation,
	patchDislikedLocation,
	setMark,
	type DislikedLocation,
	type FeedListing,
	type Mark
} from '$lib/api/app';
import { errorMessage } from '$lib/api/http';
import { isStage } from '$lib/progress/stages';
import { plural, toast } from '$lib/ui';
import { distanceM } from '$lib/geo';

type Apply = (patch: Partial<FeedListing>) => void;

/** Flip the favourite star at once; put it back and say so when the server refuses. */
export async function toggleFavourite(item: FeedListing, apply: Apply): Promise<void> {
	const next = !item.is_favourite;
	apply({ is_favourite: next });
	try {
		await setMark(item.id, { is_favourite: next });
	} catch (e) {
		apply({ is_favourite: !next });
		toast.error(`Nepavyko pakeisti mėgstamo: ${errorMessage(e)}`);
	}
}

/** Save the note. Throws on failure so the dialog can show the error and stay open. */
export async function saveNote(item: FeedListing, note: string, apply: Apply): Promise<void> {
	const mark = await setMark(item.id, { note });
	apply({ note: mark.note });
}

/**
 * "Atmesti": give the property the stage rejected, which takes it off every tab but
 * "Atmesta" (on all its portals: marks are the property's). With `restore`, the stage is
 * cleared and the property comes back. The toast's "Atšaukti" puts the previous stage back.
 * `onsaved` gets each saved mark, so the page can drop or return the card.
 */
export async function setRejected(
	item: FeedListing,
	restore: boolean,
	onsaved: (mark: Mark) => void
): Promise<void> {
	const previous = item.stage;
	let mark: Mark;
	try {
		mark = await setMark(item.id, { stage: restore ? null : 'rejected' });
	} catch (e) {
		toast.error(`Nepavyko pakeisti: ${errorMessage(e)}`);
		return;
	}
	onsaved(mark);
	toast.show(restore ? 'Skelbimas grąžintas į sąrašą' : 'Atmesta', {
		actionLabel: 'Atšaukti',
		onaction: async () => {
			try {
				onsaved(await setMark(item.id, { stage: isStage(previous) ? previous : null }));
			} catch (e) {
				toast.error(`Nepavyko atšaukti: ${errorMessage(e)}`);
			}
		}
	});
}

/**
 * "Slėpti": set the property aside for later (price too high for now, say). It leaves the
 * main lists and waits in "Paslėpti", on all its portals; "Rodyti" brings it back. Unlike
 * "Atmesti", it is not a no. The toast's "Atšaukti" reverses it.
 */
export async function setHidden(
	item: FeedListing,
	hide: boolean,
	onsaved: (mark: Mark) => void
): Promise<void> {
	let mark: Mark;
	try {
		mark = await setMark(item.id, { hidden: hide });
	} catch (e) {
		toast.error(`Nepavyko pakeisti: ${errorMessage(e)}`);
		return;
	}
	onsaved(mark);
	toast.show(hide ? 'Paslėpta. Rasite skiltyje „Paslėpti“' : 'Skelbimas vėl rodomas sąraše', {
		actionLabel: 'Atšaukti',
		onaction: async () => {
			try {
				onsaved(await setMark(item.id, { hidden: !hide }));
			} catch (e) {
				toast.error(`Nepavyko atšaukti: ${errorMessage(e)}`);
			}
		}
	});
}

/** Is this ad inside the disliked area? Used to take it off the list before the reload. */
export const isInside = (loc: DislikedLocation, item: Pick<FeedListing, 'lat' | 'lng'>): boolean =>
	distanceM(loc.lat, loc.lng, item.lat, item.lng) <= loc.radius_m;

/**
 * "Nepatinka ši vieta": make a disliked location from this ad (default radius from the
 * settings), then tell the page so the ads in that area leave the list. The toast offers
 * "Atšaukti", which switches the location off again and tells the page to reload.
 */
export async function dislikePlace(
	item: FeedListing,
	handlers: {
		onhidden: (location: DislikedLocation) => void;
		onundone: (location: DislikedLocation) => void;
	}
): Promise<void> {
	let location: DislikedLocation;
	try {
		location = await createDislikedLocation({ listing_id: item.id, note: '' });
	} catch (e) {
		toast.error(`Nepavyko paslėpti vietos: ${errorMessage(e)}`);
		return;
	}
	handlers.onhidden(location);
	const n = location.hidden_count;
	const where = location.label ? `: ${location.label}` : '';
	toast.show(`Vieta paslėpta${where}. Paslėpta ${n} ${plural(n, 'skelbimas', 'skelbimai', 'skelbimų')}`, {
		actionLabel: 'Atšaukti',
		onaction: async () => {
			try {
				const undone = await patchDislikedLocation(location.id, { is_active: false });
				handlers.onundone(undone);
				toast.success('Vieta vėl rodoma');
			} catch (e) {
				toast.error(`Nepavyko atšaukti: ${errorMessage(e)}`);
			}
		}
	});
}
