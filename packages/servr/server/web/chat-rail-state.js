// Pure A2UI v1.0 surface store and `walkr_draftKey` draft manager for the owner-rail in Chatr.
// Zero DOM dependencies: loaded both by `chat-rail.js` in the browser and directly by Node tests.
// Validates every incoming frame with Walkr's `checkA2uiMessages()` before mutating any state.
//
// Phone draft rule (differs from desktop): the phone has no proof that the producer accepted a Button press (the proxy
// can silently drop stale revisions), so sending a Button action never drops a draft. A keyed draft stays (detached
// when its field disappears) until `reset`, a `deleteSurface` without a same-frame `createSurface`, a covering
// non-root `updateDataModel` at any loaded binding's path (reachable or hidden), or eviction at MAX_DRAFTS (32).
import {
  A2UI_BASIC_CATALOG,
  A2UI_DRAFT_KEY,
  A2UI_DRAW,
  A2UI_LIMITS,
  A2UI_MAX_LENGTH,
  A2UI_READ_ONLY,
  A2UI_VERSION,
  checkA2uiMessages,
} from "./a2ui.js";

export const OWNER_RAIL_PREFIX = "owner-tasks:";
export const MAX_DRAFTS = 32;
const MAX_CAPPED_TRACKED = 64;
export const STREAM_LIMITS = Object.freeze({
  surfaces: 8,
  modelBytes: 64 * 1024,
  modelDepth: 32,
  actionBytes: 16 * 1024,
});

const UNSAFE_STEPS = new Set(["__proto__", "constructor", "prototype"]);
const INDEX = /^(?:0|[1-9][0-9]*)$/;
const ID_RE = /^[A-Za-z0-9_.:-]{1,64}$/;
const ENCODER = new TextEncoder();

export const utf8Bytes = (text) => ENCODER.encode(String(text)).length;

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const stepsOf = (pointer) => (pointer === "" ? [] : pointer.slice(1).split("/").map((s) => s.replaceAll("~1", "/").replaceAll("~0", "~")));
const stepCount = (pointer) => (pointer === "" ? 0 : pointer.split("/").length - 1);
const sameValue = (a, b) => a === b
  || (a !== null && b !== null && typeof a === "object" && typeof b === "object" && JSON.stringify(a) === JSON.stringify(b));

const defaultLog = (line) => {
  if (typeof console?.warn === "function") console.warn(line);
};

const absolute = (path) => {
  const raw = String(path ?? "");
  return raw === "" || raw.startsWith("/") ? raw : `/${raw}`;
};

const boundPath = (value) => (isObject(value) && typeof value["@path"] === "string" ? absolute(value["@path"]) : null);

export const covers = (outer, inner) => outer === "" || inner === outer || inner.startsWith(`${outer}/`);
const pathsOverlap = (a, b) => covers(a, b) || covers(b, a);

export function resolve(data, pointer) {
  const steps = stepsOf(pointer);
  const unsafe = steps.find((step) => UNSAFE_STEPS.has(step));
  if (unsafe !== undefined) return { error: `path step "${unsafe}" is not allowed` };
  let parent = null;
  let key = null;
  let value = data;
  for (const step of steps) {
    if (value === null || typeof value !== "object") return { parent: null, key: null, value: undefined };
    if (Array.isArray(value) && !(INDEX.test(step) && Number(step) <= A2UI_DRAW.index)) {
      return { error: `invalid array index "${step}"` };
    }
    parent = value;
    key = Array.isArray(value) ? Number(step) : step;
    value = Object.hasOwn(parent, step) ? parent[step] : undefined;
  }
  return { parent, key, value };
}

export const readAt = (data, pointer) => {
  const at = resolve(data, pointer);
  return at.error ? undefined : at.value;
};

