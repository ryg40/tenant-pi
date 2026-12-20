/// <reference lib="webworker" />
// The service worker of Chatr (served at /chat/sw.js, scope /chat, servr_server.chat_sw) when `appPages` names `chat`.
// - The push and notificationclick handlers are the ones of SW_JS (chat_front.py), unchanged.
// - The shell cache: the build files of the shell and of the Chatr route (the list comes from the build manifest:
//   scripts/write-route-preloads.mjs writes it in place of the marker below), the static files of the head, and the
//   page /chat of this build. It holds no answer of the API and no pane text.
// - The version rule: the page /chat goes to the network first. Only a page of this build (X-Servr-App-Version) goes
//   into the cache; a page of another build, or a classic page with no version (a rollback), starts an update check.
// - Offline, /chat answers the cached page: the shell shows the line "offline".
// Paths are written from the root: inside this worker `base` of $app/paths resolves to /chat.
import { version } from '$app/env';
import { self } from '$app/service-worker';

const CACHE_PREFIX = 'servr-chat-shell-';
const CACHE_NAME = CACHE_PREFIX + version;
const SHELL_PATH = '/chat';
const VERSION_HEADER = 'x-servr-app-version';
// The files of the head of the Chatr page (servr_server.chat_app_head) and the push control, which the page imports at
// run time. The public origin has no worker, so the PWA links and the push control are always there.
const STATIC_ASSETS = [
	'/static/theme.css',
	'/static/chat-theme.js',
	'/chat/host.css',
	'/chat/manifest.webmanifest',
	'/chat/icon.svg',
	'/static/chat-push.js'
];
// The owner rail loads only when it is on: it goes into the cache at its first use.
const LAZY_STATIC_ASSETS = ['/static/chat-rail.js'];
const IMMUTABLE_ASSETS: readonly string[] = ['__SERVR_CHAT_PRECACHE__'];
const IMMUTABLE_SET = new Set(IMMUTABLE_ASSETS);
const STATIC_SET = new Set([...STATIC_ASSETS, ...LAZY_STATIC_ASSETS]);

const ofThisBuild = (res: Response): boolean =>
	res.status === 200 &&
	(res.headers.get('content-type') || '').includes('text/html') &&
	res.headers.get(VERSION_HEADER) === version;

self.addEventListener('install', (event) => {
	event.waitUntil(
		(async () => {
			const cache = await caches.open(CACHE_NAME);
			await Promise.all(
				[...IMMUTABLE_ASSETS, ...STATIC_ASSETS].map(async (url) => {
					const res = await fetch(url, { credentials: 'same-origin', cache: 'reload' });
					if (res.ok) await cache.put(url, res);
				})
			);
			try {
				const page = await fetch(SHELL_PATH, { credentials: 'same-origin', redirect: 'manual', cache: 'no-store' });
				if (ofThisBuild(page)) await cache.put(SHELL_PATH, page);
			} catch {
				// Offline or signed out: the next page of this build goes into the cache.
			}
			await self.skipWaiting();
		})()
	);
});

self.addEventListener('activate', (event) => {
	event.waitUntil(
		(async () => {
			const keys = await caches.keys();
			await Promise.all(
				keys.filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME).map((key) => caches.delete(key))
			);
			await self.clients.claim();
		})()
	);
});

