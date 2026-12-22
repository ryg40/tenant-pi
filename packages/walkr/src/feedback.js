// A2UI renderer for Walkr Feedback sessions (components, decision trees, and grill-me sessions).
// Every visible element is drawn from checked A2UI v1.0 messages by createA2uiHost (no createElement for content).
// Untrusted HTML previews and option concept overviews load exclusively in sandboxed WalkrFrame iframes served under
// /_walkr/feedback/o/<capability>/...
import {
  A2UI_BASIC_CATALOG,
  A2UI_CHAT_ROLE,
  A2UI_COMPOSER,
  A2UI_DISPLAY,
  A2UI_EXPANDED,
  A2UI_FIT_OVERVIEW,
  A2UI_FRAME_HEIGHT,
  A2UI_FRAME_HEIGHT_RANGE,
  A2UI_HIDE_LABEL,
  A2UI_LIMITS,
  A2UI_MAX_LENGTH,
  A2UI_OPTION_DETAILS,
  A2UI_PICKR,
  A2UI_READ_ONLY,
  A2UI_TILE_WIDTH,
  A2UI_VERSION,
  TILE_WIDTHS,
  createA2uiHost,
} from "./a2ui.js";
import { ZOOM_LEVELS } from "./frame-zoom.js";
import { PICKR_LIMITS, renderTextBlocks } from "./pickr.js";

const TEXT_MAX = 8000;
const CHUNK_CHARS = 8000;
const INLINE_COMPONENTS_LIMIT = 160;
const INLINE_BYTES_LIMIT = 48 * 1024;
const CUSTOM_PICK = "__custom__";
const FEEDBACK_FRAME_BASE = /^\/_walkr\/feedback\/o\/[a-f0-9]{64}$/;

const ACTION_BUTTONS = {
  "accept-revise": [{ decision: "accept", label: "Accept", primary: true }, { decision: "another-round", label: "Another round", primary: false }],
  "submit-revise": [{ decision: "submit", label: "Submit", primary: true }, { decision: "another-round", label: "Another round", primary: false }],
  "accept-only": [{ decision: "accept", label: "Accept", primary: true }],
  "submit-only": [{ decision: "submit", label: "Submit", primary: true }],
};

const DECISION_LABELS = {
  accept: "Accepted",
  submit: "Submitted",
  "another-round": "Another round requested",
};

const KIND_LABELS = {
  component: "Component",
  decision: "Decision",
  grill: "Grill",
};

const DONE_PILLS = {
  accept: "✓ Accepted",
  submit: "✓ Submitted",
};

// The zoom mode `fit` follows the width of the box; a number is a fixed level.
const FIT = "fit";
// The longest line under the title of a folded tile.
const WINNER_MAX = 160;
// The label of the toggle under the head summary of an unfolded tile, closed and open.
const SUMMARY_MORE = "Full summary";
const SUMMARY_LESS = "Less";

const pathRef = (name) => ({ "@path": `/${name}` });
const ext = (values) => ({ "@metadata": { extensions: values } });
// The start height that the session asked for one HTML frame; the store checked the range. No field: the CSS default.
const frameHeight = (block) => (Number.isInteger(block?.height) ? ext({ [A2UI_FRAME_HEIGHT]: block.height }) : {});
// An HTML component preview that asks to fit its content (`fit: "content"`): its frame takes the height of its whole
// document at the current zoom, from 160 px up to PREVIEW_FIT_MAX; a taller document scrolls inside the frame.
const fitsContent = (block) => block?.format === "html" && block.fit === "content";
const PREVIEW_FIT_MAX = 20000;
const surfaceMsg = (surfaceId, components, dataModel = {}) => [
  { version: A2UI_VERSION, createSurface: { surfaceId, catalogId: A2UI_BASIC_CATALOG, components, dataModel } },
];
const byteSize = (value) => new TextEncoder().encode(JSON.stringify(value)).length;
const shortLabel = (value, fallback = "Preview") => {
  const clean = String(value ?? "").trim();
  return (clean || fallback).slice(0, 256);
};
const part = (node, id) => node?.querySelector(`[data-a2ui-id="${id}"]`) ?? null;

