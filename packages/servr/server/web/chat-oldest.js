// The oldest open item on the phone pages (the inbox and the thread page). servr keeps the open queue: the waiting
// panes and the open owner-rail rows, each with the time at which servr first saw it, the oldest first, and the same
// time in the order of the inbox page, top first (queue_front.py). The page follows it on one EventSource
// (/chat/queue) while it is visible.
//
// The page moves to the first item of the queue (the oldest one):
// - at a cold start (the first page of a new app window) and at a return to the foreground after 30 seconds hidden
//   (the same 30 seconds as the reload of the inbox list);
// - when a new item comes in (a key that this page has not seen), also when a newer item is the new one;
// - when the service worker asks for it (a tap on a notification sends the message chat.oldest).
// A move to a pane opens its thread; a move to an owner row opens the inbox and scrolls the row into view. On the page
// of the item, the page only scrolls the item into view.
//
// No move while a draft or a send could be lost (the rule of the pull hold): while `busy()` (a send waits for its
// result) or `held()` (typed text, an unsent pick, an owner-row draft, a focused input), a line under the header says
// that an older question waits. The move follows when the send ends and the draft is sent or cleared, or at a tap on
// the line: then the thread page keeps its draft first (`keep()`, restored when the owner comes back to that thread),
// the inbox scrolls to the item in place (`revealInPlace`), and a send in flight still delays the move.
// A kept draft stays in sessionStorage until its thread page restored it (readKept, dropKept). While it stays and the
// page can still restore it on this load (`keptReturns()`), the thread page holds its move as well, so the owner sees
// the draft before a move. When the page cannot restore it (the thread ended, or its card stays read-only), the entry
// stays for a later load and holds no move: a move then loses nothing.
export const PATH = "/chat/queue";
export const SEEK_KEY = "chatr.oldest.seek";
export const STARTED_KEY = "chatr.oldest.started";
export const KEEP_PREFIX = "chatr.oldest.keep:";
export const BACK_AFTER_HIDDEN_MS = 30000;
// The screen page of a pane with no chat does not follow the queue: a move there sets no seek mark.
const SCREEN_PREFIX = "/chat/s/";
// A seek mark of the page before (a move, or a reload of the inbox) counts this long.
const SEEK_WINDOW_MS = 20000;
// A refused stream (no session, or all places taken) is tried again after this wait.
const RETRY_MS = 15000;
const REVEAL_STEP_MS = 300;
const REVEAL_TRIES = 30;
const HREF_RE = /^\/chat(?:\/[ts]\/[A-Za-z0-9][A-Za-z0-9._-]*(?:\/[A-Za-z0-9][A-Za-z0-9._-]*)?)?$/;

const quiet = (storage) => ({
  get: (key) => {
    try {
      return storage?.getItem(key) ?? null;
    } catch {
      return null;
    }
  },
  set: (key, value) => {
    try {
      storage?.setItem(key, value);
    } catch {
      // A full or closed storage keeps nothing.
    }
  },
  drop: (key) => {
    try {
      storage?.removeItem(key);
    } catch {
      // Ignore.
    }
  },
});

// Mark the next page load as a seek: the page goes to the oldest item at its first queue answer.
export const markSeek = (storage = globalThis.sessionStorage, now = Date.now) => quiet(storage).set(SEEK_KEY, String(now()));

// The draft that the thread page of `address` kept at a tap on the line: `{text, item, picks}` or null. It stays in
// the storage until the page drops it (dropKept) after the restore; an entry that is no draft is dropped here.
export const readKept = (address, storage = globalThis.sessionStorage) => {
  const store = quiet(storage);
  const raw = store.get(KEEP_PREFIX + address);
  if (raw === null) return null;
  try {
    const kept = JSON.parse(raw);
    if (kept && typeof kept === "object" && !Array.isArray(kept)) return kept;
  } catch {
    // Not JSON: dropped below.
  }
  store.drop(KEEP_PREFIX + address);
  return null;
};

export const keepDraft = (address, kept, storage = globalThis.sessionStorage) => {
  quiet(storage).set(KEEP_PREFIX + address, JSON.stringify(kept));
};

export const dropKept = (address, storage = globalThis.sessionStorage) => quiet(storage).drop(KEEP_PREFIX + address);

// The items of one answer of /chat/queue, or null when the answer is not one.
export const parseItems = (payload) => {
  if (!payload || typeof payload !== "object" || payload.v !== 1 || !Array.isArray(payload.items)) return null;
  const items = [];
  for (const item of payload.items) {
    if (!item || typeof item !== "object" || typeof item.key !== "string" || !Number.isFinite(item.since)) continue;
    if (typeof item.href !== "string" || !HREF_RE.test(item.href)) continue;
    if (item.type === "pane" && typeof item.address === "string" && item.address) items.push(item);
    else if (item.type === "rail" && typeof item.surface === "string" && typeof item.label === "string") items.push(item);
  }
  return items;
};