self.addEventListener('fetch', (event) => {
	const { request } = event;
	if (request.method !== 'GET') return;
	const url = new URL(request.url);
	if (url.origin !== self.location.origin) return;

	if (request.mode === 'navigate') {
		// Only the inbox is an app page; a thread or screen page goes to the network as without a worker.
		if (url.pathname !== SHELL_PATH) return;
		event.respondWith(
			(async () => {
				let res: Response;
				try {
					res = await fetch(request);
				} catch {
					const cached = await (await caches.open(CACHE_NAME)).match(SHELL_PATH);
					if (cached) return cached;
					throw new Error('Offline, and no page of this build in the cache.');
				}
				if (ofThisBuild(res)) {
					const cache = await caches.open(CACHE_NAME);
					event.waitUntil(cache.put(SHELL_PATH, res.clone()));
				} else if (res.status === 200) {
					// Another build, or the classic page (no version): take the worker of the server.
					event.waitUntil(self.registration.update().catch(() => undefined));
				}
				return res;
			})()
		);
		return;
	}

	if (IMMUTABLE_SET.has(url.pathname)) {
		event.respondWith(
			(async () => {
				const cache = await caches.open(CACHE_NAME);
				const cached = await cache.match(url.pathname);
				if (cached) return cached;
				const res = await fetch(request);
				if (res.ok) event.waitUntil(cache.put(url.pathname, res.clone()));
				return res;
			})()
		);
		return;
	}

	if (STATIC_SET.has(url.pathname)) {
		event.respondWith(
			(async () => {
				const cache = await caches.open(CACHE_NAME);
				if (url.search) {
					const versions = url.searchParams.getAll('v');
					if (!versions.length) return fetch(request);
					// An older tab can still fetch its immutable copy. Keep each version under its own URL.
					const matches = (res: Response) => {
						const hash = /^(?:W\/)?"([a-f0-9]{16})[a-f0-9]{48}(?:-[a-zA-Z0-9]+)?"$/.exec(res.headers.get('etag') ?? '');
						return hash && versions.length === 1 && versions[0] === hash[1];
					};
					const cached = await cache.match(request);
					if (cached && matches(cached)) return cached;
					const installed = await cache.match(url.pathname);
					if (installed && matches(installed)) return installed;
					const res = await fetch(request);
					if (res.ok && matches(res)) event.waitUntil(cache.put(request, res.clone()));
					return res;
				}
				const cached = await cache.match(url.pathname);
				const refresh = refreshStatic(cache, url.pathname, cached).catch(() => undefined);
				if (cached) {
					event.waitUntil(refresh);
					return cached;
				}
				const fresh = await refresh;
				if (fresh) return fresh;
				throw new Error('Offline, and the file is not in the cache.');
			})()
		);
	}
});

// The refresh of a static file in the background. It sends the ETag of the cached copy itself, so an unchanged file
// costs one 304 answer and no body, whatever the HTTP cache of the browser keeps. A new file replaces the cached copy.
async function refreshStatic(cache: Cache, path: string, cached: Response | undefined): Promise<Response | undefined> {
	const etag = cached?.headers.get('etag');
	const res = await fetch(path, {
		credentials: 'same-origin',
		cache: 'no-store',
		headers: etag ? { 'If-None-Match': etag } : {}
	});
	if (res.status === 304) return cached;
	if (res.ok) await cache.put(path, res.clone());
	return res.ok ? res : undefined;
}

// Android drops new notifications once an app has 50 open; cap open notifications well below 50.
const MAX_OPEN = 20;

self.addEventListener('push', (event) => {
	let title = 'Herdr';
	let body = '';
	let tag = '';
	if (event.data) {
		try {
			const data = event.data.json();
			if (data && typeof data === 'object') {
				if (typeof data.title === 'string' && data.title) title = data.title;
				if (typeof data.body === 'string') body = data.body;
				if (typeof data.tag === 'string' && data.tag.length <= 128) tag = data.tag;
			}
		} catch {
			// Ignore malformed push payloads.
		}
	}
	const options: NotificationOptions & { renotify?: boolean } = tag ? { body, tag, renotify: true } : { body };
	event.waitUntil(
		(async () => {
			try {
				const open = await self.registration.getNotifications();
				const others = tag ? open.filter((n) => n.tag !== tag) : open.slice();
				if (others.length >= MAX_OPEN) {
					const ts = (n: Notification & { timestamp?: unknown }): number =>
						typeof n.timestamp === 'number' && Number.isFinite(n.timestamp) ? n.timestamp : 0;
					others.sort((a, b) => ts(a) - ts(b));
					const drop = others.length - MAX_OPEN + 1;
					for (let i = 0; i < drop; i += 1) {
						try {
							others[i].close();
						} catch {
							// Ignore close failures on individual notifications.
						}
					}
				}
			} catch {
				// Ignore cleanup failures so the new notification still shows.
			}
			await self.registration.showNotification(title, options);
		})()
	);
});

// A tap opens the oldest open item at that moment, not the item of the notification: a Chatr page that is open gets
// the message chat.oldest and moves there (oldest.ts), unless a draft or a send could be lost; else a new window opens
// /chat, whose cold start moves there.
self.addEventListener('notificationclick', (event) => {
	event.notification.close();
	event.waitUntil(
		(async () => {
			const targetUrl = new URL(SHELL_PATH, self.location.origin).href;
			const list = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
			for (const client of list) {
				try {
					const url = new URL(client.url);
					if (url.origin === self.location.origin && (url.pathname === SHELL_PATH || url.pathname.startsWith(SHELL_PATH + '/'))) {
						if ('focus' in client) {
							await client.focus();
							client.postMessage({ type: 'chat.oldest' });
							return;
						}
					}
				} catch {
					// Ignore unparseable client URLs.
				}
			}
			if (self.clients.openWindow) await self.clients.openWindow(targetUrl);
		})()
	);
});