function localTime(value, fallback = "unknown") {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) return fallback;
  const two = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}`;
}

const currentFrameUrl = (frames, sessionId, itemId, optionId = "preview") =>
  `${frames}/${sessionId}/${encodeURIComponent(itemId)}/${encodeURIComponent(optionId)}`;

function sanitizeDraftPickr(list) {
  if (!Array.isArray(list)) return [];
  const seen = new Set();
  const out = [];
  for (const item of list) {
    if (out.length >= PICKR_LIMITS.marks) break;
    if (!item || typeof item !== "object" || typeof item.path !== "string" || !item.path || typeof item.component !== "string" || !item.component || typeof item.comment !== "string" || !item.comment.trim()) continue;
    const partPath = item.path.slice(0, PICKR_LIMITS.path);
    if (item.optionId !== undefined && typeof item.optionId !== "string") continue;
    const key = JSON.stringify([item.optionId, partPath]);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({
      ...(item.optionId !== undefined ? { optionId: item.optionId } : {}),
      component: String(item.component).slice(0, PICKR_LIMITS.component),
      path: partPath,
      comment: item.comment,
      text: typeof item.text === "string" ? item.text.slice(0, PICKR_LIMITS.text) : "",
    });
  }
  return out;
}

function payloadPickr(list) {
  return sanitizeDraftPickr(list).map((item) => ({
    ...(item.optionId !== undefined ? { optionId: item.optionId } : {}),
    component: item.component,
    path: item.path,
    comment: item.comment.trim().slice(0, PICKR_LIMITS.comment),
    ...(item.text.trim() ? { text: item.text.trim().slice(0, PICKR_LIMITS.text) } : {}),
  }));
}

function itemValidation(item, draft) {
  const comment = (draft.comment ?? "").trim();
  const marks = Array.isArray(draft.pickr) ? draft.pickr : [];
  const overlong = (draft.comment ?? "").length > TEXT_MAX || marks.some((m) => typeof m?.comment === "string" && m.comment.length > TEXT_MAX);
  if (overlong) {
    return {
      canPrimary: false,
      canRevise: false,
      hint: `Comment must be at most ${TEXT_MAX} characters.`,
    };
  }
  if (item.kind === "component") {
    const hasFeedback = Boolean(comment || marks.length);
    return {
      canPrimary: true,
      canRevise: hasFeedback,
      hint: hasFeedback ? "" : "Write a comment or add a Pickr mark to request another round.",
    };
  }
  const hasOption = Boolean(draft.pick && draft.pick !== CUSTOM_PICK && item.options?.some((opt) => opt.optionId === draft.pick));
  const isCustom = draft.pick === CUSTOM_PICK;
  const canPrimary = hasOption || (isCustom && Boolean(comment));
  const canRevise = hasOption || Boolean(comment || marks.length);
  let hint = "";
  if (!canPrimary && !canRevise) hint = "Pick an option, or choose Custom and write a comment.";
  else if (!canPrimary && marks.length && item.actions?.endsWith("-revise")) hint = "Your marks are enough for Another round. To submit, pick an option or write a custom answer.";
  else if (!canPrimary) hint = "Pick an option, or write a comment for your custom answer.";
  return { canPrimary, canRevise, hint };
}

function batchIncluded(item, draft) {
  const v = itemValidation(item, draft);
  if (!v.canPrimary) return false;
  if (item.kind === "component") return Boolean(draft.includeBatch);
  return true;
}

function primaryDecisionOf(actions) {
  return actions.startsWith("accept") ? "accept" : "submit";
}

const itemRound = (item) => (item.rounds?.length ?? 0) + 1;

function makeResponsePayload(item, draft, decision) {
  const round = itemRound(item);
  const comment = (draft.comment ?? "").trim();
  const pickr = payloadPickr(draft.pickr);
  const response = { itemId: item.itemId, round, decision, ...(comment ? { comment } : {}), ...(pickr.length ? { pickr } : {}) };
  if (item.kind !== "component") {
    response.pick = draft.pick && draft.pick !== CUSTOM_PICK && item.options?.some((opt) => opt.optionId === draft.pick) ? draft.pick : null;
  }
  return response;
}

function pendingFor(v, itemId, optionId = null) {
  return (v.pendingExpands ?? []).some((req) => req.itemId === itemId && (optionId === null || req.optionIds.includes(optionId)));
}

function splitTextChunks(content) {
  const chunks = [];
  for (let start = 0; start < content.length;) {
    let end = Math.min(start + CHUNK_CHARS, content.length);
    if (end < content.length && /[\uD800-\uDBFF]/.test(content[end - 1])) end -= 1;
    chunks.push(content.slice(start, end));
    start = end;
  }
  return chunks.length ? chunks : [""];
}

function textChunkSurfaces(prefix, content, display = "code") {
  return splitTextChunks(content).map((chunk, idx) => surfaceMsg(`${prefix}-${idx}`, [
    { id: "root", component: "Text", text: chunk, ...(display ? ext({ [A2UI_DISPLAY]: display }) : {}) },
  ]));
}

function checkButton(id, label, variant, actionName, checkPath, context = {}) {
  return [
    {
      id,
      component: "Button",
      child: `${id}-label`,
      variant,
      action: { event: { name: actionName, context } },
      ...(checkPath ? { "@checks": [{ condition: pathRef(checkPath), message: "" }] } : {}),
    },
    { id: `${id}-label`, component: "Text", text: label },
  ];
}

function zoomControls(prefix, target, percentPath, components, { fit = false } = {}) {
  const rowId = `${prefix}-zoom`;
  const btn = (suffix, text, step) => [
    { id: `${prefix}-z-${suffix}`, component: "Button", child: `${prefix}-zl-${suffix}`, variant: "default", action: { event: { name: "zoom", context: { target, step } } } },
    { id: `${prefix}-zl-${suffix}`, component: "Text", text },
  ];
  const ids = [`${prefix}-z-out`, `${prefix}-z-reset`, `${prefix}-z-in`, ...(fit ? [`${prefix}-z-fit`] : []), `${prefix}-z-full`];
  components.push(
    { id: rowId, component: "Row", align: "center", children: ids },
    ...btn("out", "−", "out"),
    ...btn("reset", pathRef(percentPath), "reset"),
    ...btn("in", "+", "in"),
    ...(fit ? btn("fit", "Fit", "fit") : []),
    ...btn("full", "Full page", "full"),
  );
  return rowId;
}

// ---- Tile rules (pure functions; the page and the tests use them) ----

/** The class of an item on the board: `done` (settled, skipped, accepted or submitted), `agent` (another round asked), else `open`. */
export function tileClassOf(item) {
  if (item.status === "settled" || item.status === "skipped") return "done";
  if (item.response) return item.response.decision === "another-round" ? "agent" : "done";
  return "open";
}

/** The request order as indexes of `view.items`: the order of `items`, or the depth-first order of a tree (a parent, then its children). */
export function requestOrder(view) {
  const items = view.items ?? [];
  if (view.layout !== "tree") return items.map((_, idx) => idx);
  const indexById = new Map(items.map((item, idx) => [item.itemId, idx]));
  const children = new Map();
  const roots = [];
  for (const [idx, item] of items.entries()) {
    if (item.parentId && item.parentId !== item.itemId && indexById.has(item.parentId)) {
      children.set(item.parentId, [...(children.get(item.parentId) ?? []), idx]);
    } else roots.push(idx);
  }
  const out = [];
  const seen = new Set();
  const walk = (idx) => {
    if (seen.has(idx)) return;
    seen.add(idx);
    out.push(idx);
    for (const kid of children.get(items[idx].itemId) ?? []) walk(kid);
  };
  roots.forEach(walk);
  items.forEach((_, idx) => walk(idx)); // An item in a cycle (the store refuses one) still shows once.
  return out;
}

// An option is rich when it has a concept overview, can expand, or was expanded (a patch sets expandedAt and clears expandable).
const richOption = (opt) => Boolean(opt.overview || opt.expandable === true || opt.expandedAt);

/**
 * The width of the tile of one item: `full`, `half` or `third`. The request field `tileWidth` wins; without it, a grill
 * is `half` and each other kind follows the content of the current round. The page makes a tile that stands alone on
 * the wall `full`.
 */
export function tileWidthOf(item) {
  if (TILE_WIDTHS.includes(item?.tileWidth)) return item.tileWidth;
  if (item?.kind === "grill") return "half";
  if (item.kind === "component") {
    if (item.preview?.format === "html") return "full";
    const content = typeof item.preview?.content === "string" ? item.preview.content : "";
    if (content.length > 4000) return "full";
    const wide = content.split("\n").some((line) => line.length > 100 || (/^\s*\|/.test(line) && line.length > 72));
    return wide ? "full" : "half";
  }
  const options = Array.isArray(item.options) ? item.options : [];
  if (options.filter(richOption).length >= 2) return "full";
  const brief = (options.length === 2 || options.length === 3)
    && !item.explanation
    && String(item.prompt ?? "").length <= 160
    && options.every((opt) => String(opt.label ?? "").length <= 40 && String(opt.summary ?? "").length <= 80 && !opt.explanation && !richOption(opt));
  return brief ? "third" : "half";
}

const clip = (value, max) => (value.length > max ? `${value.slice(0, Math.max(0, max - 1)).trimEnd()}…` : value);

/**
 * The line under the title of a folded tile, as `{ lead, label, rest }`: the option of the owner's draft, else the
 * recommended option and its summary, else the item summary, else a plain default. At most 160 characters.
 */
export function winnerLine(item, draft = null) {
  const optionOf = (id) => (Array.isArray(item.options) ? item.options.find((opt) => opt.optionId === id) : null);
  const picked = draft?.pick && draft.pick !== CUSTOM_PICK ? optionOf(draft.pick) : null;
  const recommended = item.kind !== "component" ? optionOf(item.recommended) : null;
  let line;
  if (picked) line = { lead: "Your pick", label: picked.label, rest: "" };
  else if (recommended) line = { lead: "Recommended", label: recommended.label, rest: recommended.summary ? ` · ${recommended.summary}` : "" };
  else if (item.summary) line = { lead: "", label: "", rest: item.summary };
  else if (item.kind === "component") {
    const format = item.preview?.format === "html" ? "HTML" : item.preview?.format === "markdown" ? "Markdown" : "Text";
    line = { lead: "", label: "", rest: `${format} preview` };
  } else line = { lead: "", label: "", rest: `${item.options?.length ?? 0} options, no recommendation` };
  const room = WINNER_MAX - (line.lead ? line.lead.length + 1 : 0);
  const label = clip(String(line.label), room);
  const rest = clip(String(line.rest), Math.max(0, room - label.length));
  return { lead: line.lead, label, rest };
}

/**
 * The order of the tiles. Each item is in it exactly one time: `wall` (the active unit, then the other open items in
 * request order, then the items with the agent) and `done` (the items that the request created settled or skipped, then
 * the answered items by the time of the answer, the newest last). `active` is `activeId` while that item is open, else
 * the first open item in request order.
 */
export function tileOrder(view, activeId = null) {
  const open = [];
  const agent = [];
  const preset = [];
  const answered = [];
  for (const idx of requestOrder(view)) {
    const item = view.items[idx];
    const cls = tileClassOf(item);
    if (cls === "open") open.push(item.itemId);
    else if (cls === "agent") agent.push(item.itemId);
    else if (item.status === "settled" || item.status === "skipped") preset.push(item.itemId);
    else answered.push(item);
  }
  const at = (item) => { const time = Date.parse(item.response?.submittedAt ?? ""); return Number.isFinite(time) ? time : 0; };
  answered.sort((a, b) => at(a) - at(b)); // A stable sort: equal times keep request order.
  const active = open.includes(activeId) ? activeId : open[0] ?? null;
  return {
    active,
    wall: active ? [active, ...open.filter((id) => id !== active), ...agent] : agent,
    done: [...preset, ...answered.map((item) => item.itemId)],
  };
}

/** The width of each wall slot by item ID: the rule of tileWidthOf, and `full` for a tile alone on the wall. */
function wallWidths(view, order) {
  const byId = new Map(view.items.map((item) => [item.itemId, item]));
  return order.wall.map((id) => (order.wall.length === 1 ? "full" : tileWidthOf(byId.get(id))));
}

const doneTitle = (view, order) => `Done · ${order.done.length} of ${view.items.length}`;

/**
 * Build the layout surface (`fb-layout`): the board (outcome, wall, empty line, Done heading, Done stack) and the dock
 * (receipt and batch) below it. Each item has one slot `slot-<index>`, in tile order; a wall slot carries its width.
 */
export function layoutMessages(view, order = tileOrder(view)) {
  const indexById = new Map(view.items.map((item, idx) => [item.itemId, idx]));
  const widths = wallWidths(view, order);
  const components = [];
  const wallIds = order.wall.map((id, at) => {
    const slotId = `slot-${indexById.get(id)}`;
    components.push({ id: slotId, component: "Column", children: [], ...ext({ [A2UI_TILE_WIDTH]: widths[at] }) });
    return slotId;
  });
  const doneIds = order.done.map((id) => {
    const slotId = `slot-${indexById.get(id)}`;
    components.push({ id: slotId, component: "Column", children: [] });
    return slotId;
  });
  components.push(
    { id: "outcome", component: "Column", children: [] },
    { id: "wall", component: "Column", children: wallIds },
    { id: "empty", component: "Text", text: "No open item. The agent has your answers." },
    { id: "done-head", component: "Text", variant: "h2", text: pathRef("doneTitle") },
    { id: "done", component: "Column", children: doneIds },
    { id: "board", component: "Column", children: ["outcome", "wall", "empty", "done-head", "done"] },
    { id: "receipt", component: "Column", children: [] },
    { id: "batch", component: "Column", children: [] },
    { id: "dock", component: "Row", align: "center", children: ["receipt", "batch"] },
    { id: "root", component: "Column", children: ["board", "dock"] },
  );
  return surfaceMsg("fb-layout", components, { doneTitle: doneTitle(view, order) });
}

/** Build the A2UI components for one archived past round (inline in an item surface or in its own overflow surface). */
function appendPastRound(components, chunks, v, item, entry, { frames, prefix, hasValidFrames, index }) {
  const r = entry.round;
  const p = `${prefix}r${r}`;
  const agentHeadId = `${p}-ahead`;
  const foldId = `${p}-fold`;
  const foldChildren = [];

  if (item.kind === "component") {
    if (entry.explanation) {
      components.push({ id: `${p}-exp`, component: "Text", text: entry.explanation });
      foldChildren.push(`${p}-exp`);
    }
    if (entry.preview) {
      if (entry.preview.format === "html" && hasValidFrames) {
        const src = `${frames}/${v.sessionId}/${encodeURIComponent(item.itemId)}/rounds/${r}/preview`;
        components.push(
          { id: `${p}-frame`, component: "WalkrFrame", label: shortLabel(`${item.title} — Round ${r}`), frame: src },
          { id: `${p}-fwrap`, component: "Column", children: [`${p}-frame`], ...frameHeight(entry.preview) },
        );
        foldChildren.push(`${p}-fwrap`);
      } else if (entry.preview.format !== "html") {
        if (entry.preview.content.length <= CHUNK_CHARS) {
          components.push({ id: `${p}-code`, component: "Text", text: entry.preview.content, ...ext({ [A2UI_DISPLAY]: "code" }) });
          foldChildren.push(`${p}-code`);
        } else {
          components.push({ id: `${p}-chunks`, component: "Column", children: [] });
          foldChildren.push(`${p}-chunks`);
          chunks.push({ slotId: `${p}-chunks`, surfaces: textChunkSurfaces(`fb-c-${index}-${p}`, entry.preview.content, "code") });
        }
      }
    }
  } else {
    if (entry.prompt) {
      components.push({ id: `${p}-prompt`, component: "Text", text: entry.prompt });
      foldChildren.push(`${p}-prompt`);
    }
    if (entry.explanation) {
      components.push({ id: `${p}-exp`, component: "Text", text: entry.explanation });
      foldChildren.push(`${p}-exp`);
    }
    const optCardIds = [];
    for (const [idx, opt] of (entry.options ?? []).entries()) {
      const op = `${p}-o${idx}`;
      const isRec = opt.optionId === entry.recommended;
      const isPicked = entry.response.pick === opt.optionId;
      const headKids = [`${op}-num`, `${op}-lbl`];
      components.push(
        { id: `${op}-num`, component: "Text", text: `Option ${idx + 1}`, ...ext({ [A2UI_DISPLAY]: "pill" }) },
        { id: `${op}-lbl`, component: "Text", text: opt.label, variant: "h4" },
      );
      if (isRec) {
        components.push({ id: `${op}-rec`, component: "Text", text: "Recommended", ...ext({ [A2UI_DISPLAY]: "pill-accent" }) });
        headKids.push(`${op}-rec`);
      }
      if (isPicked) {
        components.push({ id: `${op}-pk`, component: "Text", text: "Picked", ...ext({ [A2UI_DISPLAY]: "pill-ok" }) });
        headKids.push(`${op}-pk`);
      }
      const optKids = [`${op}-head`];
      components.push({ id: `${op}-head`, component: "Row", align: "center", children: headKids });
      if (opt.summary) {
        components.push({ id: `${op}-sum`, component: "Text", text: opt.summary, variant: "caption" });
        optKids.push(`${op}-sum`);
      }
      if (opt.explanation) {
        components.push({ id: `${op}-exp`, component: "Text", text: opt.explanation });
        optKids.push(`${op}-exp`);
      }
      if (opt.overview) {
        const ovKids = [`${op}-ovlbl`];
        components.push({ id: `${op}-ovlbl`, component: "Text", text: "Concept overview", variant: "caption" });
        if (opt.overview.format === "html" && hasValidFrames) {
          const src = `${frames}/${v.sessionId}/${encodeURIComponent(item.itemId)}/rounds/${r}/${encodeURIComponent(opt.optionId)}`;
          components.push(
            { id: `${op}-ovf`, component: "WalkrFrame", label: shortLabel(`${opt.label} concept overview`), frame: src },
            { id: `${op}-ovw`, component: "Column", children: [`${op}-ovf`], ...frameHeight(opt.overview) },
          );
          ovKids.push(`${op}-ovw`);
        } else if (opt.overview.format !== "html") {
          if (opt.overview.content.length <= CHUNK_CHARS) {
            components.push({ id: `${op}-ovc`, component: "Text", text: opt.overview.content, ...ext({ [A2UI_DISPLAY]: "code" }) });
            ovKids.push(`${op}-ovc`);
          } else {
            components.push({ id: `${op}-ovch`, component: "Column", children: [] });
            ovKids.push(`${op}-ovch`);
            chunks.push({ slotId: `${op}-ovch`, surfaces: textChunkSurfaces(`fb-ov-${index}-${op}`, opt.overview.content, "code") });
          }
        }
        components.push({ id: `${op}-ov`, component: "Column", children: ovKids });
        optKids.push(`${op}-ov`);
      }
      components.push(
        { id: `${op}-col`, component: "Column", children: optKids },
        { id: `${op}-card`, component: "Card", child: `${op}-col` },
      );
      optCardIds.push(`${op}-card`);
    }
    if (entry.response.pick === null && entry.response.comment) {
      const cp = `${p}-oc`;
      components.push(
        { id: `${cp}-lbl`, component: "Text", text: "Custom / another direction", variant: "h4" },
        { id: `${cp}-pk`, component: "Text", text: "Picked", ...ext({ [A2UI_DISPLAY]: "pill-ok" }) },
        { id: `${cp}-row`, component: "Row", align: "center", children: [`${cp}-lbl`, `${cp}-pk`] },
        { id: `${cp}-card`, component: "Card", child: `${cp}-row` },
      );
      optCardIds.push(`${cp}-card`);
    }
    if (optCardIds.length) {
      components.push({ id: `${p}-opts`, component: "Column", children: optCardIds });
      foldChildren.push(`${p}-opts`);
    }
  }

  components.push(
    { id: `${p}-pill`, component: "Text", text: `Round ${r}`, ...ext({ [A2UI_DISPLAY]: "pill" }) },
    { id: `${p}-time`, component: "Text", text: localTime(entry.createdAt ?? entry.response.submittedAt), variant: "caption" },
    { id: agentHeadId, component: "Row", align: "center", children: [`${p}-pill`, `${p}-time`] },
    { id: foldId, component: "Column", children: foldChildren, ...ext({ walkr_fold: shortLabel(`Round ${r} ${item.kind === "component" ? "preview" : "options"}`) }) },
    { id: `${p}-agent`, component: "Column", children: [agentHeadId, foldId], ...ext({ [A2UI_CHAT_ROLE]: "agent" }) },
  );

  // Owner bubble for this past round
  const ownerHeadKids = [`${p}-dec`];
  const decTone = entry.response.decision === "another-round" ? "pill-warn" : "pill-ok";
  components.push({ id: `${p}-dec`, component: "Text", text: DECISION_LABELS[entry.response.decision] || entry.response.decision, ...ext({ [A2UI_DISPLAY]: decTone }) });
  if (item.kind !== "component" && (entry.response.pick || entry.response.comment)) {
    const pickedLabel = entry.response.pick
      ? entry.options?.find((opt) => opt.optionId === entry.response.pick)?.label ?? entry.response.pick
      : "Custom";
    components.push({ id: `${p}-pick`, component: "Text", text: pickedLabel, variant: "h4" });
    ownerHeadKids.push(`${p}-pick`);
  }
  components.push(
    { id: `${p}-otime`, component: "Text", text: localTime(entry.response.submittedAt), variant: "caption" },
  );
  ownerHeadKids.push(`${p}-otime`);
  const ownerKids = [`${p}-ohead`];
  components.push({ id: `${p}-ohead`, component: "Row", align: "center", children: ownerHeadKids });
  if (entry.response.comment) {
    components.push({ id: `${p}-comment`, component: "Text", text: entry.response.comment });
    ownerKids.push(`${p}-comment`);
  }
  appendSavedMarks(components, chunks, ownerKids, entry.response.pickr, index, p);
  components.push({ id: `${p}-owner`, component: "Column", children: ownerKids, ...ext({ [A2UI_CHAT_ROLE]: "owner" }) });

  return [`${p}-agent`, `${p}-owner`];
}

function appendSavedMarks(components, chunks, ownerKids, marks, index, p) {
  if (!Array.isArray(marks) || !marks.length) return;
  const count = marks.length;
  const lines = marks.map((mark) => {
    const note = mark.comment ? `\n  ${mark.comment}` : "";
    const option = mark.optionId ? `${mark.optionId}: ` : "";
    return `${option}${mark.path}${note}`;
  }).join("\n");
  components.push({ id: `${p}-pickr-head`, component: "Text", text: `Pickr marks (${count})`, variant: "caption" });
  ownerKids.push(`${p}-pickr-head`);
  if (lines.length <= CHUNK_CHARS) {
    components.push({ id: `${p}-pickr-list`, component: "Text", text: lines });
    ownerKids.push(`${p}-pickr-list`);
  } else {
    components.push({ id: `${p}-pickr-chunks`, component: "Column", children: [] });
    ownerKids.push(`${p}-pickr-chunks`);
    chunks.push({ slotId: `${p}-pickr-chunks`, surfaces: textChunkSurfaces(`fb-c-${index}-${p}-pk`, lines, null) });
  }
}

function buildPastRoundSurface(v, item, entry, { frames, surfaceId, hasValidFrames, index }) {
  const components = [];
  const chunks = [];
  const ids = appendPastRound(components, chunks, v, item, entry, { frames, prefix: "", hasValidFrames, index });
  components.push({ id: "root", component: "Column", children: ids });
  return { messages: surfaceMsg(surfaceId, components), chunks, round: entry.round };
}

const EMPTY_DRAFT = Object.freeze({ pick: null, comment: "", includeBatch: false, pickr: [] });

function clockTime(value) {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) return "";
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

/** `Ready` when the draft goes with Submit all ready, `Draft` for another draft, else an empty text (the pill hides). */
function draftStateOf(item, draft) {
  if (!draft || item.response || item.status !== "open") return "";
  const has = Boolean(draft.pick || draft.includeBatch || (draft.comment ?? "").trim() || (Array.isArray(draft.pickr) && draft.pickr.length));
  if (!has) return "";
  return batchIncluded(item, draft) ? "Ready" : "Draft";
}

/**
 * The top tile of the second wall column, or null. `spans` gives the grid tracks (of six) of each wall tile as the page
 * lays it out. The grid fills the top row first, so the first wall tile after the active unit that fits in the tracks
 * beside it stands there. A wall of one column (six tracks each) or a full active unit has none; so has a tile with the
 * agent there.
 */
function besideActive(view, order, spans) {
  if (!order.active) return null;
  const room = 6 - (spans.get(order.active) ?? 6);
  const id = room > 0 ? order.wall.slice(1).find((wallId) => (spans.get(wallId) ?? 6) <= room) : undefined;
  const item = id ? view.items.find((entry) => entry.itemId === id) : null;
  return item && tileClassOf(item) === "open" ? id : null;
}

/**
 * The state of the tile of one item: `{ tile, expanded }`. `tile` is active, waiting, open, agent or done. The active
 * unit and the top tile of the second column (`beside`) start unfolded. `folded` holds the open tiles that the owner
 * folded, at any position: such a tile stays folded when it becomes the active unit or `beside`.
 */
function tileStateOf(item, order, { folded = null, unfolded = null, doneOpen = null, beside = null } = {}) {
  const id = item.itemId;
  const cls = tileClassOf(item);
  if (cls === "done") return { tile: "done", expanded: Boolean(doneOpen?.has(id)) };
  if (cls === "agent") return { tile: "agent", expanded: Boolean(unfolded?.has(id)) };
  if (id === order.active) return { tile: "active", expanded: !folded?.has(id) };
  if (folded?.has(id)) return { tile: "waiting", expanded: false };
  return id === beside || unfolded?.has(id) ? { tile: "open", expanded: true } : { tile: "waiting", expanded: false };
}

/** The 1-based place of each item in request order, by item ID. */
function positionsOf(view) {
  return new Map(requestOrder(view).map((idx, at) => [view.items[idx].itemId, at + 1]));
}

const positionText = (position, total) => `${position} of ${total}`;

function headPills(components, dataModel, v, item, { tile, fresh, position, total }) {
  dataModel.position = positionText(position, total);
  const ids = [];
  const pill = (id, text, display) => {
    components.push({ id, component: "Text", text, ...ext({ [A2UI_DISPLAY]: display }) });
    ids.push(id);
  };
  if (tile === "active") pill("now", "Now", "pill-accent");
  pill("kind-pill", KIND_LABELS[item.kind] || item.kind, "pill");
  const rounds = item.rounds?.length ?? 0;
  if (rounds > 0) pill("round-pill", `Round ${rounds + 1}`, "pill-accent");
  if (tile === "agent") pill("agent-pill", "With the agent", "pill-warn");
  else if (pendingFor(v, item.itemId)) pill("pending-pill", "Expanding...", "pill-accent");
  else {
    components.push({ id: "draft-pill", component: "Text", text: pathRef("draftState"), ...ext({ [A2UI_DISPLAY]: "pill" }) });
    ids.push("draft-pill");
  }
  if (fresh) pill("new-pill", "New round", "pill-accent");
  components.push(
    { id: "pos", component: "Text", text: pathRef("position"), variant: "caption" },
    { id: "pills", component: "Row", align: "center", children: [...ids, "pos"] },
  );
  return "pills";
}

/** The trail line of a tree child: the title of the parent and the branch label. */
function trailRow(components, v, item) {
  const parent = item.parentId ? v.items.find((entry) => entry.itemId === item.parentId) : null;
  if (!parent && !item.branchLabel) return null;
  const kids = [];
  if (parent) {
    components.push({ id: "trail-parent", component: "Text", text: parent.title, variant: "caption" });
    kids.push("trail-parent");
  }
  if (item.branchLabel) {
    components.push({ id: "branch", component: "Text", text: item.branchLabel, ...ext({ [A2UI_DISPLAY]: "pill-accent" }) });
    kids.push("branch");
  }
  components.push({ id: "trail", component: "Row", align: "center", children: kids });
  return "trail";
}

function titleButton(components, item, variant, expanded) {
  components.push(
    {
      id: "title",
      component: "Button",
      child: "title-text",
      variant: "borderless",
      action: { event: { name: "toggleTile", context: { itemId: item.itemId } } },
      ...ext({ [A2UI_EXPANDED]: expanded }),
    },
    { id: "title-text", component: "Text", text: item.title, variant },
  );
  return "title";
}

function winnerRow(components, dataModel, item, draft) {
  const line = winnerLine(item, draft);
  Object.assign(dataModel, { wLead: line.lead, wLabel: line.label, wRest: line.rest });
  components.push(
    { id: "w-lead", component: "Text", text: pathRef("wLead"), variant: "caption" },
    { id: "w-label", component: "Text", text: pathRef("wLabel") },
    { id: "w-rest", component: "Text", text: pathRef("wRest") },
    { id: "winner", component: "Row", children: ["w-lead", "w-label", "w-rest"] },
  );
  return "winner";
}

/**
 * The parts of the thread of one item, in the body of an unfolded tile or an open Done row: the fold of the earlier
 * rounds, the current round (explanation, prompt, preview or options, Pickr marks), the saved answer, and the composer
 * while the item is open and not read-only. Returns the body IDs, the zoom row of an HTML preview and the composer flag.
 */
function bodyParts(v, item, index, o, { inline, components, chunks, pastSurfaces, zoomTargets, dataModel, readOnly = false, lean = false }) {
  const { frames, hasValidFrames, locked = false, zoomState = {} } = o;
  const ids = [];
  // A lean build leaves out the earlier rounds (see openMessages).
  const pastRounds = Array.isArray(item.rounds) && !lean ? item.rounds : [];
  if (pastRounds.length) {
    const earlierKids = [];
    if (inline) {
      for (const entry of pastRounds) earlierKids.push(...appendPastRound(components, chunks, v, item, entry, { frames, prefix: "", hasValidFrames, index }));
    } else {
      components.push({ id: "past-rounds", component: "Column", children: [] });
      earlierKids.push("past-rounds");
      for (const entry of pastRounds) {
        pastSurfaces.push(buildPastRoundSurface(v, item, entry, { frames, surfaceId: `fb-r-${index}-${entry.round}`, hasValidFrames, index }));
      }
    }
    components.push({ id: "earlier", component: "Column", children: earlierKids, ...ext({ walkr_fold: `Earlier rounds (${pastRounds.length})` }) });
    ids.push("earlier");
  }

  const answered = Boolean(item.response);
  const activeDraft = o.draft ?? EMPTY_DRAFT;
  const validation = itemValidation(item, activeDraft);
  let zoomRow = null;

  if (item.kind === "component") {
    if (item.explanation) {
      components.push({ id: "explanation", component: "Text", text: item.explanation });
      ids.push("explanation");
    }
    if (item.preview) {
      if (item.preview.format === "html" && hasValidFrames) {
        dataModel.previewZoom = zoomState.preview?.label ?? "Fit";
        zoomRow = zoomControls("preview", "preview", "previewZoom", components, { fit: true });
        zoomTargets.push({ key: "preview", wrapId: "preview-wrap", prefix: "preview", percentKey: "previewZoom", label: item.title, fit: true, fitContent: fitsContent(item.preview) });
        const src = currentFrameUrl(frames, v.sessionId, item.itemId);
        components.push(
          { id: "preview-frame", component: "WalkrFrame", label: shortLabel(item.title), frame: src, ...ext({ [A2UI_PICKR]: true }) },
          { id: "preview-wrap", component: "Column", children: ["preview-frame"], ...frameHeight(item.preview) },
        );
        ids.push("preview-wrap");
      } else if (item.preview.format !== "html") {
        components.push({ id: "preview-stage", component: "Column", children: [] });
        ids.push("preview-stage");
      }
      components.push({ id: "preview-pickr", component: "Column", children: [] });
      ids.push("preview-pickr");
    }
  } else {
    if (item.prompt) {
      components.push({ id: "prompt", component: "Text", text: item.prompt });
      ids.push("prompt");
    }
    if (item.explanation) {
      components.push({ id: "explanation", component: "Text", text: item.explanation });
      ids.push("explanation");
    }
    const activePick = answered ? (item.response.pick ?? (item.response.comment ? CUSTOM_PICK : null)) : activeDraft.pick;
    dataModel.pick = activePick ? [activePick] : [];
    dataModel.pickLocked = answered || locked || readOnly;

    const options = [];
    const optionDetails = [];
    const unexpanded = (item.options ?? []).filter((opt) => opt.expandable && !opt.expanded);

    for (const [optIdx, opt] of (item.options ?? []).entries()) {
      const isRec = opt.optionId === item.recommended;
      const isPicked = answered && item.response.pick === opt.optionId;
      const bodyKids = [];

      if (isPicked) {
        components.push({ id: `opt-picked-${optIdx}`, component: "Text", text: "Picked", ...ext({ [A2UI_DISPLAY]: "pill-ok" }) });
        bodyKids.push(`opt-picked-${optIdx}`);
      }
      if (opt.explanation) {
        components.push({ id: `opt-exp-${optIdx}`, component: "Text", text: opt.explanation });
        bodyKids.push(`opt-exp-${optIdx}`);
      }
      if (opt.overview) {
        const openOverview = item.status === "open" && !answered && !readOnly;
        const ovBarKids = [`ov-lbl-${optIdx}`];
        components.push({ id: `ov-lbl-${optIdx}`, component: "Text", text: "Concept overview", variant: "caption" });
        const ovKids = [`ov-bar-${optIdx}`];
        if (opt.overview.format === "html" && hasValidFrames) {
          const key = `ov-${optIdx}`;
          const percentKey = `ovZoom${optIdx}`;
          dataModel[percentKey] = zoomState[key]?.label ?? "100%";
          const zRow = zoomControls(`ov${optIdx}`, key, percentKey, components);
          ovBarKids.push(zRow);
          zoomTargets.push({ key, wrapId: `ov-wrap-${optIdx}`, prefix: `ov${optIdx}`, percentKey, label: `${opt.label} concept overview`, fit: false, fitOverview: openOverview });
          const src = currentFrameUrl(frames, v.sessionId, item.itemId, opt.optionId);
          components.push(
            { id: `ov-frame-${optIdx}`, component: "WalkrFrame", label: shortLabel(`${opt.label} concept overview`), frame: src, ...(openOverview ? ext({ [A2UI_PICKR]: true, [A2UI_FIT_OVERVIEW]: true }) : {}) },
            { id: `ov-wrap-${optIdx}`, component: "Column", children: [`ov-frame-${optIdx}`], ...frameHeight(opt.overview) },
          );
          ovKids.push(`ov-wrap-${optIdx}`);
        } else if (opt.overview.format !== "html") {
          components.push({ id: `ov-stage-${optIdx}`, component: "Column", children: [] });
          ovKids.push(`ov-stage-${optIdx}`);
        }
        if (openOverview) {
          components.push({ id: `ov-pickr-${optIdx}`, component: "Column", children: [] });
          ovKids.push(`ov-pickr-${optIdx}`);
        }
        components.push(
          { id: `ov-bar-${optIdx}`, component: "Row", justify: "spaceBetween", align: "center", children: ovBarKids },
          { id: `ov-box-${optIdx}`, component: "Column", children: ovKids },
        );
        bodyKids.push(`ov-box-${optIdx}`);
      }
      if (!answered && !readOnly && opt.expandable && !opt.expanded) {
        const isPending = pendingFor(v, item.itemId, opt.optionId);
        const checkKey = `canExpandOpt${optIdx}`;
        dataModel[checkKey] = !locked && !isPending;
        components.push(...checkButton(
          `expand-opt-${optIdx}`,
          isPending ? "Expanding..." : "Expand this option",
          "default",
          "expand",
          checkKey,
          { optionIds: [opt.optionId] },
        ));
        bodyKids.push(`expand-opt-${optIdx}`);
      }

      const detailEntry = { value: opt.optionId };
      if (opt.summary) detailEntry.description = opt.summary;
      if (isRec) detailEntry.recommended = true;
      if (bodyKids.length) {
        components.push({ id: `opt-body-${optIdx}`, component: "Column", children: bodyKids });
        detailEntry.content = `opt-body-${optIdx}`;
      }
      options.push({ label: `Option ${optIdx + 1} · ${opt.label}`, value: opt.optionId });
      if (Object.keys(detailEntry).length > 1) optionDetails.push(detailEntry);
    }

    // Custom / another direction choice
    options.push({ label: "Custom / another direction", value: CUSTOM_PICK });
    optionDetails.push({
      value: CUSTOM_PICK,
      description: "Describe what you want in the message box below.",
    });

    components.push({
      id: "pick",
      component: "ChoicePicker",
      label: shortLabel(`Choices for ${item.title}`, "Choices"),
      variant: "mutuallyExclusive",
      options,
      value: pathRef("pick"),
      ...ext({
        [A2UI_HIDE_LABEL]: true,
        [A2UI_OPTION_DETAILS]: optionDetails,
        [A2UI_READ_ONLY]: pathRef("pickLocked"),
      }),
    });
    ids.push("pick");

    if (!answered && !readOnly && unexpanded.length > 0) {
      const itemPending = pendingFor(v, item.itemId);
      dataModel.canExpandAll = !locked && !itemPending;
      const countLabel = unexpanded.length === 1
        ? `Expand ${unexpanded[0].label}`
        : `Expand options ${unexpanded.map((opt) => item.options.indexOf(opt) + 1).join(" & ")}`;
      components.push(
        ...checkButton(
          "expand-all",
          itemPending ? "Worker is expanding options..." : countLabel,
          "default",
          "expand",
          "canExpandAll",
          { optionIds: unexpanded.map((opt) => opt.optionId) },
        ),
        {
          id: "expand-hint",
          component: "Text",
          variant: "caption",
          text: itemPending
            ? "Generating detailed explanations and HTML concept overviews live. Your draft comments stay intact."
            : "Ask the runner worker for full explanations and small HTML concept overviews on the remaining options.",
        },
        { id: "expand-bar", component: "Row", align: "center", children: ["expand-all", "expand-hint"] },
      );
      ids.push("expand-bar");
    }
  }

  if (answered) {
    const decTone = item.response.decision === "another-round" ? "pill-warn" : "pill-ok";
    const ownerHeadKids = ["curr-decision"];
    components.push({
      id: "curr-decision",
      component: "Text",
      text: DECISION_LABELS[item.response.decision] || item.response.decision,
      ...ext({ [A2UI_DISPLAY]: decTone }),
    });
    if (item.kind !== "component" && (item.response.pick || item.response.comment)) {
      const pickedLabel = item.response.pick
        ? item.options?.find((opt) => opt.optionId === item.response.pick)?.label ?? item.response.pick
        : "Custom";
      components.push({ id: "curr-pick", component: "Text", text: pickedLabel, variant: "h4" });
      ownerHeadKids.push("curr-pick");
    }
    components.push(
      { id: "curr-otime", component: "Text", text: localTime(item.response.submittedAt), variant: "caption" },
      { id: "curr-ohead", component: "Row", align: "center", children: [...ownerHeadKids, "curr-otime"] },
    );
    const ownerKids = ["curr-ohead"];
    if (item.response.comment) {
      components.push({ id: "curr-comment", component: "Text", text: item.response.comment });
      ownerKids.push("curr-comment");
    }
    if (item.kind !== "component") appendSavedMarks(components, chunks, ownerKids, item.response.pickr, index, "curr");
    components.push({ id: "curr-owner", component: "Column", children: ownerKids, ...ext({ [A2UI_CHAT_ROLE]: "owner" }) });
    ids.push("curr-owner");
    return { ids, zoomRow, composer: false };
  }
  if (readOnly) return { ids, zoomRow, composer: false };

  dataModel.comment = activeDraft.comment ?? "";
  dataModel.locked = locked;
  dataModel.hint = validation.hint;
  dataModel.canPrimary = !locked && validation.canPrimary;
  dataModel.canRevise = !locked && validation.canRevise;

  const composerKids = ["comment"];
  components.push({
    id: "comment",
    component: "TextField",
    label: "Feedback comment",
    variant: "longText",
    value: pathRef("comment"),
    placeholder: item.kind === "component"
      ? "Optional for Accept; Another round needs a comment or a Pickr mark."
      : "Optional comment, or required when choosing Custom / another direction.",
    ...ext({
      [A2UI_HIDE_LABEL]: true,
      [A2UI_MAX_LENGTH]: TEXT_MAX,
      [A2UI_READ_ONLY]: pathRef("locked"),
    }),
  });

  // An append can make a single item part of a batch. Show the checkbox in refreshItemState without a remount.
  if (item.kind === "component") {
    dataModel.includeBatch = Boolean(activeDraft.includeBatch);
    components.push({
      id: "include",
      component: "CheckBox",
      label: "Include in Submit all ready",
      value: pathRef("includeBatch"),
      ...ext({ [A2UI_READ_ONLY]: pathRef("locked") }),
    });
    composerKids.push("include");
  }

  // Action buttons: the secondary ("Another round") left of the primary ("Accept" / "Submit") at the far right.
  const specs = ACTION_BUTTONS[item.actions] || ACTION_BUTTONS["submit-revise"];
  const ordered = [...specs].sort((a, b) => Number(a.primary) - Number(b.primary));
  const actionBtnIds = [];
  for (const spec of ordered) {
    const btnId = `act-${spec.decision}`;
    components.push(...checkButton(
      btnId,
      spec.label,
      spec.primary ? "primary" : "default",
      "respond",
      spec.decision === "another-round" ? "canRevise" : "canPrimary",
      { decision: spec.decision },
    ));
    actionBtnIds.push(btnId);
  }
  components.push(
    { id: "hint", component: "Text", text: pathRef("hint"), variant: "caption" },
    { id: "actions", component: "Row", align: "center", children: actionBtnIds },
    { id: "action-bar", component: "Row", justify: "spaceBetween", align: "center", children: ["hint", "actions"] },
    { id: "composer", component: "Column", children: [...composerKids, "action-bar"], ...ext({ [A2UI_COMPOSER]: true }) },
  );
  return { ids, zoomRow, composer: true };
}

/** Build with the earlier rounds inline; when that is too large, build again with one overflow surface for each round. */
function withOverflow(item, build) {
  const inline = build(true);
  if (
    Array.isArray(item.rounds) &&
    item.rounds.length > 0 &&
    (inline.componentCount > INLINE_COMPONENTS_LIMIT || byteSize(inline.messages) > INLINE_BYTES_LIMIT)
  ) {
    return build(false);
  }
  return inline;
}

function foldedMessages(v, item, o) {
  const components = [];
  const dataModel = { draftState: draftStateOf(item, o.draft) };
  const kids = [headPills(components, dataModel, v, item, o)];
  const trail = trailRow(components, v, item);
  if (trail) kids.push(trail);
  kids.push(titleButton(components, item, "h3", false));
  if (o.tile === "agent") {
    const comment = String(item.response?.comment ?? "").trim();
    const marks = Array.isArray(item.response?.pickr) ? item.response.pickr.length : 0;
    const asked = comment ? clip(comment.replace(/\s+/g, " "), WINNER_MAX) : marks ? `${marks} Pickr mark${marks === 1 ? "" : "s"}` : "No comment";
    components.push(
      { id: "asked-lead", component: "Text", text: "You asked", variant: "caption" },
      { id: "asked-text", component: "Text", text: asked },
      { id: "asked", component: "Row", children: ["asked-lead", "asked-text"] },
    );
    kids.push("asked");
  } else {
    kids.push(winnerRow(components, dataModel, item, o.draft));
  }
  components.push({ id: "root", component: "Column", children: kids });
  return { messages: surfaceMsg(o.surfaceId, components, dataModel), chunks: [], pastSurfaces: [], zoomTargets: [] };
}

/**
 * An unfolded tile. The head holds the whole summary one time, in two lines at most; the toggle `Full summary` under it
 * opens the text in a scroll box of limited height, so the head never pushes the preview and the buttons out of the
 * tile. The view hides the toggle when the two lines show the whole text (syncSummary).
 * The optional parts are the toggle and the earlier rounds. When the surface with them is larger than the A2UI byte
 * limit, the build leaves them out: the head then shows the summary in its scroll box, and the title, the comment
 * field and the buttons stay, so that the owner can always answer.
 */
function openMessages(v, item, index, o) {
  const full = openBuild(v, item, index, o, false);
  return byteSize(full.messages) > A2UI_LIMITS.bytes ? openBuild(v, item, index, o, true) : full;
}

function openBuild(v, item, index, o, lean) {
  return withOverflow(item, (inline) => {
    const components = [];
    const chunks = [];
    const pastSurfaces = [];
    const zoomTargets = [];
    const dataModel = { draftState: draftStateOf(item, o.draft) };
    const body = bodyParts(v, item, index, o, { inline, components, chunks, pastSurfaces, zoomTargets, dataModel, lean });
    const headKids = [headPills(components, dataModel, v, item, o)];
    const trail = trailRow(components, v, item);
    if (trail) headKids.push(trail);
    titleButton(components, item, "h2", true);
    components.push({ id: "title-row", component: "Row", align: "center", children: ["title", ...(body.zoomRow ? [body.zoomRow] : [])] });
    headKids.push("title-row");
    if (item.summary && lean) {
      components.push({ id: "summary-box", component: "Text", text: item.summary, variant: "caption" });
      headKids.push("summary-box");
    } else if (item.summary) {
      components.push(
        { id: "summary", component: "Text", text: item.summary, variant: "caption" },
        {
          id: "summary-toggle",
          component: "Button",
          child: "summary-toggle-text",
          variant: "borderless",
          action: { event: { name: "toggleSummary", context: { itemId: item.itemId } } },
          ...ext({ [A2UI_EXPANDED]: false }),
        },
        { id: "summary-toggle-text", component: "Text", text: SUMMARY_MORE, variant: "caption" },
      );
      headKids.push("summary", "summary-toggle");
    } else {
      headKids.push(winnerRow(components, dataModel, item, o.draft));
    }
    components.push(
      { id: "head", component: "Column", children: headKids },
      { id: "body", component: "Column", children: body.ids },
      { id: "root", component: "Column", children: ["head", "body", ...(body.composer ? ["composer"] : [])] },
    );
    return { messages: surfaceMsg(o.surfaceId, components, dataModel), chunks, pastSurfaces, zoomTargets, componentCount: components.length };
  });
}

function doneMessages(v, item, index, o) {
  const preset = item.status === "settled" || item.status === "skipped";
  return withOverflow(item, (inline) => {
    const components = [];
    const chunks = [];
    const pastSurfaces = [];
    const zoomTargets = [];
    const dataModel = {};
    const stateText = item.status === "skipped"
      ? "Set aside"
      : item.status === "settled" ? "✓ Settled" : DONE_PILLS[item.response?.decision] ?? "✓ Done";
    const picked = item.response?.pick ? item.options?.find((opt) => opt.optionId === item.response.pick)?.label ?? item.response.pick : null;
    const comment = String(item.response?.comment ?? "").trim().replace(/\s+/g, " ");
    const answer = item.status === "settled"
      ? item.settledAnswer
      : item.status === "skipped" ? (item.summary || "No answer") : picked || comment || "No comment";
    components.push(
      { id: "state", component: "Text", text: stateText, ...ext({ [A2UI_DISPLAY]: item.status === "skipped" ? "pill" : "pill-ok" }) },
      { id: "answer", component: "Text", text: clip(String(answer), 300) },
      { id: "time", component: "Text", variant: "caption", text: preset ? "before the session" : clockTime(item.response?.submittedAt) },
    );
    titleButton(components, item, "h3", o.expanded);
    components.push({ id: "row", component: "Row", align: "center", children: ["state", "title", "answer", "time"] });
    const rootKids = ["row"];
    if (o.expanded) {
      const threadKids = [];
      const trail = trailRow(components, v, item);
      if (trail) threadKids.push(trail);
      if (preset) {
        if (item.summary) {
          components.push({ id: "summary", component: "Text", text: item.summary });
          threadKids.push("summary");
        }
        if (item.status === "settled") {
          components.push({ id: "settled-answer", component: "Text", text: item.settledAnswer });
          threadKids.push("settled-answer");
        }
        // A preset component keeps its preview: the same read-only path and Fit as an answered Done row.
        if (item.kind === "component" && item.preview) {
          const body = bodyParts(v, item, index, o, { inline, components, chunks, pastSurfaces, zoomTargets, dataModel, readOnly: true });
          if (body.zoomRow) threadKids.push(body.zoomRow);
          threadKids.push(...body.ids);
        }
        if (!threadKids.length) {
          components.push({ id: "no-detail", component: "Text", text: "The agent set this item aside before the session.", variant: "caption" });
          threadKids.push("no-detail");
        }
      } else {
        const body = bodyParts(v, item, index, o, { inline, components, chunks, pastSurfaces, zoomTargets, dataModel, readOnly: true });
        if (body.zoomRow) threadKids.push(body.zoomRow);
        threadKids.push(...body.ids);
      }
      components.push({ id: "thread", component: "Column", children: threadKids });
      rootKids.push("thread");
    }
    components.push({ id: "root", component: "Column", children: rootKids });
    return { messages: surfaceMsg(o.surfaceId, components, dataModel), chunks, pastSurfaces, zoomTargets, componentCount: components.length };
  });
}

/**
 * Build the A2UI messages (and optional overflow/chunk sub-surfaces) for one Feedback item. `tile` (active, waiting,
 * open, agent, done) and `expanded` choose the variant: a folded tile, an unfolded tile, or a Done row.
 */
export function itemMessages(v, item, index, opts = {}) {
  const cls = tileClassOf(item);
  const tile = opts.tile ?? (cls === "open" ? "open" : cls);
  const expanded = opts.expanded ?? (tile === "active" || tile === "open");
  const o = {
    ...opts,
    tile,
    expanded,
    frames: opts.frames ?? "",
    hasValidFrames: FEEDBACK_FRAME_BASE.test(opts.frames ?? ""),
    surfaceId: `fb-item-${index}`,
    position: opts.position ?? index + 1,
    total: opts.total ?? v.items.length,
    fresh: Boolean(opts.fresh),
  };
  if (tile === "done") return doneMessages(v, item, index, o);
  if (!expanded) return foldedMessages(v, item, o);
  return openMessages(v, item, index, o);
}


/** Build the sticky batch dock surface (`fb-batch`) in the same rounded composer form. */
export function batchMessages({ note = "", countText = "", locked = false, canSubmit = false } = {}) {
  const components = [
    {
      id: "batch-note",
      component: "TextField",
      label: "Overall session note (optional)",
      variant: "longText",
      value: pathRef("note"),
      placeholder: "Optional summary note sent with your batch submit.",
      ...ext({
        [A2UI_HIDE_LABEL]: true,
        [A2UI_MAX_LENGTH]: TEXT_MAX,
        [A2UI_READ_ONLY]: pathRef("locked"),
      }),
    },
    { id: "batch-count", component: "Text", text: pathRef("countText"), variant: "caption" },
    ...checkButton("batch-clear", "Clear drafts", "default", "clear", "canClear"),
    ...checkButton("batch-submit", "Submit all ready", "primary", "batchSubmit", "canSubmit"),
    { id: "batch-actions", component: "Row", align: "center", children: ["batch-clear", "batch-submit"] },
    { id: "batch-bar", component: "Row", justify: "spaceBetween", align: "center", children: ["batch-count", "batch-actions"] },
    { id: "root", component: "Column", children: ["batch-note", "batch-bar"], ...ext({ [A2UI_COMPOSER]: true }) },
  ];
  return surfaceMsg("fb-batch", components, {
    note,
    countText,
    locked,
    canClear: !locked,
    canSubmit: !locked && canSubmit,
  });
}

/** Build the outcome surface (`fb-outcome`). */
export function outcomeMessages(summary) {
  const chunks = [];
  const components = [
    { id: "outcome-head", component: "Text", text: "Outcome of the agent", variant: "h3" },
  ];
  let bodyId;
  if (summary.length <= CHUNK_CHARS) {
    components.push({ id: "outcome-text", component: "Text", text: summary });
    bodyId = "outcome-text";
  } else {
    components.push({ id: "outcome-chunks", component: "Column", children: [] });
    bodyId = "outcome-chunks";
    chunks.push({ slotId: "outcome-chunks", surfaces: textChunkSurfaces("fb-out", summary, null) });
  }
  components.push({ id: "root", component: "Column", children: ["outcome-head", bodyId] });
  return { messages: surfaceMsg("fb-outcome", components), chunks };
}

/** Build the receipt status surface (`fb-receipt`). */
export function receiptMessages(text) {
  return surfaceMsg("fb-receipt", [
    { id: "root", component: "Text", text: pathRef("text"), ...ext({ [A2UI_DISPLAY]: "status" }) },
  ], { text });
}

/** Pure helper that returns every A2UI message list built for a Feedback session view (used for inspection and probes). */
export function feedbackSurfaceMessages(view, { drafts = {}, batchNote = "", locked = false, frames = "", activeId = null } = {}) {
  const openItems = view.items.filter((item) => item.status === "open" && !item.response);
  const order = tileOrder(view, activeId);
  const positions = positionsOf(view);
  const surfaces = [];
  surfaces.push(layoutMessages(view, order));
  for (const [idx, item] of view.items.entries()) {
    const built = itemMessages(view, item, idx, {
      draft: drafts[item.itemId] ?? EMPTY_DRAFT,
      locked,
      frames,
      ...tileStateOf(item, order),
      position: positions.get(item.itemId),
      total: view.items.length,
    });
    surfaces.push(built.messages);
    for (const past of built.pastSurfaces) {
      surfaces.push(past.messages);
      for (const ch of past.chunks) surfaces.push(...ch.surfaces);
    }
    for (const ch of built.chunks) surfaces.push(...ch.surfaces);
  }
  if (openItems.length > 1) {
    let readyCount = 0;
    for (const item of openItems) {
      if (batchIncluded(item, drafts[item.itemId] ?? EMPTY_DRAFT)) readyCount += 1;
    }
    surfaces.push(batchMessages({
      note: batchNote,
      countText: `${readyCount} of ${openItems.length} open items ready`,
      locked,
      canSubmit: readyCount > 0,
    }));
  }
  if (view.outcome) {
    const built = outcomeMessages(view.outcome.summary);
    surfaces.push(built.messages);
    for (const ch of built.chunks) surfaces.push(...ch.surfaces);
  }
  const receiptInfo = receiptStateOf(view);
  if (receiptInfo) surfaces.push(receiptMessages(receiptInfo.text));
  return surfaces;
}

function receiptStateOf(v) {
  if (!v.lastResponseRevision || v.answeredCount === 0) return null;
  const received = v.receivedRevision >= v.lastResponseRevision && Boolean(v.receivedAt);
  const text = (!received && v.outcome)
    ? ""
    : received
      ? `The agent received your response at ${localTime(v.receivedAt)}.`
      : "Waiting for the agent to read your response.";
  if (!text) return null;
  return { text, state: received ? "received" : "waiting" };
}

function mount(doc, parent, messages, events = {}) {
  const { surfaceId, dataModel } = messages[0].createSurface;
  const last = { ...(dataModel ?? {}) };
  const host = createA2uiHost(doc, {
    ...events,
    onChange(change) {
      last[change.path.slice(1)] = change.value;
      events?.onChange?.(change);
    },
  });
  parent.append(host.element);
  const applied = host.apply(messages);
  return {
    surfaceId,
    ok: applied.ok,
    node: host.element,
    close() {
      host.close();
      host.element.remove();
    },
    set(values) {
      const updates = Object.entries(values).filter(([key, value]) => {
        const prev = last[key];
        if (Array.isArray(prev) && Array.isArray(value)) {
          return prev.length !== value.length || prev.some((v, i) => v !== value[i]);
        }
        return prev !== value;
      });
      if (!updates.length) return;
      for (let i = 0; i < updates.length; i += A2UI_LIMITS.messages) {
        const batch = updates.slice(i, i + A2UI_LIMITS.messages);
        host.apply(batch.map(([key, value]) => ({ version: A2UI_VERSION, updateDataModel: { surfaceId, path: `/${key}`, value } })));
      }
      Object.assign(last, values);
    },
  };
}

/** Capture focus and text caret inside a subtree so a surface redraw restores them. */
function focusOf(doc, root) {
  const active = doc.activeElement;
  if (!active || !root || !root.contains(active)) return null;
  const comp = active.closest("[data-a2ui-id]");
  if (!comp) return null;
  const isText = active.tagName === "TEXTAREA" || (active.tagName === "INPUT" && active.type === "text");
  return {
    id: comp.dataset.a2uiId,
    tag: active.tagName,
    value: active.type === "radio" ? active.value : null,
    caret: isText ? [active.selectionStart, active.selectionEnd, active.selectionDirection, active.scrollTop] : null,
  };
}

function refocus(root, spot) {
  if (!spot || !root) return;
  const comp = part(root, spot.id);
  if (!comp) return;
  const target = [comp, ...comp.querySelectorAll("input, textarea, button, summary")]
    .find((node) => node.tagName === spot.tag && (spot.value === null || node.value === spot.value));
  if (!target || target.disabled) return;
  target.focus({ preventScroll: true });
  if (spot.caret) {
    const [start, end, direction, top] = spot.caret;
    try { target.setSelectionRange(start, end, direction); } catch {}
    target.scrollTop = top;
  }
}

const pct = (level) => `${Math.round(level * 100)}%`;
const zoomLevelOf = (z) => (z.mode === FIT ? z.level : z.mode);

/**
 * The `Fit` level of one same-origin preview frame: the largest level up to 100% at which the content width of the frame
 * document fits the width of its box, at least 25%. A classic scrollbar of the frame takes width too, so a second pass
 * adds its gutter. A frame that the page cannot read gives 1.
 */
function fitLevelOf(wrap, frame) {
  const read = () => {
    try {
      const root = frame?.contentDocument?.documentElement;
      if (!root) return null;
      const inner = frame.contentWindow?.innerWidth ?? root.clientWidth;
      return { need: root.scrollWidth, client: root.clientWidth, gutter: Math.max(0, inner - root.clientWidth) };
    } catch { return null; }
  };
  const floor = (value) => Math.max(ZOOM_LEVELS[0], Math.min(1, Math.floor(value * 100) / 100));
  wrap.style.setProperty("--zoom", "1");
  const room = wrap.clientWidth;
  const first = read();
  if (!first || !room || !first.need) return 1;
  let level = first.need > room ? floor(room / first.need) : 1;
  wrap.style.setProperty("--zoom", String(level));
  const after = read();
  if (after && after.gutter > 0 && after.need > after.client) level = floor(room / (first.need + after.gutter));
  return level;
}

/**
 * The outer box height (CSS px) that one same-origin frame (an option overview, or a component preview that fits its
 * content) needs to show its whole document at `zoom` with no inner vertical scroll. Collapses only the iframe element
 * temporarily (leaving its wrapper unchanged so page scroll and ResizeObserver do not jump), then expands to remove any
 * classic vertical scrollbar and checks whether text unwrapped. Returns null when the frame is not loaded yet or cannot
 * be read (opaque origin, older server, load error).
 */
function fittedHeightOf(win, wrap, frame, zoom) {
  if (!wrap || !frame || !wrap.clientWidth || !(zoom > 0)) return null;
  let doc, root;
  try {
    doc = frame.contentDocument;
    root = doc?.documentElement;
    if (!root || !doc.body || doc.readyState !== "complete") return null;
    const src = frame.getAttribute("src") || "";
    if (!src) return null;
    const loaded = new URL(doc.URL);
    const expected = new URL(src, win.location.href);
    if (loaded.origin !== expected.origin || loaded.pathname !== expected.pathname || loaded.search !== expected.search) return null;
  } catch { return null; }
  const prev = frame.style.height;
  try {
    frame.style.height = "1px";
    const first = root.scrollHeight;
    if (!first) return null;
    frame.style.height = `${first}px`;
    const rootRect = root.getBoundingClientRect();
    const bodyRect = doc.body.getBoundingClientRect();
    const bodyStyle = frame.contentWindow?.getComputedStyle?.(doc.body);
    const marginBottom = Number.parseFloat(bodyStyle?.marginBottom) || 0;
    const natural = Math.ceil(Math.max(rootRect.height, bodyRect.bottom - rootRect.top + marginBottom));
    let need = first;
    if (natural > 0 && natural < first) {
      frame.style.height = `${natural}px`;
      const check = root.scrollHeight;
      need = check <= natural ? natural : check;
    } else {
      const check = Math.max(natural, root.scrollHeight);
      if (check > need) need = check;
    }
    frame.style.height = `${need}px`;
    const hGutter = Math.max(0, (frame.contentWindow?.innerHeight ?? root.clientHeight) - root.clientHeight);
    if (hGutter > 0) need += hGutter;
    let out = Math.ceil(need * zoom);
    if (Math.floor(out / zoom) < need) out += 1;
    // The frame fills the content box of a border-box wrapper: add its border and padding (the preview wrapper has a border).
    const box = win.getComputedStyle?.(wrap);
    if (box?.boxSizing === "border-box") {
      for (const side of ["borderTopWidth", "borderBottomWidth", "paddingTop", "paddingBottom"]) out += Number.parseFloat(box[side]) || 0;
    }
    return Math.ceil(out);
  } catch {
    return null;
  } finally {
    frame.style.height = prev;
  }
}

/**
 * Mount and manage the Feedback workspace inside `#feedbackWork` using A2UI surfaces only.
 * Calls `actions.expand` and `actions.respond` — never writes directly to HTTP without going through
 * the page controller so pending/retry recovery and busy locking stay unified.
 * The board shows one tile for each item: the active unit (the first open item, unfolded), the other open items and the
 * items with the agent (folded), and the Done stack of answered and settled items. The active ID, the unfolded tiles, the
 * zoom, the body scroll and the open folds of each tile live in memory for the page load.
 */
