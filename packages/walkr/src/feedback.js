// A2UI renderer for Walkr Feedback sessions (components, decision trees, and grill-me sessions).
// Every visible element is drawn from checked A2UI v1.0 messages by createA2uiHost (no createElement for content).
// Untrusted HTML previews and option concept overviews load exclusively in sandboxed WalkrFrame iframes served under
// /_walkr/feedback/o/<capability>/...
import {
  A2UI_BASIC_CATALOG,
  A2UI_CHAT_ROLE,
  A2UI_COMPOSER,
  A2UI_DISPLAY,
  A2UI_FRAME_HEIGHT,
  A2UI_HIDE_LABEL,
  A2UI_LIMITS,
  A2UI_MAX_LENGTH,
  A2UI_OPTION_DETAILS,
  A2UI_PICKR,
  A2UI_READ_ONLY,
  A2UI_VERSION,
  createA2uiHost,
} from "./a2ui.js";
import { normalizeZoom, ZOOM_KEY, ZOOM_LEVELS } from "./frame-zoom.js";
import { RATING_MAX, RATING_MIN, isRating, starsLabel } from "./compare-stars.js";
import { PICKR_LIMITS, isPickrRating, renderTextBlocks } from "./pickr.js";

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

const pathRef = (name) => ({ "@path": `/${name}` });
const ext = (values) => ({ "@metadata": { extensions: values } });
// The start height that the session asked for one HTML frame; the store checked the range. No field: the CSS default.
const frameHeight = (block) => (Number.isInteger(block?.height) ? ext({ [A2UI_FRAME_HEIGHT]: block.height }) : {});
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

function sanitizeDraftPickr(list) {
  if (!Array.isArray(list)) return [];
  const seen = new Set();
  const out = [];
  for (const item of list) {
    if (out.length >= PICKR_LIMITS.marks) break;
    if (!item || typeof item !== "object" || typeof item.path !== "string" || !item.path || typeof item.component !== "string" || !item.component || !isPickrRating(item.rating)) continue;
    const partPath = item.path.slice(0, PICKR_LIMITS.path);
    if (seen.has(partPath)) continue;
    seen.add(partPath);
    out.push({
      component: String(item.component).slice(0, PICKR_LIMITS.component),
      path: partPath,
      rating: item.rating,
      comment: typeof item.comment === "string" ? item.comment : "",
      text: typeof item.text === "string" ? item.text.slice(0, PICKR_LIMITS.text) : "",
    });
  }
  return out;
}

