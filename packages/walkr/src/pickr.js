// Pickr selection, naming, wheel stepping and rating rules for HTML options in Compare.
// Pure DOM and state helpers with no external dependency, so the page and JSDOM tests run the same code.

/** Attribute on the Pickr overlay inside an option frame. The overlay and its children are never part of a chain or path. */
export const PICKR_OVERLAY_ATTR = "data-walkr-pickr-overlay";

/** Limits shared by the page and the store. */
export const PICKR_LIMITS = Object.freeze({
  marks: 50,
  component: 200,
  path: 2000,
  text: 200,
  comment: 8000,
});

/** The four star ratings and their meanings. The store sets `meaning` from `rating` using `slug`. */
export const PICKR_RATINGS = Object.freeze({
  1: Object.freeze({ rating: 1, slug: "do-not-use", short: "do not use", text: "Bad. Do not use it." }),
  2: Object.freeze({ rating: 2, slug: "redeeming", short: "redeeming", text: "It has redeeming qualities. See the comment." }),
  3: Object.freeze({ rating: 3, slug: "like-needs-work", short: "like, needs work", text: "I like it or its concept, but it needs improvement or an alternate." }),
  4: Object.freeze({ rating: 4, slug: "use", short: "use / adapt", text: "Use it, or adapt the concept." }),
});

const SKIP_TEXT_TAGS = new Set(["script", "style", "noscript", "template"]);

/** The most steps of one walk from a part to its ancestors. A longer walk gives no chain. */
const MAX_STEPS = 512;

const SAFE = new WeakMap();

/**
 * Reads and calls on the nodes of an untrusted option, through the prototypes of the trusted window `win`.
 * An option controls its ids and names, and a `<form>` or a document gives a named child in place of its own property
 * (DOM clobbering): `form.parentElement` can be an `<input>`. A prototype accessor always gives the true value, also
 * for a node of another window. So no Pickr code reads `node.x` of an option; it calls these functions.
 */
export function safeDom(win) {
  if (SAFE.has(win)) return SAFE.get(win);
  const { Node, Element, HTMLElement, Document, EventTarget } = win;
  const getter = (type, name) => {
    const get = Object.getOwnPropertyDescriptor(type.prototype, name)?.get;
    return (node) => (get ? get.call(node) : undefined);
  };
  const setter = (type, name) => {
    const { set } = Object.getOwnPropertyDescriptor(type.prototype, name);
    return (node, value) => { set.call(node, value); };
  };
  // JSDOM has no layout, so it has no elementFromPoint and no scrollIntoView.
  const method = (type, name) => {
    const call = type.prototype[name];
    return (node, ...args) => (call ? call.call(node, ...args) : undefined);
  };
  const tagName = getter(Element, "tagName");
  const editable = getter(HTMLElement, "isContentEditable");
  const dom = Object.freeze({
    type: getter(Node, "nodeType"),
    parent: getter(Node, "parentElement"),
    firstNode: getter(Node, "firstChild"),
    nextNode: getter(Node, "nextSibling"),
    value: getter(Node, "nodeValue"),
    contains: method(Node, "contains"),
    append: method(Node, "appendChild"),
    setText: setter(Node, "textContent"),
    tag: (el) => String(tagName(el) ?? "").toLowerCase(),
    firstElement: getter(Element, "firstElementChild"),
    nextElement: getter(Element, "nextElementSibling"),
    attr: method(Element, "getAttribute"),
    hasAttr: method(Element, "hasAttribute"),
    setAttr: method(Element, "setAttribute"),
    queryAll: method(Element, "querySelectorAll"),
    rect: method(Element, "getBoundingClientRect"),
    scrollIntoView: method(Element, "scrollIntoView"),
    remove: method(Element, "remove"),
    replaceChildren: method(Element, "replaceChildren"),
    style: getter(HTMLElement, "style"),
    // A part that is not an HTML element (an SVG shape) has no such property.
    editable: (el) => { try { return Boolean(editable(el)); } catch { return false; } },
    body: getter(Document, "body"),
    root: getter(Document, "documentElement"),
    active: getter(Document, "activeElement"),
    create: method(Document, "createElement"),
    atPoint: method(Document, "elementFromPoint"),
    listen: method(EventTarget, "addEventListener"),
    unlisten: method(EventTarget, "removeEventListener"),
  });
  SAFE.set(win, dom);
  return dom;
}

// The page passes its own safeDom. Without one (a test), the functions below use the window of the page script, and
// in Node, where no such window exists, the window of the test document.
const ownDom = (doc) => safeDom(typeof window !== "undefined" ? window : doc.defaultView);

/** True when `value` is a whole number from 1 to 4. */
export function isPickrRating(value) {
  return Number.isInteger(value) && value >= 1 && value <= 4;
}

/** The store slug (`do-not-use`, `redeeming`, `like-needs-work`, `use`) for a rating from 1 to 4, or null. */
export function pickrMeaning(rating) {
  return isPickrRating(rating) ? PICKR_RATINGS[rating].slug : null;
}