export function createFeedbackView(win, container, actions) {
  const doc = win.document;
  const storage = () => { try { return win.localStorage; } catch { return null; } };
  const draftKey = (sessionId) => `walkr-feedback:draft:${sessionId}`;

  let currentSession = "";
  let layoutKey = "";
  let view = null;
  let drafts = Object.create(null); // itemId -> { pick, comment, includeBatch }
  let batchNote = "";
  let currentLocked = false;
  let currentFrames = "";
  let closed = false;

  let layoutHost = null;
  let itemHosts = []; // index -> { itemId, key, host, subHosts, zoom, targets, keptKey, tile, expanded, cleanup }
  let batchHost = null;
  let outcomeHost = null;
  let outcomeSubHosts = [];
  let outcomeKey = "";
  let receiptHost = null;

  // Tile state of this page load (memory only).
  let order = { active: null, wall: [], done: [] };
  let lastRender = null;
  const folded = new Set(); // open items that the owner folded, at any position, until an unfold or a new round
  let beside = null; // the top tile of the second column (besideActive)
  const unfolded = new Set(); // waiting or agent items that the owner unfolded
  const doneOpen = new Set(); // Done rows that the owner opened
  const summaryOpen = new Set(); // unfolded tiles whose head summary the owner opened
  const fresh = new Set(); // items whose round came back in this page load
  let classes = new Map(); // itemId -> class at the last render
  let roundsSeen = new Map(); // itemId -> number of earlier rounds at the last render
  const kept = new Map(); // `${itemId}#${round}` -> { zoom, scrollTop, folds } over a new mount
  const pendingScroll = []; // [entry, scrollTop]: restored after the render sets the slot state and the layout
  const fitters = new WeakMap();
  const Observer = win.ResizeObserver;
  let spanFrame = 0;
  const spanWatch = Observer ? new Observer(() => scheduleSpans()) : null;
  const fitWatch = Observer ? new Observer((entries) => { for (const entry of entries) fitters.get(entry.target)?.(); }) : null;
  const reducedMotion = () => { try { return Boolean(win.matchMedia?.("(prefers-reduced-motion: reduce)").matches); } catch { return false; } };

  // The live region says where an item went after a move. It is visually hidden (feedback.css).
  const live = doc.createElement("div");
  live.className = "fb-live";
  live.setAttribute("role", "status");
  live.setAttribute("aria-live", "polite");
  container.append(live);

  // The recovery target of a local action. The lock of an answer or an expand disables the focused button, so the focus
  // falls to the page body before the answer moves the tile. The render that ends the lock uses this item, then clears it.
  // It is set only when the send started, and it goes when the owner moves the focus or presses the pointer outside the
  // item before the action ends.
  let recoverItem = null;
  const leaveItem = (event) => {
    if (recoverItem && event.target?.closest?.(".a2ui-host[data-item]")?.dataset.item !== recoverItem) recoverItem = null;
  };
  doc.addEventListener("focusin", leaveItem, true);
  doc.addEventListener("pointerdown", leaveItem, true);
  // A late font load or a theme change can change the line count of a head summary with no box resize: measure again.
  const fonts = doc.fonts;
  const remeasure = () => scheduleSpans();
  fonts?.addEventListener?.("loadingdone", remeasure);
  const styleWatch = typeof win.MutationObserver === "function" ? new win.MutationObserver(remeasure) : null;
  styleWatch?.observe(doc.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
  if (doc.head) styleWatch?.observe(doc.head, { childList: true, subtree: true, characterData: true });

  function loadDrafts(sessionId) {
    drafts = Object.create(null);
    batchNote = "";
    try {
      const raw = storage()?.getItem(draftKey(sessionId));
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        if (parsed.items && typeof parsed.items === "object") {
          for (const [k, v] of Object.entries(parsed.items)) {
            if (v && typeof v === "object") {
              drafts[k] = {
                pick: typeof v.pick === "string" ? v.pick : null,
                comment: typeof v.comment === "string" ? v.comment : "",
                includeBatch: v.includeBatch === true,
                pickr: sanitizeDraftPickr(v.pickr),
                ...(Number.isInteger(v.round) ? { round: v.round } : {}),
              };
            }
          }
        }
        if (typeof parsed.note === "string") batchNote = parsed.note;
      }
    } catch {}
  }

  function saveDrafts() {
    if (!currentSession) return true;
    const store = storage();
    const hasAny = Boolean(batchNote.trim()) || Object.values(drafts).some((d) =>
      d.pick || d.includeBatch || (d.comment ?? "").trim() || (Array.isArray(d.pickr) && d.pickr.length > 0),
    );
    if (!store) {
      if (hasAny) { actions.draftStorage?.(false); return false; }
      return true;
    }
    try {
      if (!hasAny) store.removeItem(draftKey(currentSession));
      else store.setItem(draftKey(currentSession), JSON.stringify({ items: drafts, note: batchNote }));
      actions.draftStorage?.(true);
      return true;
    } catch {
      actions.draftStorage?.(false);
      return false;
    }
  }

  function clearSubmittedDrafts(nextView) {
    let changed = false;
    for (const item of nextView.items) {
      const d = drafts[item.itemId];
      if (!d) continue;
      if (item.response || (d.round !== undefined && d.round !== itemRound(item))) {
        delete drafts[item.itemId];
        changed = true;
      }
    }
    if (changed) saveDrafts();
  }

  function getDraft(itemId) {
    if (!drafts[itemId]) drafts[itemId] = { pick: null, comment: "", includeBatch: false, pickr: [] };
    return drafts[itemId];
  }

  const entryOf = (itemId) => itemHosts.find((entry) => entry?.itemId === itemId) ?? null;
  const boardNode = () => (layoutHost ? part(layoutHost.node, "board") : null);
  const editingItemId = () => actions.pickrEditing?.()?.split("/")[0];
  const keptKeyOf = (item) => `${item.itemId}#${itemRound(item)}`;
  const scrollerOf = (entry) => part(entry.host.node, "body") ?? part(entry.host.node, "thread");

  // Keep the zoom, the body scroll, the open folds and any owner-dragged overview heights of an unfolded tile, so a new mount puts them back.
  function captureEntry(entry) {
    if (!entry?.host || !entry.expanded) return;
    const folds = [...entry.host.node.querySelectorAll("details[data-a2ui-id]")].filter((el) => el.open).map((el) => el.dataset.a2uiId);
    const overviewDragged = new Map();
    for (const [id, watch] of entry.overviewWraps) {
      const current = part(entry.host.node, id)?.style.height ?? "";
      if (watch.dragged || current !== watch.appliedHeight) overviewDragged.set(id, current);
    }
    const fitWrap = entry.targets.some((target) => target.fitContent) ? part(entry.host.node, "preview-wrap") : null;
    kept.set(entry.keptKey, {
      zoom: new Map([...entry.zoom].map(([key, z]) => [key, { mode: z.mode, label: pct(zoomLevelOf(z)) }])),
      scrollTop: scrollerOf(entry)?.scrollTop ?? 0,
      folds: new Set(folds),
      overviewDragged,
      // The fitted height of a preview that fits its content: a new mount starts at it, so the board does not jump.
      previewHeight: fitWrap?.style.height ?? "",
    });
  }

  function releaseItemHost(idx) {
    const entry = itemHosts[idx];
    if (!entry) return;
    captureEntry(entry);
    for (const undo of entry.cleanup.splice(0)) undo();
    for (const sub of entry.subHosts) sub.close();
    entry.host.close();
    itemHosts[idx] = undefined;
  }

  function releaseItemHosts() {
    if (itemHosts.some(Boolean)) actions.pickrClear?.();
    for (const idx of itemHosts.keys()) releaseItemHost(idx);
    itemHosts.length = 0;
  }

  function releaseOutcome() {
    for (const sub of outcomeSubHosts.splice(0)) sub.close();
    outcomeHost?.close();
    outcomeHost = null;
    outcomeKey = "";
  }

  function releaseAll() {
    if (!layoutHost) return;
    releaseItemHosts();
    batchHost?.close();
    batchHost = null;
    releaseOutcome();
    receiptHost?.close();
    receiptHost = null;
    layoutHost?.close();
    layoutHost = null;
    layoutKey = "";
    spanWatch?.disconnect();
    container.replaceChildren(live);
  }

  function resetTiles() {
    order = { active: null, wall: [], done: [] };
    folded.clear();
    beside = null;
    unfolded.clear();
    doneOpen.clear();
    fresh.clear();
    classes = new Map();
    roundsSeen = new Map();
    kept.clear();
    summaryOpen.clear();
    recoverItem = null;
    live.textContent = "";
  }

  function clear() {
    releaseAll();
    resetTiles();
    currentSession = "";
    view = null;
    lastRender = null;
    drafts = Object.create(null);
    batchNote = "";
  }

  function applyZoom(entry, target) {
    const z = entry.zoom.get(target.key);
    if (!z) return;
    const node = entry.host.node;
    const wrap = part(node, target.wrapId);
    if (z.mode === FIT) {
      z.level = wrap ? fitLevelOf(wrap, wrap.querySelector("iframe")) : 1;
      if (wrap) {
        wrap.style.setProperty("--zoom", String(z.level));
        wrap.dataset.zoom = FIT;
      }
    } else {
      z.level = z.mode;
      if (wrap) {
        wrap.style.removeProperty("--zoom");
        wrap.dataset.zoom = pct(z.level);
      }
    }
    const level = z.level;
    entry.host.set({ [target.percentKey]: pct(level) });
    const zoomGroup = part(node, `${target.prefix}-zoom`);
    if (zoomGroup) {
      zoomGroup.setAttribute("role", "group");
      zoomGroup.setAttribute("aria-label", `Zoom of the ${target.label}`);
    }
    const labels = [
      ["out", `Zoom out the ${target.label}`],
      ["reset", `Show the ${target.label} at 100%`],
      ["in", `Zoom in the ${target.label}`],
      ["fit", `Fit the ${target.label} to the width`],
      ["full", `Show the ${target.label} at the smallest zoom`],
    ];
    for (const [suffix, title] of labels) {
      const btn = part(node, `${target.prefix}-z-${suffix}`);
      if (!btn) continue;
      btn.title = title;
      btn.setAttribute("aria-label", title);
      if (suffix === "reset") btn.setAttribute("aria-pressed", String(z.mode !== FIT && level === 1));
      else if (suffix === "fit") btn.setAttribute("aria-pressed", String(z.mode === FIT));
      else if (suffix === "in") btn.disabled = level >= 1;
      else if (suffix === "out") btn.disabled = level <= ZOOM_LEVELS[0];
      else btn.disabled = z.mode !== FIT && level === ZOOM_LEVELS[0];
    }
  }

  // `−` and `+` step by value from the current level, also from a Fit level such as 71%.
  function stepZoom(entry, context) {
    const target = entry.targets.find((z) => z.key === context?.target);
    const z = target && entry.zoom.get(target.key);
    if (!z) return;
    const cur = zoomLevelOf(z);
    const step = context.step;
    if (step === "fit" && target.fit) z.mode = FIT;
    else if (step === "reset") z.mode = 1;
    else if (step === "full") z.mode = ZOOM_LEVELS[0];
    else if (step === "in") z.mode = ZOOM_LEVELS.find((level) => level > cur + 0.001) ?? 1;
    else if (step === "out") z.mode = [...ZOOM_LEVELS].reverse().find((level) => level < cur - 0.001) ?? ZOOM_LEVELS[0];
    else return;
    applyZoom(entry, target);
    if (target.fitContent) fitPreview(entry, target);
    if (target.fitOverview) fitOverview(entry, target);
    actions.pickrLayout?.();
  }

  /**
   * Give a preview that fits its content the height of its whole document at the current zoom. In Fit the level comes
   * first. The new height can take a classic scrollbar out of the frame and so change the Fit level: then one more pass.
   */
  function fitPreview(entry, target) {
    const z = entry.zoom.get(target.key);
    const wrap = part(entry.host.node, target.wrapId);
    const frame = wrap?.querySelector("iframe");
    if (closed || !z || !wrap || !frame) return;
    const before = z.level;
    const fitHeight = () => {
      const height = fittedHeightOf(win, wrap, frame, zoomLevelOf(z));
      if (height === null) return false;
      const next = `${Math.max(A2UI_FRAME_HEIGHT_RANGE[0], Math.min(PREVIEW_FIT_MAX, height))}px`;
      if (wrap.style.height === next) return false;
      wrap.style.height = next;
      return true;
    };
    if (z.mode === FIT) applyZoom(entry, target);
    const changed = fitHeight();
    if (changed && z.mode === FIT) {
      const level = z.level;
      applyZoom(entry, target);
      if (z.level !== level) fitHeight();
    }
    if (changed) scheduleSpans();
    if (changed || z.level !== before) actions.pickrLayout?.();
  }

  function fitOverview(entry, target) {
    if (closed || !entry?.host || !target?.fitOverview) return;
    const wrap = part(entry.host.node, target.wrapId);
    const frame = wrap?.querySelector("iframe");
    const z = entry.zoom.get(target.key);
    if (!wrap || !frame || !z) return;
    const watch = entry.overviewWraps.get(target.wrapId);
    if (watch?.dragged) return;
    if (watch && wrap.style.height !== watch.appliedHeight) {
      watch.dragged = true;
      return;
    }
    const height = fittedHeightOf(win, wrap, frame, zoomLevelOf(z));
    if (height === null) return;
    const [lowest, highest] = A2UI_FRAME_HEIGHT_RANGE;
    const next = `${Math.max(lowest, Math.min(highest, height))}px`;
    if (wrap.style.height !== next) {
      wrap.style.height = next;
      if (watch) watch.appliedHeight = wrap.style.height;
      scheduleSpans();
    } else if (watch) {
      watch.appliedHeight = wrap.style.height;
    }
  }

  function refreshItemState(entry, item, position) {
    const open = item.status === "open" && !item.response;
    const d = open ? getDraft(item.itemId) : EMPTY_DRAFT;
    const patch = {};
    const draftState = draftStateOf(item, d);
    const now = part(entry.host.node, "now");
    if (now) now.hidden = order.active !== item.itemId;
    if (entry.tile !== "done") {
      if (position !== undefined) patch.position = positionText(position, view.items.length);
      const line = winnerLine(item, d);
      Object.assign(patch, { draftState, wLead: line.lead, wLabel: line.label, wRest: line.rest });
    }
    const pill = part(entry.host.node, "draft-pill");
    if (pill) {
      pill.hidden = !draftState;
      pill.dataset.ready = String(draftState === "Ready");
    }
    if (!open) {
      if (item.response && item.kind !== "component" && entry.expanded) patch.pickLocked = true;
      if (Object.keys(patch).length) entry.host.set(patch);
      return;
    }
    if (entry.expanded) {
      const val = itemValidation(item, d);
      Object.assign(patch, {
        locked: currentLocked,
        hint: val.hint,
        canPrimary: !currentLocked && val.canPrimary,
        canRevise: !currentLocked && val.canRevise,
      });
      if (item.kind === "component") {
        const incNode = part(entry.host.node, "include");
        if (incNode && view) incNode.hidden = view.items.filter((it) => it.status === "open" && !it.response).length <= 1;
      } else {
        patch.pickLocked = currentLocked;
        const unexpanded = (item.options ?? []).filter((opt) => opt.expandable && !opt.expanded);
        if (unexpanded.length) patch.canExpandAll = !currentLocked && !pendingFor(view, item.itemId);
        for (const [optIdx, opt] of (item.options ?? []).entries()) {
          if (opt.expandable && !opt.expanded) {
            patch[`canExpandOpt${optIdx}`] = !currentLocked && !pendingFor(view, item.itemId, opt.optionId);
          }
        }
      }
    }
    entry.host.set(patch);
  }

  function refreshDock() {
    if (!layoutHost) return;
    const dock = part(layoutHost.node, "dock");
    const receipt = part(layoutHost.node, "receipt");
    const batch = part(layoutHost.node, "batch");
    if (dock) dock.hidden = Boolean(receipt?.hidden && batch?.hidden);
  }

  function refreshBatchState() {
    if (!view) return;
    const openItems = view.items.filter((item) => item.status === "open" && !item.response);
    const batchSlot = layoutHost && part(layoutHost.node, "batch");
    if (openItems.length <= 1) {
      if (batchHost) {
        batchHost.close();
        batchHost = null;
      }
      if (batchSlot) batchSlot.hidden = true;
      refreshDock();
      return;
    }
    if (batchSlot) batchSlot.hidden = false;
    let readyCount = 0;
    for (const item of openItems) {
      if (batchIncluded(item, getDraft(item.itemId))) readyCount += 1;
    }
    const model = {
      note: batchNote,
      countText: `${readyCount} of ${openItems.length} open items ready`,
      locked: currentLocked,
      canClear: !currentLocked,
      canSubmit: !currentLocked && readyCount > 0,
    };
    if (!batchHost && batchSlot) {
      batchHost = mount(doc, batchSlot, batchMessages(model), {
        onChange({ path, value }) {
          if (path === "/note") {
            batchNote = typeof value === "string" ? value : "";
            saveDrafts();
          }
        },
        onAction({ action }) {
          if (!view || currentLocked) return;
          if (action.name === "clear") {
            drafts = Object.create(null);
            batchNote = "";
            saveDrafts();
            for (const entry of itemHosts) {
              if (!entry) continue;
              const item = view.items.find((it) => it.itemId === entry.itemId);
              if (!item || item.status !== "open" || item.response) continue;
              if (entry.expanded) {
                const reset = { comment: "" };
                if (item.kind === "component") reset.includeBatch = false;
                else reset.pick = [];
                entry.host.set(reset);
              }
              refreshItemState(entry, item);
            }
            refreshBatchState();
            actions.pickrRefresh?.();
            return;
          }
          if (action.name === "batchSubmit") {
            const currentOpen = view.items.filter((item) => item.status === "open" && !item.response);
            const ready = [];
            for (const item of currentOpen) {
              const d = getDraft(item.itemId);
              if (batchIncluded(item, d)) ready.push(makeResponsePayload(item, d, primaryDecisionOf(item.actions)));
            }
            if (ready.length) actions.respond(view.sessionId, ready, batchNote.trim() || undefined);
          }
        },
      });
    } else if (batchHost) {
      batchHost.set(model);
    }
    refreshDock();
  }

  function refreshOutcomeState() {
    if (!view || !layoutHost) return;
    const slot = part(layoutHost.node, "outcome");
    if (!slot) return;
    const nextKey = view.outcome ? `${view.sessionId}/${view.outcome.at ?? ""}/${view.outcome.summary}` : "";
    if (!nextKey) {
      releaseOutcome();
      slot.hidden = true;
      return;
    }
    slot.hidden = false;
    if (nextKey === outcomeKey && outcomeHost) return;
    releaseOutcome();
    outcomeKey = nextKey;
    const built = outcomeMessages(view.outcome.summary);
    outcomeHost = mount(doc, slot, built.messages);
    for (const ch of built.chunks) {
      const target = part(outcomeHost.node, ch.slotId);
      if (target) for (const msg of ch.surfaces) outcomeSubHosts.push(mount(doc, target, msg));
    }
  }

  function refreshReceiptState() {
    if (!view || !layoutHost) return;
    const slot = part(layoutHost.node, "receipt");
    if (!slot) return;
    const info = receiptStateOf(view);
    if (!info) {
      receiptHost?.close();
      receiptHost = null;
      slot.hidden = true;
      refreshDock();
      return;
    }
    slot.hidden = false;
    if (!receiptHost) {
      receiptHost = mount(doc, slot, receiptMessages(info.text));
    } else {
      receiptHost.set({ text: info.text });
    }
    const statusNode = part(receiptHost.node, "root");
    if (statusNode) statusNode.dataset.receipt = info.state;
    refreshDock();
  }

  // An open tile can become active without replacing its document. Only the Now pill changes.
  const surfaceTile = (state) => state.tile === "open" ? "active" : state.tile;

  // Position and total change on append. They are data bindings, not changes to the tile's document.
  function itemSignature(v, item, frames, state, isFresh) {
    return JSON.stringify([
      v.sessionId,
      item,
      pendingFor(v, item.itemId),
      (item.options ?? []).map((opt) => pendingFor(v, item.itemId, opt.optionId)),
      frames,
      surfaceTile(state),
      state.expanded,
      isFresh,
    ]);
  }

  function renderPickrBlocks(parent, block, prefix, root, subHosts) {
    const runs = doc.createElement("div");
    runs.className = `fb-preview-blocks a2-reading format-${block.format}`;
    parent.append(runs);
    let blockIdx = 0;
    renderTextBlocks(doc, runs, block.content, (target, _block, slice) => {
      for (const messages of textChunkSurfaces(`${prefix}-${blockIdx++}`, slice, null)) subHosts.push(mount(doc, target, messages));
    }, root);
    return runs;
  }

  function mountItem(v, item, idx, slot, { state, position }) {
    const prevFocus = focusOf(doc, itemHosts[idx]?.host.node);
    releaseItemHost(idx);

    const open = item.status === "open" && !item.response;
    const keptKey = keptKeyOf(item);
    const saved = state.expanded ? kept.get(keptKey) ?? null : null;
    const zoomState = saved ? Object.fromEntries([...saved.zoom].map(([key, z]) => [key, { label: z.mode === FIT ? "Fit" : z.label }])) : {};
    const built = itemMessages(v, item, idx, {
      draft: open ? getDraft(item.itemId) : EMPTY_DRAFT,
      locked: currentLocked,
      frames: currentFrames,
      zoomState,
      tile: surfaceTile(state),
      expanded: state.expanded,
      position,
      total: v.items.length,
      fresh: fresh.has(item.itemId),
    });
    const zoom = new Map();
    for (const z of built.zoomTargets) zoom.set(z.key, { mode: saved?.zoom.get(z.key)?.mode ?? (z.fit ? FIT : 1), level: 1 });
    const subHosts = [];
    const entry = {
      itemId: item.itemId,
      key: itemSignature(v, item, currentFrames, state, fresh.has(item.itemId)),
      host: null,
      subHosts,
      zoom,
      targets: built.zoomTargets,
      keptKey,
      tile: surfaceTile(state),
      expanded: state.expanded,
      overviewWraps: new Map(),
      cleanup: [],
    };

    entry.host = mount(doc, slot, built.messages, {
      onChange({ path, value }) {
        if (!view) return;
        const liveItem = view.items.find((it) => it.itemId === item.itemId);
        if (!liveItem || liveItem.response) return;
        const d = getDraft(item.itemId);
        d.round = itemRound(liveItem);
        if (path === "/comment") d.comment = typeof value === "string" ? value : "";
        else if (path === "/pick") d.pick = Array.isArray(value) && typeof value[0] === "string" ? value[0] : null;
        else if (path === "/includeBatch") d.includeBatch = Boolean(value);
        saveDrafts();
        refreshItemState(entry, liveItem);
        refreshBatchState();
      },
      onAction({ action }) {
        if (!view) return;
        const liveItem = view.items.find((it) => it.itemId === item.itemId);
        if (!liveItem) return;
        // A fold and a zoom also work on a locked item.
        if (action.name === "toggleTile") {
          toggleTile(liveItem.itemId);
          return;
        }
        if (action.name === "zoom") {
          stepZoom(entry, action.context);
          return;
        }
        if (action.name === "toggleSummary") {
          if (summaryOpen.has(liveItem.itemId)) summaryOpen.delete(liveItem.itemId);
          else summaryOpen.add(liveItem.itemId);
          syncSummary(entry);
          scheduleSpans();
          return;
        }
        if (currentLocked || liveItem.response) return;
        if (action.name === "expand") {
          const optionIds = Array.isArray(action.context?.optionIds) ? action.context.optionIds : [];
          if (!optionIds.length) return;
          if (actions.expand(view.sessionId, liveItem.itemId, optionIds) === true) recoverAfterSend(entry, liveItem.itemId);
          return;
        }
        if (action.name === "respond") {
          const decision = action.context?.decision;
          if (!decision) return;
          const payload = makeResponsePayload(liveItem, getDraft(liveItem.itemId), decision);
          if (actions.respond(view.sessionId, [payload]) === true) recoverAfterSend(entry, liveItem.itemId);
        }
      },
    });

    const node = entry.host.node;
    node.dataset.item = item.itemId;
    node.dataset.kind = item.kind;
    node.dataset.status = item.status;
    if (item.response) node.dataset.answered = "true";

    for (const ch of built.chunks) {
      const target = part(node, ch.slotId);
      if (target) for (const msg of ch.surfaces) subHosts.push(mount(doc, target, msg));
    }
    if (built.pastSurfaces.length) {
      const pastSlot = part(node, "past-rounds");
      if (pastSlot) {
        for (const past of built.pastSurfaces) {
          const ph = mount(doc, pastSlot, past.messages);
          subHosts.push(ph);
          for (const ch of past.chunks) {
            const target = part(ph.node, ch.slotId);
            if (target) for (const msg of ch.surfaces) subHosts.push(mount(doc, target, msg));
          }
        }
      }
    }

    for (const target of built.zoomTargets) applyZoom(entry, target);
    const previewTarget = built.zoomTargets.find((target) => target.key === "preview");
    if (previewTarget) {
      // Fit: measure after the frame loads and on each width change of its box, only while the mode is Fit.
      // A preview that fits its content measures its height too, after the load and on each width change, in each mode.
      const wrap = part(node, "preview-wrap");
      const frame = part(node, "preview-frame");
      let lastWidth = -1;
      const refit = () => {
        const z = entry.zoom.get("preview");
        if (closed || !z || z.mode !== FIT) return;
        const before = z.level;
        applyZoom(entry, previewTarget);
        if (z.level !== before) actions.pickrLayout?.();
      };
      const onLoad = previewTarget.fitContent ? () => fitPreview(entry, previewTarget) : refit;
      // The height that fitPreview sets also fires the observer: only a width change measures again.
      const onResize = previewTarget.fitContent
        ? () => {
          const width = wrap.clientWidth;
          if (closed || width === lastWidth) return;
          lastWidth = width;
          fitPreview(entry, previewTarget);
        }
        : refit;
      if (previewTarget.fitContent && wrap && saved?.previewHeight) wrap.style.height = saved.previewHeight;
      if (frame) {
        frame.addEventListener("load", onLoad);
        entry.cleanup.push(() => frame.removeEventListener("load", onLoad));
      }
      if (wrap && fitWatch) {
        fitters.set(wrap, onResize);
        fitWatch.observe(wrap);
        entry.cleanup.push(() => fitWatch.unobserve(wrap));
      }
    }
    const overviewTargets = built.zoomTargets.filter((target) => target.fitOverview);
    if (overviewTargets.length) {
      for (const target of overviewTargets) {
        const wrap = part(node, target.wrapId);
        const frame = wrap?.querySelector("iframe");
        if (!wrap) continue;
        const dragged = Boolean(saved?.overviewDragged?.has(target.wrapId));
        if (dragged) {
          const keptHeight = saved.overviewDragged.get(target.wrapId);
          if (keptHeight) wrap.style.height = keptHeight;
        }
        const watch = { lastWidth: wrap.clientWidth, appliedHeight: wrap.style.height, dragged };
        entry.overviewWraps.set(target.wrapId, watch);
        const onLoad = () => fitOverview(entry, target);
        if (frame) {
          frame.addEventListener("load", onLoad);
          entry.cleanup.push(() => frame.removeEventListener("load", onLoad));
        }
        if (fitWatch) {
          fitters.set(wrap, () => {
            if (closed || watch.dragged) return;
            if (wrap.style.height !== watch.appliedHeight) {
              watch.dragged = true;
              return;
            }
            const width = wrap.clientWidth;
            if (width !== watch.lastWidth) {
              watch.lastWidth = width;
              if (width > 0) fitOverview(entry, target);
            }
          });
          fitWatch.observe(wrap);
          entry.cleanup.push(() => fitWatch.unobserve(wrap));
        }
      }
    }

    // Compare keys one Pickr surface by optionId. Feedback IDs cannot contain "/", so even repeated option
    // names in different items have independent surfaces, lists and dialogs. Only the real optionId goes on a mark.
    function mountPickr(block, opt = null, optIdx = null) {
      const id = (slot) => opt ? `ov-${slot}-${optIdx}` : `preview-${slot}`;
      const key = opt ? `${item.itemId}/${opt.optionId}` : item.itemId;
      const stage = part(node, id(block.format === "html" ? "wrap" : "stage"));
      if (!stage) return;
      const target = {
        optionId: key, round: itemRound(item), label: opt?.label ?? item.title, stage, foot: part(node, id("pickr")), editable: open,
      };
      if (block.format === "html") {
        target.frame = part(node, id("frame"));
        if (!target.frame) return;
        target.frameUrl = currentFrameUrl(currentFrames, v.sessionId, item.itemId, opt?.optionId);
        const zoomKey = opt ? `ov-${optIdx}` : "preview";
        target.zoom = { get level() { const z = entry.zoom.get(zoomKey); return z ? zoomLevelOf(z) : 1; } };
      } else {
        const prefix = opt ? `fb-ov-${idx}-${optIdx}` : `fb-c-${idx}`;
        target.container = renderPickrBlocks(stage, block, prefix, opt ? "overview" : "preview", subHosts);
      }
      // Answered overviews show their marks in the owner bubble, without attaching to the overview.
      if (opt && !open) return;
      actions.pickrAttach?.(target);
      entry.cleanup.push(() => actions.pickrDetach?.(key));
    }
    if (state.expanded) {
      if (item.preview) mountPickr(item.preview);
      for (const [optIdx, opt] of (item.options ?? []).entries()) {
        if (opt.overview) mountPickr(opt.overview, opt, optIdx);
      }
    }
    for (const foldId of saved?.folds ?? []) {
      const fold = part(node, foldId);
      if (fold && fold.tagName === "DETAILS") fold.open = true;
    }
    if (saved?.scrollTop) pendingScroll.push([entry, saved.scrollTop]);
    refocus(node, prevFocus);
    // The control that had focus can be gone (an answer changes the tile): the focus goes to the title of the tile.
    if (prevFocus && !node.contains(doc.activeElement)) part(node, "title")?.focus({ preventScroll: true });
    itemHosts[idx] = entry;
    refreshItemState(entry, item);
  }

  function toggleTile(itemId) {
    const item = view?.items.find((it) => it.itemId === itemId);
    if (!item || !lastRender) return;
    const cls = tileClassOf(item);
    let expanded;
    if (cls === "open") {
      // One record of each explicit fold by the owner, at any position; an explicit unfold clears it. A lead (the active
      // unit or the beside tile) unfolds without a record in `unfolded`.
      expanded = !tileStateOf(item, order, { folded, unfolded, doneOpen, beside }).expanded;
      const lead = itemId === order.active || itemId === beside;
      if (expanded) folded.delete(itemId);
      else folded.add(itemId);
      if (expanded && !lead) unfolded.add(itemId);
      else unfolded.delete(itemId);
    } else {
      const set = cls === "done" ? doneOpen : unfolded;
      if (set.has(itemId)) set.delete(itemId);
      else set.add(itemId);
      expanded = set.has(itemId);
    }
    fresh.delete(itemId);
    // A fold and unfold by the owner starts the tile again: Fit, the top of the body, closed folds.
    for (const key of [...kept.keys()]) if (key.startsWith(`${itemId}#`)) kept.delete(key);
    render(lastRender);
    // The page draws the Pickr mark lists after its own render; a fold renders the board alone, so it asks for them.
    actions.pickrRefresh?.();
    const entry = entryOf(itemId);
    if (!entry) return;
    if (expanded) entry.host.node.parentElement?.scrollIntoView?.({ block: "nearest" });
    part(entry.host.node, "title")?.focus({ preventScroll: true });
  }

  // A send started: the lock disables the focused control of the item. Keep the item as the recovery target while the
  // focus is on the page body or still inside the item.
  function recoverAfterSend(entry, itemId) {
    const active = doc.activeElement;
    if (!active || active === doc.body || entry.host.node.contains(active)) recoverItem = itemId;
  }

  // The head shows at most two lines of the summary. The toggle `Full summary` shows when the two lines do not show the
  // whole text (a third line or a newline). Open, the summary is a scroll box of limited height and the toggle reads
  // `Less`. The clamp depends on the tile width and the font, so a width change, a font load and a theme change measure
  // again; the toggle below the text does not change the clamp.
  function syncSummary(entry) {
    const node = entry.host.node;
    const head = part(node, "summary");
    const toggle = part(node, "summary-toggle");
    if (!head || !toggle) return;
    const open = summaryOpen.has(entry.itemId);
    if (head.dataset.open !== String(open)) head.dataset.open = String(open);
    toggle.setAttribute("aria-expanded", String(open));
    const label = part(toggle, "summary-toggle-text");
    const text = open ? SUMMARY_LESS : SUMMARY_MORE;
    if (label && label.textContent !== text) label.textContent = text;
    const hide = !open && head.scrollHeight <= head.clientHeight + 1;
    if (toggle.hidden !== hide) toggle.hidden = hide;
  }

  // The grid tracks of each wall tile by item ID, as the CSS lays them out (the widths and breakpoints of feedback.css).
  function wallSpans(v) {
    const spans = new Map();
    const wall = layoutHost && part(layoutHost.node, "wall");
    if (!wall || typeof win.getComputedStyle !== "function") return spans;
    for (const slot of wall.children) {
      const idx = /^slot-(\d+)$/.exec(slot.dataset?.a2uiId ?? "")?.[1];
      const item = idx === undefined ? null : v.items[Number(idx)];
      const style = win.getComputedStyle(slot);
      const span = /\bspan (\d+)/.exec(`${style.gridColumnStart} ${style.gridColumnEnd}`)?.[1];
      if (item && span) spans.set(item.itemId, Number(span));
    }
    return spans;
  }

  // The masonry: each wall slot spans 4 px rows by its height, so the vertical gap is 12 to 15 px.
  function layoutSpans() {
    for (const entry of itemHosts) if (entry) syncSummary(entry);
    const wall = layoutHost && part(layoutHost.node, "wall");
    if (!wall) return;
    for (const slot of wall.children) {
      if (!slot.dataset?.a2uiId?.startsWith("slot-")) continue;
      // Content that does not fit inside the cap still takes its rows, so it never crosses into the next tile.
      const height = Math.max(slot.offsetHeight, slot.scrollHeight);
      slot.style.setProperty("grid-row-end", `span ${Math.max(1, Math.ceil((height + 12) / 4))}`);
    }
  }

  // A width change can give the wall a second column or take it away: the states of the tiles follow it.
  function syncColumns() {
    if (!lastRender || !view || besideActive(view, order, wallSpans(view)) === beside) return;
    render(lastRender);
    // As after a fold: the board renders alone, so it asks for the Pickr mark lists.
    actions.pickrRefresh?.();
  }

  function scheduleSpans() {
    if (closed || spanFrame) return;
    const reflow = () => {
      spanFrame = 0;
      if (closed || !layoutHost) return;
      layoutSpans();
      syncColumns();
      // A late frame load or width change can shift another tile without changing the order.
      if (editingItemId()) actions.pickrLayout?.();
    };
    if (typeof win.requestAnimationFrame !== "function") reflow();
    else spanFrame = win.requestAnimationFrame(reflow);
  }

  // Insert new and moved slots from the end so each insertion has its final neighbour.
  // Never move an unchanged slot: moving an iframe reloads its document.
  function reorderSlots(v, moved, widths) {
    const moving = new Set(moved.map(({ item }) => item.itemId));
    const slots = new Map();
    for (const [idx, entry] of itemHosts.entries()) {
      slots.set(entry.itemId, entry.host.node.parentElement);
      if (moving.has(entry.itemId)) releaseItemHost(idx);
    }
    if (v.items.length > itemHosts.length) {
      // Draw only the layout offscreen. Take its new, empty A2UI columns, not the board or any existing slot.
      const layout = mount(doc, doc.createDocumentFragment(), layoutMessages(v, order));
      for (let idx = itemHosts.length; idx < v.items.length; idx++) {
        const id = v.items[idx].itemId;
        slots.set(id, part(layout.node, `slot-${idx}`));
        moving.add(id);
      }
      layout.close();
    }
    for (const section of ["wall", "done"]) {
      const parent = part(layoutHost.node, section);
      const ids = order[section];
      let next = null;
      for (let i = ids.length - 1; i >= 0; i--) {
        const slot = slots.get(ids[i]);
        if (section === "wall") slot.dataset.a2uiTileWidth = widths[i];
        else if (moving.has(ids[i])) {
          spanWatch?.unobserve(slot);
          delete slot.dataset.a2uiTileWidth;
          slot.style.removeProperty("grid-row-end");
        }
        if (moving.has(ids[i])) parent.insertBefore(slot, next);
        next = slot;
      }
    }
    layoutHost.set({ doneTitle: doneTitle(v, order) });
  }

  function slotRects(v) {
    const rects = new Map();
    if (!layoutHost) return rects;
    for (const [idx, item] of v.items.entries()) {
      const slot = part(layoutHost.node, `slot-${idx}`);
      if (slot) rects.set(item.itemId, slot.getBoundingClientRect());
    }
    return rects;
  }

  // The move: each tile or row that changed its place slides from its old place (transform only, 240 ms).
  function flip(v, rects) {
    if (reducedMotion() || !layoutHost) return;
    for (const [idx, item] of v.items.entries()) {
      const slot = part(layoutHost.node, `slot-${idx}`);
      const old = rects.get(item.itemId);
      if (!slot || !old || typeof slot.animate !== "function") continue;
      const now = slot.getBoundingClientRect();
      const dx = old.left - now.left;
      const dy = old.top - now.top;
      if (Math.abs(dx) + Math.abs(dy) > 1) {
        const slide = slot.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], { duration: 240, easing: "cubic-bezier(0.2, 0.7, 0.2, 1)" });
        // The fixed dialog can open during the slide. Measure its live target once the transform goes away.
        const settled = () => {
          if (!closed && layoutHost?.node.contains(slot) && editingItemId() === item.itemId) actions.pickrLayout?.();
        };
        slide.finished.then(settled, settled);
      }
    }
  }

  function focusSpot() {
    const active = doc.activeElement;
    const hostNode = active?.closest?.(".a2ui-host[data-item]");
    if ((!active || active === doc.body) && recoverItem) return { itemId: recoverItem, spot: null };
    if (!hostNode || !container.contains(hostNode)) return null;
    return { itemId: hostNode.dataset.item, spot: focusOf(doc, hostNode) };
  }

  function say(moved, nextActive) {
    const parts = [];
    for (const { kind, item } of moved) {
      if (kind === "done") parts.push(`${item.response?.decision === "submit" ? "Submitted" : "Accepted"}: ${item.title}. It moved to Done.`);
      else if (kind === "agent") parts.push(`Another round asked: ${item.title}. It waits for the agent.`);
      else if (item.itemId === order.active) parts.push(`New round: ${item.title}. Now: ${item.title}.`);
      else parts.push(`New round: ${item.title}. It waits after the item that you work on.`);
    }
    if (nextActive && !moved.some(({ kind, item }) => kind === "round" && item.itemId === nextActive.itemId)) parts.push(`Now: ${nextActive.title}.`);
    live.textContent = parts.join(" ");
  }

  function render({ view: nextView, locked = false, frames = "" } = {}) {
    if (closed || !nextView) return;
    lastRender = { view: nextView, locked, frames };
    currentLocked = locked;
    currentFrames = frames;
    if (nextView.sessionId !== currentSession) {
      releaseAll();
      resetTiles();
      currentSession = nextView.sessionId;
      loadDrafts(currentSession);
    }
    clearSubmittedDrafts(nextView);
    view = nextView;

    // What moved since the last render: an answer, another round, a returned round.
    const known = classes.size > 0;
    const appended = known && nextView.items.length > classes.size;
    // A new tree child can take the second column. Keep its previous tile open, even if it unfolded automatically.
    if (appended && beside && entryOf(beside)?.expanded) unfolded.add(beside);
    const nextClasses = new Map();
    const moved = [];
    for (const item of nextView.items) {
      const id = item.itemId;
      const cls = tileClassOf(item);
      nextClasses.set(id, cls);
      const rounds = item.rounds?.length ?? 0;
      if (roundsSeen.has(id) && rounds > roundsSeen.get(id)) {
        fresh.add(id);
        // A new round starts the tile again, also when this page saw no class change (another client asked for it).
        unfolded.delete(id);
        folded.delete(id);
        if (known) moved.push({ kind: "round", item });
      }
      roundsSeen.set(id, rounds);
      const before = classes.get(id);
      if (before && before !== cls) {
        unfolded.delete(id);
        folded.delete(id);
        doneOpen.delete(id);
        if (cls !== "open") moved.push({ kind: cls, item });
      }
    }
    classes = nextClasses;

    const prevActive = order.active;
    const nextOrder = tileOrder(nextView, prevActive);
    const answeredActive = Boolean(prevActive && prevActive !== nextOrder.active && nextClasses.get(prevActive) !== "open");
    const widths = wallWidths(nextView, nextOrder);
    const nextLayoutKey = JSON.stringify([nextView.sessionId, nextOrder.wall, nextOrder.done, widths]);
    const layoutChanged = nextLayoutKey !== layoutKey || !layoutHost;
    let rects = null;
    let scrollTop = 0;
    let spot = null;
    if (layoutChanged && layoutHost) {
      rects = slotRects(nextView);
      scrollTop = boardNode()?.scrollTop ?? 0;
      spot = focusSpot();
    }
    // The lock ended, so the local action ended: its recovery target goes.
    if (!locked) recoverItem = null;
    order = nextOrder;
    if (layoutChanged) {
      if (layoutHost) reorderSlots(nextView, moved, widths);
      else {
        layoutHost = mount(doc, container, layoutMessages(nextView, nextOrder));
        const board = boardNode();
        if (board && spanWatch) spanWatch.observe(board);
      }
      layoutHost.node.dataset.layout = nextView.layout;
      layoutKey = nextLayoutKey;
    }

    // A poll may move the second column away from the tile being edited. Do not fold it under the dialog.
    const nextBeside = besideActive(nextView, order, wallSpans(nextView));
    if (beside && beside !== nextBeside && editingItemId() === beside
        && !moved.some(({ item }) => item.itemId === beside)) unfolded.add(beside);
    beside = nextBeside;
    const openCount = nextView.items.filter((item) => item.status === "open" && !item.response).length;
    const positions = positionsOf(nextView);
    const hasFrames = FEEDBACK_FRAME_BASE.test(frames);
    for (const [idx, item] of nextView.items.entries()) {
      const slot = part(layoutHost.node, `slot-${idx}`);
      if (!slot) continue;
      const state = tileStateOf(item, order, { folded, unfolded, doneOpen, beside });
      const position = positions.get(item.itemId);
      const sig = itemSignature(nextView, item, frames, state, fresh.has(item.itemId));
      const existing = itemHosts[idx];
      slot.dataset.tile = state.tile;
      slot.dataset.open = String(state.expanded);
      const framed = Boolean(state.expanded && item.kind === "component" && item.preview?.format === "html" && hasFrames);
      // A fit tile has no height cap and its frame takes the height of its document; a fill tile gives its frame the
      // free height of the board.
      slot.dataset.fit = String(framed && fitsContent(item.preview));
      slot.dataset.fill = String(framed && !fitsContent(item.preview) && !Number.isInteger(item.preview.height));
      if (!existing || existing.itemId !== item.itemId || existing.key !== sig) mountItem(nextView, item, idx, slot, { state, position });
      else refreshItemState(existing, item, position);
      if (layoutChanged && spanWatch && state.tile !== "done") spanWatch.observe(slot);
    }

    const wall = part(layoutHost.node, "wall");
    if (wall) wall.dataset.more = String(order.wall.length > 1);
    const empty = part(layoutHost.node, "empty");
    if (empty) empty.hidden = openCount > 0;
    const doneHead = part(layoutHost.node, "done-head");
    if (doneHead) doneHead.hidden = order.done.length === 0;

    refreshBatchState();
    refreshOutcomeState();
    refreshReceiptState();
    refreshDock();
    layoutSpans();
    // The slot state and the layout are final now, so the cap gives the body its scroll range.
    for (const [entry, top] of pendingScroll.splice(0)) {
      const scroller = itemHosts.includes(entry) ? scrollerOf(entry) : null;
      if (scroller) scroller.scrollTop = top;
    }

    if (rects) {
      const board = boardNode();
      // The handoff to the next active tile happens only while the owner stays on the answered tile: the focus is in it,
      // or on the page body with the tile as the recovery target. A focusin or a pointerdown outside the tile before the
      // answer ended means the owner left, so the focus and the board scroll stay where the owner put them.
      if (answeredActive && spot?.itemId === prevActive) {
        if (board) board.scrollTop = 0;
        const next = order.active ? entryOf(order.active) : null;
        if (next) part(next.host.node, "title")?.focus({ preventScroll: true });
      } else {
        if (board) board.scrollTop = scrollTop;
        const entry = spot ? entryOf(spot.itemId) : null;
        if (entry && !entry.host.node.contains(doc.activeElement)) refocus(entry.host.node, spot.spot);
      }
      // The control that had focus can be gone (the tile moved to Done): the focus goes to the title of the moved item,
      // else to the title of the active unit.
      if (spot && !layoutHost.node.contains(doc.activeElement)) {
        const target = entryOf(spot.itemId) ?? (order.active ? entryOf(order.active) : null);
        if (target) part(target.host.node, "title")?.focus({ preventScroll: true });
      }
      flip(nextView, rects);
    }
    if (moved.length) say(moved, answeredActive && order.active ? nextView.items.find((it) => it.itemId === order.active) : null);
    if (layoutChanged || moved.length) actions.pickrLayout?.();
  }

  function pickrTarget(key) {
    const [itemId, optionId] = key.split("/");
    const item = view?.items.find((it) => it.itemId === itemId);
    const valid = item?.kind === "component"
      ? item.preview && optionId === undefined
      : item?.options?.some((opt) => opt.optionId === optionId && opt.overview);
    return { item: valid ? item : null, itemId, optionId };
  }

  function getPickrMarks(key) {
    const { item, itemId, optionId } = pickrTarget(key);
    if (!item) return [];
    const marks = item.response ? item.response.pickr : getDraft(itemId).pickr;
    return Array.isArray(marks) ? marks.filter((mark) => mark.optionId === optionId) : [];
  }

  // A new round can reuse both the key and the frame URL. Only the round that mounted the surface may edit its draft.
  function editablePickrTarget(key, round) {
    const target = pickrTarget(key);
    const { item } = target;
    return !currentLocked && item?.status === "open" && !item.response && round === itemRound(item) ? target : null;
  }

  function setPickrMark(key, mark, round) {
    const target = editablePickrTarget(key, round);
    if (!target) return { ok: false };
    const { item, itemId, optionId } = target;
    const d = getDraft(itemId);
    d.round = round;
    const list = (d.pickr ??= []);
    const idx = list.findIndex((entry) => entry.optionId === optionId && entry.path === mark.path);
    if (idx < 0 && list.length >= PICKR_LIMITS.marks) {
      return { ok: false, error: `At most ${PICKR_LIMITS.marks} Pickr marks are allowed on one item.` };
    }
    const cleanComment = String(mark.comment ?? "").trim();
    if (!cleanComment) return { ok: false };
    const clean = {
      ...(optionId !== undefined ? { optionId } : {}),
      component: mark.component,
      path: mark.path,
      comment: cleanComment,
      text: mark.text ?? "",
    };
    if (idx >= 0) list[idx] = clean;
    else list.push(clean);
    saveDrafts();
    const hostEntry = entryOf(itemId);
    if (hostEntry) refreshItemState(hostEntry, item);
    refreshBatchState();
    return { ok: true };
  }

  function removePickrMark(key, pathText, round) {
    const target = editablePickrTarget(key, round);
    if (!target || !pathText) return false;
    const { item, itemId, optionId } = target;
    const d = getDraft(itemId);
    const list = d.pickr ?? [];
    const next = list.filter((entry) => entry.optionId !== optionId || entry.path !== pathText);
    if (next.length === list.length) return false;
    d.pickr = next;
    saveDrafts();
    const hostEntry = entryOf(itemId);
    if (hostEntry) refreshItemState(hostEntry, item);
    refreshBatchState();
    return true;
  }

  return {
    render,
    clear,
    remeasure,
    hasOpenPreview: (fb) => Boolean(!(fb?.relay && fb.outcome) && fb?.items?.some((item) => item.status === "open" && !item.response &&
      (item.kind === "component" ? item.preview : item.options?.some((opt) => opt.overview)))),
    hasSavedMarks: (fb) => Boolean(fb?.items?.some((item) =>
      (Array.isArray(item.response?.pickr) && item.response.pickr.length > 0)
      || (Array.isArray(item.rounds) && item.rounds.some((r) => Array.isArray(r.response?.pickr) && r.response.pickr.length > 0)),
    )),
    getPickrMarks,
    setPickrMark,
    removePickrMark,
    noteDelivered(sessionId) {
      if (sessionId && sessionId !== currentSession) {
        try {
          const raw = storage()?.getItem(draftKey(sessionId));
          if (raw) {
            const parsed = JSON.parse(raw);
            if (parsed && typeof parsed === "object" && parsed.note) {
              parsed.note = "";
              const hasAny = Object.values(parsed.items ?? {}).some((d) =>
                d?.pick || d?.includeBatch || (d?.comment ?? "").trim() || (Array.isArray(d?.pickr) && d.pickr.length > 0),
              );
              if (!hasAny) storage()?.removeItem(draftKey(sessionId));
              else storage()?.setItem(draftKey(sessionId), JSON.stringify(parsed));
            }
          }
        } catch {}
        return;
      }
      if (!batchNote) return;
      batchNote = "";
      saveDrafts();
      batchHost?.set({ note: "" });
    },
    close() {
      closed = true;
      releaseAll();
      fitWatch?.disconnect();
      styleWatch?.disconnect();
      fonts?.removeEventListener?.("loadingdone", remeasure);
      doc.removeEventListener("focusin", leaveItem, true);
      doc.removeEventListener("pointerdown", leaveItem, true);
      if (spanFrame && typeof win.cancelAnimationFrame === "function") win.cancelAnimationFrame(spanFrame);
      live.remove();
    },
  };
}

