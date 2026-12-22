import { A2UI_BASIC_CATALOG, A2UI_LIMITS, A2UI_MAX_LENGTH, A2UI_OPTION_DETAILS, A2UI_READ_ONLY, A2UI_VERSION, createA2uiHost } from "./a2ui.js";
import { createSessionPreview } from "./compare-a2ui.js";
import { mountFrameZoom } from "./frame-zoom.js";
import {
  PICKR_LIMITS, PICKR_OVERLAY_ATTR, applyPickrKey, chainAtPoint, chainFromElement,
  createWheelStepper, findByPath, hoverSelection, labelPlace, partName, partPathString, partStep,
  partText, renderTextBlocks, safeDom, spliceParts, stepSelection,
} from "./pickr.js";

// These codes prove that the server did not save the request. Anything else stays unresolved.
const NOT_SAVED = new Set(["INVALID_REQUEST", "INVALID_ID", "ACTION_CONFLICT", "INVALID_TRANSITION", "STALE_ROUND", "NOT_FOUND", "FORBIDDEN", "UNAUTHORIZED", "WRITE_FAILED"]);
const VIEWS = { columns: "Side by side", single: "One option" };
const SESSION = /^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$/;
// A row of a readable session opens its mode workspace. A row of an unreadable record shows its error code only.
const isCompare = (row) => row?.type === "compare" && !row.error;
const isFeedback = (row) => row?.type === "feedback" && !row.error;
/** A record time in the local time of the browser, as YYYY-MM-DD HH:MM. */
function localTime(value, fallback = "unknown") {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) return fallback;
  const two = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}`;
}
// The order of two texts, such as two ISO times or two session IDs.
const order = (a, b) => String(a ?? "") < String(b ?? "") ? -1 : String(a ?? "") > String(b ?? "") ? 1 : 0;
/** The surface ID of the decision panel. */
export const DECISION = "decision";
/** The picker value of "No option fits". An optionId is never empty, so the two never clash. */
export const NO_FIT = "";
/** The picker value of the Next round card "From my comments and note". A roundId is never empty, so the two never clash. */
export const FROM_FEEDBACK = "";
/** The `nextRound` of a round from the pick, the comments and the note: FEEDBACK_ROUND of src/compare-store.js. */
export const FEEDBACK_ROUND = "@feedback";
// LIMITS.text of src/compare-store.js: the most characters of the note and of each column comment.
const TEXT_MAX = 8000;
const LAST_ROUND = 20; // LIMITS.rounds of src/compare-store.js: a session of this round takes no nextRound.
// The cut of a text or markdown preview in a card of the decision panel: at most this many characters and lines.
// Seven cards hold at most 4200 characters of preview text. An HTML preview goes by the path of its frame.
const PREVIEW_CHARS = 600, PREVIEW_LINES = 8;

// The text of a text-like preview: from the first character that is not blank, at most PREVIEW_CHARS characters, with
// no blank lines (a small box has no room for them), and then the first PREVIEW_LINES lines. The cut starts after the
// leading blank text, so a long indent does not use up the cut. Markdown stays source text, as in the option columns.
// Empty when no text is left.
function previewText(content) {
  const first = content.search(/\S/);
  if (first < 0) return "";
  // A character takes at most two UTF-16 units, so this slice holds the first PREVIEW_CHARS characters.
  const head = Array.from(content.slice(first, first + PREVIEW_CHARS * 2 + 1)).slice(0, PREVIEW_CHARS).join("");
  return head.replace(/\r\n?/g, "\n").replace(/\n\s*\n/g, "\n").split("\n").slice(0, PREVIEW_LINES).join("\n").trimEnd();
}

/** The text of a submitted result: the pick, the next round that the owner asked for, the Pickr mark count, the note and the outcome of the agent. */
export function resultText(view) {
  const label = view.options.find((item) => item.optionId === view.result.pick)?.label;
  const round = view.result.nextRound === undefined ? null : view.result.nextRound === FEEDBACK_ROUND ? "from your comments and note"
    : view.nextRounds?.find((item) => item.roundId === view.result.nextRound)?.label ?? view.result.nextRound;
  const count = Array.isArray(view.result.pickr) ? view.result.pickr.length : 0;
  const marks = count ? ` Pickr marks: ${count}.` : "";
  return `${view.result.pick === null ? "You picked no option." : `You picked ${label}.`}${round === null ? "" : ` Next round: ${round}.`}${marks}${view.result.note ? ` Note: ${view.result.note}` : ""}${view.outcome ? ` Outcome: ${view.outcome.summary}` : ""}`;
}

/**
 * True when the open panel of this draft shows the Next round cards: the session has suggestions, it is not the last
 * round, and the draft has a selection in "Pick one option" (an option or "No option fits"), now or earlier.
 */
export function showsNextCards(view, draft) {
  return Boolean(view.nextRounds) && (view.round ?? 1) < LAST_ROUND && Boolean(draft.pick || draft.none || draft.chose);
}

/**
 * The A2UI v1.0 messages of the decision panel, from the session view and the draft of the page. An open session gets a
 * picker with one entry per option and "No option fits", the note, Submit (done) and Next round; a submitted session
 * gets its result. A session of round 20, the last round of a chain, gets no Next round button.
 * After the first selection in the first picker (`showsNextCards`), a view with `nextRounds` also gets a second
 * picker: "From my comments and note" (the default) and one entry per suggestion of the agent.
 * The data model holds `/pick` (a list of one picker value), `/next` (the same, only with the second picker), `/note`,
 * `/commented` (true while a comment of an option column has text), `/overlong` (true while a comment of an option column
 * has more than TEXT_MAX characters: then both buttons refuse) and `/locked` (true while a request is in flight or not
 * confirmed: then the pickers, the note and the buttons take no change).
 * Both buttons send the action `submit` with the session of the view; the context `button` names the button.
 * Each option card and each Next round card with a `preview` shows a small preview (`walkr_optionDetails`): the cut text
 * of a text or markdown content, or the frame of an HTML content by its path under `frames`, the base of the option
 * frames of the page. Without `frames`, an HTML content gets no preview. A submitted session shows no preview.
 * An open panel that is over the size limit of one A2UI call (`A2UI_LIMITS.bytes`, the size rule of
 * `checkA2uiMessages`) is built again without the previews, and then also without the summaries of the option cards and
 * of the Next round cards. The labels, the pickers, the note and the buttons stay, so a long note or a pending submit
 * still shows. The option columns still show each option summary.
 */
export function decisionMessages(view, draft, { locked = false, frames = null, surfaceId = DECISION, status = false } = {}) {
  if (view.status !== "open") {
    return panel([{ id: "root", component: "Column", children: ["title", "result"] }, panelTitle(), { id: "result", component: "Text", text: resultText(view) }], undefined, surfaceId);
  }
  const levels = [{ previews: true, described: true }, { previews: false, described: true }, { previews: false, described: false }];
  for (const [index, level] of levels.entries()) {
    const messages = openPanel(view, draft, locked, { ...level, frames, surfaceId, status });
    if (index === levels.length - 1 || new TextEncoder().encode(JSON.stringify(messages)).length <= A2UI_LIMITS.bytes) return messages;
  }
}

const panel = (components, dataModel, surfaceId = DECISION) => [{ version: A2UI_VERSION, createSurface: { surfaceId, catalogId: A2UI_BASIC_CATALOG, components, ...(dataModel ? { dataModel } : {}) } }];
const panelTitle = () => ({ id: "title", component: "Text", text: "Your decision", variant: "h2" });

// The messages of an open panel. `described`: the option cards and the Next round cards show the summaries of the agent.
// `previews`: they show the previews of their content too. `status`: adds a Text bound to `/status` for socket errors.
function openPanel(view, draft, locked, { previews, described, frames, surfaceId = DECISION, status = false }) {
  // The preview key of one card, from a content `{ format, content }`: a cut text, or the frame path of an HTML content.
  const frameOf = (...steps) => frames ? [frames, view.sessionId, ...steps.map(encodeURIComponent)].join("/") : null;
  const sketch = (item, frame) => {
    if (!previews || !item) return {};
    if (item.format === "html") return frame ? { preview: { frame } } : {};
    const text = previewText(item.content);
    return text ? { preview: { text } } : {};
  };
  const details = view.options.map((item) => ({
    value: item.optionId, ...(described && item.summary ? { description: item.summary } : {}), ...(item.optionId === view.recommended ? { recommended: true } : {}),
    ...sketch(item, frameOf(item.optionId)),
  }));
  const path = (pointer) => ({ "@path": pointer });
  const call = (name, args) => ({ "@call": name, args });
  const lockPath = path("/locked");
  // Next round asks for one more round. A session of the last round has Submit (done) only.
  const more = (view.round ?? 1) < LAST_ROUND;
  const suggests = more && Boolean(view.nextRounds);
  const cards = showsNextCards(view, draft);
  // The meaning of Next round, after the first selection: a round from the comments and the note (the default), or one
  // suggestion of the agent. A session without suggestions has only the first meaning, so it shows no second picker.
  const next = cards ? [{
    id: "next", component: "ChoicePicker", label: "Next round", variant: "mutuallyExclusive", value: path("/next"),
    options: [{ label: "From my comments and note", value: FROM_FEEDBACK }, ...view.nextRounds.map((item) => ({ label: item.label, value: item.roundId }))],
    "@metadata": { extensions: {
      [A2UI_OPTION_DETAILS]: [{ value: FROM_FEEDBACK, description: "The agent prepares a new round from your pick, your comments and your note." },
        ...view.nextRounds.map((item) => ({ value: item.roundId, ...(described && item.summary ? { description: item.summary } : {}), ...sketch(item.preview, frameOf("next", item.roundId)) }))
          .filter((entry) => Object.keys(entry).length > 1)],
      [A2UI_READ_ONLY]: lockPath,
    } },
  }] : [];
  // A pick, or "No option fits" with one of `ways`: the first picker value is an optionId, or the list holds NO_FIT and
  // one of the conditions holds. Submit (done) needs the note. Next round also takes a column comment (`/commented`) or
  // a chosen suggestion (a first value of /next that is not empty). The texts of the panel say the same.
  const fits = (ways) => call("or", { values: [call("required", { value: path("/pick/0") }),
    call("and", { values: [call("required", { value: path("/pick") }), ways.length > 1 ? call("or", { values: ways }) : ways[0]] })] });
  const noted = call("required", { value: path("/note") });
  const button = (id, label, variant, ways, message, context = {}) => [{
    id, component: "Button", child: `${id}Label`, variant,
    action: { event: { name: "submit", context: { sessionId: view.sessionId, button: id, pick: path("/pick"), note: path("/note"), ...context } } },
    "@checks": [
      { condition: call("not", { value: lockPath }), message: "Wait until the last request is confirmed." },
      { condition: call("not", { value: path("/overlong") }), message: `A column comment has at most ${TEXT_MAX} characters.` },
      { condition: fits(ways), message },
      { condition: call("length", { value: path("/note"), max: TEXT_MAX }), message: `The note has at most ${TEXT_MAX} characters.` },
    ],
  }, { id: `${id}Label`, component: "Text", text: label }];
  const also = suggests ? "a comment or a suggestion" : "a comment";
  return panel([
    { id: "root", component: "Column", children: ["title", "pick", ...(cards ? ["next"] : []), "send", ...(status ? ["status"] : [])] },
    panelTitle(),
    {
      id: "pick", component: "ChoicePicker", label: "Pick one option", variant: "mutuallyExclusive", value: path("/pick"),
      options: [...view.options.map((item) => ({ label: item.label, value: item.optionId })), { label: "No option fits", value: NO_FIT }],
      "@metadata": { extensions: { [A2UI_OPTION_DETAILS]: [...details, { value: NO_FIT,
        description: `Write a note that says what is missing.${more ? ` Next round also takes ${also} instead.` : ""}` }], [A2UI_READ_ONLY]: lockPath } },
    },
    ...next,
    { id: "send", component: "Row", align: "start", children: ["note", "submit", ...(more ? ["more"] : [])] },
    {
      id: "note", component: "TextField", label: "Note", value: path("/note"), variant: "longText",
      placeholder: `Optional. Required when no option fits${more ? `, but Next round also takes ${also}` : ""}.`, weight: 1,
      "@metadata": { extensions: { [A2UI_READ_ONLY]: lockPath, [A2UI_MAX_LENGTH]: TEXT_MAX } },
    },
    // Submit (done) ends the comparison with this result. Next round sends the result and asks for one more round.
    ...button("submit", "Submit (done)", "primary", [noted], "Pick one option, or select No option fits and write a note."),
    ...(more ? button("more", "Next round", "default", [noted, path("/commented"), ...(cards ? [call("required", { value: path("/next/0") })] : [])],
      `Pick one option, or select No option fits and write a note or a comment${suggests ? ", or choose a suggestion" : ""}.`, cards ? { next: path("/next") } : {}) : []),
    ...(status ? [{ id: "status", component: "Text", text: path("/status") }] : []),
  ], { pick: draft.none ? [NO_FIT] : draft.pick ? [draft.pick] : [], ...(cards ? { next: [draft.next ?? FROM_FEEDBACK] } : {}), note: draft.note, commented: hasFeedback(draft), overlong: overLong(draft), locked, ...(status ? { status: "" } : {}) }, surfaceId);
}

/** True while a comment of an option column has text. */
const hasComments = (draft) => Object.values(draft.comments ?? {}).some((text) => typeof text === "string" && text.trim() !== "");
/** True while the draft has one or more Pickr marks. */
const hasMarks = (draft) => Array.isArray(draft.pickr) && draft.pickr.length > 0;
/** True while a column comment or a Pickr mark supplies feedback for Next round. The panel reads it as `/commented`. */
const hasFeedback = (draft) => hasComments(draft) || hasMarks(draft);
/** True while a column comment or a Pickr mark comment has more than TEXT_MAX characters. The panel checks read it as `/overlong`. */
const overLong = (draft) => Object.values(draft.comments ?? {}).some((text) => typeof text === "string" && text.length > TEXT_MAX)
  || (Array.isArray(draft.pickr) && draft.pickr.some((item) => typeof item?.comment === "string" && item.comment.length > TEXT_MAX));

function chipText(item) {
  if (item.type === "feedback") return item.workflow ? `Feedback · ${item.workflow}` : "Feedback";
  return item.workflow ? `Compare · ${item.workflow}` : "Compare";
}

function rowOriginText(item) {
  const parts = [];
  if (item?.herdr?.workspace) parts.push(`Herdr: ${item.herdr.workspace}`);
  if (item?.repo?.name) parts.push(`Repo: ${item.repo.name}`);
  return parts.join(" · ");
}

function rowState(item) {
  if (isFeedback(item)) {
    if (item.ended) return "Outcome recorded";
    if (item.picked) return "Picked";
    if (item.status === "submitted") return "Submitted";
    if (item.pendingExpands > 0) return "Expanding options...";
    if (item.answeredCount > 0) return `${item.answeredCount}/${item.actionableCount} answered`;
    return item.actionableCount > 1 ? `Waiting (${item.actionableCount} items)` : "Waiting for feedback";
  }
  if (!isCompare(item)) return item.state;
  return item.status === "open" ? "Waiting for your pick" : item.pick === null ? "No option fitted" : `Picked: ${item.pickLabel}`;
}

// The phase of a row for the rail: "waiting" (the owner must answer), "agent" (the agent works on it) or "closed".
function rowPhase(item) {
  if (isFeedback(item)) {
    if (item.ended) return "closed";
    if (item.awaitsAgent) return "agent";
    if (item.status === "submitted") return "closed";
    return item.pendingExpands > 0 ? "agent" : "waiting";
  }
  if (isCompare(item)) return item.status === "open" ? "waiting" : "closed";
  return "closed";
}
export const waitsForOwner = (item) => rowPhase(item) === "waiting";
const PHASE_LABELS = { waiting: "Waiting for you", agent: "Waiting for the agent", closed: "Closed" };

/** The rows that the list draws after a load, and that each "Load more" adds. The first HTML of the server has the same limit. */
export const PAGE_ROWS = 20;
/** The line below the list. */
export const rowCountText = (drawn, total) => total ? `${drawn} of ${total} session${total === 1 ? "" : "s"}` : "";

/**
 * True when each word of the query is in the title, the origin (Herdr space, repository), the workflow or the session
 * ID of the row, in any case. An empty query matches each row.
 */
export function matchesQuery(item, query) {
  const words = String(query ?? "").toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const text = [item.title, item.herdr?.workspace, item.repo?.name, item.workflow, item.ref].filter(Boolean).join("\n").toLowerCase();
  return words.every((word) => text.includes(word));
}

// A submitted Feedback session can still wait for the agent to send another round.
const mayHaveWaiter = (item) => rowPhase(item) !== "closed";

/**
 * The controls of one row: Archive in the list, Restore and Delete in the archive. `confirm` (`archive` or `delete`)
 * gives the question of that action and its two answers in their place. A row that names no session, such as an
 * unreadable root, and the read-only mirror have none.
 */
function rowControls(item, { archived, readOnly, confirm }) {
  if (readOnly || !SESSION.test(item.ref)) return { question: "", actions: [] };
  const warning = item.error ? " Walkr cannot read this record." : mayHaveWaiter(item) ? " An agent may wait for this session." : "";
  const cancel = { act: "cancel", label: "Cancel", name: `Cancel: ${item.title}` };
  if (confirm === "delete") {
    return { question: `Delete "${item.title}" for good?${warning} You cannot undo a delete.`, actions: [{ act: "confirm", label: "Delete for good", name: `Delete for good: ${item.title}` }, cancel] };
  }
  if (confirm === "archive") {
    return { question: `Archive "${item.title}"?${warning}`, actions: [{ act: "confirm", label: "Archive now", name: `Archive now: ${item.title}` }, cancel] };
  }
  const one = (act, label) => ({ act, label, name: `${label}: ${item.title}` });
  return { question: "", actions: archived ? [one("restore", "Restore"), one("delete", "Delete")] : [one("archive", "Archive")] };
}

/**
 * One row of the session list as data: the data attributes of its button, its parts, each a span with a class, a
 * text and optional data attributes and title, and its controls (rowControls). bootCompare draws it as DOM nodes, and
 * sessionRowsHtml as markup for the first view that the Walkr server draws into the fallback page of the app, so both
 * draw the same nodes.
 */
export function sessionRow(item, selected = null, { archived = false, readOnly = false, confirm = "" } = {}) {
  const phase = rowPhase(item), chip = chipText(item), state = rowState(item);
  const readable = isCompare(item) || isFeedback(item);
  // A later round of a comparison or feedback session.
  const round = readable && item.round > 1 ? `Round ${item.round}` : "";
  const origin = readable ? rowOriginText(item) : "";
  const meta = `${localTime(item.time, "time unknown")} · ${state}`;
  const row = {
    data: { session: item.ref, type: item.type, phase }, current: item.ref === selected,
    phaseLabel: PHASE_LABELS[phase], isNew: Boolean(item.isNew), chip, workflow: item.workflow ?? null,
    round, title: item.title ?? "", origin, meta,
    label: `${PHASE_LABELS[phase]}. ${item.isNew ? "New. " : ""}${chip}: ${item.title}. ${origin ? `${origin}. ` : ""}${round ? `${round}. ` : ""}${state}.`,
    ...rowControls(item, { archived, readOnly, confirm }),
  };
  if (!globalThis.__WALKR_APP_ONLY__) {
    row.top = [{ className: "cmp-phase", text: PHASE_LABELS[phase] }];
    if (item.isNew) row.top.push({ className: "cmp-badge", text: "New" });
    row.top.push({ className: "cmp-type", text: chip, data: item.workflow ? { type: item.type, workflow: item.workflow } : { type: item.type } });
    if (round) row.top.push({ className: "cmp-round", text: round });
    row.parts = [{ className: "cmp-row-title", text: item.title }];
    if (origin) row.parts.push({ className: "cmp-row-origin", text: origin, title: origin });
    row.parts.push({ className: "cmp-row-meta", text: meta });
  }
  return row;
}

const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
const dataHtml = (data) => Object.entries(data).map(([key, value]) => ` data-${key}="${escapeHtml(value)}"`).join("");
const partHtml = (part) => `<span class="${part.className}"${part.data ? dataHtml(part.data) : ""}${part.title === undefined ? "" : ` title="${escapeHtml(part.title)}"`}>${part.text == null ? "" : escapeHtml(part.text)}</span>`;

/**
 * The rows of the session list (in the order of GET api/history) as the markup of the <li> elements of
 * #sessions, with each value escaped: a title is user content. No style attribute and no script.
 */
export function sessionRowsHtml(rows, selected = null, options = {}) {
  return rows.map((item) => {
    const row = sessionRow(item, selected, options);
    const controls = row.actions.map((one) => `<button type="button" class="btn-ghost" data-act="${one.act}" aria-label="${escapeHtml(one.name)}">${escapeHtml(one.label)}</button>`).join("");
    return `<li><button type="button"${dataHtml(row.data)}${row.current ? ' aria-current="true"' : ""} aria-label="${escapeHtml(row.label)}">`
      + `<span class="cmp-row-top">${row.top.map(partHtml).join("")}</span>${row.parts.map(partHtml).join("")}</button>${controls && `<div class="cmp-row-actions">${controls}</div>`}</li>`;
  }).join("");
}

/** The Feedback module of the page: a path relative to this file. The app page names the path that the server sends. */
const FEEDBACK_MODULE = "./feedback.js";

/** The Walkr page: the session list and the selected session with pick, comment and submit. */
export function bootCompare(win, { fetch: fetchImpl = win.fetch.bind(win), refreshMs = 2000, feedbackModule = FEEDBACK_MODULE, previewModule = null, onChrome = null } = {}) {
  const managedChrome = typeof onChrome === "function";
  const doc = win.document, $ = (id) => doc.getElementById(id), body = doc.body.dataset;
  const api = "/_walkr/compare/api";
  const feedbackApi = "/_walkr/feedback/api";
  const stored = (key, fallback = null) => { try { return win.localStorage.getItem(`walkr-compare:${key}`) ?? fallback; } catch { return fallback; } };
  const store = (key, value) => { try { value === null ? win.localStorage.removeItem(`walkr-compare:${key}`) : win.localStorage.setItem(`walkr-compare:${key}`, value); } catch {} };
  // A browser policy can make the localStorage getter throw. The zoom then keeps no preference.
  const storage = () => { try { return win.localStorage; } catch { return null; } };
  const make = (tag, className, text) => {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  // The whole fragment is one session ID, one renderer suffix, or both. Each other fragment selects nothing.
  const fragment = () => { const [id, suffix, ...rest] = win.location.hash.slice(1).split(";");
    const renderer = /^renderer=(current|a2ui)$/.exec(suffix ?? "")?.[1];
    const whole = rest.length === 0 && (suffix === undefined || renderer) && (id === "" || SESSION.test(id));
    return whole ? { id: id || null, renderer } : { id: null, renderer: undefined }; };
  const hashId = () => fragment().id;
  const forced = () => fragment().renderer;
  let renderer = forced() ?? (stored("renderer") === "a2ui" ? "a2ui" : "current");
  const address = (id, explicit) => {
    const fragment = `${id ?? ""}${explicit ? `;renderer=${renderer}` : ""}`;
    win.history.replaceState(null, "", fragment ? `#${fragment}` : win.location.pathname);
  };

  let sessions = [], selected = hashId(), view = null, feedbackView = null, record = null, loaded = "", stageKey = "", contextKey = "", recordKey = "", roundsKey = "", originKey = null, single = 0;
  let filterValue = "", historyLoaded = false, inRender = false;
  // The list draws the first `rowLimit` rows of those that match. `sessions` always has each session of the list, so the
  // search, the counts and the steps read them all. `archived` is read only for the view "Archived" and for an open
  // session that is not in the list. `confirming`: the row action that waits for its confirm, { op, ref }.
  let archived = [], archivedLoaded = false, archiveView = false, query = "", rowLimit = PAGE_ROWS, readOnlyPage = false;
  let confirming = null, managing = false, listKey = null;
  const readStoredPending = () => { try { return JSON.parse(stored("pending", "null")); } catch { return null; } };
  // A request that is not confirmed yet, also from an earlier load of the page: a retry sends it unchanged.
  let pending = readStoredPending();
  // A legacy rating request has no route now. The restore drops it and keeps each other request.
  if (pending?.op === "rate") { pending = null; store("pending", null); }
  // A new draft of a session. A pending submit of the same session gives its pick, comments, note and suggestion, so the
  // frozen panel and the columns show what a retry sends, also after a reload. A request of another session gives none:
  // the Next round card is then "From my comments and note". `chose`: the owner made a selection in
  // "Pick one option" in this draft, so the Next round cards stay when the pick is cleared.
  const newDraft = (sessionId) => {
    const sent = (pending?.op === "submit" && pending.sessionId === sessionId ? pending.body : null) ?? {};
    const comments = sent.comments && typeof sent.comments === "object" ? Object.fromEntries(Object.entries(sent.comments).filter(([, text]) => typeof text === "string")) : {};
    const pickr = Array.isArray(sent.pickr)
      ? sent.pickr.filter((item) => item && typeof item === "object" && typeof item.optionId === "string" && typeof item.path === "string" && typeof item.comment === "string" && item.comment.trim() !== "")
        .map((item) => ({
          optionId: item.optionId,
          component: String(item.component ?? "").slice(0, PICKR_LIMITS.component),
          path: item.path.slice(0, PICKR_LIMITS.path),
          comment: item.comment,
          text: typeof item.text === "string" ? item.text.slice(0, PICKR_LIMITS.text) : "",
        }))
      : [];
    return { pick: typeof sent.pick === "string" ? sent.pick : null, comments, pickr, note: typeof sent.note === "string" ? sent.note : "", none: sent.pick === null,
      next: typeof sent.nextRound === "string" && sent.nextRound !== FEEDBACK_ROUND ? sent.nextRound : FROM_FEEDBACK, chose: false };
  };
  let draft = newDraft(selected);
  let busy = false, error = "", closed = false, timer, zooms = [], readGeneration = 0;
  // Pickr state for the selected Compare or Feedback session. The on/off choice is stored under "pickr" (default on).
  const storedPickrOn = () => stored("pickr") !== "off";
  let pickrOn = false, pickrSession = "", pickrCanEditSession = false, pickrEdit = null, pickrPeek = null;
  const pickrActive = { optionId: null, chain: [], current: null, level: null, mx: -1, my: -1 };
  const pickrFrames = new Map();
  // Each read of an option document goes through the prototypes of this window: see safeDom in src/pickr.js.
  const dom = safeDom(win);
  // The decision panel. Lazily mounted when a Compare session opens so the initial session-list view does no A2UI work.
  // `decisionText` shows a submitted result as plain text when the surface refuses it (the result is over the A2UI limits).
  let decisionKey = "", decisionLocked = false, decisionRefused = false, decision = null, decisionText = null, receipt = null;
  function ensureDecision() {
    if (decision) return decision;
    decision = createA2uiHost(doc, { onAction: decide, onChange: changed });
    decisionText = make("section", "cmp-result");
    decisionText.hidden = true;
    // The receipt line below the result text. It stands outside the surface: an A2UI Text takes no role, and the line
    // changes with no new draw of the panel.
    receipt = make("p", "cmp-receipt");
    receipt.setAttribute("role", "status");
    receipt.hidden = true;
    $("decision").replaceChildren(decision.element, decisionText, receipt);
    return decision;
  }
  let listOpen = stored("list") ? stored("list") === "open" : !selected;
  // At 900 px or less the list of a Feedback session is a drawer over the board: it starts closed for each session.
  const narrow = () => { try { return Boolean(win.matchMedia?.("(max-width: 900px)").matches); } catch { return false; } };
  let drawerSession = "";
  const folds = new Map(); // Layout only, reset when the selected session changes.

  const previewActions = {
    select, render, pick: pickOption, comment: commentOption, managedChrome,
    tab(at) {
      single = at;
      pickrActive.optionId = null;
      pickrActive.current = null;
      pickrActive.chain = [];
      closePickrPop();
      render();
    },
    pickrAttach: registerPickrOption,
    pickrClear: clearPickrFrames,
    pickrLayout() { afterDraw(drawPickrOverlays); },
  };
  let preview = !previewModule && typeof createSessionPreview === "function" ? createSessionPreview(doc, previewActions) : null;
  let previewLoad = null;
  const PREVIEW_LOAD_ERROR = "Could not load the A2UI renderer. Reload the page to retry.";
  function ensurePreview() {
    if (closed || preview || !previewModule || previewLoad) return;
    previewLoad = import(/* @vite-ignore */ previewModule).then((mod) => {
      previewLoad = null;
      if (closed) return;
      preview = mod.createSessionPreview(doc, previewActions);
      if (error === PREVIEW_LOAD_ERROR) error = "";
      render();
    }).catch(() => {
      previewLoad = null;
      // The owner can switch back to Current before the load fails: then no alert.
      if (closed || renderer !== "a2ui") return;
      // Chromium keeps a failed module for the life of the page, and the Compare routes refuse a query string, so
      // only a reload retries.
      error = PREVIEW_LOAD_ERROR;
      drawAlert();
    });
  }
  const FEEDBACK_CSS = "/_walkr/compare/feedback.css";
  let feedbackUi = null, feedbackUiLoad = null;
  function ensureFeedbackUi() {
    if (closed) return Promise.resolve(null);
    const host = $("feedbackWork");
    if (!host) return Promise.resolve(null);
    if (doc.head && !doc.head.querySelector(`link[href="${FEEDBACK_CSS}"]`)) {
      const link = doc.createElement("link");
      link.rel = "stylesheet";
      link.href = FEEDBACK_CSS;
      link.addEventListener("load", () => {
        if (closed) return;
        feedbackUi?.remeasure?.();
        if (feedbackView) drawPickrOverlays();
      }, { once: true });
      link.addEventListener("error", () => link.remove(), { once: true });
      doc.head.append(link);
    }
    if (feedbackUi) return Promise.resolve(feedbackUi);
    // A specifier in a variable: a bundler leaves the Feedback code out of the bundle of the app page, which loads it
    // here, after the first view, as the classic page does.
    return (feedbackUiLoad ??= import(/* @vite-ignore */ feedbackModule).then(({ mountFeedback }) => {
      if (closed) return null;
      feedbackUi = mountFeedback(win, host, {
        canSend: (sessionId) => Boolean(feedbackView && feedbackView.sessionId === sessionId && !busy && !pending),
        expand: (sessionId, reqBody) => { void send({ mode: "feedback", op: "expand", sessionId, body: reqBody }); },
        respond: (sessionId, reqBody) => { void send({ mode: "feedback", op: "respond", sessionId, body: reqBody }); },
        splice: (sessionId, reqBody) => { void send({ mode: "feedback", op: "splice", sessionId, body: reqBody }); },
        pickrReadable: (entry) => Boolean(entry.fdoc && frameUrlMatches(entry, entry.fdoc)),
        newId,
        getError: () => error,
        setError: (next) => { error = next; drawAlert(); },
        pickrAttach: registerPickrOption,
        pickrDetach: detachPickrOption,
        pickrEditing: () => pickrEdit?.entry.optionId,
        pickrClear: clearPickrFrames,
        pickrLayout: previewActions.pickrLayout,
        pickrRefresh: () => { drawPickrLists(); drawPickrOverlays(); },
      });
      return feedbackUi;
    }).catch((err) => {
      feedbackUiLoad = null;
      throw err;
    }));
  }
  function switchRenderer(value) {
    if (renderer === value) return;
    renderer = value;
    if (error === PREVIEW_LOAD_ERROR) error = "";
    if (feedbackView) {
      render();
      return;
    }
    preview?.clear(); stageKey = ""; roundsKey = "";
    clearPickrFrames();
    for (const zoom of zooms.splice(0)) zoom.close();
    $("stage").replaceChildren(); $("rounds").replaceChildren(); $("rounds").hidden = true;
    render();
  }

  const newId = () => win.crypto?.randomUUID ? win.crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const listed = () => archiveView ? archived : sessions;
  // Each row of the current view that the workflow filter and the search match, drawn or not.
  const shown = () => {
    const [kind, workflow] = filterValue.split(":");
    return listed().filter((item) => (!kind || item.type === kind) && (!workflow || item.workflow === workflow) && matchesQuery(item, query));
  };
  // A change of the search, the filter or the view starts the list again with its first rows.
  const restartList = () => { rowLimit = PAGE_ROWS; confirming = null; };
  const viewMode = () => {
    const saved = view && stored(`view:${view.workflow}`);
    return VIEWS[saved] ? saved : "columns";
  };

  async function callAt(base, route, options = {}) {
    let response;
    try {
      response = await fetchImpl(`${base}${route}`, { ...options, headers: { "x-human-review-token": body.token, "content-type": "application/json" } });
    } catch { throw Object.assign(new Error("The private server did not answer."), { code: "NETWORK" }); }
    let value;
    try { value = await response.json(); } catch { throw Object.assign(new Error("The server answer was not readable."), { code: "MALFORMED" }); }
    if (!response.ok) throw Object.assign(new Error(value?.error?.message || `HTTP ${response.status}`), { code: value?.error?.code || `HTTP_${response.status}` });
    return value;
  }
  const call = (route, options = {}) => callAt(api, route, options);
  const feedbackCall = (route, options = {}) => callAt(feedbackApi, route, options);

  function samePendingAction(a, b) {
    return Boolean(
      a && b && typeof a === "object" && typeof b === "object"
      && typeof a.sessionId === "string" && a.sessionId === b.sessionId
      && typeof a.body?.actionId === "string" && a.body.actionId === b.body?.actionId,
    );
  }

  function setPending(value) {
    pending = value;
    store("pending", value ? JSON.stringify(value) : null);
  }

  function clearPending(item) {
    pending = null;
    if (samePendingAction(readStoredPending(), item)) store("pending", null);
  }

  function drawAlert() {
    if (globalThis.__WALKR_APP_ONLY__ || managedChrome) {
      if (!inRender) emitChrome();
      return;
    }
    $("alert").hidden = !error && !pending;
    $("alertText").textContent = error || (pending ? "A request is not confirmed. Retry the same request." : "");
    $("resolve").hidden = !pending;
    $("resolve").disabled = busy;
  }

  // Submit, Expand and Respond. An answer that does not prove the result stays saved for an exact retry.
  async function send(item) {
    readGeneration += 1;
    setPending(item);
    busy = true; error = ""; render();
    try {
      const answer = item.mode === "feedback"
        ? await feedbackCall(`/sessions/${item.sessionId}/${item.op}`, { method: "POST", body: JSON.stringify(item.body) })
        : await call(`/sessions/${item.sessionId}/${item.op}`, { method: "POST", body: JSON.stringify(item.body) });
      // Only an answer for this session with a result proves the save. Any other answer keeps the request for a retry.
      if (answer?.view?.sessionId !== item.sessionId || !answer.result) throw Object.assign(new Error("The server answer did not confirm the save."), { code: "MALFORMED" });
      clearPending(item);
      if (item.mode === "feedback" && !feedbackUi) await ensureFeedbackUi().catch(() => null);
      if (item.mode === "feedback" && item.op === "respond" && item.body?.note && answer.result.outcome === "submitted") {
        feedbackUi?.noteDelivered(item.sessionId);
      }
      if (item.sessionId === selected) {
        if (item.mode === "feedback") {
          feedbackView = answer.view;
          loaded = `feedback:${feedbackView.sessionId}/${feedbackView.updatedAt}/${feedbackView.revision}/${feedbackView.isNew}`;
        } else {
          view = answer.view;
          loaded = `${view.sessionId}/${view.revision}`;
        }
      }
      if (answer.result.outcome === "already-submitted") error = "This session was already submitted. The first result is kept.";
    } catch (failure) {
      if (NOT_SAVED.has(failure.code)) clearPending(item);
      if (failure.code === "STALE_ROUND") {
        loaded = "";
        error = `${failure.message} Loaded the latest round.`;
      } else {
        error = NOT_SAVED.has(failure.code) ? failure.message : `Not confirmed: ${failure.message} Retry the same request; do not start a new one.`;
      }
    } finally { busy = false; await load(); }
  }

  function select(sessionId) {
    if (sessionId === selected) {
      // In a narrow window the list is a drawer over the Feedback board: each pick closes it, also of the open session.
      if (feedbackView && listOpen && narrow()) {
        listOpen = false;
        render();
        $("toggleList").focus();
      }
      return;
    }
    readGeneration += 1;
    selected = sessionId; view = null; feedbackView = null; record = null; loaded = ""; single = 0;
    if (feedbackUi?.isFeedbackAlert(error) || error.startsWith(LIST_ERROR)) error = "";
    confirming = null;
    contextKey = "";
    folds.clear();
    clearPickrFrames();
    pickrOn = false; pickrSession = ""; pickrCanEditSession = false;
    feedbackUi?.clear();
    draft = newDraft(sessionId);
    // A newly selected session starts with the side column at its top. A poll and a new draw of the panel keep its scroll.
    $("decide").scrollTop = 0;
    if (hashId() !== sessionId) address(sessionId, forced() || renderer === "a2ui");
    render();
    void load();
  }

  const LIST_ERROR = "Walkr could not confirm the action: ";
  // Each write of a row, spelled out: tests/test_servr_walkr.py reads these values and checks them with the pass list of servr.
  const ROW_WRITES = { archive: { op: "archive" }, restore: { op: "restore" }, delete: { op: "delete" } };
  // The drawn list after the next draw. The app page draws in a later microtask, so each focus move waits for a task.
  const afterDraw = (work) => win.setTimeout(() => { if (!closed) work(); }, 0);
  const rowNodes = () => [...$("sessions").children];
  const rowNode = (ref) => rowNodes().find((li) => li.querySelector("button")?.dataset.session === ref);

  function askFirst(op, ref) {
    confirming = { op, ref };
    emitChrome();
    afterDraw(() => rowNode(ref)?.querySelector('[data-act="cancel"]')?.focus());
  }
  function cancelConfirm() {
    const { op, ref } = confirming;
    confirming = null;
    emitChrome();
    afterDraw(() => rowNode(ref)?.querySelector(`[data-act="${op}"]`)?.focus());
  }

  // Archive, restore and delete. The server answers the same for a repeat of archive and restore, and the next read of
  // the list shows the true state, so nothing is kept for a retry.
  async function manage(item) {
    if (managing || busy) return;
    const at = rowNodes().indexOf(rowNode(item.sessionId));
    managing = true; readGeneration += 1; confirming = null;
    if (error.startsWith(LIST_ERROR)) error = "";
    emitChrome();
    try {
      if (item.mode === "feedback") await feedbackCall(`/sessions/${item.sessionId}/${item.op}`, { method: "POST", body: "{}" });
      else await call(`/sessions/${item.sessionId}/${item.op}`, { method: "POST", body: "{}" });
      // The badge of the section links (web/band-counts.js of servr) reads its counts again.
      doc.dispatchEvent(new win.Event("servr-band-counts-refresh"));
      // The deleted session is also the open one: the page goes back to "Select a session".
      if (item.op === "delete" && item.sessionId === selected) select(null);
    } catch (failure) {
      error = `${LIST_ERROR}${failure.message}`;
    } finally { managing = false; readGeneration += 1; await load(); }
    if (closed) return;
    emitChrome();
    // The row of the action is gone: the focus goes to the row that took its place, else to the search field.
    afterDraw(() => {
      const active = doc.activeElement;
      if (active && active !== doc.body && active.isConnected) return;
      const rows = rowNodes();
      (rows[Math.min(Math.max(at, 0), rows.length - 1)]?.querySelector("button") ?? $("search")).focus();
    });
  }

  function rowAction(ref, act) {
    if (act === "cancel") { if (confirming) cancelConfirm(); return; }
    const op = act === "confirm" ? confirming?.op : act;
    const row = listed().find((item) => item.ref === ref);
    if (!row || !op || act === "confirm" && confirming.ref !== ref) return;
    if (act !== "confirm" && (op === "delete" || op === "archive" && (row.error || mayHaveWaiter(row)))) { askFirst(op, ref); return; }
    if (ROW_WRITES[op]) void manage({ mode: row.type, sessionId: ref, ...ROW_WRITES[op] });
  }

  function loadMore() {
    const first = Math.min(rowLimit, shown().length);
    rowLimit += PAGE_ROWS;
    emitChrome();
    // The button hides with the last rows: the focus goes to the first new row.
    afterDraw(() => { if ($("more").hidden) rowNodes()[first]?.querySelector("button")?.focus(); });
  }

  async function load() {
    if (closed || busy) return;
    const generation = ++readGeneration;
    const stale = () => closed || busy || generation !== readGeneration;
    try {
      const answer = await call("/history");
      if (stale()) return;
      sessions = answer.rows; // Keep the list even if the archive read fails.
      readOnlyPage = answer.readOnly === true;
      historyLoaded = true;
      let stored = null;
      if (archiveView || selected && !sessions.some((item) => item.ref === selected)) {
        stored = (await call("/archive")).rows;
        if (stale()) return;
      }
      archived = stored ?? []; archivedLoaded = stored !== null;
      let row = [...sessions, ...archived].find((item) => item.ref === selected);
      if (selected && !row) {
        // The session may have moved from the archive to the list between the two reads.
        const retry = await call("/history");
        if (stale()) return;
        sessions = retry.rows;
        readOnlyPage = retry.readOnly === true;
        row = sessions.find((item) => item.ref === selected);
      }
      if (selected && !row) { error = "This session is not in the saved sessions."; selected = null; view = null; feedbackView = null; record = null; }
      // A record that the server cannot read: the page shows its error code and changes nothing.
      record = row?.error ? row : null;
      // Read the record again only after it changed, so a frame and a draft stay while you read.
      if (isCompare(row) && !busy && loaded !== `${row.sessionId}/${row.updatedAt}/${row.isNew}`) {
        // A selection, mutation or newer read can invalidate this answer while it is in flight.
        const wanted = row.sessionId;
        const fresh = (await call(`/sessions/${wanted}`)).view;
        if (stale() || wanted !== selected || fresh.sessionId !== wanted) return;
        if (view?.sessionId === wanted && fresh.revision < view.revision) return;
        view = fresh;
        feedbackView = null;
        loaded = `${row.sessionId}/${row.updatedAt}/${row.isNew}`;
        if (view.isNew) call(`/sessions/${wanted}/seen`, { method: "POST", body: "{}" }).catch(() => {});
      } else if (isFeedback(row) && !busy && (loaded !== `feedback:${row.sessionId}/${row.updatedAt}/${row.revision}/${row.isNew}` || ($("feedbackWork") && !feedbackUi))) {
        const wanted = row.sessionId;
        const fbKey = `feedback:${row.sessionId}/${row.updatedAt}/${row.revision}/${row.isNew}`;
        const [fbReply] = await Promise.all([
          loaded !== fbKey ? feedbackCall(`/sessions/${wanted}`) : Promise.resolve({ view: feedbackView }),
          ensureFeedbackUi(),
        ]);
        const fresh = fbReply.view;
        if (stale() || wanted !== selected || !fresh || fresh.sessionId !== wanted) return;
        if (feedbackView?.sessionId === wanted && fresh.revision < feedbackView.revision) return;
        feedbackView = fresh;
        view = null;
        loaded = fbKey;
        if (feedbackView.isNew) feedbackCall(`/sessions/${wanted}/seen`, { method: "POST", body: "{}" }).catch(() => {});
      }
      if (!pending && error.startsWith("Could not read")) error = "";
    } catch (failure) {
      if (stale()) return;
      error = `Could not read saved state: ${failure.message}`;
    }
    render();
  }

  function originParts(target) {
    const parts = [];
    if (target?.herdr?.workspace) parts.push(`Herdr space ${target.herdr.workspace}`);
    if (target?.repo?.name) parts.push(`Repository ${target.repo.name}${target.repo.revision ? ` at ${target.repo.revision}` : ""}`);
    return parts;
  }

  function drawOrigin(target) {
    if (globalThis.__WALKR_APP_ONLY__ || managedChrome) return;
    const slot = $("origin");
    if (!slot) return;
    const parts = originParts(target);
    const key = parts.join("\0");
    if (key === originKey) return;
    originKey = key;
    slot.hidden = !parts.length;
    slot.replaceChildren(...parts.map((label) => {
      const node = make("span", "cmp-origin-item", label);
      node.title = label;
      return node;
    }));
  }

  function pickOption(id) {
    if (!view || view.status !== "open" || pending || busy) return;
    draft.pick = draft.pick === id ? null : id;
    draft.none = false;
    if (!decisionRefused && decision) decision.apply([{ version: A2UI_VERSION, updateDataModel: { surfaceId: DECISION, path: "/pick", value: draft.pick ? [draft.pick] : [] } }]);
    render();
  }

  function syncDecisionFeedback(before) {
    const after = { commented: hasFeedback(draft), overlong: overLong(draft) };
    for (const name of Object.keys(after)) if (!decisionRefused && decision && before[name] !== after[name]) {
      decision.apply([{ version: A2UI_VERSION, updateDataModel: { surfaceId: DECISION, path: `/${name}`, value: after[name] } }]);
    }
  }

  function commentOption(id, value) {
    if (!view || view.status !== "open" || pending || busy) return;
    const before = { commented: hasFeedback(draft), overlong: overLong(draft) };
    draft.comments[id] = value;
    syncDecisionFeedback(before);
  }

  // ---- Pickr: hover reticle, wheel depth, part marks and comment dialog ----
  const canEditPickr = () => Boolean(!busy && !pending && (feedbackView ? feedbackUi?.hasOpenPreview(feedbackView) : view?.status === "open"));
  // A replacement can have the same option ID. Keep dialogs and list actions tied to the entry that opened them.
  const canEditEntry = (entry) => Boolean(entry && pickrFrames.get(entry.optionId) === entry && canEditPickr()
    && (feedbackView ? entry.editable : entry.round === (view.round ?? 1)));
  const pickrLive = (entry = null) => Boolean(pickrOn && (entry ? canEditEntry(entry) : canEditPickr()));
  const activeMarks = () => (view?.status === "open" ? draft.pickr : view?.result?.pickr ?? []);
  const marksForOption = (optionId) => (feedbackView
    ? (feedbackUi?.getPickrMarks(optionId) ?? [])
    : activeMarks().filter((item) => item.optionId === optionId));

  function pickrPalette() {
    const cs = win.getComputedStyle(doc.documentElement);
    const css = (name, fallback) => cs.getPropertyValue(name).trim() || fallback;
    const accent = css("--accent", "#055a6d");
    return {
      accent,
      card: css("--card", "#ffffff"),
      strong: css("--strong-txt", "#1a1446"),
      border: css("--card-border", "#c2d6d9"),
      shadow: css("--shadow", "rgba(0,0,0,0.18)"),
      markFg: css("--mark-fg", "#ffffff"),
      mono: css("--mono", "ui-monospace, monospace"),
      brand: css("--brand", css("--amber", "#ffd000")),
    };
  }

  function appendPathSteps(parent, pathText) {
    const cut = String(pathText ?? "").slice(0, PICKR_LIMITS.path);
    const parts = cut.split(" > ");
    if (parts.length > 1) {
      parent.append(doc.createTextNode(`${parts.slice(0, -1).join(" > ")} > `));
    }
    const last = doc.createElement("b");
    last.textContent = parts[parts.length - 1] ?? "";
    parent.append(last);
  }

  function normalizeDocUrl(raw) {
    if (typeof raw !== "string" || !raw) return "";
    try {
      const parsed = new URL(raw, win.location.href);
      if (parsed.origin === "null" || (parsed.protocol !== "http:" && parsed.protocol !== "https:")) return "";
      parsed.hash = "";
      return parsed.href;
    } catch {
      return "";
    }
  }

  /** True when a framed option still displays its registered document URL (ignoring fragment). */
  function frameUrlMatches(entry, fdoc = null) {
    if (!entry?.frame) return true;
    if (!entry.expectedUrl) return false;
    let liveDoc, liveWin;
    try {
      liveDoc = entry.frame.contentDocument;
      liveWin = entry.frame.contentWindow;
    } catch {
      return false;
    }
    if (!liveDoc || (fdoc && liveDoc !== fdoc)) return false;
    let docUrl = "";
    try { docUrl = dom.url(liveDoc); } catch { return false; }
    if (normalizeDocUrl(docUrl) !== entry.expectedUrl) return false;
    if (liveWin) {
      let winUrl = "";
      try { winUrl = liveWin.location?.href ?? ""; } catch { return false; }
      if (winUrl && normalizeDocUrl(winUrl) !== entry.expectedUrl) return false;
    }
    return true;
  }

  const isEntryHidden = (entry) => !entry?.stage || !entry.stage.isConnected || Boolean(entry.stage.closest?.("[hidden]"));

  /** Pickr off for one option: its document or container cannot be read. The marks and an open dialog of the option stay. */
  function dropFrame(entry) {
    win.clearTimeout(entry.bumpTimer);
    entry.bumpTimer = null;
    entry.detachFrame?.();
    entry.detachFrame = null;
    entry.overlay = entry.marksLayer = entry.reticle = entry.retLabel = null;
    entry.fdoc = entry.scope = entry.overlayDoc = entry.rootEl = entry.cursorEl = null;
    entry.unreadable = true;
    entry.unreadableNode.hidden = false;
    if (pickrActive.optionId === entry.optionId) {
      pickrActive.current = null;
      pickrActive.chain = [];
    }
    if (pickrEdit?.entry === entry) pickrEdit.target = null;
  }

  /** The result of `read` on the document or container of an option. An error turns Pickr off for that option and gives null. */
  function readOption(entry, read) {
    try { return read(); } catch { dropFrame(entry); return null; }
  }

  /** The path, the name and the text of a part, or null when its option cannot be read. */
  const describePart = (entry, target) => (target && entry?.scope
    ? readOption(entry, () => ({ path: partPathString(target, entry.scope, dom), component: partName(target, dom), text: partText(target, dom) }))
    : null);

  /** A new element of the overlay in an option document or the page document. */
  function overlayNode(odoc, tag, style = {}, text = "") {
    const node = dom.create(odoc, tag);
    dom.setAttr(node, PICKR_OVERLAY_ATTR, "true");
    Object.assign(dom.style(node), style);
    if (text) dom.setText(node, text);
    return node;
  }

  const addTo = (parent, ...nodes) => { for (const node of nodes) dom.append(parent, node); };

  function syncFrameCursor(entry) {
    if (!entry?.cursorEl) return;
    readOption(entry, () => Object.assign(dom.style(entry.cursorEl), pickrLive(entry)
      ? { cursor: "crosshair", userSelect: "none" }
      : { cursor: entry.savedCursor, userSelect: entry.savedUserSelect }));
  }

  const reticleShadow = (pal) => `0 0 0 4px color-mix(in srgb, ${pal.accent} 12%, transparent), 0 0 24px color-mix(in srgb, ${pal.accent} 20%, transparent)`;

  function bumpReticle(entry) {
    if (!entry?.reticle) return;
    const pal = pickrPalette();
    const shadow = (value) => readOption(entry, () => { dom.style(entry.reticle).boxShadow = value; });
    win.clearTimeout(entry.bumpTimer);
    shadow(`0 0 0 7px color-mix(in srgb, ${pal.brand} 42%, transparent), 0 0 24px color-mix(in srgb, ${pal.accent} 20%, transparent)`);
    entry.bumpTimer = win.setTimeout(() => {
      entry.bumpTimer = null;
      if (entry.reticle) shadow(reticleShadow(pickrPalette()));
    }, 260);
  }

  function drawFrameOverlay(entry) {
    if (!entry) return;
    if (entry.scope && entry.overlay && !entry.unreadable) readOption(entry, () => paintFrame(entry));
    // The dialog lives outside the surface. Place it again only after a layout change or a scroll, so it stays in place
    // while the owner types on an animated part.
    if (pickrEdit?.entry === entry && pickrEdit.placedAt !== layoutKey(entry)) positionPickrPop();
  }

  function paintFrame(entry) {
    const scope = entry.scope;
    const odoc = entry.overlayDoc;
    const rootEl = entry.rootEl;
    const pal = pickrPalette();
    const marks = marksForOption(entry.optionId);
    if (entry.isInline) {
      dom.style(entry.overlay).top = `${Math.max(0, entry.container?.offsetTop || 0)}px`;
    }
    const winW = entry.isInline ? (entry.overlay.clientWidth || entry.stage.clientWidth) : entry.frame.clientWidth;
    const winH = entry.isInline ? (entry.overlay.clientHeight || entry.stage.clientHeight) : entry.frame.clientHeight;
    const origin = entry.isInline ? dom.rect(entry.overlay) : { left: 0, top: 0 };
    const boxOf = (el) => {
      const raw = dom.rect(el);
      const left = raw.left - origin.left;
      const top = raw.top - origin.top;
      return { left, top, right: left + raw.width, bottom: top + raw.height, width: raw.width, height: raw.height };
    };

    // Draw saved/draft mark outlines and badges inside the option overlay.
    dom.replaceChildren(entry.marksLayer);
    for (const mark of marks) {
      const target = findByPath(scope, mark.path, dom);
      if (!target) continue;
      const r = boxOf(target);
      const color = pal.accent;
      const box = overlayNode(odoc, "div", {
        position: "absolute", left: "0", top: "0", boxSizing: "border-box", pointerEvents: "none",
        border: `1.5px solid ${color}`, borderRadius: "8px",
        background: `color-mix(in srgb, ${color} 8%, transparent)`,
        transform: `translate(${r.left - 1}px,${r.top - 1}px)`,
        width: `${r.width + 2}px`, height: `${r.height + 2}px`,
        boxShadow: pickrPeek && pickrPeek.optionId === entry.optionId && pickrPeek.path === mark.path ? `0 0 0 4px ${pal.brand}` : "",
      });
      addTo(box, overlayNode(odoc, "span", {
        position: "absolute",
        right: winW && r.right > winW - 10 ? "2px" : "-8px",
        top: r.top < 10 ? "2px" : "-9px",
        font: `700 11px/18px ${pal.mono}`, color: pal.markFg, background: color, borderRadius: "999px",
        minWidth: "18px", height: "18px", display: "inline-flex", alignItems: "center", justifyContent: "center",
        padding: "0 6px", boxShadow: `0 0 0 2px ${pal.card}`,
      }, "Note"));
      dom.setAttr(box, "data-pickr-mark", "");
      addTo(entry.marksLayer, box);
    }

    // Draw the soft reticle on the hovered part when Pickr is on for this option.
    const cur = pickrActive.current;
    const showReticle = pickrLive(entry) && pickrActive.optionId === entry.optionId && cur && dom.contains(scope, cur);
    const rs = dom.style(entry.reticle);
    rs.display = showReticle ? "block" : "none";
    if (!showReticle) return;

    const r = boxOf(cur);
    const pad = 4;
    rs.border = `1.5px solid color-mix(in srgb, ${pal.accent} 48%, transparent)`;
    rs.background = `color-mix(in srgb, ${pal.accent} 6%, transparent)`;
    if (!entry.bumpTimer) rs.boxShadow = reticleShadow(pal);
    rs.transform = `translate(${r.left - pad}px,${r.top - pad}px)`;
    rs.width = `${r.width + 2 * pad}px`;
    rs.height = `${r.height + 2 * pad}px`;

    const idx = pickrActive.chain.indexOf(cur);
    const total = pickrActive.chain.length;
    const parents = idx >= 0 ? pickrActive.chain.slice(idx + 1, idx + 3).reverse().map((node) => partStep(node, rootEl, dom)) : [];
    const curPath = partPathString(cur, scope, dom);
    const existing = marks.find((item) => item.path === curPath);

    const nameSpan = overlayNode(odoc, "span");
    if (parents.length) addTo(nameSpan, overlayNode(odoc, "span", { opacity: "0.6" }, `${parents.join(" \u203a ")} \u203a `));
    addTo(nameSpan, overlayNode(odoc, "b", { color: pal.accent }, partStep(cur, rootEl, dom)));

    const dots = overlayNode(odoc, "span", { display: "inline-flex", gap: "3px" });
    for (let k = 0; k < total; k += 1) {
      const active = total - 1 - k === idx;
      addTo(dots, overlayNode(odoc, "span", {
        width: "5px", height: "5px", borderRadius: "50%", background: active ? pal.accent : pal.border,
        boxShadow: active ? `0 0 0 2px color-mix(in srgb, ${pal.accent} 25%, transparent)` : "",
      }));
    }

    const markSpan = overlayNode(odoc, "span", { whiteSpace: "nowrap" });
    if (existing) {
      Object.assign(dom.style(markSpan), { color: pal.accent, fontWeight: "700" });
      dom.setText(markSpan, "Marked");
    } else {
      Object.assign(dom.style(markSpan), { opacity: "0.6" });
      dom.setText(markSpan, "Click or C");
    }
    dom.replaceChildren(entry.retLabel, nameSpan, dots, markSpan);

    // The label has its content now, so its height is known.
    const ls = dom.style(entry.retLabel);
    Object.assign(ls, {
      background: `color-mix(in srgb, ${pal.card} 95%, transparent)`, color: pal.strong,
      border: `1px solid ${pal.border}`, boxShadow: `0 2px 10px ${pal.shadow}`, font: `11px/1.4 ${pal.mono}`,
      maxWidth: entry.isInline && winW ? `${Math.max(120, winW - 16)}px` : "calc(100vw - 16px)",
    });
    const gap = 8;
    const place = labelPlace(r.top, r.bottom, pad + gap + dom.rect(entry.retLabel).height, winH);
    // Inside: at the bottom edge of the part, or of the visible area when the part goes below it.
    Object.assign(ls, {
      above: { top: "auto", bottom: `calc(100% + ${gap}px)`, left: "2px" },
      below: { top: `calc(100% + ${gap}px)`, bottom: "auto", left: "2px" },
      inside: { top: "auto", bottom: `${Math.max(0, r.bottom + pad - winH) + 6}px`, left: "6px" },
    }[place]);
  }

  function drawPickrOverlays() {
    if (pickrActive.optionId && isEntryHidden(pickrFrames.get(pickrActive.optionId))) {
      pickrActive.current = null;
      pickrActive.chain = [];
    }
    for (const entry of pickrFrames.values()) {
      syncFrameCursor(entry);
      drawFrameOverlay(entry);
    }
  }

  function drawPickrLists() {
    for (const entry of pickrFrames.values()) {
      const listNode = entry.listNode;
      if (!listNode) continue;
      const editable = canEditEntry(entry);
      const marks = marksForOption(entry.optionId);
      listNode.hidden = marks.length === 0;
      if (!marks.length) { listNode.replaceChildren(); continue; }
      const head = make("div", "cmp-pickr-list-head");
      head.append(
        make("span", "cmp-pickr-list-title", "Pickr marks"),
        make("span", "cmp-pickr-list-count", `${marks.length} ${marks.length === 1 ? "mark" : "marks"}`),
      );
      const rows = marks.map((mark) => {
        const row = make("div", "cmp-pickr-mark");
        row.dataset.pickrRow = "true";
        row.tabIndex = 0;
        const top = make("div", "cmp-pickr-mark-top");
        const pathEl = make("div", "cmp-pickr-path");
        appendPathSteps(pathEl, mark.path);
        top.append(pathEl);
        if (editable) {
          const del = make("button", "cmp-pickr-x", "\u00d7");
          del.type = "button";
          del.title = "Remove this mark";
          del.setAttribute("aria-label", `Remove mark on ${mark.component}`);
          del.addEventListener("click", (event) => {
            event.stopPropagation();
            if (row.isConnected) removePickrMark(entry, mark.path);
          });
          top.append(del);
        }
        row.append(top);
        if (mark.comment) row.append(make("div", "cmp-pickr-comment", mark.comment));
        row.addEventListener("mouseenter", () => {
          pickrPeek = { optionId: entry.optionId, path: mark.path };
          drawFrameOverlay(entry);
        });
        row.addEventListener("mouseleave", () => {
          if (pickrPeek?.optionId === entry.optionId && pickrPeek?.path === mark.path) {
            pickrPeek = null;
            drawFrameOverlay(entry);
          }
        });
        const openRow = () => {
          if (!row.isConnected) return;
          const target = entry.scope ? readOption(entry, () => {
            const found = findByPath(entry.scope, mark.path, dom);
            if (found) dom.scrollIntoView(found, { block: "nearest" });
            return found;
          }) : null;
          drawFrameOverlay(entry);
          openPickrPop(entry, target, mark);
        };
        row.addEventListener("click", (event) => {
          if (event.target.closest(".cmp-pickr-x")) return;
          openRow();
        });
        row.addEventListener("keydown", (event) => {
          if (event.target.closest(".cmp-pickr-x")) return;
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            openRow();
          }
        });
        return row;
      });
      listNode.replaceChildren(head, ...rows);
    }
  }

  function syncPickrChrome() {
    const toggle = globalThis.__WALKR_APP_ONLY__ || managedChrome ? null : $("pickrToggle");
    const bar = $("pickrBar");
    const hint = $("pickrHint");
    const inCompare = Boolean(view && !feedbackView);
    const inFeedback = Boolean(feedbackView);
    const openTarget = inCompare ? view.status === "open" : inFeedback && Boolean(feedbackUi?.hasOpenPreview(feedbackView));
    const hasSavedMarks = inCompare
      ? view.status !== "open" && activeMarks().length > 0
      : inFeedback && !openTarget && Boolean(feedbackUi?.hasSavedMarks(feedbackView));

    if (!globalThis.__WALKR_APP_ONLY__ && toggle) {
      toggle.hidden = !openTarget;
      toggle.disabled = !openTarget || busy || Boolean(pending);
      toggle.setAttribute("aria-pressed", String(openTarget && pickrOn));
      toggle.textContent = pickrOn ? "Pickr on" : "Pickr off";
    }
    if ((globalThis.__WALKR_APP_ONLY__ || managedChrome) && !inRender) emitChrome();
    if (!bar) return;

    bar.hidden = !openTarget && !hasSavedMarks;
    if (bar.hidden) return;
    bar.dataset.state = openTarget ? (pickrOn ? "on" : "off") : "readonly";

    if (hint) {
      hint.replaceChildren();
      const addKbd = (label) => hint.append(make("kbd", "", label));
      const addTxt = (t) => hint.append(doc.createTextNode(t));
      if (!openTarget) {
        addTxt("Submitted Pickr marks (read-only).");
      } else if (pickrOn) {
        addTxt(inFeedback ? "Point at a part of a preview or overview. " : "Point at a part of an option. ");
        addKbd("Wheel");
        addTxt(" or ");
        addKbd("[");
        addTxt(" ");
        addKbd("]");
        addTxt(" sets size. Click or ");
        addKbd("C");
        addTxt(" comments. ");
        addKbd("0");
        addTxt(" removes. ");
        addKbd("P");
        addTxt(" turns Pickr off.");
      } else {
        addTxt(inFeedback
          ? "Pickr is off: previews and overviews scroll as usual. Marks stay visible. Press "
          : "Pickr is off: options behave as usual and the wheel scrolls. Marks stay visible. Press ");
        addKbd("P");
        addTxt(" or Pickr off to turn Pickr on.");
      }
    }
  }

  function setPickrOn(next) {
    if (!canEditPickr()) return;
    pickrOn = Boolean(next);
    store("pickr", pickrOn ? "on" : "off");
    if (!pickrOn) {
      closePickrPop();
      pickrActive.current = null;
      pickrActive.chain = [];
      pickrActive.level = null;
    }
    syncPickrChrome();
    drawPickrOverlays();
  }

  function setPickrMark(entry, target, comment, fallbackMark = null) {
    const cleanComment = String(comment ?? "").trim().slice(0, PICKR_LIMITS.comment);
    if (!canEditEntry(entry) || !cleanComment) return false;
    const { optionId, round } = entry;
    if (entry.frame && !frameUrlMatches(entry, entry.fdoc)) {
      dropFrame(entry);
      return false;
    }
    const { path: pathText = "", component = "", text: snippet = "" } = describePart(entry, target) ?? fallbackMark ?? {};
    if (!pathText || !component) return false;
    if (feedbackView) {
      const saved = feedbackUi?.setPickrMark(optionId, { component, path: pathText, comment: cleanComment, text: snippet }, round);
      if (!saved?.ok) {
        if (saved?.error) { error = saved.error; render(); }
        return false;
      }
      if (error.startsWith("At most ")) { error = ""; drawAlert(); }
      drawPickrLists();
      drawPickrOverlays();
      return true;
    }
    const idx = draft.pickr.findIndex((item) => item.optionId === optionId && item.path === pathText);
    if (idx < 0 && draft.pickr.length >= PICKR_LIMITS.marks) {
      error = `At most ${PICKR_LIMITS.marks} Pickr marks are allowed in one session.`;
      render();
      return false;
    }
    const before = { commented: hasFeedback(draft), overlong: overLong(draft) };
    const updated = { optionId, component, path: pathText, comment: cleanComment, text: snippet };
    if (idx >= 0) draft.pickr[idx] = updated;
    else draft.pickr.push(updated);
    if (error.startsWith("At most ")) error = "";
    syncDecisionFeedback(before);
    drawPickrLists();
    drawPickrOverlays();
    return true;
  }

  function removePickrMark(entry, pathText) {
    if (!canEditEntry(entry) || !pathText) return;
    const { optionId, round } = entry;
    if (feedbackView) {
      if (!feedbackUi?.removePickrMark(optionId, pathText, round)) return;
      if (pickrPeek?.optionId === optionId && pickrPeek?.path === pathText) pickrPeek = null;
      if (error.startsWith("At most ")) { error = ""; drawAlert(); }
      drawPickrLists();
      drawPickrOverlays();
      return;
    }
    const before = { commented: hasFeedback(draft), overlong: overLong(draft) };
    const next = draft.pickr.filter((item) => !(item.optionId === optionId && item.path === pathText));
    if (next.length === draft.pickr.length) return;
    draft.pickr = next;
    if (pickrPeek?.optionId === optionId && pickrPeek?.path === pathText) pickrPeek = null;
    if (error.startsWith("At most ")) error = "";
    syncDecisionFeedback(before);
    drawPickrLists();
    drawPickrOverlays();
  }

  function updatePickrPopSave() {
    const pop = $("pickrPop");
    if (!pop || !pickrEdit) return;
    $("pickrPopSave").disabled = !$("pickrPopText").value.trim();
  }

  // The layout around the part: the window, the surface and its zoom. An animation inside the surface changes none of them.
  function layoutKey(entry) {
    const r = (entry.isInline ? entry.stage : entry.frame)?.getBoundingClientRect();
    return [win.innerWidth, win.innerHeight, entry.zoom?.level, r?.left, r?.top, r?.width, r?.height].join("/");
  }

  function positionPickrPop() {
    const pop = $("pickrPop");
    if (!pop || pop.hidden || !pickrEdit) return;
    const { entry, target } = pickrEdit;
    pickrEdit.placedAt = layoutKey(entry);
    // Place dialog near the target part inside the parent viewport, accounting for frame offset and zoom when framed.
    const er = target && entry?.scope ? readOption(entry, () => (dom.contains(entry.scope, target) ? dom.rect(target) : null)) : null;
    let rect;
    if (entry?.isInline) {
      const sr = entry.stage?.getBoundingClientRect?.() ?? { left: 24, top: 80, right: 320, bottom: 160 };
      rect = er ? { left: er.left, top: er.top, bottom: er.bottom } : { left: sr.left + 12, top: sr.top + 12, bottom: sr.top + 48 };
    } else {
      const fr = entry?.frame?.getBoundingClientRect?.() ?? { left: 24, top: 80, right: 320, bottom: 160 };
      const zoom = entry?.zoom?.level || 1;
      rect = er
        ? { left: fr.left + er.left * zoom, top: fr.top + er.top * zoom, bottom: fr.top + er.bottom * zoom }
        : { left: fr.left + 12, top: fr.top + 12, bottom: fr.top + 48 };
    }
    const h = pop.offsetHeight || 220;
    const w = pop.offsetWidth || 320;
    const vw = win.innerWidth || 1024;
    const vh = win.innerHeight || 768;
    let top = rect.bottom + 10;
    if (top + h > vh - 8) top = rect.top - h - 10;
    // Scrolling can take the target out of view. Keep the editor on screen.
    if (top < 8 || top + h > vh - 8) top = rect.bottom < 0 ? 8 : Math.max(8, vh - h - 8);
    const left = Math.min(Math.max(8, rect.left), Math.max(8, vw - w - 8));
    pop.style.top = `${Math.round(top)}px`;
    pop.style.left = `${Math.round(left)}px`;
  }

  const namedPart = (node) => ["data-component", "data-c", "data-part"].some((name) => dom.hasAttr(node, name));

  function openPickrPop(entry, target, existingMark = null) {
    const pop = $("pickrPop");
    if (!pop || !canEditEntry(entry)) return;
    const { optionId } = entry;
    if (entry.frame && !frameUrlMatches(entry, entry.fdoc)) {
      dropFrame(entry);
      return;
    }
    if (feedbackView?.relay && target) {
      target = chainFromElement(target, entry.scope, dom).find(namedPart);
      if (!target) return;
    }
    const part = describePart(entry, target) ?? existingMark;
    const pathText = part?.path ?? "";
    if (!pathText) return;
    if (!entry?.scope) target = null;
    const saved = existingMark ?? marksForOption(optionId).find((item) => item.path === pathText) ?? null;
    pickrEdit = {
      entry,
      target,
      path: pathText,
      component: part.component ?? "",
      text: part.text ?? "",
      existed: Boolean(saved),
    };
    if (target) {
      pickrActive.optionId = optionId;
      pickrActive.current = target;
    }
    drawPickrOverlays();

    const pathEl = $("pickrPopPath");
    pathEl.replaceChildren();
    const optionLabel = entry?.label ?? view?.options?.find((item) => item.optionId === optionId)?.label ?? optionId;
    pathEl.append(make("span", "cmp-pickr-optchip", optionLabel), doc.createTextNode(" "));
    appendPathSteps(pathEl, pathText);
    $("pickrPopText").value = saved?.comment ?? "";
    $("pickrPopDel").hidden = !saved;
    updatePickrPopSave();
    pop.hidden = false;
    positionPickrPop();
    $("pickrPopText").focus();
  }

  function closePickrPop() {
    const pop = $("pickrPop");
    if (!pickrEdit) { if (pop) pop.hidden = true; return; }
    pickrEdit = null;
    if (pop) {
      if (pop.contains(doc.activeElement)) doc.activeElement.blur();
      pop.hidden = true;
    }
    drawPickrOverlays();
  }

  function savePickrPop() {
    if (!pickrEdit) return;
    const comment = $("pickrPopText").value.trim();
    if (!comment) return;
    const { entry, target, path, component, text } = pickrEdit;
    const saved = setPickrMark(entry, target, comment, { path, component, text });
    if (saved || entry.unreadable) closePickrPop();
  }

  function stepPickr(optionId, dir) {
    const entry = pickrFrames.get(optionId);
    if (!entry || pickrActive.optionId !== optionId || !pickrActive.current) return;
    const next = stepSelection(pickrActive, dir);
    pickrActive.current = next.current;
    pickrActive.level = next.level;
    if (!next.moved) {
      bumpReticle(entry);
      return;
    }
    drawFrameOverlay(entry);
  }

  function isTextFocus(el) {
    if (!el || dom.type(el) !== 1) return false;
    if (dom.editable(el)) return true;
    const tag = dom.tag(el);
    if (tag === "textarea" || tag === "select") return true;
    if (tag !== "input") return false;
    return !["radio", "checkbox", "button", "submit", "reset"].includes((dom.attr(el, "type") ?? "").toLowerCase());
  }

  function handlePickrKeyDown(event, sourceDoc) {
    if (pickrEdit) {
      if (event.key === "Escape") { event.preventDefault(); closePickrPop(); }
      else if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); savePickrPop(); }
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (isTextFocus(dom.active(sourceDoc)) || isTextFocus(doc.activeElement)) return;
    const lower = String(event.key ?? "").toLowerCase();
    if (lower === "f" && !event.repeat && feedbackView?.relay && feedbackUi?.flip()) {
      event.preventDefault();
      return;
    }
    if (lower === "p" && canEditPickr()) {
      event.preventDefault();
      setPickrOn(!pickrOn);
      return;
    }
    if (!pickrLive() || !pickrActive.current || !pickrActive.optionId) return;
    // Keep Enter working on focused buttons or links of the outer page.
    if (sourceDoc === doc && lower === "enter" && /^(BUTTON|A)$/.test(doc.activeElement?.tagName ?? "")) return;
    const entry = pickrFrames.get(pickrActive.optionId);
    if (!entry?.scope || !canEditEntry(entry)) return;
    const curPath = readOption(entry, () => (dom.contains(entry.scope, pickrActive.current) ? partPathString(pickrActive.current, entry.scope, dom) : null));
    if (curPath === null) return;
    const result = applyPickrKey(event.key, {
      current: pickrActive.current,
      onStep: (dir) => stepPickr(entry.optionId, dir),
      onRemove: () => removePickrMark(entry, curPath),
      onOpenDialog: (el) => openPickrPop(entry, el),
      onResetLevel: () => {
        pickrActive.level = null;
        if (pickrActive.mx >= 0) {
          const chain = readOption(entry, () => chainAtPoint(entry.scope, pickrActive.mx, pickrActive.my, dom));
          if (!chain) return;
          const next = hoverSelection({ level: null }, feedbackView?.relay ? chain.filter(namedPart) : chain);
          pickrActive.chain = next.chain;
          pickrActive.current = next.current;
          drawFrameOverlay(entry);
        }
      },
    });
    if (result.preventDefault) event.preventDefault();
  }

  function detachPickrEntry(entry) {
    win.clearTimeout(entry.bumpTimer);
    entry.bumpTimer = null;
    entry.detachFrame?.();
    entry.detachFrame = null;
    entry.frame?.removeEventListener("load", entry.onLoad);
    entry.onLoad = null;
    entry.unreadableNode?.remove();
    entry.listNode?.remove();
  }

  function detachPickrOption(optionId) {
    const existing = pickrFrames.get(optionId);
    if (!existing) return;
    detachPickrEntry(existing);
    pickrFrames.delete(optionId);
    if (pickrActive.optionId === optionId) {
      pickrActive.optionId = null;
      pickrActive.chain = [];
      pickrActive.current = null;
      pickrActive.level = null;
    }
    if (pickrPeek?.optionId === optionId) pickrPeek = null;
    if (pickrEdit?.entry === existing) closePickrPop();
  }

  function clearPickrFrames() {
    for (const entry of pickrFrames.values()) detachPickrEntry(entry);
    pickrFrames.clear();
    pickrActive.optionId = null;
    pickrActive.chain = [];
    pickrActive.current = null;
    pickrActive.level = null;
    pickrPeek = null;
    closePickrPop();
  }

  function registerPickrOption({ optionId, label, frame = null, frameUrl = "", container = null, stage, zoom = null, foot, editable = true, round = view?.round ?? 1 }) {
    detachPickrOption(optionId);
    const unreadableNode = make("p", "cmp-pickr-unreadable", "Pickr cannot read this option.");
    unreadableNode.dataset.pickrUnreadable = optionId;
    unreadableNode.hidden = true;
    const listNode = make("div", "cmp-pickr-marks");
    listNode.dataset.pickrList = optionId;
    listNode.hidden = true;
    if (foot) foot.prepend(unreadableNode, listNode);
    const entry = {
      optionId, round, label, frame, expectedUrl: frame ? normalizeDocUrl(frameUrl || frame.getAttribute?.("src") || "") : "",
      container, isInline: Boolean(container && !frame), stage, zoom, unreadableNode, listNode, editable: Boolean(editable),
      fdoc: null, scope: null, overlayDoc: null, rootEl: null, cursorEl: null,
      overlay: null, marksLayer: null, reticle: null, retLabel: null,
      bumpTimer: null, wheel: createWheelStepper(), detachFrame: null, onLoad: null,
      savedCursor: "", savedUserSelect: "", unreadable: false,
    };
    pickrFrames.set(optionId, entry);
    if (entry.isInline) attachPickrInline(entry);
    else attachPickrFrame(entry);
    return entry;
  }

  function mountPickrSurface(entry, { fdoc = null, scope, odoc, rootEl, cursorEl, overlayHost, overlayStyle, extraListeners = [], onDetach = null }) {
    const cursorStyle = dom.style(cursorEl);
    entry.savedCursor = cursorStyle.cursor || "";
    entry.savedUserSelect = cursorStyle.userSelect || "";

    const overlay = overlayNode(odoc, "div", overlayStyle);
    const marksLayer = overlayNode(odoc, "div", { pointerEvents: "none" });
    const reticle = overlayNode(odoc, "div", {
      display: "none", position: "absolute", left: "0", top: "0", boxSizing: "border-box", borderRadius: "10px", pointerEvents: "none",
      transition: "transform 150ms cubic-bezier(.2,.8,.2,1), width 150ms cubic-bezier(.2,.8,.2,1), height 150ms cubic-bezier(.2,.8,.2,1), box-shadow 180ms ease",
    });
    const retLabel = overlayNode(odoc, "div", {
      position: "absolute", whiteSpace: "nowrap", maxWidth: "calc(100vw - 16px)", overflow: "hidden", textOverflow: "ellipsis",
      borderRadius: "999px", padding: "2px 10px", display: "flex", gap: "9px", alignItems: "center", pointerEvents: "none",
    });
    addTo(reticle, retLabel);
    addTo(overlay, marksLayer, reticle);
    addTo(overlayHost, overlay);

    const hoverAt = (x, y, fallbackTarget = null) => {
      if (!pickrLive(entry) || pickrEdit) return;
      if (entry.frame && !frameUrlMatches(entry, entry.fdoc)) { dropFrame(entry); return; }
      const prevOpt = pickrActive.optionId;
      pickrActive.optionId = entry.optionId;
      pickrActive.mx = x;
      pickrActive.my = y;
      let chain = chainAtPoint(scope, x, y, dom);
      if (!chain.length && fallbackTarget) chain = chainFromElement(fallbackTarget, scope, dom);
      if (feedbackView?.relay) chain = chain.filter(namedPart);
      const next = hoverSelection({ level: pickrActive.level }, chain);
      pickrActive.chain = next.chain;
      pickrActive.current = next.current;
      if (prevOpt && prevOpt !== entry.optionId) {
        const prev = pickrFrames.get(prevOpt);
        if (prev) drawFrameOverlay(prev);
      }
      drawFrameOverlay(entry);
    };

    const onMouseMove = (event) => hoverAt(event.clientX, event.clientY, event.target);
    const onMouseLeave = () => {
      if (pickrActive.optionId === entry.optionId && !pickrEdit) {
        pickrActive.current = null;
        pickrActive.chain = [];
        drawFrameOverlay(entry);
      }
    };
    const onWheel = (event) => {
      if (!pickrLive(entry) || pickrEdit) return;
      event.preventDefault();
      if (pickrActive.optionId !== entry.optionId || !pickrActive.current) {
        hoverAt(event.clientX, event.clientY, event.target);
      }
      const now = win.performance?.now?.() ?? Date.now();
      const dir = entry.wheel.feed(event.deltaY, now);
      if (dir !== 0) stepPickr(entry.optionId, dir);
    };
    const onClick = (event) => {
      if (!pickrLive(entry)) return;
      event.preventDefault();
      event.stopPropagation();
      if (pickrEdit) { closePickrPop(); return; }
      const target = pickrActive.optionId === entry.optionId && pickrActive.current && dom.contains(scope, pickrActive.current)
        ? pickrActive.current
        : chainFromElement(event.target, scope, dom)[0];
      if (target) openPickrPop(entry, target);
    };
    const onBlock = (event) => {
      if (!pickrLive(entry)) return;
      event.preventDefault();
      event.stopPropagation();
    };
    const onScroll = () => {
      if (pickrLive(entry) && !pickrEdit && pickrActive.optionId === entry.optionId && pickrActive.mx >= 0) {
        hoverAt(pickrActive.mx, pickrActive.my);
      }
      if (pickrEdit?.entry === entry) pickrEdit.placedAt = null;
      drawFrameOverlay(entry);
    };

    const listeners = [
      [scope, "mousemove", onMouseMove], [scope, "mouseleave", onMouseLeave], [scope, "wheel", onWheel, { passive: false }],
      [scope, "click", onClick, true], [scope, "auxclick", onBlock, true], [scope, "submit", onBlock, true],
      ...extraListeners({ onScroll }),
    ].map(([target, type, fn, options]) => [target, type, (event) => { readOption(entry, () => fn(event)); }, options]);
    entry.detachFrame = () => {
      // The document can be gone or unreadable now, so each step stands alone.
      for (const item of listeners) { try { dom.unlisten(...item); } catch {} }
      try { dom.remove(overlay); } catch {}
      try { Object.assign(cursorStyle, { cursor: entry.savedCursor, userSelect: entry.savedUserSelect }); } catch {}
      try { onDetach?.(); } catch {}
    };
    for (const item of listeners) dom.listen(...item);

    Object.assign(entry, { fdoc, scope, overlayDoc: odoc, rootEl, cursorEl, overlay, marksLayer, reticle, retLabel, unreadable: false });
    entry.unreadableNode.hidden = true;
    syncFrameCursor(entry);
    drawFrameOverlay(entry);
  }

  function attachPickrInline(entry) {
    readOption(entry, () => {
      if (!entry.container || !entry.stage) return;
      for (const old of [...entry.stage.children]) {
        if (dom.hasAttr(old, PICKR_OVERLAY_ATTR)) dom.remove(old);
      }
      entry.stage.classList.add("cmp-pickr-body");
      mountPickrSurface(entry, {
        scope: entry.container,
        odoc: doc,
        rootEl: entry.container,
        cursorEl: entry.container,
        overlayHost: entry.stage,
        overlayStyle: { position: "absolute", top: `${Math.max(0, entry.container.offsetTop || 0)}px`, right: "0", bottom: "0", left: "0", pointerEvents: "none", zIndex: "5", overflow: "hidden" },
        extraListeners: ({ onScroll }) => [[entry.container, "scroll", onScroll]],
        onDetach: () => entry.stage?.classList.remove("cmp-pickr-body"),
      });
    });
  }

  function attachPickrFrame(entry) {
    const onLoad = () => {
      if (pickrEdit?.entry === entry && !frameUrlMatches(entry, entry.fdoc)) closePickrPop();
      // Off until the whole setup of the new document is done.
      dropFrame(entry);
      readOption(entry, setupFrame);
    };
    const setupFrame = () => {
      // The frame is an element of the page, so these two reads are safe. They can throw for another origin.
      const fdoc = entry.frame.contentDocument;
      const fwin = entry.frame.contentWindow;
      if (!fdoc || !dom.body(fdoc) || !dom.root(fdoc) || !frameUrlMatches(entry, fdoc)) return;

      if (feedbackView?.relay) {
        if (!namedPart(dom.body(fdoc)) && !dom.queryAll(dom.body(fdoc), "[data-part], [data-component], [data-c]").length) return;
        spliceParts(fdoc);
      }
      // Remove any stale overlay if this document was reused.
      for (const old of dom.queryAll(dom.root(fdoc), `[${PICKR_OVERLAY_ATTR}]`)) dom.remove(old);
      if (!dom.body(fdoc)) return;
      mountPickrSurface(entry, {
        fdoc,
        scope: fdoc,
        odoc: fdoc,
        rootEl: dom.body(fdoc),
        cursorEl: dom.root(fdoc),
        overlayHost: dom.root(fdoc),
        overlayStyle: { position: "fixed", inset: "0", pointerEvents: "none", zIndex: "2147483647", overflow: "hidden" },
        extraListeners: ({ onScroll }) => [
          [fdoc, "keydown", (event) => handlePickrKeyDown(event, fdoc)],
          [fwin, "scroll", onScroll, true],
          [fwin, "resize", () => drawFrameOverlay(entry)],
        ],
      });
    };
    entry.onLoad = onLoad;
    entry.frame.addEventListener("load", onLoad);
  }

  function option(item, mode, readOnly) {
    const card = make("section", "cmp-option");
    card.dataset.option = item.optionId;
    const head = make("header", "cmp-option-head");
    const titleBox = make("div", "cmp-option-title");
    const nameRow = make("div", "cmp-option-name-row");
    const name = make("strong", "", item.label);
    name.title = item.label;
    nameRow.append(name);
    const pickedBadge = make("span", "cmp-option-picked", "Picked");
    pickedBadge.setAttribute("aria-hidden", "true");
    pickedBadge.hidden = true;
    nameRow.append(pickedBadge);
    titleBox.append(nameRow);
    const isRec = item.optionId === view.recommended;
    const anySub = view.options.some((other) => other.summary || other.optionId === view.recommended);
    if (item.summary || isRec || anySub) {
      const subRow = make("div", "cmp-option-sub");
      if (isRec) subRow.append(make("span", "cmp-option-rec", "Recommended"));
      if (item.summary) {
        const summary = make("span", "cmp-summary", item.summary);
        summary.title = item.summary;
        subRow.append(summary);
      }
      titleBox.append(subRow);
    }
    head.append(titleBox);
    const tools = make("div", "cmp-option-tools");
    const stage = make("div", "cmp-body");
    const foot = make("footer", "cmp-option-foot");
    if (item.format === "html") {
      // An HTML option is untrusted: its frame has the origin of the page so Pickr can read its parts, and still no scripts and no network.
      const frame = make("iframe");
      frame.setAttribute("sandbox", "allow-same-origin");
      frame.title = item.label;
      stage.append(frame);
      const zoom = mountFrameZoom({ document: doc, stage, host: tools, name: `compare:${view.workflow}`, label: item.label, storage: storage() });
      zoom.element.addEventListener("click", () => win.setTimeout(drawPickrOverlays, 0));
      zooms.push(zoom);
      const frameUrl = `${body.frames}/${view.sessionId}/${encodeURIComponent(item.optionId)}`;
      registerPickrOption({ optionId: item.optionId, label: item.label, frame, frameUrl, stage, zoom, foot });
      frame.src = frameUrl;
    } else {
      // Text and Markdown both show as literal text in semantic blocks, never as live HTML.
      const pre = make("pre", `cmp-text format-${item.format}`);
      renderTextBlocks(doc, pre, item.content);
      stage.append(pre);
      registerPickrOption({ optionId: item.optionId, label: item.label, container: pre, stage, foot });
    }
    const pick = make("button", "cmp-pick-button", "Pick this option");
    pick.type = "button";
    pick.dataset.pick = item.optionId;
    pick.addEventListener("click", () => pickOption(item.optionId));
    const comment = make("textarea");
    comment.rows = 2;
    comment.setAttribute("aria-label", `Comment on ${item.label}`);
    comment.placeholder = readOnly ? "No comment" : `Comment on ${item.label} (optional)`;
    comment.dataset.comment = item.optionId;
    comment.value = readOnly ? view.result?.comments[item.optionId] ?? "" : draft.comments[item.optionId] ?? "";
    // The store limit. A restored or a set value can be longer: then `/overlong` makes both buttons refuse.
    // render() makes the field read-only for a submitted session and while the panel is locked.
    comment.maxLength = TEXT_MAX;
    comment.addEventListener("input", () => commentOption(item.optionId, comment.value));
    foot.append(pick, comment);
    card.append(head, stage, foot);
    if (mode === "columns") {
      const controls = make("span", "cmp-fold-controls");
      const rail = make("button", "cmp-rail");
      const mark = make("span", "cmp-rail-pick", " ✓");
      mark.setAttribute("aria-hidden", "true");
      mark.hidden = true;
      rail.append(make("span", "cmp-rail-label", item.label), mark);
      rail.type = "button";
      rail.hidden = true;
      rail.setAttribute("aria-label", `Show ${item.label}`);
      rail.title = `Show ${item.label}`;
      stage.id = `cmp-body-${item.optionId}`;
      rail.setAttribute("aria-controls", stage.id);
      rail.setAttribute("aria-expanded", "false");
      for (const direction of ["left", "right"]) {
        const fold = make("button", "btn-ghost", `Fold ${direction}`);
        fold.type = "button";
        fold.dataset.fold = direction;
        fold.setAttribute("aria-label", `Fold ${item.label} to the ${direction}`);
        fold.setAttribute("aria-controls", stage.id);
        fold.addEventListener("click", () => {
          folds.set(item.optionId, direction);
          layoutColumns();
          rail.focus();
        });
        controls.append(fold);
      }
      const solo = make("button", "btn-ghost", "Solo");
      solo.type = "button";
      solo.setAttribute("aria-label", `Show ${item.label} alone`);
      solo.addEventListener("click", () => {
        const index = view.options.findIndex((other) => other.optionId === item.optionId);
        folds.clear();
        view.options.forEach((other, at) => {
          if (other.optionId !== item.optionId) folds.set(other.optionId, at < index ? "left" : "right");
        });
        layoutColumns();
      });
      controls.append(solo);
      tools.prepend(controls);
      rail.addEventListener("click", () => {
        const direction = folds.get(item.optionId);
        folds.delete(item.optionId);
        layoutColumns();
        controls.querySelector(`[data-fold="${direction}"]`)?.focus();
      });
      card.append(rail);
    }
    if (tools.childElementCount) head.append(tools);
    return card;
  }

  function layoutColumns() {
    const columns = view && viewMode() === "columns";
    if (!globalThis.__WALKR_APP_ONLY__ && !managedChrome) $("showAll").hidden = !columns || !folds.size;
    else if (!inRender) emitChrome();
    $("stage").classList.toggle("has-folds", Boolean(columns && folds.size));
    $("stage").classList.toggle("is-grid-2x2", Boolean(columns && view.options.length >= 4 && folds.size === 0));
    const tracks = [];
    for (const card of $("stage").children) {
      const direction = columns && folds.get(card.dataset.option);
      const folded = Boolean(direction);
      tracks.push(folded ? "var(--cmp-rail-width)" : "minmax(0, 1fr)");
      card.classList.toggle("is-folded", folded);
      card.dataset.fold = direction || "";
      for (const child of card.children) child.hidden = child.classList.contains("cmp-rail") ? !folded : folded;
      for (const button of card.querySelectorAll("[data-fold], .cmp-rail")) button.setAttribute("aria-expanded", String(!folded));
    }
    $("stage").style.setProperty("--cmp-columns", tracks.join(" "));
    drawPickrOverlays();
  }

  function context(target = view) {
    const parts = [make("h2", "", "Brief"), make("p", "cmp-pre", target.brief)];
    if (target.clarifications.length) {
      const list = make("dl");
      for (const item of target.clarifications) list.append(make("dt", "", item.question), make("dd", "", item.answer));
      parts.push(make("h2", "", "Answers before the start"), list);
    }
    if (target.outcome) parts.push(make("h2", "", "Outcome of the agent"), make("p", "cmp-pre", target.outcome.summary));
    parts.push(make("p", "cmp-meta", `Session ${target.sessionId}`));
    return parts;
  }

  // A change in the panel: the pick moves the column marks, the note and the Next round card stay in the draft for a
  // redraw. The render after the first selection draws the panel again with the Next round cards (drawDecision).
  function changed({ surfaceId, path, value }) {
    if (surfaceId !== DECISION || !view || view.status !== "open") return;
    if (path === "/note") { draft.note = typeof value === "string" ? value : ""; return; }
    if (path === "/next") {
      const [round] = Array.isArray(value) ? value : [];
      draft.next = view.nextRounds?.some((item) => item.roundId === round) ? round : FROM_FEEDBACK;
      return;
    }
    if (path !== "/pick") return;
    const [chosen] = Array.isArray(value) ? value : [];
    draft.none = chosen === NO_FIT;
    draft.pick = view.options.some((item) => item.optionId === chosen) ? chosen : null;
    render();
  }

  // Submit (done) and Next round of the panel. Nothing goes to the server before one of these clicks. An action of a
  // panel that was built for another session than the selected one sends nothing.
  function decide({ action }) {
    if (action.name !== "submit" || action.surfaceId !== DECISION || !view || view.status !== "open" || busy || pending) return;
    if (action.context.sessionId !== view.sessionId) return;
    const [chosen] = Array.isArray(action.context.pick) ? action.context.pick : [];
    const note = typeof action.context.note === "string" ? action.context.note.trim() : "";
    const known = view.options.some((item) => item.optionId === chosen);
    const comments = Object.fromEntries(Object.entries(draft.comments).filter(([, text]) => text.trim()));
    const pickr = (draft.pickr ?? []).map((item) => ({
      optionId: item.optionId,
      component: item.component,
      path: item.path,
      comment: item.comment.trim(),
      ...(item.text?.trim() ? { text: item.text.trim() } : {}),
    }));
    // Submit (done) sends no nextRound, also when a suggestion card is selected. Next round sends the roundId of the
    // selected suggestion, or FEEDBACK_ROUND for the card "From my comments and note" and in a session without suggestions.
    const [round] = action.context.button === "more" && Array.isArray(action.context.next) ? action.context.next : [];
    const nextRound = action.context.button !== "more" ? null : view.nextRounds?.some((item) => item.roundId === round) ? round : FEEDBACK_ROUND;
    // The rule of the store: a pick, or "No option fits" with a note; with Next round, a comment, a Pickr mark or a suggestion also does.
    // Each comment has at most TEXT_MAX characters.
    if (overLong(draft)) return;
    if (!known && !(chosen === NO_FIT && (note || (nextRound && (nextRound !== FEEDBACK_ROUND || Object.keys(comments).length || pickr.length))))) return;
    void send({
      op: "submit",
      sessionId: view.sessionId,
      body: {
        actionId: newId(),
        pick: known ? chosen : null,
        comments,
        ...(note ? { note } : {}),
        ...(nextRound ? { nextRound } : {}),
        ...(pickr.length ? { pickr } : {}),
      },
    });
  }

  // The control of the panel that has the focus: the ID of its component, the value of a radio, and the caret of a text
  // field. A new draw of the same panel gives the focus back to the same control, so the first show of the Next round
  // cards keeps the focus on the card that the owner just selected, and the note keeps its caret.
  function focusOf() {
    if (!decision) return null;
    const active = doc.activeElement;
    const part = active && decision.element.contains(active) ? active.closest("[data-a2ui-id]") : null;
    if (!part) return null;
    const text = active.tagName === "TEXTAREA" || active.tagName === "INPUT" && active.type === "text";
    return { id: part.dataset.a2uiId, tag: active.tagName, value: active.type === "radio" ? active.value : null,
      caret: text ? [active.selectionStart, active.selectionEnd, active.selectionDirection, active.scrollTop] : null };
  }
  function refocus(spot) {
    const part = decision && spot && [...decision.element.querySelectorAll("[data-a2ui-id]")].find((node) => node.dataset.a2uiId === spot.id);
    if (!part) return;
    const target = [part, ...part.querySelectorAll("input, textarea, button")]
      .find((node) => node.tagName === spot.tag && (spot.value === null || node.value === spot.value));
    if (!target || target.disabled) return;
    target.focus({ preventScroll: true });
    if (spot.caret) {
      const [start, end, direction, top] = spot.caret;
      target.setSelectionRange(start, end, direction);
      target.scrollTop = top;
    }
  }

  // The selection and the scroll of the note, apart from the focus: a new draw of the same panel puts them back, also
  // when another control has the focus.
  const noteField = () => decision?.element.querySelector('[data-a2ui-id="note"] textarea') ?? null;
  function noteSpot() {
    const field = noteField();
    return field ? [field.selectionStart, field.selectionEnd, field.selectionDirection, field.scrollTop] : null;
  }
  function renote(spot) {
    const field = noteField();
    if (!field || !spot) return;
    const [start, end, direction, top] = spot;
    field.setSelectionRange(start, end, direction);
    field.scrollTop = top;
  }

  // The first show of the Next round cards makes the panel taller. Bring the first Next round card into view with the
  // smallest scroll of the side column (of the main area in the stacked layout). The note and the buttons stay in view
  // in the sticky foot of the panel, so the scroll keeps the card above the foot: --cmp-foot (src/compare.css) gives the
  // height of the foot to the scroll padding of each scroll area. Only that draw calls it: a poll draws no new panel, so
  // it never scrolls.
  function reveal() {
    const foot = decision.element.querySelector('[data-a2ui-id="send"]');
    if (foot) doc.documentElement.style.setProperty("--cmp-foot", `${Math.ceil(foot.getBoundingClientRect().height)}px`);
    decision.element.querySelector('[data-a2ui-id="next"] .a2-option')?.scrollIntoView?.({ block: "nearest" });
  }

  // Take the panel away: no control of it stays live.
  function clearDecision() {
    if (!decision) return;
    decision.apply([{ version: A2UI_VERSION, deleteSurface: { surfaceId: DECISION } }]);
    decisionText.hidden = true;
    decisionText.replaceChildren();
  }

  // Draw the panel for a new session or status, and once more when the Next round cards show after the first selection.
  // Otherwise only `/locked` changes, so the note keeps its focus and text. A new draw of the same session gives the focus
  // back to the control that had it. A refusal keeps the key, so an unchanged poll never retries it. The note keeps its selection through the new draw.
  function drawDecision() {
    if (!view) {
      if (decisionKey !== "") clearDecision();
      decisionKey = "";
      return;
    }
    ensureDecision();
    const locked = busy || Boolean(pending);
    if (view.status === "open" && (draft.pick || draft.none)) draft.chose = true;
    const key = `${view.sessionId}/${view.status}/${view.status === "open" ? showsNextCards(view, draft) : Boolean(view.outcome)}`;
    if (key !== decisionKey) {
      const same = decisionKey.startsWith(`${view.sessionId}/`);
      const spot = same ? focusOf() : null, noted = same ? noteSpot() : null;
      const cardsShow = decisionKey === `${view.sessionId}/open/false` && key === `${view.sessionId}/open/true`;
      const drawn = decision.apply(decisionMessages(view, draft, { locked, frames: body.frames })).ok;
      if (drawn) { renote(noted); refocus(spot); }
      if (drawn && cardsShow) reveal();
      if (drawn) { decisionText.hidden = true; decisionText.replaceChildren(); }
      else if (view.status !== "open") {
        // The result always shows: as plain text when the surface refuses it, and with no control of an older draw.
        clearDecision();
        decisionText.replaceChildren(make("h2", "", "Your decision"), make("p", "cmp-pre", resultText(view)));
        decisionText.hidden = false;
      }
      else {
        clearDecision();
        decisionText.textContent = "The decision panel cannot show this session.";
        decisionText.hidden = false;
      }
      decisionRefused = !drawn; decisionKey = key; decisionLocked = locked;
    } else if (!decisionRefused && view.status === "open" && locked !== decisionLocked) {
      decisionLocked = locked;
      decision.apply([{ version: A2UI_VERSION, updateDataModel: { surfaceId: DECISION, path: "/locked", value: locked } }]);
    }
  }

  // A submitted result waits for the receipt of the agent (`receivedAt`). A saved outcome also proves that the agent has
  // the result, so a session with an outcome and no receipt shows no line. The text only changes on a new value, so a
  // screen reader announces each change once. `loaded` reads the view again after the write, because it moves `updatedAt`.
  function drawReceipt() {
    if (!receipt) return;
    const text = !view || view.status === "open" || (!view.receivedAt && view.outcome) ? ""
      : view.receivedAt ? `The agent received your result at ${localTime(view.receivedAt)}.` : "Waiting for the agent to read your result.";
    if (receipt.textContent !== text) receipt.textContent = text;
    receipt.dataset.receipt = !text ? "" : view.receivedAt ? "received" : "waiting";
    receipt.hidden = !text;
  }

  // The links between the rounds of one comparison, outside the panel. They come from the current rows at each draw: the
  // earlier round is the row of `previous.sessionId`, and the later rounds are the rows whose `previousSessionId` names
  // this session, in creation order. So a later round shows as soon as a poll lists it. An earlier session that is not in
  // the list shows its session ID as text. Drawn again only on a change.
  function drawRounds() {
    const active = feedbackView ?? view;
    const rows = [...sessions, ...archived].filter(feedbackView ? isFeedback : isCompare);
    const earlier = active?.previous ? active.previous.sessionId : null;
    const earlierRow = earlier ? rows.find((item) => item.ref === earlier) ?? null : null;
    const later = active ? rows.filter((item) => item.previousSessionId === active.sessionId).sort((a, b) => order(a.time, b.time) || order(a.ref, b.ref)) : [];
    const key = active ? JSON.stringify([Boolean(feedbackView), active.sessionId, active.round ?? 1, earlier, earlierRow?.title ?? null, later.map((item) => [item.ref, item.title])]) : "";
    if (key === roundsKey) return;
    roundsKey = key;
    if (!feedbackView && renderer === "a2ui") {
      if (!preview) { ensurePreview(); $("rounds").hidden = true; return; }
      const lines = [...(earlier ? [{ prefix: `Round ${active.round ?? 2}. Earlier round:`, title: earlierRow?.title ?? earlier, target: earlierRow?.ref }] : []),
        ...later.map((item) => ({ prefix: "Next round:", title: item.title, target: item.ref }))];
      preview.rounds(lines); $("rounds").hidden = !lines.length;
      return;
    }
    const link = (sessionId, text) => {
      const button = make("button", "cmp-round-link", text);
      button.type = "button";
      button.dataset.round = sessionId;
      button.addEventListener("click", () => select(sessionId));
      return button;
    };
    const lines = [];
    if (earlier) {
      const line = make("p", "cmp-round-line", `Round ${active.round ?? 2}. Earlier round: `);
      line.append(earlierRow ? link(earlier, earlierRow.title) : make("span", "cmp-round-name", earlier));
      lines.push(line);
    }
    for (const item of later) {
      const line = make("p", "cmp-round-line", "Next round: ");
      line.append(link(item.ref, item.title));
      lines.push(line);
    }
    $("rounds").replaceChildren(...lines);
    $("rounds").hidden = !lines.length;
  }

  function workflowEntries() {
    const wfEntries = [...new Map(listed().filter((item) => item.workflow).map((item) => [`${item.type}:${item.workflow}`, item])).values()]
      .sort((a, b) => order(a.workflow, b.workflow) || order(a.type, b.type));
    const wfCounts = new Map();
    for (const item of wfEntries) wfCounts.set(item.workflow, (wfCounts.get(item.workflow) ?? 0) + 1);
    return wfEntries.map((item) => ({
      value: `${item.type}:${item.workflow}`,
      label: wfCounts.get(item.workflow) > 1 ? `${item.type === "feedback" ? "Feedback" : "Compare"} · ${item.workflow}` : item.workflow,
    }));
  }

  function buildChromeState(focusedRef) {
    const isFb = Boolean(feedbackView);
    const isPreview = !isFb && renderer === "a2ui";
    const workflows = workflowEntries();
    // A filter of the other view, or of a session that left, has no entry. The archive that is not read yet keeps it.
    if (filterValue && (!archiveView || archivedLoaded) && !workflows.some((item) => item.value === filterValue)) filterValue = "";
    const list = shown();
    // A poll can move the focused row past the loaded rows. Keep the list through that row, with no gap.
    if (focusedRef) rowLimit = Math.max(rowLimit, list.findIndex((item) => item.ref === focusedRef) + 1);
    const drawn = list.slice(0, rowLimit);
    const index = list.findIndex((item) => item.ref === selected);
    const currentViewMode = view ? viewMode() : "";
    const columns = Boolean(view && !isFb && currentViewMode === "columns");
    const openTarget = isFb ? Boolean(feedbackUi?.hasOpenPreview(feedbackView)) : Boolean(view && view.status === "open");
    const head = isFb ? {
      typeVisible: true,
      typeText: `Feedback · ${feedbackView.workflow}`,
      typeKind: "feedback",
      typeWorkflow: feedbackView.workflow,
      originItems: originParts(feedbackView),
      title: feedbackView.title,
      stateText: feedbackUi?.statusText(feedbackView) ?? (feedbackView.status === "submitted" ? "Submitted" : "Waiting for feedback"),
      stateStatus: feedbackView.status === "submitted" ? "submitted" : "open",
    } : view ? {
      typeVisible: true,
      typeText: `Compare · ${view.workflow}`,
      typeKind: "compare",
      typeWorkflow: view.workflow,
      originItems: originParts(view),
      title: view.title,
      stateText: view.status !== "open" ? "Submitted" : "Waiting for your pick",
      stateStatus: view.status !== "open" ? "submitted" : "open",
    } : {
      typeVisible: Boolean(record),
      typeText: record ? (record.type === "feedback" ? "Feedback" : "Compare") : "",
      typeKind: record ? record.type : "",
      typeWorkflow: null,
      originItems: [],
      title: record ? record.title : "Walkr sessions",
      stateText: record ? record.state : "",
      stateStatus: "",
    };
    const showTabs = Boolean(view && !isFb && !isPreview && currentViewMode === "single");
    const picked = view ? (view.status !== "open" ? view.result.pick : draft.pick) : null;
    const activeTab = view ? Math.min(single, view.options.length - 1) : 0;
    return {
      loaded: historyLoaded,
      mode: isFb ? "feedback" : view ? "compare" : "",
      listOpen,
      waitCount: sessions.filter(waitsForOwner).length,
      newCount: sessions.filter((item) => item.isNew).length,
      canNewer: list.length > 0 && index !== 0,
      canOlder: list.length > 0 && index !== list.length - 1,
      filterValue,
      workflows,
      renderer,
      rendererDisabled: isFb,
      viewMode: currentViewMode,
      viewModeDisabled: !view,
      viewModes: view ? Object.keys(VIEWS).map((value) => ({ value, label: VIEWS[value] })) : [],
      showAllVisible: Boolean(columns && folds.size > 0),
      showAllControls: isPreview ? "aStage" : "stage",
      pickrVisible: openTarget,
      pickrDisabled: !openTarget || busy || Boolean(pending),
      pickrOn: Boolean(openTarget && pickrOn),
      rows: drawn.map((item) => sessionRow(item, selected, { archived: archiveView, readOnly: readOnlyPage, confirm: confirming?.ref === item.ref ? confirming.op : "" })),
      rowCount: rowCountText(drawn.length, list.length),
      canMore: drawn.length < list.length,
      query,
      archiveView,
      managing,
      emptyText: archiveView && !archivedLoaded
        ? (error.startsWith("Could not read") ? "Walkr could not read the archive." : "Reading the archive.")
        : listed().length ? "No session matches." : archiveView ? "No archived session." : "No session yet.",
      head,
      alert: {
        visible: Boolean(error || pending),
        text: error || (pending ? "A request is not confirmed. Retry the same request." : ""),
        hasPending: Boolean(pending),
        busy,
      },
      tabs: {
        visible: showTabs,
        items: showTabs ? view.options.map((item, at) => ({
          optionId: item.optionId,
          label: item.label,
          selected: at === activeTab,
          picked: item.optionId === picked,
        })) : [],
      },
    };
  }

  // Drawn again only on a change, so a poll keeps the focus and the scroll of the list.
  function drawRows({ rows, managing: locked }) {
    const key = JSON.stringify([rows, locked]);
    if (key === listKey) return;
    listKey = key;
    const part = (spec) => {
      const node = make("span", spec.className, spec.text);
      if (spec.data) Object.assign(node.dataset, spec.data);
      if (spec.title !== undefined) node.title = spec.title;
      return node;
    };
    $("sessions").replaceChildren(...rows.map((row) => {
      const li = make("li"), button = make("button"), top = make("span", "cmp-row-top");
      button.type = "button";
      Object.assign(button.dataset, row.data);
      if (row.current) button.setAttribute("aria-current", "true");
      top.append(...row.top.map(part));
      button.append(top, ...row.parts.map(part));
      button.setAttribute("aria-label", row.label);
      button.addEventListener("click", () => select(row.data.session));
      li.append(button);
      if (!row.actions.length) return li;
      const controls = make("div", "cmp-row-actions");
      if (row.question) {
        controls.setAttribute("role", "group");
        controls.setAttribute("aria-label", row.question);
        controls.append(make("p", "cmp-row-question", row.question));
      }
      controls.append(...row.actions.map((one) => {
        const action = make("button", "btn-ghost", one.label);
        action.type = "button";
        action.dataset.act = one.act;
        action.disabled = locked;
        action.setAttribute("aria-label", one.name);
        action.addEventListener("click", () => rowAction(row.data.session, one.act));
        return action;
      }));
      li.append(controls);
      return li;
    }));
  }

  function applyClassicChrome(state) {
    $("app").dataset.mode = state.mode;
    $("app").classList.toggle("is-list-closed", !state.listOpen);
    $("toggleList").setAttribute("aria-expanded", String(state.listOpen));
    $("waitCount").hidden = !state.waitCount;
    $("waitCount").textContent = state.waitCount ? `${state.waitCount} waiting` : "";
    $("newCount").hidden = !state.newCount;
    $("newCount").textContent = state.newCount ? `${state.newCount} new` : "";
    $("newer").disabled = !state.canNewer;
    $("older").disabled = !state.canOlder;
    $("renderer").value = state.renderer;
    $("renderer").disabled = state.rendererDisabled;
    $("showAll").setAttribute("aria-controls", state.showAllControls);
    $("showAll").hidden = !state.showAllVisible;
    const filter = $("typeFilter");
    const filterSig = state.workflows.map((item) => item.value).join();
    if (filter.dataset.workflows !== filterSig) {
      filter.replaceChildren(new win.Option("All workflows", ""), ...state.workflows.map((item) => new win.Option(item.label, item.value)));
      filter.dataset.workflows = filterSig;
    }
    filter.value = state.filterValue;
    $("empty").hidden = state.rows.length > 0;
    $("empty").textContent = state.emptyText;
    if ($("rowCount").textContent !== state.rowCount) $("rowCount").textContent = state.rowCount;
    $("more").hidden = !state.canMore;
    $("listActive").setAttribute("aria-pressed", String(!state.archiveView));
    $("listArchived").setAttribute("aria-pressed", String(state.archiveView));
    drawRows(state);
    $("type").hidden = !state.head.typeVisible;
    $("type").textContent = state.head.typeText;
    $("type").dataset.type = state.head.typeKind;
    if (state.head.typeWorkflow) $("type").dataset.workflow = state.head.typeWorkflow;
    else delete $("type").dataset.workflow;
    drawOrigin(feedbackView ?? view);
    $("title").textContent = state.head.title;
    $("state").textContent = state.head.stateText;
    $("state").dataset.status = state.head.stateStatus;
    const modeSelect = $("viewMode");
    modeSelect.disabled = state.viewModeDisabled;
    if (state.viewModes.length) {
      const modeSig = state.viewModes.map((item) => item.value).join();
      if ([...modeSelect.options].map((item) => item.value).join() !== modeSig) {
        modeSelect.replaceChildren(...state.viewModes.map((item) => new win.Option(item.label, item.value)));
      }
      modeSelect.value = state.viewMode;
    }
    drawAlert();
  }

  function emitChrome() {
    if (closed) return;
    const held = doc.activeElement, li = held?.closest("#sessions > li");
    const ref = li?.querySelector("button").dataset.session, act = held?.dataset.act;
    const state = buildChromeState(ref);
    const otherStep = held?.id === "newer" ? $("older") : held?.id === "older" ? $("newer") : null;
    // A draw can drop focus when it replaces or moves a row, or disables a step button.
    const restoreFocus = () => {
      if (doc.activeElement !== doc.body) return;
      if (otherStep) {
        if (held.disabled && !otherStep.disabled) otherStep.focus({ preventScroll: true });
        return;
      }
      rowNode(ref)?.querySelector(act ? `[data-act="${act}"]` : "button")?.focus({ preventScroll: true });
    };
    if (globalThis.__WALKR_APP_ONLY__ || managedChrome) {
      onChrome?.(state);
      if (ref || otherStep) afterDraw(restoreFocus);
    } else {
      applyClassicChrome(state);
      if (ref || otherStep) restoreFocus();
    }
  }

  function render() {
    if (closed) return;
    inRender = true;
    try {
      renderBody();
    } finally {
      inRender = false;
      emitChrome();
    }
  }

  function renderBody() {
    const isFb = Boolean(feedbackView);
    const isPreview = !isFb && renderer === "a2ui";
    if (isFb && feedbackView.sessionId !== drawerSession) {
      drawerSession = feedbackView.sessionId;
      if (narrow() || feedbackView.relay) listOpen = false;
    }
    drawDecision();
    drawReceipt();
    drawRounds();

    if ($("feedbackWork")) $("feedbackWork").hidden = !isFb;
    for (const id of ["work", "stage", "decide"]) $(id).hidden = !view;
    $("context").hidden = !view && !isFb;
    $("aStage").hidden = !isPreview || !view; $("aInfo").hidden = !isPreview;
    if (!view || !isPreview) $("aTabs").hidden = true;
    if (isPreview) {
      if (!globalThis.__WALKR_APP_ONLY__ && !managedChrome) $("tabs").hidden = true;
      $("stage").hidden = $("context").hidden = true;
    }
    $("original").hidden = isPreview || isFb || !view?.source;
    $("record").hidden = !record;
    // With no session, the page shows how to start one: the guidance of src/compare-server.js.
    const guide = !view && !isFb && !record && !sessions.length && !archiveView;
    $("guide").hidden = !guide;
    if (guide && !$("guide").childElementCount) {
      const part = make("section", "cmp-record-part");
      part.append(make("h2", "", "Start Compare"), ...[...doc.querySelectorAll("template[data-guide]")].map((item) => item.content.cloneNode(true)));
      $("guide").replaceChildren(part);
    }
    $("hint").hidden = Boolean(view || isFb || record || guide);
    if (isFb) {
      if (!globalThis.__WALKR_APP_ONLY__ && !managedChrome) $("tabs").hidden = true;
      folds.clear();
      for (const zoom of zooms.splice(0)) zoom.close();
      preview?.clear();
      if (stageKey) {
        clearPickrFrames();
        $("stage").replaceChildren();
        stageKey = "";
      }
      const fbEditable = Boolean(feedbackUi?.hasOpenPreview(feedbackView));
      if (feedbackView.sessionId !== pickrSession) {
        pickrSession = feedbackView.sessionId;
        pickrCanEditSession = fbEditable;
        pickrOn = fbEditable && storedPickrOn();
      } else if (fbEditable !== pickrCanEditSession) {
        pickrCanEditSession = fbEditable;
        pickrOn = fbEditable ? storedPickrOn() : false;
      }
      if (!fbEditable || busy || pending) {
        if (!fbEditable) pickrOn = false;
        closePickrPop();
      }
      const cKey = `${feedbackView.sessionId}/${Boolean(feedbackView.outcome)}`;
      if (cKey !== contextKey) {
        // The brief starts closed while an item is open, so the board keeps the height; open when no item is left.
        if (!contextKey.startsWith(`${feedbackView.sessionId}/`)) {
          $("context").open = !feedbackView.relay && !feedbackView.items.some((item) => item.status === "open" && !item.response);
        }
        contextKey = cKey;
        $("contextBody").replaceChildren(...context(feedbackView));
      }
      feedbackUi?.render({ view: feedbackView, locked: busy || Boolean(pending), frames: body.feedbackFrames || "" });
      if (pickrEdit && !canEditEntry(pickrEdit.entry)) closePickrPop();
      syncPickrChrome();
      drawPickrLists();
      drawPickrOverlays();
      return;
    }
    if (!view) {
      const key = record ? `${record.ref}/${record.error}` : "";
      if (key !== recordKey) {
        recordKey = key;
        $("record").replaceChildren(...(record ? [make("p", "cmp-record-error", `This record is not readable (${record.error}). The page does not change it. Preserve it before a recovery.`)] : []));
      }
      if (!globalThis.__WALKR_APP_ONLY__ && !managedChrome) $("tabs").hidden = true;
      folds.clear();
      if (isPreview) {
        if (!preview) ensurePreview();
        else {
          const lines = record ? [[$("record").textContent]] : guide ? [["Start Compare", "h2"],
            ...[...$("guide").querySelectorAll("p")].map((line) => [line.textContent])] : [[$("hint").textContent]];
          preview.empty(record ? `record/${key}` : guide ? "guide" : "hint", lines);
          $("guide").hidden = $("record").hidden = $("hint").hidden = true;
        }
      }
      for (const zoom of zooms.splice(0)) zoom.close();
      clearPickrFrames();
      syncPickrChrome();
      $("stage").replaceChildren();
      stageKey = "";
      return;
    }
    const readOnly = view.status !== "open";
    if (view.sessionId !== pickrSession) {
      pickrSession = view.sessionId;
      pickrCanEditSession = !readOnly;
      pickrOn = !readOnly && storedPickrOn();
    } else if (readOnly && pickrCanEditSession) {
      pickrCanEditSession = false;
      pickrOn = false;
    }
    if (readOnly || busy || pending) {
      if (readOnly) pickrOn = false;
      closePickrPop();
    }
    const mode = viewMode();

    syncPickrChrome();
    if (isPreview) {
      if (!preview) { ensurePreview(); return; }
      preview.render({ view, mode, single, folds, locked: readOnly || busy || Boolean(pending),
        comments: readOnly ? view.result.comments ?? {} : draft.comments, frames: body.frames, storage: storage(), picked: readOnly ? view.result.pick : draft.pick });
      drawPickrLists();
      drawPickrOverlays();
    } else drawCurrentStage(mode, readOnly);
  }

  function drawCurrentStage(mode, readOnly) {
    // Build the stage only when the session, its saved state or the view changes: frames and drafts stay while you read.
    single = Math.min(single, view.options.length - 1);
    const key = `${view.sessionId}/${view.status}/${mode}/${mode === "single" ? single : ""}/${Boolean(view.outcome)}`;
    if (key !== stageKey) {
      stageKey = key;
      clearPickrFrames();
      for (const zoom of zooms.splice(0)) zoom.close();
      $("contextBody").replaceChildren(...context());
      // The original text is folded above the options: open it to compare, close it to give the options the space.
      if (view.source) {
        $("originalLabel").textContent = view.source.label;
        $("originalText").textContent = view.source.content;
      }
      const visible = mode === "single" ? [view.options[single]] : view.options;
      $("stage").dataset.view = mode;
      $("stage").dataset.count = String(visible.length);
      $("stage").replaceChildren(...visible.map((item) => option(item, mode, readOnly)));
      if (!globalThis.__WALKR_APP_ONLY__ && !managedChrome) {
        $("tabs").hidden = mode !== "single";
        $("tabs").replaceChildren(...(mode === "single" ? view.options.map((item, at) => {
          const tab = make("button", "", item.label);
          tab.type = "button";
          tab.setAttribute("role", "tab");
          tab.setAttribute("aria-selected", String(at === single));
          tab.dataset.tab = item.optionId;
          tab.addEventListener("click", () => { single = at; render(); });
          return tab;
        }) : []));
      }
    }
    const picked = readOnly ? view.result.pick : draft.pick;
    layoutColumns();
    for (const card of $("stage").children) {
      const on = card.dataset.option === picked;
      card.dataset.picked = String(on);
      const pickedBadge = card.querySelector(".cmp-option-picked");
      if (pickedBadge) pickedBadge.hidden = !on;
      const rail = card.querySelector(".cmp-rail");
      if (rail) {
        const label = view.options.find((item) => item.optionId === card.dataset.option).label;
        rail.querySelector(".cmp-rail-pick").hidden = !on;
        rail.setAttribute("aria-label", `Show ${label}${on ? ", picked" : ""}`);
      }
    }
    if (!globalThis.__WALKR_APP_ONLY__ && !managedChrome) {
      for (const tab of $("tabs").children) tab.dataset.picked = String(tab.dataset.tab === picked);
    }
    for (const button of $("stage").querySelectorAll("[data-pick]")) {
      const on = button.dataset.pick === picked;
      button.setAttribute("aria-pressed", String(on));
      button.textContent = on ? (readOnly ? "Picked" : "Picked. Select again to clear.") : "Pick this option";
      button.disabled = busy || Boolean(pending) || readOnly;
      button.hidden = readOnly && !on;
    }
    // The comments lock with the panel, so a confirmed result and a retry hold the text that the fields show.
    for (const field of $("stage").querySelectorAll("[data-comment]")) field.readOnly = busy || Boolean(pending) || readOnly;
    drawPickrLists();
    drawPickrOverlays();
  }

  const step = (by) => { const list = shown(); const at = list.findIndex((item) => item.ref === selected); const next = at < 0 ? null : list[at + by]; if (next) select(next.ref); };
  const actions = {
    toggleList() { listOpen = !listOpen; store("list", listOpen ? "open" : "closed"); render(); },
    step,
    setFilter(value) { filterValue = String(value ?? ""); restartList(); render(); },
    setQuery(value) { query = String(value ?? ""); restartList(); emitChrome(); },
    setArchiveView(value) {
      if (archiveView === Boolean(value)) return;
      archiveView = Boolean(value);
      restartList(); render(); void load();
    },
    loadMore,
    rowAction,
    setRenderer(value) { switchRenderer(value === "a2ui" ? "a2ui" : "current"); store("renderer", renderer); address(selected, true); },
    setViewMode(value) { if (view) store(`view:${view.workflow}`, value); render(); },
    showAll() {
      if (renderer === "a2ui") { preview?.showAll(folds); return; }
      const first = $("stage").querySelector(".is-folded [data-fold]");
      folds.clear(); layoutColumns(); first?.focus();
    },
    togglePickr() { setPickrOn(!pickrOn); },
    select,
    retryPending() { if (pending) void send(pending); },
    selectTab(at) { single = at; render(); },
    onThemeChange() { win.setTimeout(drawPickrOverlays, 0); },
  };
  const onDocKeyDown = (event) => {
    handlePickrKeyDown(event, doc);
    // Escape first answers an open question of a row with Cancel, and clears a search (the browser does it).
    if (event.key === "Escape" && !event.defaultPrevented) {
      if (confirming) { event.preventDefault(); cancelConfirm(); return; }
      if (event.target === $("search") && query) return;
    }
    // Escape closes the list drawer of a Feedback session at 900 px or less and gives the focus back to its toggle.
    if (event.key === "Escape" && !event.defaultPrevented && feedbackView && listOpen && narrow()) {
      listOpen = false;
      render();
      $("toggleList").focus();
    }
  };
  const onDocClickCapture = (event) => {
    const pop = $("pickrPop");
    if (!pickrEdit || !pop || pop.contains(event.target)) return;
    closePickrPop();
    if (pickrLive()) {
      for (const entry of pickrFrames.values()) {
        if (entry.isInline && canEditEntry(entry) && entry.container && dom.contains(entry.container, event.target)) {
          event.preventDefault();
          event.stopPropagation();
          break;
        }
      }
    }
  };
  // Scroll does not bubble. A board, tile body or page can move the entire surface under the fixed dialog.
  const onDocScrollCapture = ({ target }) => {
    if (target === $("stage") || target === $("aStage")) drawPickrOverlays();
    else if (pickrEdit && target.contains(pickrEdit.entry.stage)) positionPickrPop();
  };
  const handlers = [
    ...(globalThis.__WALKR_APP_ONLY__ || managedChrome ? [] : [
      [$("toggleList"), "click", () => actions.toggleList()],
      [$("newer"), "click", () => actions.step(-1)],
      [$("older"), "click", () => actions.step(1)],
      [$("typeFilter"), "change", () => actions.setFilter($("typeFilter").value)],
      [$("search"), "input", () => actions.setQuery($("search").value)],
      [$("listActive"), "click", () => actions.setArchiveView(false)],
      [$("listArchived"), "click", () => actions.setArchiveView(true)],
      [$("more"), "click", () => actions.loadMore()],
      [$("renderer"), "change", () => actions.setRenderer($("renderer").value)],
      [$("viewMode"), "change", () => actions.setViewMode($("viewMode").value)],
      [$("showAll"), "click", () => actions.showAll()],
      ...($("pickrToggle") ? [[$("pickrToggle"), "click", () => actions.togglePickr()]] : []),
      ...($("theme") ? [[$("theme"), "change", () => actions.onThemeChange()]] : []),
      [$("resolve"), "click", () => actions.retryPending()],
    ]),
    ...($("pickrPopSave") ? [[$("pickrPopSave"), "click", savePickrPop]] : []),
    ...($("pickrPopCancel") ? [[$("pickrPopCancel"), "click", closePickrPop]] : []),
    ...($("pickrPopDel") ? [[$("pickrPopDel"), "click", () => {
      if (pickrEdit) removePickrMark(pickrEdit.entry, pickrEdit.path);
      closePickrPop();
    }]] : []),
    ...($("pickrPopText") ? [[$("pickrPopText"), "input", updatePickrPopSave]] : []),
    [doc, "keydown", onDocKeyDown],
    [win, "resize", drawPickrOverlays],
    [win, "hashchange", () => { switchRenderer(forced() ?? (stored("renderer") === "a2ui" ? "a2ui" : "current")); select(hashId()); }],
  ];
  for (const [node, type, fn] of handlers) node.addEventListener(type, fn);
  doc.addEventListener("click", onDocClickCapture, true);
  doc.addEventListener("scroll", onDocScrollCapture, true);
  const tick = async () => { await load(); if (!closed) timer = win.setTimeout(tick, refreshMs); };
  const ready = tick();
  return { ready, load, actions, close() {
    closed = true; win.clearTimeout(timer);
    for (const [node, type, fn] of handlers) node.removeEventListener(type, fn);
    doc.removeEventListener("click", onDocClickCapture, true);
    doc.removeEventListener("scroll", onDocScrollCapture, true);
    clearPickrFrames();
    for (const zoom of zooms.splice(0)) zoom.close();
    preview?.close(); decision?.close(); feedbackUi?.close();
  } };
}

if (!globalThis.__WALKR_APP_ONLY__ && typeof window !== "undefined" && window.document?.body?.dataset.compare !== undefined) bootCompare(window);
