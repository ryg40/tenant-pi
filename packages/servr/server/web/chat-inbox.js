// Inbox script for /chat: mounts the owner-rail socket (#owner-rail-slot) when enabled, refreshes the list on tap,
// peeks each waiting pane whose row has a question slot (a chat and a bridge `kind` of `question` or null; servr renders
// `permission` and `auth` rows with a fixed badge and no slot) sequentially (one short WebSocket at a time, waiting for
// close before the next, retrying once on failure), renders Claude Code questions as answerable inline cards and Pi
// questions as read-only cards, and sends one `question.answer` on Send without retry loops. The list reloads by itself
// when the page comes back after at least 30 seconds hidden, and on a push tap (a message from the service worker),
// but never while an inline card holds an unsent choice or a send, an owner row holds typed text that is not sent, or an
// input has focus: then it reloads when that ends. A pull-down at the top of the list reloads the page too (chat.css);
// under the same rule the page sets data-chat-hold on the root, and then a pull does not reload. With the open queue
// (data-queue, chat-oldest.js), the page moves to the oldest open item under the same rule, and a reload by itself
// (the foreground, a push tap) asks the next page to move there too.
import { createQuestionCard } from "/static/chat-cards.js";
import { markSeek, mountOldest, revealItem } from "/static/chat-oldest.js";
import { mountPushControl } from "/static/chat-push.js";

const PEEK_TIMEOUT_MS = 3000;
const PEEK_CLOSE_WAIT_MS = 2500;
const PEEK_RETRY_DELAY_MS = 600;
const SEND_CONNECT_TIMEOUT_MS = 5000;
const SEND_ANSWER_TIMEOUT_MS = 45000;
const SEND_ANSWERED_SETTLE_MS = 1500;
const QUESTION_ANSWER_BYTES = 16 * 1024;
const RELOAD_AFTER_HIDDEN_MS = 30000;
const SVG = "http://www.w3.org/2000/svg";
const NEEDS = {
  question: "Waiting for your answer",
  permission: "Needs permission in terminal",
  auth: "Needs login in terminal",
};
const STATE_PILLS = {
  blocked: ["waiting", "Waiting"],
  working: ["working", "Working"],
  idle: ["idle", "Idle"],
  done: ["idle", "Done"],
  error: ["error", "Error"],
};

const ID_BASE = Array.from(crypto.getRandomValues(new Uint32Array(2)), (part) => part.toString(36)).join("");
let commandSeq = 0;
const nextCommandId = () => {
  commandSeq += 1;
  return `${ID_BASE}-q${commandSeq}`;
};

const text = (value) => (typeof value === "string" ? value : "");
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const refreshBtn = document.getElementById("inbox-refresh");
if (refreshBtn) {
  refreshBtn.addEventListener("click", () => location.reload());
}

let activeSocket = null;
let stopped = false;
const allowQuestionAnswer = document.getElementById("chat")?.dataset.allowQuestionAnswer !== "false";
let ownerRail = null;
let ownerRailLoading = false;
let ownerRailRetry = false;
let ownerRailAttempt = 0;

// Load the owner-rail chain (chat-rail.js, a2ui.js, chat-rail-state.js) after the list is drawn so the inbox stays
// usable before the rail arrives and if the import fails.
const loadOwnerRail = async () => {
  const slot = document.getElementById("owner-rail-slot");
  if (!slot || slot.dataset.railEnabled !== "true" || ownerRail || stopped) return;
  if (ownerRailLoading) {
    ownerRailRetry = true;
    return;
  }
  ownerRailLoading = true;
  ownerRailRetry = false;
  let failed = false;
  try {
    const mod = ownerRailAttempt === 0
      ? await import("/static/chat-rail.js")
      : await import(`/static/chat-rail.js?retry=${ownerRailAttempt}`);
    if (stopped || ownerRail) return;
    ownerRail = mod.mountOwnerRail(slot, {
      onDraftChange: (hasDraft) => {
        syncPullHold();
        if (!hasDraft) retryPendingReload();
      },
    });
  } catch (err) {
    failed = true;
    ownerRailAttempt += 1;
    console.error("owner-rail: failed to load:", err);
  } finally {
    const retry = ownerRailRetry;
    ownerRailLoading = false;
    ownerRailRetry = false;
    if (retry && failed && !ownerRail && !stopped) loadOwnerRail();
  }
};
const pushLine = document.getElementById("push-line");
const PUSH_LINES = {
  "host-off": "Notifications: off on this host",
  blocked: "Notifications: blocked in browser settings",
};
mountPushControl(document.getElementById("push-control"), {
  onState: (state) => {
    if (!pushLine) return;
    pushLine.textContent = PUSH_LINES[state] || "";
    pushLine.hidden = !pushLine.textContent;
  },
});