// The logic of the moves, with no DOM: the page gives each effect as a function.
export function createOldestMover({
  inbox = false,
  address = "",
  busy = () => false,
  held = () => false,
  keptReturns = () => true,
  keep = () => {},
  reveal = () => {},
  revealInPlace = null,
  go,
  show = () => {},
  storage = globalThis.sessionStorage,
  now = Date.now,
}) {
  const store = quiet(storage);
  const cold = store.get(STARTED_KEY) === null;
  store.set(STARTED_KEY, "1");
  const seen = new Set();
  let items = null;
  let first = true;
  let live = false;
  let seeking = false;
  let tapped = false;
  let moved = false;

  const target = () => (items && items.length > 0 ? items[0] : null);
  // A kept draft of this thread that its page did not restore yet, and can still restore on this load: it holds the
  // move like a draft in the composer.
  const keptWaits = () => !inbox && address !== "" && store.get(KEEP_PREFIX + address) !== null && keptReturns();
  // An owner row, and a pane with no page of its own (href /chat), have their place on the inbox.
  const isHere = (item) => (item.type === "rail" || item.href === "/chat" ? inbox : !inbox && item.address === address);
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
    if (isHere(item)) {
      // A thread page is the place of its own question: it never shows the line for it.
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
      // A tap waits for the end of the send.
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
    go(item.href);
  };

  return {
    // One answer of /chat/queue.
    update(payload) {
      const list = parseItems(payload);
      if (list === null) return;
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
    // The stream closed (the page is hidden): the items are old until the next answer.
    pause() {
      live = false;
    },
    // A tap on a notification.
    seek() {
      seeking = true;
      settle();
    },
    // A return to the foreground after BACK_AFTER_HIDDEN_MS.
    back() {
      seeking = true;
      settle();
    },
    // A hold can have ended: a send ended, a draft was sent or cleared, a pick was cleared.
    check() {
      if (seeking) settle();
    },
    // A tap on the line.
    tap() {
      if (!seeking) return;
      tapped = true;
      settle();
    },
    target,
    seeking: () => seeking,
  };
}

// The page follows the service worker: a tap on a notification asks the open page for the oldest item.
export const followWorker = (mover, worker = globalThis.navigator?.serviceWorker) => {
  worker?.addEventListener("message", (event) => {
    if (event.data?.type === "chat.oldest") mover.seek();
  });
};

const cssEscape = (value) => (globalThis.CSS?.escape ? CSS.escape(value) : String(value).replace(/["\\]/g, "\\$&"));

// The element of an item on this page, or null: the open row of the owner rail, the row of a pane on the inbox, or the
// open question or request of the thread.
const elementOf = (item) => {
  if (item.type === "rail") {
    return document.querySelector(`[data-a2ui-surface="${cssEscape(item.surface)}"] `
      + `[data-a2ui-id="${cssEscape(`open_text_${item.label}`)}"]`);
  }
  if (document.querySelector(".chat-inbox-view")) {
    return document.querySelector(`.pane-row[data-address="${cssEscape(item.address)}"]`);
  }
  const questions = document.querySelectorAll("#thread .q-row");
  if (questions.length > 0) return questions[questions.length - 1];
  const request = document.querySelector("#requests > *");
  if (request) return request;
  const ask = document.getElementById("waiting-ask");
  return ask && !ask.hidden ? ask : null;
};

// Scroll the item into view; the page draws it after its socket answers, so try again for a few seconds.
export const revealItem = (item, tries = REVEAL_TRIES) => {
  const node = elementOf(item);
  if (node) {
    node.scrollIntoView({ block: "center" });
    return;
  }
  if (tries > 0) setTimeout(() => revealItem(item, tries - 1), REVEAL_STEP_MS);
};

const LINE_WORDS = {
  pane: "An older question waits. Tap to open it.",
  rail: "An older decision waits. Tap to show it.",
};

// Mount the open queue on a page whose #chat has data-queue="true". Returns the mover, or null.
export function mountOldest({ inbox = false, address = "", busy, held, keptReturns, keep, revealInPlace = null }) {
  const root = document.getElementById("chat");
  if (!root || root.dataset.queue !== "true" || typeof EventSource !== "function") return null;
  const line = document.createElement("p");
  line.id = "oldest-line";
  line.className = "oldest-line";
  line.setAttribute("role", "status");
  line.hidden = true;
  const button = document.createElement("button");
  button.type = "button";
  line.append(button);
  const head = root.querySelector(".app-head");
  if (head) head.after(line);
  else root.prepend(line);

  const mover = createOldestMover({
    inbox,
    address,
    busy,
    held,
    keptReturns,
    keep,
    revealInPlace,
    reveal: (item) => revealItem(item),
    go: (href) => location.assign(href),
    show: (item) => {
      button.textContent = item ? LINE_WORDS[item.type] : "";
      line.hidden = !item;
    },
  });
  button.addEventListener("click", () => mover.tap());

  let source = null;
  let retry = null;
  const close = () => {
    if (retry !== null) clearTimeout(retry);
    retry = null;
    source?.close();
    source = null;
    mover.pause();
  };
  const open = () => {
    if (source || retry !== null || document.hidden) return;
    const current = new EventSource(PATH);
    source = current;
    current.addEventListener("message", (event) => {
      if (source !== current) return;
      try {
        mover.update(JSON.parse(event.data));
      } catch {
        // An answer that is no JSON changes nothing.
      }
    });
    current.addEventListener("error", () => {
      // A lost connection: EventSource connects again by itself. A refused one (401, 503) stays closed: try later.
      if (source !== current || current.readyState !== EventSource.CLOSED) return;
      close();
      retry = setTimeout(() => {
        retry = null;
        open();
      }, RETRY_MS);
    });
  };

  let hiddenSince = document.hidden ? Date.now() : null;
  const backAfterLongHide = () => {
    const since = hiddenSince;
    hiddenSince = null;
    return since !== null && Date.now() - since >= BACK_AFTER_HIDDEN_MS;
  };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      hiddenSince ??= Date.now();
      close();
      return;
    }
    if (backAfterLongHide()) mover.back();
    open();
  });
  window.addEventListener("pagehide", () => {
    hiddenSince ??= Date.now();
    close();
  });
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    if (backAfterLongHide()) mover.back();
    open();
  });
  followWorker(mover);
  // A hold can end at a click (a pick cleared, a send), at typed input and when the focus leaves an input.
  const check = () => setTimeout(() => mover.check(), 0);
  document.addEventListener("click", check);
  document.addEventListener("input", check);
  document.addEventListener("focusout", check);
  open();
  return mover;
}
