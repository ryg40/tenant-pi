import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig, type Plugin } from 'vite';
import { hasChatRoute } from './scripts/has-chat-route.mjs';

// The route announcer of SvelteKit (`@sveltejs/kit/src/runtime/components/root.svelte`) has a static style attribute.
// The Servr policy (`style-src 'self'`, no 'unsafe-inline') refuses it. This plugin removes the attribute before the
// Svelte compile; `src/lib/app.css` gives `#svelte-announcer` the same rules. The build stops when the attribute is
// not found, so a kit update that changes the announcer cannot pass unseen.
const announcerStyle = (): Plugin => ({
	name: 'servr-announcer-style',
	enforce: 'pre',
	transform(code, id) {
		if (!id.split('?')[0].endsWith('/@sveltejs/kit/src/runtime/components/root.svelte')) return;
		const out = code.replace(
			/\s+style="position: absolute; left: 0; top: 0; clip: rect\(0 0 0 0\); clip-path: inset\(50%\); overflow: hidden; white-space: nowrap; width: 1px; height: 1px"/,
			''
		);
		if (out === code) {
			this.error('servr-announcer-style: the announcer style attribute is not in root.svelte');
		}
		return { code: out, map: null };
	}
});

// The first view in few files. SvelteKit splits the client code into one chunk for each shared module set; on HTTP/1.1 a
// browser opens at most 6 connections to one host, so a first view loaded 18 to 22 files in 3 to 4 waves. The group
// `shell` puts the root layout and the root error page with all their imports in one chunk that every route loads anyway.
// A route keeps its own chunks and loads them when it opens: a route file in the group (the Artifactr routes were tried)
// takes its imports (Effect, the virtual list, the client of SvelteKit) with it, and then each other route loads them
// too. The generated node module of a route (`generated/.../nodes/<n>.js`) names its route files; they stay small files
// of their own.
// The boot order. `entry/start.js` imports the payload module of SvelteKit and the preload helper of Vite, and a module
// in a group runs before `kit.init()` of `200.html` when `entry/start.js` imports the group. So the group `boot` holds
// these two modules, with `priority: 10` so that `shell` does not take them as imports of the layout, and no module of
// `shell` may run before `kit.init()`: the layout reads the payload at its top level (`version` of `$app/env` for the
// version rule of `http.ts`, `base` and `assets` of `$app/paths`). A SvelteKit update can break this order with no build
// error; the test "refuses an answer of another version after the boot of 200.html" (`tests/build.test.ts`) guards it.
// When SvelteKit renames its manifest group, the plugin adds nothing and the build is the old split.
const SHELL_ROUTE = /[\\/]src[\\/]routes[\\/](?:\+layout\.|\+error\.)/;
const PRELOAD_HELPER = '\0vite/preload-helper.js';
const KIT_PAYLOAD = /[\\/]@sveltejs[\\/]kit[\\/]src[\\/]runtime[\\/]client[\\/]payload\.js$/;
const firstViewChunk = (): Plugin => ({
	name: 'servr-first-view-chunk',
	outputOptions(options) {
		const split = options.codeSplitting;
		// Only the client build of the 'split' strategy: SvelteKit sets its manifest group there.
		if (!split || typeof split !== 'object' || !split.groups?.some((group) => group.name === 'sveltekit-manifest')) {
			return;
		}
		const bootTest = (id: string) => id === PRELOAD_HELPER || KIT_PAYLOAD.test(id.split('?')[0]);
		const shellTest = (id: string) => SHELL_ROUTE.test(id.split('?')[0]);
		return {
			...options,
			codeSplitting: {
				...split,
				groups: [...split.groups, { name: 'boot', priority: 10, test: bootTest }, { name: 'shell', test: shellTest }]
			}
		};
	}
});

const env = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env ?? {};
const outDir = env.SERVR_APP_OUT_DIR || 'node_modules/.cache/servr-app-build';
const versionName = env.SERVR_APP_VERSION || 'dev';

export default defineConfig({
	build: { target: 'baseline-widely-available' },
	define: {
		__SERVR_HAS_CHAT__: JSON.stringify(hasChatRoute())
	},
	plugins: [
		announcerStyle(),
		firstViewChunk(),
		sveltekit({
			outDir: 'node_modules/.cache/svelte-kit',
			adapter: adapter({
				pages: outDir,
				assets: outDir,
				fallback: '200.html',
				precompress: true
			}),
			version: { name: versionName },
			// When a section ships an optional service worker (for example Chatr at /chat/sw.js), that page registers it itself.
			serviceWorker: { register: false }
		})
	]
});
