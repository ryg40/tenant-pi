// Write `route-preloads.json` next to `200.html` from SvelteKit's build manifest and `src/route-reads.json`.
// Runs after `vite build` so the server can send HTTP `Link` headers for each route's non-shell chunks and first reads.
import { closeSync, constants, existsSync, fstatSync, ftruncateSync, openSync, readFileSync, writeFileSync, writeSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { brotliCompressSync, constants as zlibConstants, gzipSync } from 'node:zlib';
import { hasChatRoute } from './has-chat-route.mjs';

const APP_ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const outDir = resolve(APP_ROOT, process.env.SERVR_APP_OUT_DIR || 'node_modules/.cache/servr-app-build');
const manifestPath = join(APP_ROOT, 'node_modules/.cache/svelte-kit/output/server/manifest-full.js');
const readsPath = join(APP_ROOT, 'src/route-reads.json');
const fallbackPath = join(outDir, '200.html');

if (!existsSync(fallbackPath)) {
	throw new Error(`write-route-preloads: missing ${fallbackPath}`);
}
if (!existsSync(manifestPath)) {
	throw new Error(`write-route-preloads: missing ${manifestPath}`);
}

// The query of a read: plain `name=value` pairs joined by `&`, safe characters only (as SAFE_READ_QUERY of app_build.py).
const SAFE_READ_QUERY = /^[A-Za-z0-9_-]+=[A-Za-z0-9._~-]*(?:&[A-Za-z0-9_-]+=[A-Za-z0-9._~-]*)*$/;
const APP_ASSET_REF = /(["'])(\/_app\/[^"'\s?#]+)(?:[?#][^"'\s]*)?\1/g;
const fallbackHtml = readFileSync(fallbackPath, 'utf8');
const shellFiles = new Set();
for (const match of fallbackHtml.matchAll(APP_ASSET_REF)) {
	shellFiles.add(match[2]);
}

let layoutReads = [];
let routeReadsMap = {};
if (existsSync(readsPath)) {
	const raw = JSON.parse(readFileSync(readsPath, 'utf8'));
	if (raw.layout !== undefined) {
		if (!Array.isArray(raw.layout) || !raw.layout.every((x) => typeof x === 'string')) {
			throw new Error('write-route-preloads: route-reads.json layout must be a string array');
		}
		layoutReads = raw.layout;
	}
	if (raw.routes !== undefined) {
		if (typeof raw.routes !== 'object' || raw.routes === null || Array.isArray(raw.routes)) {
			throw new Error('write-route-preloads: route-reads.json routes must be an object');
		}
		routeReadsMap = raw.routes;
	}
}

const { manifest } = await import(pathToFileURL(manifestPath).href);
const nodes = await Promise.all(manifest.nodes.map((load) => load()));

const chatPresent = hasChatRoute();
const knownRouteIds = new Set(manifest.routes.map((route) => route.id));
for (const declaredId of Object.keys(routeReadsMap)) {
	if (knownRouteIds.has(declaredId)) continue;
	if (!chatPresent && (declaredId === '/chat' || declaredId.startsWith('/chat/'))) continue;
	throw new Error(`write-route-preloads: route-reads.json declares unknown route ${declaredId}`);
}

const PARAM_REF = /\{([A-Za-z_][A-Za-z0-9_]*)\}/g;

function unique(items) {
	const seen = new Set();
	const out = [];
	for (const item of items) {
		if (!seen.has(item)) {
			seen.add(item);
			out.push(item);
		}
	}
	return out;
}

const routes = [];
for (const route of manifest.routes) {
	if (!route.page) continue;
	const nodeIndices = unique(
		[
			...(route.page.layouts ?? []),
			...(route.page.errors ?? []),
			route.page.leaf
		].filter((index) => typeof index === 'number')
	);

	const modules = unique(
		nodeIndices
			.flatMap((index) => nodes[index]?.imports ?? [])
			.map((rel) => '/' + rel.replace(/^\/+/, ''))
			.filter((asset) => !shellFiles.has(asset))
	);
	const styles = unique(
		nodeIndices
			.flatMap((index) => nodes[index]?.stylesheets ?? [])
			.map((rel) => '/' + rel.replace(/^\/+/, ''))
			.filter((asset) => !shellFiles.has(asset))
	);

	const extraReads = routeReadsMap[route.id] ?? [];
	if (!Array.isArray(extraReads) || !extraReads.every((x) => typeof x === 'string')) {
		throw new Error(`write-route-preloads: reads for ${route.id} must be a string array`);
	}
	const reads = unique([...layoutReads, ...extraReads]);

	const paramNames = new Set((route.params ?? []).map((param) => param.name));
	for (const read of reads) {
		if (!read.startsWith('/api/')) {
			throw new Error(`write-route-preloads: read ${read} for ${route.id} must start with /api/`);
		}
		const [, query] = read.split(/\?(.*)/s);
		if (query !== undefined && !SAFE_READ_QUERY.test(query)) {
			throw new Error(`write-route-preloads: read ${read} for ${route.id} needs a plain name=value query`);
		}
		for (const match of read.matchAll(PARAM_REF)) {
			if (!paramNames.has(match[1])) {
				throw new Error(`write-route-preloads: read ${read} references unknown param {${match[1]}} on ${route.id}`);
			}
		}
	}

	routes.push({
		id: route.id,
		modules,
		styles,
		reads
	});
}

const payload = { version: 1, routes };
writeFileSync(join(outDir, 'route-preloads.json'), JSON.stringify(payload, null, 2) + '\n', 'utf8');

// The cache list of the optional service worker (when built): the build files of the shell and of the Chatr routes, in
// place of its one marker. The worker files .br and .gz are written again. The build stops when the marker is not there
// exactly once.
const workerPath = join(outDir, 'service-worker.js');
let worker;
try {
	worker = openSync(workerPath, constants.O_RDWR | constants.O_NOFOLLOW | constants.O_NONBLOCK);
} catch (error) {
	if (error.code !== 'ENOENT') throw error;
}
if (worker !== undefined) {
	try {
		writeWorker(worker);
	} finally {
		closeSync(worker);
	}
}

function writeWorker(fd) {
	if (!fstatSync(fd).isFile()) throw new Error('write-route-preloads: service-worker.js is not a regular file');
	const chatRoutes = routes.filter((route) => route.id === '/chat' || route.id.startsWith('/chat/'));
	// The chunks that a Chatr route imports at run time (the live part of the inbox), from the Vite manifest.
	const viteManifestPath = join(APP_ROOT, 'node_modules/.cache/svelte-kit/output/client/.vite/manifest.json');
	const viteManifest = existsSync(viteManifestPath) ? JSON.parse(readFileSync(viteManifestPath, 'utf8')) : {};
	const byFile = new Map(Object.values(viteManifest).map((entry) => ['/' + entry.file, entry]));
	const lazyFiles = [];
	const walk = (key, seen) => {
		const entry = viteManifest[key];
		if (!entry || seen.has(key)) return;
		seen.add(key);
		lazyFiles.push('/' + entry.file, ...(entry.css ?? []).map((f) => '/' + f), ...(entry.assets ?? []).map((f) => '/' + f));
		for (const next of [...(entry.imports ?? []), ...(entry.dynamicImports ?? [])]) walk(next, seen);
	};
	for (const route of chatRoutes) {
		for (const module of route.modules) {
			for (const key of byFile.get(module)?.dynamicImports ?? []) walk(key, new Set());
		}
	}
	const chatFiles = unique([...shellFiles, ...chatRoutes.flatMap((route) => [...route.modules, ...route.styles]), ...lazyFiles]);
	for (const file of chatFiles) {
		if (!existsSync(join(outDir, file))) throw new Error(`write-route-preloads: worker file ${file} is not in the build`);
	}
	const source = readFileSync(fd, 'utf8');
	const marker = /\[(["'`])__SERVR_CHAT_PRECACHE__\1\]/g;
	const found = [...source.matchAll(marker)].length;
	if (found !== 1) {
		throw new Error(`write-route-preloads: expected 1 __SERVR_CHAT_PRECACHE__ marker in service-worker.js, found ${found}`);
	}
	const bytes = Buffer.from(source.replace(marker, JSON.stringify(chatFiles)), 'utf8');
	// The read left the descriptor at EOF. Overwrite from byte zero, then trim any old tail.
	let offset = 0;
	while (offset < bytes.length) {
		const written = writeSync(fd, bytes, offset, bytes.length - offset, offset);
		if (!written) throw new Error('write-route-preloads: incomplete service worker write');
		offset += written;
	}
	ftruncateSync(fd, bytes.length);
	writeFileSync(workerPath + '.br', brotliCompressSync(bytes, { params: { [zlibConstants.BROTLI_PARAM_QUALITY]: 11 } }));
	writeFileSync(workerPath + '.gz', gzipSync(bytes, { level: 9 }));
}
