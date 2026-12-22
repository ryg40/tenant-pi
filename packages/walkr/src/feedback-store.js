import { constants } from "node:fs";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { randomBytes, randomUUID } from "node:crypto";
import { canonical, capture, fail, hash, id, inspect, readBytes } from "./store-files.js";
import { ARCHIVED, LISTED, deleteSession, moveSession, privateDir, syncDir } from "./store-archive.js";
import { isCanonicalAbsolute } from "./canonical-path.js";
import { POSIX_ONLY_CODE, posixOnlyRefusal } from "./posix-only.js";
import { PICKR_LIMITS, legacyRatingOnly, shownMarks } from "./pickr.js";
import { REPO_NAME, isHerdrWorkspace } from "./session-origin.js";

export const SCHEMA = "walkr-feedback-session";
export const VERSION = 1;
const RECORD = "session.json";
const SESSION = /^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$/;
const WORKFLOW = /^[a-z0-9][a-z0-9-]{0,63}$/;
const REPO = REPO_NAME;
const FORMATS = new Set(["html", "text", "markdown"]);

export const KINDS = Object.freeze(["component", "decision", "grill"]);
export const LAYOUTS = Object.freeze(["single", "list", "tree"]);
export const ITEM_STATUS = Object.freeze(["open", "settled", "skipped"]);
/** The widths of a Feedback tile (the optional item field `tileWidth`). src/a2ui.js keeps the same list. */
export const TILE_WIDTHS = Object.freeze(["full", "half", "third"]);
export const ACTIONS = Object.freeze({
  "accept-revise": Object.freeze(["accept", "another-round"]),
  "submit-revise": Object.freeze(["submit", "another-round"]),
  "accept-only": Object.freeze(["accept"]),
  "submit-only": Object.freeze(["submit"]),
});
export const LIMITS = Object.freeze({
  items: [1, 12],
  options: [2, 3],
  content: 1024 * 1024,
  overview: 256 * 1024,
  text: 8000,
  prompt: 4000,
  summary: 2000,
  settledAnswer: 500,
  short: 200,
  branch: 120,
  clarifications: 12,
  rounds: 20,
  /** One failure reason of a Splice job in the renderer state. */
  reason: 300,
  /** The start height in pixels of an HTML frame that a preview or an overview may request. */
  frameHeight: Object.freeze([160, 1200]),
});

const queues = new Map();

/** The configured Feedback root, by default ~/.local/.walkr/feedback. Tests and trials set HUMAN_REVIEW_FEEDBACK_ROOT. */
export function feedbackRoot(env = process.env, home = os.homedir()) {
  return env.HUMAN_REVIEW_FEEDBACK_ROOT || path.join(home, ".local", ".walkr", "feedback");
}

export function sessionName(value) {
  if (typeof value !== "string" || !SESSION.test(value)) fail("INVALID_ID", "Unknown Feedback session ID format.");
  return value;
}

function shape(value, required, optional = []) {
  const ok = value !== null && typeof value === "object" && !Array.isArray(value) &&
    required.every((key) => Object.hasOwn(value, key)) &&
    Object.keys(value).every((key) => required.includes(key) || optional.includes(key));
  if (!ok) fail("INVALID_REQUEST", `Expected fields ${required.join(", ")}${optional.length ? ` and optional ${optional.join(", ")}` : ""}.`);
  return value;
}

function text(value, name, { max = LIMITS.text, optional = false, empty = false } = {}) {
  if (value === undefined && optional) return undefined;
  if (typeof value !== "string" || (!empty && !value.trim()) || value.length > max) {
    fail("INVALID_REQUEST", `${name} must be ${empty ? "a" : "a nonempty"} string of at most ${max} characters.`);
  }
  return value;
}

function shortId(value, name) {
  id(value);
  if (value.length > LIMITS.short) fail("INVALID_ID", `${name} must be at most ${LIMITS.short} characters.`);
  return value;
}

function tokenId(value, name) {
  shortId(value, name);
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(value)) {
    fail("INVALID_ID", `${name} uses 1-64 letters, digits, dots, underscores or hyphens.`);
  }
  return value;
}

/**
 * Check one preview or overview block. `fit` allows the field `fit` (a component preview only): `"content"` asks the page
 * to size the frame to its whole document. It never stands beside `height`.
 */
function contentBlock(value, name, max = LIMITS.content, { fit = false } = {}) {
  shape(value, ["format", "content"], fit ? ["height", "fit"] : ["height"]);
  if (!FORMATS.has(value.format)) fail("INVALID_REQUEST", `${name} format must be html, text or markdown.`);
  if (typeof value.content !== "string" || !value.content.trim() || Buffer.byteLength(value.content) > max) {
    fail("INVALID_REQUEST", `${name} content must be a nonempty string of at most ${max} bytes.`);
  }
  const [low, high] = LIMITS.frameHeight;
  if (value.height !== undefined && (!Number.isInteger(value.height) || value.height < low || value.height > high)) {
    fail("INVALID_REQUEST", `${name} height must be a whole number of pixels from ${low} to ${high}.`);
  }
  if (value.fit !== undefined && value.fit !== "content") fail("INVALID_REQUEST", `${name} fit must be "content".`);
  if (value.fit !== undefined && value.height !== undefined) fail("INVALID_REQUEST", `${name} takes at most one of height and fit.`);
  return {
    format: value.format, content: value.content, contentSha256: hash(value.content),
    ...(value.height !== undefined ? { height: value.height } : {}),
    ...(value.fit !== undefined ? { fit: value.fit } : {}),
  };
}

function stamp(date = new Date()) {
  return date.toISOString().replace(/[-:]/g, "").replace(/\.[0-9]{3}Z$/, "Z");
}

const now = () => new Date().toISOString();

function receipt(prior, requestSha256) {
  if (prior.requestSha256 !== requestSha256) fail("ACTION_CONFLICT", "A different request already owns this action ID.");
}

/**
 * Validate Pickr marks of one Feedback item response. Only component previews had legacy `rating` fields. A legacy
 * mark with a rating and no comment says nothing now, so it is dropped and the rest of the response stays.
 */
function normalizePickr(raw, item) {
  if (raw === undefined) return [];
  if (!Array.isArray(raw)) fail("INVALID_REQUEST", "pickr must be a list of marks.");
  const preview = item.kind === "component";
  if (preview ? !item.preview : !item.options?.some((opt) => opt.overview)) {
    fail("INVALID_REQUEST", `Item ${item.itemId} has no preview or overview for Pickr marks.`);
  }
  if (raw.length > PICKR_LIMITS.marks) fail("INVALID_REQUEST", `Supply at most ${PICKR_LIMITS.marks} Pickr marks.`);
  const seen = new Set();
  return raw.flatMap((mark) => {
    if (preview) {
      shape(mark, ["component", "path"], ["comment", "text", "rating"]);
    } else {
      shape(mark, ["optionId", "component", "path", "comment"], ["text"]);
      if (!item.options.some((opt) => opt.optionId === mark.optionId && opt.overview)) {
        fail("INVALID_REQUEST", `Each Pickr mark must name an option with an overview on item ${item.itemId}.`);
      }
    }
    const component = text(mark.component, "Pickr component", { max: PICKR_LIMITS.component });
    const partPath = text(mark.path, "Pickr path", { max: PICKR_LIMITS.path });
    const legacy = legacyRatingOnly(mark);
    const comment = text(mark.comment, "Pickr comment", legacy ? { optional: true, empty: true, max: PICKR_LIMITS.comment } : { max: PICKR_LIMITS.comment });
    const snippet = text(mark.text, "Pickr text", { optional: true, empty: true, max: PICKR_LIMITS.text });
    // A dropped legacy mark still reserves its path.
    const key = JSON.stringify([mark.optionId, partPath]);
    if (seen.has(key)) fail("INVALID_REQUEST", `Two Pickr marks on item ${item.itemId} cannot share a path on the same preview or overview.`);
    seen.add(key);
    if (legacy) return [];
    return [{
      ...(preview ? {} : { optionId: mark.optionId }),
      component,
      path: partPath,
      comment,
      ...(snippet?.trim() ? { text: snippet } : {}),
    }];
  });
}

function normalizeOption(option) {
  shape(option, ["optionId", "label"], ["summary", "explanation", "overview", "expandable"]);
  tokenId(option.optionId, "optionId");
  const saved = { optionId: option.optionId, label: text(option.label, "Option label", { max: LIMITS.short }) };
  if (option.summary !== undefined) saved.summary = text(option.summary, "Option summary", { max: LIMITS.summary });
  if (option.explanation !== undefined) saved.explanation = text(option.explanation, "Option explanation", { max: LIMITS.text });
  if (option.overview !== undefined) saved.overview = contentBlock(option.overview, "Option overview", LIMITS.overview);
  if (option.expandable !== undefined && typeof option.expandable !== "boolean") {
    fail("INVALID_REQUEST", "Option expandable must be true or false.");
  }
  const hasDetail = Boolean(saved.overview || saved.explanation);
  saved.expanded = Boolean(saved.overview || (saved.explanation && !option.expandable));
  saved.expandable = option.expandable === true && !saved.expanded;
  if (option.expandable === true && saved.overview) {
    fail("INVALID_REQUEST", `Option ${option.optionId} cannot be expandable when it already has an overview.`);
  }
  if (!hasDetail && saved.summary === undefined && !saved.expandable) {
    saved.summary = saved.label;
  }
  return saved;
}