// The renderer reports at least every 20 seconds (src/feedback-relay.js).
const RENDERER_STALE_MS = 60000;

// Splice is a Feedback layout, not a third mode. Keep the strip and composer mounted while
// the list grows. Only a change of the visible proof replaces a frame.
function spliceMessages(count) {
  const components = [];
  const box = (id, children, row = false, extra = {}) => components.push({ id, component: row ? "Row" : "Column", children, ...extra });
  const button = (id, label, primary = false) => components.push(...checkButton(id, label, primary ? "primary" : "default", id));
  const line = (id) => components.push({ id, component: "Text", text: pathRef(id), variant: "caption" });
  for (const key of ["ready", "jobs", "label", "pinned", "last", "hint"]) line(key);
  const letters = Array.from({ length: count }, (_, i) => `letter-${i}`);
  for (const id of letters) button(id, pathRef(id));
  for (const [id, label] of Object.entries({
    fit: "Fit", phone: "390", desktop: "1280", flip: "Flip (F)", split: "Split", solo: "Solo",
    all: "All builders", revise: "Another round", thread: "Thread",
  })) button(id, label);
  for (const id of ["pin", "reveal", "design", "builder", "ref", "end"]) button(id, pathRef(id));
  button("pick", pathRef("pick"), true);
  button("send", "Send", true);
  box("tools", ["ready", "phone", "desktop", "fit", "solo", "split", "reveal"], true);
  box("pair", ["left", "right"], true);
  box("left", ["pinned", "referenceFrame"]);
  box("right", ["label", "selectedFrame"]);
  box("selectedFrame", []);
  box("referenceFrame", []);
  box("strip", letters, true);
  box("verdict", ["pin", "flip", "pick", "revise", "end"], true);
  box("history", []);
  box("exchange", ["last", "thread"], true);
  box("to", ["design", "builder", "all", "ref"], true);
  box("marks", []);
  components.push({
    id: "message", component: "TextField", label: "Splice request", variant: "longText",
    placeholder: "Describe the change or mark a named part.", value: pathRef("message"),
    ...ext({ [A2UI_HIDE_LABEL]: true, [A2UI_MAX_LENGTH]: TEXT_MAX }),
  });
  box("write", ["message", "send"], true);
  box("chat", ["to", "marks", "write", "hint"], false, ext({ [A2UI_COMPOSER]: true }));
  box("compareBar", ["strip", "verdict"], true);
  box("root", ["tools", "jobs", "pair", "compareBar", "history", "exchange", "chat"]);
  return surfaceMsg("fb-splice", components, { message: "" });
}