// Automatic list reload. Each inline card controller is kept to check for an unsent choice before a reload.
const inlineCards = new Set();
let sendsInFlight = 0;
let reloadPending = false;
let reloadSeek = false;
let reloadStarted = false;
// The open queue (chat-oldest.js), or null.
let oldest = null;
let hiddenSince = document.visibilityState === "hidden" ? Date.now() : null;

const hasUnsentChoice = () => {
  if (sendsInFlight > 0) return true;
  if (ownerRail?.hasDraft?.()) return true;
  if (document.activeElement?.matches?.("input, textarea, select, [contenteditable]")) return true;
  for (const card of inlineCards) {
    if (!card.element.isConnected) {
      inlineCards.delete(card);
      continue;
    }
    const phase = card.getState();
    if (phase === "sending") return true;
    if ((phase === "idle" || phase === "refused") && card.element.querySelector(".opt.picked")) return true;
  }
  return false;
};

// While the owner has an unsent choice, the page holds the pull (chat.css), so a pull-down does not reload.
// The hold follows each input of hasUnsentChoice when it changes: a pick (click), typed text (input), focus, an owner
// rail draft (onDraftChange), the start and the end of a send, and a new card. Focus moves after focusout, so that
// update waits one task.
const syncPullHold = () => {
  document.documentElement.toggleAttribute("data-chat-hold", hasUnsentChoice());
  oldest?.check();
};
document.addEventListener("click", syncPullHold);
document.addEventListener("input", syncPullHold);
document.addEventListener("focusin", syncPullHold);
document.addEventListener("focusout", () => setTimeout(syncPullHold, 0));

// The same plain GET of /chat as the reload button, held back while the owner has an unsent choice. With `seek`,
// the next page moves to the oldest open item (the mark is set only when the reload starts).
const reloadList = (seek = false) => {
  reloadSeek ||= seek;
  if (reloadStarted) return;
  if (hasUnsentChoice()) {
    reloadPending = true;
    return;
  }
  reloadPending = false;
  reloadStarted = true;
  if (reloadSeek) markSeek();
  location.reload();
};

const retryPendingReload = () => {
  if (reloadPending) setTimeout(reloadList, 0);
};
document.addEventListener("click", retryPendingReload);
document.addEventListener("focusout", retryPendingReload);

// True once when the page comes back after at least RELOAD_AFTER_HIDDEN_MS hidden.
const backAfterLongHide = () => {
  const since = hiddenSince;
  hiddenSince = null;
  return since !== null && Date.now() - since >= RELOAD_AFTER_HIDDEN_MS;
};

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") {
    hiddenSince ??= Date.now();
  } else if (backAfterLongHide()) {
    reloadList(true);
  }
});

// A push tap (the service worker): a fresh list, then the oldest open item.
navigator.serviceWorker?.addEventListener("message", (event) => {
  if (event.data?.type === "chat.oldest") reloadList(true);
});

window.addEventListener("pagehide", () => {
  hiddenSince ??= Date.now();
  stopped = true;
  ownerRail?.stop();
  if (activeSocket) {
    try {
      activeSocket.close(1000);
    } catch {
      // Ignore close errors on unload.
    }
    activeSocket = null;
  }
});

window.addEventListener("pageshow", (event) => {
  stopped = false;
  if (event.persisted && backAfterLongHide()) reloadList(true);
  if (reloadStarted) return;
  if (ownerRail) ownerRail.start();
  else if (event.persisted) loadOwnerRail();
  if (highQueue.length > 0 || normalQueue.length > 0) pumpQueue();
  if (event.persisted) hydrateWaiting(true);
});

