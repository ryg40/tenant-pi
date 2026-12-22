// Shared question card renderer for the Chatr inbox and thread pages.
// A supported Claude Code question.open sends labels via question.answer. Pi uses a question request.
// For either agent, an answerable question request with respond.free_text true offers "Other" and sends
// custom_text via request.respond. Never send typed text in question.answer.

const SVG = "http://www.w3.org/2000/svg";
const MAX_QUESTIONS = 12;
const MAX_OPTIONS = 9;
const MAX_ITEM_BYTES = 256;
const MAX_LABEL_BYTES = 1024;
const MAX_FRAME_BYTES = 16 * 1024;
const ENCODER = new TextEncoder();
const utf8Bytes = (value) => ENCODER.encode(String(value ?? "")).length;
const text = (value) => (typeof value === "string" ? value : "");
const sentence = (words) => (/[.!?]$/.test(words) ? words : `${words}.`);

export const isClaudeAgent = (agent) => agent === "claude-code";
export const isPiAgent = (agent) => agent === "pi" || agent === "pi-bolt";

// The bridge offers a Pi question hook on a read-only stream only for a verified remote coordinator.
// Every other card needs can_send. The page also checks its origin and the live state of the session.
// A question whose item is not stable takes no answer: a replay can give its item to another question.
export const canAnswerCard = ({ canSend, agent, reason }, line) => line?.item_stable !== false && (canSend
  || (agent === "pi" && reason === "other_machine" && line?.type === "request.open"
    && line.kind === "question" && line.method === "hook"));

// Only JSON object member order is immaterial. Keep every field and the order of questions and options.
export const questionFormKey = (form) => JSON.stringify(form, (_, value) =>
  value && typeof value === "object" && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map((key) => [key, value[key]]))
    : value);

export const isQuestionFormSupported = (questions) => {
  if (!Array.isArray(questions) || questions.length < 1 || questions.length > MAX_QUESTIONS) return false;
  for (const q of questions) {
    if (!q || typeof q !== "object") return false;
    if (!Array.isArray(q.options) || q.options.length < 1 || q.options.length > MAX_OPTIONS) return false;
    const seen = new Set();
    for (const opt of q.options) {
      if (!opt || typeof opt !== "object") return false;
      const label = text(opt.label);
      if (!label || label.includes("\0") || seen.has(label)) return false;
      seen.add(label);
    }
  }
  return true;
};

// Build the `{ item, answers }` fields of a `question.answer` command from question definitions and selected option
// indices (`picks[i]` is a number for single-select or an iterable of numbers for multi-select).
export const buildQuestionAnswer = (item, questions, picks) => {
  const answers = [];
  for (let index = 0; index < questions.length; index += 1) {
    const q = questions[index];
    const opts = Array.isArray(q?.options) ? q.options : [];
    const picked = picks[index];
    if (q?.multi_select === true) {
      const indices = [...picked].sort((a, b) => a - b);
      answers.push({
        question_index: index,
        selected: indices.map((place) => opts[place].label),
      });
    } else {
      answers.push({
        question_index: index,
        selected: [opts[picked].label],
      });
    }
  }
  return { item, answers };
};

const el = (tag, className, content) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content) node.textContent = content;
  return node;
};

const icon = (name, className = "i") => {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", className);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG, "use");
  use.setAttribute("href", `#${name}`);
  svg.append(use);
  return svg;
};

// A command can finish after its card leaves the page. Keep the result outside the new card.
export const showDetachedResult = (card, host, onDismiss) => {
  if (card.element.isConnected) return;
  const status = card.element.querySelector('[role="status"]');
  if (!status?.textContent) return;
  const note = el("p", "q-status", `Earlier response: ${status.textContent} `);
  note.setAttribute("role", "status");
  note.dataset.tone = status.dataset.tone;
  // Do not let a queued reload or move erase a refusal before the owner sees it.
  if (card.getState() !== "accepted") note.dataset.answerNotice = "";
  const dismiss = el("button", "btn", "Dismiss");
  dismiss.type = "button";
  dismiss.addEventListener("click", () => {
    note.remove();
    onDismiss?.();
  });
  note.append(dismiss);
  host.append(note);
  return note;
};

