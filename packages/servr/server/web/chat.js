// The thread page of one terminal of the section Chatr: one WebSocket to servr, which passes the lines of the chat
// bridge (the chat stream contract of the Herdr app) and adds its own frames servr.hello, servr.rtt, servr.error and
// servr.closed.
//
// The reader: a line with a known turn and item replaces that item; item.removed removes it; session.changed drops
// the thread; a snapshot builds a new thread out of view, and the thread shows at session.ready; a line of an unknown
// type is ignored. Text of the session reaches the page only through textContent, or as the Markdown of a message
// through chat-markdown.js, which turns raw HTML into text. A reason of the bridge and each line of the composer are
// text too.
//
// The composer sends one frame for each command: prompt.send with the text, or turn.stop, each with its own text id.
// It keeps no rule of a send: the bridge decides, and the page shows its command.result, matched by the id. A second
// press while a command of the same kind waits sends nothing, and the page never sends a command again by itself.
//
// The connection: after a lost socket with no servr.closed, the page connects again with a growing wait. It stays
// closed after the end of the bridge (except for one retry on busy) and after a servr.closed whose reason a new try cannot
// help (CLOSED_FOR_GOOD). After session_end, the page stays closed with a link that loads it again: the server sends
// that load to its login where the host has one, and the serve host of tailscale serve can have no login page. When
// /chat/session answers 401 before a new try (the session ended or was signed out), the page stays closed with a link
// to the login. An answer that does not come in LOGIN_WAIT counts as none.
//
// The open queue (data-queue, chat-oldest.js): the page moves to the oldest open item, but never while a command waits
// or an unsent input (the composer text, the picks of a question card) can still go out on this load (canReturn); an
// input that cannot goes into the kept draft first. A tap on its line keeps the text and the picks for the next visit
// of this thread.
import * as cards from "/static/chat-cards.js";
import { markdownHtml } from "/static/chat-markdown.js";
import { dropKept, keepDraft, mountOldest, readKept } from "/static/chat-oldest.js";
import { createScreenLoader } from "/static/chat-screen.js";

// A running servr can still have the previous cards module in memory. Preserve its thread rule.
const {
  createQuestionCard, createRequestController, isClaudeAgent, isQuestionFormSupported, isTextQuestion,
  isValidRequestId, questionFormKey, showDetachedResult,
  canAnswerCard = ({ agent, canSend, reason }, line) => canSend
    || (agent === "pi" && reason === "other_machine" && line?.kind === "question" && line.method === "hook"),
} = cards;

const FIRST_WAIT = 1000;
const LONGEST_WAIT = 30000;
const LOGIN_WAIT = 10000;
const BG_PAUSE_MS = 15000;
const BG_DEADLINE_MS = 60000;
const QUESTION_ANSWER_BYTES = 16 * 1024;
// The reasons of servr.closed after which the page does not connect again by itself. After ping_timeout and
// server_stop a new try can help: the page was asleep, or servr starts again.
const CLOSED_FOR_GOOD = ["bridge_exit", "line_too_long", "bridge_missing"];
// The view follows the end of the thread while the reader is this near to it.
const NEAR_END = 48;
// The largest frame of the page until servr.hello names it. A larger frame would close the socket.
const FRAME_BYTES = 64 * 1024;
const SVG = "http://www.w3.org/2000/svg";

const chat = document.getElementById("chat");
const byId = (id) => document.getElementById(id);
const view = {
  agent: byId("agent"), model: byId("model"), where: byId("where"), state: byId("state"),
  stateText: byId("state-text"), needs: byId("needs"), live: byId("live"), liveText: byId("live-text"),
  earlier: byId("earlier"), loading: byId("loading"), thread: byId("thread"), requests: byId("requests"),
  waitingAsk: byId("waiting-ask"), problem: byId("problem"), ended: byId("ended"), place: byId("place"),
  missing: byId("missing"),
};
const address = chat.dataset.address;
const hostName = chat.dataset.hostName || "";
const remoteMachine = chat.dataset.remoteMachine || (address.includes("/") ? address.split("/", 1)[0] : "");
const isTailnet = chat.dataset.tailnet === "true";
const allowStop = chat.dataset.allowStop !== "false";
const allowQuestionAnswer = chat.dataset.allowQuestionAnswer !== "false";
// The draft that this thread kept at a tap on the line of the open queue, or when an input could not go out on this
// load: the composer text and the picks of one question card. The entry stays in sessionStorage until this page
// restored each part: the text at the first hello that can send (openComposer), the picks on a card that can send and
// is on the page (settleKept). The rule of the hold is the one of each unsent input (canReturn).
const kept = readKept(address);
let keptText = typeof kept?.text === "string" && kept.text !== "" ? kept.text : null;
// The option labels of the card that had the kept picks, `{item, picks, labels}`, in an entry of their own beside the
// kept draft, so the draft keeps its form `{text, item, picks}`. They count only for the item and picks of the draft.
const LABELS_KEY = `chatr.oldest.labels:${address}`;
const storedLabels = (() => {
  try {
    return JSON.parse(sessionStorage.getItem(LABELS_KEY));
  } catch {
    return null;
  }
})();
const keepLabels = (pick) => {
  try {
    const { item, picks, labels } = pick ?? {};
    if (Array.isArray(labels)) sessionStorage.setItem(LABELS_KEY, JSON.stringify({ item, picks, labels }));
    else sessionStorage.removeItem(LABELS_KEY);
  } catch {
    // A full or closed storage keeps nothing: the picks then come back by their place.
  }
};
// `{item, picks, card, labels}`: `card` is the card that got the picks, or undefined; `labels` (keepPicks), or
// undefined.
let keptPicks = kept && typeof kept.item === "string" && Array.isArray(kept.picks) && kept.picks.length > 0
  ? { item: kept.item, picks: kept.picks } : null;
if (keptPicks && Array.isArray(storedLabels?.labels)
  && JSON.stringify([storedLabels.item, storedLabels.picks]) === JSON.stringify([keptPicks.item, keptPicks.picks])) {
  keptPicks.labels = storedLabels.labels;
}
const saveKept = () => {
  if (keptText === null && keptPicks === null) dropKept(address);
  else keepDraft(address, { text: keptText ?? "", ...(keptPicks ? { item: keptPicks.item, picks: keptPicks.picks } : {}) });
  keepLabels(keptPicks);
};
saveKept();
// The open queue (chat-oldest.js), or null.
let oldest = null;
const BUSY_NOTE = "Two remote threads are already open. Close one and load the page again.";
const WAITING_ASK_NOTE = "The agent asks in the terminal. The question shows here when the agent saves it.";
const noSendWhy = (suffix) => `${allowStop ? "Send and Stop are off" : "Send is off"}${suffix}`;

// -- small helpers -------------------------------------------------------------------------------------------------
const text = (value) => (typeof value === "string" ? value : "");
const number = (value) => (typeof value === "number" && Number.isFinite(value) ? value : null);
const firstLine = (value) => text(value).split("\n").find((line) => line.trim()) ?? "";
// The value of a table below for a value of a line, or undefined: a line value never reaches an inherited property.
const pick = (table, key) => (typeof key === "string" && Object.hasOwn(table, key) ? table[key] : undefined);
// The questions of a question.open line.
const questionsOf = (data) => (Array.isArray(data?.questions)
  ? data.questions.filter((q) => q && typeof q === "object") : []);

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

const clock = (at) => {
  const time = el("time");
  const ms = number(at);
  if (ms === null) return time;
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) return time;
  time.dateTime = date.toISOString();
  time.textContent = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  return time;
};

