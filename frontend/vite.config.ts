import { sveltekit } from '@sveltejs/kit/vite';
import type { IncomingMessage } from 'node:http';
import type { Duplex } from 'node:stream';
import { defineConfig } from 'vite';

// Where /api goes: the compose stack's backend by default. scripts/wt.sh points a worktree's
// private frontend at its own backend.
const apiTarget = process.env.API_PROXY_TARGET ?? 'http://backend:8000';

// The live browser's screen (docs/BROWSER_SESSIONS.md): the websocket bridge in the
// `live_browser` container, which is on the compose network only (no published port).
// The page connects to LIVE_BROWSER_SOCKET (src/lib/ui/LiveScreen.svelte uses the same path).
const liveBrowserTarget = process.env.LIVE_BROWSER_SOCKET_TARGET ?? 'ws://live_browser:6080';
const LIVE_BROWSER_SOCKET = '/live-browser/socket';

const PORT = 5173;
// The app's own addresses: the page the owner opens (compose publishes 127.0.0.1:5173 only) and
// the one scripts/wt.sh's private app is reached at from inside its container.
const OWN_HOSTS = [`localhost:${PORT}`, `127.0.0.1:${PORT}`];
const OWN_ORIGINS = OWN_HOSTS.map((host) => `http://${host}`);

/**
 * May this upgrade reach the live browser's screen? Only from the app's own page.
 *
 * A websocket has no CORS: any web page open in the owner's browser could connect to
 * ws://localhost:5173 and drive a browser that holds his logins. The browser always sends the
 * page's Origin with the upgrade, so an Origin other than the app's is refused. The Host check
 * stops DNS rebinding: a site whose name points at 127.0.0.1 would send its own name as Host
 * (and as Origin). The screen stream itself has no password; this check is its gate.
 */
function ownPage(req: IncomingMessage): boolean {
	const { origin, host } = req.headers;
	return (
		typeof origin === 'string' &&
		OWN_ORIGINS.includes(origin) &&
		typeof host === 'string' &&
		OWN_HOSTS.includes(host)
	);
}

// The live browser's client (@novnc/novnc 1.7) uses a top-level await, which Vite 5's default
// targets (Chrome 87, Safari 14) lack. These are the first versions that have it.
const TARGET = ['es2022', 'chrome89', 'edge89', 'firefox89', 'safari15'];

export default defineConfig({
	plugins: [sveltekit()],
	build: { target: TARGET },
	// Pre-bundled at start: found only at its first (dynamic) import, the dev server would
	// re-bundle then and reload the page the first time the screen is shown.
	optimizeDeps: { include: ['@novnc/novnc'], esbuildOptions: { target: TARGET } },
	server: {
		host: '0.0.0.0',
		port: PORT,
		proxy: {
			'/api': {
				target: apiTarget,
				changeOrigin: true
			},
			'/health': {
				target: apiTarget,
				changeOrigin: true
			},
			[LIVE_BROWSER_SOCKET]: {
				target: liveBrowserTarget,
				ws: true,
				// websockify answers on any path; send it the bare root.
				rewrite: () => '/',
				configure(proxy) {
					// Vite hands every matching upgrade to proxy.ws(); a refused one is answered
					// here and never dials the live browser.
					const forward = proxy.ws.bind(proxy);
					proxy.ws = (...args: Parameters<typeof proxy.ws>) => {
						const [req, socket] = args;
						if (!ownPage(req)) {
							(socket as Duplex).end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
							return;
						}
						forward(...args);
					};
				}
			}
		}
	}
});