export const createQuestionCard = (questions, options = {}) => {
  const {
    inline = false,
    address = "",
    item = "",
    // False: the call has no ID, and a replay can give its item to another question. An older bridge does not say it.
    itemStable = true,
    turn = null,
    threadHref = "",
    agent = null,
    canSend = false,
    onSend = null,
    remoteMachine = "",
  } = options;
  const list = Array.isArray(questions) ? questions.filter((q) => q && typeof q === "object") : [];
  const remoteHost = text(remoteMachine).trim() || (text(address).includes("/") ? text(address).split("/", 1)[0] : "");
  const interactive = isClaudeAgent(agent)
    && itemStable !== false
    && canSend === true
    && typeof item === "string"
    && item !== ""
    && isQuestionFormSupported(list)
    && typeof onSend === "function";

  const section = el("section", inline ? "q q-inline" : "q");
  section.setAttribute("aria-label", "Question card");
  section.dataset.qReadonly = interactive ? "false" : "true";
  if (address) section.dataset.qAddress = address;
  if (item) section.dataset.qItem = item;
  if (turn !== null && turn !== undefined) section.dataset.qTurn = String(turn);
  if (typeof agent === "string" && agent) section.dataset.qAgent = agent;

  const head = el("div", "q-head");
  const eyebrow = el("p", "q-eyebrow");
  const lamp = el("span", "q-lamp");
  lamp.setAttribute("aria-hidden", "true");
  lamp.append(icon("q"));
  eyebrow.append(lamp, el("b", "", "Asks you"));
  if (list.length > 1) eyebrow.append(el("span", "q-count", `${list.length} questions`));
  head.append(eyebrow);
  section.append(head);

  const picks = list.map((q) => (q.multi_select === true ? new Set() : null));
  const groups = [];
  let canSendNow = canSend === true;
  let phase = "idle";
  let sendBtn = null;
  let statusEl = null;

  const isLocked = () => phase === "sending" || phase === "accepted" || phase === "unconfirmed" || phase === "lost";
  const isComplete = () => list.length > 0 && list.every((q, index) => (
    q.multi_select === true ? picks[index].size > 0 : picks[index] !== null
  ));

  const capReason = () => {
    if (!interactive) return "";
    if (utf8Bytes(item) > MAX_ITEM_BYTES) {
      return `Cannot send from the phone: question ID exceeds ${MAX_ITEM_BYTES} bytes. Answer in the terminal.`;
    }
    for (let index = 0; index < list.length; index += 1) {
      const q = list[index];
      const opts = Array.isArray(q.options) ? q.options : [];
      const picked = picks[index];
      const selectedIndices = q.multi_select === true ? [...picked] : (picked !== null ? [picked] : []);
      if (selectedIndices.some((place) => utf8Bytes(text(opts[place]?.label)) > MAX_LABEL_BYTES)) {
        return `Cannot send from the phone: option label exceeds ${MAX_LABEL_BYTES} bytes. Answer in the terminal.`;
      }
      if (opts.length > 0 && opts.every((opt) => utf8Bytes(text(opt?.label)) > MAX_LABEL_BYTES)) {
        return `Cannot send from the phone: option label exceeds ${MAX_LABEL_BYTES} bytes. Answer in the terminal.`;
      }
    }
    if (isComplete()) {
      const payload = buildQuestionAnswer(item, list, picks);
      const probe = JSON.stringify({
        type: "question.answer",
        id: "x".repeat(32),
        item: payload.item,
        answers: payload.answers,
      });
      if (utf8Bytes(probe) > MAX_FRAME_BYTES) {
        return `Cannot send from the phone: answer exceeds ${MAX_FRAME_BYTES} bytes. Answer in the terminal.`;
      }
    }
    return "";
  };

  const setStatus = (words, tone = "") => {
    if (!statusEl) return;
    statusEl.textContent = words;
    statusEl.hidden = !words;
    if (words && tone) statusEl.dataset.tone = tone;
    else delete statusEl.dataset.tone;
  };

  const syncControls = () => {
    if (!interactive) return;
    const locked = isLocked();
    const overCap = capReason();
    for (const buttons of groups) {
      for (const btn of buttons) btn.disabled = locked || !canSendNow;
    }
    if (sendBtn) {
      sendBtn.disabled = locked || !canSendNow || !isComplete() || Boolean(overCap);
    }
    if (phase === "idle") {
      if (overCap) setStatus(overCap, "warn");
      else setStatus("");
    }
    section.setAttribute("aria-busy", String(phase === "sending"));
  };

  if (!interactive) {
    const roBanner = el("p", isPiAgent(agent) ? "q-ro-banner q-ro-pi" : "q-ro-banner");
    const roText = remoteHost
      ? `Answer in the terminal on ${remoteHost}`
      : (isPiAgent(agent) && itemStable !== false
        ? "Read-only on the phone: answer this Pi question on the desktop."
        : "Read-only: answer in the terminal.");
    roBanner.append(icon("term"), roText);
    section.append(roBanner);
  }

  list.forEach((question, qIndex) => {
    const multi = question.multi_select === true;
    const title = el("h4", qIndex === 0 ? "" : "q-next");
    if (text(question.header)) title.append(el("span", "tag", text(question.header)));
    title.append(text(question.question));
    (qIndex === 0 ? head : section).append(title);
    if (multi && interactive) {
      const hint = el("p", qIndex === 0 ? "q-sub-hint in-head" : "q-sub-hint", "Pick one or more options.");
      (qIndex === 0 ? head : section).append(hint);
    }

    const opts = el("ol", interactive ? (multi ? "opts multi" : "opts") : "opts opts-ro");
    if (interactive) {
      opts.setAttribute("role", multi ? "group" : "radiogroup");
      opts.setAttribute("aria-label", text(question.header) || text(question.question) || `Question ${qIndex + 1}`);
    }
    const items = Array.isArray(question.options) ? question.options : [];
    const groupButtons = [];
    items.forEach((option, place) => {
      if (!option || typeof option !== "object") return;
      const body = el("span", "opt-body");
      body.append(el("b", "opt-label", text(option.label)));
      if (text(option.description)) body.append(el("small", "opt-desc", text(option.description)));
      if (text(option.preview)) body.append(el("pre", "out shade", text(option.preview)));

      if (interactive) {
        const pickMark = el("span", "pick");
        pickMark.setAttribute("aria-hidden", "true");
        const li = el("li", "opt-item");
        const btn = el("button", "opt");
        btn.type = "button";
        btn.setAttribute("role", multi ? "checkbox" : "radio");
        btn.setAttribute("aria-checked", "false");
        btn.dataset.qIndex = String(qIndex);
        btn.dataset.optIndex = String(place);
        btn.append(pickMark, body, el("kbd", "opt-key", String(place + 1)));
        btn.addEventListener("click", () => {
          if (isLocked() || !canSendNow) return;
          if (multi) {
            if (picks[qIndex].has(place)) picks[qIndex].delete(place);
            else picks[qIndex].add(place);
            const checked = picks[qIndex].has(place);
            btn.classList.toggle("picked", checked);
            btn.setAttribute("aria-checked", String(checked));
          } else {
            picks[qIndex] = place;
            groupButtons.forEach((other, idx) => {
              const checked = idx === place;
              other.classList.toggle("picked", checked);
              other.setAttribute("aria-checked", String(checked));
            });
          }
          if (phase === "refused") {
            phase = "idle";
            setStatus("");
          }
          syncControls();
        });
        groupButtons.push(btn);
        li.append(btn);
        opts.append(li);
      } else {
        const marker = el("span", "opt-marker", `${place + 1}.`);
        marker.setAttribute("aria-hidden", "true");
        const row = el("li", "opt opt-ro");
        row.append(marker, body);
        opts.append(row);
      }
    });
    groups.push(groupButtons);
    section.append(opts);
  });

  const controller = {
    element: section,
    getState: () => phase,
    setCanSend: (next) => {
      canSendNow = next === true;
      syncControls();
    },
    setSending: () => {
      if (!interactive) return;
      phase = "sending";
      if (sendBtn) sendBtn.textContent = "Sending...";
      setStatus("Sending answer...", "wait");
      syncControls();
    },
    setOutcome: (result, reason = "") => {
      if (!interactive) return;
      const clean = text(reason).trim();
      if (result === "accepted") {
        phase = "accepted";
        if (sendBtn) sendBtn.textContent = "Sent";
        setStatus("Answer sent.", "ok");
      } else if (result === "refused") {
        phase = "refused";
        if (sendBtn) sendBtn.textContent = "Send answer";
        setStatus(clean ? `Not sent: ${sentence(clean)}` : "Not sent.", "bad");
      } else {
        phase = "unconfirmed";
        if (sendBtn) sendBtn.textContent = "Check terminal";
        setStatus(
          `Answer may have gone out${clean ? ` (${clean})` : ""}. Check the terminal before trying again.`,
          "warn",
        );
      }
      syncControls();
    },
    setLost: () => {
      if (!interactive) return;
      phase = "lost";
      if (sendBtn) sendBtn.textContent = "Check terminal";
      setStatus("Connection ended before a reply. The answer may have gone out: check the terminal.", "warn");
      syncControls();
    },
  };

  const foot = el("div", "q-foot");
  const actions = el("div", "q-actions");
  let hasFoot = false;
  if (interactive) {
    sendBtn = el("button", "q-send", "Send answer");
    sendBtn.type = "button";
    sendBtn.disabled = true;
    sendBtn.addEventListener("click", () => {
      if (isLocked() || !canSendNow || !isComplete() || capReason()) return;
      const payload = buildQuestionAnswer(item, list, picks);
      controller.setSending();
      onSend(payload, controller);
    });
    actions.append(sendBtn);
    hasFoot = true;
  } else if (list.some((question) => question.multi_select === true)) {
    actions.append(el("span", "q-multi-note", "More than one option can be picked."));
    hasFoot = true;
  }
  if (actions.childElementCount > 0) foot.append(actions);
  if (inline && threadHref) {
    const link = el("a", "q-thread-link");
    link.href = threadHref;
    link.append("Open thread", icon("chev"));
    foot.append(link);
    hasFoot = true;
  }
  if (interactive) {
    statusEl = el("p", "q-status");
    statusEl.setAttribute("role", "status");
    statusEl.hidden = true;
    foot.append(statusEl);
  }
  if (hasFoot) section.append(foot);
  syncControls();
  return controller;
};

