import { existsSync } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { randomBytes, timingSafeEqual } from "node:crypto";
import { gzipSync } from "node:zlib";
import { StoreError, hash } from "./store-files.js";
import { CompareStore, SCHEMA, VERSION, sessionName } from "./compare-store.js";
import { POSIX_ONLY_CODE, posixOnlyRefusal } from "./posix-only.js";
import { withFoot } from "./brand.js";
import { createCompareSocketHub, rejectUpgrade } from "./compare-socket.js";
import { sendStaticFile } from "./static-file.js";
import { APP_ROUTE, IMMUTABLE_ROUTE, PAGE_MARKER, preferredEncoding } from "./app-files.js";
import { PAGE_ROWS, rowCountText, sessionRowsHtml, waitsForOwner } from "./compare.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const PREFIX = "/_walkr/compare/";
const SCRIPT = "text/javascript; charset=utf-8";
const STATIC = {
  "/_walkr/compare/compare-a2ui.js": ["compare-a2ui.js", SCRIPT],
  "/_walkr/compare/app.js": ["compare.js", SCRIPT],
  "/_walkr/compare/a2ui.js": ["a2ui.js", SCRIPT],
  "/_walkr/compare/a2ui.css": ["a2ui.css", "text/css; charset=utf-8"],
  "/_walkr/compare/feedback.js": ["feedback.js", SCRIPT],
  "/_walkr/compare/feedback.css": ["feedback.css", "text/css; charset=utf-8"],
  "/_walkr/compare/frame-zoom.js": ["frame-zoom.js", SCRIPT],
  "/_walkr/compare/pickr.js": ["pickr.js", SCRIPT],
  "/_walkr/compare/compare.css": ["compare.css", "text/css; charset=utf-8"],
};
// The page frames only option documents of this server. No other origin can frame the page.
const SHELL_CSP = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
// An HTML option is untrusted. The sandbox gives it the origin of the page so Pickr can read its parts, and still no scripts; the policy allows no network at all.
// Inline styles, inline SVG and data: images render, so a diagram needs no file beside the option.
const OPTION_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'; sandbox allow-same-origin";
// Pickr never reads the preview of a next round, so its answer keeps the opaque origin of a plain sandbox.
const PREVIEW_CSP = OPTION_CSP.replace(/ allow-same-origin$/, "");
// Only the page of this server frames an option. The policy also names the origin of the request: an engine that
// compares 'self' with the sandboxed origin of the option (Servo 0.8) blocks every frame without it.
// The server refuses an unknown Host before this handler; the pattern keeps any other text out of the header.
// An IPv6 literal is not a valid CSP source, so such a Host gets 'self' alone.
const HOST = /^[a-z0-9.-]+:\d{1,5}$/i;
// A request of the public host names the public origin (https) instead.
const optionPolicy = (csp, host, publicOrigin) => `${csp}; frame-ancestors 'self'${publicOrigin ? ` ${publicOrigin}` : HOST.test(host ?? "") ? ` http://${host}` : ""}`;
const HEADERS = { "cache-control": "no-store", "x-content-type-options": "nosniff", "referrer-policy": "no-referrer" };
const STATUS = {
  INVALID_REQUEST: 400, INVALID_ID: 400, UNSAFE_PATH: 400, NOT_FOUND: 404, METHOD_NOT_ALLOWED: 405,
  ACTION_CONFLICT: 409, INVALID_TRANSITION: 409, OUTCOME_EXISTS: 409, FILE_CHANGED: 409,
  UNAUTHORIZED: 401, FORBIDDEN: 403, HOSTED_UNSUPPORTED: 403, [POSIX_ONLY_CODE]: 501,
  WRITE_FAILED: 503, COMMIT_UNCERTAIN: 503, RECOVERY_REQUIRED: 503,
};
const fail = (code, message) => { throw new StoreError(code, message); };
const secret = () => randomBytes(32).toString("hex");
// The sections of the local web app, for a page that a local front passes (servr, the local server of the kit) or that
// comes on the public origin of the whole servr (the key publicOrigin): the same links as in the band of each section there. On the own port of the
// Walkr server these paths do not exist, so the page has the links only through a front. The last link ends the login
// session of servr.
const PHONE_ROUTES_PATH = path.resolve(here, "../../servr/server/phone_routes.py");
export const hasChatSection = () => existsSync(PHONE_ROUTES_PATH);
export function sectionsMarkup(hasChat = hasChatSection()) {
  return '<nav class="app-nav" aria-label="Sections">' +
    '<span class="nav-group" role="group" aria-label="Live"><span class="nav-label" aria-hidden="true">Live</span>' +
    `<a href="/artifactr">Artifactr</a><a href="/walkr" aria-current="page">Walkr</a>${hasChat ? '<a href="/chat">Commandr</a>' : ""}</span>` +
    '<span class="nav-group" role="group" aria-label="Preview"><span class="nav-label" aria-hidden="true">Preview</span>' +
    '<a href="/configuratr">Configuratr</a><a href="/travelr">Travelr</a><a href="/memory/">Memory</a></span>' +
    '<a class="logout" href="/logout">Log out</a></nav>';
}
const SECTIONS = sectionsMarkup();
const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
// The count badges on the Artifactr and Walkr links of the section links: a script of servr (its file
// web/band-counts.js), so only a page with the section links loads it. It goes before </body>: the app page keeps the
// links in a <template>, where a script does not run, and the script finds the links that the app draws.
const BAND_SCRIPT = '<script type="module" src="/static/band-counts.js"></script>';
/** The logo, the start guidance and the section links in their markers of a page template. */
const fillMarkers = (html, guide, sections) => {
  const filled = withFoot(html).replace("<!--walkr-guides-->", guide).replace("<!--walkr-sections-->", sections ? SECTIONS : "");
  return sections ? filled.replace("</body>", () => `${BAND_SCRIPT}</body>`) : filled;
};
/** A page template with the values of this server run: the classic compare.html, or the fallback page of the app. */
const fillPage = (html, values, guide, sections) => fillMarkers(html.replace(/__TOKEN__|__FRAMES__|__FEEDBACK_FRAMES__/g, (name) => escapeHtml(values[name])), guide, sections);
// The empty session list of compare.html, and each script element of it.
const SESSION_LIST = '<ol id="sessions"></ol>';
const ROW_COUNT = '<p id="rowCount" role="status"></p>';
const MORE = '<button type="button" id="more" class="btn-ghost" hidden>';
// As in the HTML tokenizer, an end tag is </script and then ">", or a space, TAB, LF, FF, CR or "/" and any text up to ">".
const SCRIPT_ELEMENT = /<script\b[^>]*>[\s\S]*?<\/script(?:[\t\n\f\r /][^>]*)?>/gi;