const duration = (ms) => {
  if (ms === null) return "";
  if (ms < 1000) return `${(ms / 1000).toFixed(1)}s`;
  const seconds = Math.round(ms / 1000);
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`;
};

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

const AGENTS = { "claude-code": "Claude Code", pi: "Pi" };
const agentName = (agent) => (typeof agent === "string" && agent ? pick(AGENTS, agent) ?? agent : "Terminal");

// -- the view follows the end of the thread -------------------------------------------------------------------------
// The thread scrolls in its own area; the page itself does not. While the view follows, it keeps the end of the
// thread. The button to the end shows exactly while the view does not follow, and a press turns the follow on.
// A scroll to a place above the last one that the page set is the reader's own, and so is a row that the reader opens
// or closes: after it, the view follows only when it is near the end. A new size of the area (the window, the
// composer) or of the thread keeps the end while the view follows, and turns the follow on when the view comes near
// the end. While no thread shows (a new connection or a new session loads), a scroll is the page's own: the page
// emptied the thread.
const area = byId("scroll");
const toEnd = byId("to-end");
let follow = true;
let following = false;
let lastY = 0;
let opened = false; // the reader opened or closed a row, and the observer has not seen its new size yet
let place = 0; // the place of the view in the thread that a new snapshot dropped
const nearEnd = () => area.clientHeight + area.scrollTop >= area.scrollHeight - NEAR_END;
const showToEnd = () => {
  toEnd.hidden = follow;
};
const goEnd = () => {
  area.scrollTop = area.scrollHeight;
  lastY = area.scrollTop;
  showToEnd();
};
area.addEventListener("scroll", () => {
  if (!shown) return;
  if (!(follow && area.scrollTop >= lastY - 2)) follow = nearEnd();
  showToEnd();
}, { passive: true });
const keepEnd = () => {
  if (following) return;
  following = true;
  requestAnimationFrame(() => {
    following = false;
    if (follow) goEnd();
    else showToEnd();
  });
};
// The click on the summary of a row comes before the row opens or closes; the observer below sees the new size.
view.thread.addEventListener("click", (event) => {
  if (event.target.closest("summary")) opened = true;
});
// The area changes its size with the window and with the composer (a text of many lines, a status line), and the
// thread with a line, a row that opens or closes, a code block that gets its colors. The view then keeps the end
// before the next paint, so the composer never hides the last line, unless the reader opened or closed a row.
const resized = new ResizeObserver(() => {
  const own = opened;
  opened = false;
  if (shown && (own || !follow)) follow = nearEnd();
  if (follow && !own) goEnd();
  else showToEnd();
});
resized.observe(area);
resized.observe(area.firstElementChild);
toEnd.addEventListener("click", () => {
  // The button hides now. After a press with the keys, the focus goes to its bar at the end of the thread: the arrow
  // keys scroll the thread, and Tab goes on to the composer.
  const focused = document.activeElement === toEnd;
  follow = true;
  goEnd();
  if (focused) toEnd.parentElement.focus({ preventScroll: true });
});

// -- code colors: the vendored highlight.js, loaded when a message first has a fenced block with a language ----------
let colors = null; // null, "loading", "ready" or "failed"
const waiting = new Set();
const paint = (blocks) => {
  for (const [code, name] of blocks) {
    if (!globalThis.hljs.getLanguage(name)) continue;
    try {
      // highlight.js escapes the text; its answer holds only its own spans.
      code.innerHTML = globalThis.hljs.highlight(code.textContent, { language: name, ignoreIllegals: true }).value;
      code.classList.add("hljs");
    } catch {
      // The block stays plain text.
    }
  }
};
const highlight = (container) => {
  const blocks = [];
  for (const code of container.querySelectorAll("pre > code")) {
    const name = /(?:^|\s)language-(\S+)/.exec(code.className);
    if (!name) continue;
    blocks.push([code, name[1]]);
    // The name of the language over the block, as in the design. It is a text of the session.
    const head = el("div", "lang", name[1]);
    code.parentElement.before(head);
  }
  if (blocks.length === 0 || colors === "failed") return;
  if (colors === "ready") {
    paint(blocks);
    return;
  }
  for (const block of blocks) waiting.add(block);
  if (colors === "loading") return;
  colors = "loading";
  const script = document.createElement("script");
  script.src = "/static/vendor/highlight.min.js";
  script.addEventListener("load", () => {
    colors = typeof globalThis.hljs === "undefined" ? "failed" : "ready";
    if (colors === "ready") paint([...waiting]);
    waiting.clear();
  });
  script.addEventListener("error", () => {
    colors = "failed";
    waiting.clear();
  });
  document.head.append(script);
};

// -- the parts of an item -------------------------------------------------------------------------------------------
const markdown = (className, value) => {
  const body = el("div", className);
  const html = markdownHtml(globalThis.marked, text(value));
  if (html === null) {
    body.classList.add("plain");
    body.textContent = text(value);
  } else {
    body.innerHTML = html;
    highlight(body);
  }
  return body;
};

const cutLine = (data) => {
  if (data.cut !== true) return null;
  const bytes = number(data.full_bytes);
  return el("p", "cut", bytes === null ? "The line was too long: the text is cut."
    : `The line was too long: the text is cut. It has ${bytes} bytes in full.`);
};

// A row that opens: the summary line and the body. `open` keeps the state of the row through a new draw.
const folded = (open, parts, body) => {
  const details = el("details");
  details.open = open;
  const summary = el("summary", "row");
  summary.append(...parts.filter(Boolean), icon("chev", "i chev"));
  details.append(summary, ...body.filter(Boolean));
  return details;
};

const node = (...inner) => {
  const span = el("span", "node");
  span.append(...inner);
  return span;
};

const TOOL_ICONS = { Read: "file", Grep: "file", Glob: "file", Edit: "pen", MultiEdit: "pen", Write: "pen",
  NotebookEdit: "pen" };

// Each draw replaces the content of the item element from the data of its lines.
const DRAW = {
  message(item, data) {
    item.className = "ev sep";
    item.replaceChildren(el("span", "node say"), markdown("md", data.text));
    const cut = cutLine(data);
    if (cut) item.lastChild.append(cut);
  },

  thinking(item, data, open) {
    item.className = "ev";
    item.replaceChildren(node(icon("think")), folded(open, [el("b", "", "Thought"),
      el("span", "target", firstLine(data.text))], [el("p", "thought", text(data.text)), cutLine(data)]));
  },

  // `data` is the tool.start line, `end` the tool.end line or null: the call runs until its tool.end comes.
  tool(item, data, open, end) {
    const ended = end !== null;
    const failed = end?.status === "error";
    item.className = ended ? "ev sep" : "ev sep live";
    const name = text(data.tool) || "Tool";
    const lines = number(end?.total_lines);
    const meta = el("span", failed ? "meta bad" : "meta");
    if (ended) {
      const facts = [failed ? "error" : "", lines === null ? "" : plural(lines, "line"),
        duration(number(end.duration_ms))].filter(Boolean);
      meta.textContent = facts.join(", ");
    } else {
      meta.textContent = "running";
    }
    const header = text(data.header);
    const output = text(end?.output);
    const body = [header ? el("pre", "out cmd", header) : null];
    if (ended) body.push(output ? el("pre", "out shade", output) : el("p", "out none", "No output."));
    if (end?.truncated === true && lines !== null) {
      body.push(el("p", "cut", `The output is cut: it has ${plural(lines, "line")}.`));
    }
    body.push(cutLine(data), end && cutLine(end));
    const mark = ended ? icon(pick(TOOL_ICONS, name) ?? "term") : el("span", "run");
    if (!ended) mark.append(icon("arc"));
    item.replaceChildren(node(mark), folded(open, [el("b", "", name),
      el("span", "target mono", text(data.arg) || firstLine(header)), meta], body));
  },

  // `data` is the question.open line, `end` the question.answered line or null.
  question(item, data, open, end, record, thread) {
    const questions = questionsOf(data);
    if (end !== null) {
      if (record) {
        record.card = null;
        record.questionsKey = null;
      }
      item.className = "ev";
      const answers = Array.isArray(end.answers) ? end.answers.filter((a) => a && typeof a === "object") : [];
      const picked = answers.flatMap((a) => [...(Array.isArray(a.selected) ? a.selected.map(text) : []),
        text(a.custom_text)]).filter(Boolean);
      const cancelled = end.state === "cancelled";
      item.replaceChildren(node(icon("ask")), folded(open, [el("b", "", cancelled ? "Cancelled" : "You answered"),
        el("span", "target", picked.join("; "))], [answered(questions, answers)]));
      return;
    }
    const itemId = text(data.item);
    const lamp = el("span", "lamp");
    lamp.append(icon("q"));
    // Replace a question.open card only when the request explicitly identifies its item.
    const request = thread?.questionRequestCard(itemId);
    if (request) {
      if (record) {
        record.card = null;
        record.questionsKey = null;
      }
      item.className = "ev sep q-row";
      if (request.element.parentNode !== item) item.replaceChildren(node(lamp), request.element);
      return;
    }
    const key = JSON.stringify([itemId, questions, session.agent, data.item_stable]);
    if (record && record.card && record.questionsKey === key) {
      record.card.setCanSend(canAnswerNow());
      return;
    }
    item.className = "ev sep q-row";
    const card = createQuestionCard(questions, {
      inline: false,
      address,
      item: itemId,
      itemStable: data.item_stable,
      turn: data.turn,
      agent: session.agent,
      remoteMachine,
      canSend: canAnswerNow(),
      onSend: allowQuestionAnswer ? (payload, controller) => sendQuestionAnswer(payload, controller) : null,
    });
    if (record) {
      // A new card of the same open item: the picks of the card on the page go into the kept draft first, and come
      // back on the new card below when it can send and has the same option labels.
      keepPicks(picksOn(record.card));
      record.card = card;
      record.questionsKey = key;
    }
    item.replaceChildren(node(lamp), card.element);
    // A read-only card has no options to pick: the kept picks wait for the card that can send. They come back only when
    // the options of the new card have the labels of the card that had them, in the same order. Else the question
    // changed and the picks are dropped: an old pick never selects another option. (Picks kept with no labels, by a
    // page before this rule or a storage that kept no labels entry, come back by their place.)
    if (keptPicks && keptPicks.item === itemId && keptPicks.card !== card && card.element.dataset.qReadonly !== "true") {
      const { picks, labels } = keptPicks;
      if (labels !== undefined && JSON.stringify(labels) !== JSON.stringify(labelsOn(card))) {
        keptPicks = null;
        saveKept();
        return;
      }
      keptPicks.card = card;
      for (const [q, o] of picks) {
        card.element.querySelector(`button.opt[data-q-index="${Number(q)}"][data-opt-index="${Number(o)}"]`)?.click();
      }
    }
  },
};

// The body of an answered question: each question with its options, the picked ones marked, and the typed text.
const answered = (questions, answers) => {
  const box = el("div", "done");
  const count = Math.max(questions.length, ...answers.map((a) => (number(a.question_index) ?? -1) + 1));
  for (let index = 0; index < count; index += 1) {
    const question = questions[index] ?? {};
    const answer = answers.find((a) => a.question_index === index) ?? {};
    box.append(el("p", "done-q", text(question.question) || text(answer.question)));
    const selected = Array.isArray(answer.selected) ? answer.selected.map(text).filter(Boolean) : [];
    const labels = (Array.isArray(question.options) ? question.options : [])
      .map((option) => (option && typeof option === "object" ? text(option.label) : "")).filter(Boolean);
    const list = el("ul", "done-opts");
    for (const label of labels) list.append(el("li", selected.includes(label) ? "picked" : "", label));
    for (const label of selected) if (!labels.includes(label)) list.append(el("li", "picked", label));
    if (list.childElementCount) box.append(list);
    if (text(answer.custom_text)) box.append(el("p", "done-note", `Typed: ${text(answer.custom_text)}`));
    if (text(answer.notes)) box.append(el("p", "done-note", `Note: ${text(answer.notes)}`));
  }
  for (const answer of answers.filter((a) => a.kind === "note" && a.question_index === null)) {
    if (text(answer.notes)) box.append(el("p", "done-note", `Note: ${text(answer.notes)}`));
  }
  return box;
};

// -- the thread -----------------------------------------------------------------------------------------------------
const KINDS = { message: "message", thinking: "thinking", "tool.start": "tool", "tool.end": "tool",
  "question.open": "question", "question.answered": "question" };
// The reasons of `request.closed` after which a question no longer waits in the terminal.
const QUESTION_ENDED = new Set(["answered", "cancelled", "terminal_ended"]);

class Thread {
  constructor() {
    this.socket = composer.socket;
    this.root = document.createDocumentFragment();
    this.requestsRoot = document.createDocumentFragment();
    this.turns = new Map();
    this.items = new Map();
    this.requests = new Map();
  }

  turn(id, line = null) {
    let turn = this.turns.get(id);
    if (!turn) {
      const section = el("section", "turn");
      const items = el("div", "items");
      section.append(items);
      turn = { section, items, agent: null };
      this.turns.set(id, turn);
      this.root.append(section);
    }
    if (line) {
      // turn.start: the prompt and the notice, before the items.
      const head = [];
      const user = line.user && typeof line.user === "object" ? line.user : null;
      if (user) {
        if (user.from === "hc" && text(user.hc_from)) head.push(el("p", "from", `From ${text(user.hc_from)}`));
        const ask = el("div", "ask");
        ask.append(markdown("bubble md", user.text));
        head.push(ask);
      }
      if (text(line.notice)) {
        const notice = el("div", "ev notice");
        notice.append(node(icon("again")), el("span", "", text(line.notice)));
        head.push(notice);
      }
      turn.section.querySelectorAll(":scope > :not(.items)").forEach((part) => part.remove());
      turn.items.before(...head);
      turn.section.classList.remove("over");
    }
    return turn;
  }

  key(line) {
    return JSON.stringify([line.turn, line.item]);
  }

  put(line) {
    const kind = KINDS[line.type];
    const turn = this.turn(line.turn);
    const key = this.key(line);
    let item = this.items.get(key);
    if (item && item.kind !== kind) {
      item.node.remove();
      item = null;
    }
    if (!item) {
      item = { kind, node: el("div", "ev"), data: {}, end: null };
      this.items.set(key, item);
      if (!turn.agent) {
        // The name of the agent and the time of its first item, as the first row of its part of the turn.
        turn.agent = el("div", "ev first");
        const mark = el("span", "mark");
        mark.append(icon("sprig"));
        const name = el("span", "name", agentName(session.agent));
        name.append(clock(line.at));
        turn.agent.append(mark, name);
        turn.items.prepend(turn.agent);
      }
      turn.items.append(item.node);
    }
    // A line with a known item replaces its content; tool.end and question.answered are the second part of an item.
    // The two parts keep their own fields: a field of the first line never counts as one of the second.
    if (line.type === "tool.end" || line.type === "question.answered") {
      item.end = line;
    } else {
      item.data = line;
      item.end = null;
    }
    DRAW[kind](item.node, item.data, item.node.querySelector(":scope > details")?.open ?? false, item.end, item, this);
    turn.section.classList.remove("over");
  }

  remove(line) {
    const key = this.key(line);
    const item = this.items.get(key);
    if (!item) return;
    item.node.remove();
    this.items.delete(key);
  }

  end(line) {
    this.turns.get(line.turn)?.section.classList.add("over");
  }

  putRequest(line) {
    if (!line || typeof line !== "object" || !isValidRequestId(line.id)) return;
    // Only validated text offers can change method without changing the form. The current method still
    // determines the right to send (a remote Pi hook is not a writable keys stream).
    const key = isTextQuestion(line)
      ? questionFormKey([session.agent, line.id, line.session, line.item, line.questions])
      : JSON.stringify([line.id, line.kind, line.status, line.method, line.session,
        line.tool, line.arg, line.arg_truncated, line.respond, line.item, line.questions]);
    const existing = this.requests.get(line.id);
    const draft = replayDrafts.get(line.id);
    if (draft && draft.key !== key) replayDrafts.delete(line.id);
    const canSend = canRespondNow(line);
    const sameAccess = existing?.card.element.dataset.reqReadonly === String(!canSend);
    if (existing?.key === key && (line.kind !== "question" || sameAccess)) {
      existing.line = line;
      existing.card.setCanSend(canSend);
      return;
    }
    const card = requestCard(line, key);
    if (!card) {
      // A request can lose its answer controls under the same id. Restore the ordinary question card.
      if (existing?.line.kind === "question") {
        this.requests.delete(line.id);
        existing.card.element.remove();
        this.drawQuestion(existing.line.item);
      }
      return;
    }
    const moved = existing?.line.kind === "question" && existing.line.item !== line.item;
    if (existing && !moved) existing.card.element.replaceWith(card.element);
    else {
      existing?.card.element.remove();
      this.requestsRoot.append(card.element);
    }
    this.requests.set(line.id, { card, line, key });
    if (moved) this.drawQuestion(existing.line.item);
    if (line.kind === "question") this.drawQuestion(line.item);
  }

  closeRequest(line) {
    if (!line || typeof line !== "object" || !isValidRequestId(line.id)) return;
    replayDrafts.delete(line.id);
    const existing = this.requests.get(line.id);
    if (!existing) return;
    this.requests.delete(line.id);
    // A request card in its question item stays there, ended, until the item draws again. After another reason
    // (`state_changed`, `superseded`: race P5) the question can still wait in the terminal: a card that sent nothing
    // gives its place to the ordinary question card again. A card that sent keeps its result.
    if (existing.card.end && this.questionItem(existing.line.item)?.node.contains(existing.card.element)) {
      if (existing.card.getState() === "idle" && !QUESTION_ENDED.has(line.reason)) {
        existing.card.element.remove();
        this.drawQuestion(existing.line.item);
      } else existing.card.end();
    } else existing.card.element.remove();
  }

  // The open question item with this item id, else null.
  questionItem(itemId) {
    if (typeof itemId !== "string" || !itemId) return null;
    for (const item of this.items.values()) {
      if (item.kind === "question" && item.end === null && item.data.item === itemId) return item;
    }
    return null;
  }

  // The request card for this item id, else null.
  questionRequestCard(itemId) {
    if (typeof itemId !== "string" || !itemId) return null;
    for (const entry of this.requests.values()) {
      if (entry.line.kind === "question" && entry.line.item === itemId) return entry.card;
    }
    return null;
  }

  drawQuestion(itemId) {
    const item = this.questionItem(itemId);
    if (item) DRAW.question(item.node, item.data, false, null, item, this);
  }
}

// -- the session and the connection ---------------------------------------------------------------------------------
// noSession: the last problem of this connection is no_session. The bridge sends a found session after a
// session.changed (the only snapshot after the first one), so the line stays until a session.ready after that.
const session = { agent: null, state: null, kind: null, ended: false, endText: "", noSession: false };
let shown = null; // the thread on the page
let building = null; // the thread of a snapshot before its session.ready

const STATES = { idle: "Idle", working: "Working", done: "Done", blocked: "Blocked", error: "Error" };
const NEEDS = { question: "Asks you", permission: "Needs permission", auth: "Needs a login" };
const READ_ONLY = {
  no_record: "the terminal names no session that the chat can use.",
  guessed: "the chat bridge guessed the session of this terminal.",
  unsupported_agent: "no Claude Code and no Pi runs in this terminal.",
  other_machine: "the terminal is on another machine.",
  // The bridge sends one more hello with can_send true when the file appears, and the composer turns on then.
  no_session_file: "the session has no session file yet. Type the first prompt in the terminal itself.",
};
const EXITS = {
  stdin_closed: "The chat bridge ended.",
  signal: "The chat bridge was stopped.",
  terminal_ended: "The terminal ended.",
  stdout_closed: "The chat bridge cannot write any more.",
};
const CLOSED = {
  bridge_exit: "The chat bridge ended.",
  line_too_long: "The chat bridge sent a line above the limit of servr, so servr ended it.",
  ping_timeout: "The page gave no answer in time, so servr closed the connection.",
  bridge_missing: "The Herdr chat bridge is not installed.",
  server_stop: "servr stopped.",
};

const hasOpenQuestion = () => {
  if (!shown) return false;
  for (const { line } of shown.requests.values()) {
    if (line.kind === "question") return true;
  }
  for (const item of shown.items.values()) {
    if (item.kind === "question" && item.end === null) return true;
  }
  return false;
};

const drawWaitingAsk = () => {
  if (!view.waitingAsk) return;
  const show = Boolean(
    shown
    && !session.ended
    && !chat.hasAttribute("data-ended")
    && session.state === "blocked"
    && session.kind !== "permission"
    && session.kind !== "auth"
    && !hasOpenQuestion(),
  );
  view.waitingAsk.hidden = !show;
  view.waitingAsk.textContent = show ? WAITING_ASK_NOTE : "";
};

const setState = (state, kind, msg) => {
  session.state = pick(STATES, state) ? state : null;
  session.kind = session.state === "blocked" && pick(NEEDS, kind) ? kind : null;
  drawComposer();
  view.state.dataset.state = session.state ?? "none";
  view.stateText.textContent = pick(STATES, state) ?? "No state";
  const needs = session.state === "blocked" ? pick(NEEDS, kind) : undefined;
  view.needs.hidden = !needs;
  view.needs.textContent = needs ?? "";
  if (text(msg)) view.needs.title = text(msg);
  else view.needs.removeAttribute("title");
  drawWaitingAsk();
};

const setLive = (mode, words) => {
  view.live.dataset.link = mode;
  view.liveText.textContent = words;
};

const setLoading = (words) => {
  view.loading.hidden = !words;
  view.loading.textContent = words;
};

// -- the composer ---------------------------------------------------------------------------------------------------
const HINT = "Enter sends the message. Shift+Enter adds a line.";
const STOPPED = {
  stopped: "The turn stopped.",
  still_working: "The stop key went out, but the agent still works.",
  exited: "The stop key went out, and the agent ended.",
  unknown: "The stop key went out.",
};
// The ids of this page: a random part and a count, as text, so the bridge gives each one back exactly.
const ID_BASE = Array.from(crypto.getRandomValues(new Uint32Array(2)), (part) => part.toString(36)).join("");
let commands = 0;
// socket: the socket after its hello, else null. reason: `read_only_reason` of that hello, else null. why: the line of a
// composer that is off. pending: id -> { type, item?, card? }.
// readOnly: the read_only_reason of the hello of this socket, or "".
const composer = {
  socket: null, canSend: false, reason: null, readOnly: "", why: "", frameBytes: FRAME_BYTES, pending: new Map(),
};
// A request draft never goes into storage. Hold its controller only across the snapshot being replayed.
const replayDrafts = new Map();
const sentRequests = new Map();
const sendKey = (line, key) => line.kind === "question" ? key : line.id;
const part = {};
const sentence = (words) => (/[.!?]$/.test(words) ? words : `${words}.`);
const waits = (type) => [...composer.pending.values()].some((entry) => entry.type === type);
// The cards can send now. Not after a no_session error: the bridge finds no session that could take an answer.
const canRespondNow = (line) => allowQuestionAnswer && composer.socket !== null && !session.ended && !session.noSession
  && canAnswerCard({ agent: session.agent, canSend: composer.canSend, reason: composer.reason }, line);
const canAnswerNow = () => canRespondNow();
// Follow refusals while their cards are on the page. A withdrawal, closed item or snapshot can
// remove the card even before the browser paints the result. Keep one notice until dismissal or replay.
const refusedCards = new Map();
const syncRefusals = () => {
  for (const [sent, card] of refusedCards) {
    if (card.element.isConnected) {
      if (sent.notice) {
        sent.notice.remove();
        delete sent.notice;
      }
      continue;
    }
    if (!sent.notice) sent.notice = showDetachedResult(card, part.root, () => {
      refusedCards.delete(sent);
      delete sent.notice;
      sent.dismissed = true;
    });
    // Keep only a controller that the snapshot will attach at session.ready.
    if (building?.requests.get(card.element.dataset.reqId)?.card !== card) refusedCards.delete(sent);
  }
};
const requestCard = (line, key) => {
  const canSend = canRespondNow(line);
  const prior = sentRequests.get(sendKey(line, key));
  // Keep the controller that owns a pending command, not a copy of its "sending" state.
  if (canSend && prior?.card && line.kind === "question") return prior.card;
  const card = createRequestController(line, {
    address, remoteMachine, agent: session.agent, canSend,
    onRespond: allowQuestionAnswer ? (payload, controller) => sendRequestRespond(payload, controller) : null,
    prior,
  });
  if (line.kind === "question" && card?.getState() === "refused" && !prior.dismissed) refusedCards.set(prior, card);
  return card;
};

const syncOpenQuestionCards = () => {
  const on = canAnswerNow();
  // No socket on a thread that did not end: the page reconnects, and an open Allow and Deny card says so.
  const reconnecting = composer.socket === null && !session.ended && !chat.hasAttribute("data-ended");
  for (const thread of [shown, building]) {
    if (!thread) continue;
    for (const item of thread.items.values()) {
      if (item.kind !== "question" || item.end !== null) continue;
      if (item.card && item.card.element.dataset.qReadonly === "true" && on) {
        item.card = null;
        item.questionsKey = null;
        DRAW.question(item.node, item.data, false, null, item, thread);
      } else if (item.card) {
        item.card.setCanSend(on);
      }
    }
    for (const reqEntry of thread.requests.values()) {
      // A reconnect's hello cannot reopen a card from the previous socket before the snapshot confirms it.
      const reqOn = thread.socket === composer.socket && canRespondNow(reqEntry.line);
      if (reqEntry.card.element.dataset.reqReadonly === "true" && reqOn) {
        const fresh = requestCard(reqEntry.line, reqEntry.key);
        if (fresh && fresh.element.dataset.reqReadonly === "false") {
          reqEntry.card.element.replaceWith(fresh.element);
          reqEntry.card = fresh;
        }
      } else reqEntry.card.setCanSend(reqOn, reconnecting);
    }
  }
};

// The line of the last prompt and the line of the last Stop, below the text: a result of one never hides the other.
// A reason of the bridge is text.
const lineOf = (type) => (type === "turn.stop" ? part.stopSaid : part.said);
const say = (words, tone = "", type = "prompt.send") => {
  const line = lineOf(type);
  if (!line) return;
  line.textContent = words;
  line.hidden = !words;
  if (words && tone) line.dataset.tone = tone;
  else delete line.dataset.tone;
};

// A pull-down on the thread page reloads it (chat.css), and so does the reload button of the header. While the composer
// holds a draft, a command waits for its result, an open question card holds a pick that is not sent, or a question request
// card holds a pick or typed text that is not sent, the page holds the pull (chat.css) and the button is off, so neither
// loses the draft, the command or the pick. A pick on an ended thread can never go out, so it holds nothing. The guard
// follows after each line of the socket (the reader changes the cards), each click and each input, each draw of the
// composer, and the end of a socket.
const threadEnded = () => session.ended || chat.hasAttribute("data-ended");
// The option labels of each question of a card that can send, in order: `[[label]]`.
const labelsOn = (card) => {
  const labels = [];
  for (const b of card.element.querySelectorAll("button.opt")) {
    (labels[Number(b.dataset.qIndex)] ??= []).push(b.querySelector(".opt-label")?.textContent ?? "");
  }
  return labels;
};
// The picks of one open question card that are not sent: `{item, picks: [[question, option]], card, labels}`, or null.
const picksOn = (card) => {
  if (!card?.element.isConnected) return null;
  const phase = card.getState();
  if (phase !== "idle" && phase !== "refused") return null;
  const picked = [...card.element.querySelectorAll(".opt.picked")];
  if (picked.length === 0) return null;
  const picks = picked.map((b) => [b.dataset.qIndex, b.dataset.optIndex]);
  return { item: card.element.dataset.qItem || "", picks, card, labels: labelsOn(card) };
};
// The unsent picks of the first open question card on the page, or null.
const cardPick = () => {
  for (const item of shown?.items.values() ?? []) {
    const pick = item.kind === "question" && item.end === null ? picksOn(item.card) : null;
    if (pick) return pick;
  }
  return null;
};
// The open question lines of one item, on the page and in the thread that builds.
const openQuestions = (itemId) => [shown, building].flatMap((thread) => [...(thread?.items.values() ?? [])]
  .filter((item) => item.kind === "question" && item.end === null && text(item.data?.item) === itemId));

// The one rule of an unsent input of this thread: the composer text, the picks of a question card, and the pick or
// typed text of a request card (only in memory during a reconnect, never in the kept draft). Each
// is live (in the composer, on a card) or kept (in the kept draft, not restored yet), and holds the move of the open
// queue only while it can still go out on this load (canReturn). Each path that turns an input off for this load puts
// it into the kept draft first (settleKept), and so does each path that takes a card with picks off the page (a new
// snapshot, a new card of the same item: keepPicks). A later load restores the kept draft.
// An input can go out on this load when the composer and the cards can send now, or when a later hello of this load
// can turn them on: before the first hello, while the page connects again, and after a read-only hello for
// no_session_file (only that reason gets a second hello). Not on an ended thread. Picks also need answers on, a session
// that the bridge finds, Claude Code (the only agent whose card can send), and an open question of their item in a form
// that a card can answer, or no snapshot of it yet. The rule reads this state, not the drawn cards: drawComposer runs
// the open queue before it draws the cards again.
const canReturn = (pick = null) => {
  if (threadEnded() || !(composer.socket === null || composer.canSend || composer.readOnly === "no_session_file")) {
    return false;
  }
  if (pick === null) return true;
  if (!allowQuestionAnswer || session.noSession) return false;
  if (composer.socket === null) return true;
  if (!isClaudeAgent(session.agent)) return false;
  const open = openQuestions(pick.item);
  return open.length === 0 || open.some((item) => isQuestionFormSupported(questionsOf(item.data)));
};
const holds = (words, pick) => (Boolean(words) && canReturn()) || (pick !== null && canReturn(pick));
// The picks go into the kept draft with the card that had them and its option labels; they come back on a new card of
// their item with the same labels (DRAW.question).
const keepPicks = (pick) => {
  if (pick === null) return;
  const parts = (one) => JSON.stringify([one.item, one.picks, one.labels]);
  const same = keptPicks !== null && parts(keptPicks) === parts(pick);
  keptPicks = pick;
  if (!same) saveKept();
};
// A live input that cannot go out on this load goes into the kept draft. A kept part ends when it is back: the text
// in openComposer, the picks when the card that has them is on the page and can send now (from then on the card holds
// them; while the card is off, as while the page connects again, the kept draft keeps them for a reload). Kept picks
// of a question that is no longer open can never go out: they are dropped.
const settleKept = () => {
  const words = part.field?.value;
  if (words && !canReturn() && keptText !== words) {
    keptText = words;
    saveKept();
  }
  const live = cardPick();
  if (live !== null && !canReturn(live)) keepPicks(live);
  if (keptPicks === null) return;
  const gone = shown !== null && openQuestions(keptPicks.item).length === 0;
  if (gone || (keptPicks.card?.element.isConnected && canAnswerNow() && canReturn(keptPicks))) {
    keptPicks = null;
    saveKept();
  }
};
// A question request card with a pick or typed text that is not sent (chat-cards.js, `hasUnsent`).
const requestUnsent = () => replayDrafts.size > 0 || [...(shown?.requests.values() ?? [])].some((entry) =>
  entry.card.element.isConnected && entry.card.hasUnsent?.() === true);
// A draft may return as a Pi hook even when the composer cannot send.
const requestReturns = () => !threadEnded()
  && (composer.socket === null || canRespondNow({ type: "request.open", kind: "question", method: "hook" }));
const pullHeld = () => Boolean(part.field?.value) || composer.pending.size > 0
  || (!threadEnded() && (cardPick() !== null || requestUnsent()));
const reloadButton = el("button", "icon-btn");
reloadButton.type = "button";
reloadButton.setAttribute("aria-label", "Reload the thread");
reloadButton.title = "Reload";
reloadButton.append(icon("again"));
reloadButton.addEventListener("click", () => {
  if (!pullHeld()) location.reload();
});
const appHead = chat.querySelector(".app-head");
appHead?.insertBefore(reloadButton, appHead.querySelector(":scope > .theme-pop-wrap"));

const syncPullGuard = () => {
  settleKept();
  const hold = pullHeld();
  document.documentElement.toggleAttribute("data-chat-hold", hold);
  reloadButton.disabled = hold;
  oldest?.check();
};
// A pick on a question card is a click; the card sets its pick before the click reaches the document. Typed text on a
// question request card is an input.
document.addEventListener("click", syncPullGuard);
document.addEventListener("input", syncPullGuard);

const drawComposer = () => {
  syncPullGuard();
  if (!part.root) return;
  const on = composer.socket !== null && composer.canSend && !session.ended;
  const sending = waits("prompt.send");
  const stopping = allowStop && waits("turn.stop");
  part.root.classList.toggle("off", !on);
  part.field.disabled = !on;
  part.field.readOnly = sending;
  part.field.placeholder = on ? `Message ${agentName(session.agent)}` : "";
  part.root.setAttribute("aria-busy", String(sending || stopping));
  part.send.disabled = !on || sending;
  if (allowStop && part.stop) {
    part.stop.hidden = !(on && session.state === "working");
    part.stop.disabled = stopping;
    part.stopText.textContent = stopping ? "Stopping" : "Stop";
  }
  part.hint.textContent = on ? HINT : composer.why;
  part.hint.classList.toggle("tip", on);
  syncOpenQuestionCards();
};

const setTray = (line) => {
  const model = text(line.model);
  const thinking = text(line.thinking);
  const cwd = text(line.cwd);
  const folder = cwd.split("/").filter(Boolean).pop() ?? "";
  part.model.textContent = model;
  part.model.hidden = !model;
  part.thinking.replaceChildren("Thinking ", el("b", "", thinking));
  part.thinking.hidden = !thinking;
  part.folder.replaceChildren(icon("folder"), el("b", "", folder || cwd));
  part.folder.hidden = !cwd;
  part.folder.title = cwd;
  part.rule.hidden = !(model || thinking) || !cwd;
};

// One frame for one command, with a new id. A frame above the limit of servr does not go: servr would close the
// socket before it reads the frame, and the command would reach no bridge.
const sendCommand = (type, fields) => {
  const socket = composer.socket;
  if (!socket || socket.readyState !== WebSocket.OPEN) return;
  commands += 1;
  const id = `${ID_BASE}-${commands}`;
  const frame = JSON.stringify({ type, id, ...fields });
  const bytes = new TextEncoder().encode(frame).length;
  if (bytes > composer.frameBytes) {
    say(`Not sent: the message is too long for one frame of servr (${bytes} bytes, at most ${composer.frameBytes}).`,
      "bad");
    return;
  }
  composer.pending.set(id, { type });
  say(type === "prompt.send" ? "The message goes to the chat bridge." : "Stop goes to the chat bridge.", "wait", type);
  socket.send(frame);
  drawComposer();
  if (bgPauseAfterPending && document.hidden && composer.pending.size === 0) {
    pauseInBackground();
  }
};

const sendQuestionAnswer = (payload, card) => {
  const socket = composer.socket;
  // As for a request: after a reconnect, only the snapshot of this socket can confirm the item of the card.
  if (!allowQuestionAnswer || !socket || socket.readyState !== WebSocket.OPEN || !composer.canSend || session.ended
      || shown?.socket !== socket) {
    card.setOutcome("refused", "the connection is not ready");
    return;
  }
  const alreadyPending = [...composer.pending.values()].some(
    (entry) => entry.type === "question.answer" && entry.item === payload.item,
  );
  if (alreadyPending) {
    card.setOutcome("refused", "another answer was pending when you tapped Send");
    return;
  }
  commands += 1;
  const id = `${ID_BASE}-${commands}`;
  const frame = JSON.stringify({ type: "question.answer", id, item: payload.item, answers: payload.answers });
  const bytes = new TextEncoder().encode(frame).length;
  const limit = Math.min(composer.frameBytes, QUESTION_ANSWER_BYTES);
  if (bytes > limit) {
    card.setOutcome("refused", `the answer is too long (${bytes} bytes, at most ${limit})`);
    return;
  }
  composer.pending.set(id, { type: "question.answer", item: payload.item, card });
  syncPullGuard();
  socket.send(frame);
};

const sendRequestRespond = (payload, card) => {
  const socket = composer.socket;
  // Recheck the same live request. Only a Pi hook can answer on a read-only remote stream.
  const entry = shown?.requests.get(payload.request_id);
  const allowed = entry?.card === card && shown.socket === socket && canRespondNow(entry.line);
  if (!socket || socket.readyState !== WebSocket.OPEN || !allowed) {
    card.setOutcome("refused", "the connection is not ready");
    return;
  }
  const key = sendKey(entry.line, entry.key);
  if (sentRequests.has(key)) return;
  commands += 1;
  const id = `${ID_BASE}-${commands}`;
  // Only question requests carry answers.
  const frame = JSON.stringify({
    v: 1, type: "request.respond", id,
    request_id: payload.request_id, session: payload.session, decision: payload.decision,
    ...(Array.isArray(payload.answers) ? { answers: payload.answers } : {}),
  });
  const bytes = new TextEncoder().encode(frame).length;
  const limit = Math.min(composer.frameBytes, QUESTION_ANSWER_BYTES);
  if (bytes > limit) {
    card.setOutcome("refused", `the response is too long (${bytes} bytes, at most ${limit})`);
    return;
  }
  const sent = { decision: payload.decision, phase: "sending", card };
  sentRequests.set(key, sent);
  composer.pending.set(id, { type: "request.respond", sent, card });
  syncPullGuard();
  socket.send(frame);
};

const sendPrompt = () => {
  if (!part.field || part.field.disabled || waits("prompt.send")) return;
  sendCommand("prompt.send", { text: part.field.value });
};

const sendStop = () => {
  if (!allowStop || !part.stop || part.stop.hidden || waits("turn.stop")) return;
  sendCommand("turn.stop", {});
};

const build = () => {
  const tray = el("div", "tray");
  part.model = el("span", "mono");
  part.thinking = el("span", "fact");
  part.rule = el("span", "rule");
  part.folder = el("span", "fact");
  part.pane = el("span", "fact end");
  part.pane.append("pane ", el("b", "", address));
  tray.append(part.model, part.thinking, part.rule, part.folder, part.pane);
  setTray({});
  part.field = el("textarea");
  part.field.setAttribute("aria-label", "Message");
  part.said = el("p", "said");
  part.said.setAttribute("role", "status");
  part.hint = el("span", "hint");
  part.send = el("button", "send");
  part.send.type = "button";
  part.send.setAttribute("aria-label", "Send the message");
  part.send.title = "Send the message";
  part.send.append(icon("up"));
  const actions = el("div", "actions");
  part.root = el("div", "composer");
  if (allowStop) {
    part.stopSaid = el("p", "said");
    part.stopSaid.setAttribute("role", "status");
    part.stop = el("button", "btn stop");
    part.stop.type = "button";
    const square = el("i");
    square.setAttribute("aria-hidden", "true");
    part.stopText = el("span", "", "Stop");
    part.stop.append(square, part.stopText);
    actions.append(part.hint, part.stop, part.send);
    part.root.append(tray, part.field, part.said, part.stopSaid, actions);
    part.stop.addEventListener("click", sendStop);
    say("", "", "turn.stop");
  } else {
    actions.append(part.hint, part.send);
    part.root.append(tray, part.field, part.said, actions);
  }
  say("");
  view.place.replaceChildren(part.root);
  part.field.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    // A held key sends one time: a repeat could send the same text again after an unconfirmed answer.
    if (!event.repeat) sendPrompt();
  });
  part.field.addEventListener("input", () => {
    syncPullGuard();
    for (const type of ["prompt.send", "turn.stop"]) {
      const line = lineOf(type);
      if (line && line.dataset.tone === "ok") say("", "", type);
    }
  });
  part.send.addEventListener("click", sendPrompt);
};

// The hello of the bridge: the composer follows can_send of this connection, on a local and on a remote thread.
const openComposer = (hello, socket) => {
  if (!part.root) build();
  composer.socket = socket;
  composer.canSend = hello.can_send === true;
  const reason = hello.read_only_reason;
  composer.reason = typeof reason === "string" ? reason : null;
  composer.readOnly = !composer.canSend && typeof reason === "string" ? reason : "";
  const why = typeof reason === "string" ? pick(READ_ONLY, reason) ?? `${reason}.`
    : "the terminal or the chat bridge ended before the bridge read the session.";
  composer.why = composer.canSend ? "" : `Read only: ${why}`;
  // The kept text goes only into a composer that can send: a read-only composer leaves it in the kept entry. The field
  // holds text here only when that text is the kept text (settleKept); other text stays, and the kept text follows it.
  if (composer.canSend && keptText !== null) {
    const typed = part.field.value;
    part.field.value = !typed || typed === keptText ? keptText : `${typed}\n\n${keptText}`;
    keptText = null;
    saveKept();
  }
  drawComposer();
  if (bgPauseAfterPending && document.hidden && composer.pending.size === 0) {
    pauseInBackground();
  }
};

// The answer of the bridge to a command of this page, matched by its id. An answer with another id is none of this
// page (the shared answer before hello has a null id).
const showResult = (line) => {
  const entry = typeof line.id === "string" ? composer.pending.get(line.id) : undefined;
  if (!entry) return;
  composer.pending.delete(line.id);
  const reason = text(line.reason);
  if (entry.type === "question.answer" || entry.type === "request.respond") {
    if (entry.sent) Object.assign(entry.sent, { phase: "done", card: null, result: line.result, reason });
    entry.card.setOutcome(line.result, reason);
    if (line.result === "refused" && entry.card.element.dataset.reqKind === "question") {
      refusedCards.set(entry.sent, entry.card);
    } else showDetachedResult(entry.card, part.root);
    if (bgPauseAfterPending && document.hidden && composer.pending.size === 0) {
      pauseInBackground();
    }
    return;
  }
  const { type } = entry;
  if (line.result === "accepted" && type === "prompt.send") {
    part.field.value = "";
    say("Sent: the agent got the message.", "ok", type);
  } else if (line.result === "accepted") {
    say(pick(STOPPED, reason) ?? "The stop key went out.", "ok", type);
  } else if (line.result === "refused") {
    const what = type === "prompt.send" ? "Not sent" : "Stop not sent";
    say(reason ? `${what}: ${sentence(reason)}` : `${what}.`, "bad", type);
  } else {
    // unconfirmed, and each result that this page does not know: the command can have taken effect.
    const what = type === "prompt.send" ? "The message may have gone out" : "The stop key may have gone out";
    say(`${what}${reason ? ` (${reason})` : ""}. Look at the terminal before you send it again.`, "warn", type);
  }
  drawComposer();
  if (bgPauseAfterPending && document.hidden && composer.pending.size === 0) {
    pauseInBackground();
  }
};

// The socket closed: a command with no answer can have taken effect.
const lostPending = () => {
  const entries = [...composer.pending.values()];
  composer.pending.clear();
  composer.socket = null;
  const types = new Set(entries.map((entry) => entry.type));
  if (types.has("prompt.send")) {
    say("The connection ended before the answer of the chat bridge. The message may have gone out: look at the "
      + "terminal before you send it again.", "warn");
  }
  if (types.has("turn.stop")) {
    say("The connection ended before the answer to Stop. The stop key may have gone out: look at the terminal.",
      "warn", "turn.stop");
  }
  for (const entry of entries) {
    if (entry.type === "question.answer" || entry.type === "request.respond") {
      if (entry.sent) Object.assign(entry.sent, { phase: "lost", card: null });
      entry.card.setLost();
      showDetachedResult(entry.card, part.root);
    }
  }
  syncPullGuard();
};

// Servr checks the session before forwarding commands. The close reason only
// selects the text and a local link; the socket cannot supply a destination.
const showEnd = (words, { expired = false } = {}) => {
  setLive("ended", "Ended");
  setLoading("");
  view.ended.replaceChildren(el("span", "", words), " ");
  const again = el("a", "", expired ? "Log in again" : "Load the page again");
  again.href = expired ? `/login?next=${encodeURIComponent(location.pathname)}` : location.pathname;
  view.ended.append(again);
  view.ended.hidden = false;
  chat.dataset.ended = "";
  drawWaitingAsk();
  syncOpenQuestionCards();
  syncPullGuard();
  keepEnd();
};

// True when servr answers that this page has no login session. False also when servr gives no answer, or none in
// LOGIN_WAIT: a reply that never comes must not stop the new tries.
const loggedOut = async (controller) => {
  const timer = setTimeout(() => controller.abort(), LOGIN_WAIT);
  try {
    return (await fetch("/api/login", { cache: "no-store", signal: controller.signal })).status === 401;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
    if (loginAbort === controller) loginAbort = null;
  }
};

const target = () => building ?? shown;

// The thread leaves the page, and the loading line shows until the next session.ready. The place of the view stays
// for the thread of the next snapshot.
const drop = (words) => {
  place = area.scrollTop;
  shown = null;
  view.thread.replaceChildren();
  view.requests?.replaceChildren();
  // The page moves the view to the top: that scroll is not the reader's own.
  lastY = 0;
  view.earlier.hidden = true;
  drawWaitingAsk();
  setLoading(words);
};

// One line of the bridge or one frame of servr. A line of an unknown type is ignored.
const READ = {
  hello(line, socket) {
    session.agent = line.agent ?? null;
    view.agent.textContent = agentName(session.agent);
    openComposer(line, socket);
  },
  "session.snapshot"(line) {
    // A snapshot after a lost socket: the thread of the last connection is not shown with the new header. Its unsent
    // picks go into the kept draft first, and come back on the card of the new snapshot. (A new session drops its
    // thread with no keep: a question of the last session can never go out.)
    keepPicks(cardPick());
    if (shown) {
      for (const [id, entry] of shown.requests) {
        if (entry.card.element.isConnected && entry.card.hasUnsent?.() && isTextQuestion(entry.line)) {
          replayDrafts.set(id, entry);
        }
      }
      drop("The session loads.");
    }
    building = new Thread();
    const model = [text(line.model), text(line.thinking)].filter(Boolean).join(", ");
    view.model.textContent = model;
    const cwd = text(line.cwd);
    const sep = /^[A-Za-z]:[\\/]/.test(cwd) || cwd.startsWith("\\\\") ? /[\\/]/ : "/";
    const folder = cwd.split(sep).filter(Boolean).pop() || cwd;
    if (folder) {
      const host = remoteMachine || hostName || address;
      const parts = [];
      if (host) parts.push(el("span", "where-host", `${host} · `));
      parts.push(el("span", "where-folder", folder));
      view.where.replaceChildren(...parts);
      view.where.title = cwd;
    } else {
      view.where.textContent = remoteMachine || hostName || address;
      view.where.removeAttribute("title");
    }
    if (part.root) setTray(line);
    setState(line.state, line.kind, null);
    const total = number(line.turns_total);
    const sent = number(line.turns_sent);
    building.earlier = total !== null && sent !== null && total > sent ? total - sent : 0;
  },
  "session.ready"() {
    if (!building) return;
    shown = building;
    building = null;
    view.thread.replaceChildren(shown.root);
    shown.root = view.thread;
    if (view.requests) {
      view.requests.replaceChildren(shown.requestsRoot);
      shown.requestsRoot = view.requests;
    }
    for (const [id, draft] of replayDrafts) {
      const live = shown.requests.get(id);
      if (live?.key !== draft.key || !live.card.element.isConnected || !canRespondNow(live.line)) continue;
      live.card.element.replaceWith(draft.card.element);
      live.card = draft.card;
      live.card.setCanSend(true);
    }
    replayDrafts.clear();
    view.earlier.hidden = !shown.earlier;
    const verb = shown.earlier === 1 ? "is" : "are";
    const earlier = `${plural(shown.earlier, "earlier turn")} of this session ${verb} not shown.`;
    view.earlier.textContent = shown.earlier ? earlier : "";
    if (!session.noSession) view.problem.hidden = true;
    drawWaitingAsk();
    setLoading("");
    // A reader who did not follow keeps the place in the thread of the same session after a new connection.
    if (!follow) area.scrollTop = place;
  },
  "session.state"(line) {
    setState(line.state, line.kind, line.msg);
  },
  "session.changed"() {
    building = null;
    sentRequests.clear();
    replayDrafts.clear();
    session.noSession = false;
    // A question of the last session can never go out: its kept picks go too, from memory and the kept draft.
    if (keptPicks !== null) {
      keptPicks = null;
      saveKept();
    }
    // The state of the last session does not show Stop: the snapshot of the new one brings its state.
    setState(null, null, null);
    // A new session starts at its end.
    follow = true;
    drop("The terminal started a new session. It loads.");
  },
  "turn.start"(line) {
    if (number(line.turn) !== null) target()?.turn(line.turn, line);
  },
  "turn.end"(line) {
    target()?.end(line);
  },
  "item.removed"(line) {
    const current = target();
    current?.remove(line);
    if (current === shown) drawWaitingAsk();
  },
  "request.open"(line) {
    target()?.putRequest(line);
    drawWaitingAsk();
  },
  "request.closed"(line) {
    target()?.closeRequest(line);
    drawWaitingAsk();
  },
  error(line) {
    if (line.code === "busy" || line.fatal === true) {
      session.ended = true;
      session.endText = line.code === "busy"
        ? (text(line.text) || BUSY_NOTE)
        : (text(line.text) || "The chat bridge stopped with an error.");
      composer.why = noSendWhy(": the chat bridge ended.");
      drawComposer();
      drawWaitingAsk();
      return;
    }
    session.noSession = line.code === "no_session";
    view.problem.textContent = text(line.text);
    view.problem.hidden = !text(line.text);
    // The cards follow noSession (canAnswerNow): off after no_session, on again after another problem.
    drawComposer();
  },
  exit(line) {
    if (!session.ended) session.endText = pick(EXITS, line.reason) ?? "The chat bridge ended.";
    session.ended = true;
    composer.why = noSendWhy(": the chat bridge ended.");
    drawComposer();
    drawWaitingAsk();
  },
  "command.result"(line) {
    showResult(line);
  },
  "servr.hello"(line) {
    const limits = line.limits && typeof line.limits === "object" ? line.limits : {};
    composer.frameBytes = number(limits.command_bytes) ?? FRAME_BYTES;
  },
  "servr.error"() {
    if (composer.pending.size === 1) {
      const [[id, entry]] = [...composer.pending.entries()];
      if (entry.type === "question.answer" || entry.type === "request.respond") {
        const msg = entry.type === "request.respond" ? "servr refused the response frame" : "servr refused the answer frame";
        showResult({ id, result: "refused", reason: msg });
        return;
      }
    }
    if (part.root) say("servr gave a frame of this page to no chat bridge: the frame was no command.", "bad");
  },
  "servr.rtt"(line) {
    const ms = number(line.ms);
    if (ms !== null) setLive("live", `Live ${ms < 10 ? ms.toFixed(2) : Math.round(ms)} ms`);
  },
};
for (const type of Object.keys(KINDS)) {
  READ[type] = (line) => {
    if (number(line.turn) !== null && typeof line.item === "string") {
      const current = target();
      // A line of another kind with the key of a question item replaces the question card.
      const was = current?.items.get(current.key(line))?.kind;
      current?.put(line);
      if (current === shown && (KINDS[type] === "question" || was === "question")) drawWaitingAsk();
    }
  };
}

// -- read-only screen fallback (fetches GET /chat/screen/<address> only; sends no keys and no other command) --------
const screenBtn = byId("screen-btn");
const screenPanel = byId("screen-panel");
const screenClose = byId("screen-close");
const screenRefresh = byId("screen-refresh");
const screenLoader = screenPanel ? createScreenLoader({
  address,
  textEl: byId("screen-text"),
  cutEl: byId("screen-cut"),
  statusEl: byId("screen-status"),
  refreshBtn: screenRefresh,
}) : null;

const setScreenOpen = (open) => {
  if (!screenPanel || !screenBtn || !screenLoader) return;
  screenPanel.hidden = !open;
  screenBtn.setAttribute("aria-expanded", String(open));
  if (open) {
    screenLoader.load();
    screenClose?.focus({ preventScroll: true });
  } else {
    screenLoader.abort();
    screenBtn.focus({ preventScroll: true });
  }
};

if (screenBtn && screenPanel && screenLoader) {
  screenBtn.addEventListener("click", () => setScreenOpen(screenPanel.hidden));
  screenClose?.addEventListener("click", () => setScreenOpen(false));
  screenRefresh?.addEventListener("click", () => screenLoader.load());
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !screenPanel.hidden) setScreenOpen(false);
  });
  if (location.hash === "#screen") setScreenOpen(true);
}

let wait = FIRST_WAIT;
let busyRetried = false;
let countdown = null;
let reconnectTimer = null;
let loginAbort = null;
let connectGen = 0;
let activeSocket = null;
let bgTimer = null;
let bgDeadlineTimer = null;
let bgHiddenAt = null;
let bgPauseAfterPending = false;
let pausedInBackground = false;
const isPhoneContext = () => (isTailnet || (typeof window.matchMedia === "function"
  && (window.matchMedia("(max-width: 720px)").matches || window.matchMedia("(display-mode: standalone)").matches)));

const clearBackgroundTimers = () => {
  clearTimeout(bgTimer);
  bgTimer = null;
  clearTimeout(bgDeadlineTimer);
  bgDeadlineTimer = null;
  bgHiddenAt = null;
  bgPauseAfterPending = false;
};

const cancelReconnect = () => {
  connectGen += 1;
  clearTimeout(reconnectTimer);
  reconnectTimer = null;
  clearInterval(countdown);
  countdown = null;
  if (loginAbort) {
    loginAbort.abort();
    loginAbort = null;
  }
};

const pauseInBackground = () => {
  clearBackgroundTimers();
  if (!document.hidden || session.ended || pausedInBackground) return;
  pausedInBackground = true;
  cancelReconnect();
  if (activeSocket) {
    try {
      activeSocket.close(1000);
    } catch {
      // Ignore close errors.
    }
  } else {
    setLive("connecting", "Paused");
  }
};

const connect = () => {
  cancelReconnect();
  const prev = activeSocket;
  activeSocket = null;
  if (prev) {
    if (composer.socket === prev) lostPending();
    try {
      prev.close(1000);
    } catch {
      // Ignore close errors.
    }
  }
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(`${scheme}//${location.host}/chat/ws/${address}`);
  activeSocket = socket;
  let opened = null;
  let closed = null; // the reason of servr.closed
  let busy = false;
  session.ended = false;
  session.endText = "";
  session.noSession = false;
  building = null;
  // The state of the last connection does not show Stop: the snapshot of this one brings its state.
  setState(null, null, null);

  socket.addEventListener("open", () => {
    if (activeSocket !== socket) return;
    opened = Date.now();
    setLive("live", "Live");
  });

  socket.addEventListener("message", (event) => {
    if (activeSocket !== socket) return;
    let line;
    try {
      line = JSON.parse(event.data);
    } catch {
      return;
    }
    if (!line || typeof line !== "object" || Array.isArray(line)) return;
    if (line.type === "servr.closed") {
      closed = text(line.reason) || "unknown";
      return;
    }
    // A short inbox read may hold the last remote slot. Do not end the page on the first busy and exit.
    if (!busyRetried && line.type === "error" && line.code === "busy") {
      busy = true;
      return;
    }
    if (busy && line.type === "exit") return;
    if (line.type === "session.ready") busyRetried = false;
    const read = pick(READ, line.type);
    if (!read) return;
    read(line, socket);
    syncRefusals();
    // A line can change a card (a result, a removed or a replaced item, an end): the guard follows after the line.
    syncPullGuard();
    keepEnd();
  });

  socket.addEventListener("close", () => {
    if (activeSocket !== socket) return;
    activeSocket = null;
    lostPending();
    if (pausedInBackground) {
      setLive("connecting", "Paused");
      return;
    }
    composer.why = noSendWhy(" until the connection is back.");
    drawComposer();
    if (closed === "session_end") {
      composer.why = noSendWhy(": the session of this page ended.");
      drawComposer();
      showEnd("The session of this page ended, so servr closed the connection.");
      return;
    }
    if (busy && (closed === null || closed === "bridge_exit")) {
      busyRetried = true;
      wait = FIRST_WAIT;
    } else if (session.ended || CLOSED_FOR_GOOD.includes(closed)) {
      composer.why = noSendWhy(": the connection ended.");
      drawComposer();
      if (closed === "bridge_missing") view.missing.hidden = false;
      showEnd(session.endText || pick(CLOSED, closed) || "The connection ended.");
      return;
    }
    // Only a socket that lived for a while starts with the first wait again, so a bridge that ends at once is not
    // started each second.
    if (opened !== null && Date.now() - opened >= LONGEST_WAIT) wait = FIRST_WAIT;
    let left = Math.round(wait / 1000);
    setLive("retry", `Reconnecting, next try in ${left}s`);
    countdown = setInterval(() => {
      left -= 1;
      if (left > 0) setLive("retry", `Reconnecting, next try in ${left}s`);
    }, 1000);
    const gen = connectGen;
    reconnectTimer = setTimeout(async () => {
      reconnectTimer = null;
      clearInterval(countdown);
      countdown = null;
      if (gen !== connectGen || pausedInBackground || activeSocket !== null) return;
      setLive("retry", "Reconnecting");
      const controller = new AbortController();
      loginAbort = controller;
      const out = await loggedOut(controller);
      if (gen !== connectGen || pausedInBackground || activeSocket !== null) return;
      if (out) {
        composer.why = noSendWhy(": the login of this page ended.");
        drawComposer();
        showEnd("The login of this page ended.", { expired: true });
        return;
      }
      connect();
    }, wait);
    wait = Math.min(wait * 2, LONGEST_WAIT);
  });
};

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    clearBackgroundTimers();
    if (!isPhoneContext()) return;
    if (reconnectTimer !== null || loginAbort !== null) {
      cancelReconnect();
      if (!session.ended && !chat.hasAttribute("data-ended")) {
        pausedInBackground = true;
        setLive("connecting", "Paused");
      }
      return;
    }
    if (!activeSocket || session.ended) return;
    bgHiddenAt = Date.now();
    bgTimer = setTimeout(() => {
      bgTimer = null;
      if (!document.hidden || session.ended) return;
      if (composer.pending.size === 0) {
        pauseInBackground();
        return;
      }
      const elapsed = Date.now() - (bgHiddenAt ?? Date.now());
      const remaining = BG_DEADLINE_MS - elapsed;
      if (remaining <= 0) {
        pauseInBackground();
        return;
      }
      bgPauseAfterPending = true;
      bgDeadlineTimer = setTimeout(() => {
        bgDeadlineTimer = null;
        if (document.hidden && bgPauseAfterPending) pauseInBackground();
      }, remaining);
    }, BG_PAUSE_MS);
  } else {
    clearBackgroundTimers();
    const shouldResume = pausedInBackground || (isPhoneContext() && (reconnectTimer !== null || loginAbort !== null));
    if (shouldResume) {
      pausedInBackground = false;
      cancelReconnect();
      if (!activeSocket && !session.ended && !chat.hasAttribute("data-ended")) {
        wait = FIRST_WAIT;
        setLive("connecting", "Connecting");
        connect();
      }
    }
  }
});

oldest = mountOldest({
  address,
  busy: () => composer.pending.size > 0,
  // The same rule for the live inputs and the kept ones (canReturn).
  held: () => holds(part.field?.value, cardPick()) || (requestUnsent() && requestReturns())
    || Boolean(part.root?.querySelector("[data-answer-notice]")),
  keptReturns: () => holds(keptText, keptPicks),
  // Also the parts of a kept draft that this page did not restore yet.
  keep: () => {
    const words = part.field?.value || keptText || "";
    const pick = cardPick() ?? keptPicks;
    if (words || pick) keepDraft(address, { text: words, ...(pick ? { item: pick.item, picks: pick.picks } : {}) });
    if (pick) keepLabels(pick);
  },
});

setLoading("The session loads.");
connect();