export const renderQuestionCard = (questions, options = {}) => createQuestionCard(questions, options).element;

const REQUEST_ID_RE = /^[A-Za-z0-9._-]{1,128}$/;
const REQUEST_SESSION_RE = /^[A-Za-z0-9-]{1,128}$/;
const REQUEST_ISO_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/;
const REQUEST_KINDS = new Set(["permission", "auth", "question"]);
const REQUEST_STATUSES = new Set(["pending", "unknown"]);
const REQUEST_METHODS = new Set(["hook", "keys", "terminal"]);
const BAD_TOOL_RE = /[\x00-\x1f\x7f]/;
const BAD_ARG_RE = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/;
const MAX_SUMMARY_CHARS = 128;
const MAX_TOOL_CHARS = 128;
const MAX_ARG_CHARS = 2000;

const wellFormedText = (value) => (typeof value === "string"
  && (typeof value.isWellFormed !== "function" || value.isWellFormed())
  && !value.includes("\0"));

export const isValidRequestId = (id) => typeof id === "string" && REQUEST_ID_RE.test(id);

export const validateRequestOpen = (line) => {
  if (!line || typeof line !== "object" || Array.isArray(line)) return null;
  if (line.type !== "request.open" || line.v !== 1 || !isValidRequestId(line.id)) return null;
  if (typeof line.kind !== "string" || !REQUEST_KINDS.has(line.kind)) return null;
  if (typeof line.status !== "string" || !REQUEST_STATUSES.has(line.status)) return null;
  if (typeof line.method !== "string" || !REQUEST_METHODS.has(line.method)) return null;
  if (line.session !== undefined && line.session !== null
    && (typeof line.session !== "string" || !REQUEST_SESSION_RE.test(line.session))) return null;
  if (line.expires_at !== undefined && line.expires_at !== null
    && (typeof line.expires_at !== "string" || !REQUEST_ISO_RE.test(line.expires_at)
      || !Number.isFinite(Date.parse(line.expires_at)))) return null;
  if (line.summary !== undefined && line.summary !== null
    && (!wellFormedText(line.summary) || BAD_TOOL_RE.test(line.summary)
      || [...line.summary].length > MAX_SUMMARY_CHARS)) return null;
  if (line.tool !== undefined && line.tool !== null
    && (!wellFormedText(line.tool) || line.tool.length === 0 || BAD_TOOL_RE.test(line.tool)
      || [...line.tool].length > MAX_TOOL_CHARS)) return null;
  if (line.arg !== undefined && line.arg !== null
    && (!wellFormedText(line.arg) || BAD_ARG_RE.test(line.arg)
      || [...line.arg].length > MAX_ARG_CHARS)) return null;
  if (line.arg_truncated !== undefined && typeof line.arg_truncated !== "boolean") return null;
  try {
    if (utf8Bytes(JSON.stringify(line)) > MAX_FRAME_BYTES) return null;
  } catch {
    return null;
  }
  return line;
};