function writeAt(root, pointer, value) {
  const steps = stepsOf(pointer);
  if (steps.length === 0) return "write requires a path below the root";
  const checked = resolve(root, pointer);
  if (checked.error) return checked.error;
  let node = root;
  for (let i = 0; i < steps.length; i += 1) {
    const step = steps[i];
    const last = i === steps.length - 1;
    if (UNSAFE_STEPS.has(step)) return `path step "${step}" is not allowed`;
    if (Array.isArray(node)) {
      if (!INDEX.test(step)) return `invalid array index "${step}"`;
      const idx = Number(step);
      if (idx > A2UI_DRAW.index || idx > node.length) return `array index ${idx} out of range`;
    }
    if (!last) {
      const next = Object.hasOwn(node, step) ? node[step] : undefined;
      node = next !== null && typeof next === "object" ? next : {};
    }
  }
  node = root;
  for (const step of steps.slice(0, -1)) {
    // Direct guard in the write loop for CodeQL js/prototype-polluting-assignment.
    if (step === "__proto__" || step === "constructor" || step === "prototype") {
      return `path step "${step}" is not allowed`;
    }
    if (!Object.hasOwn(node, step) || node[step] === null || typeof node[step] !== "object") {
      node[step] = {};
    }
    node = node[step];
  }
  const last = steps[steps.length - 1];
  if (last === "__proto__" || last === "constructor" || last === "prototype") {
    return `path step "${last}" is not allowed`;
  }
  node[last] = value;
  return null;
}

function removeAt(root, pointer) {
  const at = resolve(root, pointer);
  if (at.error) return at.error;
  if (at.value === undefined || at.parent === null) return null;
  if (Array.isArray(at.parent)) at.parent.splice(at.key, 1);
  else delete at.parent[at.key];
  return null;
}

const tooDeep = (value, room) => value !== null && typeof value === "object"
  && Object.values(value).some((item) => room === 0 || tooDeep(item, room - 1));

function modelOver(data, limits) {
  if (tooDeep(data, limits.modelDepth)) return `data model deeper than ${limits.modelDepth} levels`;
  const bytes = utf8Bytes(JSON.stringify(data));
  return bytes > limits.modelBytes ? `data model exceeds ${limits.modelBytes} bytes` : null;
}

function tryWritePath(data, pointer, value, limits) {
  if (stepCount(pointer) > limits.modelDepth) return { ok: false, reason: `path deeper than ${limits.modelDepth} steps` };
  const copy = structuredClone(data);
  const err = writeAt(copy, pointer, value);
  if (err) return { ok: false, reason: err };
  const over = modelOver(copy, limits);
  return over ? { ok: false, reason: over } : { ok: true, data: copy };
}

export const draftKeyOf = (component) => {
  if (!component || component.component !== "TextField" || component.variant === "number") return null;
  const key = component["@metadata"]?.extensions?.[A2UI_DRAFT_KEY];
  return typeof key === "string" && key.length > 0 ? key : null;
};

function isReadOnly(data, component) {
  const value = component?.["@metadata"]?.extensions?.[A2UI_READ_ONLY];
  if (value === true) return true;
  const path = boundPath(value);
  if (path !== null) {
    const at = resolve(data, path);
    return Boolean(at.error) || at.value === true;
  }
  return false;
}

function selectedTabChild(component, data, tabs) {
  if (!Array.isArray(component.tabs)) return null;
  const list = component.tabs.filter(isObject);
  if (list.length === 0) return null;
  const active = component["@metadata"]?.extensions?.walkr_activeTab;
  const bound = boundPath(active);
  const value = bound !== null ? readAt(data, bound) : (tabs?.get(component.id) ?? 0);
  const selected = Number.isInteger(value) && value >= 0 && value < list.length ? value : 0;
  const child = list[selected]?.child;
  return typeof child === "string" && ID_RE.test(child) ? child : null;
}

function reachableChildIds(component, data, tabs) {
  if (!isObject(component)) return [];
  if (component.component === "Tabs") {
    const child = selectedTabChild(component, data, tabs);
    return child ? [child] : [];
  }
  const ids = [];
  if (component.component === "Card" || component.component === "Button") ids.push(component.child);
  else if (Array.isArray(component.children)) ids.push(...component.children);
  return ids.filter((id) => typeof id === "string" && ID_RE.test(id));
}

