// The build output: builds into a scratch folder and checks what the Walkr server needs of it (src/app-files.js).
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { brotliDecompressSync, gunzipSync } from 'node:zlib';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { inlineScriptHashes } from '../../src/app-files.js';

const APP_ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
// As in the HTML tokenizer, an end tag is </script and then ">", or a space, TAB, LF, FF, CR or "/" and any text up to ">".
const SCRIPT = /<script(?<attrs>(?:\s[^>]*)?)>(?<text>[\s\S]*?)<\/script(?:[\t\n\f\r /][^>]*)?>/gi;
const PLACEHOLDERS = ['__TOKEN__', '__FRAMES__', '__FEEDBACK_FRAMES__', '<!--walkr-foot-->', '<!--walkr-sections-->', '<!--walkr-guides-->', '<!--walkr-page-->'];

function walkFiles(dir: string): string[] {
	const out: string[] = [];
	for (const entry of readdirSync(dir, { withFileTypes: true })) {
		const full = join(dir, entry.name);
		if (entry.isDirectory()) out.push(...walkFiles(full));
		else out.push(full);
	}
	return out.sort();
}

describe('build output', () => {
	let outDir = '';
	let html = '';

	beforeAll(() => {
		outDir = mkdtempSync(join(tmpdir(), 'walkr-app-build-'));
		const env = { ...process.env, WALKR_APP_VERSION: 'test-fixed-version', WALKR_APP_OUT_DIR: outDir };
		execFileSync(process.execPath, ['node_modules/@sveltejs/kit/svelte-kit.js', 'sync'], { cwd: APP_ROOT, env, stdio: 'pipe' });
		execFileSync(process.execPath, ['node_modules/vite/bin/vite.js', 'build'], { cwd: APP_ROOT, env, stdio: 'pipe' });
		html = readFileSync(join(outDir, '200.html'), 'utf8');
	}, 120_000);

	afterAll(() => {
		if (outDir) rmSync(outDir, { recursive: true, force: true });
	});

	it('gives each inline script of 200.html its hash in the page policy, and has no style attribute in 200.html or the built JS', () => {
		const inline = [...html.matchAll(SCRIPT)].filter((m) => !/\ssrc\s*=/i.test(m.groups?.attrs ?? ''));
		expect(inline.length).toBeGreaterThan(0);
		// The server adds these sources to script-src of the page policy (src/compare-server.js), and no other.
		const sources = inlineScriptHashes(html);
		for (const source of sources) expect(source).toMatch(/^'sha256-[A-Za-z0-9+/]+=*'$/);
		for (const m of inline) {
			const hash = `'sha256-${createHash('sha256').update(m.groups?.text ?? '', 'utf8').digest('base64')}'`;
			expect(sources, m.groups?.text).toContain(hash);
		}
		expect(html).not.toMatch(/\sstyle\s*=/i);
		const scripts = walkFiles(join(outDir, '_app')).filter((file) => file.endsWith('.js'));
		expect(scripts.length).toBeGreaterThan(0);
		expect(scripts.filter((file) => readFileSync(file, 'utf8').includes('style="')).map((file) => relative(outDir, file))).toEqual([]);
	});

	it('holds each value that the server fills exactly once, outside the script', () => {
		const script = [...html.matchAll(SCRIPT)].map((m) => m[0]).join('');
		for (const name of PLACEHOLDERS) {
			expect(html.split(name).length - 1, name).toBe(1);
			expect(script.includes(name), name).toBe(false);
		}
	});

	it('starts the app with the fixed base path, not one made from the page location', () => {
		const script = [...html.matchAll(SCRIPT)].find((m) => /__sveltekit_/.test(m.groups?.text ?? ''));
		const text = script?.groups?.text ?? '';
		expect(/\bbase:\s*"([^"]*)"/.exec(text)?.[1]).toBe('/_walkr/compare');
		expect(text).not.toMatch(/\blocation\b/);
		const refs = [...html.matchAll(/["'](\/_walkr\/compare\/_app\/[^"'?#]+)["']/g)].map((m) => m[1]);
		expect(refs.length).toBeGreaterThan(0);
		for (const ref of refs) expect(existsSync(join(outDir, ref.slice('/_walkr/compare/'.length))), ref).toBe(true);
	});

	it('stores .br and .gz copies that decode to their file', () => {
		const files = walkFiles(outDir);
		const pairs = files.filter((file) => file.endsWith('.br') || file.endsWith('.gz'));
		expect(pairs.length).toBeGreaterThan(0);
		for (const file of pairs) {
			const raw = readFileSync(file.slice(0, -3));
			const decoded = file.endsWith('.br') ? brotliDecompressSync(readFileSync(file)) : gunzipSync(readFileSync(file));
			expect(decoded.equals(raw), relative(outDir, file)).toBe(true);
		}
	});
});