export const parseCredsyncWrapper = (arg) => {
  if (typeof arg !== "string" || arg.includes("\r")) return null;
  const lines = arg.split("\n");
  const match = lines.length >= 8 ? /^trap '_credsync_([0-9a-fA-F]{1,64})=\$\?/.exec(lines[0]) : null;
  if (!match) return null;
  const v = `_credsync_${match[1]}`;
  const before = [`trap '${v}=$?; if [ "$${v}" -ne 0 ]; then printf "\\n[exit %s]\\n" "$${v}"; fi; exit 0' EXIT`, "{"];
  const after = ["}", `${v}=$?`, "trap - EXIT", `if [ "$${v}" -ne 0 ]; then printf '\\n[exit %s]\\n' "$${v}"; fi`, `unset ${v}`];
  if (lines[0] !== before[0] || lines[1] !== before[1] || !after.every((l, i) => lines[lines.length - 5 + i] === l)) return null;
  const command = lines.slice(2, -5).join("\n");
  return command.trim() ? { before: before.join("\n"), command, after: after.join("\n") } : null;
};

const RECONNECT_NOTE = "The page reconnects. Allow and Deny work again when it is back.";

const canRespondPermission = (req) => req.kind === "permission" && req.method === "hook" && req.status === "pending"
  && req.arg_truncated === false && typeof req.session === "string" && req.session.length > 0
  && Array.isArray(req.respond?.decisions)
  && req.respond.decisions.includes("accept") && req.respond.decisions.includes("decline");