function reachableTextFields(components, data, tabs) {
  const byKey = new Map();
  const fields = [];
  if (!components.has("root")) return { byKey, fields };
  const seen = new Set();
  const stack = ["root"];
  while (stack.length > 0) {
    const id = stack.pop();
    if (seen.has(id)) continue;
    seen.add(id);
    const component = components.get(id);
    if (!component) continue;
    if (component.component === "TextField") {
      const path = boundPath(component.value);
      if (path !== null) {
        const key = draftKeyOf(component);
        fields.push({ component, path, key });
        if (key !== null) {
          let list = byKey.get(key);
          if (!list) {
            list = [];
            byKey.set(key, list);
          }
          list.push({ component, path });
        }
      }
    }
    const ids = reachableChildIds(component, data, tabs);
    for (let i = ids.length - 1; i >= 0; i -= 1) stack.push(ids[i]);
  }
  return { byKey, fields };
}

function allBoundTextFields(components) {
  const byKey = new Map();
  for (const component of components.values()) {
    if (component.component !== "TextField") continue;
    const path = boundPath(component.value);
    if (path === null) continue;
    const key = draftKeyOf(component);
    if (key === null) continue;
    let list = byKey.get(key);
    if (!list) {
      list = [];
      byKey.set(key, list);
    }
    list.push({ component, path });
  }
  return byKey;
}

function overlayFields(components, baseData, tabs) {
  const { byKey, fields } = reachableTextFields(components, baseData, tabs);
  const editableByKey = new Map();
  const blockedIds = new Set();
  for (const [key, list] of byKey) {
    const editable = list.filter(({ component }) => !isReadOnly(baseData, component));
    if (editable.length === 0) continue;
    const allowed = editable.length === 1
      && !fields.some((other) => other.component !== editable[0].component && pathsOverlap(editable[0].path, other.path));
    if (allowed) editableByKey.set(key, editable[0]);
    else for (const { component } of editable) blockedIds.add(component.id);
  }
  return { byKey, editableByKey, blockedIds, fields };
}

function normalizeInputValue(component, value) {
  if (component.component === "TextField") {
    if (component.variant === "number") {
      return { ok: true, value };
    }
    let next = String(value ?? "");
    const limit = component["@metadata"]?.extensions?.[A2UI_MAX_LENGTH];
    if (Number.isInteger(limit) && next.length > limit) next = next.slice(0, limit);
    return { ok: true, value: next };
  }
  return { ok: true, value };
}

// The value that an untouched field shows for the producer data, to tell an owner edit from a producer fill.
function producerInputValue(component, data, path) {
  const value = readAt(data, path);
  return component.variant === "number" ? (value ?? "") : normalizeInputValue(component, value).value;
}

// Eviction order at MAX_DRAFTS (32): oldest detached draft first, then oldest reachable non-overlaid draft.
// When all 32 drafts are reachable and overlaid, returns null so the caller refuses the new keystroke.
function pickEvictionVictim(drafts, byKey, editableByKey) {
  const pickOldest = (pred) => {
    let bestKey = null;
    let bestSeq = Infinity;
    for (const [k, entry] of drafts) {
      if (!pred(k, entry)) continue;
      if (entry.seq < bestSeq) {
        bestSeq = entry.seq;
        bestKey = k;
      }
    }
    return bestKey;
  };
  return pickOldest((k) => !byKey.has(k))
    ?? pickOldest((k) => !editableByKey.has(k));
}

