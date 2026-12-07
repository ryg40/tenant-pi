// Shared question card renderer for the Chatr inbox and thread pages.
// Claude Code panes with a supported form and can_send=true render interactive single-select, multi-select, and
// multi-question cards that send one `question.answer` per Send press. Pi panes stay read-only on the phone in v1
// with a short note to answer on the desktop. Custom "Other" text is not offered because the bridge contract
// (`docs/chat-stream.md`) explicitly refuses `custom_text`.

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

export const createQuestionCard = (questions, options = {}) => {
  const {
    inline = false,
    address = "",
    item = "",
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
      : (isPiAgent(agent)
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
