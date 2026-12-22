// The oldest open item on the inbox: the rules of packages/servr/server/web/chat-oldest.js (the thread page keeps the
// classic script). servr keeps the open queue: the waiting panes and the open owner-rail rows, the oldest first
// (queue_front.py). The page follows it on one EventSource (/chat/queue) while it is visible.
//
// The page moves to the first item of the queue (the oldest one) at a cold start (the first page of a new app window),
// at a return to the foreground after 30 seconds hidden, when a new item comes in, and when the service worker asks for
// it (a tap on a notification). A move to a pane opens its thread; an owner row, or a pane with no page of its own, has
// its place on the inbox, and the inbox scrolls it into view.
//
// No move while a draft or a send could be lost (the rule of the pull hold): while `busy()` (a send waits for its
// result) or `held()` (an unsent pick, an owner-row draft, a focused input), a line under the header says that an older
// question waits. The move follows when the hold ends, or at a tap on the line: then the inbox scrolls to the item in
// place (`revealInPlace`), and a send in flight still delays the move. The keys in sessionStorage are the ones of
// chat-oldest.js, so the thread page and the inbox share the seek mark.
export const PATH = '/chat/queue';
export const SEEK_KEY = 'chatr.oldest.seek';
export const STARTED_KEY = 'chatr.oldest.started';
export const KEEP_PREFIX = 'chatr.oldest.keep:';
export const BACK_AFTER_HIDDEN_MS = 30000;
const SCREEN_PREFIX = '/chat/s/';
const SEEK_WINDOW_MS = 20000;
export const RETRY_MS = 15000;
const HREF_RE = /^\/chat(?:\/[ts]\/[A-Za-z0-9][A-Za-z0-9._-]*(?:\/[A-Za-z0-9][A-Za-z0-9._-]*)?)?$/;

export type QueueItem =
	| { type: 'pane'; key: string; since: number; href: string; address: string; kind?: string | null }
	| { type: 'rail'; key: string; since: number; href: string; surface: string; label: string; address?: string };
type StorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> | null | undefined;

const quiet = (storage: StorageLike) => ({
	get: (key: string): string | null => {
		try {
			return storage?.getItem(key) ?? null;
		} catch {
			return null;
		}
	},
	set: (key: string, value: string) => {
		try {
			storage?.setItem(key, value);
		} catch {
			// A full or closed storage keeps nothing.
		}
	},
	drop: (key: string) => {
		try {
			storage?.removeItem(key);
		} catch {
			// Ignore.
		}
	}
});

const session = (): StorageLike => (typeof sessionStorage === 'undefined' ? null : sessionStorage);

// Mark the next page load as a seek: the page goes to the oldest item at its first queue answer.
export const markSeek = (storage: StorageLike = session(), now = Date.now) => quiet(storage).set(SEEK_KEY, String(now()));

// The items of one answer of /chat/queue, or null when the answer is not one.
export const parseItems = (payload: unknown): QueueItem[] | null => {
	const data = payload as { v?: unknown; items?: unknown } | null;
	if (!data || typeof data !== 'object' || data.v !== 1 || !Array.isArray(data.items)) return null;
	const items: QueueItem[] = [];
	for (const raw of data.items as Record<string, unknown>[]) {
		if (!raw || typeof raw !== 'object' || typeof raw.key !== 'string' || !Number.isFinite(raw.since)) continue;
		if (typeof raw.href !== 'string' || !HREF_RE.test(raw.href)) continue;
		if (raw.type === 'pane' && typeof raw.address === 'string' && raw.address) items.push(raw as QueueItem);
		else if (raw.type === 'rail' && typeof raw.surface === 'string' && typeof raw.label === 'string') items.push(raw as QueueItem);
	}
	return items;
};

export type MoverOptions = {
	inbox?: boolean;
	address?: string;
	busy?: () => boolean;
	held?: () => boolean;
	keptReturns?: () => boolean;
	keep?: () => void;
	reveal?: (item: QueueItem) => void;
	revealInPlace?: ((item: QueueItem) => void) | null;
	// A split inbox handles all destinations locally, without leaving /chat or consuming its mover.
	openHere?: (item: QueueItem) => void;
	onQueue?: (items: QueueItem[] | null) => void;
	go?: (href: string) => void;
	show?: (item: QueueItem | null) => void;
	storage?: StorageLike;
	now?: () => number;
};