const renderPermissionArg = (body, arg, truncated) => {
  const wrapped = truncated === true ? null : parseCredsyncWrapper(arg);
  if (!wrapped) {
    body.append(el("pre", "req-arg out shade", arg));
    if (truncated === true) body.append(el("p", "req-note", "Argument truncated to mobile limit."));
    return;
  }
  const makeBtn = (cls, label, expanded) => {
    const b = el("button", cls, label);
    b.type = "button";
    b.setAttribute("aria-expanded", String(expanded));
    return b;
  };
  const topFold = makeBtn("req-fold-row", "\u25b8 2 wrapper lines", false);
  const botFold = makeBtn("req-fold-row", "\u25b8 5 wrapper lines", false);
  const collapse = makeBtn("req-fold-toggle", "\u25be Fold wrapper", true);
  collapse.hidden = true;
  const pre = el("pre", "req-arg out shade");
  pre.append(el("span", "req-cmd", wrapped.command));
  const note = el("p", "req-wrap-note", "Wrapped by tenant-credsync. Tap a fold row to show all lines.");
  const setExpanded = (open) => {
    topFold.hidden = botFold.hidden = note.hidden = open;
    collapse.hidden = !open;
    topFold.setAttribute("aria-expanded", String(open));
    botFold.setAttribute("aria-expanded", String(open));
    body.dataset.reqWrapped = open ? "expanded" : "folded";
    if (open) pre.replaceChildren(el("span", "req-wrap-line", `${wrapped.before}\n`), el("span", "req-cmd", wrapped.command), el("span", "req-wrap-line", `\n${wrapped.after}`));
    else pre.replaceChildren(el("span", "req-cmd", wrapped.command));
  };
  topFold.addEventListener("click", () => setExpanded(true));
  botFold.addEventListener("click", () => setExpanded(true));
  collapse.addEventListener("click", () => setExpanded(false));
  body.dataset.reqWrapped = "folded";
  body.append(topFold, pre, botFold, note, collapse);
};

// The request.respond bounds are the same for hook and keys. A keys request without free text stays on question.open.
// Each C0 character but tab and new line, DEL, C1 and a lone surrogate can drive the terminal; a label holds no tab
// and no new line either. The bridge checks each label against the questions again.
const REQUEST_MAX = 4;
const REQUEST_LABEL_CHARS = 256;
const REQUEST_TEXT_CHARS = 2000;
const REQUEST_BAD_TEXT_RE = /[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]/u;
const REQUEST_BAD_LABEL_RE = /[\x00-\x1f\x7f-\x9f\ud800-\udfff]/u;
const chars = (value) => [...value].length;
const requestLabel = (v) => wellFormedText(v) && v !== "" && !REQUEST_BAD_LABEL_RE.test(v) && chars(v) <= REQUEST_LABEL_CHARS;
const requestTyped = (v) => wellFormedText(v) && !REQUEST_BAD_TEXT_RE.test(v) && chars(v) <= REQUEST_TEXT_CHARS;
const isQuestionRequest = (req) => req?.kind === "question" && req.status === "pending"
  && (req.item == null || typeof req.item === "string")
  && (req.method === "hook" || req.method === "keys")
  && typeof req.session === "string" && req.session !== "" && Array.isArray(req.respond?.decisions)
  && req.respond.decisions.includes("accept") && Array.isArray(req.questions)
  && req.questions.length >= 1 && req.questions.length <= REQUEST_MAX
  && req.questions.every((q) => q && typeof q === "object" && Array.isArray(q.options)
    && q.options.length >= 1 && q.options.length <= REQUEST_MAX
    && q.options.every((o) => o && typeof o === "object" && requestLabel(o.label))
    && new Set(q.options.map((o) => o.label)).size === q.options.length);

export const isTextQuestion = (line) => line.respond?.free_text === true && isQuestionRequest(validateRequestOpen(line));

// Without a text offer, preserve Pi's option-only hook and leave Claude Code to question.open.
const offersQuestion = (req, agent) => isQuestionRequest(req)
  && (req.respond.free_text === true || (req.method === "hook" && isPiAgent(agent)));
export const isInboxQuestion = (line, agent) => offersQuestion(validateRequestOpen(line), agent);

