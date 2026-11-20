import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

// Where /api goes: the compose stack's backend by default. scripts/wt.sh points a worktree's
// private frontend at its own backend.
const apiTarget = process.env.API_PROXY_TARGET ?? 'http://backend:8000';

export default defineConfig({
    plugins: [sveltekit()],
    server: {
        host: '0.0.0.0',
        port: 5173,
        proxy: {
            '/api': {
                target: apiTarget,
                changeOrigin: true
            },
            '/health': {
                target: apiTarget,
                changeOrigin: true
            }
        }
    }
});