/** True when `node` is the Pickr overlay or sits inside it, and for a node with more than MAX_STEPS ancestors. */
export function isPickrOverlay(node, dom) {
  let cur = node;
  for (let steps = 0; cur; steps += 1) {
    if (steps >= MAX_STEPS) return true;
    if (dom.type(cur) === 1 && dom.hasAttr(cur, PICKR_OVERLAY_ATTR)) return true;
    cur = dom.parent(cur);
  }
  return false;
}

/**
 * The name of one element: `data-component` or `data-c`, else `#id`, else `tag.firstClass`, else `tag`.
 * Cut to PICKR_LIMITS.component characters.
 */
export function partName(el, dom) {
  if (!el || dom.type(el) !== 1) return "";
  const comp = (dom.attr(el, "data-component") ?? "").trim();
  if (comp) return comp.slice(0, PICKR_LIMITS.component);
  const shortComp = (dom.attr(el, "data-c") ?? "").trim();
  if (shortComp) return shortComp.slice(0, PICKR_LIMITS.component);
  const id = (dom.attr(el, "id") ?? "").trim();
  if (id) return `#${id}`.slice(0, PICKR_LIMITS.component);
  const tag = dom.tag(el);
  const firstClass = (dom.attr(el, "class") ?? "").trim().split(/\s+/).find(Boolean);
  return (firstClass ? `${tag}.${firstClass}` : tag).slice(0, PICKR_LIMITS.component);
}

/** The step of `el` in a path below `root`: `partName(el)`, plus `[n]` when more than one sibling has the same name. */
export function partStep(el, root, dom) {
  const name = partName(el, dom);
  const parent = name && el !== root ? dom.parent(el) : null;
  if (!parent) return name;
  const same = [];
  for (let child = dom.firstElement(parent); child; child = dom.nextElement(child)) {
    if (!isPickrOverlay(child, dom) && partName(child, dom) === name) same.push(child);
  }
  return same.length > 1 ? `${name}[${same.indexOf(el) + 1}]` : name;
}

/** The steps from the body of `doc` down to `el`, or `[]` when chainFromElement gives no chain. */
export function partPath(el, doc, dom = ownDom(doc)) {
  const chain = chainFromElement(el, doc, dom);
  const body = chain[chain.length - 1];
  return chain.reverse().map((node) => partStep(node, body, dom));
}

/** The path string from the body of `doc` down to `el`, joined with ` > ` and cut to PICKR_LIMITS.path characters. */
export function partPathString(el, doc, dom = ownDom(doc)) {
  return partPath(el, doc, dom).join(" > ").slice(0, PICKR_LIMITS.path);
}

/** The first visible text of `el`, with white space folded and cut to PICKR_LIMITS.text characters. */
export function partText(el, dom) {
  if (!el || dom.type(el) !== 1 || isPickrOverlay(el, dom)) return "";
  const chunks = [];
  let rawLen = 0;
  const limit = PICKR_LIMITS.text * 4;
  function walk(node, depth) {
    if (rawLen >= limit || depth > MAX_STEPS) return;
    const type = dom.type(node);
    if (type === 3) {
      const value = dom.value(node);
      if (value) {
        chunks.push(value);
        rawLen += value.length;
      }
      return;
    }
    if (type !== 1) return;
    if (dom.hasAttr(node, PICKR_OVERLAY_ATTR) || dom.hasAttr(node, "hidden") || SKIP_TEXT_TAGS.has(dom.tag(node))) return;
    for (let child = dom.firstNode(node); child; child = dom.nextNode(child)) walk(child, depth + 1);
  }
  walk(el, 0);
  return chunks.join("").replace(/\s+/g, " ").trim().slice(0, PICKR_LIMITS.text);
}

/**
 * The ancestor chain from `el` (index 0) up to the body of `doc` (last), or `[]` when `el` is outside the body, in the
 * overlay, or more than MAX_STEPS below the body.
 */
export function chainFromElement(el, doc, dom = ownDom(doc)) {
  const body = doc ? dom.body(doc) : null;
  if (!el || dom.type(el) !== 1 || !body || isPickrOverlay(el, dom) || !dom.contains(body, el)) return [];
  const chain = [];
  for (let node = el; node && chain.length < MAX_STEPS; node = dom.parent(node)) {
    chain.push(node);
    if (node === body) return chain;
  }
  return [];
}

/** The ancestor chain at viewport coordinates `(x, y)` inside `doc`. */
export function chainAtPoint(doc, x, y, dom = ownDom(doc)) {
  return chainFromElement(dom.atPoint(doc, x, y), doc, dom);
}

