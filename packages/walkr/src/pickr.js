// Pickr selection, naming, wheel stepping and text/Markdown block structure for Compare and Feedback.
// Pure DOM and state helpers with no external dependency, so the page and JSDOM tests run the same code.

/** Attribute on the Pickr overlay inside an option frame or container. The overlay and its children are never part of a chain or path. */
export const PICKR_OVERLAY_ATTR = "data-walkr-pickr-overlay";

/** Attribute on a leaf block of an inline text/Markdown option. Pickr stops descending at this element. */
export const PICKR_LEAF_ATTR = "data-pickr-leaf";

/** Limits shared by the page and the store. */
export const PICKR_LIMITS = Object.freeze({
  marks: 50,
  component: 200,
  path: 2000,
  text: 200,
  comment: 8000,
});

/** A mark of a legacy client: a star rating of 1 to 4 and no comment (absent or blank). It says nothing now. */
export function legacyRatingOnly(mark) {
  return Number.isInteger(mark.rating) && mark.rating >= 1 && mark.rating <= 4 &&
    (mark.comment === undefined || (typeof mark.comment === "string" && !mark.comment.trim()));
}

/** The saved marks that a view or a reply shows: a legacy rating-only mark is left out, and no mark keeps `rating` or `meaning`. */
export function shownMarks(list) {
  return list
    .filter((mark) => !(Object.hasOwn(mark, "rating") && !(typeof mark.comment === "string" && mark.comment.trim())))
    .map(({ rating: _rating, meaning: _meaning, ...rest }) => rest);
}

const SKIP_TEXT_TAGS = new Set(["script", "style", "noscript", "template"]);

/** The most steps of one walk from a part to its ancestors. A longer walk gives no chain. */
const MAX_STEPS = 512;

/** The most leaf blocks split from one text/Markdown option; any tail stays in one final paragraph so no text is lost. */
const MAX_TEXT_BLOCKS = 2000;

/** The most nested list levels built inside one list; deeper items stay at the deepest open list. */
const MAX_LIST_DEPTH = 16;

const SAFE = new WeakMap();
/**
 * Prebuilt path maps (`byPath`, `byElement`) for each immutable inline tree drawn by `renderTextBlocks`. One map for
 * each window: the app page bundles one copy of this module and loads the Feedback code with another one
 * (src/compare.js, feedbackModule), and the Pickr of the page reads the trees that the Feedback code drew.
 */
const INLINE_INDEX = (globalThis[Symbol.for("walkr.pickr.inlineIndex")] ??= new WeakMap());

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
    owner: getter(Node, "ownerDocument"),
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
    url: getter(Document, "URL"),
    create: method(Document, "createElement"),
    atPoint: method(Document, "elementFromPoint"),
    listen: method(EventTarget, "addEventListener"),
    unlisten: method(EventTarget, "removeEventListener"),
  });
  SAFE.set(win, dom);
  return dom;
}

// The page passes its own safeDom. Without one (a test), the functions below use the window of the page script, and
// in Node, where no such window exists, the window of the test document or element.
const ownDom = (scope) => safeDom(typeof window !== "undefined" ? window : (scope?.defaultView ?? scope?.ownerDocument?.defaultView));

/** The root element of a Pickr scope: `body` for a Document (HTML iframe), or the container Element itself (text/Markdown). */
const pickrRoot = (scope, dom) => (!scope ? null : dom.type(scope) === 9 ? dom.body(scope) : dom.type(scope) === 1 ? scope : null);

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

// Only a checked Splice preview opts in. Other documents keep their saved Pickr paths.
const spliceDocuments = new WeakSet();
export function spliceParts(frameDocument) { spliceDocuments.add(frameDocument); }
const SPLICE_NAMES = ["data-component", "data-c", "data-part"];

/**
 * The path of `el` in a checked Splice preview: its part name, or "" for an unnamed element. The proof check keeps each
 * name unique and short, so a deep part never shares a cut path with another. Null outside a Splice preview.
 */
