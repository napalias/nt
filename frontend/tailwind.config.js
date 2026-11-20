/**
 * Design tokens (see /DESIGN.md). One source of truth: change a value here, not in a component.
 *
 * `gray` and `blue` are overridden on purpose. The pages that predate the design system use
 * `gray-*` and `blue-*` utilities; mapping them onto the neutral and brand scales makes those
 * pages look like the rest of the app without editing them. New code uses the semantic roles
 * (`canvas`, `surface`, `line`, `ink`, `brand`, `status-*`), not the raw scales.
 *
 * @type {import('tailwindcss').Config}
 */

// Neutral scale: slightly cool grey so it sits with the blue brand colour.
const neutral = {
	50: '#f7f8fa',
	100: '#f0f2f5',
	200: '#e3e6ec',
	300: '#cdd2db',
	400: '#9aa2b1',
	500: '#6b7385', // 4.7:1 on white: the lightest grey allowed for text
	600: '#4f5667',
	700: '#3a4151',
	800: '#262b38',
	900: '#151a24',
	950: '#0d1119'
};

// Brand: one calm blue. Primary actions, selection, links, focus. Nothing decorative.
const brand = {
	50: '#eef4ff',
	100: '#dbe8ff',
	200: '#bcd3ff',
	300: '#8fb4fa',
	400: '#5d8ff0',
	500: '#3a6fe0',
	600: '#2a58c4', // white text on it: 6.4:1
	700: '#2347a0',
	800: '#1f3b80',
	900: '#1d3367'
};

/** Status colours: DEFAULT is text/icon (4.5:1+ on `soft`), `soft` the tinted fill, `line` the ring. */
const status = {
	new: { DEFAULT: '#2347a0', soft: '#eef4ff', line: '#bcd3ff' },
	drop: { DEFAULT: '#146c3a', soft: '#e8f6ee', line: '#b5e3c8' },
	inactive: { DEFAULT: '#5f6677', soft: '#f0f2f5', line: '#dfe3ea' },
	hidden: { DEFAULT: '#5b4f78', soft: '#f2eff8', line: '#dcd5ec' },
	favourite: { DEFAULT: '#8a5a00', soft: '#fdf3d9', line: '#f2d98b' },
	warning: { DEFAULT: '#a3430b', soft: '#fff0e3', line: '#f7c9a0' },
	error: { DEFAULT: '#b42318', soft: '#fdecea', line: '#f5b8b2' },
	success: { DEFAULT: '#146c3a', soft: '#e8f6ee', line: '#b5e3c8' }
};

export default {
	content: ['./src/**/*.{html,js,svelte,ts}'],
	theme: {
		extend: {
			colors: {
				gray: neutral,
				blue: brand,
				brand,
				status,
				canvas: neutral[50], // page background
				surface: '#ffffff', // cards, header, inputs
				line: { DEFAULT: neutral[200], strong: neutral[300] }, // borders: 200 everywhere, 300 on controls
				ink: { DEFAULT: neutral[900], muted: neutral[600], subtle: neutral[500] } // text
			},
			fontFamily: {
				// System fonts only: the app is local and must never call a font CDN.
				sans: [
					'ui-sans-serif',
					'system-ui',
					'-apple-system',
					'BlinkMacSystemFont',
					'"Segoe UI"',
					'Roboto',
					'"Helvetica Neue"',
					'Arial',
					'sans-serif'
				]
			},
			// Type scale is Tailwind's own (12 / 14 / 16 / 18 / 20 / 24 / 30 px), used by role:
			// xs caption, sm body and controls, base reading text, lg section title, 2xl page title.
			borderRadius: {
				control: '0.5rem', // buttons, inputs, selects
				card: '0.75rem' // cards, dialogs
			},
			boxShadow: {
				raised: '0 1px 2px rgb(21 26 36 / 0.06)',
				overlay: '0 2px 6px rgb(21 26 36 / 0.08), 0 14px 32px -8px rgb(21 26 36 / 0.22)'
			},
			spacing: {
				header: '3.5rem' // height of the sticky app header; sticky sub-bars use `top-header`
			},
			maxWidth: {
				page: '72rem'
			},
			ringColor: { DEFAULT: brand[500] }
		}
	},
	plugins: []
};