function normalizeOptions(itemId, rawOptions, rawRecommended) {
  const [min, max] = LIMITS.options;
  if (!Array.isArray(rawOptions) || rawOptions.length < min || rawOptions.length > max) {
    fail("INVALID_REQUEST", `Supply ${min} or ${max} options for item ${itemId}.`);
  }
  const ids = new Set();
  const fingerprints = new Set();
  const options = rawOptions.map((raw) => {
    const opt = normalizeOption(raw);
    if (ids.has(opt.optionId)) fail("INVALID_REQUEST", `Duplicate optionId ${opt.optionId} in item ${itemId}.`);
    ids.add(opt.optionId);
    const fp = hash(canonical({ label: opt.label, summary: opt.summary ?? "", explanation: opt.explanation ?? "", overview: opt.overview?.contentSha256 ?? "" }));
    if (fingerprints.has(fp)) fail("INVALID_REQUEST", `Two options of item ${itemId} have identical content.`);
    fingerprints.add(fp);
    return opt;
  });
  let recommended;
  if (rawRecommended !== undefined) {
    if (typeof rawRecommended !== "string" || !ids.has(rawRecommended)) {
      fail("INVALID_REQUEST", `recommended for item ${itemId} must name one optionId of that item.`);
    }
    recommended = rawRecommended;
  }
  return { options, recommended };
}

export function normalizeRoundContent(item, raw) {
  if (item.kind === "component") {
    if (raw.options !== undefined || raw.recommended !== undefined || raw.prompt !== undefined) {
      fail("INVALID_REQUEST", "A component item takes preview and optional explanation, not options, recommended or prompt.");
    }
    shape(raw, ["itemId", "preview"], ["explanation"]);
    const out = { preview: contentBlock(raw.preview, "Component preview", LIMITS.content, { fit: true }) };
    if (raw.explanation !== undefined) out.explanation = text(raw.explanation, "Component explanation", { max: LIMITS.text });
    return out;
  }
  if (raw.preview !== undefined) {
    fail("INVALID_REQUEST", "A decision or grill item puts visual sketches in option.overview, not item.preview.");
  }
  shape(raw, ["itemId", "options"], ["recommended", "prompt", "explanation"]);
  const { options, recommended } = normalizeOptions(item.itemId, raw.options, raw.recommended);
  const out = { options };
  if (recommended !== undefined) out.recommended = recommended;
  if (raw.prompt !== undefined) out.prompt = text(raw.prompt, "Item prompt", { max: LIMITS.prompt });
  if (raw.explanation !== undefined) out.explanation = text(raw.explanation, "Item explanation", { max: LIMITS.text });
  return out;
}

function normalizeItem(item) {
  shape(
    item,
    ["itemId", "kind", "title"],
    ["summary", "parentId", "branchLabel", "status", "settledAnswer", "actions", "prompt", "explanation", "preview", "options", "recommended", "tileWidth"],
  );
  tokenId(item.itemId, "itemId");
  if (!KINDS.includes(item.kind)) fail("INVALID_REQUEST", `Item kind must be one of ${KINDS.join(", ")}.`);
  const status = item.status ?? "open";
  if (!ITEM_STATUS.includes(status)) fail("INVALID_REQUEST", `Item status must be one of ${ITEM_STATUS.join(", ")}.`);
  const actions = item.actions ?? (item.kind === "component" ? "accept-revise" : "submit-revise");
  if (!Object.hasOwn(ACTIONS, actions)) fail("INVALID_REQUEST", `Item actions must be one of ${Object.keys(ACTIONS).join(", ")}.`);

  const saved = {
    itemId: item.itemId,
    kind: item.kind,
    title: text(item.title, "Item title", { max: LIMITS.short }),
    status,
    actions,
  };
  if (item.summary !== undefined) saved.summary = text(item.summary, "Item summary", { max: LIMITS.summary });
  if (item.parentId !== undefined) saved.parentId = tokenId(item.parentId, "parentId");
  if (item.branchLabel !== undefined) saved.branchLabel = text(item.branchLabel, "Branch label", { max: LIMITS.branch });
  if (item.tileWidth !== undefined) {
    if (!TILE_WIDTHS.includes(item.tileWidth)) fail("INVALID_REQUEST", "Item tileWidth must be one of full, half, third.");
    saved.tileWidth = item.tileWidth;
  }
  if (status === "settled") {
    saved.settledAnswer = text(item.settledAnswer, "Settled answer", { max: LIMITS.settledAnswer });
  } else if (item.settledAnswer !== undefined) {
    fail("INVALID_REQUEST", "settledAnswer is only valid when status is settled.");
  }

  if (item.kind === "component") {
    if (item.options !== undefined || item.recommended !== undefined || item.prompt !== undefined) {
      fail("INVALID_REQUEST", "A component item takes preview and optional explanation, not options, recommended or prompt.");
    }
    if (item.explanation !== undefined) saved.explanation = text(item.explanation, "Component explanation", { max: LIMITS.text });
    if (item.preview !== undefined) saved.preview = contentBlock(item.preview, "Component preview", LIMITS.content, { fit: true });
    else if (status === "open") fail("INVALID_REQUEST", "An open component item requires preview.");
  } else {
    if (item.preview !== undefined) fail("INVALID_REQUEST", "A decision or grill item puts visual sketches in option.overview, not item.preview.");
    if (item.prompt !== undefined) saved.prompt = text(item.prompt, "Item prompt", { max: LIMITS.prompt });
    if (item.explanation !== undefined) saved.explanation = text(item.explanation, "Item explanation", { max: LIMITS.text });
    if (item.options !== undefined) {
      const { options, recommended } = normalizeOptions(item.itemId, item.options, item.recommended);
      saved.options = options;
      if (recommended !== undefined) saved.recommended = recommended;
    } else if (status === "open") {
      fail("INVALID_REQUEST", `Open ${item.kind} item ${item.itemId} requires 2 or 3 options.`);
    } else if (item.recommended !== undefined) {
      fail("INVALID_REQUEST", `recommended for item ${item.itemId} requires options.`);
    }
  }
  saved.response = null;
  return saved;
}

const URL_ATTRIBUTES = new Set([
  "action", "background", "cite", "codebase", "data", "formaction", "href", "longdesc", "manifest",
  "ping", "poster", "src", "srcset", "usemap", "xlink:href",
]);

// Walkr has no runtime HTML library. Read start tags and their attributes in one pass, keeping quoted
// values intact. This checks explicit relay markup; the frame sandbox and CSP enforce isolation.
function hasScriptMarkup(html) {
  const space = /[\t\n\f\r ]/;
  const endName = /[\t\n\f\r />]/;
  let at = 0;
  const takeUntil = (end) => {
    const start = at;
    while (at < html.length && !end.test(html[at])) at++;
    return html.slice(start, at);
  };
  let rawText = null;
  while ((at = html.indexOf("<", at)) !== -1) {
    at++;
    if (rawText) {
      if (html[at] === "/") {
        at++;
        if (takeUntil(endName).toLowerCase() === rawText) rawText = null;
      }
      continue;
    }
    if (html.startsWith("!--", at)) {
      const end = html.indexOf("-->", at + 3);
      if (end < 0) break;
      at = end + 3;
      continue;
    }
    if (at === html.length || !/[a-z]/i.test(html[at])) continue;
    const tag = takeUntil(endName).toLowerCase();
    if (tag === "script") return true;
    while (at < html.length && html[at] !== ">") {
      if (space.test(html[at]) || html[at] === "/") { at++; continue; }
      const name = takeUntil(/[\t\n\f\r />=]/).toLowerCase();
      while (space.test(html[at])) at++;
      if (html[at] !== "=") continue;
      at++;
      while (space.test(html[at])) at++;
      const quote = html[at];
      let value;
      if (quote === '"' || quote === "'") {
        at++;
        const end = html.indexOf(quote, at);
        if (end < 0) return false;
        value = html.slice(at, end);
        at = end + 1;
      } else value = takeUntil(/[\t\n\f\r >]/);
      if (/^on[a-z]+$/.test(name)) return true;
      if (URL_ATTRIBUTES.has(name) && /^javascript:/i.test(value.trimStart())) return true;
    }
    if (html[at - 1] !== "/" && ["style", "title", "textarea", "iframe", "xmp", "noembed", "noframes"].includes(tag)) rawText = tag;
  }
  return false;
}

