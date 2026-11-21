import { redirect } from '@sveltejs/kit';

/** The list of ads is the home page: the owner opens the app to triage it. */
export function load() {
	redirect(307, '/listings');
}