// Priority serial queue so at most one inbox WebSocket runs at a time, and user-initiated answers jump ahead of
// remaining background peeks.
const highQueue = [];
const normalQueue = [];
let queueBusy = false;

const pumpQueue = async () => {
  if (queueBusy) return;
  queueBusy = true;
  try {
    while (!stopped && (highQueue.length > 0 || normalQueue.length > 0)) {
      const entry = highQueue.length > 0 ? highQueue.shift() : normalQueue.shift();
      try {
        entry.resolve(await entry.fn());
      } catch (err) {
        entry.reject(err);
      }
    }
  } finally {
    queueBusy = false;
  }
};

const withSocketSlot = (fn, highPriority = false) => new Promise((resolve, reject) => {
  if (stopped) {
    resolve(null);
    return;
  }
  (highPriority ? highQueue : normalQueue).push({ fn, resolve, reject });
  pumpQueue();
});

const makeIcon = (name) => {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", "i");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG, "use");
  use.setAttribute("href", `#${name}`);
  svg.append(use);
  return svg;
};

const makeThreadLink = (href, plain = true) => {
  const link = document.createElement("a");
  link.className = plain ? "q-thread-link q-thread-link-plain" : "q-thread-link";
  link.href = href;
  link.append("Open thread ", makeIcon("chev"));
  return link;
};

const showPlainThreadLink = (slot, threadHref) => {
  if (threadHref) slot.replaceChildren(makeThreadLink(threadHref, true));
  else slot.replaceChildren();
};

const showNeedsNotice = (slot, threadHref, words) => {
  const box = document.createElement("div");
  box.className = "inbox-q-fallback";
  const badge = document.createElement("span");
  badge.className = "inbox-q-badge";
  badge.textContent = words;
  box.append(badge);
  if (threadHref) box.append(makeThreadLink(threadHref, false));
  slot.replaceChildren(box);
};

const updateSpaceMeta = (spaceBlock) => {
  if (!spaceBlock) return;
  const meta = spaceBlock.querySelector(".space-meta");
  if (!meta) return;
  const rows = spaceBlock.querySelectorAll(".pane-row");
  const waiting = spaceBlock.querySelectorAll(".pane-row.is-waiting").length;
  const count = rows.length;
  const parts = [];
  if (waiting > 0) parts.push(`${waiting} waiting`);
  parts.push(`${count} pane${count === 1 ? "" : "s"}`);
  meta.textContent = parts.join(" \u00b7 ");
};

const updateRowState = (slot, state) => {
  const row = slot.closest(".pane-row");
  if (!row) return;
  row.classList.remove("is-waiting", "expanded");
  row.dataset.state = state;
  const pill = row.querySelector(".pane-top .state-pill");
  const spec = Object.hasOwn(STATE_PILLS, state) ? STATE_PILLS[state] : ["idle", "Idle"];
  if (pill) {
    pill.className = `state-pill ${spec[0]}`;
    pill.textContent = spec[1];
  }
  updateSpaceMeta(slot.closest(".space-block"));
};

const applyNotBlocked = (slot, state) => {
  updateRowState(slot, state);
  slot.remove();
};

const showAnsweredInline = (slot, threadHref, line, sessionState) => {
  const nextState = sessionState && sessionState !== "blocked" ? sessionState : "working";
  updateRowState(slot, nextState);
  const answers = Array.isArray(line?.answers) ? line.answers.filter((a) => a && typeof a === "object") : [];
  const picked = answers.flatMap((a) => [
    ...(Array.isArray(a.selected) ? a.selected.map(text) : []),
    text(a.custom_text),
  ]).filter(Boolean);
  const cancelled = line?.state === "cancelled";
  const box = document.createElement("div");
  box.className = "q-answered-inline";
  const label = document.createElement("span");
  label.className = "q-answered-text";
  label.textContent = cancelled
    ? "Question cancelled."
    : (picked.length ? `Answered: ${picked.join("; ")}` : "Question answered.");
  box.append(label);
  if (threadHref) box.append(makeThreadLink(threadHref, false));
  slot.replaceChildren(box);
};