function checkTree(items) {
  const byId = new Map();
  for (const item of items) {
    if (byId.has(item.itemId)) fail("INVALID_REQUEST", `Each item needs a unique itemId (${item.itemId}).`);
    byId.set(item.itemId, item);
  }
  for (const item of items) {
    if (item.parentId === undefined) continue;
    if (item.parentId === item.itemId || !byId.has(item.parentId)) {
      fail("INVALID_REQUEST", `parentId ${item.parentId} of item ${item.itemId} must name another item of this session.`);
    }
  }
  const state = new Map();
  const visit = (itemId) => {
    const mark = state.get(itemId);
    if (mark === "done") return;
    if (mark === "open") fail("INVALID_REQUEST", `Decision tree contains a cycle through item ${itemId}.`);
    state.set(itemId, "open");
    const parent = byId.get(itemId).parentId;
    if (parent !== undefined) visit(parent);
    state.set(itemId, "done");
  };
  for (const item of items) visit(item.itemId);
}

// Splice accepts a deliberately small, static HTML dialect. Match whole tags and quoted
// attributes, not substrings in user text. The frame sandbox and CSP remain mandatory.
const PROOF_TAGS = new Set((
  "html head body meta title style main header footer nav section article aside div span h1 h2 h3 h4 h5 h6 p " +
  "strong em b i small br hr button a ul ol li dl dt dd figure figcaption blockquote pre code time address " +
  "mark s u sub sup table thead tbody tr th td svg g path rect circle ellipse line polyline polygon"
).split(" "));
const PROOF_ATTRIBUTES = new Set((
  "id class lang dir title role type style data-part data-component data-c charset name content viewbox " +
  "width height x y x1 x2 y1 y2 cx cy rx ry r d fill stroke stroke-width transform opacity points"
).split(" "));

// The HTML parser drops table parts outside these parents. Allowed parents of each table tag ("" is outside a table).
const TABLE_PARENTS = new Map([
  ["table", ["", "td", "th"]], ["thead", ["table"]], ["tbody", ["table"]], ["tr", ["table", "thead", "tbody"]],
  ["td", ["tr"]], ["th", ["tr"]],
]);

function proofParts(preview) {
  const invalid = () => fail("INVALID_REQUEST", "Use a complete static HTML proof with named parts, quoted attributes and inline CSS only.");
  const html = preview.content;
  if (preview.format !== "html" || !/^<!doctype html>\s*<html[\s>]/i.test(html) || !/<\/html>\s*$/i.test(html)) invalid();
  const parts = new Set();
  const tag = /<(\/?)([a-z][a-z0-9]*)\b/iy;
  // Only HTML spaces separate attributes. Other Unicode spaces become part of a name in the browser.
  const attr = /[\t\n\f\r ]+([a-z][a-z0-9-]*)[\t\n\f\r ]*=[\t\n\f\r ]*(?:"([^"<>]*)"|'([^'<>]*)')/iy;
  const end = /[\t\n\f\r ]*\/?>/y;
  // CSS URLs (including string URLs in image sets), escapes, imports and comments are outside this subset.
  const css = (value) => {
    if (/\\|\/\*|@(?:import|font-face|namespace)|(?:url|src|image|image-set)\s*\(/i.test(value)) invalid();
  };
  let at = "<!doctype html>".length, body = false, opened = false, closed = false;
  // Open table tags, innermost last. Table markup needs explicit, nested end tags.
  const tables = [];
  while ((at = html.indexOf("<", at)) !== -1) {
    tag.lastIndex = at;
    const match = tag.exec(html);
    if (!match) invalid();
    const name = match[2].toLowerCase();
    if (!PROOF_TAGS.has(name)) invalid();
    at = tag.lastIndex;
    const attrs = new Map();
    for (;;) {
      end.lastIndex = at;
      if (end.test(html)) break;
      attr.lastIndex = at;
      const pair = attr.exec(html);
      if (!pair || match[1]) invalid();
      at = attr.lastIndex;
      const key = pair[1].toLowerCase(), value = pair[2] ?? pair[3];
      if (attrs.has(key) || !(PROOF_ATTRIBUTES.has(key) || key.startsWith("aria-"))) invalid();
      if (["style", "fill", "stroke"].includes(key)) {
        if (value.includes("&")) invalid();
        css(value);
      }
      attrs.set(key, value);
    }
    at = end.lastIndex;
    if (name === "html") {
      if (match[1] ? !closed || at !== html.trimEnd().length : opened) invalid();
      opened = true;
    }
    if (TABLE_PARENTS.has(name)) {
      if (match[1] ? tables.pop() !== name : !TABLE_PARENTS.get(name).includes(tables.at(-1) ?? "")) invalid();
      if (!match[1]) tables.push(name);
    }
    if (name === "body") {
      if (closed || Boolean(match[1]) !== body || tables.length) invalid();
      closed = body;
      body = !closed;
    }
    if (match[1]) continue;
    // Markup inside an HTML title is text, not a selectable region.
    if (name === "style" || name === "title") {
      const stop = html.indexOf("<", at);
      if (html.slice(stop, stop + name.length + 3).toLowerCase() !== `</${name}>`) invalid();
      if (name === "style") {
        const rules = html.slice(at, stop);
        if (rules.includes("&")) invalid(); // SVG style text can decode character references.
        css(rules);
      }
    }
    const part = attrs.get("data-component") ?? attrs.get("data-c") ?? attrs.get("data-part");
    if (part !== undefined) {
      if (!body || ["head", "meta", "style", "title"].includes(name) ||
          !/^[a-zA-Z][\w-]{0,63}$/.test(part) || parts.has(part) || parts.size >= 128) invalid();
      parts.add(part);
    }
  }
  if (!parts.size) invalid();
  return [...parts];
}

function relayPlan(raw) {
  shape(raw, ["jobs"]);
  if (!Array.isArray(raw.jobs) || !raw.jobs.length || raw.jobs.length > LIMITS.items[1]) {
    fail("INVALID_REQUEST", "A relay needs one job per planned design.");
  }
  const ids = new Set();
  const jobs = raw.jobs.map((job) => {
    shape(job, ["itemId", "builder"]);
    const itemId = tokenId(job.itemId, "itemId");
    if (ids.has(itemId)) fail("INVALID_REQUEST", "Relay jobs must name distinct items.");
    ids.add(itemId);
    return { itemId, builder: tokenId(job.builder, "builder") };
  });
  return { jobs, requests: [], choice: null, ended: null };
}

// Run at creation and inside the writer for every new or revised proof, including batch writes.
function checkProofs(next, previous) {
  for (const item of next.items) {
    const old = previous?.items.find((entry) => entry.itemId === item.itemId);
    if (old && old.rounds?.length === item.rounds?.length) continue;
    if (!old && next.relay.ended) fail("INVALID_TRANSITION", "The owner ended arrivals.");
    if (item.kind !== "component" || item.status !== "open" || item.actions !== "accept-revise" ||
        !next.relay.jobs.some((job) => job.itemId === item.itemId)) {
      fail("INVALID_REQUEST", "Splice requires a planned, open component with accept-revise actions.");
    }
    item.parts = proofParts(item.preview);
  }
}

function proofOf(doc, ref) {
  shape(ref, ["itemId", "round", "contentSha256"]);
  const item = doc.items.find((entry) => entry.itemId === ref.itemId);
  if (!item || ref.round !== (item.rounds?.length ?? 0) + 1 || ref.contentSha256 !== item.preview.contentSha256) {
    fail("STALE_ROUND", "This proof has changed. Nothing was saved.");
  }
  return item;
}

// A Splice mark names one part of the proof: its path is the part name, so two marks never share a cut path.
function checkParts(item, marks) {
  if (marks.some((mark) => !item.parts.includes(mark.component) || mark.path !== mark.component)) {
    fail("INVALID_REQUEST", "Select a named part of the displayed design.");
  }
}

function missingJobs(doc) {
  return doc.relay.jobs.filter((job) => !doc.items.some((item) => item.itemId === job.itemId));
}

