// Seam B build output test: builds into a scratch folder and asserts CSP invariants on the output.
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { hasChatRoute } from '../scripts/has-chat-route.mjs';

const APP_ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
// As in the HTML tokenizer, an end tag is </script and then ">", or a space, TAB, LF, FF, CR or "/" and any text up to ">".
const INLINE_SCRIPT = /<script(?<attrs>(?:\s[^>]*)?)>(?<text>[\s\S]*?)<\/script(?:[\t\n\f\r /][^>]*)?>/gi;
const BUILD_VERSION = 'test-fixed-version';

// The boot of 200.html in a Node process: import `entry/start.*.js`, `kit.init()` with the version of the build, then
// the root node `nodes/0.*.js` and its `load()`. The login read answers with the header of another version, so the version
// rule of `http.ts` must refuse it. A module that runs before `kit.init()` reads no version (vite.config.ts, the boot
// order), and then the read passes. The globals are the few that the runtime reads before the read.
const BOOT_PROBE = `
import { readdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
const [immutable, version] = process.argv.slice(1);
const quiet = () => {};
let reloaded = false;
globalThis.window = globalThis;
globalThis.addEventListener = quiet;
globalThis.location = { reload: () => { reloaded = true; } };
globalThis.sessionStorage = { getItem: () => null, setItem: quiet };
globalThis.Node = class { get firstChild() { return null; } get nextSibling() { return null; } };
globalThis.Element = class extends globalThis.Node {};
globalThis.Text = class extends globalThis.Node {};
globalThis.document = {
	querySelector: () => null,
	getElementsByTagName: () => [],
	createElement: () => ({
		setAttribute: quiet,
		removeEventListener: quiet,
		addEventListener: (type, done) => type === 'load' && queueMicrotask(() => done({ type }))
	}),
	head: { appendChild: quiet }
};
globalThis.fetch = async () =>
	new Response('{"user":"u","role":"admin","appPages":[]}', { headers: { 'x-servr-app-version': version + '-other' } });
const file = (dir, prefix) =>
	pathToFileURL(join(immutable, dir, readdirSync(join(immutable, dir)).find((name) => name.startsWith(prefix) && name.endsWith('.js')))).href;
const kit = await import(file('entry', 'start.'));
kit.init({ base: '', version });
const root = await import(file('nodes', '0.'));
const { session } = await root.universal.load();
console.log(JSON.stringify({ ok: session.ok, code: session.error?.code, reloaded }));
process.exit(0);
`;

function walkFiles(dir: string): string[] {
	const out: string[] = [];
	for (const entry of readdirSync(dir, { withFileTypes: true })) {
		const full = join(dir, entry.name);
		if (entry.isDirectory()) out.push(...walkFiles(full));
		else out.push(full);
	}
	return out.sort();
}

describe('build output (Seam B)', () => {
	let outDir = '';

	beforeAll(() => {
		outDir = mkdtempSync(join(tmpdir(), 'servr-app-seam-b-'));
		const env = { ...process.env, SERVR_APP_VERSION: BUILD_VERSION, SERVR_APP_OUT_DIR: outDir };
		execFileSync(process.execPath, ['node_modules/@sveltejs/kit/svelte-kit.js', 'sync'], {
			cwd: APP_ROOT,
			env,
			stdio: 'pipe'
		});
		execFileSync(process.execPath, ['node_modules/vite/bin/vite.js', 'build'], {
			cwd: APP_ROOT,
			env,
			stdio: 'pipe'
		});
		execFileSync(process.execPath, ['scripts/write-route-preloads.mjs'], { cwd: APP_ROOT, env, stdio: 'pipe' });
	}, 60_000);

	afterAll(() => {
		if (outDir) rmSync(outDir, { recursive: true, force: true });
	});

	it('produces 200.html with one inline script and no style= attribute, and no style=" in built JS', () => {
		const fallbackPath = join(outDir, '200.html');
		expect(existsSync(fallbackPath)).toBe(true);

		const html = readFileSync(fallbackPath, 'utf8');
		const inlineScripts = [...html.matchAll(INLINE_SCRIPT)].filter((m) => !/\ssrc\s*=/i.test(m.groups?.attrs ?? ''));
		expect(inlineScripts.length).toBe(1);
		expect(html).not.toMatch(/\sstyle\s*=/i);

		const jsFiles = walkFiles(join(outDir, '_app')).filter((file) => file.endsWith('.js'));
		expect(jsFiles.length).toBeGreaterThan(0);

		const styleHits: string[] = [];
		for (const file of jsFiles) {
			if (readFileSync(file, 'utf8').includes('style="')) {
				styleHits.push(relative(outDir, file));
			}
		}
		expect(styleHits).toEqual([]);
	});

	it('uses only defined CSS tokens when there is no fallback', () => {
		// The app loads theme.css separately. Search the built sheets to include component styles.
		const css = (file: string) => readFileSync(file, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
		const app = walkFiles(join(outDir, '_app')).filter((file) => file.endsWith('.css')).map(css).join('\n');
		const theme = css(join(APP_ROOT, '../server/web/theme.css'));
		const defined = new Set(Array.from(`${theme}\n${app}`.matchAll(/(--[\w-]+)\s*:/g), (match) => match[1]));
		// This also checks the inner var() of a fallback such as var(--optional, var(--required)).
		const required = new Set(Array.from(app.matchAll(/var\(\s*(--[\w-]+)\s*\)/g), (match) => match[1]));
		expect([...required].filter((token) => !defined.has(token))).toEqual([]);
	});

	it('writes the cache list of the Chatr worker when present, or omits worker and chat route', () => {
		const routes = JSON.parse(readFileSync(join(outDir, 'route-preloads.json'), 'utf8')).routes as { id: string; modules: string[] }[];
		const chat = routes.find((route) => route.id === '/chat');
		const workerPath = join(outDir, 'service-worker.js');
		if (!hasChatRoute()) {
			expect(chat).toBeUndefined();
			expect(existsSync(workerPath)).toBe(false);
			return;
		}
		const worker = readFileSync(workerPath, 'utf8');
		expect(worker).not.toContain('__SERVR_CHAT_PRECACHE__');
		const list = JSON.parse(/\[("\/_app\/[^\]]*)\]/.exec(worker)?.[0] ?? '[]') as string[];
		const travelr = routes.find((route) => route.id === '/travelr');
		expect(chat?.modules.every((file) => list.includes(file))).toBe(true);
		expect(travelr?.modules.filter((file) => !chat?.modules.includes(file)).some((file) => list.includes(file))).toBe(false);
		expect(list.filter((file) => !existsSync(join(outDir, file)))).toEqual([]);
		expect(existsSync(join(outDir, 'service-worker.js.br'))).toBe(true);
	});

	it('names in the route preloads only files of the build', () => {
		const routes = JSON.parse(readFileSync(join(outDir, 'route-preloads.json'), 'utf8')).routes as {
			modules: string[];
			styles: string[];
		}[];
		const named = routes.flatMap((route) => [...route.modules, ...route.styles]);
		expect(named.filter((file) => !existsSync(join(outDir, file)))).toEqual([]);
	});

	it('refuses an answer of another version after the boot of 200.html', () => {
		const args = ['--input-type=module', '-e', BOOT_PROBE, join(outDir, '_app/immutable'), BUILD_VERSION];
		const out = execFileSync(process.execPath, args, { encoding: 'utf8', timeout: 20_000 });
		const result = JSON.parse(out.trim().split('\n').at(-1) ?? '');
		expect(result).toEqual({ ok: false, code: 'APP_VERSION_MISMATCH', reloaded: true });
	}, 30_000);
});