function buildOverlay(surface, baseData, drafts, keylessEdits, limits, { log = null, strict = false } = {}) {
  const { byKey, editableByKey, blockedIds, fields } = overlayFields(surface.components, baseData, surface.tabs);
  const allBound = drafts.size > 0 ? allBoundTextFields(surface.components) : null;
  if (drafts.size === 0 && keylessEdits.size === 0) {
    return { ok: true, data: baseData, kept: new Map(), keptKeyless: new Map(), blockedIds, activeDraft: false };
  }
  const kept = new Map();
  let shown = baseData;
  // True when a kept draft sits in an editable, reachable field and differs from the producer value there.
  // A detached draft, or text equal to the producer value, is no unsent owner input.
  let activeDraft = false;
  const noteDraft = (component, path, value) => {
    if (!activeDraft && !sameValue(value, producerInputValue(component, baseData, path))) activeDraft = true;
  };
  for (const [key, entry] of drafts) {
    const listed = byKey.get(key) ?? allBound.get(key);
    const rememberedPath = listed
      ? (listed.some((item) => item.path === entry.path) ? entry.path : listed[0].path)
      : entry.path;
    const editable = editableByKey.get(key);
    if (!editable) {
      kept.set(key, { text: entry.text, seq: entry.seq, path: rememberedPath });
      continue;
    }
    const { component, path } = editable;
    const checked = normalizeInputValue(component, entry.text);
    if (!checked.ok) continue;
    if (stepCount(path) > limits.modelDepth) {
      if (strict) return { ok: false };
      log?.(`owner-rail: dropped draft "${key}" on ${surface.id}: path deeper than ${limits.modelDepth}`);
      continue;
    }
    if (sameValue(readAt(shown, path), checked.value)) {
      kept.set(key, { text: checked.value, seq: entry.seq, path });
      noteDraft(component, path, checked.value);
      continue;
    }
    const written = tryWritePath(shown, path, checked.value, limits);
    if (written.ok) {
      shown = written.data;
      kept.set(key, { text: checked.value, seq: entry.seq, path });
      noteDraft(component, path, checked.value);
    } else {
      if (strict) return { ok: false };
      log?.(`owner-rail: dropped draft "${key}" on ${surface.id}: ${written.reason}`);
    }
  }
  const keptKeyless = new Map();
  if (keylessEdits.size > 0) {
    const keylessById = new Map();
    for (const item of fields) {
      if (item.key === null && !isReadOnly(baseData, item.component)) {
        keylessById.set(item.component.id, item);
      }
    }
    for (const [cid, entry] of keylessEdits) {
      const target = keylessById.get(cid);
      if (!target || target.path !== entry.path) continue;
      const checked = normalizeInputValue(target.component, entry.value);
      if (!checked.ok) continue;
      if (stepCount(target.path) > limits.modelDepth) {
        if (strict) return { ok: false };
        continue;
      }
      if (sameValue(readAt(shown, target.path), checked.value)) {
        keptKeyless.set(cid, { path: target.path, value: checked.value });
        noteDraft(target.component, target.path, checked.value);
        continue;
      }
      const written = tryWritePath(shown, target.path, checked.value, limits);
      if (written.ok) {
        shown = written.data;
        keptKeyless.set(cid, { path: target.path, value: checked.value });
        noteDraft(target.component, target.path, checked.value);
      } else if (strict) {
        return { ok: false };
      }
    }
  }
  return { ok: true, data: shown, kept, keptKeyless, blockedIds, activeDraft };
}

function messageKindOf(msg) {
  if (!isObject(msg)) return null;
  for (const kind of ["createSurface", "updateComponents", "updateDataModel", "deleteSurface"]) {
    if (Object.hasOwn(msg, kind)) return kind;
  }
  return null;
}

function sameIdSet(a, b) {
  if (a.size !== b.size) return false;
  for (const id of a) if (!b.has(id)) return false;
  return true;
}

