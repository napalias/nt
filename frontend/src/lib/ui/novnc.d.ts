// The part of the pinned remote-screen client (`@novnc/novnc` 1.7.0, its core only, no UI)
// that LiveScreen uses. The package ships no types, and `@types/novnc__novnc` lags behind.
declare module '@novnc/novnc' {
	export default class RFB extends EventTarget {
		constructor(target: HTMLElement, url: string);
		/** Scale the remote screen to fit the target element. */
		scaleViewport: boolean;
		/** Ask the server to resize its screen to the element (never: the screen is fixed). */
		resizeSession: boolean;
		/** Take keyboard focus when the screen is clicked. */
		focusOnClick: boolean;
		/** Send no mouse or keyboard input: watch only. */
		viewOnly: boolean;
		background: string;
		focus(): void;
		disconnect(): void;
	}
}