function payloadPickr(list) {
  return sanitizeDraftPickr(list).map((item) => ({
    component: item.component,
    path: item.path,
    rating: item.rating,
    ...(item.comment.trim() ? { comment: item.comment.trim().slice(0, PICKR_LIMITS.comment) } : {}),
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
  const canRevise = hasOption || Boolean(comment);
  let hint = "";
  if (!canPrimary && !canRevise) hint = "Pick an option, or choose Custom and write a comment.";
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

function makeResponsePayload(item, draft, decision) {
  const round = (item.rounds?.length ?? 0) + 1;
  const comment = (draft.comment ?? "").trim();
  if (item.kind === "component") {
    const pickr = payloadPickr(draft.pickr);
    return { itemId: item.itemId, round, decision, ...(comment ? { comment } : {}), ...(pickr.length ? { pickr } : {}) };
  }
  const pick = draft.pick && draft.pick !== CUSTOM_PICK && item.options?.some((opt) => opt.optionId === draft.pick) ? draft.pick : null;
  return { itemId: item.itemId, round, decision, pick, ...(comment ? { comment } : {}) };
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

function zoomControls(prefix, target, percentPath, components) {
  const rowId = `${prefix}-zoom`;
  const btn = (suffix, text, step) => [
    { id: `${prefix}-z-${suffix}`, component: "Button", child: `${prefix}-zl-${suffix}`, variant: "default", action: { event: { name: "zoom", context: { target, step } } } },
    { id: `${prefix}-zl-${suffix}`, component: "Text", text },
  ];
  components.push(
    { id: rowId, component: "Row", align: "center", children: [`${prefix}-z-out`, `${prefix}-z-reset`, `${prefix}-z-in`, `${prefix}-z-full`] },
    ...btn("out", "−", "out"),
    ...btn("reset", pathRef(percentPath), "reset"),
    ...btn("in", "+", "in"),
    ...btn("full", "Full page", "full"),
  );
  return rowId;
}

/** Build the skeleton layout surface (`fb-layout`) that owns tree/list slots and bottom section slots. */
export function layoutMessages(view) {
  const components = [];
  const itemIds = [];
  if (view.layout === "tree") {
    const indexById = new Map(view.items.map((item, idx) => [item.itemId, idx]));
    const children = new Map();
    const roots = [];
    for (const [idx, item] of view.items.entries()) {
      if (item.parentId && indexById.has(item.parentId)) {
        const list = children.get(item.parentId) ?? [];
        list.push(idx);
        children.set(item.parentId, list);
      } else {
        roots.push(idx);
      }
    }
    const buildNode = (idx) => {
      const item = view.items[idx];
      const slotId = `slot-${idx}`;
      components.push({ id: slotId, component: "Column", children: [] });
      const kids = children.get(item.itemId);
      const nodeChildren = [slotId];
      if (kids?.length) {
        const kidsId = `kids-${idx}`;
        const kidNodeIds = kids.map(buildNode);
        components.push({ id: kidsId, component: "Column", children: kidNodeIds });
        nodeChildren.push(kidsId);
      }
      const nodeId = `node-${idx}`;
      components.push({ id: nodeId, component: "Column", children: nodeChildren });
      return nodeId;
    };
    for (const rootIdx of roots) itemIds.push(buildNode(rootIdx));
  } else {
    for (let idx = 0; idx < view.items.length; idx += 1) {
      const slotId = `slot-${idx}`;
      components.push({ id: slotId, component: "Column", children: [] });
      itemIds.push(slotId);
    }
  }
  components.push(
    { id: "items", component: "Column", children: itemIds },
    { id: "batch", component: "Column", children: [] },
    { id: "outcome", component: "Column", children: [] },
    { id: "receipt", component: "Column", children: [] },
    { id: "rating", component: "Column", children: [] },
    { id: "root", component: "Column", children: ["items", "batch", "outcome", "receipt", "rating"] },
  );
  return surfaceMsg("fb-layout", components);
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
    if (entry.response.pick === null) {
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
  if (item.kind !== "component") {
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
  if (Array.isArray(entry.response.pickr) && entry.response.pickr.length > 0) {
    const count = entry.response.pickr.length;
    const lines = entry.response.pickr.map((mark) => {
      const meaning = mark.meaning ? ` (${mark.meaning})` : "";
      const note = mark.comment ? `\n  ${mark.comment}` : "";
      return `${mark.rating}\u2605${meaning} ${mark.path}${note}`;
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
  components.push({ id: `${p}-owner`, component: "Column", children: ownerKids, ...ext({ [A2UI_CHAT_ROLE]: "owner" }) });

  return [`${p}-agent`, `${p}-owner`];
}

function buildPastRoundSurface(v, item, entry, { frames, surfaceId, hasValidFrames, index }) {
  const components = [];
  const chunks = [];
  const ids = appendPastRound(components, chunks, v, item, entry, { frames, prefix: "", hasValidFrames, index });
  components.push({ id: "root", component: "Column", children: ids });
  return { messages: surfaceMsg(surfaceId, components), chunks, round: entry.round };
}

/** Build the A2UI messages (and optional overflow/chunk sub-surfaces) for one Feedback item. */
export function itemMessages(v, item, index, { draft, locked = false, frames = "", openCount = 1, zoomState = {} } = {}) {
  const surfaceId = `fb-item-${index}`;
  const hasValidFrames = FEEDBACK_FRAME_BASE.test(frames);

  if (item.status === "settled" || item.status === "skipped") {
    const rootChildren = [];
    const components = [];
    if (item.branchLabel) {
      components.push({ id: "branch", component: "Text", text: item.branchLabel, ...ext({ [A2UI_DISPLAY]: "pill-accent" }) });
      rootChildren.push("branch");
    }
    const rowKids = ["status-pill", "title"];
    components.push(
      {
        id: "status-pill",
        component: "Text",
        text: item.status === "settled" ? "Settled" : "Set aside",
        ...ext({ [A2UI_DISPLAY]: item.status === "settled" ? "pill-ok" : "pill" }),
      },
      { id: "title", component: "Text", text: item.title, variant: "h3" },
    );
    if (item.status === "settled" && item.settledAnswer) {
      components.push({ id: "settled-answer", component: "Text", text: item.settledAnswer });
      rowKids.push("settled-answer");
    }
    components.push({ id: "settled-row", component: "Row", align: "center", children: rowKids });
    rootChildren.push("settled-row");
    if (item.summary) {
      components.push({ id: "summary", component: "Text", text: item.summary, variant: "caption" });
      rootChildren.push("summary");
    }
    components.push({ id: "root", component: "Column", children: rootChildren });
    return { messages: surfaceMsg(surfaceId, components), chunks: [], pastSurfaces: [], zoomTargets: [] };
  }

  const build = (inlinePastRounds) => {
    const components = [];
    const chunks = [];
    const pastSurfaces = [];
    const zoomTargets = [];
    const dataModel = {};
    const rootChildren = [];

    if (item.branchLabel) {
      components.push({ id: "branch", component: "Text", text: item.branchLabel, ...ext({ [A2UI_DISPLAY]: "pill-accent" }) });
      rootChildren.push("branch");
    }

    const pastRounds = Array.isArray(item.rounds) ? item.rounds : [];
    const hasRounds = pastRounds.length > 0;
    const currentRound = pastRounds.length + 1;
    const answered = Boolean(item.response);
    const activeDraft = draft ?? { pick: null, comment: "", includeBatch: false };
    const validation = itemValidation(item, activeDraft);

    // Header
    const badgeIds = ["kind-pill"];
    components.push({ id: "kind-pill", component: "Text", text: KIND_LABELS[item.kind] || item.kind, ...ext({ [A2UI_DISPLAY]: "pill-accent" }) });
    if (hasRounds) {
      components.push({ id: "round-pill", component: "Text", text: `Round ${currentRound}`, ...ext({ [A2UI_DISPLAY]: "pill-accent" }) });
      badgeIds.push("round-pill");
    }
    if (answered) {
      const decTone = item.response.decision === "another-round" ? "pill-warn" : "pill-ok";
      components.push({ id: "state-pill", component: "Text", text: DECISION_LABELS[item.response.decision] || item.response.decision, ...ext({ [A2UI_DISPLAY]: decTone }) });
    } else if (pendingFor(v, item.itemId)) {
      components.push({ id: "state-pill", component: "Text", text: "Expanding...", ...ext({ [A2UI_DISPLAY]: "pill-accent" }) });
    } else {
      components.push({ id: "state-pill", component: "Text", text: "Open", ...ext({ [A2UI_DISPLAY]: "pill-warn" }) });
    }
    badgeIds.push("state-pill");

    const headKids = ["badges", "title"];
    components.push(
      { id: "badges", component: "Row", align: "center", children: badgeIds },
      { id: "title", component: "Text", text: item.title, variant: "h2" },
    );
    if (item.summary) {
      components.push({ id: "summary", component: "Text", text: item.summary, variant: "caption" });
      headKids.push("summary");
    }
    components.push({ id: "head", component: "Column", children: headKids });
    rootChildren.push("head");

    // Thread: past rounds (oldest first) + current round agent message + (owner reply bubble OR composer)
    const threadChildren = [];
    if (hasRounds) {
      if (inlinePastRounds) {
        for (const entry of pastRounds) {
          threadChildren.push(...appendPastRound(components, chunks, v, item, entry, { frames, prefix: "", hasValidFrames, index }));
        }
      } else {
        components.push({ id: "past-rounds", component: "Column", children: [] });
        threadChildren.push("past-rounds");
        for (const entry of pastRounds) {
          pastSurfaces.push(buildPastRoundSurface(v, item, entry, {
            frames,
            surfaceId: `fb-r-${index}-${entry.round}`,
            hasValidFrames,
            index,
          }));
        }
      }
    }

    // Current round agent message
    const currHeadKids = ["curr-meta"];
    const currMetaKids = ["curr-round-pill", "curr-time"];
    components.push(
      {
        id: "curr-round-pill",
        component: "Text",
        text: `Round ${currentRound}`,
        ...ext({ [A2UI_DISPLAY]: hasRounds ? "pill-accent" : "pill" }),
      },
      {
        id: "curr-time",
        component: "Text",
        text: `${answered ? "Answered" : hasRounds ? "Current round" : "Ready"} · ${localTime(item.roundAt ?? v.createdAt)}`,
        variant: "caption",
      },
      { id: "curr-meta", component: "Row", align: "center", children: currMetaKids },
    );

    const currBodyKids = [];
    if (item.kind === "component") {
      if (item.preview?.format === "html" && hasValidFrames) {
        const storageName = `feedback:${v.workflow}:component`;
        const zLevel = normalizeZoom(zoomState[storageName]);
        dataModel.previewZoom = `${Math.round(zLevel * 100)}%`;
        const zRow = zoomControls("preview", "preview", "previewZoom", components);
        currHeadKids.push(zRow);
        zoomTargets.push({ key: "preview", wrapId: "preview-wrap", prefix: "preview", percentKey: "previewZoom", storageName, label: item.title });
      }
      if (item.explanation) {
        components.push({ id: "explanation", component: "Text", text: item.explanation });
        currBodyKids.push("explanation");
      }
      if (item.preview) {
        if (item.preview.format === "html" && hasValidFrames) {
          const src = `${frames}/${v.sessionId}/${encodeURIComponent(item.itemId)}/preview`;
          components.push(
            { id: "preview-frame", component: "WalkrFrame", label: shortLabel(item.title), frame: src, ...ext({ [A2UI_PICKR]: true }) },
            { id: "preview-wrap", component: "Column", children: ["preview-frame"], ...frameHeight(item.preview) },
          );
          currBodyKids.push("preview-wrap");
        } else if (item.preview.format !== "html") {
          components.push({ id: "preview-stage", component: "Column", children: [] });
          currBodyKids.push("preview-stage");
        }
        components.push({ id: "preview-pickr", component: "Column", children: [] });
        currBodyKids.push("preview-pickr");
      }
    } else {
      if (item.prompt) {
        components.push({ id: "prompt", component: "Text", text: item.prompt });
        currBodyKids.push("prompt");
      }
      if (item.explanation) {
        components.push({ id: "explanation", component: "Text", text: item.explanation });
        currBodyKids.push("explanation");
      }
      const activePick = answered ? (item.response.pick ?? CUSTOM_PICK) : activeDraft.pick;
      dataModel.pick = activePick ? [activePick] : [];
      dataModel.pickLocked = answered || locked;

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
          const ovBarKids = [`ov-lbl-${optIdx}`];
          components.push({ id: `ov-lbl-${optIdx}`, component: "Text", text: "Concept overview", variant: "caption" });
          const ovKids = [`ov-bar-${optIdx}`];
          if (opt.overview.format === "html" && hasValidFrames) {
            const storageName = `feedback:${v.workflow}:overview`;
            const zLevel = normalizeZoom(zoomState[storageName]);
            const percentKey = `ovZoom${optIdx}`;
            dataModel[percentKey] = `${Math.round(zLevel * 100)}%`;
            const zRow = zoomControls(`ov${optIdx}`, `ov-${optIdx}`, percentKey, components);
            ovBarKids.push(zRow);
            zoomTargets.push({
              key: `ov-${optIdx}`,
              wrapId: `ov-wrap-${optIdx}`,
              prefix: `ov${optIdx}`,
              percentKey,
              storageName,
              label: `${opt.label} concept overview`,
            });
            const src = `${frames}/${v.sessionId}/${encodeURIComponent(item.itemId)}/${encodeURIComponent(opt.optionId)}`;
            components.push(
              { id: `ov-frame-${optIdx}`, component: "WalkrFrame", label: shortLabel(`${opt.label} concept overview`), frame: src },
              { id: `ov-wrap-${optIdx}`, component: "Column", children: [`ov-frame-${optIdx}`], ...frameHeight(opt.overview) },
            );
            ovKids.push(`ov-wrap-${optIdx}`);
          } else if (opt.overview.format !== "html") {
            if (opt.overview.content.length <= CHUNK_CHARS) {
              components.push({ id: `ov-text-${optIdx}`, component: "Text", text: opt.overview.content, ...ext({ [A2UI_DISPLAY]: "code" }) });
              ovKids.push(`ov-text-${optIdx}`);
            } else {
              components.push({ id: `ov-chunks-${optIdx}`, component: "Column", children: [] });
              ovKids.push(`ov-chunks-${optIdx}`);
              chunks.push({ slotId: `ov-chunks-${optIdx}`, surfaces: textChunkSurfaces(`fb-ov-${index}-${optIdx}`, opt.overview.content, "code") });
            }
          }
          components.push(
            { id: `ov-bar-${optIdx}`, component: "Row", justify: "spaceBetween", align: "center", children: ovBarKids },
            { id: `ov-box-${optIdx}`, component: "Column", children: ovKids },
          );
          bodyKids.push(`ov-box-${optIdx}`);
        }
        if (!answered && opt.expandable && !opt.expanded) {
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
      currBodyKids.push("pick");

      if (!answered && unexpanded.length > 0) {
        const itemPending = pendingFor(v, item.itemId);
        dataModel.canExpandAll = !locked && !itemPending;
        const countLabel = unexpanded.length === 1
          ? `Expand ${unexpanded[0].label}`
          : `Expand options ${unexpanded.map((o) => item.options.indexOf(o) + 1).join(" & ")}`;
        components.push(
          ...checkButton(
            "expand-all",
            itemPending ? "Worker is expanding options..." : countLabel,
            "default",
            "expand",
            "canExpandAll",
            { optionIds: unexpanded.map((o) => o.optionId) },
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
        currBodyKids.push("expand-bar");
      }
    }

    components.push(
      { id: "curr-head", component: "Row", justify: "spaceBetween", align: "center", children: currHeadKids },
      { id: "curr-body", component: "Column", children: currBodyKids },
      { id: "curr-agent", component: "Column", children: ["curr-head", "curr-body"], ...ext({ [A2UI_CHAT_ROLE]: "agent" }) },
    );
    threadChildren.push("curr-agent");

    if (answered) {
      const decTone = item.response.decision === "another-round" ? "pill-warn" : "pill-ok";
      const ownerHeadKids = ["curr-decision"];
      components.push({
        id: "curr-decision",
        component: "Text",
        text: DECISION_LABELS[item.response.decision] || item.response.decision,
        ...ext({ [A2UI_DISPLAY]: decTone }),
      });
      if (item.kind !== "component") {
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
      components.push({ id: "curr-owner", component: "Column", children: ownerKids, ...ext({ [A2UI_CHAT_ROLE]: "owner" }) });
      threadChildren.push("curr-owner");
    } else {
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

      const multiActionable = openCount > 1 || v.items.filter((entry) => entry.status === "open").length > 1;
      if (item.kind === "component" && multiActionable) {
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

      // Action buttons at bottom right: secondary ("Another round") left of primary ("Accept" / "Submit") at far right.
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
      threadChildren.push("composer");
    }

    // A settled item (a saved Accept or Submit) folds its thread: the head stays, and the fold opens for reference.
    // An item that waits for another round stays open.
    let threadFold = {};
    if (answered && item.response.decision !== "another-round") {
      const picked = Array.isArray(item.options) ? item.options.find((opt) => opt.optionId === item.response.pick) : null;
      const answer = picked ? picked.label : (item.response.comment || "").trim();
      const decision = DECISION_LABELS[item.response.decision] || item.response.decision;
      threadFold = ext({ walkr_fold: shortLabel(answer ? `${decision}: ${answer}` : `${decision} - show the details`) });
    }
    components.push(
      { id: "thread", component: "Column", children: threadChildren, ...threadFold },
      { id: "root", component: "Column", children: [...rootChildren, "thread"] },
    );
    return { messages: surfaceMsg(surfaceId, components, dataModel), chunks, pastSurfaces, zoomTargets, componentCount: components.length };
  };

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

/** Build the rating fold surface (`fb-rating`). */
export function ratingMessages({ summary = "", rating = null, readout = "", note = "", locked = false, canSave = false } = {}) {
  const components = [
    {
      id: "stars",
      component: "Slider",
      label: "Rate this session",
      min: RATING_MIN,
      max: RATING_MAX,
      steps: RATING_MAX - RATING_MIN,
      value: pathRef("rating"),
      ...ext({ walkr_stars: true, [A2UI_READ_ONLY]: pathRef("locked") }),
    },
    { id: "readout", component: "Text", text: pathRef("readout"), variant: "caption" },
    { id: "score", component: "Row", justify: "spaceBetween", align: "center", children: ["stars", "readout"] },
    {
      id: "rate-note",
      component: "TextField",
      label: "Rating note",
      variant: "longText",
      value: pathRef("note"),
      placeholder: "Optional. What was good or bad in this feedback session?",
      ...ext({
        [A2UI_HIDE_LABEL]: true,
        [A2UI_MAX_LENGTH]: 2000,
        [A2UI_READ_ONLY]: pathRef("locked"),
      }),
    },
    ...checkButton("rate-save", "Save rating", "primary", "rate", "canSave"),
    { id: "rate-bar", component: "Row", justify: "end", align: "center", children: ["rate-save"] },
    { id: "rate-composer", component: "Column", children: ["rate-note", "rate-bar"], ...ext({ [A2UI_COMPOSER]: true }) },
    { id: "root", component: "Column", children: ["score", "rate-composer"], ...ext({ walkr_fold: pathRef("summary") }) },
  ];
  return surfaceMsg("fb-rating", components, { summary, rating, readout, note, locked, canSave });
}

/** Pure helper that returns every A2UI message list built for a Feedback session view (used for inspection and probes). */
export function feedbackSurfaceMessages(view, { drafts = {}, batchNote = "", locked = false, frames = "", ratingDraft = null, ratingNote = "" } = {}) {
  const openItems = view.items.filter((item) => item.status === "open" && !item.response);
  const surfaces = [];
  surfaces.push(layoutMessages(view));
  for (const [idx, item] of view.items.entries()) {
    const built = itemMessages(view, item, idx, {
      draft: drafts[item.itemId] ?? { pick: null, comment: "", includeBatch: false },
      locked,
      frames,
      openCount: openItems.length,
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
      if (batchIncluded(item, drafts[item.itemId] ?? { pick: null, comment: "", includeBatch: false })) readyCount += 1;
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
  const savedRating = view.rating?.value ?? null;
  const activeRating = ratingDraft ?? savedRating;
  surfaces.push(ratingMessages({
    summary: `Rate this session · ${starsLabel(savedRating)}`,
    rating: activeRating,
    readout: ratingDraft && ratingDraft !== savedRating ? `${starsLabel(ratingDraft)}, not saved` : starsLabel(savedRating),
    note: ratingNote,
    locked,
    canSave: !locked && isRating(activeRating) && !(activeRating === savedRating && !ratingNote.trim()),
  }));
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

/**
 * Mount and manage the Feedback workspace inside `#feedbackWork` using A2UI surfaces only.
 * Calls `actions.expand`, `actions.respond`, and `actions.rate` — never writes directly to HTTP without going through
 * the page controller so pending/retry recovery and busy locking stay unified.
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
  let ratingDraft = null;
  let ratingNote = "";
  let lastSavedRatingAt = "";
  let currentLocked = false;
  let currentFrames = "";
  let closed = false;

  let layoutHost = null;
  let itemHosts = []; // [{ itemId, key, host, subHosts, zoomLevels }]
  let batchHost = null;
  let outcomeHost = null;
  let outcomeSubHosts = [];
  let outcomeKey = "";
  let receiptHost = null;
  let ratingHost = null;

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
      const currentRound = (item.rounds?.length ?? 0) + 1;
      if (item.response || (d.round !== undefined && d.round !== currentRound)) {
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

  function releaseItemHosts() {
    if (itemHosts.length) actions.pickrClear?.();
    for (const entry of itemHosts.splice(0)) {
      for (const sub of entry.subHosts) sub.close();
      entry.host.close();
    }
  }

  function releaseOutcome() {
    for (const sub of outcomeSubHosts.splice(0)) sub.close();
    outcomeHost?.close();
    outcomeHost = null;
    outcomeKey = "";
  }

  function releaseAll() {
    releaseItemHosts();
    batchHost?.close();
    batchHost = null;
    releaseOutcome();
    receiptHost?.close();
    receiptHost = null;
    ratingHost?.close();
    ratingHost = null;
    layoutHost?.close();
    layoutHost = null;
    layoutKey = "";
    container.replaceChildren();
  }

  function clear() {
    releaseAll();
    currentSession = "";
    view = null;
    drafts = Object.create(null);
    batchNote = "";
    ratingDraft = null;
    ratingNote = "";
    lastSavedRatingAt = "";
  }

  function readZoomState(v) {
    const state = {};
    const store = storage();
    // A concept overview starts at 100% in each page load: only the component preview keeps its level.
    for (const kind of ["component"]) {
      const name = `feedback:${v.workflow}:${kind}`;
      try { state[name] = normalizeZoom(store?.getItem(ZOOM_KEY + name)); } catch { state[name] = 1; }
    }
    return state;
  }

  function applyZoomControls(node, target, level) {
    const wrap = part(node, target.wrapId);
    const percent = `${Math.round(level * 100)}%`;
    if (wrap) wrap.dataset.zoom = percent;
    const zoomGroup = part(node, `${target.prefix}-zoom`);
    if (zoomGroup) {
      zoomGroup.setAttribute("role", "group");
      zoomGroup.setAttribute("aria-label", `Zoom of the ${target.label}`);
    }
    const labels = [
      ["out", `Zoom out the ${target.label}`],
      ["reset", `Show the ${target.label} at 100%`],
      ["in", `Zoom in the ${target.label}`],
      ["full", `Show the ${target.label} at the smallest zoom`],
    ];
    for (const [suffix, title] of labels) {
      const btn = part(node, `${target.prefix}-z-${suffix}`);
      if (!btn) continue;
      btn.title = title;
      btn.setAttribute("aria-label", title);
      if (suffix === "reset") btn.setAttribute("aria-pressed", String(level === 1));
      else btn.disabled = suffix === "in" ? level === 1 : level === ZOOM_LEVELS[0];
    }
  }

  function refreshItemState(entry, item) {
    if (item.status !== "open") return;
    if (item.response) {
      if (item.kind !== "component") entry.host.set({ pickLocked: true });
      return;
    }
    const d = getDraft(item.itemId);
    const val = itemValidation(item, d);
    const patch = {
      locked: currentLocked,
      hint: val.hint,
      canPrimary: !currentLocked && val.canPrimary,
      canRevise: !currentLocked && val.canRevise,
    };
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
    entry.host.set(patch);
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
              const item = view.items.find((it) => it.itemId === entry.itemId);
              if (!item || item.status !== "open" || item.response) continue;
              const reset = { comment: "" };
              if (item.kind === "component") reset.includeBatch = false;
              else reset.pick = [];
              entry.host.set(reset);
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
  }

  function refreshRatingState() {
    if (!view || !layoutHost) return;
    const ratingSlot = part(layoutHost.node, "rating");
    if (!ratingSlot) return;
    const savedRating = view.rating?.value ?? null;
    const active = ratingDraft ?? savedRating;
    const model = {
      summary: `Rate this session · ${starsLabel(savedRating)}`,
      rating: active,
      readout: ratingDraft && ratingDraft !== savedRating ? `${starsLabel(ratingDraft)}, not saved` : starsLabel(savedRating),
      note: ratingNote,
      locked: currentLocked,
      canSave: !currentLocked && isRating(active) && !(active === savedRating && !ratingNote.trim()),
    };
    if (!ratingHost) {
      ratingHost = mount(doc, ratingSlot, ratingMessages(model), {
        onChange({ path, value }) {
          if (path === "/rating") ratingDraft = value;
          else if (path === "/note") ratingNote = typeof value === "string" ? value : "";
          refreshRatingState();
        },
        onAction({ action }) {
          if (action.name !== "rate" || !view || currentLocked) return;
          const val = ratingDraft ?? view.rating?.value ?? null;
          if (!isRating(val)) return;
          actions.rate(view.sessionId, val, ratingNote.trim() || undefined);
        },
      });
    } else {
      ratingHost.set(model);
    }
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
  }

  function itemSignature(v, item, frames) {
    return JSON.stringify([
      v.sessionId,
      item,
      pendingFor(v, item.itemId),
      (item.options ?? []).map((opt) => pendingFor(v, item.itemId, opt.optionId)),
      frames,
    ]);
  }

  function renderPreviewBlocks(parent, item, index, subHosts) {
    const runs = doc.createElement("div");
    runs.className = `fb-preview-blocks a2-reading format-${item.preview.format}`;
    parent.append(runs);
    let blockIdx = 0;
    renderTextBlocks(doc, runs, item.preview.content, (target, _block, slice) => {
      const prefix = `fb-c-${index}-${blockIdx++}`;
      for (const messages of textChunkSurfaces(prefix, slice, null)) subHosts.push(mount(doc, target, messages));
    }, "preview");
    return runs;
  }

  function mountItem(v, item, idx, slot, openCount) {
    const existing = itemHosts[idx];
    const prevOpenFolds = existing
      ? new Set([...existing.host.node.querySelectorAll("details[data-a2ui-id]")].filter((el) => el.open).map((el) => el.dataset.a2uiId))
      : new Set();
    const prevFocus = existing ? focusOf(doc, existing.host.node) : null;
    if (existing) {
      actions.pickrDetach?.(existing.itemId);
      for (const sub of existing.subHosts) sub.close();
      existing.host.close();
    }

    const zoomState = readZoomState(v);
    const built = itemMessages(v, item, idx, {
      draft: getDraft(item.itemId),
      locked: currentLocked,
      frames: currentFrames,
      openCount,
      zoomState,
    });
    const zoomLevels = new Map();
    for (const z of built.zoomTargets) zoomLevels.set(z.key, normalizeZoom(zoomState[z.storageName]));
    const subHosts = [];
    const entry = { itemId: item.itemId, key: itemSignature(v, item, currentFrames), host: null, subHosts, zoomLevels };

    entry.host = mount(doc, slot, built.messages, {
      onChange({ path, value }) {
        if (!view) return;
        const liveItem = view.items.find((it) => it.itemId === item.itemId);
        if (!liveItem || liveItem.response) return;
        const d = getDraft(item.itemId);
        d.round = (liveItem.rounds?.length ?? 0) + 1;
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
        if (action.name === "zoom") {
          const target = built.zoomTargets.find((z) => z.key === action.context?.target);
          if (!target) return;
          const cur = zoomLevels.get(target.key) ?? 1;
          const at = ZOOM_LEVELS.indexOf(cur);
          const step = action.context.step;
          const next = step === "reset"
            ? 1
            : step === "full"
              ? ZOOM_LEVELS[0]
              : ZOOM_LEVELS[Math.max(0, Math.min(at + (step === "in" ? 1 : -1), ZOOM_LEVELS.length - 1))];
          zoomLevels.set(target.key, next);
          entry.host.set({ [target.percentKey]: `${Math.round(next * 100)}%` });
          applyZoomControls(entry.host.node, target, next);
          if (target.key === "preview") { try { storage()?.setItem(ZOOM_KEY + target.storageName, String(next)); } catch {} }
          if (target.key === "preview") actions.pickrLayout?.();
          return;
        }
        if (currentLocked || liveItem.response) return;
        if (action.name === "expand") {
          const optionIds = Array.isArray(action.context?.optionIds) ? action.context.optionIds : [];
          if (optionIds.length) actions.expand(view.sessionId, liveItem.itemId, optionIds);
          return;
        }
        if (action.name === "respond") {
          const decision = action.context?.decision;
          if (!decision) return;
          const payload = makeResponsePayload(liveItem, getDraft(liveItem.itemId), decision);
          actions.respond(view.sessionId, [payload]);
        }
      },
    });

    entry.host.node.dataset.item = item.itemId;
    entry.host.node.dataset.kind = item.kind;
    entry.host.node.dataset.status = item.status;
    if (item.response) entry.host.node.dataset.answered = "true";
    const incNode = part(entry.host.node, "include");
    if (incNode) incNode.hidden = openCount <= 1;

    for (const ch of built.chunks) {
      const target = part(entry.host.node, ch.slotId);
      if (target) for (const msg of ch.surfaces) subHosts.push(mount(doc, target, msg));
    }
    if (built.pastSurfaces.length) {
      const pastSlot = part(entry.host.node, "past-rounds");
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

    for (const z of built.zoomTargets) applyZoomControls(entry.host.node, z, zoomLevels.get(z.key) ?? 1);
    if (item.status === "open" && item.kind === "component" && item.preview) {
      const foot = part(entry.host.node, "preview-pickr");
      const editable = !item.response;
      if (item.preview.format === "html" && FEEDBACK_FRAME_BASE.test(currentFrames)) {
        const frame = part(entry.host.node, "preview-frame");
        const wrap = part(entry.host.node, "preview-wrap");
        if (frame && wrap) {
          const frameUrl = `${currentFrames}/${v.sessionId}/${encodeURIComponent(item.itemId)}/preview`;
          actions.pickrAttach?.({
            optionId: item.itemId,
            label: item.title,
            frame,
            frameUrl,
            stage: wrap,
            zoom: { get level() { return zoomLevels.get("preview") ?? 1; } },
            foot,
            editable,
          });
        }
      } else if (item.preview.format !== "html") {
        const stageEl = part(entry.host.node, "preview-stage");
        if (stageEl) {
          const containerEl = renderPreviewBlocks(stageEl, item, idx, subHosts);
          actions.pickrAttach?.({
            optionId: item.itemId,
            label: item.title,
            container: containerEl,
            stage: stageEl,
            foot,
            editable,
          });
        }
      }
    }
    for (const foldId of prevOpenFolds) {
      const fold = part(entry.host.node, foldId);
      if (fold && fold.tagName === "DETAILS") fold.open = true;
    }
    refocus(entry.host.node, prevFocus);
    itemHosts[idx] = entry;
  }

  function render({ view: nextView, locked = false, frames = "" }) {
    if (closed || !nextView) return;
    currentLocked = locked;
    currentFrames = frames;
    if (nextView.sessionId !== currentSession) {
      releaseAll();
      currentSession = nextView.sessionId;
      ratingDraft = null;
      ratingNote = "";
      lastSavedRatingAt = nextView.rating?.at ?? "";
      loadDrafts(currentSession);
    } else if ((nextView.rating?.at ?? "") !== lastSavedRatingAt) {
      ratingDraft = null;
      ratingNote = "";
      lastSavedRatingAt = nextView.rating?.at ?? "";
    }
    clearSubmittedDrafts(nextView);
    view = nextView;

    const nextLayoutKey = JSON.stringify([
      nextView.sessionId,
      nextView.layout,
      nextView.items.map((item) => [item.itemId, item.parentId ?? null]),
    ]);
    if (nextLayoutKey !== layoutKey || !layoutHost) {
      releaseAll();
      layoutKey = nextLayoutKey;
      layoutHost = mount(doc, container, layoutMessages(nextView));
      layoutHost.node.dataset.layout = nextView.layout;
    }

    const openCount = nextView.items.filter((item) => item.status === "open" && !item.response).length;
    for (const [idx, item] of nextView.items.entries()) {
      const sig = itemSignature(nextView, item, frames);
      const existing = itemHosts[idx];
      if (!existing || existing.itemId !== item.itemId || existing.key !== sig) {
        const slot = part(layoutHost.node, `slot-${idx}`);
        if (slot) mountItem(nextView, item, idx, slot, openCount);
      } else {
        refreshItemState(existing, item);
      }
    }

    refreshBatchState();
    refreshOutcomeState();
    refreshReceiptState();
    refreshRatingState();
  }

  function getPickrMarks(itemId) {
    if (!view) return [];
    const item = view.items.find((it) => it.itemId === itemId);
    if (!item || item.kind !== "component" || !item.preview) return [];
    if (item.response) return Array.isArray(item.response.pickr) ? item.response.pickr : [];
    return getDraft(itemId).pickr ?? [];
  }

  function setPickrMark(itemId, mark) {
    if (!view || currentLocked) return { ok: false };
    const item = view.items.find((it) => it.itemId === itemId);
    if (!item || item.status !== "open" || item.response || item.kind !== "component" || !item.preview) return { ok: false };
    const d = getDraft(itemId);
    d.round = (item.rounds?.length ?? 0) + 1;
    const list = (d.pickr ??= []);
    const idx = list.findIndex((entry) => entry.path === mark.path);
    if (idx < 0 && list.length >= PICKR_LIMITS.marks) {
      return { ok: false, error: `At most ${PICKR_LIMITS.marks} Pickr marks are allowed on one item.` };
    }
    const clean = {
      component: mark.component,
      path: mark.path,
      rating: mark.rating,
      comment: mark.comment ?? "",
      text: mark.text ?? "",
    };
    if (idx >= 0) list[idx] = clean;
    else list.push(clean);
    saveDrafts();
    const hostEntry = itemHosts.find((entry) => entry?.itemId === itemId);
    if (hostEntry) refreshItemState(hostEntry, item);
    refreshBatchState();
    return { ok: true };
  }

  function removePickrMark(itemId, pathText) {
    if (!view || currentLocked || !pathText) return false;
    const item = view.items.find((it) => it.itemId === itemId);
    if (!item || item.status !== "open" || item.response || item.kind !== "component") return false;
    const d = getDraft(itemId);
    const list = d.pickr ?? [];
    const next = list.filter((entry) => entry.path !== pathText);
    if (next.length === list.length) return false;
    d.pickr = next;
    saveDrafts();
    const hostEntry = itemHosts.find((entry) => entry?.itemId === itemId);
    if (hostEntry) refreshItemState(hostEntry, item);
    refreshBatchState();
    return true;
  }

  return {
    render,
    clear,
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
    },
  };
}
