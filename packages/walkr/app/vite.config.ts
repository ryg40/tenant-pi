import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig, type Plugin } from 'vite';

// A copy of the announcer plugin of the Servr app (packages/servr/app/vite.config.ts); tests/copied.test.ts compares
// the two. The route announcer of SvelteKit (`@sveltejs/kit/src/runtime/components/root.svelte`) has a static style
// attribute. The Walkr page policy (`style-src 'self'`, no 'unsafe-inline') refuses it. This plugin removes the
// attribute before the Svelte compile; `src/app.css` gives `#svelte-announcer` the same rules. The build stops when
// the attribute is not found, so a kit update that changes the announcer cannot pass unseen.
const announcerStyle = (): Plugin => ({
	name: 'walkr-announcer-style',
	enforce: 'pre',
	transform(code, id) {
		if (!id.split('?')[0].endsWith('/@sveltejs/kit/src/runtime/components/root.svelte')) return;
		const out = code.replace(
			/\s+style="position: absolute; left: 0; top: 0; clip: rect\(0 0 0 0\); clip-path: inset\(50%\); overflow: hidden; white-space: nowrap; width: 1px; height: 1px"/,
			''
		);
		if (out === code) {
			this.error('walkr-announcer-style: the announcer style attribute is not in root.svelte');
		}
		return { code: out, map: null };
	}
});

// The app passes previewModule ('/_walkr/compare/compare-a2ui.js') to bootCompare so the A2UI session preview loads
// only when the user switches Renderer to A2UI, matching how feedback.js loads at runtime. Stubbing the static import
// of compare-a2ui.js in the Vite bundle keeps the unused 20 KB preview renderer out of the first-view bundle while
// leaving the classic page (src/compare.js) synchronous and untouched.
const lazyPreview = (): Plugin => ({
	name: 'walkr-lazy-preview',
	enforce: 'pre',
	load(id) {
		if (id.split('?')[0].endsWith('/src/compare-a2ui.js')) {
			return 'export const createSessionPreview = null;\n';
		}
	}
});

// `walkr build` (src/app-build.js) sets both: the staging folder of the build and the source hash.
const env = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env ?? {};
const outDir = env.WALKR_APP_OUT_DIR || 'node_modules/.cache/walkr-app-build';
const versionName = env.WALKR_APP_VERSION || 'dev';

export default defineConfig({
	define: {
		// Strips the classic-page DOM chrome updater from the Svelte app bundle; the classic page leaves it undefined.
		'globalThis.__WALKR_APP_ONLY__': 'true'
	},
	plugins: [
		announcerStyle(),
		lazyPreview(),
		sveltekit({
			outDir: 'node_modules/.cache/svelte-kit',
			adapter: adapter({
				pages: outDir,
				assets: outDir,
				fallback: '200.html',
				precompress: true
			}),
			// Each build file is /_walkr/compare/_app/...: inside the prefix that the Walkr server, the Servr pass and
			// src/compare-server.js already treat as the page.
			paths: { base: '/_walkr/compare' },
			// One JS file and one CSS file: the first view needs fewer requests than the 6 connections of one host, so
			// they load in one wave over HTTP/1.1 (packages/servr/docs/performance.md, speed round 2).
			output: { bundleStrategy: 'single' },
			version: { name: versionName }
		})
	]
});