// Removing a script from the template can join two fragments into another script element.
export function withoutScripts(text) {
  let previous;
  do {
    previous = text;
    text = text.replace(SCRIPT_ELEMENT, "");
  } while (text !== previous);
  return text;
}

/**
 * The first view of the app page: the body of compare.html, with no script element, each marker filled and the first
 * PAGE_ROWS rows of the session list. The Svelte components of the app take over these nodes, so the largest paint
 * of the page needs only the page and its stylesheets, not the JS. Empty, so that the app draws the page, when there
 * is no row or when compare.html has no empty session list.
 */
function firstView(html, list, guide, sections, readOnly) {
  const body = /<body\b[^>]*>([\s\S]*)<\/body>/i.exec(html)?.[1] ?? "";
  if (!list.length || body.split(SESSION_LIST).length !== 2) return "";
  return fillMarkers(withoutScripts(body), guide, sections)
    .replace(SESSION_LIST, () => `<ol id="sessions">${sessionRowsHtml(list.slice(0, PAGE_ROWS), null, { readOnly })}</ol>`)
    .replace(ROW_COUNT, () => ROW_COUNT.replace("></p>", `>${rowCountText(Math.min(list.length, PAGE_ROWS), list.length)}</p>`))
    .replace(MORE, () => list.length > PAGE_ROWS ? MORE.replace(" hidden", "") : MORE);
}

// Max wait (ms) for the session-list read before sending the app page with nothing drawn.
const FIRST_VIEW_LIMIT_MS = 150;

/**
 * Wait for `promise` at most `limitMs` milliseconds; return null on timeout or rejection.
 * Attaches a rejection handler so a late failure never becomes an unhandled rejection,
 * and clears the timer when `promise` settles first.
 */
function withinLimit(promise, limitMs) {
  let timer;
  const settled = Promise.resolve(promise).catch(() => null);
  const timeout = new Promise((resolve) => {
    timer = setTimeout(() => resolve(null), limitMs);
  });
  return Promise.race([settled, timeout]).finally(() => clearTimeout(timer));
}