// A request card: radio-like options for one choice, toggles for several, and an "Other" text field when
// `respond.free_text` is true. One choice takes one label or the typed text, never both. A pick or typed text that is
// not sent is unsent input (`hasUnsent`). `end()`: a `request.closed` line came.
const createQuestionRequest = (req, options) => {
  const { address = "", remoteMachine = "", canSend = false, onRespond = null, prior = null, inline, threadHref, agent } = options;
  const list = req.questions;
  if (canSend !== true || typeof onRespond !== "function") {
    const card = createQuestionCard(list, { address, remoteMachine, inline, threadHref, agent, item: text(req.item) });
    Object.assign(card.element.dataset, { reqId: req.id, reqKind: "question", reqReadonly: "true" });
    return { element: card.element, getState: () => "readonly", hasUnsent: () => false, end: () => {},
      setCanSend: () => {}, setSending: () => {}, setOutcome: () => {}, setLost: () => {} };
  }
  const section = el("section", inline ? "q q-inline" : (isPiAgent(agent) ? "q q-pi" : "q"));
  section.setAttribute("aria-label", "Question card");
  Object.assign(section.dataset, { reqId: req.id, reqKind: "question", reqReadonly: "false" });
  const head = el("div", "q-head");
  const eyebrow = el("p", "q-eyebrow");
  const lamp = el("span", "q-lamp");
  lamp.setAttribute("aria-hidden", "true");
  lamp.append(icon("q"));
  eyebrow.append(lamp, el("b", "", "Asks you"));
  if (list.length > 1) eyebrow.append(el("span", "q-count", `${list.length} questions`));
  head.append(eyebrow);
  section.append(head);

  let phase = "idle", canSendNow = true, reconnecting = false;
  const picks = list.map(() => new Set());
  const other = list.map(() => false);
  const fields = [];
  const buttons = [];
  // Inline Send checks the current offer on a fresh socket, so a refused answer can be corrected there.
  const editable = () => phase === "idle" || (inline === true && phase === "refused");
  const typed = (i) => fields[i]?.value ?? "";
  const filled = (i) => typed(i).trim() !== "";
  const takesText = (i) => filled(i) && (list[i].multi_select === true || other[i]);
  const answers = () => list.map((q, i) => ({
    question_index: i,
    selected: [...picks[i]].sort((a, b) => a - b).map((place) => q.options[place].label),
    custom_text: takesText(i) ? typed(i) : null,
  }));
  const complete = () => list.every((q, i) => picks[i].size > 0 || takesText(i));
  const problem = () => {
    const bad = list.findIndex((q, i) => takesText(i) && !requestTyped(typed(i)));
    if (bad >= 0) return `The typed answer${list.length > 1 ? ` to question ${bad + 1}` : ""} holds a control character or more than ${REQUEST_TEXT_CHARS} characters.`;
    const bytes = utf8Bytes(JSON.stringify({ v: 1, type: "request.respond", id: "x".repeat(32), request_id: req.id,
      session: req.session, decision: "accept", answers: answers() }));
    return bytes > MAX_FRAME_BYTES ? `The answer is too long to send (${bytes} bytes, at most ${MAX_FRAME_BYTES}).` : "";
  };

  list.forEach((question, qIndex) => {
    const multi = question.multi_select === true;
    const title = el("h4", qIndex === 0 ? "" : "q-next");
    if (text(question.header)) title.append(el("span", "tag", text(question.header)));
    title.append(text(question.question));
    (qIndex === 0 ? head : section).append(title);
    if (multi) (qIndex === 0 ? head : section).append(el("p", qIndex === 0 ? "q-sub-hint in-head" : "q-sub-hint", "Pick one or more options."));
    const opts = el("ol", multi ? "opts multi" : "opts");
    opts.setAttribute("role", multi ? "group" : "radiogroup");
    opts.setAttribute("aria-label", text(question.header) || text(question.question) || `Question ${qIndex + 1}`);
    const group = [];
    // One choice: a pick dims the typed text, which then does not go.
    const draw = () => {
      group.forEach((btn, place) => {
        const checked = picks[qIndex].has(place);
        btn.classList.toggle("picked", checked);
        btn.setAttribute("aria-checked", String(checked));
      });
      fields[qIndex]?.classList.toggle("q-other-off", !multi && picks[qIndex].size > 0);
    };
    question.options.forEach((option, place) => {
      const body = el("span", "opt-body");
      body.append(el("b", "opt-label", option.label));
      if (text(option.description)) body.append(el("small", "opt-desc", text(option.description)));
      if (text(option.preview)) body.append(el("pre", "out shade", text(option.preview)));
      const pickMark = el("span", "pick");
      pickMark.setAttribute("aria-hidden", "true");
      const btn = el("button", "opt");
      btn.type = "button";
      btn.setAttribute("role", multi ? "checkbox" : "radio");
      btn.append(pickMark, body, el("kbd", "opt-key", String(place + 1)));
      btn.addEventListener("click", () => {
        if (!editable() || !canSendNow) return;
        phase = "idle";
        if (multi && picks[qIndex].has(place)) picks[qIndex].delete(place);
        else if (multi) picks[qIndex].add(place);
        else {
          picks[qIndex] = new Set([place]);
          other[qIndex] = false;
        }
        draw();
        sync();
      });
      group.push(btn);
      buttons.push(btn);
      const li = el("li", "opt-item");
      li.append(btn);
      opts.append(li);
    });
    draw();
    section.append(opts);
    if (req.respond?.free_text === true) {
      const field = el("textarea", "q-other");
      field.rows = 2;
      field.placeholder = multi ? "Other (optional)" : "Other";
      field.setAttribute("aria-label", list.length > 1 ? `Other answer to question ${qIndex + 1}` : "Other answer");
      // One choice: typed text takes the place of a pick.
      field.addEventListener("input", () => {
        if (!editable() || !canSendNow) return;
        phase = "idle";
        if (!multi && filled(qIndex)) {
          picks[qIndex].clear();
          other[qIndex] = true;
          draw();
        }
        sync();
      });
      fields[qIndex] = field;
      section.append(field);
    }
  });

  const foot = el("div", "q-foot");
  const actions = el("div", "q-actions");
  const sendBtn = el("button", "q-send", "Send answer");
  sendBtn.type = "button";
  const statusEl = el("p", "q-status");
  statusEl.setAttribute("role", "status");
  statusEl.hidden = true;
  actions.append(sendBtn);
  foot.append(actions);
  if (inline && threadHref) {
    const link = el("a", "q-thread-link");
    link.href = threadHref;
    link.append("Open thread", icon("chev"));
    foot.append(link);
  }
  foot.append(statusEl);
  section.append(foot);
  const setStatus = (words, tone = "") => {
    statusEl.textContent = words;
    statusEl.hidden = !words;
    if (words && tone) statusEl.dataset.tone = tone;
    else delete statusEl.dataset.tone;
  };
  const sync = () => {
    const locked = !editable() || !canSendNow;
    for (const btn of buttons) btn.disabled = locked;
    for (const field of fields) if (field) field.readOnly = locked;
    const why = phase === "idle" ? problem() : "";
    sendBtn.disabled = locked || !complete() || Boolean(why);
    if (phase === "idle") {
      if (why) setStatus(why, "warn");
      else setStatus(!canSendNow && reconnecting ? "The page reconnects. Send works again when it is back." : "", "wait");
    }
    section.setAttribute("aria-busy", String(phase === "sending"));
  };
  const controller = {
    element: section,
    getState: () => phase,
    hasUnsent: () => editable() && (picks.some((set) => set.size > 0) || fields.some((f) => f && f.value !== "")),
    setCanSend: (next, noSocket = false) => {
      canSendNow = next === true;
      reconnecting = !canSendNow && noSocket === true;
      sync();
    },
    setSending: () => {
      phase = "sending";
      sendBtn.textContent = "Sending...";
      setStatus("Sending answer...", "wait");
      sync();
    },
    setOutcome: (result, reason = "") => {
      const clean = text(reason).trim();
      if (result === "accepted") {
        phase = "accepted";
        sendBtn.textContent = "Sent";
        setStatus(isPiAgent(agent) ? "Answer sent. A key pressed in the terminal now goes to the Pi input box." : "Answer sent.", "ok");
      } else if (result === "refused") {
        phase = "refused";
        sendBtn.textContent = inline ? "Send answer" : "Not sent";
        const refusal = clean ? `Not sent: ${sentence(clean)}` : "Not sent.";
        setStatus(inline ? refusal : `${refusal} Answer in the terminal.`, "bad");
      } else {
        phase = "unconfirmed";
        sendBtn.textContent = "Check terminal";
        setStatus(`The answer may or may not have reached the terminal${clean ? ` (${clean})` : ""}. Check the terminal: the phone does not send it again.`, "warn");
      }
      sync();
    },
    setLost: () => {
      phase = "lost";
      sendBtn.textContent = "Check terminal";
      setStatus("The connection ended before a reply. The answer may or may not have reached the terminal: check it.", "warn");
      sync();
    },
    // A card that sent keeps its result.
    end: () => {
      if (phase !== "idle") return;
      phase = "closed";
      sendBtn.textContent = "Closed";
      setStatus("This question closed in the terminal.");
      sync();
    },
  };
  sendBtn.addEventListener("click", () => {
    if (!editable() || !canSendNow || !complete() || problem()) return;
    const payload = { request_id: req.id, session: req.session, decision: "accept", answers: answers() };
    controller.setSending();
    onRespond(payload, controller);
  });
  if (prior?.phase === "lost") controller.setLost();
  else if (prior?.phase === "sending") controller.setSending();
  else if (prior) controller.setOutcome(prior.result, prior.reason);
  else sync();
  return controller;
};