export function normalizeCreate(body) {
  shape(body, ["actionId", "workflow", "title", "brief", "items"], ["layout", "clarifications", "repo", "herdr", "previous", "relay"]);
  shortId(body.actionId, "actionId");
  if (typeof body.workflow !== "string" || !WORKFLOW.test(body.workflow)) {
    fail("INVALID_REQUEST", "workflow uses 1-64 lowercase letters, digits or hyphens, and starts with a letter or digit.");
  }
  const out = {
    workflow: body.workflow,
    title: text(body.title, "Title", { max: LIMITS.short }),
    brief: text(body.brief, "Brief"),
  };
  if (body.repo !== undefined) {
    shape(body.repo, ["name"], ["revision"]);
    if (typeof body.repo.name !== "string" || !REPO.test(body.repo.name)) {
      fail("INVALID_REQUEST", "repo.name uses 1-100 letters, digits, dots, underscores or hyphens.");
    }
    out.repo = { name: body.repo.name };
    if (body.repo.revision !== undefined) out.repo.revision = text(body.repo.revision, "Repository revision", { max: LIMITS.short });
  }
  if (body.herdr !== undefined) {
    shape(body.herdr, ["workspace"]);
    if (!isHerdrWorkspace(body.herdr.workspace)) {
      fail("INVALID_REQUEST", "herdr.workspace uses 1-100 visible characters with spaces allowed inside and no control or format characters.");
    }
    out.herdr = { workspace: body.herdr.workspace };
  }
  out.clarifications = [];
  if (body.clarifications !== undefined) {
    if (!Array.isArray(body.clarifications) || body.clarifications.length > LIMITS.clarifications) {
      fail("INVALID_REQUEST", `Supply at most ${LIMITS.clarifications} clarifications.`);
    }
    out.clarifications = body.clarifications.map((item) => {
      shape(item, ["question", "answer"]);
      return {
        question: text(item.question, "Clarification question", { max: LIMITS.summary }),
        answer: text(item.answer, "Clarification answer", { max: LIMITS.summary }),
      };
    });
  }
  const [minItems, maxItems] = LIMITS.items;
  if (!Array.isArray(body.items) || body.items.length < minItems || body.items.length > maxItems) {
    fail("INVALID_REQUEST", `Supply between ${minItems} and ${maxItems} items.`);
  }
  out.items = body.items.map(normalizeItem);
  checkTree(out.items);
  if (body.relay !== undefined) {
    if (body.workflow !== "splice") fail("INVALID_REQUEST", "A relay needs the splice workflow.");
    out.relay = relayPlan(body.relay);
    checkProofs(out);
    const visible = [out.title, out.brief, out.herdr?.workspace, out.repo?.name, out.repo?.revision,
      ...out.clarifications.flatMap((c) => [c.question, c.answer])];
    if (out.relay.jobs.some(({ builder }) => visible.some((s) => s?.toLowerCase().includes(builder.toLowerCase())))) {
      fail("INVALID_REQUEST", "Keep builder names out of the session header and brief.");
    }
  }
  if (!out.items.some((item) => item.status === "open")) {
    fail("INVALID_REQUEST", "At least one feedback item must have status open.");
  }
  const hasTree = out.items.some((item) => item.parentId !== undefined);
  out.layout = body.layout ?? (hasTree ? "tree" : out.items.length === 1 ? "single" : "list");
  if (!LAYOUTS.includes(out.layout)) fail("INVALID_REQUEST", `layout must be one of ${LAYOUTS.join(", ")}.`);

  if (body.previous !== undefined) {
    shape(body.previous, ["sessionId"]);
    if (typeof body.previous.sessionId !== "string" || !SESSION.test(body.previous.sessionId)) {
      fail("INVALID_REQUEST", "previous.sessionId must be a Feedback session ID.");
    }
    out.previous = { sessionId: body.previous.sessionId };
  }
  return out;
}

function nextRoundOf(previous, docs) {
  const earlier = docs.find((doc) => doc.sessionId === previous.sessionId);
  if (!earlier) fail("INVALID_REQUEST", "previous.sessionId names no Feedback session of this root.");
  if (!earlier.items.some((item) => item.response !== null)) {
    fail("INVALID_REQUEST", "previous.sessionId names a session without any submitted response. Wait for a response first.");
  }
  const round = (earlier.round ?? 1) + 1;
  if (round > LIMITS.rounds) fail("INVALID_REQUEST", `A chain of linked Feedback sessions has at most ${LIMITS.rounds} rounds.`);
  return round;
}

/**
 * Durable Feedback sessions: one record per session under <root>/sessions/<session-id>/session.json, or under
 * <root>/archive/<session-id>/ after the owner archived it (src/store-archive.js). One server process owns a root.
 * Records are replaced atomically. Only `remove`, a call of the owner, deletes one.
 */
export class FeedbackStore {
  #root;

  constructor({ root, platform = process.platform }) {
    const refusal = posixOnlyRefusal(platform);
    if (refusal) fail(POSIX_ONLY_CODE, refusal);
    if (!isCanonicalAbsolute(root)) fail("UNSAFE_PATH", "The Feedback root must be a canonical absolute directory without traversal or a trailing slash.");
    this.#root = root;
  }