// One peek attempt: resolves only after the socket's close event (or a bounded close safety timer) so consecutive
// peeks never overlap while the previous bridge shuts down.
const peekOnce = (address) => withSocketSlot(() => new Promise((resolve) => {
  if (stopped) {
    resolve({ ok: false });
    return;
  }
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  let socket;
  try {
    socket = new WebSocket(`${scheme}//${location.host}/chat/ws/${address}`);
  } catch {
    resolve({ ok: false });
    return;
  }
  activeSocket = socket;
  const openQuestions = new Map();
  let blockedKind = null;
  let sessionState = null;
  let helloAgent = null;
  let canSend = false;
  let settled = false;
  let resolved = false;
  let result = { ok: false };
  let closeTimer = null;

  const doneResolve = () => {
    if (resolved) return;
    resolved = true;
    clearTimeout(timer);
    clearTimeout(closeTimer);
    if (activeSocket === socket) activeSocket = null;
    resolve(result);
  };

  const finish = (nextResult) => {
    if (settled) return;
    settled = true;
    result = nextResult;
    clearTimeout(timer);
    if (socket.readyState === WebSocket.CLOSED) {
      doneResolve();
      return;
    }
    try {
      if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
        socket.close(1000);
      }
    } catch {
      // Ignore close errors.
    }
    closeTimer = setTimeout(doneResolve, PEEK_CLOSE_WAIT_MS);
  };

  const timer = setTimeout(() => finish({ ok: false }), PEEK_TIMEOUT_MS);

  socket.addEventListener("message", (event) => {
    if (settled) return;
    let line;
    try {
      line = JSON.parse(event.data);
    } catch {
      return;
    }
    if (!line || typeof line !== "object" || Array.isArray(line)) return;
    if (line.type === "hello") {
      helloAgent = typeof line.agent === "string" ? line.agent : null;
      canSend = line.can_send === true;
    } else if (line.type === "session.changed") {
      openQuestions.clear();
      sessionState = null;
      blockedKind = null;
    } else if (line.type === "session.snapshot" || line.type === "session.state") {
      if (typeof line.state === "string") {
        sessionState = line.state;
        if (line.state === "blocked") {
          blockedKind = typeof line.kind === "string" ? line.kind : null;
        } else {
          blockedKind = null;
        }
      } else if (typeof line.kind === "string") {
        blockedKind = line.kind;
      }
    } else if (line.type === "question.open" && typeof line.item === "string") {
      openQuestions.set(JSON.stringify([line.turn, line.item]), line);
    } else if ((line.type === "question.answered" || line.type === "item.removed") && typeof line.item === "string") {
      openQuestions.delete(JSON.stringify([line.turn, line.item]));
    } else if (line.type === "session.ready") {
      const items = [...openQuestions.values()];
      finish({
        ok: true,
        question: items.length ? items[items.length - 1] : null,
        kind: blockedKind,
        state: sessionState,
        agent: helloAgent,
        canSend,
      });
    } else if (line.type === "exit" || line.type === "servr.closed" || (line.type === "error" && line.fatal === true)) {
      finish({ ok: false });
    }
  });

  socket.addEventListener("error", () => finish({ ok: false }));
  socket.addEventListener("close", () => {
    if (!settled) {
      settled = true;
      result = { ok: false };
    }
    doneResolve();
  });
}), false);

// Retry once after a short wait when a peek fails (for example 503 while another slot finishes closing).
const peekQuestion = async (address) => {
  const first = await peekOnce(address);
  if (stopped || (first && first.ok)) return first;
  await sleep(PEEK_RETRY_DELAY_MS);
  if (stopped) return first;
  return peekOnce(address);
};

