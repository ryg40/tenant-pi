// Browser owner-rail client for the Chatr inbox (#owner-rail-slot).
// Opens at most one /chat/rail/ws socket per inbox page (loopback or tailnet only; never on publicOrigin),
// validates every incoming A2UI frame via Walkr's checkA2uiMessages() in chat-rail-state.js, renders valid
// owner-tasks:* surfaces with Walkr's createA2uiHost(), and preserves unsent typed text per (surfaceId, walkr_draftKey).
// Phone rule: sending a Button action never drops a draft because the proxy can drop stale presses silently.
import { A2UI_LIMITS, A2UI_VERSION, createA2uiHost } from "./a2ui.js";
import {
  MAX_DRAFTS,
  STREAM_LIMITS,
  createRailStore,
  draftKeyOf,
  readAt,
  utf8Bytes,
} from "./chat-rail-state.js";

const RECONNECT_FIRST_MS = 1000;
const RECONNECT_MAX_MS = 30000;
const HEALTHY_MS = 15000;
const LOGIN_CHECK_MS = 4000;
const CONNECTING_DELAY_MS = 2000;

const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

const cssEscape = (value) => (typeof CSS !== "undefined" && typeof CSS.escape === "function"
  ? CSS.escape(value)
  : String(value).replace(/["\\]/g, "\\$&"));

const countOpenRows = (surfaces) => {
  let count = 0;
  for (const surface of surfaces) {
    const left = surface.components.get("left");
    if (left && Array.isArray(left.children)) {
      for (const id of left.children) {
        if (typeof id === "string" && id.startsWith("open_text_")) count += 1;
      }
    }
  }
  return count;
};

// opts.onDraftChange(hasDraft) runs when an owner row gains or loses typed text that is not sent (store.hasActiveDraft()).
export function mountOwnerRail(slot, { onDraftChange = null } = {}) {
  if (!slot || slot.dataset.railEnabled !== "true") return null;
  const wsPath = slot.dataset.railWs || "/chat/rail/ws";
  // The producer host (config key ownerRailHostName), shown as text on each owner row; empty shows no label.
  const hostLabel = slot.dataset.railHost || "";

  const statusBar = el("div", "owner-rail-status");
  statusBar.setAttribute("role", "status");
  const statusLabel = el("span", "owner-rail-label", "Owner tasks: none");
  const statusCount = el("span", "count-chip owner-rail-count", "0");
  statusCount.hidden = true;
  statusBar.append(statusLabel, statusCount);

  const capNotice = el("p", "owner-rail-notice owner-rail-cap-notice", "More owner rows on the desktop");
  capNotice.setAttribute("role", "status");
  capNotice.hidden = true;

  const renderedSurfaces = new Set();
  const store = createRailStore({
    log: (line) => console.warn(line),
  });

  let socket = null;
  let stopped = false;
  let connecting = true;
  let showConnecting = false;
  let connectingTimer = null;
  let lastStable = { label: "Owner tasks: none", count: "", quietCount: false, hasSurfaces: false };
  let noReplay = false;
  let sessionEnded = false;
  let actionNote = "";
  let maxFrameBytes = STREAM_LIMITS.actionBytes;
  let backoffMs = RECONNECT_FIRST_MS;
  let reconnectTimer = null;
  let loginAbort = null;
  let connectGen = 0;
  let suppressChange = false;
  let hadDraft = false;

  // Call after each store change: an input, a socket frame, a reset.
  const noteDraftChange = () => {
    const has = store.hasActiveDraft();
    if (has === hadDraft) return;
    hadDraft = has;
    try {
      onDraftChange?.(has);
    } catch (err) {
      console.warn("owner-rail: onDraftChange failed:", err);
    }
  };

  const beginConnecting = () => {
    connecting = true;
    if (connectingTimer === null && !showConnecting && !stopped && !sessionEnded) {
      connectingTimer = setTimeout(() => {
        connectingTimer = null;
        if (connecting && !stopped && !sessionEnded) {
          showConnecting = true;
          syncVisibility();
        }
      }, CONNECTING_DELAY_MS);
    }
  };

  const endConnecting = () => {
    clearTimeout(connectingTimer);
    connectingTimer = null;
    connecting = false;
    showConnecting = false;
  };

  const syncVisibility = () => {
    const live = store.list();
    const surfaceCount = live.length;
    const openCount = countOpenRows(live);

    let label = "Owner tasks: none";
    let count = "";
    let quietCount = false;
    let hasSurfaces = false;
    let tone = "";
    let state = "ready";

    if (sessionEnded) {
      label = "Session ended. Reload to sign in again.";
      tone = "warn";
      state = "ended";
    } else if (connecting && showConnecting) {
      label = "Owner tasks: connecting...";
      tone = "quiet";
      state = "connecting";
      if (surfaceCount > 0) {
        hasSurfaces = true;
        if (openCount > 0) {
          count = String(openCount);
          quietCount = false;
        } else {
          count = String(surfaceCount);
          quietCount = true;
        }
      }
    } else if (actionNote) {
      label = actionNote;
      tone = "warn";
      state = "warn";
    } else if (noReplay && surfaceCount === 0) {
      label = "Open on the desktop to see the current rows";
      tone = "warn";
      state = "no-replay";
    } else if (surfaceCount > 0) {
      hasSurfaces = true;
      if (openCount > 0) {
        label = "Open owner rows";
        count = String(openCount);
        quietCount = false;
      } else {
        label = "Owner tasks";
        count = String(surfaceCount);
        quietCount = true;
      }
      if (!connecting) {
        lastStable = { label, count, quietCount, hasSurfaces };
      }
    } else if (!connecting) {
      label = "Owner tasks: none";
      lastStable = { label, count: "", quietCount: false, hasSurfaces: false };
    } else {
      ({ label, count, quietCount, hasSurfaces } = lastStable);
    }

    statusLabel.textContent = label;
    statusBar.title = label;
    statusCount.hidden = !count;
    if (count) {
      statusCount.textContent = count;
      statusCount.classList.toggle("quiet", quietCount);
    }
    statusBar.dataset.state = state;
    statusBar.classList.toggle("is-connecting", state === "connecting");
    if (hasSurfaces) statusBar.dataset.hasSurfaces = "true";
    else delete statusBar.dataset.hasSurfaces;
    if (tone) statusBar.dataset.tone = tone;
    else delete statusBar.dataset.tone;

    host.element.hidden = surfaceCount === 0;
    capNotice.hidden = !store.hasCappedSurfaces();
    slot.hidden = false;
  };

  const surfaceSection = (surfaceId) => host.element.querySelector(
    `[data-a2ui-surface="${cssEscape(surfaceId)}"]`,
  );

  const clearFieldNotices = (surfaceId) => {
    const section = surfaceSection(surfaceId);
    if (!section) return;
    for (const node of section.querySelectorAll(".owner-rail-field-note")) node.remove();
  };

  const showFieldNotice = (surfaceId, componentId, message) => {
    const section = surfaceSection(surfaceId);
    if (!section) return;
    const fieldNode = section.querySelector(`[data-a2ui-id="${cssEscape(componentId)}"]`);
    if (!fieldNode) return;
    let note = fieldNode.querySelector(".owner-rail-field-note");
    if (!note) {
      note = el("p", "owner-rail-field-note");
      note.setAttribute("role", "status");
      fieldNode.append(note);
    }
    note.textContent = message;
  };

  const annotateSurfaceDom = (surfaceId) => {
    const surface = store.getSurface(surfaceId);
    const section = surfaceSection(surfaceId);
    if (!surface || !section) return;
    for (const comp of surface.components.values()) {
      const node = section.querySelector(`[data-a2ui-id="${cssEscape(comp.id)}"]`);
      if (!node) continue;
      const dKey = draftKeyOf(comp);
      if (dKey !== null) node.dataset.draftKey = dKey;
      const role = comp["@metadata"]?.extensions?.owner_rail_role;
      if (typeof role === "string" && role) node.dataset.railRole = role;
    }
    // A structural draw replaces the row content, so each draw adds the host label again: in the row header, or at the
    // top of the row when it has no header.
    if (hostLabel) {
      const head = section.querySelector('[data-a2ui-id="header"]') || section;
      if (!head.querySelector(":scope > .owner-rail-host")) {
        const label = el("span", "owner-rail-host", hostLabel);
        label.title = `Owner row from ${hostLabel}`;
        if (head === section) section.prepend(label);
        else head.append(label);
      }
    }
  };

  const syncFocusedInputValue = (surfaceId) => {
    const surface = store.getSurface(surfaceId);
    const section = surfaceSection(surfaceId);
    if (!surface || !section) return;
    const active = document.activeElement;
    if (!active || !section.contains(active) || (active.tagName !== "INPUT" && active.tagName !== "TEXTAREA")) {
      return;
    }
    const fieldNode = active.closest("[data-a2ui-id]");
    const compId = fieldNode?.dataset.a2uiId;
    const comp = compId ? surface.components.get(compId) : null;
    const path = comp?.value && typeof comp.value === "object" && typeof comp.value["@path"] === "string"
      ? (comp.value["@path"].startsWith("/") ? comp.value["@path"] : `/${comp.value["@path"]}`)
      : null;
    if (path === null) return;
    const expected = readAt(surface.data, path);
    const nextText = expected === undefined || expected === null ? "" : String(expected);
    if (active.value !== nextText) {
      active.value = nextText;
    }
  };

  const captureFocus = (surfaceId) => {
    const section = surfaceSection(surfaceId);
    if (!section) return null;
    const active = document.activeElement;
    if (!active || !section.contains(active) || (active.tagName !== "INPUT" && active.tagName !== "TEXTAREA")) {
      return null;
    }
    const fieldNode = active.closest("[data-a2ui-id]");
    return {
      componentId: fieldNode?.dataset.a2uiId || null,
      draftKey: fieldNode?.dataset.draftKey || null,
      value: active.value,
      start: typeof active.selectionStart === "number" ? active.selectionStart : null,
      end: typeof active.selectionEnd === "number" ? active.selectionEnd : null,
    };
  };

  const restoreFocus = (surfaceId, focusInfo) => {
    if (!focusInfo) return;
    const section = surfaceSection(surfaceId);
    if (!section) return;
    let targetField = null;
    if (focusInfo.draftKey && focusInfo.componentId) {
      targetField = section.querySelector(
        `[data-a2ui-id="${cssEscape(focusInfo.componentId)}"][data-draft-key="${cssEscape(focusInfo.draftKey)}"]`,
      );
    }
    if (!targetField && focusInfo.draftKey) {
      targetField = section.querySelector(`[data-draft-key="${cssEscape(focusInfo.draftKey)}"]`);
    }
    if (!targetField && !focusInfo.draftKey && focusInfo.componentId) {
      targetField = section.querySelector(`[data-a2ui-id="${cssEscape(focusInfo.componentId)}"]`);
    }
    const input = targetField?.querySelector("input, textarea");
    if (!input || input.readOnly || input.disabled) return;
    input.focus({ preventScroll: true });
    if (input.value === focusInfo.value && focusInfo.start !== null && focusInfo.end !== null) {
      try {
        input.setSelectionRange(focusInfo.start, focusInfo.end);
      } catch {
        // Ignore selection errors on unsupported input types.
      }
    }
  };

  const syncSurfaceToHost = (surfaceId, structural) => {
    const surface = store.getSurface(surfaceId);
    if (!surface) {
      if (renderedSurfaces.has(surfaceId)) {
        host.apply([{ version: A2UI_VERSION, deleteSurface: { surfaceId } }]);
        renderedSurfaces.delete(surfaceId);
      }
      return;
    }
    const focusInfo = structural ? captureFocus(surfaceId) : null;
    const spec = store.viewSpec(surfaceId);
    const alreadyDrawn = renderedSurfaces.has(surfaceId);

    suppressChange = true;
    try {
      if (!alreadyDrawn || structural) {
        const deleteMsg = { version: A2UI_VERSION, deleteSurface: { surfaceId } };
        const createMsg = {
          version: A2UI_VERSION,
          createSurface: {
            surfaceId: spec.surfaceId,
            catalogId: spec.catalogId,
            components: spec.components,
            dataModel: spec.dataModel,
          },
        };
        const batch = alreadyDrawn ? [deleteMsg, createMsg] : [createMsg];
        if (utf8Bytes(JSON.stringify(batch)) <= A2UI_LIMITS.bytes) {
          const res = host.apply(batch);
          if (!res.ok) {
            console.warn(`owner-rail: host draw failed for ${surfaceId}:`, res.errors);
            return;
          }
        } else {
          const emptyCreate = {
            version: A2UI_VERSION,
            createSurface: {
              surfaceId: spec.surfaceId,
              catalogId: spec.catalogId,
              components: spec.components,
              dataModel: {},
            },
          };
          const first = host.apply(alreadyDrawn ? [deleteMsg, emptyCreate] : [emptyCreate]);
          if (!first.ok) {
            console.warn(`owner-rail: host draw failed for ${surfaceId}:`, first.errors);
            return;
          }
          const second = host.apply([{
            version: A2UI_VERSION,
            updateDataModel: { surfaceId, path: "", value: spec.dataModel },
          }]);
          if (!second.ok) {
            console.warn(`owner-rail: host data sync failed for ${surfaceId}:`, second.errors);
          }
        }
        renderedSurfaces.add(surfaceId);
        annotateSurfaceDom(surfaceId);
        restoreFocus(surfaceId, focusInfo);
      } else {
        const res = host.apply([{
          version: A2UI_VERSION,
          updateDataModel: { surfaceId, path: "", value: spec.dataModel },
        }]);
        if (!res.ok) {
          console.warn(`owner-rail: host update failed for ${surfaceId}:`, res.errors);
          return;
        }
        syncFocusedInputValue(surfaceId);
      }
    } finally {
      suppressChange = false;
    }
  };

  const clearAll = () => {
    store.reset();
    for (const sid of [...renderedSurfaces]) {
      host.apply([{ version: A2UI_VERSION, deleteSurface: { surfaceId: sid } }]);
    }
    renderedSurfaces.clear();
    noteDraftChange();
  };

  const host = createA2uiHost(document, {
    onChange({ surfaceId, path, value }) {
      if (suppressChange) return;
      const result = store.writeInputByPath(surfaceId, path, value);
      if (result.reverted) {
        syncSurfaceToHost(surfaceId, false);
        if (result.reason === "draft_limit" && result.componentId) {
          showFieldNotice(
            surfaceId,
            result.componentId,
            `Draft limit (${MAX_DRAFTS}) reached. Finish another row (after it updates) or reload the page.`,
          );
        }
      } else {
        clearFieldNotices(surfaceId);
      }
      noteDraftChange();
    },
    onAction(actionMessage) {
      if (!socket || socket.readyState !== WebSocket.OPEN) {
        actionNote = "Not connected to owner tasks yet.";
        syncVisibility();
        return;
      }
      const raw = JSON.stringify(actionMessage);
      const bytes = utf8Bytes(raw);
      if (bytes > maxFrameBytes) {
        console.warn(`owner-rail: action frame too large (${bytes} > ${maxFrameBytes} bytes)`);
        actionNote = `Action is too large (${bytes} bytes, limit ${maxFrameBytes}).`;
        syncVisibility();
        return;
      }
      actionNote = "";
      try {
        socket.send(raw);
      } catch {
        actionNote = "Could not send action to owner tasks.";
        syncVisibility();
        return;
      }
      // Phone rule: never drop a draft on WebSocket.send(); the proxy can silently reject stale revisions, so the
      // draft stays (detached when its field disappears) until reset, surface delete, covering write, or eviction.
      syncVisibility();
    },
  });

  host.element.hidden = true;
  slot.replaceChildren(statusBar, host.element, capNotice);

  const cancelReconnect = () => {
    connectGen += 1;
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
    if (loginAbort) {
      loginAbort.abort();
      loginAbort = null;
    }
  };

  const checkLoggedOut = async (controller) => {
    const timer = setTimeout(() => controller.abort(), LOGIN_CHECK_MS);
    try {
      const response = await fetch("/api/login", { cache: "no-store", signal: controller.signal });
      return response.status === 401;
    } catch {
      return false;
    } finally {
      clearTimeout(timer);
      if (loginAbort === controller) loginAbort = null;
    }
  };

  const scheduleReconnect = () => {
    cancelReconnect();
    if (stopped || sessionEnded) return;
    const gen = connectGen;
    const wait = backoffMs;
    backoffMs = Math.min(backoffMs * 2, RECONNECT_MAX_MS);
    reconnectTimer = setTimeout(async () => {
      reconnectTimer = null;
      if (stopped || sessionEnded || gen !== connectGen || socket !== null) return;
      const controller = new AbortController();
      loginAbort = controller;
      const out = await checkLoggedOut(controller);
      if (stopped || sessionEnded || gen !== connectGen || socket !== null) return;
      if (out) {
        sessionEnded = true;
        endConnecting();
        syncVisibility();
        return;
      }
      connect();
    }, wait);
  };

  const connect = () => {
    if (stopped || sessionEnded) return;
    cancelReconnect();
    beginConnecting();
    syncVisibility();
    if (socket) {
      const old = socket;
      socket = null;
      try {
        old.close(1000);
      } catch {
        // Ignore close error.
      }
    }
    const scheme = location.protocol === "https:" ? "wss:" : "ws:";
    let ws;
    try {
      ws = new WebSocket(`${scheme}//${location.host}${wsPath}`);
    } catch {
      beginConnecting();
      syncVisibility();
      scheduleReconnect();
      return;
    }
    socket = ws;
    let openedAt = null;
    let closedReason = null;

    ws.addEventListener("open", () => {
      if (socket !== ws) return;
      openedAt = Date.now();
    });

    ws.addEventListener("message", (event) => {
      if (socket !== ws || typeof event.data !== "string") return;
      let parsed = null;
      try {
        parsed = JSON.parse(event.data);
      } catch {
        console.warn("owner-rail: dropped non-JSON frame");
        return;
      }
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)
          && typeof parsed.type === "string" && parsed.type.startsWith("servr.")) {
        if (parsed.type === "servr.hello") {
          const limit = parsed.limits?.frame_bytes;
          if (typeof limit === "number" && Number.isFinite(limit) && limit > 0) {
            maxFrameBytes = limit;
          }
          return;
        }
        if (parsed.type === "servr.rail") {
          const state = parsed.state;
          if (state === "reset") {
            clearAll();
            noReplay = false;
            actionNote = "";
            syncVisibility();
          } else if (state === "reconnecting") {
            beginConnecting();
            syncVisibility();
          } else if (state === "connected") {
            endConnecting();
            actionNote = "";
            syncVisibility();
          } else if (state === "no-replay") {
            noReplay = true;
            syncVisibility();
          }
          return;
        }
        if (parsed.type === "servr.closed") {
          closedReason = typeof parsed.reason === "string" ? parsed.reason : "unknown";
          return;
        }
        return;
      }

      const applied = store.applyFrame(event.data);
      if (!applied.ok) {
        if (applied.surfaceCapped) syncVisibility();
        return;
      }
      noteDraftChange();
      if (applied.created.length > 0) noReplay = false;
      endConnecting();
      actionNote = "";
      for (const sid of applied.changed) {
        syncSurfaceToHost(sid, applied.structural.includes(sid));
      }
      syncVisibility();
    });

    ws.addEventListener("close", () => {
      if (socket !== ws) return;
      socket = null;
      clearAll();
      noReplay = false;
      actionNote = "";
      if (stopped) {
        endConnecting();
        syncVisibility();
        return;
      }
      if (closedReason === "session_end") {
        sessionEnded = true;
        endConnecting();
        syncVisibility();
        return;
      }
      if (openedAt !== null && Date.now() - openedAt >= HEALTHY_MS) {
        backoffMs = RECONNECT_FIRST_MS;
      }
      beginConnecting();
      syncVisibility();
      scheduleReconnect();
    });
  };

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !stopped && !sessionEnded && socket === null && reconnectTimer !== null) {
      backoffMs = RECONNECT_FIRST_MS;
      connect();
    }
  });

  const controller = {
    hasDraft: () => store.hasActiveDraft(),
    start() {
      stopped = false;
      if (!sessionEnded && socket === null) {
        backoffMs = RECONNECT_FIRST_MS;
        connect();
      }
    },
    stop() {
      stopped = true;
      cancelReconnect();
      endConnecting();
      if (socket) {
        const old = socket;
        socket = null;
        try {
          old.close(1000);
        } catch {
          // Ignore close error.
        }
      }
      clearAll();
    },
  };

  connect();
  return controller;
}