function splicePath(el, dom) {
  if (!el || dom.type(el) !== 1 || !spliceDocuments.has(dom.owner(el))) return null;
  return SPLICE_NAMES.some((name) => (dom.attr(el, name) ?? "").trim()) ? partName(el, dom) : "";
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
  if (spliceDocuments.has(dom.owner(el))) {
    const part = (dom.attr(el, "data-part") ?? "").trim();
    if (part) return part.slice(0, PICKR_LIMITS.component);
  }
  const id = (dom.attr(el, "id") ?? "").trim();
  if (id) return `#${id}`.slice(0, PICKR_LIMITS.component);
  const tag = dom.tag(el);
  const firstClass = (dom.attr(el, "class") ?? "").trim().split(/\s+/).find(Boolean);
  return (firstClass ? `${tag}.${firstClass}` : tag).slice(0, PICKR_LIMITS.component);
}

/** The step of `el` in a path below `root`: `partName(el)`, plus `[n]` when more than one sibling has the same name. */
export function partStep(el, root, dom) {
  const indexed = root && INLINE_INDEX.get(root)?.byElement.get(el);
  if (indexed) return indexed.step;
  const name = partName(el, dom);
  const parent = name && el !== root ? dom.parent(el) : null;
  if (!parent) return name;
  const same = [];
  for (let child = dom.firstElement(parent); child; child = dom.nextElement(child)) {
    if (!isPickrOverlay(child, dom) && partName(child, dom) === name) same.push(child);
  }
  return same.length > 1 ? `${name}[${same.indexOf(el) + 1}]` : name;
}

/** The steps from the root of `scope` (`body` for a Document, or the container Element) down to `el`, or `[]` when no chain exists. */
export function partPath(el, scope, dom = ownDom(scope)) {
  const index = scope && dom.type(scope) === 1 ? INLINE_INDEX.get(scope) : null;
  if (index) {
    const direct = index.byElement.get(el);
    if (direct && dom.contains(scope, el)) return [...direct.steps];
    const chain = chainFromElement(el, scope, dom);
    const info = chain.length ? index.byElement.get(chain[0]) : null;
    return info ? [...info.steps] : [];
  }
  const chain = chainFromElement(el, scope, dom);
  const root = chain[chain.length - 1];
  return chain.reverse().map((node) => partStep(node, root, dom));
}

/**
 * The path string from the root of `scope` down to `el`, joined with ` > ` and cut to PICKR_LIMITS.path characters.
 * In a checked Splice preview, the part name of `el`.
 */
export function partPathString(el, scope, dom = ownDom(scope)) {
  const splice = splicePath(el, dom);
  if (splice !== null) return dom.contains(pickrRoot(scope, dom), el) ? splice : "";
  const index = scope && dom.type(scope) === 1 ? INLINE_INDEX.get(scope) : null;
  if (index) {
    const direct = index.byElement.get(el);
    if (direct && dom.contains(scope, el)) return direct.path;
    const chain = chainFromElement(el, scope, dom);
    return chain.length ? (index.byElement.get(chain[0])?.path ?? "") : "";
  }
  return partPath(el, scope, dom).join(" > ").slice(0, PICKR_LIMITS.path);
}