// Send one `question.answer` from an inline inbox card over a dedicated short-lived WebSocket.
// Verifies the card's item is still the open question at `session.ready` before sending, shows the bridge outcome
// (`accepted`, `refused`, `unconfirmed`), replaces the card on `question.answered` or a new snapshot, and never retries.
const sendInboxAnswer = (slot, address, threadHref, payload, card) => withSocketSlot(() => new Promise((resolve) => {
  if (stopped || address.includes("/")) {
    if (address.includes("/")) card.setOutcome("refused", "the stream is read-only");
    resolve();
    return;
  }
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  let socket;
  try {
    socket = new WebSocket(`${scheme}//${location.host}/chat/ws/${address}`);
  } catch {
    card.setOutcome("refused", "could not connect to the terminal");
    resolve();
    return;
  }
  activeSocket = socket;
  const openQuestions = new Map();
  const answeredItems = new Map();
  let frameBytes = 64 * 1024;
  let helloAgent = null;
  let canSend = false;
  let sessionState = null;
  let blockedKind = null;
  let readyOnce = false;
  let sent = false;
  let cmdId = null;
  let outcomeSeen = false;
  let cardReplaced = false;
  let settled = false;
  let resolved = false;
  let closeTimer = null;
  let settleTimer = null;
  let waitTimer = null;

  const clearTimers = () => {
    clearTimeout(waitTimer);
    waitTimer = null;
    clearTimeout(settleTimer);
    settleTimer = null;
  };

  const doneResolve = () => {
    if (resolved) return;
    resolved = true;
    clearTimers();
    clearTimeout(closeTimer);
    if (activeSocket === socket) activeSocket = null;
    resolve();
  };

  const closeSocket = () => {
    if (settled) return;
    settled = true;
    clearTimers();
    if (socket.readyState === WebSocket.CLOSED) {
      doneResolve();
      return;
    }
    try {
      if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
        socket.close(1000);
      }
    } catch {
      // Ignore close errors.
    }
    closeTimer = setTimeout(doneResolve, PEEK_CLOSE_WAIT_MS);
  };

  const applySnapshotReplacement = () => {
    cardReplaced = true;
    const answered = answeredItems.get(payload.item);
    if (answered) {
      showAnsweredInline(slot, threadHref, answered, sessionState);
      return;
    }
    if (sessionState !== null && sessionState !== "blocked") {
      applyNotBlocked(slot, sessionState);
      return;
    }
    if (blockedKind === "permission" || blockedKind === "auth") {
      showNeedsNotice(slot, threadHref, NEEDS[blockedKind]);
      return;
    }
    const items = [...openQuestions.values()];
    const latest = items.length ? items[items.length - 1] : null;
    if ((blockedKind === null || blockedKind === "question")
        && latest && Array.isArray(latest.questions) && latest.questions.length > 0) {
      mountInboxCard(slot, address, threadHref, {
        question: latest,
        kind: blockedKind,
        state: sessionState,
        agent: helloAgent,
        canSend,
      });
      return;
    }
    showPlainThreadLink(slot, threadHref);
  };

  waitTimer = setTimeout(() => {
    if (!outcomeSeen && !cardReplaced) {
      card.setOutcome("refused", "the terminal did not respond in time");
    }
    closeSocket();
  }, SEND_CONNECT_TIMEOUT_MS);

  socket.addEventListener("message", (event) => {
    if (settled) return;
    let line;
    try {
      line = JSON.parse(event.data);
    } catch {
      return;
    }
    if (!line || typeof line !== "object" || Array.isArray(line)) return;
    if (line.type === "servr.hello") {
      const limits = line.limits && typeof line.limits === "object" ? line.limits : {};
      if (typeof limits.command_bytes === "number" && Number.isFinite(limits.command_bytes)) {
        frameBytes = limits.command_bytes;
      }
    } else if (line.type === "hello") {
      helloAgent = typeof line.agent === "string" ? line.agent : null;
      canSend = line.can_send === true;
    } else if (line.type === "session.changed") {
      openQuestions.clear();
      answeredItems.clear();
      sessionState = null;
      blockedKind = null;
    } else if (line.type === "session.snapshot" || line.type === "session.state") {
      if (typeof line.state === "string") {
        sessionState = line.state;
        blockedKind = line.state === "blocked" ? (typeof line.kind === "string" ? line.kind : null) : null;
      } else if (typeof line.kind === "string") {
        blockedKind = line.kind;
      }
    } else if (line.type === "question.open" && typeof line.item === "string") {
      openQuestions.set(JSON.stringify([line.turn, line.item]), line);
    } else if (line.type === "question.answered" && typeof line.item === "string") {
      openQuestions.delete(JSON.stringify([line.turn, line.item]));
      answeredItems.set(line.item, line);
      if (sent && line.item === payload.item && !cardReplaced) {
        cardReplaced = true;
        showAnsweredInline(slot, threadHref, line, sessionState);
        if (outcomeSeen) closeSocket();
      }
    } else if (line.type === "item.removed" && typeof line.item === "string") {
      openQuestions.delete(JSON.stringify([line.turn, line.item]));
    } else if (line.type === "session.ready") {
      if (!readyOnce) {
        readyOnce = true;
        const items = [...openQuestions.values()];
        const latest = items.length ? items[items.length - 1] : null;
        const stillOpen = !answeredItems.has(payload.item)
          && (sessionState === null || sessionState === "blocked")
          && (blockedKind === null || blockedKind === "question")
          && latest !== null && latest.item === payload.item;
        if (!stillOpen) {
          applySnapshotReplacement();
          closeSocket();
          return;
        }
        if (!canSend || helloAgent !== "claude-code") {
          card.setOutcome("refused", "the stream is read-only");
          closeSocket();
          return;
        }
        cmdId = nextCommandId();
        const frame = JSON.stringify({
          type: "question.answer",
          id: cmdId,
          item: payload.item,
          answers: payload.answers,
        });
        const bytes = new TextEncoder().encode(frame).length;
        const limit = Math.min(frameBytes, QUESTION_ANSWER_BYTES);
        if (bytes > limit) {
          card.setOutcome("refused", `the answer is too long (${bytes} bytes, at most ${limit})`);
          closeSocket();
          return;
        }
        sent = true;
        clearTimeout(waitTimer);
        waitTimer = setTimeout(() => {
          if (!outcomeSeen && !cardReplaced) card.setLost();
          closeSocket();
        }, SEND_ANSWER_TIMEOUT_MS);
        socket.send(frame);
      } else {
        // A new snapshot arrived after we sent: replace the card with the new snapshot state.
        applySnapshotReplacement();
        if (outcomeSeen) closeSocket();
      }
    } else if (line.type === "command.result" && sent && line.id === cmdId) {
      outcomeSeen = true;
      clearTimeout(waitTimer);
      waitTimer = null;
      if (line.result === "accepted") {
        if (cardReplaced) {
          closeSocket();
        } else {
          card.setOutcome("accepted", "");
          settleTimer = setTimeout(closeSocket, SEND_ANSWERED_SETTLE_MS);
        }
      } else if (line.result === "refused") {
        if (!cardReplaced) card.setOutcome("refused", text(line.reason));
        closeSocket();
      } else {
        if (!cardReplaced) card.setOutcome("unconfirmed", text(line.reason));
        closeSocket();
      }
    } else if (line.type === "servr.error") {
      if (sent && !outcomeSeen && !cardReplaced) {
        outcomeSeen = true;
        card.setOutcome("refused", "servr refused the answer frame");
      }
      closeSocket();
    } else if (line.type === "exit" || line.type === "servr.closed" || (line.type === "error" && line.fatal === true)) {
      if (!outcomeSeen && !cardReplaced) {
        if (!sent) card.setOutcome("refused", "could not connect to the terminal");
        else card.setLost();
      }
      closeSocket();
    }
  });

  socket.addEventListener("error", () => {
    if (!outcomeSeen && !cardReplaced) {
      if (!sent) card.setOutcome("refused", "could not connect to the terminal");
      else card.setLost();
    }
    closeSocket();
  });

  socket.addEventListener("close", () => {
    if (!outcomeSeen && !cardReplaced) {
      if (!sent) card.setOutcome("refused", "could not connect to the terminal");
      else card.setLost();
    }
    settled = true;
    doneResolve();
  });
}), true);

