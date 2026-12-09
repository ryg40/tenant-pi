import { svelte } from '@sveltejs/vite-plugin-svelte';
import { defineConfig } from 'vitest/config';

// The route test mounts the Svelte page in jsdom: Svelte resolves to its browser build. jsdom is the one of the Walkr
// package (packages/walkr/node_modules, found by the normal module lookup); the app adds no package of its own for it.
export default defineConfig({
	plugins: [svelte({ configFile: false })],
	resolve: { conditions: ['browser'] },
	test: {
		include: ['tests/**/*.test.ts'],
		environment: 'node'
	}
});