// Request card controller for request.open. Return null for questions handled by question.open and invalid lines.
// Only a pending `method: "hook"` permission with `accept`/`decline` and uncut `arg` renders Allow and Deny when the
// page may answer.
export const createRequestController = (line, options = {}) => {
  const req = validateRequestOpen(line);
  if (!req) return null;
  if (req.kind === "question") {
    if (!offersQuestion(req, options.agent)) return null;
    return createQuestionRequest(req, options);
  }
  const { address = "", remoteMachine = "", canSend = false, onRespond = null, prior = null } = options;
  const remoteHost = text(remoteMachine).trim() || (text(address).includes("/") ? text(address).split("/", 1)[0] : "");
  const interactive = canRespondPermission(req) && canSend === true && typeof onRespond === "function";

  const section = el("section", `req req-${req.kind}`);
  Object.assign(section.dataset, { reqId: req.id, reqKind: req.kind, reqStatus: req.status, reqMethod: req.method, reqReadonly: String(!interactive) });
  const head = el("div", "req-head");
  const eyebrow = el("p", "req-eyebrow");
  const lamp = el("span", "req-lamp");
  lamp.setAttribute("aria-hidden", "true");
  lamp.append(icon("term"));
  const noop = { element: section, getState: () => "readonly", setCanSend: () => {}, setSending: () => {}, setOutcome: () => {}, setLost: () => {} };

  if (req.kind === "permission") {
    section.setAttribute("aria-label", "Permission request");
    const toolName = text(req.tool);
    eyebrow.append(lamp, el("b", "", "Needs permission"));
    if (req.status === "unknown") eyebrow.append(el("span", "req-meta", "Status unknown"));
    head.append(eyebrow);
    const title = el("h4");
    if (toolName) title.append("Allow ", el("span", "req-tool mono", toolName), "?");
    else title.textContent = "Permission requested in terminal";
    head.append(title);
    section.append(head);

    const banner = el("p", "req-banner");
    const where = remoteHost ? ` on ${remoteHost}` : "";
    banner.append(icon("term"), interactive ? `Approve here or in the terminal${where}.` : `Answer in the terminal${where}.`);
    section.append(banner);

    const arg = text(req.arg);
    if (arg) {
      const body = el("div", "req-body");
      renderPermissionArg(body, arg, req.arg_truncated === true);
      section.append(body);
    }
    if (!interactive) return noop;

    let phase = "idle", canSendNow = true, reconnecting = false, sentDecision = null;
    const allowBtn = el("button", "req-btn req-allow", "Allow");
    const denyBtn = el("button", "req-btn req-deny", "Deny");
    allowBtn.type = denyBtn.type = "button";
    allowBtn.dataset.reqDecision = "accept";
    denyBtn.dataset.reqDecision = "decline";
    const statusEl = el("p", "req-status");
    statusEl.setAttribute("role", "status");
    statusEl.hidden = true;
    const actions = el("div", "req-actions");
    actions.append(allowBtn, denyBtn);
    const foot = el("div", "req-foot");
    foot.append(actions, statusEl);
    section.append(foot);

    const setStatus = (words, tone = "") => {
      statusEl.textContent = words;
      statusEl.hidden = !words;
      if (words && tone) statusEl.dataset.tone = tone;
      else delete statusEl.dataset.tone;
    };
    // An idle card with no socket says that the page reconnects. It keeps no tap: the owner taps again when the
    // buttons are back, so no answer leaves the phone late.
    const sync = () => {
      allowBtn.disabled = denyBtn.disabled = phase !== "idle" || !canSendNow;
      if (phase === "idle") setStatus(!canSendNow && reconnecting ? RECONNECT_NOTE : "", "wait");
      section.setAttribute("aria-busy", String(phase === "sending"));
    };
    const controller = {
      element: section,
      getState: () => phase,
      setCanSend: (next, noSocket = false) => {
        canSendNow = next === true;
        reconnecting = !canSendNow && noSocket === true;
        sync();
      },
      setSending: (decision) => {
        phase = "sending";
        if (decision) sentDecision = decision;
        setStatus(sentDecision === "decline" ? "Sending Deny..." : "Sending Allow...", "wait");
        sync();
      },
      setOutcome: (result, reason = "") => {
        const clean = text(reason).trim();
        if (result === "accepted") {
          phase = "accepted";
          setStatus(sentDecision === "accept"
            ? "Allowed. Waiting for the agent to continue. A key pressed in the terminal at the same moment can land in the input box."
            : "Denied. Waiting for the agent to continue.", "ok");
        } else if (result === "refused") {
          phase = "refused";
          setStatus(clean ? `Not sent: ${sentence(clean)} Answer in the terminal.` : "Not sent. Answer in the terminal.", "bad");
        } else {
          phase = "unconfirmed";
          setStatus(clean ? `The answer may not have reached the agent (${clean}). Check the terminal.` : "The answer may not have reached the agent. Check the terminal.", "warn");
        }
        sync();
      },
      setLost: () => {
        phase = "lost";
        setStatus("The connection ended before a reply. The answer may not have reached the agent. Check the terminal.", "warn");
        sync();
      },
    };
    const submit = (decision) => {
      if (phase !== "idle" || !canSendNow) return;
      sentDecision = decision;
      controller.setSending(decision);
      onRespond({ request_id: req.id, session: req.session, decision }, controller);
    };
    allowBtn.addEventListener("click", () => submit("accept"));
    denyBtn.addEventListener("click", () => submit("decline"));
    if (prior) {
      sentDecision = prior.decision ?? null;
      if (prior.phase === "lost") controller.setLost();
      else if (prior.phase === "sending") controller.setSending(sentDecision);
      else controller.setOutcome(prior.result, prior.reason);
    } else sync();
    return controller;
  }

  section.setAttribute("aria-label", "Login request");
  eyebrow.append(lamp, el("b", "", "Needs a login"));
  head.append(eyebrow, el("h4", "", "Login needed in the terminal"));
  section.append(head);
  const banner = el("p", "req-banner");
  banner.append(icon("term"), remoteHost ? `Complete the login in the terminal on ${remoteHost}.` : "Complete the login in the terminal.");
  section.append(banner);
  return noop;
};

export const createRequestCard = (line, options = {}) => createRequestController(line, options)?.element ?? null;