  get root() { return this.#root; }

  run(work) {
    const prior = queues.get(this.#root) || Promise.resolve();
    const next = prior.catch(() => {}).then(work);
    queues.set(this.#root, next);
    const release = () => { if (queues.get(this.#root) === next) queues.delete(this.#root); };
    next.then(release, release);
    return next;
  }

  #sessionsDir(place = LISTED) { return path.join(this.#root, place); }
  #sessionDir(sessionId, place = LISTED) { return path.join(this.#sessionsDir(place), sessionName(sessionId)); }

  async #ensureRoot(create) {
    const missing = [];
    let current = this.#root;
    for (;;) {
      try { await fs.lstat(current); break; }
      catch (error) {
        if (error.code !== "ENOENT") throw error;
        if (!create) fail("NOT_FOUND", "The Feedback root does not exist yet.");
        missing.unshift(current);
        current = path.dirname(current);
      }
    }
    await inspect(current, true);
    for (const dir of missing) await fs.mkdir(dir, { mode: 0o700 });
    const stat = await inspect(this.#root, true);
    if (stat.uid !== BigInt(process.getuid()) || (stat.mode & 0o022n)) {
      fail("UNSAFE_PATH", "The Feedback root must belong to the current user and must not be group or world writable.");
    }
  }

  async #confirm(...dirs) {
    try { for (const dir of dirs) await syncDir(dir); }
    catch (error) { fail("COMMIT_UNCERTAIN", "The save is not confirmed on disk. Retry the exact original request and action ID.", { reason: error.code || "UNKNOWN" }); }
  }

  /** The record of a session in one place of the root. With no place: in the list, else in the archive. */
  async #load(sessionId, place = null) {
    if (!place) {
      try { return await this.#load(sessionId, LISTED); }
      catch (error) { if (error.code !== "NOT_FOUND") throw error; }
      return this.#load(sessionId, ARCHIVED);
    }
    const dir = this.#sessionDir(sessionId, place);
    let bytes;
    try {
      await this.#ensureRoot(false);
      for (const part of [this.#sessionsDir(place), dir]) await inspect(part, true, true);
      bytes = await readBytes(path.join(dir, RECORD), true);
    } catch (error) {
      if (error.code === "ENOENT" || error.code === "NOT_FOUND") fail("NOT_FOUND", "The Feedback session does not exist.");
      throw error;
    }
    let doc;
    try {
      const { checksum, ...rest } = JSON.parse(bytes.toString("utf8"));
      if (checksum !== hash(JSON.stringify(rest))) throw new Error();
      doc = rest;
    } catch { fail("RECOVERY_REQUIRED", "The Feedback record failed its checksum. Preserve it before recovery."); }
    if (doc.schema !== SCHEMA || doc.version !== VERSION || doc.sessionId !== sessionId) {
      fail("RECOVERY_REQUIRED", "The Feedback record has an unknown schema or identity. Preserve it before recovery.");
    }
    return { doc, bytes, dir };
  }

  async #commit(dir, doc, previous) {
    const file = path.join(dir, RECORD);
    const temporary = path.join(dir, `.session-${randomUUID()}.tmp`);
    let owned = false, replacing = false, handle;
    try {
      handle = await fs.open(temporary, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
      owned = true;
      await handle.writeFile(`${JSON.stringify({ ...doc, checksum: hash(JSON.stringify(doc)) })}\n`);
      await handle.sync();
      await handle.close();
      handle = null;
      await inspect(dir, true, true);
      let current = null;
      try { current = await readBytes(file, true); } catch (error) { if (error.code !== "ENOENT") throw error; }
      if (previous === null ? current !== null : current === null || !current.equals(previous)) {
        fail("RECOVERY_REQUIRED", "The Feedback record changed outside this writer. Preserve it before recovery.");
      }
      replacing = true;
      await fs.rename(temporary, file);
      owned = false;
      await syncDir(dir);
    } catch (error) {
      if (replacing) fail("COMMIT_UNCERTAIN", "The save may have committed. Retry the exact original request and action ID.", { reason: error.code || "UNKNOWN" });
      if (error.name === "StoreError") throw error;
      fail("WRITE_FAILED", "The Feedback record was not replaced. Retry the exact original request.", { fsCode: error.code || "UNKNOWN" });
    } finally {
      if (handle) await handle.close().catch(() => {});
      if (owned) await fs.unlink(temporary).catch(() => {});
    }
  }

  #mutate(sessionId, change, { restore = false, seen = false, listedOnly = false } = {}) {
    return this.run(async () => {
      const { doc, bytes, dir } = await this.#load(sessionId);
      if (doc.relay && !seen && dir === this.#sessionDir(sessionId, ARCHIVED)) {
        fail("INVALID_TRANSITION", "Restore this Splice session before posting.");
      }
      if (listedOnly && dir === this.#sessionDir(sessionId, ARCHIVED)) {
        fail("INVALID_TRANSITION", "An archived Feedback session cannot take new items.");
      }
      const next = structuredClone(doc);
      const result = change(next);
      if (result.replay) {
        await this.#confirm(dir);
      } else {
        if (next.relay) checkProofs(next, doc);
        next.revision += 1;
        next.updatedAt = now();
        if (result.onCommit) result.onCommit(next);
        await this.#commit(dir, next, bytes);
      }
      // Save the round and its action ID before the move. A replay must also retry both parent
      // folder syncs if the rename succeeded but its confirmation failed.
      if (restore && (result.replay || dir === this.#sessionDir(sessionId, ARCHIVED))) {
        await moveSession(this.#root, sessionId, LISTED, "Feedback");
      }
      return { result: result.value, view: view(result.replay ? doc : next) };
    });
  }

  /** The session IDs of one place, oldest first. A missing root or folder gives none. */
  async #names(place) {
    try {
      await this.#ensureRoot(false);
      await inspect(this.#sessionsDir(place), true, true);
      return (await fs.readdir(this.#sessionsDir(place))).filter((entry) => SESSION.test(entry)).sort();
    } catch (error) {
      if (error.code === "ENOENT" || error.code === "NOT_FOUND") return [];
      throw error;
    }
  }

  async #sessions(place) {
    const found = [];
    for (const name of await this.#names(place)) {
      try {
        const { doc, dir } = await this.#load(name, place);
        found.push({ doc, dir });
      }
      // A directory without a record is an interrupted create. It is kept, never deleted, and holds no result.
      catch (error) { if (error.code !== "NOT_FOUND") throw error; }
    }
    return found;
  }

  /** The session list: one summary per session, oldest first. A session ID starts with its creation time. */
  async list() {
    return (await this.run(() => this.#sessions(LISTED))).map((entry) => summary(entry.doc));
  }

  /**
   * The rows of the page: one summary per session, oldest first, like `list`. With `archived`, the sessions of the
   * archive. A record that cannot be read gives one entry with an error code instead of a failure of the whole list.
   * A missing root gives no entry. It writes nothing.
   */
  async history({ archived = false } = {}) {
    const place = archived ? ARCHIVED : LISTED;
    return this.run(async () => {
      const rows = [];
      for (const name of await this.#names(place)) {
        try { rows.push(summary((await this.#load(name, place)).doc)); }
        catch (error) { if (error.code !== "NOT_FOUND") rows.push({ sessionId: name, error: error.code || "UNREADABLE" }); }
      }
      return rows;
    });
  }

  #move(sessionId, to) {
    sessionName(sessionId);
    return this.run(async () => {
      await this.#ensureRoot(false);
      return { result: await moveSession(this.#root, sessionId, to, "Feedback") };
    });
  }

  /** Owner: take a session out of the list. Its record keeps its bytes, and each other call still finds it. */
  archive(sessionId) { return this.#move(sessionId, ARCHIVED); }

  /** Owner: put an archived session back in the list. */
  restore(sessionId) { return this.#move(sessionId, LISTED); }

  /** Owner: delete an archived session for good. Each later call for it answers NOT_FOUND. */
  remove(sessionId) {
    sessionName(sessionId);
    return this.run(async () => {
      await this.#ensureRoot(false);
      return { result: await deleteSession(this.#root, sessionId, "Feedback") };
    });
  }

  /** Agent: create a Feedback session with 1 to 12 deterministic feedback items. */
  async create(input) {
    const body = capture(input);
    const fields = normalizeCreate(body);
    const requestSha256 = hash(canonical(body));
    return this.run(async () => {
      // Also the archive: a repeated create must find its session there, and a next round can follow an archived one.
      const found = [...await this.#sessions(LISTED), ...await this.#sessions(ARCHIVED)];
      for (const { doc, dir } of found) {
        if (doc.createAction.actionId === body.actionId) {
          receipt(doc.createAction, requestSha256);
          await this.#confirm(dir, path.dirname(dir));
          return { result: { sessionId: doc.sessionId, replay: true }, view: view(doc) };
        }
      }
      if (fields.previous) fields.round = nextRoundOf(fields.previous, found.map((entry) => entry.doc));
      await this.#ensureRoot(true);
      await privateDir(this.#sessionsDir());
      let sessionId, dir;
      for (let attempt = 0; !dir; attempt += 1) {
        sessionId = `${stamp()}-${randomBytes(6).toString("hex")}`;
        try {
          await fs.mkdir(this.#sessionDir(sessionId), { mode: 0o700 });
          dir = this.#sessionDir(sessionId);
        } catch (error) {
          if (error.code !== "EEXIST" || attempt >= 8) fail("WRITE_FAILED", "Could not reserve a unique Feedback session directory.", { fsCode: error.code });
        }
      }
      await inspect(dir, true, true);
      await syncDir(this.#sessionsDir());
      const createdAt = now();
      const doc = {
        schema: SCHEMA, version: VERSION, sessionId, createdAt, updatedAt: createdAt, revision: 1, status: "open",
        createAction: { actionId: body.actionId, requestSha256, at: createdAt },
        ...fields,
        expandRequests: [],
        expandActions: [],
        patchActions: [],
        responseActions: [],
        lastResponseAt: null,
        lastResponseRevision: 0,
        note: null,
        receivedAt: null,
        receivedRevision: 0,
        outcome: null,
      };
      await this.#commit(dir, doc, null);
      return { result: { sessionId, replay: false }, view: view(doc) };
    });
  }

  async read(sessionId) {
    sessionName(sessionId);
    return view((await this.run(() => this.#load(sessionId))).doc);
  }

  markSeen(sessionId) {
    return this.#mutate(sessionId, (doc) => {
      if (doc.seenAt) return { replay: true, value: { seenAt: doc.seenAt, replay: true } };
      doc.seenAt = now();
      return { value: { seenAt: doc.seenAt, replay: false } };
    }, { seen: true });
  }

  /** Owner: request lazy on-demand expansion of options (such as options 2 and 3) from the waiting runner worker. */
  requestExpand(sessionId, input) {
    const body = capture(input);
    shape(body, ["actionId", "itemId"], ["optionIds"]);
    shortId(body.actionId, "actionId");
    tokenId(body.itemId, "itemId");
    const requestSha256 = hash(canonical(body));
    return this.#mutate(sessionId, (doc) => {
      const actions = (doc.expandActions ??= []);
      const priorAction = actions.find((entry) => entry.actionId === body.actionId);
      if (priorAction) {
        receipt(priorAction, requestSha256);
        const linked = doc.expandRequests.find((entry) => entry.actionId === priorAction.expandId) ?? priorAction;
        return { replay: true, value: { expand: linked, replay: true } };
      }
      const priorReq = doc.expandRequests.find((entry) => entry.actionId === body.actionId);
      if (priorReq) {
        receipt(priorReq, requestSha256);
        return { replay: true, value: { expand: priorReq, replay: true } };
      }
      const item = doc.items.find((entry) => entry.itemId === body.itemId);
      if (!item) fail("NOT_FOUND", `Item ${body.itemId} does not exist in this session.`);
      if (item.status !== "open" || item.response) fail("INVALID_TRANSITION", `Item ${body.itemId} is already closed.`);
      if (item.kind === "component" || !item.options?.length) fail("INVALID_REQUEST", `Item ${body.itemId} has no expandable options.`);
      let targets;
      if (body.optionIds !== undefined) {
        if (!Array.isArray(body.optionIds) || !body.optionIds.length) {
          fail("INVALID_REQUEST", "optionIds must be a nonempty array of option IDs.");
        }
        const unique = [...new Set(body.optionIds)];
        for (const optId of unique) {
          const opt = item.options.find((entry) => entry.optionId === optId);
          if (!opt) fail("INVALID_REQUEST", `Unknown optionId ${optId} on item ${body.itemId}.`);
          if (!opt.expandable || opt.expanded) fail("INVALID_TRANSITION", `Option ${optId} on item ${body.itemId} is not awaiting expansion.`);
        }
        targets = unique;
      } else {
        targets = item.options.filter((opt) => opt.expandable && !opt.expanded).map((opt) => opt.optionId);
        if (!targets.length) fail("INVALID_TRANSITION", `Item ${body.itemId} has no unexpanded options.`);
      }
      const at = now();
      // If a pending request already covers every requested option, share that work item while persisting this action receipt.
      const existing = doc.expandRequests.find((entry) => entry.itemId === body.itemId && entry.status === "pending" &&
        targets.every((optId) => entry.optionIds.includes(optId)));
      if (existing) {
        actions.push({ actionId: body.actionId, requestSha256, itemId: body.itemId, optionIds: targets, expandId: existing.actionId, at });
        return { value: { expand: existing, replay: false, coalesced: true } };
      }
      const created = {
        actionId: body.actionId,
        requestSha256,
        itemId: body.itemId,
        optionIds: targets,
        status: "pending",
        requestedAt: at,
      };
      doc.expandRequests.push(created);
      actions.push({ actionId: body.actionId, requestSha256, itemId: body.itemId, optionIds: targets, expandId: created.actionId, at });
      return { value: { expand: created, replay: false } };
    });
  }

  /** Agent (runner worker): fulfill a pending Expand request with rich explanations and small HTML/text concept overviews. */
  patchExpand(sessionId, input) {
    const body = capture(input);
    shape(body, ["actionId", "itemId", "options"]);
    shortId(body.actionId, "actionId");
    tokenId(body.itemId, "itemId");
    const requestSha256 = hash(canonical(body));
    return this.#mutate(sessionId, (doc) => {
      const prior = doc.patchActions.find((entry) => entry.actionId === body.actionId);
      if (prior) {
        receipt(prior, requestSha256);
        return { replay: true, value: { patched: prior.optionIds, replay: true } };
      }
      const item = doc.items.find((entry) => entry.itemId === body.itemId);
      if (!item) fail("NOT_FOUND", `Item ${body.itemId} does not exist in this session.`);
      if (item.kind === "component" || !item.options?.length) fail("INVALID_REQUEST", `Item ${body.itemId} has no options to patch.`);
      if (item.status !== "open" || item.response !== null) {
        fail("INVALID_TRANSITION", `Item ${body.itemId} is already answered or closed and cannot be patched.`);
      }
      if (!Array.isArray(body.options) || !body.options.length) {
        fail("INVALID_REQUEST", "Supply a nonempty options list to patch.");
      }
      const pendingOptionIds = new Set(
        doc.expandRequests
          .filter((req) => req.itemId === body.itemId && req.status === "pending")
          .flatMap((req) => req.optionIds),
      );
      const seen = new Set();
      const normalized = body.options.map((raw) => {
        shape(raw, ["optionId"], ["explanation", "overview"]);
        tokenId(raw.optionId, "optionId");
        if (seen.has(raw.optionId)) fail("INVALID_REQUEST", `Duplicate optionId ${raw.optionId} in patch.`);
        seen.add(raw.optionId);
        if (raw.explanation === undefined && raw.overview === undefined) {
          fail("INVALID_REQUEST", `Patch for option ${raw.optionId} must supply explanation, overview, or both.`);
        }
        const target = item.options.find((opt) => opt.optionId === raw.optionId);
        if (!target) fail("INVALID_REQUEST", `Unknown optionId ${raw.optionId} on item ${body.itemId}.`);
        if (!pendingOptionIds.has(raw.optionId) || !target.expandable || target.expanded) {
          fail("INVALID_TRANSITION", `Option ${raw.optionId} on item ${body.itemId} has no pending expand request.`);
        }
        return {
          optionId: raw.optionId,
          ...(raw.explanation !== undefined ? { explanation: text(raw.explanation, "Option explanation", { max: LIMITS.text }) } : {}),
          ...(raw.overview !== undefined ? { overview: contentBlock(raw.overview, "Option overview", LIMITS.overview) } : {}),
        };
      });
      const at = now();
      for (const patch of normalized) {
        const target = item.options.find((opt) => opt.optionId === patch.optionId);
        if (patch.explanation !== undefined) target.explanation = patch.explanation;
        if (patch.overview !== undefined) target.overview = patch.overview;
        target.expanded = true;
        target.expandable = false;
        target.expandedAt = at;
      }
      for (const req of doc.expandRequests) {
        if (req.itemId !== body.itemId || req.status !== "pending") continue;
        const allDone = req.optionIds.every((optId) => item.options.find((opt) => opt.optionId === optId)?.expanded);
        if (allDone) {
          req.status = "fulfilled";
          req.fulfilledAt = at;
        }
      }
      const patchedIds = normalized.map((entry) => entry.optionId);
      doc.patchActions.push({ actionId: body.actionId, requestSha256, itemId: body.itemId, optionIds: patchedIds, at });
      return { value: { patched: patchedIds, replay: false } };
    });
  }

  /** Agent: append new component previews without changing any existing item or acknowledging a response. */
  appendItems(sessionId, input) {
    const body = capture(input);
    shape(body, ["actionId", "items"]);
    shortId(body.actionId, "actionId");
    const requestSha256 = hash(canonical(body));
    return this.#mutate(sessionId, (doc) => {
      const actions = (doc.appendActions ??= []);
      const prior = actions.find((entry) => entry.actionId === body.actionId);
      if (prior) {
        receipt(prior, requestSha256);
        return { replay: true, value: { itemIds: prior.itemIds, status: doc.status, replay: true } };
      }
      if (doc.outcome || !["open", "partial"].includes(doc.status)) {
        fail("INVALID_TRANSITION", "Only an open or partial Feedback session without a final outcome can take new items.");
      }
      if (!Array.isArray(body.items) || !body.items.length || doc.items.length + body.items.length > LIMITS.items[1]) {
        fail("INVALID_REQUEST", `Supply at least one new item and at most ${LIMITS.items[1]} items in total.`);
      }
      const at = now();
      const items = body.items.map(normalizeItem);
      for (const item of items) {
        if (item.kind !== "component" || item.status !== "open") {
          fail("INVALID_REQUEST", "Append takes open component items only.");
        }
        if (item.preview.format === "html" && hasScriptMarkup(item.preview.content)) {
          fail("INVALID_REQUEST", "An appended HTML preview cannot contain scripts.");
        }
        item.roundAt = at;
      }
      doc.items.push(...items);
      checkTree(doc.items);
      if (doc.layout === "single") doc.layout = doc.items.some((item) => item.parentId) ? "tree" : "list";
      const itemIds = items.map((item) => item.itemId);
      actions.push({ actionId: body.actionId, requestSha256, itemIds, at });
      return { value: { itemIds, status: doc.status, replay: false } };
    }, { listedOnly: true });
  }

  /** Agent: add the next round to one or more items whose last response was "another-round". */
  addRound(sessionId, input) {
    const body = capture(input);
    shape(body, ["actionId", "items"]);
    shortId(body.actionId, "actionId");
    if (!Array.isArray(body.items) || !body.items.length || body.items.length > LIMITS.items[1]) {
      fail("INVALID_REQUEST", `Supply between 1 and ${LIMITS.items[1]} items for a round.`);
    }
    const requestSha256 = hash(canonical(body));
    return this.#mutate(sessionId, (doc) => {
      const actions = (doc.roundActions ??= []);
      const prior = actions.find((entry) => entry.actionId === body.actionId);
      if (prior) {
        receipt(prior, requestSha256);
        return { replay: true, value: { itemIds: prior.itemIds, rounds: prior.rounds, status: doc.status, replay: true } };
      }
      if (doc.outcome) {
        fail("INVALID_TRANSITION", "This Feedback session already has a final outcome and cannot take another round.");
      }
      const seen = new Set();
      const updates = [];
      for (const raw of body.items) {
        if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
          fail("INVALID_REQUEST", "Each round item must be a JSON object.");
        }
        tokenId(raw.itemId, "itemId");
        if (seen.has(raw.itemId)) fail("INVALID_REQUEST", `Duplicate itemId ${raw.itemId} in round.`);
        seen.add(raw.itemId);
        const item = doc.items.find((entry) => entry.itemId === raw.itemId);
        if (!item) fail("NOT_FOUND", `Item ${raw.itemId} does not exist in this session.`);
        if (item.status !== "open" || !item.response || item.response.decision !== "another-round") {
          fail("INVALID_TRANSITION", `Item ${raw.itemId} did not request another round.`);
        }
        const currentRound = (item.rounds?.length ?? 0) + 1;
        if (currentRound >= LIMITS.rounds) {
          fail("INVALID_TRANSITION", `Item ${raw.itemId} has reached the maximum of ${LIMITS.rounds} rounds.`);
        }
        const content = normalizeRoundContent(item, raw);
        updates.push({ item, currentRound, nextRound: currentRound + 1, content });
      }
      const at = now();
      const itemIds = [];
      const rounds = {};
      for (const { item, currentRound, nextRound, content } of updates) {
        const archived = {
          round: currentRound,
          createdAt: item.roundAt ?? doc.createdAt,
          ...(item.kind === "component"
            ? {
                ...(item.explanation !== undefined ? { explanation: item.explanation } : {}),
                ...(item.preview !== undefined ? { preview: item.preview } : {}),
              }
            : {
                ...(item.prompt !== undefined ? { prompt: item.prompt } : {}),
                ...(item.explanation !== undefined ? { explanation: item.explanation } : {}),
                ...(item.options !== undefined ? { options: item.options } : {}),
                ...(item.recommended !== undefined ? { recommended: item.recommended } : {}),
              }),
          response: item.response,
        };
        (item.rounds ??= []).push(archived);
        if (item.kind === "component") {
          item.preview = content.preview;
          if (content.explanation !== undefined) item.explanation = content.explanation;
          else delete item.explanation;
        } else {
          item.options = content.options;
          if (content.recommended !== undefined) item.recommended = content.recommended;
          else delete item.recommended;
          if (content.prompt !== undefined) item.prompt = content.prompt;
          else delete item.prompt;
          if (content.explanation !== undefined) item.explanation = content.explanation;
          else delete item.explanation;
        }
        item.response = null;
        item.roundAt = at;
        for (const req of doc.expandRequests ?? []) {
          if (req.itemId === item.itemId && req.status === "pending") {
            req.status = "cancelled";
            req.fulfilledAt = at;
          }
        }
        itemIds.push(item.itemId);
        rounds[item.itemId] = nextRound;
      }
      const openItems = doc.items.filter((entry) => entry.status === "open");
      doc.status = openItems.some((entry) => entry.response !== null) ? "partial" : "open";
      const maxItemRound = Math.max(...doc.items.map((entry) => (entry.rounds?.length ?? 0) + 1));
      if (maxItemRound > (doc.round ?? 1)) doc.round = maxItemRound;
      if (doc.lastResponseRevision && doc.receivedRevision < doc.lastResponseRevision) {
        doc.receivedAt = at;
        doc.receivedRevision = doc.lastResponseRevision;
      }
      actions.push({ actionId: body.actionId, requestSha256, itemIds, rounds, at });
      return { value: { itemIds, rounds, status: doc.status, replay: false } };
    }, { restore: true });
  }

  /** Owner only. A request never answers an item. A pick freezes the selected proof, not its screen position. */
  splice(sessionId, input) {
    const body = capture(input);
    const required = ["sessionId", "actionId", "kind"];
    if (body?.kind === "request") shape(body, [...required, "proof", "target"], ["reference", "comment", "pickr"]);
    else if (body?.kind === "pick") shape(body, [...required, "proof"]);
    else if (body?.kind === "end") shape(body, required);
    else fail("INVALID_REQUEST", "Expected a request, pick or end.");
    shortId(body.actionId, "actionId");
    const requestSha256 = hash(canonical(body));
    return this.#mutate(sessionId, (doc) => {
      const relay = doc.relay;
      if (!relay || body.sessionId !== sessionId) fail("INVALID_REQUEST", "Select the original Splice session.");
      const prior = [relay.choice, relay.ended, ...relay.requests].find((entry) => entry?.actionId === body.actionId);
      if (prior) {
        receipt(prior, requestSha256);
        return { replay: true, value: { replay: true, actionId: body.actionId } };
      }
      if (doc.responseActions.some((r) => r.actionId === body.actionId)) fail("ACTION_CONFLICT", "An answer owns this action ID.");
      // Another round on every design leaves the status submitted until the rounds arrive. A request stays possible.
      if (doc.outcome || (doc.status === "submitted" && body.kind !== "request")) fail("INVALID_TRANSITION", "This review is closed.");
      const entry = { actionId: body.actionId, requestSha256, at: now() };
      if (body.kind === "end") {
        const missing = missingJobs(doc).map((job) => job.itemId);
        if (relay.ended || !missing.length) fail("INVALID_TRANSITION", "No jobs remain.");
        relay.ended = { ...entry, missing };
      } else {
        const item = proofOf(doc, body.proof);
        if (body.kind === "pick") {
          if (relay.choice) fail("INVALID_TRANSITION", "This review already has a pick.");
          relay.choice = { ...entry, proof: body.proof };
        } else {
          if (!["all", "builder", "design"].includes(body.target)) fail("INVALID_REQUEST", "Unknown request target.");
          if (body.reference !== undefined && proofOf(doc, body.reference) === item) fail("INVALID_REQUEST", "Reference another design.");
          const comment = text(body.comment, "Request", { optional: true });
          const pickr = normalizePickr(body.pickr, item);
          checkParts(item, pickr);
          if (!comment && !pickr.length) fail("INVALID_REQUEST", "Write a request or mark a part.");
          if (pickr.length && body.target !== "design") fail("INVALID_REQUEST", "Marks belong to one design.");
          relay.requests.push({ ...entry, proof: body.proof, target: body.target, pickr,
            ...(body.reference ? { reference: body.reference } : {}), ...(comment ? { comment } : {}) });
          if (relay.requests.length > 100 || Buffer.byteLength(JSON.stringify(relay.requests)) > LIMITS.content) {
            fail("INVALID_TRANSITION", "The request thread is full.");
          }
        }
      }
      return {
        value: { replay: false, actionId: body.actionId },
        // A pick wakes `wait` and takes a receipt, as an answer does.
        ...(body.kind === "pick" ? { onCommit: (next) => { next.lastResponseAt = next.relay.choice.at; next.lastResponseRevision = next.revision; } } : {}),
      };
    });
  }

  /** Agent: replace the renderer state of a Splice relay. It changes no item, answer or request, and confirms no answer. */
  recordProgress(sessionId, input) {
    const body = capture(input);
    shape(body, ["state", "jobs", "received", "read"]);
    if (!["running", "stopped"].includes(body.state)) fail("INVALID_REQUEST", "The renderer state must be running or stopped.");
    return this.#mutate(sessionId, (doc) => {
      if (!doc.relay) fail("INVALID_REQUEST", "Only a Splice session has a renderer state.");
      if (doc.outcome) fail("INVALID_TRANSITION", "This review is closed.");
      const names = doc.relay.jobs.map((job) => job.builder.toLowerCase());
      const left = new Set(doc.relay.jobs.map((job) => job.itemId));
      if (!Array.isArray(body.jobs)) fail("INVALID_REQUEST", "jobs must be a list.");
      const jobs = body.jobs.map((job) => {
        shape(job, ["itemId", "round", "state"], ["reason"]);
        if (!left.delete(job.itemId)) fail("INVALID_REQUEST", "Each job state must name one planned job, once.");
        if (!["queued", "building", "failed"].includes(job.state) || (job.reason !== undefined) !== (job.state === "failed")) {
          fail("INVALID_REQUEST", "A job is queued, building, or failed with a reason.");
        }
        if (!Number.isInteger(job.round) || job.round < 1 || job.round > LIMITS.rounds + 1) fail("INVALID_REQUEST", "A job state needs the round of the awaited design.");
        if (job.reason === undefined) return { itemId: job.itemId, round: job.round, state: job.state };
        const reason = text(job.reason, "Failure reason", { max: LIMITS.reason });
        if (names.some((name) => reason.toLowerCase().includes(name))) fail("INVALID_REQUEST", "Keep builder names out of the failure reasons.");
        return { itemId: job.itemId, round: job.round, state: job.state, reason };
      });
      const actions = new Set([doc.relay.choice, doc.relay.ended, ...doc.relay.requests, ...doc.responseActions].map((entry) => entry?.actionId));
      const known = (ids, name) => {
        if (!Array.isArray(ids) || new Set(ids).size !== ids.length || ids.some((entry) => typeof entry !== "string" || !actions.has(entry))) {
          fail("INVALID_REQUEST", `${name} must list different owner actions of this session.`);
        }
        return ids;
      };
      doc.relay.progress = { state: body.state, at: now(), jobs, received: known(body.received, "received"), read: known(body.read, "read") };
      return { value: { at: doc.relay.progress.at } };
    });
  }

  /** Owner: submit one item response or a batch of item responses. The first saved response for each item is final. */
  respond(sessionId, input) {
    const body = capture(input);
    shape(body, ["actionId", "responses"], ["note", "sessionId"]);
    shortId(body.actionId, "actionId");
    const requestSha256 = hash(canonical(body));
    return this.#mutate(sessionId, (doc) => {
      if (doc.relay) {
        if (body.sessionId !== sessionId || body.note !== undefined) fail("INVALID_REQUEST", "Use the selected Splice session.");
        if ([doc.relay.choice, doc.relay.ended, ...doc.relay.requests].some((r) => r?.actionId === body.actionId)) {
          fail("ACTION_CONFLICT", "A Splice action owns this action ID.");
        }
      } else if (body.sessionId !== undefined) fail("INVALID_REQUEST", "Unexpected sessionId.");
      const prior = doc.responseActions.find((entry) => entry.actionId === body.actionId);
      if (prior) {
        receipt(prior, requestSha256);
        return { replay: true, value: { outcome: "submitted", replay: true, itemIds: prior.itemIds, status: doc.status } };
      }
      if (doc.relay && doc.outcome) fail("INVALID_TRANSITION", "This review is closed.");
      if (!Array.isArray(body.responses) || !body.responses.length) {
        fail("INVALID_REQUEST", "Supply at least one item response.");
      }
      const note = text(body.note, "Note", { optional: true, empty: true });
      const seen = new Set();
      const validated = [];
      let alreadyAnswered = 0;
      for (const raw of body.responses) {
        if (doc.relay) {
          shape(raw, ["itemId", "decision", "round", "contentSha256"], ["comment", "pickr"]);
          if (raw.decision !== "another-round") fail("INVALID_REQUEST", "Use the Splice pick to choose a proof.");
          proofOf(doc, { itemId: raw.itemId, round: raw.round, contentSha256: raw.contentSha256 });
        } else shape(raw, ["itemId", "decision"], ["pick", "comment", "pickr", "round"]);
        tokenId(raw.itemId, "itemId");
        if (seen.has(raw.itemId)) fail("INVALID_REQUEST", `Duplicate response for item ${raw.itemId}.`);
        seen.add(raw.itemId);
        if (raw.round !== undefined && (!Number.isInteger(raw.round) || raw.round < 1)) {
          fail("INVALID_REQUEST", `round for item ${raw.itemId} must be a whole number of at least 1.`);
        }
        if (raw.pickr !== undefined && raw.round === undefined) {
          fail("INVALID_REQUEST", `Response with pickr for item ${raw.itemId} must include round.`);
        }
        const item = doc.items.find((entry) => entry.itemId === raw.itemId);
        if (!item) fail("NOT_FOUND", `Item ${raw.itemId} does not exist in this session.`);
        if (item.status !== "open") fail("INVALID_TRANSITION", `Item ${raw.itemId} is ${item.status} and cannot accept a response.`);
        const currentRound = (item.rounds?.length ?? 0) + 1;
        if (raw.round !== undefined && raw.round !== currentRound) {
          fail("STALE_ROUND", `Item ${raw.itemId} now has round ${currentRound}. Nothing was saved.`);
        }
        // A stale overview can name an option that no longer exists. Check the round before the option.
        const pickr = normalizePickr(raw.pickr, item);
        if (doc.relay) checkParts(item, pickr);
        if (item.response) { alreadyAnswered += 1; continue; }
        const allowed = ACTIONS[item.actions];
        if (!allowed.includes(raw.decision)) {
          fail("INVALID_REQUEST", `Decision ${raw.decision} is not allowed for item ${raw.itemId} (allowed: ${allowed.join(", ")}).`);
        }
        const comment = text(raw.comment, "Comment", { optional: true, empty: true });
        const hasComment = Boolean(comment?.trim());
        const hasPickr = pickr.length > 0;
        let pick = null;
        if (item.kind === "component") {
          if (raw.pick !== undefined && raw.pick !== null) {
            fail("INVALID_REQUEST", `Component item ${raw.itemId} takes no option pick.`);
          }
          if (raw.decision === "another-round" && !hasComment && !hasPickr) {
            fail("INVALID_REQUEST", `Write a comment or add a Pickr mark explaining what to change before requesting another round on ${raw.itemId}.`);
          }
        } else {
          const validPick = typeof raw.pick === "string" && item.options.some((opt) => opt.optionId === raw.pick);
          if (raw.pick !== undefined && raw.pick !== null && !validPick) {
            fail("INVALID_REQUEST", `pick for item ${raw.itemId} must name one option of that item, or null.`);
          }
          pick = validPick ? raw.pick : null;
          if (raw.decision === "another-round") {
            if (!pick && !hasComment && !hasPickr) {
              fail("INVALID_REQUEST", `Select an option, write a comment or add a Pickr mark before requesting another round on ${raw.itemId}.`);
            }
          } else if (!pick && !hasComment) {
            fail("INVALID_REQUEST", `Pick an option or write a custom comment for item ${raw.itemId}.`);
          }
        }
        validated.push({ item, decision: raw.decision, pick, comment: hasComment ? comment : undefined, pickr });
      }
      if (!validated.length && alreadyAnswered === body.responses.length) {
        return { replay: true, value: { outcome: "already-submitted", replay: true, itemIds: [], status: doc.status } };
      }
      if (alreadyAnswered > 0) {
        fail("INVALID_TRANSITION", "One or more selected items already have a submitted response.");
      }
      const at = now();
      const itemIds = [];
      for (const entry of validated) {
        entry.item.response = {
          actionId: body.actionId,
          decision: entry.decision,
          ...(entry.item.kind !== "component" ? { pick: entry.pick } : {}),
          ...(entry.comment !== undefined ? { comment: entry.comment } : {}),
          ...(entry.pickr.length ? { pickr: entry.pickr } : {}),
          submittedAt: at,
        };
        // Fulfill/cancel any stale pending expand on an item that the owner already decided.
        for (const req of doc.expandRequests) {
          if (req.itemId === entry.item.itemId && req.status === "pending") {
            req.status = "cancelled";
            req.fulfilledAt = at;
          }
        }
        itemIds.push(entry.item.itemId);
      }
      if (note?.trim()) doc.note = doc.note ? `${doc.note}\n\n${note}` : note;
      const openItems = doc.items.filter((entry) => entry.status === "open");
      doc.status = openItems.every((entry) => entry.response !== null) ? "submitted" : "partial";
      if (doc.status === "submitted" && doc.relay && !doc.relay.ended && missingJobs(doc).length) {
        fail("INVALID_TRANSITION", "Wait for the other designs, end arrivals, or send a request.");
      }
      doc.lastResponseAt = at;
      doc.responseActions.push({ actionId: body.actionId, requestSha256, itemIds, at });
      return {
        value: { outcome: "submitted", replay: false, itemIds, status: doc.status },
        onCommit: (next) => { next.lastResponseRevision = next.revision; },
      };
    });
  }

  /** Agent: confirm that it has read the latest submitted response(s). */
  markReceived(sessionId) {
    return this.#mutate(sessionId, (doc) => {
      if (!doc.lastResponseRevision) fail("INVALID_TRANSITION", "A receipt follows at least one submitted response of the owner.");
      if (doc.receivedRevision >= doc.lastResponseRevision && doc.receivedAt) {
        return { replay: true, value: { receivedAt: doc.receivedAt, receivedRevision: doc.receivedRevision, replay: true } };
      }
      doc.receivedAt = now();
      doc.receivedRevision = doc.lastResponseRevision;
      return { value: { receivedAt: doc.receivedAt, receivedRevision: doc.receivedRevision, replay: false } };
    });
  }

  /** Agent: record a short final outcome summary. */
  recordOutcome(sessionId, input) {
    const body = capture(input);
    shape(body, ["actionId", "summary"]);
    shortId(body.actionId, "actionId");
    const requestSha256 = hash(canonical(body));
    return this.#mutate(sessionId, (doc) => {
      if (doc.outcome?.actionId === body.actionId) {
        receipt(doc.outcome, requestSha256);
        return { replay: true, value: { outcome: doc.outcome, replay: true } };
      }
      // In Splice, a pick is the owner's final choice and is not an answer of an item.
      if (!doc.lastResponseRevision && !doc.relay?.choice) fail("INVALID_TRANSITION", "An outcome follows at least one submitted response of the owner.");
      if (doc.outcome) fail("OUTCOME_EXISTS", "This Feedback session already has an outcome.");
      if (doc.relay && !doc.relay.ended && missingJobs(doc).length) {
        fail("INVALID_TRANSITION", "Finish the planned arrivals before recording an outcome.");
      }
      doc.outcome = { actionId: body.actionId, requestSha256, summary: text(body.summary, "Outcome summary"), at: now() };
      return { value: { outcome: doc.outcome, replay: false } };
    });
  }
}

/** A saved response without legacy rating-only marks and Pickr ratings. The record on disk keeps them. */
function shownResponse(response) {
  if (!Array.isArray(response?.pickr)) return;
  response.pickr = shownMarks(response.pickr);
  if (!response.pickr.length) delete response.pickr;
}

function pendingExpandsOf(doc) {
  const itemsById = new Map(doc.items.map((item) => [item.itemId, item]));
  const out = [];
  for (const req of doc.expandRequests ?? []) {
    if (req.status !== "pending") continue;
    const item = itemsById.get(req.itemId);
    if (!item || item.status !== "open" || item.response !== null) continue;
    const remaining = req.optionIds.filter((optId) => {
      const opt = item.options?.find((entry) => entry.optionId === optId);
      return Boolean(opt && opt.expandable && !opt.expanded);
    });
    if (remaining.length) out.push({ itemId: req.itemId, optionIds: remaining, requestedAt: req.requestedAt });
  }
  return out;
}

function countsOf(doc) {
  const actionable = doc.items.filter((item) => item.status === "open");
  const answered = actionable.filter((item) => item.response !== null);
  return { actionableCount: actionable.length, answeredCount: answered.length, openCount: actionable.length - answered.length };
}

function summary(doc) {
  const { actionableCount, answeredCount, openCount } = countsOf(doc);
  const pendingExpands = pendingExpandsOf(doc);
  return {
    sessionId: doc.sessionId,
    workflow: doc.workflow,
    layout: doc.layout,
    title: doc.title,
    status: doc.status,
    createdAt: doc.createdAt,
    updatedAt: doc.updatedAt,
    revision: doc.revision,
    items: doc.items.length,
    actionableCount,
    answeredCount,
    openCount,
    pendingExpands: pendingExpands.length,
    hasOutcome: Boolean(doc.outcome),
    // The outcome of a Splice relay is final, also when the owner answered no item: the store refuses each later answer.
    ...(doc.relay && doc.outcome ? { ended: true } : {}),
    // The owner answered and the agent must act: an answer that no agent read yet, or, with no final outcome, a Splice pick or an item that waits for its next round.
    awaitsAgent: (doc.lastResponseRevision ?? 0) > (doc.receivedRevision ?? 0) ||
      (!doc.outcome && (Boolean(doc.relay?.choice) || doc.items.some((item) => item.status === "open" && item.response?.decision === "another-round"))),
    ...(doc.relay?.choice ? { picked: true } : {}),
    isNew: !doc.seenAt,
    ...(doc.round > 1 ? { round: doc.round } : {}),
    ...(doc.previous ? { previousSessionId: doc.previous.sessionId } : {}),
    ...(doc.repo ? { repo: { ...doc.repo } } : {}),
    ...(doc.herdr ? { herdr: { ...doc.herdr } } : {}),
  };
}

function view(doc) {
  const copy = structuredClone(doc);
  delete copy.ratings;
  delete copy.rating;
  for (const item of copy.items ?? []) {
    shownResponse(item.response);
    for (const round of item.rounds ?? []) shownResponse(round.response);
  }
  // The age by the clock of the server: the page can then show a stale renderer without a comparison of two clocks.
  if (copy.relay?.progress) copy.relay.progress.ageMs = Math.max(0, Date.now() - Date.parse(doc.relay.progress.at));
  return {
    ...copy,
    isNew: !doc.seenAt,
    pendingExpands: pendingExpandsOf(doc),
    ...countsOf(doc),
  };
}