/**
 * The fallback page of the app build, filled like the classic page. Its policy adds the CSP hash of each inline script
 * of the build to script-src. The page keeps no-store; it is small and its values change at each server run, so it
 * goes as identity or as gzip made now, never as the stored compressed copy of the build.
 */
function sendAppPage(req, res, build, body) {
  const policy = SHELL_CSP.replace("script-src 'self'", `script-src 'self' ${build.hashes.join(" ")}`.trimEnd());
  const headers = { ...HEADERS, "content-type": "text/html; charset=utf-8", "content-security-policy": policy, vary: "Accept-Encoding" };
  const bytes = Buffer.from(body, "utf8");
  if (preferredEncoding(req.headers["accept-encoding"], ["gzip"]) === "gzip") {
    res.writeHead(200, { ...headers, "content-encoding": "gzip" });
    res.end(gzipSync(bytes));
    return;
  }
  res.writeHead(200, headers);
  res.end(bytes);
}

/**
 * One file of the app build. A content-hashed name under _app/immutable/ is cached for a year; each other file is
 * checked again (no-cache). The stored .br or .gz copy goes when the request accepts it.
 */
async function sendAppFile(req, res, raw, entry) {
  const headers = {
    "content-type": entry.type, "x-content-type-options": "nosniff", "referrer-policy": "no-referrer",
    "cache-control": raw.startsWith(IMMUTABLE_ROUTE) ? "public, max-age=31536000, immutable" : "no-cache",
  };
  const available = [...(entry.br ? ["br"] : []), ...(entry.gz ? ["gzip"] : [])];
  if (available.length) headers.vary = "Accept-Encoding";
  const chosen = preferredEncoding(req.headers["accept-encoding"], available);
  if (chosen) headers["content-encoding"] = chosen;
  let body;
  try { body = await fs.readFile(chosen === "br" ? entry.br : chosen === "gzip" ? entry.gz : entry.path); }
  catch { fail("NOT_FOUND", "Unknown Compare route."); }
  res.writeHead(200, headers);
  res.end(body);
}

/** How to start a Compare session, as static HTML: the page shows it while no session exists. */
function guidance(mirror) {
  return `<p>Launch name: <code>walkr-compare</code>. An agent starts a session with <code>walkr-compare create</code> and 2 to 4 prepared options.</p>
      <p>${mirror ? "This read-only page shows the result. Pick and submit on the Walkr page of the computer that made the session." : "<code>walkr-compare open</code> prints the private URL of this page. You pick one option, comment and submit here."}</p>`;
}

function matches(provided, expected) {
  const a = Buffer.from(String(provided || ""));
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

function send(res, status, body, type = "application/json; charset=utf-8", headers = {}) {
  res.writeHead(status, { ...HEADERS, "content-type": type, ...headers });
  res.end(type.startsWith("application/json") ? JSON.stringify(body) : body);
}

async function readBody(req) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > 8 * 1024 * 1024) fail("INVALID_REQUEST", "The JSON request exceeds 8 MiB.");
    chunks.push(chunk);
  }
  try { return JSON.parse(Buffer.concat(chunks).toString("utf8")); }
  catch { fail("INVALID_REQUEST", "Supply a JSON request body."); }
}

// Canonical compare: lower-case host name, numeric port (80 when absent). `null` and other schemes never match.
function sameOrigin(origin, host) {
  try {
    const sent = new URL(String(origin));
    return sent.protocol === "http:" && sent.href === `${sent.origin}/` && sent.origin === new URL(`http://${host}`).origin;
  } catch { return false; }
}

/**
 * Local-only Compare routes under /_walkr/compare/.
 * The agent credential creates sessions, reads them, confirms that it received a submitted result and records its
 * outcome. It cannot submit, mark a session as seen, archive, restore or delete: only the credential of the private
 * page can. The page credential cannot send the receipt or the outcome. The page is one view of every session of the root, with one
 * capability URL for each server run. The agent relays that URL to the owner and can therefore reach the page
 * credential, so this split guards against mistakes, not against a hostile or steered agent.
 */