/** Resolve a saved `path` back to its element inside the body of `doc`, or `null` when absent. */
export function findByPath(doc, targetPath, dom = ownDom(doc)) {
  const body = doc ? dom.body(doc) : null;
  if (!body || typeof targetPath !== "string" || !targetPath) return null;
  if (partPathString(body, doc, dom) === targetPath) return body;
  const steps = targetPath.split(" > ");
  if (steps[0] === partStep(body, body, dom)) {
    let cur = body;
    for (let i = 1; i < steps.length && cur; i += 1) {
      let next = dom.firstElement(cur);
      while (next && (isPickrOverlay(next, dom) || partStep(next, body, dom) !== steps[i])) next = dom.nextElement(next);
      cur = next;
    }
    if (cur && partPathString(cur, doc, dom) === targetPath) return cur;
  }
  for (const node of dom.queryAll(body, "*")) {
    if (!isPickrOverlay(node, dom) && partPathString(node, doc, dom) === targetPath) return node;
  }
  return null;
}

/**
 * Where the reticle label goes for a part from `top` to `bottom` in a frame of height `frame`: above the part, else
 * below it, else inside it at its bottom edge. `room` is the height of the label with its distance to the part.
 */
export function labelPlace(top, bottom, room, frame) {
  if (top >= room) return "above";
  return bottom + room <= frame ? "below" : "inside";
}

/**
 * The index in `chain` for the kept depth `level` below the root (`body` has depth 0).
 * When `level` is null, returns 0 (the deepest part). When the chain is shallower than `level`, returns 0.
 */
export function selectChainIndex(chain, level) {
  if (!Array.isArray(chain) || !chain.length) return -1;
  if (level === null || level === undefined) return 0;
  return Math.max(0, Math.min(chain.length - 1, chain.length - 1 - level));
}

/** Apply hover over `chain`, preserving the kept depth `level` below `body`. */
export function hoverSelection(selection, chain) {
  const level = selection?.level ?? null;
  if (!Array.isArray(chain) || !chain.length) return { chain: [], current: null, level };
  const index = selectChainIndex(chain, level);
  return { chain, current: chain[index], level };
}

/**
 * Step along `selection.chain`: `dir > 0` moves outward to the next larger part (parent);
 * `dir < 0` moves inward to the next smaller part (child). Stops at either end and reports `boundary`.
 * Reaching the deepest part (index 0) clears the kept depth (`level = null`).
 */
export function stepSelection(selection, dir) {
  const chain = selection?.chain ?? [];
  const current = selection?.current ?? null;
  const level = selection?.level ?? null;
  if (!current || !chain.length) return { chain, current, level, moved: false, boundary: null };
  const index = chain.indexOf(current);
  if (index < 0) return { chain, current, level, moved: false, boundary: null };
  const next = index + (dir > 0 ? 1 : -1);
  if (next < 0) return { chain, current, level, moved: false, boundary: "inner" };
  if (next >= chain.length) return { chain, current, level, moved: false, boundary: "outer" };
  return {
    chain,
    current: chain[next],
    level: next === 0 ? null : chain.length - 1 - next,
    moved: true,
    boundary: null,
  };
}

/**
 * Throttle wheel steps so a trackpad does not run through the chain.
 * `deltaY > 0` returns +1 (larger part); `deltaY < 0` returns -1 (smaller part); 0 means wait.
 */
export function createWheelStepper({ threshold = 24, intervalMs = 70 } = {}) {
  let acc = 0;
  let last = -Infinity;
  return {
    feed(deltaY, now) {
      if (!Number.isFinite(deltaY) || deltaY === 0) return 0;
      if (acc !== 0 && Math.sign(deltaY) !== Math.sign(acc)) acc = 0;
      acc += deltaY;
      if (Math.abs(acc) >= threshold && now - last >= intervalMs) {
        const dir = acc > 0 ? 1 : -1;
        acc = 0;
        last = now;
        return dir;
      }
      return 0;
    },
    reset() {
      acc = 0;
      last = -Infinity;
    },
  };
}

/**
 * Handle one Pickr key while the reticle shows on `current`.
 * Returns `{ handled, preventDefault, action, rating? }`.
 */
export function applyPickrKey(key, { current, existingComment = "", onStep, onSetRating, onRemove, onOpenDialog, onResetLevel } = {}) {
  if (!current) return { handled: false, preventDefault: false };
  const k = String(key ?? "").toLowerCase();
  if (k === "[") {
    onStep?.(1);
    return { handled: true, preventDefault: true, action: "step" };
  }
  if (k === "]") {
    onStep?.(-1);
    return { handled: true, preventDefault: true, action: "step" };
  }
  if (/^[1-4]$/.test(k)) {
    const rating = Number(k);
    onSetRating?.(current, rating);
    if (rating === 2 && !String(existingComment).trim()) onOpenDialog?.(current, rating);
    return { handled: true, preventDefault: true, action: "rate", rating };
  }
  if (k === "0" || k === "delete" || k === "backspace") {
    onRemove?.(current);
    return { handled: true, preventDefault: true, action: "remove" };
  }
  if (k === "c" || k === "enter") {
    onOpenDialog?.(current);
    return { handled: true, preventDefault: true, action: "dialog" };
  }
  if (k === "escape") {
    onResetLevel?.();
    return { handled: true, preventDefault: false, action: "reset" };
  }
  return { handled: false, preventDefault: false };
}