function spliceView(win, host, bridge, first) {
  const doc = win.document, sid = first.sessionId;
  const storageKey = `walkr-feedback:splice:${sid}`;
  const find = (id) => view.items.find((item) => item.itemId === id);
  const letter = (id) => String.fromCharCode(65 + view.items.findIndex((item) => item.itemId === id));
  const proof = (item) => ({ itemId: item.itemId, round: itemRound(item), contentSha256: item.preview.contentSha256 });
  const name = (p) => `${letter(p.itemId)} · r${p.round}`;
  const builder = (id) => view.relay.jobs.find((job) => job.itemId === id).builder;
  const wide = win.matchMedia?.("(min-width: 901px)");
  let saved;
  try { saved = JSON.parse(win.sessionStorage.getItem(storageKey)); } catch {}
  let view = first, locked = false, frames = "", revealed = false, thread = false, confirming = false;
  let selected = find(saved?.selected)?.itemId ?? first.items[0].itemId;
  let pin = find(saved?.pin)?.itemId, other = selected === pin ? find(saved?.other)?.itemId : selected;
  let width = "fit", split = false, scroll = 0, storageError = false;
  const drafts = new Map();
  if (Array.isArray(saved?.drafts)) {
    for (const entry of saved.drafts) {
      if (!Array.isArray(entry) || typeof entry[0] !== "string") continue;
      const [id, d] = entry;
      if (typeof d?.comment !== "string" || !["design", "builder", "all"].includes(d.target)) continue;
      drafts.set(id, { ...d, pickr: sanitizeDraftPickr(d.pickr) });
    }
  }
  const current = () => find(selected);
  const key = (item) => `${item.itemId}/${itemRound(item)}`;
  function draft(item = current()) {
    if (!drafts.has(key(item))) drafts.set(key(item), { comment: "", pickr: [], target: "design" });
    return drafts.get(key(item));
  }
  function save() {
    try {
      win.sessionStorage.setItem(storageKey, JSON.stringify({ selected, pin, other, drafts: [...drafts] }));
      storageError = false;
    } catch { storageError = true; }
  }
  function edit(changes) {
    // The outcome is final. A draft from before it stays for reading.
    if (view.outcome) return;
    Object.assign(draft(), changes, { sent: null });
    save();
    draw();
  }

  const board = mount(doc, host, spliceMessages(first.relay.jobs.length), {
    onAction: ({ action }) => act(action.name),
    onChange: ({ value }) => edit({ comment: value }),
  });
  const node = (id) => part(board.node, id);
  const input = node("message").querySelector("textarea");
  const visible = new Map();
  let history = [], historyKey, marks, marksKey, lastLine, progress, progressAt;
  const splitNow = () => Boolean(split && wide?.matches && pin && pin !== selected);
  const readable = (slot) => slot?.entry && bridge.pickrReadable(slot.entry);
  const observer = win.ResizeObserver && new win.ResizeObserver(() => resize());

  function resize() {
    for (const { stage, frame, zoom } of visible.values()) {
      const w = width === "phone" ? 390 : width === "desktop" ? 1280 : stage.clientWidth;
      if (!w || !stage.clientWidth) continue;
      zoom.level = Math.min(1, stage.clientWidth / w);
      frame.style.width = `${w}px`;
      frame.style.height = `${stage.clientHeight / zoom.level}px`;
      frame.style.transform = `scale(${zoom.level})`;
    }
    bridge.pickrLayout();
  }

  function unmount(id) {
    const slot = visible.get(id);
    if (!slot) return;
    if (id === "selectedFrame" && readable(slot)) scroll = slot.frame.contentWindow?.scrollY ?? 0;
    bridge.pickrDetach(slot.item.itemId);
    observer?.unobserve(slot.stage);
    slot.surface.close();
    visible.delete(id);
  }

  function show(id, item) {
    if (!item || visible.has(id) || !FEEDBACK_FRAME_BASE.test(frames)) return;
    const stage = node(id), label = name(proof(item)), zoom = { level: 1 };
    const frameUrl = currentFrameUrl(frames, sid, item.itemId, `proof-${itemRound(item)}`);
    const surface = mount(doc, stage, surfaceMsg(`fb-proof-${id}`, [
      { id: "root", component: "WalkrFrame", label, frame: frameUrl, ...ext({ [A2UI_PICKR]: true }) },
    ]));
    const frame = part(surface.node, "root");
    const entry = bridge.pickrAttach({ optionId: item.itemId, round: itemRound(item), label, stage, frame, frameUrl, zoom,
      editable: id === "selectedFrame" && !item.response });
    const slot = { stage, frame, zoom, item, surface, entry };
    visible.set(id, slot);
    frame.addEventListener("load", () => {
      if (visible.get(id) !== slot) return;
      if (readable(slot)) frame.contentWindow.scrollTo(0, scroll);
      draw();
    });
    observer?.observe(stage);
    resize();
  }

  function select(id) {
    selected = id;
    if (selected !== pin) other = selected;
    confirming = false;
    save();
    draw();
  }

  function flip() {
    if (!pin || !other || pin === other) return false;
    split = false;
    select(selected === pin ? other : pin);
    return true;
  }

  function act(id) {
    if (id.startsWith("letter-")) return select(view.items[Number(id.slice(7))].itemId);
    if (id !== "end") confirming = false;
    if (["phone", "desktop", "fit"].includes(id)) width = id;
    else if (["solo", "split"].includes(id)) split = id === "split";
    else if (id === "reveal") revealed = !revealed;
    else if (id === "thread") thread = !thread;
    else if (id === "flip") return flip();
    else if (id === "pin") {
      pin = pin === selected ? undefined : selected;
      other = undefined;
    } else if (["design", "builder", "all"].includes(id)) return edit({ target: id });
    else if (id === "ref") return edit({ reference: draft().reference ? undefined : proof(find(pin)) });
    else {
      if (!bridge.canSend(sid) || node(id).disabled) return;
      const actionId = bridge.newId(), base = { actionId, sessionId: sid };
      if (id === "end") {
        if (node(id).getAttribute("aria-disabled") === "true") return;
        if (confirming) return bridge.splice(sid, { ...base, kind: "end" });
        confirming = true;
      } else {
        if (!readable(visible.get("selectedFrame"))) return;
        const target = proof(current());
        if (id === "pick") return bridge.splice(sid, { ...base, kind: "pick", proof: target });
        const d = draft();
        const content = { ...(d.comment.trim() ? { comment: d.comment } : {}), ...(d.pickr.length ? { pickr: payloadPickr(d.pickr) } : {}) };
        d.sent = actionId;
        save();
        if (id === "revise") return bridge.respond(sid, { ...base, responses: [{ ...target, decision: "another-round", ...content }] });
        return bridge.splice(sid, { ...base, kind: "request", proof: target, target: d.target, ...content,
          ...(d.reference ? { reference: d.reference } : {}) });
      }
    }
    save();
    draw();
    resize();
  }

  // Three different facts: the page saved it, the renderer wrote it to a file, each builder confirmed that it read the file.
  const receipt = (id) => view.relay.progress?.read.includes(id) ? "Builder read it"
    : view.relay.progress?.received.includes(id) ? "Renderer has it" : "Saved";
  // The report can be older than the session: a design that arrived or that the owner cancelled is no longer a job.
  const jobsLeft = () => (view.relay.progress?.jobs ?? []).filter(({ itemId, round }) => {
    const item = find(itemId);
    return item ? itemRound(item) < round : !view.relay.ended;
  });
  // A failed round belongs to a design with a letter. A failed first post has a job number only.
  const failures = () => jobsLeft().filter((job) => job.state === "failed")
    .sort((a, b) => (b.itemId === selected) - (a.itemId === selected)) // The reason of the shown design comes first.
    .map(({ itemId, round, reason }) => `${find(itemId) ? `${letter(itemId)} · r${round}` : `Job ${view.relay.jobs.findIndex((job) => job.itemId === itemId) + 1}`} failed: ${reason}`);

  function jobsLine(missing) {
    if (progress !== view.relay.progress) {
      progress = view.relay.progress;
      progressAt = Date.now() - (progress?.ageMs ?? 0);
    }
    if (!progress || view.outcome) return "";
    const silent = Date.now() - progressAt;
    const head = progress.state === "stopped" ? "Renderer stopped"
      : silent > RENDERER_STALE_MS ? `Renderer silent for ${Math.floor(silent / 60000)} min` : "Renderer working";
    const count = (state) => jobsLeft().filter((job) => job.state === state).length;
    const counts = [[count("building"), "building"], [count("queued"), "queued"], [count("failed"), "failed"], [view.relay.ended ? missing.length : 0, "cancelled"]]
      .filter(([n]) => n).map(([n, word]) => `${n} ${word}`);
    return [head, ...counts, ...failures()].join(" · ");
  }

  function drawThread() {
    // Two designs can enter the same round on separate polls. The session's maximum round then stays unchanged.
    const nextKey = [thread, view.relay.requests.length, view.responseActions.length, view.roundActions?.length, view.relay.ended?.at, view.outcome?.at,
      view.relay.choice?.at, view.relay.progress?.received, view.relay.progress?.read, failures()].join("/");
    if (historyKey === nextKey) return lastLine;
    historyKey = nextKey;
    const lines = view.relay.requests.map((message) => {
      const target = message.target === "all" ? "All" : (message.target === "builder" ? "Builder of " : "") + name(message.proof);
      const ref = message.reference ? ` · Ref ${name(message.reference)}` : "";
      const parts = message.pickr.map((mark) => `${mark.component}: ${mark.comment}`);
      return { at: message.at, text: `${receipt(message.actionId)} · ${target}${ref} — ${[message.comment, ...parts].filter(Boolean).join(" · ")}` };
    });
    for (const item of view.items) {
      for (const round of [...(item.rounds ?? []), { round: itemRound(item), response: item.response }]) {
        if (!round.response) continue;
        const response = round.response;
        const parts = (response.pickr ?? []).map((mark) => `${mark.component}: ${mark.comment}`);
        lines.push({ at: response.submittedAt, text: `${receipt(response.actionId)} · Another round · ${letter(item.itemId)} · r${round.round} — ${[response.comment, ...parts].filter(Boolean).join(" · ")}` });
      }
    }
    const picked = view.relay.choice;
    if (picked) lines.push({ at: picked.at, text: `${receipt(picked.actionId)} · Pick · ${name(picked.proof)}` });
    lines.sort((a, b) => b.at.localeCompare(a.at));
    const draftLines = [];
    for (const [id, d] of drafts) {
      const item = find(id.split("/")[0]);
      if (!item || key(item) === id || (!d.comment && !d.pickr.length)) continue;
      draftLines.push(`Earlier draft · ${letter(item.itemId)} · r${id.split("/")[1]} — ${[d.comment, ...d.pickr.map((m) => m.comment)].filter(Boolean).join(" · ")}`);
    }
    const stopped = view.relay.ended?.missing.map((id) => view.relay.jobs.findIndex((job) => job.itemId === id) + 1);
    const log = [view.outcome?.summary, stopped ? "Cancelled jobs: " + stopped.join(", ") : "",
      ...draftLines, ...lines.map((line) => line.text)].filter(Boolean);
    for (const entry of history) entry.close();
    history = [];
    if (thread) for (const line of [...failures(), ...log, view.brief]) {
      for (const msg of textChunkSurfaces(`fb-log-${history.length}`, line, null)) history.push(mount(doc, node("history"), msg));
    }
    node("history").hidden = !thread;
    node("thread").setAttribute("aria-expanded", String(thread));
    lastLine = (view.outcome?.summary ?? lines[0]?.text ?? log[0])?.slice(0, 180) ?? "Send saves a request. A pick is not approval to deploy.";
    return lastLine;
  }

  function drawMarks(d) {
    const next = JSON.stringify([selected, d.pickr]);
    if (next === marksKey) return;
    marksKey = next;
    marks?.close();
    node("marks").hidden = !d.pickr.length;
    if (!d.pickr.length) return;
    const buttons = d.pickr.map((mark, i) => checkButton(`remove-${i}`, `${letter(selected)} / ${mark.component} ×`, "default", "remove", null, { i }));
    marks = mount(doc, node("marks"), surfaceMsg("fb-targets", [
      { id: "root", component: "Row", children: buttons.map(([button]) => button.id) }, ...buttons.flat(),
    ]), {
      onAction: ({ action }) => {
        edit({ pickr: d.pickr.filter((_, i) => i !== action.context.i) });
        bridge.pickrRefresh();
      },
    });
    d.pickr.forEach((m, i) => { node(`remove-${i}`).title = `Remove: ${m.comment}`; });
  }

  function draw() {
    const item = current(), d = draft(), relay = view.relay;
    const pair = splitNow(), chosen = relay.choice?.proof;
    const wanted = { selectedFrame: item, referenceFrame: pair ? find(pin) : null };
    for (const [id, slot] of visible) {
      const next = wanted[id];
      if (!next || key(slot.item) !== key(next) || Boolean(slot.item.response) !== Boolean(next.response)) unmount(id);
    }
    if (!visible.has("referenceFrame") && pair && readable(visible.get("selectedFrame"))) {
      scroll = visible.get("selectedFrame").frame.contentWindow.scrollY;
    }
    node("left").hidden = !pair;
    for (const [id, next] of Object.entries(wanted)) show(id, next);
    const label = (it) => name(proof(it)) + (revealed || chosen ? ` · ${builder(it.itemId)}` : "");
    const missing = relay.jobs.filter((job) => !find(job.itemId));
    const waiting = missing.length && !relay.ended;
    const paused = waiting && view.openCount === 1;
    // A request stays possible while every design waits for its next round (status submitted).
    const open = !locked && !view.outcome, available = open && view.status !== "submitted";
    const loaded = readable(visible.get("selectedFrame"));
    const canAsk = open && loaded && (d.comment.trim() || d.pickr.length);
    const ref = d.reference && find(d.reference.itemId);
    const stale = d.reference && (!ref || itemRound(ref) !== d.reference.round || ref.preview.contentSha256 !== d.reference.contentSha256);
    const values = {
      ready: `${view.items.length} of ${relay.jobs.length} ready` + (missing.length && !relay.progress ? ` · ${missing.length} ${waiting ? "queued" : "cancelled"}` : ""),
      jobs: jobsLine(missing),
      pinned: pair ? `Pinned · ${label(find(pin))}` : "",
      label: `${label(item)}${item.response ? " · Revision requested" : ""}`,
      reveal: revealed ? "Hide builders" : "Reveal builders",
      pin: selected === pin ? "Unpin" : `Pin ${letter(selected)}`,
      pick: chosen ? `Picked ${name(chosen)}` : `Pick ${letter(selected)}`,
      design: `Design ${letter(selected)}`, builder: `Builder of ${letter(selected)}`,
      ref: d.reference ? `Ref ${name(d.reference)} ×` : pin ? `+ Ref ${letter(pin)}` : "",
      message: d.comment, end: relay.ended ? "Arrivals ended" : !waiting ? "All arrived" : confirming ? `Cancel ${missing.length} jobs?` : "End arrivals",
      last: drawThread(),
      hint: storageError ? DRAFT_STORAGE_ERROR : stale ? "Remove the old reference before sending."
        : paused ? "Send a request or wait for the remaining proofs."
        : d.reference ? "Send the reference as a request." : "Pickr: select a named part to add a comment.",
    };
    for (let i = 0; i < relay.jobs.length; i++) {
      const it = view.items[i], id = `letter-${i}`;
      node(id).hidden = !it;
      if (!it) continue;
      values[id] = `${name(proof(it))}${it.itemId === pin ? " · pin" : ""}${it.response ? " · waiting" : ""}`;
      node(id).setAttribute("aria-pressed", String(it.itemId === selected));
    }
    board.set(values);
    // The generic A2UI input preserves a focused caret. Only a confirmed send or an explicit switch clears it.
    if (input.value !== d.comment) input.value = d.comment;
    input.readOnly = Boolean(view.outcome);
    drawMarks(d);
    for (const id of ["fit", "phone", "desktop", "split", "solo", "design", "builder", "all"]) {
      node(id).setAttribute("aria-pressed", String([width, pair ? "split" : "solo", d.target].includes(id)));
    }
    node("builder").disabled = node("all").disabled = Boolean(d.pickr.length);
    node("split").disabled = !pin || selected === pin;
    node("flip").disabled = !pin || !other || pin === other;
    node("ref").hidden = !d.reference && (!pin || selected === pin);
    // Keep the verdict buttons and keyboard focus in place when the last proof arrives.
    node("end").hidden = relay.jobs.length === 1;
    node("end").setAttribute("aria-disabled", String(!waiting || !available));
    node("reveal").hidden = Boolean(chosen);
    node("pick").disabled = !available || !loaded || Boolean(chosen);
    node("send").disabled = !canAsk || stale;
    node("revise").disabled = !canAsk || paused || Boolean(item.response || d.reference) || d.target !== "design";
    node("hint").title = values.hint;
  }

  wide?.addEventListener("change", draw);
  return {
    flip,
    render(next) {
      ({ view, locked, frames } = next);
      // Only an unchanged draft owns the sent action ID. Edits after Send always get a fresh identity.
      const confirmed = new Set([...view.relay.requests, ...view.responseActions].map((row) => row.actionId));
      for (const [id, d] of drafts) {
        if (d.sent && confirmed.has(d.sent)) { drafts.delete(id); save(); }
      }
      draw();
    },
    getPickrMarks(id) {
      const item = find(id);
      return item ? (item.response ? item.response.pickr ?? [] : draft(item).pickr) : [];
    },
    setPickrMark(id, mark, round) {
      if (locked || view.outcome || id !== selected || round !== itemRound(current()) || current().response) return { ok: false };
      // A Splice mark is identified by its part name, which is unique in the proof.
      if (!current().parts.includes(mark.component) || mark.path !== mark.component) return { ok: false, error: "Choose a named part." };
      const pickr = draft().pickr.filter((m) => m.path !== mark.path);
      if (pickr.length >= PICKR_LIMITS.marks) return { ok: false, error: "Too many marks." };
      edit({ target: "design", pickr: [...pickr, mark] });
      return { ok: true };
    },
    removePickrMark(id, path, round) {
      if (locked || view.outcome || id !== selected || round !== itemRound(current())) return false;
      edit({ pickr: draft().pickr.filter((m) => m.path !== path) });
      return true;
    },
    close() {
      wide?.removeEventListener("change", draw);
      observer?.disconnect();
      for (const id of visible.keys()) unmount(id);
      for (const entry of history) entry.close();
      marks?.close();
      board.close();
    },
  };
}