const mountInboxCard = (slot, address, threadHref, found) => {
  const remoteMachine = address.includes("/") ? address.split("/", 1)[0] : "";
  const canReply = !remoteMachine && allowQuestionAnswer;
  const card = createQuestionCard(found.question.questions, {
    inline: true,
    address,
    item: found.question.item,
    turn: found.question.turn,
    threadHref,
    agent: found.agent,
    remoteMachine,
    canSend: canReply && found.canSend,
    onSend: canReply
      ? (payload, controller) => {
        sendsInFlight += 1;
        syncPullHold();
        sendInboxAnswer(slot, address, threadHref, payload, controller).finally(() => {
          sendsInFlight -= 1;
          syncPullHold();
          retryPendingReload();
        });
      }
      : null,
  });
  inlineCards.add(card);
  slot.replaceChildren(card.element);
  slot.closest(".pane-row")?.classList.add("expanded");
  syncPullHold();
};

// Peek one waiting slot and draw what it holds. False when the page stops.
const hydrateSlot = async (slot) => {
  const address = slot.dataset.qSlot;
  const threadHref = slot.dataset.threadHref || "";
  if (!address || address.includes("/")) return true;
  const found = await peekQuestion(address);
  if (stopped) return false;
  if (!found || !found.ok) {
    showPlainThreadLink(slot, threadHref);
    return true;
  }
  if (found.state !== null && found.state !== "blocked") {
    applyNotBlocked(slot, found.state);
    return true;
  }
  if (found.kind === "permission" || found.kind === "auth") {
    const badge = slot.querySelector(".inbox-q-badge");
    if (badge) badge.textContent = NEEDS[found.kind];
    return true;
  }
  if ((found.kind === null || found.kind === "question")
      && found.question && Array.isArray(found.question.questions) && found.question.questions.length > 0) {
    mountInboxCard(slot, address, threadHref, found);
  } else if (found.kind === "question") {
    const badge = slot.querySelector(".inbox-q-badge");
    if (badge) badge.textContent = NEEDS.question;
  } else {
    showPlainThreadLink(slot, threadHref);
  }
  return true;
};

