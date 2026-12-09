// The first read of the Walkr page. The fallback page (src/app.html) starts GET /_walkr/compare/api/history while the
// browser parses it, so the read does not wait for the app code. The page code (bootCompare of src/compare.js) gets
// that answer through the fetch function of firstReadFetch; each other call goes to the network as before.
// The script of src/app.html that starts the read stands before each stylesheet, because a stylesheet that loads holds
// back each later inline script. It has no comment there: a comment in app.html ships in each page.
export const FIRST_READ = '/_walkr/compare/api/history';

type FirstReadWindow = Window & { walkrFirstRead?: Promise<Response> };

/**
 * A fetch function for bootCompare: its first GET of FIRST_READ answers with the read that the fallback page started,
 * once. A read that failed on the network is sent again. When `yieldTask` is true (the server already painted the
 * first view and Svelte mounted its rows), wait one macrotask before delivering the already-settled response so the
 * initial bundle evaluation + mount and the first API render do not stack into one >50 ms long task on slow CPUs.
 */
export function firstReadFetch(win: FirstReadWindow, yieldTask = false): typeof fetch {
	const plain: typeof fetch = (input, init) => win.fetch(input, init);
	let early = win.walkrFirstRead;
	win.walkrFirstRead = undefined;
	return (input, init) => {
		if (early && input === FIRST_READ && (init?.method ?? 'GET') === 'GET') {
			const taken = early;
			early = undefined;
			const deliver = () => taken.catch(() => plain(input, init));
			return yieldTask ? new Promise((resolve) => win.setTimeout(() => resolve(deliver()), 0)) : deliver();
		}
		return plain(input, init);
	};
}

/**
 * The fallback page holds the page token on <html>, so that its first read can start before the stylesheets
 * (src/app.html). The page code reads the token from <body>: this copies it there.
 */
export function copyToken(doc: Document): void {
	const held = doc.documentElement.dataset.token;
	if (held !== undefined) doc.body.dataset.token = held;
}