// The logic of the moves, with no DOM: the page gives each effect as a function (createOldestMover of chat-oldest.js).
export function createOldestMover({
	inbox = false,
	address = '',
	busy = () => false,
	held = () => false,
	keptReturns = () => true,
	keep = () => {},
	reveal = () => {},
	revealInPlace = null,
	openHere,
	onQueue = () => {},
	go,
	show = () => {},
	storage = session(),
	now = Date.now
}: MoverOptions) {
	const store = quiet(storage);
	const cold = store.get(STARTED_KEY) === null;
	store.set(STARTED_KEY, '1');
	const seen = new Set<string>();
	let items: QueueItem[] | null = null;
	let first = true;
	let live = false;
	let seeking = false;
	let tapped = false;
	let moved = false;

	const target = () => (items && items.length > 0 ? items[0] : null);
	const keptWaits = () => !inbox && address !== '' && store.get(KEEP_PREFIX + address) !== null && keptReturns();
	const isHere = (item: QueueItem) => (item.type === 'rail' || item.href === '/chat' ? inbox : !inbox && item.address === address);
	const done = () => {
		seeking = false;
		tapped = false;
		show(null);
	};

	const settle = () => {
		if (moved || !seeking || !live) return;
		const item = target();
		if (!item) {
			done();
			return;
		}
		const hold = busy() || held() || keptWaits();
		if (openHere) {
			if (busy() || (hold && !tapped)) return show(item);
			done();
			openHere(item);
			return;
		}
		if (isHere(item)) {
			if (!inbox) {
				if (!hold) reveal(item);
				done();
				return;
			}
			if (hold && !tapped) {
				show(item);
				return;
			}
			reveal(item);
			done();
			return;
		}
		if (hold && !tapped) {
			show(item);
			return;
		}
		if (busy()) {
			show(item);
			return;
		}
		if (held() || keptWaits()) {
			if (revealInPlace) {
				revealInPlace(item);
				done();
				return;
			}
			keep();
		}
		moved = true;
		show(null);
		if (!item.href.startsWith(SCREEN_PREFIX)) store.set(SEEK_KEY, String(now()));
		go?.(item.href);
	};

	return {
		update(payload: unknown) {
			const list = parseItems(payload);
			if (list === null) {
				live = false;
				show(null);
				onQueue(null);
				return;
			}
			onQueue(list);
			const fresh = list.some((item) => !seen.has(item.key));
			for (const item of list) seen.add(item.key);
			items = list;
			live = true;
			if (first) {
				first = false;
				const at = Number(store.get(SEEK_KEY));
				store.drop(SEEK_KEY);
				if (cold || (at > 0 && now() - at >= 0 && now() - at < SEEK_WINDOW_MS)) seeking = true;
			} else if (fresh) {
				seeking = true;
			}
			settle();
		},
		pause(keepList = false) {
			live = false;
			show(null);
			if (!keepList) onQueue(null);
		},
		seek() {
			seeking = true;
			settle();
		},
		back() {
			seeking = true;
			settle();
		},
		check() {
			if (seeking) settle();
		},
		tap() {
			if (!live) return;
			seeking = true;
			tapped = true;
			settle();
		},
		target: () => live ? target() : null,
		seeking: () => seeking
	};
}
export type OldestMover = ReturnType<typeof createOldestMover>;

export const LINE_WORDS: Record<QueueItem['type'], string> = {
	pane: 'An older question waits. Tap to open it.',
	rail: 'An older decision waits. Tap to show it.'
};

type SourceLike = {
	readyState: number;
	close(): void;
	addEventListener(type: 'message', listener: (event: { data: unknown }) => void): void;
	addEventListener(type: 'error', listener: () => void): void;
};

// The stream of the queue for one mover: open while the page is visible, closed while it is hidden; a refused stream
// (401, 503) is tried again after RETRY_MS. A reconnect gives the mover the queue again and keeps every other state of
// the page.
export function followQueue(
	mover: OldestMover,
	open: (path: string) => SourceLike = (path) => new EventSource(path),
	isHidden: () => boolean = () => document.hidden
) {
	let source: SourceLike | null = null;
	let retry: ReturnType<typeof setTimeout> | null = null;
	let reconnect: ReturnType<typeof setTimeout> | undefined;
	const cancelReconnect = () => {
		clearTimeout(reconnect);
		reconnect = undefined;
	};
	const close = () => {
		cancelReconnect();
		if (retry !== null) clearTimeout(retry);
		retry = null;
		source?.close();
		source = null;
		mover.pause();
	};
	const start = () => {
		if (source || retry !== null || isHidden()) return;
		const current = open(PATH);
		source = current;
		current.addEventListener('message', (event) => {
			if (source !== current) return;
			cancelReconnect();
			try {
				mover.update(JSON.parse(String(event.data)));
			} catch {
				mover.pause();
			}
		});
		current.addEventListener('error', () => {
			if (source !== current) return;
			if (current.readyState !== 2) {
				// Keep the last badges, but never move on a stale queue.
				mover.pause(true);
				reconnect ??= setTimeout(() => mover.pause(), RETRY_MS);
				return;
			}
			close();
			retry = setTimeout(() => {
				retry = null;
				start();
			}, RETRY_MS);
		});
	};
	return { start, close };
}

const cssEscape = (value: string) =>
	typeof globalThis.CSS?.escape === 'function' ? CSS.escape(value) : value.replace(/["\\]/g, '\\$&');

// The element of an item on the inbox: the open row of the owner rail, or the row of a pane.
const elementOf = (item: QueueItem): Element | null => {
	if (item.type === 'rail') {
		return document.querySelector(
			`[data-a2ui-surface="${cssEscape(item.surface)}"] [data-a2ui-id="${cssEscape(`open_text_${item.label}`)}"]`
		);
	}
	return document.querySelector(`.pane-row[data-address="${cssEscape(item.address)}"]`);
};

// Scroll the item into view; the page draws it after its socket answers, so try again for a few seconds.
export const revealItem = (item: QueueItem, tries = 30): void => {
	const node = elementOf(item);
	if (node) {
		node.scrollIntoView({ block: 'center' });
		return;
	}
	if (tries > 0) setTimeout(() => revealItem(item, tries - 1), 300);
};