const hydrateWaiting = async (onlyPending = false) => {
  const slots = [...document.querySelectorAll(".inbox-q-slot[data-q-slot]")];
  for (const slot of slots) {
    if (stopped) break;
    if (onlyPending && !slot.querySelector(".inbox-q-fallback")) continue;
    if (!(await hydrateSlot(slot))) break;
  }
};

// The row of one pane from a fresh GET of /chat, put in place of its old row (or at the top of the list), with its
// question peeked. The rest of the page stays, with each pick and owner-row draft. Null when the list has no such row.
const freshRow = async (address, old) => {
  try {
    const response = await fetch("/chat", { credentials: "same-origin", cache: "no-store" });
    if (!response.ok) return null;
    const doc = new DOMParser().parseFromString(await response.text(), "text/html");
    const found = doc.querySelector(`.pane-row[data-address="${CSS.escape(address)}"]`);
    if (!found) return null;
    const row = document.importNode(found, true);
    if (old?.isConnected) {
      old.replaceWith(row);
    } else {
      const list = document.querySelector(".pane-list");
      if (list) list.prepend(row);
      else document.querySelector(".inbox-pad")?.append(row);
    }
    const slot = row.querySelector(".inbox-q-slot[data-q-slot]");
    if (slot) hydrateSlot(slot);
    return row;
  } catch {
    return null;
  }
};

// A tap on the line of the open queue while the owner has an unsent choice: show the oldest item here, with no
// move. An owner row is in the rail slot; a pane row that the page drew before it waited comes fresh from the list.
const revealInPlace = async (item) => {
  if (item.type !== "pane") {
    revealItem(item);
    return;
  }
  let row = document.querySelector(`.pane-row[data-address="${CSS.escape(item.address)}"]`);
  if (!row?.classList.contains("is-waiting")) row = (await freshRow(item.address, row)) || row;
  row?.scrollIntoView({ block: "center" });
};

hydrateWaiting();
oldest = mountOldest({
  inbox: true,
  busy: () => sendsInFlight > 0,
  held: hasUnsentChoice,
  revealInPlace,
});
if (typeof requestAnimationFrame === "function") {
  requestAnimationFrame(() => setTimeout(loadOwnerRail, 0));
} else {
  setTimeout(loadOwnerRail, 0);
}