/** The first visible text of `el`, with white space folded and cut to PICKR_LIMITS.text characters. */
export function partText(el, dom = ownDom(el)) {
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
 * The ancestor chain from `el` (index 0) up to the root of `scope` (last), or `[]` when `el` is outside the root,
 * in the overlay, or more than MAX_STEPS below the root. For an Element scope (inline text/Markdown option),
 * internal rendering wrappers collapse to their enclosing semantic block.
 */
export function chainFromElement(el, scope, dom = ownDom(scope)) {
  const root = pickrRoot(scope, dom);
  if (!el || dom.type(el) !== 1 || !root || isPickrOverlay(el, dom) || !dom.contains(root, el)) return [];
  const inline = dom.type(scope) === 1;
  const index = inline ? INLINE_INDEX.get(scope) : null;
  const chain = [];
  for (let node = el, steps = 0; node && steps < MAX_STEPS; node = dom.parent(node), steps += 1) {
    if (!index || index.byElement.has(node)) chain.push(node);
    if (node === root) {
      if (inline && !index) {
        for (let i = chain.length - 1; i >= 0; i -= 1) {
          if (dom.hasAttr(chain[i], PICKR_LEAF_ATTR)) return chain.slice(i);
        }
      }
      return chain;
    }
  }
  return [];
}

/** The ancestor chain at viewport coordinates `(x, y)` inside `scope` (Document or Element). */
export function chainAtPoint(scope, x, y, dom = ownDom(scope)) {
  const doc = !scope ? null : dom.type(scope) === 9 ? scope : dom.owner(scope);
  if (!doc) return [];
  return chainFromElement(dom.atPoint(doc, x, y), scope, dom);
}

/** Resolve a saved `path` back to its element inside `scope` (`body` for a Document, or the container Element), or `null` when absent. */
export function findByPath(scope, targetPath, dom = ownDom(scope)) {
  const root = pickrRoot(scope, dom);
  if (!root || typeof targetPath !== "string" || !targetPath) return null;
  if (spliceDocuments.has(dom.type(scope) === 9 ? scope : dom.owner(scope))) {
    const named = [root, ...dom.queryAll(root, SPLICE_NAMES.map((name) => `[${name}]`).join(", "))]
      .filter((node) => !isPickrOverlay(node, dom) && splicePath(node, dom) === targetPath);
    return named.length === 1 ? named[0] : null;
  }
  if (dom.type(scope) === 1) {
    const index = INLINE_INDEX.get(scope);
    if (index) {
      const found = index.byPath.get(targetPath) ?? null;
      return found && dom.contains(scope, found) ? found : null;
    }
  }
  if (partPathString(root, scope, dom) === targetPath) return root;
  const steps = targetPath.split(" > ");
  if (steps[0] === partStep(root, root, dom)) {
    let cur = root;
    for (let i = 1; i < steps.length && cur; i += 1) {
      let next = dom.firstElement(cur);
      while (next && (isPickrOverlay(next, dom) || partStep(next, root, dom) !== steps[i])) next = dom.nextElement(next);
      cur = next;
    }
    if (cur && chainFromElement(cur, scope, dom)[0] === cur && partPathString(cur, scope, dom) === targetPath) return cur;
  }
  for (const node of dom.queryAll(root, "*")) {
    if (!isPickrOverlay(node, dom) && chainFromElement(node, scope, dom)[0] === node && partPathString(node, scope, dom) === targetPath) return node;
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
 * Returns `{ handled, preventDefault, action }`.
 */
export function applyPickrKey(key, { current, onStep, onRemove, onOpenDialog, onResetLevel } = {}) {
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

function splitLines(content) {
  const lines = [];
  let start = 0;
  for (let i = 0; i < content.length; i += 1) {
    const ch = content[i];
    if (ch === "\r" || ch === "\n") {
      const textEnd = i;
      if (ch === "\r" && content[i + 1] === "\n") i += 1;
      lines.push({ text: content.slice(start, textEnd), start, end: i + 1 });
      start = i + 1;
    }
  }
  if (start < content.length) lines.push({ text: content.slice(start), start, end: content.length });
  return lines;
}

const isBlankLine = (line) => /^[ \t]*$/.test(line);

function headingLevel(line) {
  const m = /^ {0,3}(#{1,6})(?:[ \t]+|$)/.exec(line);
  return m ? m[1].length : 0;
}

function fenceOpen(line) {
  let i = 0;
  while (i < 3 && i < line.length && line[i] === " ") i += 1;
  const char = line[i];
  if (char !== "`" && char !== "~") return null;
  const start = i;
  while (i < line.length && line[i] === char) i += 1;
  const len = i - start;
  if (len < 3) return null;
  if (char === "`" && line.indexOf("`", i) !== -1) return null;
  return { char, len };
}

function isFenceClose(line, fence) {
  const m = /^ {0,3}(`{3,}|~{3,})[ \t]*$/.exec(line);
  return Boolean(m && m[1][0] === fence.char && m[1].length >= fence.len);
}

function isThematicBreak(line) {
  if (!/^ {0,3}[-*_]/.test(line)) return false;
  const stripped = line.replace(/[ \t]/g, "");
  return stripped.length >= 3 && (/^-+$/.test(stripped) || /^\*+$/.test(stripped) || /^_+$/.test(stripped));
}

function parseListMarker(line) {
  if (isThematicBreak(line)) return null;
  let indent = 0;
  let idx = 0;
  while (idx < line.length && (line[idx] === " " || line[idx] === "\t")) {
    indent += line[idx] === "\t" ? 4 - (indent % 4) : 1;
    idx += 1;
  }
  const rest = line.slice(idx);
  if (/^[-*+][ \t]+/.test(rest)) return { tag: "ul", indent };
  if (/^\d{1,9}[.)][ \t]+/.test(rest)) return { tag: "ol", indent };
  return null;
}

function topLevelList(line) {
  const m = parseListMarker(line);
  return m && m.indent <= 3 ? m : null;
}

const isBlockquoteLine = (line) => /^ {0,3}>/.test(line);

function isTableDelimiter(line) {
  let trimmed = line.trim();
  if (!trimmed.includes("|")) return false;
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  const cells = trimmed.split("|");
  return cells.length > 0 && cells.every((cell) => /^[ \t]*:?-+:?[ \t]*$/.test(cell));
}

function isTableStart(lines, i) {
  return i + 1 < lines.length && lines[i].text.includes("|") && !isBlankLine(lines[i].text) && isTableDelimiter(lines[i + 1].text);
}

function startsBlock(lines, i) {
  const line = lines[i].text;
  return Boolean(
    headingLevel(line) || fenceOpen(line) || isThematicBreak(line)
    || isBlockquoteLine(line) || topLevelList(line) || isTableStart(lines, i),
  );
}

function firstTextLeaf(node) {
  if (typeof node.start === "number" && node.end > node.start) return node;
  if (node.children) {
    for (const child of node.children) {
      if (child.type !== "gap") {
        const found = firstTextLeaf(child);
        if (found) return found;
      }
    }
  }
  return null;
}

function lastTextLeaf(node) {
  if (node.children) {
    for (let i = node.children.length - 1; i >= 0; i -= 1) {
      const child = node.children[i];
      if (child.type !== "gap") {
        const found = lastTextLeaf(child);
        if (found) return found;
      }
    }
  }
  if (typeof node.start === "number" && node.end > node.start) return node;
  return null;
}

const isSimpleProse = (node) => Boolean(node && (node.tag === "p" || node.tag === "blockquote"));

/** Attach thematic break lines (`---`, `***`, `___`) to the nearest allowed block in one linear forward pass so they stay visible without becoming mark targets. */
function mergeThematicBreaks(blocks) {
  const out = [];
  let i = 0;
  while (i < blocks.length) {
    if (blocks[i].type !== "gap" && blocks[i].type !== "break") {
      out.push(blocks[i]);
      i += 1;
      continue;
    }
    const runStart = i;
    let firstBreak = -1;
    let lastBreak = -1;
    while (i < blocks.length && (blocks[i].type === "gap" || blocks[i].type === "break")) {
      if (blocks[i].type === "break") {
        if (firstBreak < 0) firstBreak = i;
        lastBreak = i;
      }
      i += 1;
    }
    const runEnd = i;
    if (firstBreak < 0) {
      for (let j = runStart; j < runEnd; j += 1) out.push(blocks[j]);
      continue;
    }

    const prev = out.length > 0 ? out[out.length - 1] : null;
    const next = runEnd < blocks.length ? blocks[runEnd] : null;
    if (!prev && !next) {
      for (let j = runStart; j < firstBreak; j += 1) out.push(blocks[j]);
      out.push({ type: "text", start: blocks[firstBreak].start, end: blocks[lastBreak].end });
      for (let j = lastBreak + 1; j < runEnd; j += 1) out.push(blocks[j]);
      continue;
    }

    const prevAdj = prev !== null && firstBreak === runStart;
    const nextAdj = next !== null && lastBreak === runEnd - 1;
    let choosePrev;
    if (prev && !next) choosePrev = true;
    else if (!prev && next) choosePrev = false;
    else if (prevAdj && !nextAdj) choosePrev = true;
    else if (!prevAdj && nextAdj) choosePrev = false;
    else if (isSimpleProse(prev)) choosePrev = true;
    else if (isSimpleProse(next)) choosePrev = false;
    else choosePrev = true;

    if (choosePrev) {
      lastTextLeaf(prev).end = blocks[lastBreak].end;
      for (let j = lastBreak + 1; j < runEnd; j += 1) out.push(blocks[j]);
    } else {
      for (let j = runStart; j < firstBreak; j += 1) out.push(blocks[j]);
      firstTextLeaf(next).start = blocks[firstBreak].start;
    }
  }
  return out;
}

/**
 * Parse text or Markdown content into a deterministic tree of structural blocks with exact `[start, end]` offsets
 * covering the entire source without dropping line breaks or white space.
 * Plain text with no Markdown syntax yields paragraph (`p`) blocks separated by blank-line gaps; Markdown yields
 * headings (`h1`-`h6`) grouped in `section` containers, nested lists (`ul`/`ol` > `li`), fenced code blocks (`pre`),
 * pipe tables (`table` > `tr` with delimiter rows joined to headers), blockquotes (`blockquote`), and paragraphs (`p`),
 * with thematic breaks joined to the nearest allowed block.
 * Never parses HTML; all leaf slices stay literal source text.
 */
export function parseTextBlocks(content) {
  const lines = splitLines(String(content ?? ""));
  const rawBlocks = [];
  let leafCount = 0;
  let i = 0;

  while (i < lines.length) {
    if (isBlankLine(lines[i].text)) {
      const start = lines[i].start;
      let end = lines[i].end;
      i += 1;
      while (i < lines.length && isBlankLine(lines[i].text)) {
        end = lines[i].end;
        i += 1;
      }
      rawBlocks.push({ type: "gap", start, end });
      continue;
    }
    if (leafCount >= MAX_TEXT_BLOCKS) {
      let last = lines.length - 1;
      while (last > i && isBlankLine(lines[last].text)) last -= 1;
      rawBlocks.push({ tag: "p", start: lines[i].start, end: lines[last].end, leaf: true });
      if (last + 1 < lines.length) {
        rawBlocks.push({ type: "gap", start: lines[last + 1].start, end: lines[lines.length - 1].end });
      }
      break;
    }

    const line = lines[i].text;
    const hLevel = headingLevel(line);
    if (hLevel) {
      rawBlocks.push({ tag: `h${hLevel}`, level: hLevel, start: lines[i].start, end: lines[i].end, leaf: true });
      leafCount += 1;
      i += 1;
      continue;
    }

    const fence = fenceOpen(line);
    if (fence) {
      const start = lines[i].start;
      let end = lines[i].end;
      i += 1;
      while (i < lines.length) {
        end = lines[i].end;
        const closing = isFenceClose(lines[i].text, fence);
        i += 1;
        if (closing) break;
      }
      rawBlocks.push({ tag: "pre", start, end, leaf: true });
      leafCount += 1;
      continue;
    }

    if (isThematicBreak(line)) {
      const start = lines[i].start;
      let end = lines[i].end;
      i += 1;
      while (i < lines.length && isThematicBreak(lines[i].text)) {
        end = lines[i].end;
        i += 1;
      }
      rawBlocks.push({ type: "break", start, end });
      continue;
    }

    if (isBlockquoteLine(line)) {
      const start = lines[i].start;
      let end = lines[i].end;
      i += 1;
      while (i < lines.length && isBlockquoteLine(lines[i].text)) {
        end = lines[i].end;
        i += 1;
      }
      rawBlocks.push({ tag: "blockquote", start, end, leaf: true });
      leafCount += 1;
      continue;
    }

    const firstList = topLevelList(line);
    if (firstList) {
      const rootList = { tag: firstList.tag, children: [] };
      const listStack = [{ node: rootList, indent: firstList.indent, lastItem: null }];
      while (i < lines.length && leafCount < MAX_TEXT_BLOCKS) {
        let blankAhead = 0;
        while (i + blankAhead < lines.length && isBlankLine(lines[i + blankAhead].text)) blankAhead += 1;
        if (i + blankAhead >= lines.length) break;
        const nextMarker = parseListMarker(lines[i + blankAhead].text);
        if (!nextMarker) break;
        if (nextMarker.indent < listStack[0].indent) break;
        if (nextMarker.indent === listStack[0].indent && nextMarker.tag !== listStack[0].node.tag) break;

        while (
          listStack.length > 1
          && (listStack[listStack.length - 1].indent > nextMarker.indent
            || (listStack[listStack.length - 1].indent === nextMarker.indent && listStack[listStack.length - 1].node.tag !== nextMarker.tag))
        ) {
          listStack.pop();
        }

        const gapStart = blankAhead > 0 ? lines[i].start : 0;
        const gapEnd = blankAhead > 0 ? lines[i + blankAhead - 1].end : 0;
        i += blankAhead;

        let top = listStack[listStack.length - 1];
        if (nextMarker.indent > top.indent && top.lastItem && listStack.length < MAX_LIST_DEPTH) {
          const parentItem = top.lastItem;
          parentItem.leaf = false;
          if (!parentItem.children) parentItem.children = [];
          if (blankAhead > 0) parentItem.children.push({ type: "gap", start: gapStart, end: gapEnd });
          const childList = { tag: nextMarker.tag, children: [] };
          parentItem.children.push(childList);
          top = { node: childList, indent: nextMarker.indent, lastItem: null };
          listStack.push(top);
        } else if (blankAhead > 0) {
          top.node.children.push({ type: "gap", start: gapStart, end: gapEnd });
        }

        const itemStart = lines[i].start;
        let itemEnd = lines[i].end;
        i += 1;
        while (i < lines.length && !isBlankLine(lines[i].text) && !startsBlock(lines, i) && !parseListMarker(lines[i].text)) {
          itemEnd = lines[i].end;
          i += 1;
        }
        const item = { tag: "li", start: itemStart, end: itemEnd, leaf: true };
        top.node.children.push(item);
        top.lastItem = item;
        leafCount += 1;
      }
      rawBlocks.push(rootList);
      continue;
    }

    if (isTableStart(lines, i)) {
      const rows = [];
      // Join the table delimiter line onto the header row so table syntax stays visible without being its own mark target.
      rows.push({ tag: "tr", start: lines[i].start, end: lines[i + 1].end, leaf: true });
      leafCount += 1;
      i += 2;
      while (i < lines.length && leafCount < MAX_TEXT_BLOCKS) {
        const cur = lines[i].text;
        if (isBlankLine(cur) || !cur.includes("|")) break;
        if (headingLevel(cur) || fenceOpen(cur) || isThematicBreak(cur) || isBlockquoteLine(cur) || topLevelList(cur)) break;
        rows.push({ tag: "tr", start: lines[i].start, end: lines[i].end, leaf: true });
        leafCount += 1;
        i += 1;
      }
      rawBlocks.push({ tag: "table", children: rows });
      continue;
    }

    const start = lines[i].start;
    let end = lines[i].end;
    i += 1;
    while (i < lines.length && !isBlankLine(lines[i].text) && !startsBlock(lines, i)) {
      end = lines[i].end;
      i += 1;
    }
    rawBlocks.push({ tag: "p", start, end, leaf: true });
    leafCount += 1;
  }

  const mergedBlocks = mergeThematicBreaks(rawBlocks);

  // Group headings and their following blocks into nested `<section>` containers so the wheel steps up to a section.
  // Trailing blank-line gaps stay outside closed sections and outside the last section at EOF.
  const root = [];
  const stack = [];
  let pendingGaps = [];
  for (const block of mergedBlocks) {
    if (block.type === "gap") {
      pendingGaps.push(block);
      continue;
    }
    if (block.level) {
      while (stack.length && stack[stack.length - 1].level >= block.level) stack.pop();
      const target = stack.length ? stack[stack.length - 1].node.children : root;
      if (pendingGaps.length) { target.push(...pendingGaps); pendingGaps = []; }
      const section = { tag: "section", children: [block] };
      target.push(section);
      stack.push({ level: block.level, node: section });
    } else {
      const target = stack.length ? stack[stack.length - 1].node.children : root;
      if (pendingGaps.length) { target.push(...pendingGaps); pendingGaps = []; }
      target.push(block);
    }
  }
  if (pendingGaps.length) root.push(...pendingGaps);
  return root;
}

/**
 * Render the semantic block DOM for a text or Markdown option/preview inside `container`, and cache its path maps
 * once for O(1) hit-test and overlay path lookups.
 * `renderLeaf(target, block, slice)` populates each block's literal text (default: text nodes, never HTML).
 */
export function renderTextBlocks(doc, container, content, renderLeaf = null, rootComponent = "option") {
  const source = String(content ?? "");
  const blocks = parseTextBlocks(source);
  const rootName = String(rootComponent ?? "option").trim().slice(0, PICKR_LIMITS.component) || "option";
  container.setAttribute("data-component", rootName);
  container.classList.add("cmp-pk-blocks");
  const fill = renderLeaf ?? ((target, _block, slice) => { target.append(doc.createTextNode(slice)); });

  const byPath = new Map();
  const byElement = new Map();
  const rootPath = rootName.slice(0, PICKR_LIMITS.path);
  byElement.set(container, { step: rootName, steps: [rootName], path: rootPath });
  byPath.set(rootPath, container);

  function build(nodes, parentSteps) {
    const counts = new Map();
    for (const node of nodes) {
      if (node.type) continue;
      const name = (node.component ? String(node.component).trim() : node.tag).slice(0, PICKR_LIMITS.component);
      counts.set(name, (counts.get(name) ?? 0) + 1);
    }
    const seen = new Map();
    const out = [];
    for (const node of nodes) {
      if (node.type === "gap") {
        out.push(doc.createTextNode(source.slice(node.start, node.end)));
        continue;
      }
      if (node.type === "text") {
        const frag = doc.createDocumentFragment();
        fill(frag, node, source.slice(node.start, node.end));
        out.push(frag);
        continue;
      }
      const el = doc.createElement(node.tag);
      if (node.component) el.setAttribute("data-component", node.component);
      const name = (node.component ? String(node.component).trim() : node.tag).slice(0, PICKR_LIMITS.component);
      const index = (seen.get(name) ?? 0) + 1;
      seen.set(name, index);
      const step = counts.get(name) > 1 ? `${name}[${index}]` : name;
      const steps = [...parentSteps, step];
      const path = steps.join(" > ").slice(0, PICKR_LIMITS.path);
      byElement.set(el, { step, steps, path });
      if (!byPath.has(path)) byPath.set(path, el);

      if (node.leaf) {
        el.setAttribute(PICKR_LEAF_ATTR, "true");
        const slice = source.slice(node.start, node.end);
        if (node.tag === "tr") {
          const td = doc.createElement("td");
          fill(td, node, slice);
          el.append(td);
        } else {
          fill(el, node, slice);
        }
      } else {
        if (typeof node.start === "number" && node.end > node.start) {
          fill(el, node, source.slice(node.start, node.end));
        }
        if (node.children?.length) {
          el.append(...build(node.children, steps));
        }
      }
      out.push(el);
    }
    return out;
  }

  container.replaceChildren(...build(blocks, [rootName]));
  INLINE_INDEX.set(container, { byPath, byElement });
  return container;
}