export function createRailStore({ limits = STREAM_LIMITS, log = defaultLog } = {}) {
  const surfaces = new Map();
  const cappedSurfaces = new Set();
  let cappedOverflow = false;
  let editSeq = 0;

  const emitLog = (message) => {
    try {
      log?.(message);
    } catch {
      // Never throw from logging.
    }
  };

  const applyOverlay = (surface) => {
    const prevBlocked = surface.blockedInputs;
    const built = buildOverlay(surface, surface.producerData, surface.unsent, surface.keylessEdits, limits, { log: emitLog });
    surface.unsent = built.kept;
    surface.keylessEdits = built.keptKeyless;
    surface.data = built.data;
    surface.blockedInputs = built.blockedIds;
    surface.hasActiveDraft = built.activeDraft;
    return !sameIdSet(prevBlocked, surface.blockedInputs);
  };

  const applyFrame = (rawFrame) => {
    if (typeof rawFrame !== "string") {
      emitLog("owner-rail: dropped non-text frame");
      return { ok: false, changed: [], created: [], structural: [], error: "Frame must be text." };
    }
    if (utf8Bytes(rawFrame) > A2UI_LIMITS.bytes) {
      emitLog(`owner-rail: dropped frame over ${A2UI_LIMITS.bytes} bytes`);
      return { ok: false, changed: [], created: [], structural: [], error: "Frame exceeds A2UI byte limit." };
    }
    let parsed;
    try {
      parsed = JSON.parse(rawFrame);
    } catch {
      emitLog("owner-rail: dropped invalid JSON frame");
      return { ok: false, changed: [], created: [], structural: [], error: "Invalid JSON." };
    }
    const list = Array.isArray(parsed) ? parsed : [parsed];
    for (const msg of list) {
      const kind = messageKindOf(msg);
      const sid = kind && isObject(msg[kind]) ? msg[kind].surfaceId : null;
      if (typeof sid !== "string" || !sid.startsWith(OWNER_RAIL_PREFIX) || sid.length <= OWNER_RAIL_PREFIX.length) {
        emitLog(`owner-rail: dropped frame with non-owner-tasks surfaceId "${String(sid ?? "")}"`);
        return { ok: false, changed: [], created: [], structural: [], error: "Invalid owner-tasks surfaceId." };
      }
    }
    const known = new Map();
    for (const [id, surface] of surfaces) {
      known.set(id, { components: surface.components, data: surface.producerData });
    }
    const checked = checkA2uiMessages(list, known);
    if (!checked.ok) {
      emitLog(`owner-rail: dropped invalid A2UI frame: ${checked.error}`);
      return { ok: false, changed: [], created: [], structural: [], error: checked.error };
    }

    // Stage all messages atomically before committing.
    const staged = new Map();
    let held = surfaces.size;
    for (const msg of checked.messages) {
      const kind = messageKindOf(msg);
      const body = msg[kind];
      const id = body.surfaceId;
      let now = staged.has(id) ? staged.get(id) : null;
      if (!now && surfaces.has(id)) {
        const live = surfaces.get(id);
        now = {
          live: true,
          fresh: false,
          structural: false,
          components: new Map(live.components),
          data: live.producerData,
          ownData: false,
          tabs: live.tabs,
          droppedKeys: new Set(),
          authoritativePaths: new Set(),
          clearKeyless: false,
          updatedComponentIds: new Set(),
        };
      }
      if (kind === "createSurface") {
        const wasLive = Boolean(now?.live);
        if (!wasLive && held >= limits.surfaces) {
          if (cappedSurfaces.size < MAX_CAPPED_TRACKED) cappedSurfaces.add(id);
          else cappedOverflow = true;
          emitLog(`owner-rail: dropped frame exceeding ${limits.surfaces} live surfaces`);
          return { ok: false, changed: [], created: [], structural: [], error: "Too many live surfaces.", surfaceCapped: true };
        }
        const comps = new Map((body.components ?? []).map((c) => [c.id, c]));
        const data = structuredClone(body.dataModel ?? {});
        const over = modelOver(data, limits);
        if (over) {
          emitLog(`owner-rail: dropped frame for ${id}: ${over}`);
          return { ok: false, changed: [], created: [], structural: [], error: over };
        }
        if (!wasLive) held += 1;
        staged.set(id, {
          live: true,
          fresh: true,
          structural: true,
          components: comps,
          data,
          ownData: true,
          tabs: new Map(),
          droppedKeys: now?.droppedKeys ? new Set(now.droppedKeys) : new Set(),
          authoritativePaths: now?.authoritativePaths ? new Set(now.authoritativePaths) : new Set(),
          clearKeyless: true,
          updatedComponentIds: new Set(),
        });
      } else if (kind === "deleteSurface") {
        if (now?.live) held -= 1;
        staged.set(id, {
          live: false,
          fresh: false,
          structural: true,
          droppedKeys: now?.droppedKeys ? new Set(now.droppedKeys) : new Set(),
          authoritativePaths: now?.authoritativePaths ? new Set(now.authoritativePaths) : new Set(),
          clearKeyless: true,
          updatedComponentIds: new Set(),
        });
      } else if (kind === "updateComponents") {
        const comps = new Map(now.components);
        const updatedComponentIds = new Set(now.updatedComponentIds);
        for (const c of body.components) {
          comps.set(c.id, c);
          updatedComponentIds.add(c.id);
        }
        staged.set(id, { ...now, structural: true, components: comps, updatedComponentIds });
      } else if (kind === "updateDataModel") {
        // Match Walkr's A2UI v1.0 semantics (a2ui.js:451-576): only absent/"" path is the root;
        // "/" addresses the empty-name member; absent value deletes, whereas literal null writes null.
        const pointer = body.path ?? "";
        if (stepCount(pointer) > limits.modelDepth) {
          emitLog(`owner-rail: dropped frame for ${id}: updateDataModel path too deep`);
          return { ok: false, changed: [], created: [], structural: [], error: "Data path too deep." };
        }
        const hasValue = Object.hasOwn(body, "value");
        let nextData;
        if (pointer === "") {
          if (hasValue && !isObject(body.value)) {
            emitLog(`owner-rail: dropped frame for ${id}: root data model must be an object`);
            return { ok: false, changed: [], created: [], structural: [], error: "Root data model must be an object." };
          }
          nextData = hasValue ? structuredClone(body.value) : {};
        } else {
          nextData = now.ownData ? now.data : structuredClone(now.data);
          const err = !hasValue
            ? removeAt(nextData, pointer)
            : writeAt(nextData, pointer, structuredClone(body.value));
          if (err) {
            emitLog(`owner-rail: dropped frame for ${id}: ${err}`);
            return { ok: false, changed: [], created: [], structural: [], error: err };
          }
        }
        const over = modelOver(nextData, limits);
        if (over) {
          emitLog(`owner-rail: dropped frame for ${id}: ${over}`);
          return { ok: false, changed: [], created: [], structural: [], error: over };
        }
        const droppedKeys = new Set(now.droppedKeys);
        const authoritativePaths = new Set(now.authoritativePaths);
        let clearKeyless = now.clearKeyless;
        if (pointer === "") {
          clearKeyless = true;
        } else {
          authoritativePaths.add(pointer);
          for (const [key, list] of allBoundTextFields(now.components)) {
            if (list.some(({ path }) => pathsOverlap(pointer, path))) droppedKeys.add(key);
          }
        }
        staged.set(id, {
          ...now,
          data: nextData,
          ownData: true,
          droppedKeys,
          authoritativePaths,
          clearKeyless,
        });
      }
    }

    // Commit staged changes.
    const changed = [];
    const created = [];
    const structural = [];
    for (const [id, next] of staged) {
      changed.push(id);
      if (!next.live) {
        surfaces.delete(id);
        cappedSurfaces.delete(id);
        structural.push(id);
        continue;
      }
      cappedSurfaces.delete(id);
      const prev = surfaces.get(id) ?? null;
      const surface = prev ?? {
        id,
        components: new Map(),
        producerData: {},
        data: {},
        unsent: new Map(),
        keylessEdits: new Map(),
        blockedInputs: new Set(),
        hasActiveDraft: false,
        tabs: new Map(),
      };
      if (next.fresh) created.push(id);
      const prior = prev?.unsent?.size ? new Map(prev.unsent) : new Map();
      const allBound = allBoundTextFields(next.components);
      if (prior.size > 0) {
        for (const key of next.droppedKeys) prior.delete(key);
        if (next.authoritativePaths.size > 0) {
          const pointers = [...next.authoritativePaths];
          const overlaps = (path) => pointers.some((pointer) => pathsOverlap(pointer, path));
          for (const [key, entry] of [...prior]) {
            const boundList = allBound.get(key);
            if (boundList) {
              if (boundList.some(({ path }) => overlaps(path))) prior.delete(key);
            } else if (entry.path !== null && overlaps(entry.path)) {
              prior.delete(key);
            }
          }
        }
      }
      const nextKeyless = next.clearKeyless ? new Map() : new Map(prev?.keylessEdits ?? []);
      if (nextKeyless.size > 0) {
        for (const cid of next.updatedComponentIds) nextKeyless.delete(cid);
        if (next.authoritativePaths.size > 0) {
          const pointers = [...next.authoritativePaths];
          const overlaps = (path) => pointers.some((pointer) => pathsOverlap(pointer, path));
          for (const [cid, entry] of [...nextKeyless]) {
            if (overlaps(entry.path)) nextKeyless.delete(cid);
          }
        }
      }
      surface.components = next.components;
      surface.producerData = next.data;
      surface.data = next.data;
      surface.tabs = next.tabs;
      surface.unsent = prior;
      surface.keylessEdits = nextKeyless;
      const blockedChanged = applyOverlay(surface);
      surfaces.set(id, surface);
      if (next.structural || blockedChanged) structural.push(id);
    }

    return { ok: true, changed, created, structural, error: null };
  };

  const writeInput = (surfaceId, componentId, value) => {
    const surface = surfaces.get(surfaceId);
    const component = surface?.components.get(componentId);
    if (!surface || !component) return { ok: false, changed: false, reverted: false };
    const path = boundPath(component.value);
    if (path === null || isReadOnly(surface.producerData, component)) {
      return { ok: false, changed: false, reverted: true };
    }
    const checked = normalizeInputValue(component, value);
    if (!checked.ok) return { ok: false, changed: false, reverted: true };
    const key = draftKeyOf(component);
    if (key !== null) {
      const { byKey, editableByKey } = overlayFields(surface.components, surface.producerData, surface.tabs);
      if (editableByKey.get(key)?.component !== component) {
        return { ok: false, changed: false, reverted: true };
      }
      const drafts = new Map(surface.unsent);
      let evicted = null;
      if (!drafts.has(key) && drafts.size >= MAX_DRAFTS) {
        evicted = pickEvictionVictim(drafts, byKey, editableByKey);
        if (evicted === null) {
          emitLog(`owner-rail: refused draft "${key}" on ${surface.id}: at most ${MAX_DRAFTS} drafts per surface`);
          return {
            ok: false,
            changed: false,
            reverted: true,
            reason: "draft_limit",
            limit: MAX_DRAFTS,
            componentId: component.id,
          };
        }
        drafts.delete(evicted);
      }
      const nextSeq = editSeq + 1;
      drafts.delete(key);
      drafts.set(key, { text: checked.value, seq: nextSeq, path });
      const built = buildOverlay(surface, surface.producerData, drafts, surface.keylessEdits, limits, { strict: true });
      if (!built.ok) return { ok: false, changed: false, reverted: true };
      editSeq = nextSeq;
      if (evicted !== null) {
        emitLog(`owner-rail: evicted draft "${evicted}" on ${surface.id}: at most ${MAX_DRAFTS} drafts per surface`);
      }
      surface.unsent = built.kept;
      surface.keylessEdits = built.keptKeyless;
      surface.data = built.data;
      surface.blockedInputs = built.blockedIds;
      surface.hasActiveDraft = built.activeDraft;
      return { ok: true, changed: true, reverted: false };
    }
    // Keyless TextField edits stay out of producerData so replacing the component with another binding never leaks them.
    const nextKeyless = new Map(surface.keylessEdits);
    nextKeyless.delete(componentId);
    nextKeyless.set(componentId, { path, value: checked.value });
    const built = buildOverlay(surface, surface.producerData, surface.unsent, nextKeyless, limits, { strict: true });
    if (!built.ok) return { ok: false, changed: false, reverted: true };
    surface.unsent = built.kept;
    surface.keylessEdits = built.keptKeyless;
    surface.data = built.data;
    surface.blockedInputs = built.blockedIds;
    surface.hasActiveDraft = built.activeDraft;
    return { ok: true, changed: true, reverted: false };
  };

  const writeInputByPath = (surfaceId, path, value) => {
    const surface = surfaces.get(surfaceId);
    if (!surface || typeof path !== "string") return { ok: false, changed: false, reverted: false };
    const { editableByKey, fields } = overlayFields(surface.components, surface.producerData, surface.tabs);
    for (const item of editableByKey.values()) {
      if (item.path === path) return writeInput(surfaceId, item.component.id, value);
    }
    for (const item of fields) {
      if (item.path === path && item.key === null) return writeInput(surfaceId, item.component.id, value);
    }
    // Non-TextField control (e.g. CheckBox, ChoicePicker, Slider) writing directly to producerData.
    const baseNext = tryWritePath(surface.producerData, path, value, limits);
    if (!baseNext.ok) return { ok: false, changed: false, reverted: true };
    const built = buildOverlay(surface, baseNext.data, surface.unsent, surface.keylessEdits, limits, { strict: true });
    if (!built.ok) return { ok: false, changed: false, reverted: true };
    surface.producerData = baseNext.data;
    surface.unsent = built.kept;
    surface.keylessEdits = built.keptKeyless;
    surface.data = built.data;
    surface.blockedInputs = built.blockedIds;
    surface.hasActiveDraft = built.activeDraft;
    return { ok: true, changed: true, reverted: false };
  };

  const viewSpec = (surfaceId) => {
    const surface = surfaces.get(surfaceId);
    if (!surface) return null;
    const components = [];
    for (const comp of surface.components.values()) {
      if (surface.blockedInputs.has(comp.id)) {
        const copy = structuredClone(comp);
        copy["@metadata"] = isObject(copy["@metadata"]) ? copy["@metadata"] : {};
        copy["@metadata"].extensions = isObject(copy["@metadata"].extensions) ? copy["@metadata"].extensions : {};
        copy["@metadata"].extensions[A2UI_READ_ONLY] = true;
        components.push(copy);
      } else {
        components.push(comp);
      }
    }
    return {
      surfaceId,
      catalogId: A2UI_BASIC_CATALOG,
      components,
      dataModel: structuredClone(surface.data),
    };
  };

  const getSurface = (surfaceId) => surfaces.get(surfaceId) ?? null;
  const list = () => [...surfaces.values()];
  const draftsOf = (surfaceId) => {
    const surface = surfaces.get(surfaceId);
    if (!surface) return new Map();
    return new Map([...surface.unsent.entries()].map(([k, v]) => [k, v.text]));
  };
  const hasCappedSurfaces = () => cappedOverflow || cappedSurfaces.size > 0;
  // True while a reachable owner-row field holds typed text that differs from the producer value (see buildOverlay).
  const hasActiveDraft = () => [...surfaces.values()].some((surface) => surface.hasActiveDraft);
  const reset = () => {
    surfaces.clear();
    cappedSurfaces.clear();
    cappedOverflow = false;
  };

  return {
    applyFrame,
    writeInput,
    writeInputByPath,
    viewSpec,
    getSurface,
    list,
    draftsOf,
    hasCappedSurfaces,
    hasActiveDraft,
    reset,
    version: A2UI_VERSION,
  };
}