/**
 * The page lists the sessions that wait for the owner first. `mirror` marks the read-only mirror: the start
 * guidance then says that this page cannot take a pick.
 * `app`: the reader of the app build (src/app-files.js, createAppReader) when the switch of the app page is on, or
 * null. With a valid build the page route sends the fallback page of the app, and /_walkr/compare/_app/ serves its
 * files; with none, or with a build that cannot be read, the page is the classic one at that request.
 */
export function createCompareHandler({ token, root, hosted, platform = process.platform, mirror = false, onSocketActivity = null, socketPoll = null, page: sharedPage = null, extraHistoryRows = null, app = null, firstViewLimitMs = FIRST_VIEW_LIMIT_MS }) {
  let store;
  const opened = () => store ??= new CompareStore({ root, platform });
  const classicHtmlPath = path.join(here, "compare.html");
  let classicHtml = null;
  const readClassicHtml = async () => {
    let handle;
    let entry;
    try {
      handle = await fs.open(classicHtmlPath, "r");
      const info = await handle.stat({ bigint: true });
      const key = `${info.dev}:${info.ino}:${info.size}:${info.mtimeNs}:${info.ctimeNs}`;
      if (classicHtml?.key === key) return classicHtml.promise;
      entry = { key, promise: handle.readFile("utf8") };
      classicHtml = entry;
      return await entry.promise;
    } catch (error) {
      if (!entry || classicHtml === entry) classicHtml = null;
      throw error;
    } finally {
      await handle?.close();
    }
  };
  // One shared submit function for the private page HTTP route and the local A2UI WebSocket route.
  const submitSession = (sessionId, body) => opened().submit(sessionName(sessionId), body);
  const sockets = createCompareSocketHub({ getStore: opened, submitSession, onActivity: onSocketActivity, errorHeaders: HEADERS, poll: socketPoll });
  const guide = `<template data-guide="compare">${guidance(mirror)}</template>`;
  const page = sharedPage ?? { shell: secret(), token: secret() };
  const SESSION_TIME = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z/;
  const sessionTime = (id) => { const m = SESSION_TIME.exec(id ?? ""); return m ? `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}.000Z` : ""; };
  async function rows(archived = false) {
    let list;
    try {
      const found = await store.history({ archived });
      list = found.map((entry) => entry.error
        ? { ref: entry.sessionId, type: "compare", title: entry.sessionId, time: null, state: `Not readable: ${entry.error}`, error: entry.error }
        : { ...entry, ref: entry.sessionId, type: "compare", time: entry.createdAt });
    } catch (error) {
      list = [{ ref: "unreadable", type: "compare", title: "The Compare root is not readable", time: null, state: `Not readable: ${error.code || "UNREADABLE"}`, error: error.code || "UNREADABLE" }];
    }
    if (extraHistoryRows) list = [...list, ...(await extraHistoryRows(archived))];
    return list.sort((a, b) => Number(waitsForOwner(b)) - Number(waitsForOwner(a))
      || String(b.time ?? sessionTime(b.ref)).localeCompare(String(a.time ?? sessionTime(a.ref))));
  }
  const pagePath = (sessionId) => `${PREFIX}g/${page.shell}${sessionId ? `#${sessionId}` : ""}`;

  // `viaFront`: only the any-port loopback Host of a local front admitted the request (src/server.js).
  // `publicOrigin`: the request has the host of the public origin (publicOrigin). The agent token is then never
  // valid, so the agent routes refuse it, and a page write needs an Origin header equal to that origin.
  // `sections`: the page shows the band of servr (src/server.js).
  async function handle(req, res, { viaFront = false, publicOrigin = null, sections = viaFront } = {}) {
    const raw = req.url.split("?")[0];
    if (!raw.startsWith(PREFIX)) return false;
    try {
      if (hosted) fail("HOSTED_UNSUPPORTED", "Compare is local-only. Hosted Compare is not available.");
      const refusal = posixOnlyRefusal(platform);
      if (refusal) fail(POSIX_ONLY_CODE, refusal);
      if (req.url.includes("?") || raw.includes("#")) fail("INVALID_REQUEST", "Compare routes do not accept query parameters or fragments.");
      opened();
      const method = (expected) => { if (req.method !== expected) fail("METHOD_NOT_ALLOWED", `Use ${expected} for this operation.`); };
      if (STATIC[raw]) {
        method("GET");
        await sendStaticFile(req, res, path.join(here, STATIC[raw][0]), STATIC[raw][1]);
        return true;
      }
      // A file of the app build: only a name of its file map, so a `..` or an encoded segment finds nothing.
      const appFile = app && raw.startsWith(APP_ROUTE) ? app.file(raw) : null;
      if (appFile) {
        method("GET");
        await sendAppFile(req, res, raw, appFile);
        return true;
      }
      if (raw.startsWith(`${PREFIX}g/`)) {
        if (!matches(raw.slice(`${PREFIX}g/`.length), page.shell)) fail("NOT_FOUND", "This private Compare URL is unavailable. Use walkr-compare open for a new one.");
        method("GET");
        const values = { __TOKEN__: page.token, __FRAMES__: `${PREFIX}o/${page.shell}`, __FEEDBACK_FRAMES__: `/_walkr/feedback/o/${page.shell}` };
        const build = app?.current();
        const classic = await readClassicHtml();
        if (build) {
          // The app draws the page if the first read fails or exceeds the limit.
          let drawn = "";
          try {
            const list = await withinLimit(rows(), firstViewLimitMs);
            if (list) drawn = firstView(classic, list, guide, sections, mirror);
          } catch {}
          sendAppPage(req, res, build, fillPage(build.page, values, guide, sections).replace(PAGE_MARKER, () => drawn));
          return true;
        }
        send(res, 200, fillPage(classic, values, guide, sections), "text/html; charset=utf-8", { "content-security-policy": SHELL_CSP });
        return true;
      }
      // o/<capability>/<session>/<optionId>: an HTML option. o/<capability>/<session>/next/<roundId>: the HTML preview of
      // a next round, which only an inert frame shows.
      const frame = raw.match(/^\/_walkr\/compare\/o\/([a-f0-9]+)\/([^/]+)\/(?:(next)\/)?([^/]+)$/);
      if (frame) {
        if (!matches(frame[1], page.shell)) fail("NOT_FOUND", "This private Compare URL is unavailable.");
        method("GET");
        const view = await store.read(sessionName(frame[2]));
        const served = frame[3]
          ? view.nextRounds?.find((item) => item.roundId === frame[4])?.preview
          : view.options.find((item) => item.optionId === frame[4]);
        if (!served || served.format !== "html") fail("NOT_FOUND", frame[3] ? "This session has no HTML preview of that next round." : "This session has no HTML option of that name.");
        send(res, 200, served.content, "text/html; charset=utf-8", { "content-security-policy": optionPolicy(frame[3] ? PREVIEW_CSP : OPTION_CSP, req.headers.host, publicOrigin) });
        return true;
      }
      if (!raw.startsWith(`${PREFIX}api/`)) fail("NOT_FOUND", "Unknown Compare route.");
      const provided = req.headers["x-human-review-token"];
      const agent = !publicOrigin && matches(provided, token);
      const browser = matches(provided, page.token);
      if (!agent && !browser) fail("UNAUTHORIZED", "A valid x-human-review-token header is required.");
      const route = raw.slice(`${PREFIX}api/`.length);
      const agentOnly = () => { if (!agent) fail("FORBIDDEN", "This operation requires the local agent credential."); };

      if (route === "capabilities") {
        agentOnly(); method("GET");
        send(res, 200, { compare: 1, rootId: hash(store.root), schema: SCHEMA, version: VERSION });
        return true;
      }
      if (route === "page") {
        agentOnly(); method("GET");
        send(res, 200, { path: pagePath() });
        return true;
      }
      // Compare and Feedback rows, waiting for the owner first, newest first in each group.
      // A record that cannot be read gives one row with an error.
      // `archive`: the same rows for the archived sessions. `readOnly`: the page of the mirror shows no row action.
      if (route === "history" || route === "archive") {
        method("GET");
        send(res, 200, { rows: await rows(route === "archive"), ...(mirror ? { readOnly: true } : {}) });
        return true;
      }
      if (route === "sessions") {
        if (req.method === "GET") { send(res, 200, { sessions: await store.list() }); return true; }
        agentOnly(); method("POST");
        const answer = await store.create(await readBody(req));
        sockets.notify(answer.view.sessionId, answer);
        send(res, 200, { ...answer, path: pagePath(answer.view.sessionId) });
        return true;
      }
      const match = route.match(/^sessions\/([^/]+)(?:\/(seen|submit|outcome|received|archive|restore|delete))?$/);
      if (!match) fail("NOT_FOUND", "Unknown Compare API route.");
      const sessionId = sessionName(match[1]);
      const operation = match[2] || "view";
      if (operation === "view") {
        method("GET");
        send(res, 200, { view: await store.read(sessionId), ...(agent ? { path: pagePath(sessionId) } : {}) });
        return true;
      }
      // The receipt and the outcome are writes of the agent. The other writes come from the page.
      const agentWrite = operation === "outcome" || operation === "received";
      if (agentWrite) agentOnly();
      else if (!browser) fail("FORBIDDEN", "The pick, the seen mark, archive, restore and delete come only from the private Compare page of the user.");
      // Through a local front, a page write with an Origin must name the HTTP origin of the Host. No Origin passes.
      if (viaFront && !agentWrite && req.headers.origin !== undefined && !sameOrigin(req.headers.origin, req.headers.host)) {
        fail("FORBIDDEN", "This request comes from a page of another origin.");
      }
      // Through the public origin, a page write needs one Origin header with exactly that origin.
      if (publicOrigin && !agentWrite && String(req.headers.origin ?? "").toLowerCase() !== publicOrigin) {
        fail("FORBIDDEN", "A page write of the public origin needs its Origin header.");
      }
      method("POST");
      const body = await readBody(req);
      if (operation !== "submit" && operation !== "outcome" && (!body || typeof body !== "object" || Array.isArray(body) || Object.keys(body).length)) {
        fail("INVALID_REQUEST", `${operation[0].toUpperCase()}${operation.slice(1)} expects an empty JSON object.`);
      }
      if (operation === "submit") {
        const answer = await submitSession(sessionId, body);
        sockets.notify(sessionId, answer);
        send(res, 200, answer);
      } else {
        const call = { seen: "markSeen", outcome: "recordOutcome", received: "markReceived", archive: "archive", restore: "restore", delete: "remove" }[operation];
        const answer = await store[call](sessionId, body);
        // An archived or deleted session leaves the open A2UI sockets, and a restored one comes back.
        if (operation === "archive" || operation === "restore" || operation === "delete") sockets.notify(sessionId, answer);
        send(res, 200, answer);
      }
    } catch (error) {
      const known = error instanceof StoreError;
      const code = known ? error.code : "INTERNAL_ERROR";
      const message = known ? error.message : "Compare could not complete this request. Retry the unchanged request after checking the private server.";
      send(res, STATUS[code] || 500, { error: { code, message } });
    }
    return true;
  }

  /**
   * Local-only A2UI WebSocket upgrade at GET /_walkr/compare/a/<capability>.
   * Uses the page capability for submit only; refuses hosted, mirror, public origin, query/fragment and any Origin.
   */
  handle.upgrade = function upgrade(req, socket, head, { publicOrigin = null } = {}) {
    const url = String(req.url || "");
    const raw = url.split("?")[0];
    if (!raw.startsWith(`${PREFIX}a/`)) return false;
    const deny = (code, message) => {
      rejectUpgrade(socket, STATUS[code] || 500, { error: { code, message } }, { headers: HEADERS });
      return true;
    };
    if (hosted) return deny("HOSTED_UNSUPPORTED", "Compare is local-only. Hosted Compare is not available.");
    if (mirror) return deny("FORBIDDEN", "The A2UI socket is not available on a read-only mirror.");
    if (publicOrigin) return deny("FORBIDDEN", "The A2UI socket is local-only.");
    const refusal = posixOnlyRefusal(platform);
    if (refusal) return deny(POSIX_ONLY_CODE, refusal);
    if (url.includes("?") || raw.includes("#")) return deny("INVALID_REQUEST", "Compare routes do not accept query parameters or fragments.");
    if (req.headers.origin !== undefined) return deny("FORBIDDEN", "The A2UI socket refuses Origin headers.");
    if (req.method !== "GET") return deny("METHOD_NOT_ALLOWED", "Use GET for this operation.");
    if (!matches(raw.slice(`${PREFIX}a/`.length), page.shell)) {
      return deny("NOT_FOUND", "This private Compare URL is unavailable. Use walkr-compare open for a new one.");
    }
    sockets.upgrade(req, socket, head);
    return true;
  };
  handle.openSockets = () => sockets.openSockets();
  handle.close = () => sockets.close();
  handle.page = page;
  handle.pagePath = pagePath;

  return handle;
}