const REQUEST_BYTES_MAX = 8 * 1024 * 1024; // readBody limit of src/feedback-server.js.
const DRAFT_STORAGE_ERROR = "Browser storage did not save your draft. Keep this tab open until you submit.";
const isFeedbackAlert = (text) => text === DRAFT_STORAGE_ERROR || text.startsWith("This batch exceeds ") || text.startsWith("This response exceeds ");

/** Mount the Feedback workspace for Compare's shell, owning Feedback-only request checks and status labels. */
export function mountFeedback(win, host, bridge) {
  const view = createFeedbackView(win, host, {
    expand(sessionId, itemId, optionIds) {
      if (!bridge.canSend(sessionId)) return false;
      bridge.expand(sessionId, { actionId: bridge.newId(), itemId, optionIds });
      return true;
    },
    respond(sessionId, responses, note) {
      if (!bridge.canSend(sessionId)) return false;
      const reqBody = { actionId: bridge.newId(), responses, ...(note ? { note } : {}) };
      if (new TextEncoder().encode(JSON.stringify(reqBody)).length > REQUEST_BYTES_MAX) {
        bridge.setError(responses.length > 1
          ? "This batch exceeds the 8 MiB request limit. Submit fewer items at one time."
          : "This response exceeds the 8 MiB request limit. Submit fewer items at one time or shorten comments and Pickr marks.");
        return false;
      }
      bridge.respond(sessionId, reqBody);
      return true;
    },
    draftStorage(ok) {
      const cur = bridge.getError();
      if (!ok) {
        if (!cur || cur.startsWith("At most ")) bridge.setError(DRAFT_STORAGE_ERROR);
      } else if (cur === DRAFT_STORAGE_ERROR) {
        bridge.setError("");
      }
    },
    pickrAttach: bridge.pickrAttach,
    pickrDetach: bridge.pickrDetach,
    pickrEditing: bridge.pickrEditing,
    pickrClear: bridge.pickrClear,
    pickrLayout: bridge.pickrLayout,
    pickrRefresh: bridge.pickrRefresh,
  });
  let splice = null, session = "";
  const clear = () => {
    splice?.close();
    splice = null;
    session = "";
    view.clear();
  };
  return {
    ...view,
    clear,
    close() { splice?.close(); view.close(); },
    render(next) {
      if (session !== next.view.sessionId && (splice || next.view.relay)) {
        clear();
        session = next.view.sessionId;
        if (next.view.workflow === "splice" && next.view.relay) splice = spliceView(win, host, bridge, next.view);
      }
      (splice ?? view).render(next);
    },
    flip: () => splice?.flip(),
    getPickrMarks: (...args) => (splice ?? view).getPickrMarks(...args),
    setPickrMark: (...args) => (splice ?? view).setPickrMark(...args),
    removePickrMark: (...args) => (splice ?? view).removePickrMark(...args),
    isFeedbackAlert,
    statusText: (fb) => fb.relay ? "Splice" : fb.status === "submitted" ? "Submitted"
      : fb.pendingExpands?.length ? "Expanding options..."
        : fb.answeredCount > 0 ? `${fb.answeredCount}/${fb.actionableCount} answered`
          : fb.actionableCount > 1 ? `Waiting (${fb.actionableCount} items)` : "Waiting for feedback",
  };
}
