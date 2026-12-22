import "./no-outer-config.js"; // First: no test reads the servr config of the outer user.
import test from "./posix-only-mode.js";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import { execFile, spawn } from "node:child_process";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";
import { listen, request, useScratchDir } from "./server-fixtures.js";
import { A2UI_LIMITS, checkA2uiMessages } from "../src/a2ui.js";
import { feedbackSurfaceMessages, itemMessages, layoutMessages, mountFeedback, tileOrder, tileWidthOf } from "../src/feedback.js";
import { FeedbackStore, LIMITS, normalizeCreate, normalizeRoundContent } from "../src/feedback-store.js";
import { findByPath, partName, partPathString, partText, safeDom, spliceParts } from "../src/pickr.js";
import { hash } from "../src/store-files.js";
import { tmpRoot } from "./tmp-root.js";

const run = promisify(execFile);
const API = "/_walkr/feedback/api";
const COMPARE_API = "/_walkr/compare/api";
const CLI = fileURLToPath(new URL("../src/walkr-feedback.js", import.meta.url));
const MAIN_CLI = fileURLToPath(new URL("../src/cli.js", import.meta.url));
const HOSTILE = '<!doctype html><h1>Sketch</h1><script>window.injected=1</script>';

function sandboxTokens(csp) {
  const directives = String(csp ?? "").split(";").map((part) => part.trim()).filter(Boolean);
  const found = directives.find((part) => part === "sandbox" || part.startsWith("sandbox "));
  assert.ok(found, "CSP must include a sandbox directive");
  return found.split(/\s+/).slice(1);
}

async function setup(t) {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-feedback-"));
  const stateDir = path.join(dir, "state");
  await fs.mkdir(stateDir, { mode: 0o700 });
  const scratch = useScratchDir(t, dir, { stateDir });
  return {
    ...scratch,
    compareRoot: path.join(dir, "walkr", "compare"),
    feedbackRoot: path.join(dir, "walkr", "feedback"),
  };
}

async function serve(t, f, extra = {}) {
  const s = await listen(t, f, {
    HUMAN_REVIEW_COMPARE_ROOT: f.compareRoot,
    HUMAN_REVIEW_FEEDBACK_ROOT: f.feedbackRoot,
    ...extra,
  });
  return {
    ...s,
    addCleanup: f.addCleanup,
    agent: (route, options) => s.api(`${API}/${route}`, options),
    compareAgent: (route, options) => s.api(`${COMPARE_API}/${route}`, options),
  };
}

function grillTreeRequest(actionId = "fb-tree-1") {
  return {
    actionId,
    workflow: "grill-me",
    title: "Session refresh and caching",
    brief: "Confirm refresh trigger and retry budget before coding.",
    layout: "tree",
    clarifications: [{ question: "Target runtime?", answer: "Local CLI worker" }],
    repo: { name: "demo-app", revision: "abc1234" },
    items: [
      {
        itemId: "root-store",
        kind: "decision",
        title: "Token storage backend",
        status: "settled",
        settledAnswer: "OS keychain + in-memory cache",
      },
      {
        itemId: "q-refresh",
        kind: "grill",
        parentId: "root-store",
        branchLabel: "Given OS keychain + memory cache",
        title: "How should token refresh trigger?",
        prompt: "Option 1 proactively refreshes inside a 5 minute skew window.",
        actions: "submit-revise",
        recommended: "opt-1",
        options: [
          {
            optionId: "opt-1",
            label: "Proactive skew window",
            summary: "Refresh when within 5m of expiry.",
            explanation: "Prevents concurrent 401 storms while staying idle-friendly with single-flight deduplication.",
            overview: { format: "html", content: HOSTILE },
          },
          {
            optionId: "opt-2",
            label: "Reactive on 401",
            summary: "Wait for an upstream 401 then replay.",
            expandable: true,
          },
          {
            optionId: "opt-3",
            label: "Background timer",
            summary: "Fixed refresh timer while process runs.",
            expandable: true,
          },
        ],
      },
      {
        itemId: "q-retry",
        kind: "decision",
        parentId: "q-refresh",
        branchLabel: "Follow-up after refresh choice",
        title: "Retry budget on transient errors",
        actions: "accept-revise",
        recommended: "r-2",
        options: [
          {
            optionId: "r-2",
            label: "2 retries with jitter",
            summary: "Fast recovery without long hangs.",
            explanation: "Caps total stall time below 3 seconds.",
            overview: { format: "text", content: "Attempt 1 -> wait 250ms -> Attempt 2" },
          },
          {
            optionId: "r-none",
            label: "Fail fast (no retry)",
            summary: "Surface errors immediately to caller.",
            expandable: true,
          },
        ],
      },
    ],
  };
}

function componentRequest(actionId = "fb-comp-1") {
  return {
    actionId,
    workflow: "component-review",
    title: "Status banner chunk",
    brief: "Review the compact warning banner spacing and wording.",
    layout: "single",
    items: [
      {
        itemId: "banner",
        kind: "component",
        title: "Compact warning banner",
        summary: "Single row warning banner with inline retry.",
        explanation: "Uses subtle warm accent and keeps height under 48px.",
        actions: "accept-revise",
        preview: { format: "html", content: "<!doctype html><div>Banner Preview</div>" },
      },
    ],
  };
}

function spliceRequest() {
  const body = componentRequest("hero-review");
  body.workflow = "splice";
  body.relay = { jobs: [{ itemId: "banner", builder: "studio" }, { itemId: "second", builder: "designer" }] };
  body.items[0].preview.content = '<!doctype html><html><body><h1 data-part="headline">Hello</h1></body></html>';
  return body;
}

test("Splice refuses unplanned or active proofs, stale marks and the premature last answer", async (t) => {
  const store = new FeedbackStore({ root: (await setup(t)).feedbackRoot });
  const body = spliceRequest();
  const { itemId, preview } = body.items[0];
  const changed = (markup) => ({ ...preview, content: preview.content.replace("Hello", () => markup) });
  const invalid = ["<script>1</script>", '<b onmouseover="run()">x</b>', "<form></form>", '<a href="other">go</a>',
    "<style>body{background:url(other)}</style>", '<title><b data-part="missing">text</b></title>',
    '<style data-part="missing"></style>', '<span\u00a0data-part="missing">hidden</span>',
    "<svg><style>rect{fill:u&#114;l(other)}</style></svg>", '<tr data-part="missing"><td>row</td></tr>', "x".repeat(1024 * 1024)];
  for (const markup of invalid) {
    await assert.rejects(store.create({ ...body, items: [{ ...body.items[0], preview: changed(markup) }] }), { code: "INVALID_REQUEST" });
  }
  await assert.rejects(store.create({ ...body, items: [{ ...body.items[0], itemId: "outside" }] }), { code: "INVALID_REQUEST" });
  const { result: { sessionId } } = await store.create(body);
  const append = (preview) => store.appendItems(sessionId, {
    actionId: "arrival", items: [{ ...body.items[0], itemId: "second", preview }],
  });
  const original = await store.read(sessionId);
  for (const markup of invalid) await assert.rejects(append(changed(markup)), { code: "INVALID_REQUEST" });
  assert.deepEqual(await store.read(sessionId), original);
  const proof = { itemId, round: 1, contentSha256: hash(preview.content) };
  const response = { ...proof, decision: "another-round", comment: "Increase contrast." };
  const answer = { sessionId, actionId: "revise", responses: [response] };
  await assert.rejects(store.respond(sessionId, answer), { code: "INVALID_TRANSITION" });
  await store.splice(sessionId, { sessionId, actionId: "stop", kind: "end" });
  await assert.rejects(append(changed("Late proof")), { code: "INVALID_TRANSITION" });
  await store.respond(sessionId, answer);
  const saved = await store.read(sessionId);
  const round = (preview) => store.addRound(sessionId, { actionId: "r2", items: [{ itemId, preview }] });
  for (const markup of invalid) await assert.rejects(round(changed(markup)), { code: "INVALID_REQUEST" });
  assert.deepEqual(await store.read(sessionId), saved);
  await round(changed("Hello again"));
  await assert.rejects(store.splice(sessionId, { actionId: "old", sessionId, kind: "pick", proof }), { code: "STALE_ROUND" });
  await assert.rejects(store.respond(sessionId, { ...answer, actionId: "stale" }), { code: "STALE_ROUND" });
});

test("Splice keeps page requests, picks and answers separate and replays only identical writes", async (t) => {
  const s = await serve(t, await setup(t));
  const body = spliceRequest();
  const first = body.items[0];
  body.items.push({ ...first, itemId: "second", preview: { ...first.preview, content: first.preview.content.replace("Hello", "Hi") } });
  const { path: page, view: { sessionId } } = await created(s, body);
  const browser = await owner(s, page);
  const route = `sessions/${sessionId}/splice`;
  const post = async (body) => browser.call(route, { method: "POST", body });
  const [reference, proof] = body.items.map(({ itemId, preview }) => ({ itemId, round: 1, contentSha256: hash(preview.content) }));
  const pickr = [{ component: "headline", path: "headline", comment: "Use the first title." }];
  const message = { sessionId, kind: "request", actionId: "message", target: "design", proof, reference, pickr };
  const pick = { sessionId, kind: "pick", actionId: "choice", proof };
  assert.equal((await s.agent(route, { method: "POST", body: pick })).status, 403);
  assert.equal((await post({ ...message, sessionId: "elsewhere" })).status, 400);
  assert.equal((await post({ ...message, target: "all" })).status, 400);
  assert.equal((await post({ ...message, reference: { ...reference, round: 2 } })).status, 409);
  assert.equal((await post({ ...pick, proof: { ...proof, contentSha256: reference.contentSha256 } })).status, 409);
  const sent = await post(message);
  assert.equal(sent.status, 200);
  assert.deepEqual((await post(message)).json.view, sent.json.view);
  assert.equal((await post({ ...message, comment: "changed" })).status, 409);
  const chosen = (await post(pick)).json.view;
  assert.deepEqual(chosen.relay.choice.proof, proof);
  assert.deepEqual(chosen.relay.requests[0].pickr, pickr);
  assert.ok(chosen.items.every((entry) => !entry.response));
  assert.equal((await post({ ...pick, actionId: "replace", proof: reference })).status, 409);
  await browser.call(`sessions/${sessionId}/archive`, { method: "POST", body: {} });
  assert.equal((await post({ ...message, actionId: "late" })).status, 409);
  assert.deepEqual((await s.agent(`sessions/${sessionId}`)).json.view, chosen);
});

test("an arrival and a delayed Splice receipt keep the current draft, marks and reference across reload", async (t) => {
  const dom = new JSDOM('<div id="work"></div>', { url: "http://localhost" });
  t.after(() => dom.window.close());
  const { window } = dom, doc = window.document;
  const host = doc.getElementById("work");
  const store = new FeedbackStore({ root: (await setup(t)).feedbackRoot });
  const body = spliceRequest();
  const { view: first } = await store.create(body);
  let sent;
  const bridge = {
    pickrAttach: () => ({}), pickrDetach() {}, pickrReadable: () => true, pickrLayout() {},
    canSend: () => true, newId: () => "send", splice: (_session, request) => { sent = request; },
  };
  const show = (view) => ui.render({ view, frames: tileFrames, locked: false });
  const control = (id) => host.querySelector(`[data-a2ui-id="${id}"]`);
  const type = (text) => {
    const field = host.querySelector("textarea");
    field.value = text;
    field.dispatchEvent(new window.Event("input"));
    return field;
  };
  let ui = mountFeedback(window, host, bridge);
  show(first);
  control("pin").click();
  const field = type("First draft");
  const mark = { path: "headline", component: "headline", text: "Hello", comment: "Keep this." };
  assert.ok(ui.setPickrMark("banner", mark, 1).ok);
  field.focus();
  field.setSelectionRange(2, 5);
  const { view: next } = await store.appendItems(first.sessionId, {
    actionId: "arrival", items: [{ ...body.items[0], itemId: "second" }],
  });
  show(next);
  assert.equal(doc.activeElement, field);
  assert.deepEqual([field.selectionStart, field.selectionEnd, field.value], [2, 5, "First draft"]);
  control("letter-1").click();
  control("ref").click();
  type("Sent text");
  control("send").click();
  assert.equal(sent.reference.itemId, "banner");
  assert.equal(sent.proof.itemId, "second");
  type("Later edit");
  const { view: confirmed } = await store.splice(first.sessionId, sent);
  show(confirmed);
  ui.close();
  ui = mountFeedback(window, host, bridge);
  show(confirmed);
  assert.equal(host.querySelector("textarea").value, "Later edit");
  control("letter-0").click();
  assert.equal(host.querySelector("textarea").value, "First draft");
  assert.deepEqual(ui.getPickrMarks("banner"), [mark]);
  ui.close();
});

test("two deep Splice parts with the same cut tree path both keep their comments after a reload", async (t) => {
  // Ten containers with long class names push both tree paths past the Pickr path limit at the same character.
  const content = `<!doctype html><html><body>${`<div class="${"a".repeat(196)}">`.repeat(10)}`
    + `<p data-part="headline">Hello</p><p data-part="intro">Welcome</p>${"</div>".repeat(10)}</body></html>`;
  const proof = new JSDOM(content), page = new JSDOM('<div id="work"></div>', { url: "http://localhost" });
  t.after(() => { proof.window.close(); page.window.close(); });
  const frame = proof.window.document, dom = safeDom(proof.window);
  spliceParts(frame);
  const marks = ["headline", "intro"].map((name) => {
    const el = frame.querySelector(`[data-part="${name}"]`);
    return { path: partPathString(el, frame, dom), component: partName(el, dom), text: partText(el, dom), comment: `Change ${name}.` };
  });
  const store = new FeedbackStore({ root: (await setup(t)).feedbackRoot });
  const body = spliceRequest();
  body.items[0].preview.content = content;
  const { view } = await store.create(body);
  const host = page.window.document.getElementById("work");
  const bridge = { pickrAttach: () => ({}), pickrDetach() {}, pickrReadable: () => true, pickrLayout() {}, canSend: () => true, newId: () => "send", splice() {} };
  let ui = mountFeedback(page.window, host, bridge);
  ui.render({ view, frames: tileFrames, locked: false });
  for (const mark of marks) assert.ok(ui.setPickrMark("banner", mark, 1).ok);
  ui.close();
  ui = mountFeedback(page.window, host, bridge);
  ui.render({ view, frames: tileFrames, locked: false });
  const saved = ui.getPickrMarks("banner");
  ui.close();
  assert.deepEqual(saved.map((mark) => mark.comment).sort(), ["Change headline.", "Change intro."]);
  for (const mark of saved) assert.equal(findByPath(frame, mark.path, dom)?.getAttribute("data-part"), mark.component);
  const request = { sessionId: view.sessionId, kind: "request", actionId: "both", target: "design", pickr: saved,
    proof: { itemId: "banner", round: 1, contentSha256: hash(content) } };
  const { view: sent } = await store.splice(view.sessionId, request);
  assert.deepEqual(sent.relay.requests[0].pickr.map((mark) => mark.comment).sort(), ["Change headline.", "Change intro."]);
});

async function created(s, body = grillTreeRequest()) {
  const answer = await s.agent("sessions", { method: "POST", body });
  assert.equal(answer.status, 200, answer.text);
  return answer.json;
}

async function owner(s, pagePath) {
  const page = await request(s.port, pagePath.split("#")[0]);
  assert.equal(page.status, 200);
  const token = page.text.match(/data-token="([a-f0-9]{64})"/)[1];
  const frames = page.text.match(/data-feedback-frames="([^"]+)"/)[1];
  return {
    page,
    token,
    frames,
    call: (route, options = {}) => request(s.port, `${API}/${route}`, { token, ...options }),
  };
}

async function bootPage(t, s, pagePath, { seedStorage = null, intercept = null, prepare = null } = {}) {
  const browser = await owner(s, pagePath);
  const dom = new JSDOM(browser.page.text, { url: `http://127.0.0.1:${s.port}${pagePath}` });
  prepare?.(dom.window);
  if (seedStorage) {
    for (const [k, v] of Object.entries(seedStorage)) dom.window.localStorage.setItem(k, v);
  }
  const inflight = new Set();
  const fetchImpl = async (route, options = {}) => {
    const p = request(s.port, route, { method: options.method, headers: options.headers, rawBody: options.body });
    inflight.add(p);
    try {
      const answer = await p;
      const reply = { ok: answer.status === 200, status: answer.status, json: async () => JSON.parse(answer.text) };
      return intercept ? (await intercept(route, options, reply)) ?? reply : reply;
    } finally {
      inflight.delete(p);
    }
  };
  const { bootCompare } = await import("../src/compare.js");
  const app = bootCompare(dom.window, { fetch: fetchImpl, refreshMs: 60000 });
  const closePage = async () => {
    app.close();
    await Promise.allSettled([...inflight]);
    dom.window.close();
  };
  if (typeof s.addCleanup === "function") s.addCleanup(closePage);
  else t.after(closePage);
  await app.ready;
  await Promise.allSettled([...inflight]);
  const doc = dom.window.document;
  const clickAndSettle = async (node) => {
    node.click();
    await new Promise((resolve, reject) => {
      const deadline = setTimeout(() => reject(new Error("Feedback action did not settle")), 5000);
      const tick = () => {
        if (!inflight.size && !doc.getElementById("resolve").disabled) {
          clearTimeout(deadline);
          resolve();
          return;
        }
        setTimeout(tick, 15);
      };
      setTimeout(tick, 15);
    });
    await app.load();
    await Promise.allSettled([...inflight]);
  };
  return { dom, doc, app, browser, clickAndSettle };
}

// Only the active tile starts unfolded. A click on the title of another tile unfolds it, as the owner does.
function unfold(doc, itemId) {
  const title = doc.querySelector(`[data-item="${itemId}"] button[data-a2ui-id="title"]`);
  if (title.getAttribute("aria-expanded") !== "true") title.click();
  return doc.querySelector(`[data-item="${itemId}"]`);
}

test("FeedbackStore validates tree cycles, item shapes, presets, and idempotency", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });

  // Cycle in decision tree is rejected.
  const cyclic = grillTreeRequest("bad-cycle");
  cyclic.items[0].parentId = "q-retry";
  await assert.rejects(() => store.create(cyclic), (err) => err.code === "INVALID_REQUEST");

  // Unknown parentId is rejected.
  const orphan = grillTreeRequest("bad-orphan");
  orphan.items[1].parentId = "does-not-exist";
  await assert.rejects(() => store.create(orphan), (err) => err.code === "INVALID_REQUEST");

  // All-settled items is rejected.
  const allSettled = {
    actionId: "bad-settled",
    workflow: "decision-tree",
    title: "Nothing open",
    brief: "Invalid",
    items: [{ itemId: "s1", kind: "decision", title: "Done", status: "settled", settledAnswer: "Yes" }],
  };
  await assert.rejects(() => store.create(allSettled), (err) => err.code === "INVALID_REQUEST");

  // Component with options is rejected; component without preview is rejected.
  const badComp = componentRequest("bad-comp");
  badComp.items[0].options = [{ optionId: "a", label: "A" }, { optionId: "b", label: "B" }];
  await assert.rejects(() => store.create(badComp), (err) => err.code === "INVALID_REQUEST");

  // Duplicate option content is rejected.
  const dupOpt = grillTreeRequest("bad-dup");
  dupOpt.items[2].options = [
    { optionId: "o1", label: "Same", summary: "Identical" },
    { optionId: "o2", label: "Same", summary: "Identical" },
  ];
  await assert.rejects(() => store.create(dupOpt), (err) => err.code === "INVALID_REQUEST");

  // Valid create is idempotent on identical replay, and rejects conflicting payload on same actionId.
  const first = await store.create(componentRequest("comp-idemp"));
  const replay = await store.create(componentRequest("comp-idemp"));
  assert.equal(replay.result.sessionId, first.result.sessionId);
  assert.equal(replay.result.replay, true);
  const mutated = componentRequest("comp-idemp");
  mutated.title = "Different title";
  await assert.rejects(() => store.create(mutated), (err) => err.code === "ACTION_CONFLICT");

  // Component another-round requires a comment; accept works without comment; disallowed decision fails.
  const sid = first.result.sessionId;
  await assert.rejects(
    () => store.respond(sid, { actionId: "r-bad-1", responses: [{ itemId: "banner", decision: "another-round" }] }),
    (err) => err.code === "INVALID_REQUEST",
  );
  await assert.rejects(
    () => store.respond(sid, { actionId: "r-bad-2", responses: [{ itemId: "banner", decision: "submit" }] }),
    (err) => err.code === "INVALID_REQUEST",
  );
  const accepted = await store.respond(sid, { actionId: "r-ok", responses: [{ itemId: "banner", decision: "accept" }] });
  assert.equal(accepted.view.status, "submitted");
  assert.equal(accepted.result.outcome, "submitted");
  const repeat = await store.respond(sid, { actionId: "r-second", responses: [{ itemId: "banner", decision: "accept" }] });
  assert.equal(repeat.result.outcome, "already-submitted");
});

test("FeedbackStore refuses invalid appends without changing the session or recreating a deleted one", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const request = componentRequest();
  const { result: { sessionId } } = await store.create(request);
  const item = { ...request.items[0], itemId: "second" };
  const clean = '<p data-label="Back online=now">Status</p>';
  const { view } = await store.appendItems(sessionId, {
    actionId: "clean", items: [{ ...item, itemId: "status", preview: { format: "html", content: clean } }],
  });
  assert.equal(view.items.at(-1).preview.content, clean);
  const append = (items) => store.appendItems(sessionId, { actionId: "append", items });
  for (const content of [HOSTILE, '<p title="1 > 0" onclick="run()">Test</p>', '<a href="javascript:void(0)">Test</a>', "x".repeat(LIMITS.content + 1)]) {
    await assert.rejects(append([item, { ...item, itemId: "third", preview: { format: "html", content } }]), { code: "INVALID_REQUEST" });
    assert.deepEqual(await store.read(sessionId), view);
  }
  const tooMany = Array.from({ length: LIMITS.items[1] }, (_, i) => ({ ...item, itemId: `extra-${i}` }));
  await assert.rejects(append(tooMany), { code: "INVALID_REQUEST" });
  assert.deepEqual(await store.read(sessionId), view);

  const closed = await store.respond(sessionId, {
    actionId: "answer", responses: view.items.map(({ itemId }) => ({ itemId, decision: "accept" })),
  });
  await assert.rejects(append([item]), { code: "INVALID_TRANSITION" });
  assert.deepEqual(await store.read(sessionId), closed.view);
  await store.archive(sessionId);
  await store.remove(sessionId);
  await assert.rejects(append([item]), { code: "NOT_FOUND" });
  await assert.rejects(store.read(sessionId), { code: "NOT_FOUND" });
});

test("FeedbackStore lists another-round feedback as awaiting the agent until a final outcome", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const { result: { sessionId } } = await store.create(componentRequest());
  const awaitsAgent = async () => (await store.list()).find((row) => row.sessionId === sessionId).awaitsAgent;

  await store.respond(sessionId, {
    actionId: "revise-banner",
    responses: [{ itemId: "banner", decision: "another-round", comment: "Reduce the banner padding." }],
  });
  assert.equal(await awaitsAgent(), true);

  await store.markReceived(sessionId);
  assert.equal(await awaitsAgent(), true);

  await store.recordOutcome(sessionId, { actionId: "finish-banner", summary: "Reduced the banner padding." });
  assert.equal(await awaitsAgent(), false);
});

test("Feedback server enforces sandboxed HTML frames, token boundaries, and hosted refusal", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s, grillTreeRequest("sec-tree"));
  const sid = made.result.sessionId;
  const browser = await owner(s, made.path);

  // Sandboxed HTML concept overview has strict CSP; wrong secret gets 404.
  const frame = await request(s.port, `${browser.frames}/${sid}/q-refresh/opt-1`);
  assert.equal(frame.status, 200);
  assert.equal(frame.text, HOSTILE);
  assert.match(frame.headers["content-security-policy"], /default-src 'none'/);
  assert.match(frame.headers["content-security-policy"], /\bsandbox\b/);
  assert.match(frame.headers["content-security-policy"], /frame-ancestors 'self'/);

  const badCap = await request(s.port, `/_walkr/feedback/o/${"0".repeat(64)}/${sid}/q-refresh/opt-1`);
  assert.equal(badCap.status, 404);

  // Agent token cannot call owner writes (seen, expand, respond).
  for (const [op, body] of [
    ["seen", {}],
    ["expand", { actionId: "a1", itemId: "q-refresh" }],
    ["respond", { actionId: "a2", responses: [{ itemId: "q-refresh", decision: "submit", pick: "opt-1" }] }],
  ]) {
    const res = await s.agent(`sessions/${sid}/${op}`, { method: "POST", body });
    assert.equal(res.status, 403, op);
  }

  // Browser page token cannot call agent writes or agent metadata routes.
  assert.equal((await browser.call("capabilities")).status, 403);
  assert.equal((await browser.call("page")).status, 403);
  assert.equal((await browser.call("sessions", { method: "POST", body: componentRequest("nope") })).status, 403);
  assert.equal((await browser.call(`sessions/${sid}/append`, { method: "POST", body: { actionId: "append", items: [] } })).status, 403);
  assert.equal((await browser.call(`sessions/${sid}/progress`, { method: "POST", body: { state: "running", jobs: [], received: [], read: [] } })).status, 403);
  assert.equal((await browser.call(`sessions/${sid}/patch`, { method: "POST", body: { actionId: "p1", itemId: "q-refresh", options: [] } })).status, 403);
  assert.equal((await browser.call(`sessions/${sid}/round`, { method: "POST", body: { actionId: "rd1", items: [] } })).status, 403);
  assert.equal((await browser.call(`sessions/${sid}/received`, { method: "POST", body: {} })).status, 403);
  assert.equal((await browser.call(`sessions/${sid}/outcome`, { method: "POST", body: { actionId: "o1", summary: "Done" } })).status, 403);

  // Hosted mode refuses Feedback routes.
  const hf = await setup(t);
  const hs = await serve(t, hf, { HUMAN_REVIEW_HOSTED: "1" });
  const hostedRefusal = await hs.api(`${API}/sessions`, { method: "POST", body: componentRequest("hosted") });
  assert.equal(hostedRefusal.status, 403);
  assert.equal(hostedRefusal.json.error.code, "HOSTED_UNSUPPORTED");
});

test("Decision tree UI renders settled branch, lazy-expands options 2 & 3 while preserving drafts, and supports batch submit + receipt", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s, grillTreeRequest("ui-tree-1"));
  const sid = made.result.sessionId;
  const page = await bootPage(t, s, made.path);
  const { doc } = page;

  // Feedback workspace is visible, Compare stage is hidden.
  assert.equal(doc.getElementById("feedbackWork").hidden, false);
  assert.equal(doc.getElementById("stage").hidden, true);
  assert.equal(doc.getElementById("decide").hidden, true);

  // Settled parent chip renders compactly; child grill card shows branchLabel & Option 1 overview iframe.
  const settled = doc.querySelector('[data-item="root-store"]');
  assert.ok(settled.textContent.includes("Settled"));
  assert.ok(settled.textContent.includes("OS keychain + in-memory cache"));

  const grill = doc.querySelector('[data-item="q-refresh"]');
  assert.ok(grill.querySelector('[data-a2ui-id="branch"]').textContent.includes("Given OS keychain"));
  assert.equal(grill.querySelectorAll('[data-a2ui-id^="ov-frame-"]').length, 1);

  // Owner selects Option 1 and types a draft comment before clicking Expand options 2 & 3.
  const opt1Radio = grill.querySelector('input[type="radio"][value="opt-1"]');
  opt1Radio.checked = true;
  opt1Radio.dispatchEvent(new page.dom.window.Event("change", { bubbles: true }));
  const commentBox = grill.querySelector('[data-a2ui-id="comment"] textarea');
  commentBox.value = "Keep single-flight dedupe even if we compare option 2.";
  commentBox.dispatchEvent(new page.dom.window.Event("input", { bubbles: true }));

  const expandBtn = grill.querySelector('button[data-a2ui-id="expand-all"]');
  assert.ok(expandBtn);
  assert.match(expandBtn.textContent, /Expand options 2 & 3/);

  await page.clickAndSettle(expandBtn);

  // Pending expand recorded on server; draft stays intact.
  let view = (await s.agent(`sessions/${sid}`)).json.view;
  assert.equal(view.pendingExpands.length, 1);
  assert.deepEqual(view.pendingExpands[0].optionIds, ["opt-2", "opt-3"]);

  // Runner worker patches Options 2 & 3 with rich explanations and HTML overviews.
  const patched = await s.agent(`sessions/${sid}/patch`, {
    method: "POST",
    body: {
      actionId: "patch-ui-1",
      itemId: "q-refresh",
      options: [
        {
          optionId: "opt-2",
          explanation: "Reactive 401 refresh avoids clock skew but adds replay buffering.",
          overview: { format: "html", content: "<!doctype html><div>Reactive 401 diagram</div>" },
        },
        {
          optionId: "opt-3",
          explanation: "Background timer keeps tokens warm during idle windows.",
          overview: { format: "html", content: "<!doctype html><div>Timer diagram</div>" },
        },
      ],
    },
  });
  assert.equal(patched.status, 200, patched.text);

  await page.app.load();

  // After live refresh: all 3 options now show overview frames, Expand button is gone, and owner draft survived!
  const grillAfter = doc.querySelector('[data-item="q-refresh"]');
  assert.equal(grillAfter.querySelectorAll('[data-a2ui-id^="ov-frame-"]').length, 3);
  assert.equal(grillAfter.querySelector('button[data-a2ui-id="expand-all"]'), null);
  assert.equal(grillAfter.querySelector('input[type="radio"][value="opt-1"]').checked, true);
  assert.equal(grillAfter.querySelector('[data-a2ui-id="comment"] textarea').value, "Keep single-flight dedupe even if we compare option 2.");

  // Owner also picks an option on q-retry and submits both items at once via the sticky batch dock.
  const retryRadio = unfold(doc, "q-retry").querySelector('input[type="radio"][value="r-2"]');
  retryRadio.checked = true;
  retryRadio.dispatchEvent(new page.dom.window.Event("change", { bubbles: true }));
  const batchSubmit = doc.querySelector('button[data-a2ui-id="batch-submit"]');
  assert.equal(batchSubmit.disabled, false);
  assert.ok(doc.querySelector('[data-a2ui-id="batch-count"]').textContent.trim());

  await page.clickAndSettle(batchSubmit);

  view = (await s.agent(`sessions/${sid}`)).json.view;
  assert.equal(view.status, "submitted");
  assert.equal(view.answeredCount, 2);
  assert.ok(doc.querySelector('[data-receipt="waiting"]')?.textContent.trim());

  // Agent sends receipt -> page receipt updates; agent records outcome -> outcome renders.
  assert.equal((await s.agent(`sessions/${sid}/received`, { method: "POST", body: {} })).status, 200);
  await page.app.load();
  assert.ok(doc.querySelector('[data-receipt="received"]')?.textContent.trim());

  assert.equal((await s.agent(`sessions/${sid}/outcome`, { method: "POST", body: { actionId: "out-1", summary: "Implemented proactive skew refresh with 2 retries." } })).status, 200);
  await page.app.load();
  assert.ok(doc.querySelector('[data-a2ui-surface="fb-outcome"]').textContent.includes("Implemented proactive skew refresh"));
});

test("Unified session list merges Compare and Feedback rows and switches views cleanly", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const cmp = await s.compareAgent("sessions", {
    method: "POST",
    body: {
      actionId: "cmp-uni-1",
      workflow: "cfn-options",
      title: "Compare SQS DLQ",
      brief: "Pick one stack change.",
      options: [
        { optionId: "a", label: "A", format: "text", content: "Queue only" },
        { optionId: "b", label: "B", format: "text", content: "Queue + alarm" },
      ],
    },
  });
  assert.equal(cmp.status, 200, cmp.text);
  const fb = await created(s, componentRequest("fb-uni-1"));

  const page = await bootPage(t, s, fb.path);
  const { doc } = page;
  const rows = [...doc.querySelectorAll("#sessions button[data-session]")];
  assert.equal(rows.length, 2);
  assert.equal(doc.getElementById("feedbackWork").hidden, false);
  assert.equal(doc.getElementById("stage").hidden, true);

  // Switch to Compare row -> Compare stage shows and Feedback hides.
  const cmpRow = rows.find((el) => el.textContent.includes("Compare SQS DLQ"));
  assert.ok(cmpRow);
  cmpRow.click();
  await new Promise((resolve) => setTimeout(resolve, 60));
  await page.app.load();
  assert.equal(doc.getElementById("feedbackWork").hidden, true);
  assert.equal(doc.getElementById("stage").hidden, false);
});

test("CLI walkr-feedback and walkr feedback alias run create, expand-wake wait, patch, respond-wake wait, append, and outcome", async (t) => {
  const f = await setup(t);
  const env = {
    ...process.env,
    HUMAN_REVIEW_STATE_DIR: f.stateDir,
    HUMAN_REVIEW_COMPARE_ROOT: f.compareRoot,
    HUMAN_REVIEW_FEEDBACK_ROOT: f.feedbackRoot,
    HUMAN_REVIEW_IDLE_MS: "0",
  };
  delete env.HUMAN_REVIEW_HOSTED;
  delete env.WALKR_SHEPRD_CONNECT;

  const cli = async (args, { bin = CLI, stdin = null } = {}) => {
    if (stdin === null) return (await run(process.execPath, [bin, ...args], { env, timeout: 15000 })).stdout.trim();
    return await new Promise((resolve, reject) => {
      const child = spawn(process.execPath, [bin, ...args], { env, stdio: ["pipe", "pipe", "pipe"] });
      let out = "", err = "";
      child.stdout.on("data", (c) => { out += c; });
      child.stderr.on("data", (c) => { err += c; });
      child.on("error", reject);
      child.on("close", (code) => code === 0 ? resolve(out.trim()) : reject(new Error(err || `exit ${code}`)));
      child.stdin.end(stdin);
    });
  };

  assert.match(await cli(["--help"]), /walkr-feedback/);
  assert.match(await cli(["feedback", "--help"], { bin: MAIN_CLI }), /walkr-feedback/);

  // Create via stdin using `walkr feedback create -`.
  const made = JSON.parse(await cli(["feedback", "create", "-"], { bin: MAIN_CLI, stdin: JSON.stringify(grillTreeRequest("cli-fb-1")) }));
  const saved = await f.captureServerPid();
  const sid = made.sessionId;
  assert.ok(sid);
  assert.equal(made.status, "open");

  const opened = await cli(["open", sid]);
  assert.ok(opened.endsWith(`#${sid}`));

  const pageUrl = new URL(made.url);
  const page = await request(saved.port, pageUrl.pathname);
  const pageToken = page.text.match(/data-token="([a-f0-9]{64})"/)[1];

  // Start `wait` in background, trigger owner Expand, verify wait wakes with status: "expand".
  const waitExpand = cli(["wait", sid, "--timeout", "10", "--after-revision", "0"]);
  await new Promise((resolve) => setTimeout(resolve, 150));
  const expRes = await request(saved.port, `${API}/sessions/${sid}/expand`, {
    method: "POST",
    token: pageToken,
    body: { actionId: "cli-exp-1", itemId: "q-refresh", optionIds: ["opt-2", "opt-3"] },
  });
  assert.equal(expRes.status, 200, expRes.text);
  const wokeExpand = JSON.parse(await waitExpand);
  assert.equal(wokeExpand.status, "expand");
  assert.deepEqual(wokeExpand.expand[0].optionIds, ["opt-2", "opt-3"]);

  // Fulfill expand via `patch -`.
  const patched = JSON.parse(await cli(["patch", sid, "-"], {
    stdin: JSON.stringify({
      actionId: "cli-patch-1",
      itemId: "q-refresh",
      options: [
        { optionId: "opt-2", explanation: "Reactive 401 explanation", overview: { format: "html", content: "<!doctype html><p>opt2</p>" } },
        { optionId: "opt-3", explanation: "Timer explanation", overview: { format: "html", content: "<!doctype html><p>opt3</p>" } },
      ],
    }),
  }));
  assert.deepEqual(patched.patched, ["opt-2", "opt-3"]);

  // Owner submits response on q-refresh; `wait` wakes with status: "ready" and auto-receipt.
  const pickr = ["opt-2", "opt-3"].map((optionId) => ({
    optionId, component: "p", path: "body > p", comment: `Clarify ${optionId}.`,
  }));
  const waitResp = cli(["wait", sid, "--timeout", "10", "--after-revision", "0"]);
  await new Promise((resolve) => setTimeout(resolve, 150));
  const respRes = await request(saved.port, `${API}/sessions/${sid}/respond`, {
    method: "POST",
    token: pageToken,
    body: {
      actionId: "cli-resp-1",
      responses: [{ itemId: "q-refresh", round: 1, decision: "submit", pick: "opt-1", comment: "Looks crisp", pickr }],
    },
  });
  assert.equal(respRes.status, 200, respRes.text);
  const wokeReady = JSON.parse(await waitResp);
  assert.equal(wokeReady.status, "ready");
  assert.equal(wokeReady.sessionStatus, "partial");
  assert.ok(wokeReady.receivedAt);
  assert.equal(wokeReady.responses[0].pick, "opt-1");
  assert.equal(wokeReady.responses[0].pickLabel, "Proactive skew window");

  // Append to the partial session. A retry keeps the first commit and the owner's earlier answer.
  const before = JSON.parse(await cli(["view", sid]));
  const stdin = JSON.stringify({ actionId: "cli-append-1", items: componentRequest().items });
  const added = JSON.parse(await cli(["append", sid, "-"], { stdin }));
  const retry = JSON.parse(await cli(["feedback", "append", sid, "-"], { bin: MAIN_CLI, stdin }));
  assert.equal(added.revision, before.revision + 1);
  assert.equal(retry.replay, true);
  assert.equal(retry.revision, added.revision);
  const after = JSON.parse(await cli(["view", sid]));
  assert.deepEqual(after.items.slice(0, -1), before.items);
  assert.equal(after.items.at(-1).itemId, "banner");
  assert.equal(after.lastResponseRevision, before.lastResponseRevision);

  // Record outcome via stdin and verify list/view.
  const outRes = JSON.parse(await cli(["outcome", sid, "-"], {
    stdin: JSON.stringify({ actionId: "cli-out-1", summary: "Applied proactive skew refresh." }),
  }));
  assert.equal(outRes.outcome.summary, "Applied proactive skew refresh.");
  const listed = JSON.parse(await cli(["list"]));
  assert.equal(listed.sessions.length, 1);
  const viewed = JSON.parse(await cli(["view", sid]));
  assert.equal(viewed.outcome.summary, "Applied proactive skew refresh.");
  assert.deepEqual(viewed.items.find((item) => item.itemId === "q-refresh").response.pickr, pickr);
});

test("Late patches are refused after cancellation/answer, coalesced expands keep both action receipts, and optionId preview resolves by item kind", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);

  // Mixed session with a component item and a decision item whose optionId is literally "preview".
  const made = await created(s, {
    actionId: "fb-edge-1",
    workflow: "decision-tree",
    title: "Kind dispatch and patch guards",
    brief: "Verify preview optionId and patch lifecycle guards.",
    items: [
      {
        itemId: "comp-1",
        kind: "component",
        title: "Header chunk",
        preview: { format: "html", content: "<!doctype html><div>Component preview body</div>" },
      },
      {
        itemId: "dec-1",
        kind: "decision",
        title: "Choose preview mode",
        recommended: "preview",
        options: [
          {
            optionId: "preview",
            label: "Inline preview",
            summary: "Show preview inline.",
            explanation: "Zero clicks to inspect.",
            overview: { format: "html", content: "<!doctype html><div>Decision option named preview</div>" },
          },
          {
            optionId: "modal",
            label: "Modal dialog",
            summary: "Open in modal.",
            expandable: true,
          },
          {
            optionId: "drawer",
            label: "Side drawer",
            summary: "Open in side drawer.",
            expandable: true,
          },
        ],
      },
    ],
  });
  const sid = made.result.sessionId;
  const browser = await owner(s, made.path);

  // Both current-round component previews and current-round open option overviews get sandbox allow-same-origin (never allow-scripts),
  // while the server still resolves optionId "preview" to the decision option overview and never to a component preview.
  const compFrame = await request(s.port, `${browser.frames}/${sid}/comp-1/preview`);
  assert.equal(compFrame.status, 200);
  assert.equal(compFrame.text, "<!doctype html><div>Component preview body</div>");
  assert.deepEqual(sandboxTokens(compFrame.headers["content-security-policy"]), ["allow-same-origin"]);

  const optFrame = await request(s.port, `${browser.frames}/${sid}/dec-1/preview`);
  assert.equal(optFrame.status, 200);
  assert.equal(optFrame.text, "<!doctype html><div>Decision option named preview</div>");
  assert.deepEqual(sandboxTokens(optFrame.headers["content-security-policy"]), ["allow-same-origin"]);

  // Patching an option with no pending expand request is rejected.
  const prematurePatch = await s.agent(`sessions/${sid}/patch`, {
    method: "POST",
    body: {
      actionId: "patch-premature",
      itemId: "dec-1",
      options: [{ optionId: "modal", explanation: "Unrequested patch" }],
    },
  });
  assert.equal(prematurePatch.status, 409);
  assert.equal(prematurePatch.json.error.code, "INVALID_TRANSITION");

  // Two distinct expand actionIds targeting overlapping pending options coalesce onto one pending request
  // while persisting receipts for BOTH actionIds.
  const exp1 = await browser.call(`sessions/${sid}/expand`, {
    method: "POST",
    body: { actionId: "exp-a", itemId: "dec-1", optionIds: ["modal", "drawer"] },
  });
  assert.equal(exp1.status, 200, exp1.text);
  const exp2 = await browser.call(`sessions/${sid}/expand`, {
    method: "POST",
    body: { actionId: "exp-b", itemId: "dec-1", optionIds: ["modal"] },
  });
  assert.equal(exp2.status, 200, exp2.text);
  assert.equal(exp2.json.result.coalesced, true);
  assert.equal((await s.agent(`sessions/${sid}`)).json.view.pendingExpands.length, 1);

  // Patch only "modal" (leaving "drawer" pending): pendingExpands must advertise ONLY unfinished option "drawer",
  // and exact replay of the committed patch must still work.
  const patchModalBody = {
    actionId: "patch-modal-1",
    itemId: "dec-1",
    options: [{ optionId: "modal", explanation: "Modal details" }],
  };
  const patchedModal = await s.agent(`sessions/${sid}/patch`, { method: "POST", body: patchModalBody });
  assert.equal(patchedModal.status, 200, patchedModal.text);
  const afterPartial = (await s.agent(`sessions/${sid}`)).json.view;
  assert.equal(afterPartial.pendingExpands.length, 1);
  assert.deepEqual(afterPartial.pendingExpands[0].optionIds, ["drawer"]);

  // Owner answers dec-1 (cancelling remaining pending expand for "drawer").
  const answered = await browser.call(`sessions/${sid}/respond`, {
    method: "POST",
    body: { actionId: "resp-dec-1", responses: [{ itemId: "dec-1", decision: "submit", pick: "preview" }] },
  });
  assert.equal(answered.status, 200, answered.text);

  // Exact replay of BOTH expand actionIds still succeeds after cancellation, while a mutated body under exp-b returns 409 ACTION_CONFLICT.
  const replayExp2 = await browser.call(`sessions/${sid}/expand`, {
    method: "POST",
    body: { actionId: "exp-b", itemId: "dec-1", optionIds: ["modal"] },
  });
  assert.equal(replayExp2.status, 200, replayExp2.text);
  assert.equal(replayExp2.json.result.replay, true);

  const conflictExp2 = await browser.call(`sessions/${sid}/expand`, {
    method: "POST",
    body: { actionId: "exp-b", itemId: "dec-1", optionIds: ["drawer"] },
  });
  assert.equal(conflictExp2.status, 409);
  assert.equal(conflictExp2.json.error.code, "ACTION_CONFLICT");

  // Exact replay of already-committed patch succeeds, whereas a late new patch against the answered item or picked option is rejected.
  const replayPatch = await s.agent(`sessions/${sid}/patch`, { method: "POST", body: patchModalBody });
  assert.equal(replayPatch.status, 200);
  assert.equal(replayPatch.json.result.replay, true);

  const latePatch = await s.agent(`sessions/${sid}/patch`, {
    method: "POST",
    body: {
      actionId: "patch-late-1",
      itemId: "dec-1",
      options: [{ optionId: "drawer", explanation: "Too late" }],
    },
  });
  assert.equal(latePatch.status, 409);
  assert.equal(latePatch.json.error.code, "INVALID_TRANSITION");

  const tamperPicked = await s.agent(`sessions/${sid}/patch`, {
    method: "POST",
    body: {
      actionId: "patch-tamper-1",
      itemId: "dec-1",
      options: [{ optionId: "preview", explanation: "Rewritten after pick" }],
    },
  });
  assert.equal(tamperPicked.status, 409);
  assert.equal(tamperPicked.json.error.code, "INVALID_TRANSITION");
});

test("Mixed session excludes untouched components from Submit all ready, isolates batch note, restores drafts on reload, and retries lost submits", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s, {
    actionId: "fb-mixed-1",
    workflow: "mixed-chunk",
    title: "Mixed component and decisions",
    brief: "Confirm untouched component safety and batch note isolation.",
    items: [
      {
        itemId: "comp-banner",
        kind: "component",
        title: "Banner preview",
        actions: "accept-revise",
        preview: { format: "text", content: "Banner text" },
      },
      {
        itemId: "dec-color",
        kind: "decision",
        title: "Accent color",
        actions: "submit-revise",
        options: [
          { optionId: "amber", label: "Amber", summary: "Warm highlight" },
          { optionId: "violet", label: "Violet", summary: "Lavender highlight" },
        ],
      },
      {
        itemId: "dec-size",
        kind: "decision",
        title: "Control density",
        actions: "submit-revise",
        options: [
          { optionId: "compact", label: "Compact", summary: "Tighter rows" },
          { optionId: "cozy", label: "Cozy", summary: "More padding" },
        ],
      },
    ],
  });
  const sid = made.result.sessionId;
  const page1 = await bootPage(t, s, made.path);
  const { doc: doc1 } = page1;

  // Initially 0 of 3 open items are ready for batch submit (untouched component is NOT silently included).
  assert.match(doc1.querySelector('[data-a2ui-id="batch-count"]').textContent, /0 of 3 open items ready/);
  assert.equal(doc1.querySelector('button[data-a2ui-id="batch-submit"]').disabled, true);

  // Explicit opt-in checkbox includes the component in batch submit; Clear drafts removes it again.
  const incCheck = doc1.querySelector('[data-item="comp-banner"] [data-a2ui-id="include"] input[type="checkbox"]');
  assert.ok(incCheck);
  incCheck.checked = true;
  incCheck.dispatchEvent(new page1.dom.window.Event("change", { bubbles: true }));
  assert.match(doc1.querySelector('[data-a2ui-id="batch-count"]').textContent, /1 of 3 open items ready/);
  assert.equal(doc1.querySelector('button[data-a2ui-id="batch-submit"]').disabled, false);
  doc1.querySelector('button[data-a2ui-id="batch-clear"]').click();
  assert.match(doc1.querySelector('[data-a2ui-id="batch-count"]').textContent, /0 of 3 open items ready/);
  assert.equal(doc1.querySelector('[data-item="comp-banner"] [data-a2ui-id="include"] input[type="checkbox"]').checked, false);

  // Fill a draft decision and batch note, then simulate a full page reload into a brand-new JSDOM sharing localStorage.
  const amberRadio = unfold(doc1, "dec-color").querySelector('input[type="radio"][value="amber"]');
  amberRadio.checked = true;
  amberRadio.dispatchEvent(new page1.dom.window.Event("change", { bubbles: true }));
  const colorComment = doc1.querySelector('[data-item="dec-color"] [data-a2ui-id="comment"] textarea');
  colorComment.value = "Matches existing nav";
  colorComment.dispatchEvent(new page1.dom.window.Event("input", { bubbles: true }));
  const batchArea1 = doc1.querySelector('[data-a2ui-id="batch-note"] textarea');
  batchArea1.value = "Batch summary note";
  batchArea1.dispatchEvent(new page1.dom.window.Event("input", { bubbles: true }));

  const savedStorage = {};
  for (let i = 0; i < page1.dom.window.localStorage.length; i += 1) {
    const key = page1.dom.window.localStorage.key(i);
    savedStorage[key] = page1.dom.window.localStorage.getItem(key);
  }
  const page2 = await bootPage(t, s, made.path, { seedStorage: savedStorage });
  const { doc: doc2 } = page2;

  // Drafts survive a real page reload; untouched component is STILL excluded from batch count (1 of 3 ready).
  unfold(doc2, "dec-color");
  assert.equal(doc2.querySelector('[data-item="dec-color"] input[type="radio"][value="amber"]').checked, true);
  assert.equal(doc2.querySelector('[data-item="dec-color"] [data-a2ui-id="comment"] textarea').value, "Matches existing nav");
  assert.equal(doc2.querySelector('[data-a2ui-id="batch-note"] textarea').value, "Batch summary note");
  assert.match(doc2.querySelector('[data-a2ui-id="batch-count"]').textContent, /1 of 3 open items ready/);

  // Submitting dec-color individually must NOT send or append the batch note.
  await page2.clickAndSettle(doc2.querySelector('[data-item="dec-color"] button[data-a2ui-id="act-submit"]'));
  let view = (await s.agent(`sessions/${sid}`)).json.view;
  assert.equal(view.note, null);
  assert.equal(view.items.find((i) => i.itemId === "comp-banner").response, null);

  // Batch submit with only dec-size picked sends batch note ONCE, clears batch note draft, and still leaves comp-banner untouched.
  const cozyRadio = unfold(doc2, "dec-size").querySelector('input[type="radio"][value="cozy"]');
  cozyRadio.checked = true;
  cozyRadio.dispatchEvent(new page2.dom.window.Event("change", { bubbles: true }));
  assert.match(doc2.querySelector('[data-a2ui-id="batch-count"]').textContent, /1 of 2 open items ready/);
  await page2.clickAndSettle(doc2.querySelector('button[data-a2ui-id="batch-submit"]'));

  view = (await s.agent(`sessions/${sid}`)).json.view;
  assert.equal(view.note, "Batch summary note");
  assert.equal(view.items.find((i) => i.itemId === "comp-banner").response, null);
  assert.equal(doc2.querySelector('[data-a2ui-surface="fb-batch"]'), null); // Only 1 open item remains; dock is gone.

  // Now finish comp-banner individually with a simulated lost-response network error on first try, then retry exact actionId.
  let dropOnce = true;
  const retryPage = await bootPage(t, s, made.path, {
    intercept: async (route, _options, reply) => {
      if (dropOnce && route === `${API}/sessions/${sid}/respond`) {
        dropOnce = false;
        return { ok: true, status: 200, json: async () => ({ malformed: true }) };
      }
      return reply;
    },
  });
  // Wait until the lost submit settles and Retry is enabled: a click on a disabled Retry does nothing.
  await retryPage.clickAndSettle(retryPage.doc.querySelector('[data-item="comp-banner"] button[data-a2ui-id="act-accept"]'));
  assert.equal(retryPage.doc.getElementById("resolve").hidden, false);
  const pendingRaw = JSON.parse(retryPage.dom.window.localStorage.getItem("walkr-compare:pending"));
  assert.equal(pendingRaw.mode, "feedback");
  assert.equal(pendingRaw.op, "respond");
  await retryPage.clickAndSettle(retryPage.doc.getElementById("resolve"));
  assert.equal(retryPage.dom.window.localStorage.getItem("walkr-compare:pending"), null);

  // Batch note was NOT appended a second time when finishing comp-banner individually!
  view = (await s.agent(`sessions/${sid}`)).json.view;
  assert.equal(view.status, "submitted");
  assert.equal(view.note, "Batch summary note");
});

test("CLI wait handles nonzero cursors across sequential responses, no duplicate wake, bounded timeout, and receipt-view consistency", async (t) => {
  const f = await setup(t);
  const env = {
    ...process.env,
    HUMAN_REVIEW_STATE_DIR: f.stateDir,
    HUMAN_REVIEW_COMPARE_ROOT: f.compareRoot,
    HUMAN_REVIEW_FEEDBACK_ROOT: f.feedbackRoot,
    HUMAN_REVIEW_IDLE_MS: "0",
  };
  delete env.HUMAN_REVIEW_HOSTED;
  delete env.WALKR_SHEPRD_CONNECT;

  const cli = async (args, { stdin = null } = {}) => {
    if (stdin === null) return (await run(process.execPath, [CLI, ...args], { env, timeout: 15000 })).stdout.trim();
    return await new Promise((resolve, reject) => {
      const child = spawn(process.execPath, [CLI, ...args], { env, stdio: ["pipe", "pipe", "pipe"] });
      let out = "", err = "";
      child.stdout.on("data", (c) => { out += c; });
      child.stderr.on("data", (c) => { err += c; });
      child.on("error", reject);
      child.on("close", (code) => code === 0 ? resolve(out.trim()) : reject(new Error(err || `exit ${code}`)));
      child.stdin.end(stdin);
    });
  };

  const made = JSON.parse(await cli(["create", "-"], { stdin: JSON.stringify(grillTreeRequest("cli-cursor-1")) }));
  const sid = made.sessionId;
  const saved = await f.captureServerPid();
  const pageUrl = new URL(made.url);
  const page = await request(saved.port, pageUrl.pathname);
  const pageToken = page.text.match(/data-token="([a-f0-9]{64})"/)[1];

  // Response 1 on q-refresh.
  assert.equal((await request(saved.port, `${API}/sessions/${sid}/respond`, {
    method: "POST",
    token: pageToken,
    body: { actionId: "cur-r1", responses: [{ itemId: "q-refresh", decision: "submit", pick: "opt-1" }] },
  })).status, 200);

  const w1 = JSON.parse(await cli(["wait", sid, "--timeout", "5", "--after-revision", "0"]));
  assert.equal(w1.status, "ready");
  assert.equal(w1.responses.length, 1);
  assert.equal(w1.receivedRevision, w1.lastResponseRevision);
  assert.ok(w1.revision >= w1.lastResponseRevision);

  // Calling wait again with --after-revision <w1.revision> must NOT duplicate-wake and must return bounded timeout.
  const wTimeout = JSON.parse(await cli(["wait", sid, "--timeout", "1", "--after-revision", String(w1.revision)]));
  assert.equal(wTimeout.status, "timeout");

  // Response 2 on q-retry wakes wait with --after-revision <w1.revision> and returns BOTH responses matching receivedRevision.
  const w2Promise = cli(["wait", sid, "--timeout", "5", "--after-revision", String(w1.revision)]);
  await new Promise((resolve) => setTimeout(resolve, 150));
  assert.equal((await request(saved.port, `${API}/sessions/${sid}/respond`, {
    method: "POST",
    token: pageToken,
    body: { actionId: "cur-r2", responses: [{ itemId: "q-retry", decision: "accept", pick: "r-2" }] },
  })).status, 200);

  const w2 = JSON.parse(await w2Promise);
  assert.equal(w2.status, "ready");
  assert.equal(w2.sessionStatus, "submitted");
  assert.equal(w2.responses.length, 2);
  assert.equal(w2.receivedRevision, w2.lastResponseRevision);
});

test("Partial expand restart advertises only remaining options, and competing submission preserves unsaved batch note", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);

  // Part 1: Partial expand completion followed by fresh wait/patch completes cleanly without looping.
  const madeExpand = await created(s, grillTreeRequest("fb-partial-exp-1"));
  const expSid = madeExpand.result.sessionId;
  const expBrowser = await owner(s, madeExpand.path);
  assert.equal((await expBrowser.call(`sessions/${expSid}/expand`, {
    method: "POST",
    body: { actionId: "pexp-1", itemId: "q-refresh", optionIds: ["opt-2", "opt-3"] },
  })).status, 200);
  assert.equal((await s.agent(`sessions/${expSid}/patch`, {
    method: "POST",
    body: { actionId: "ppatch-1", itemId: "q-refresh", options: [{ optionId: "opt-2", explanation: "Done first" }] },
  })).status, 200);
  const viewAfterFirst = (await s.agent(`sessions/${expSid}`)).json.view;
  assert.deepEqual(viewAfterFirst.pendingExpands.map((r) => r.optionIds), [["opt-3"]]);
  // Worker restarts and patches exactly the advertised remaining optionIds -> succeeds and clears pendingExpands.
  const advertised = viewAfterFirst.pendingExpands[0];
  assert.equal((await s.agent(`sessions/${expSid}/patch`, {
    method: "POST",
    body: {
      actionId: "ppatch-2",
      itemId: advertised.itemId,
      options: advertised.optionIds.map((optionId) => ({ optionId, explanation: "Done on restart" })),
    },
  })).status, 200);
  assert.deepEqual((await s.agent(`sessions/${expSid}`)).json.view.pendingExpands, []);

  // Part 2: Competing submission in another tab leaves unsaved batch note intact in this tab while another item remains open.
  const madeRace = await created(s, {
    actionId: "fb-race-note-1",
    workflow: "mixed-chunk",
    title: "Competing tab submission",
    brief: "Verify batch note stays when another tab already submitted the same item.",
    items: [
      {
        itemId: "d1",
        kind: "decision",
        title: "First decision",
        options: [{ optionId: "a", label: "A" }, { optionId: "b", label: "B" }],
      },
      {
        itemId: "d2",
        kind: "decision",
        title: "Second decision",
        options: [{ optionId: "c", label: "C" }, { optionId: "d", label: "D" }],
      },
      {
        itemId: "d3",
        kind: "decision",
        title: "Third decision",
        options: [{ optionId: "e", label: "E" }, { optionId: "f", label: "F" }],
      },
    ],
  });
  const raceSid = madeRace.result.sessionId;
  const tab1 = await bootPage(t, s, madeRace.path);
  const { doc } = tab1;

  // Tab 1 picks d1 and writes a batch note.
  const radioA = doc.querySelector('[data-item="d1"] input[type="radio"][value="a"]');
  radioA.checked = true;
  radioA.dispatchEvent(new tab1.dom.window.Event("change", { bubbles: true }));
  const noteEl = doc.querySelector('[data-a2ui-id="batch-note"] textarea');
  noteEl.value = "Do not lose this unsaved batch note";
  noteEl.dispatchEvent(new tab1.dom.window.Event("input", { bubbles: true }));

  // Meanwhile Tab 2 submits d1 first without any note (leaving d2 and d3 still open).
  assert.equal((await tab1.browser.call(`sessions/${raceSid}/respond`, {
    method: "POST",
    body: { actionId: "tab2-d1", responses: [{ itemId: "d1", decision: "submit", pick: "b" }] },
  })).status, 200);

  // Tab 1 now clicks Submit all ready -> server answers already-submitted with view.note === null.
  await tab1.clickAndSettle(doc.querySelector('button[data-a2ui-id="batch-submit"]'));
  const afterRace = (await s.agent(`sessions/${raceSid}`)).json.view;
  assert.equal(afterRace.status, "partial");
  assert.equal(afterRace.note, null);

  // Tab 1 MUST still retain the unsaved batch note in the UI and localStorage so the owner can attach it to d2/d3.
  assert.equal(doc.querySelector('[data-a2ui-id="batch-note"] textarea').value, "Do not lose this unsaved batch note");
  const persisted = JSON.parse(tab1.dom.window.localStorage.getItem(`walkr-feedback:draft:${raceSid}`));
  assert.equal(persisted.note, "Do not lose this unsaved batch note");
});

test("In-place round keeps earlier round unchanged, updates live page with one row, and saves new answer", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s, componentRequest("round-keep-1"));
  const sid = made.result.sessionId;
  const page = await bootPage(t, s, made.path);
  const { doc } = page;

  const firstItem = made.view.items[0];
  const r1Comment = "Tighten vertical spacing and make retry inline.";
  const box = doc.querySelector('[data-item="banner"] [data-a2ui-id="comment"] textarea');
  box.value = r1Comment;
  box.dispatchEvent(new page.dom.window.Event("input", { bubbles: true }));
  await page.clickAndSettle(doc.querySelector('[data-item="banner"] button[data-a2ui-id="act-another-round"]'));

  const afterR1 = (await s.agent(`sessions/${sid}`)).json.view;
  assert.equal(afterR1.status, "submitted");
  const r1Response = afterR1.items[0].response;
  assert.equal(r1Response.decision, "another-round");
  assert.equal(r1Response.comment, r1Comment);

  // Agent marks round 1 received (normal wait flow), then adds round 2 in the same session.
  assert.equal((await s.agent(`sessions/${sid}/received`, { method: "POST", body: {} })).status, 200);
  const r2Preview = "<!doctype html><div>Banner Preview Round 2</div>";
  const roundRes = await s.agent(`sessions/${sid}/round`, {
    method: "POST",
    body: {
      actionId: "round-keep-2",
      items: [{ itemId: "banner", explanation: "Tightened padding for round 2.", preview: { format: "html", content: r2Preview } }],
    },
  });
  assert.equal(roundRes.status, 200, roundRes.text);
  assert.equal(roundRes.json.result.status, "open");
  assert.equal(roundRes.json.view.status, "open");
  assert.equal(roundRes.json.view.round, 2);

  // Live poll updates the already-open page with round 1 above round 2 and keeps one session row.
  await page.app.load();
  const rows = [...doc.querySelectorAll("#sessions button[data-session]")];
  assert.equal(rows.length, 1);
  assert.ok(rows[0].textContent.includes("Waiting for feedback"));
  const pastAgent = doc.querySelector('[data-item="banner"] [data-a2ui-id="r1-agent"]');
  const pastOwner = doc.querySelector('[data-item="banner"] [data-a2ui-id="r1-owner"]');
  const current = doc.querySelector('[data-item="banner"] [data-a2ui-id="explanation"]');
  assert.ok(pastAgent);
  assert.ok(pastOwner);
  assert.equal(current.textContent, "Tightened padding for round 2.");
  assert.ok(pastAgent.compareDocumentPosition(current) & page.dom.window.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.equal(pastOwner.querySelector('[data-a2ui-id="r1-comment"]').textContent, r1Comment);

  // Archived round HTML preview keeps plain opaque sandbox CSP; current round component preview gets sandbox allow-same-origin.
  const r1Frame = await request(s.port, `${page.browser.frames}/${sid}/banner/rounds/1/preview`);
  assert.equal(r1Frame.status, 200);
  assert.equal(r1Frame.text, firstItem.preview.content);
  assert.deepEqual(sandboxTokens(r1Frame.headers["content-security-policy"]), []);
  const r2Frame = await request(s.port, `${page.browser.frames}/${sid}/banner/preview`);
  assert.equal(r2Frame.status, 200);
  assert.equal(r2Frame.text, r2Preview);
  assert.deepEqual(sandboxTokens(r2Frame.headers["content-security-policy"]), ["allow-same-origin"]);

  // Owner accepts round 2 at the end.
  await page.clickAndSettle(doc.querySelector('[data-item="banner"] button[data-a2ui-id="act-accept"]'));
  const finalView = (await s.agent(`sessions/${sid}`)).json.view;
  assert.equal(finalView.status, "submitted");
  const finalItem = finalView.items[0];
  assert.equal(finalItem.rounds.length, 1);
  assert.equal(finalItem.rounds[0].round, 1);
  assert.deepEqual(finalItem.rounds[0].preview, firstItem.preview);
  assert.equal(finalItem.rounds[0].explanation, firstItem.explanation);
  assert.deepEqual(finalItem.rounds[0].response, r1Response);
  assert.equal(finalItem.preview.content, r2Preview);
  assert.equal(finalItem.response.decision, "accept");
  assert.equal((await s.agent(`sessions/${sid}/received`, { method: "POST", body: {} })).status, 200);
});

test("FeedbackStore refuses a frame height outside 160 to 1200 and saves nothing", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  for (const [index, height] of [159, 1201, 560.5, "560"].entries()) {
    const body = componentRequest(`bad-height-${index}`);
    body.items[0].preview.height = height;
    await assert.rejects(() => store.create(body), (err) => err.code === "INVALID_REQUEST");
  }
  const saved = await fs.readdir(path.join(f.feedbackRoot, "sessions")).catch((err) => (err.code === "ENOENT" ? [] : Promise.reject(err)));
  assert.deepEqual(saved, []);
  const good = componentRequest("good-height");
  good.items[0].preview.height = 560;
  const made = await store.create(good);
  assert.equal((await store.read(made.result.sessionId)).items[0].preview.height, 560);
});

test("Round for an item that did not ask for another round is refused and leaves record on disk unchanged", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const made = await store.create(componentRequest("round-refuse-1"));
  const sid = made.result.sessionId;
  const recordFile = path.join(f.feedbackRoot, "sessions", sid, "session.json");
  const roundBody = (actionId, itemId = "banner") => ({
    actionId,
    items: [{ itemId, preview: { format: "html", content: "<!doctype html><div>Should not save</div>" } }],
  });

  // Unanswered open item is refused without changing disk.
  const beforeOpen = await fs.readFile(recordFile);
  await assert.rejects(() => store.addRound(sid, roundBody("rd-open")), (err) => err.code === "INVALID_TRANSITION");
  assert.deepEqual(await fs.readFile(recordFile), beforeOpen);

  // Unknown item is refused without changing disk.
  await assert.rejects(() => store.addRound(sid, roundBody("rd-unknown", "missing-item")), (err) => err.code === "NOT_FOUND");
  assert.deepEqual(await fs.readFile(recordFile), beforeOpen);

  // Accepted item is refused without changing disk.
  await store.respond(sid, { actionId: "resp-accept", responses: [{ itemId: "banner", decision: "accept" }] });
  const beforeAccepted = await fs.readFile(recordFile);
  await assert.rejects(() => store.addRound(sid, roundBody("rd-accepted")), (err) => err.code === "INVALID_TRANSITION");
  assert.deepEqual(await fs.readFile(recordFile), beforeAccepted);
});

test("Old-form Feedback record without round fields loads and accepts respond", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const sid = "20261128T200000Z-abcdef012345";
  const dir = path.join(f.feedbackRoot, "sessions", sid);
  await fs.mkdir(f.feedbackRoot, { recursive: true, mode: 0o700 });
  await fs.mkdir(path.join(f.feedbackRoot, "sessions"), { mode: 0o700 });
  await fs.mkdir(dir, { mode: 0o700 });
  const ts = "2026-11-28T20:00:00.000Z";
  const content = "<!doctype html><div>Legacy preview</div>";
  const legacyDoc = {
    schema: "walkr-feedback-session",
    version: 1,
    sessionId: sid,
    createdAt: ts,
    updatedAt: ts,
    revision: 1,
    status: "open",
    createAction: { actionId: "legacy-create", requestSha256: hash("legacy"), at: ts },
    workflow: "component-review",
    title: "Legacy component",
    brief: "Old record with no rounds or roundActions.",
    clarifications: [],
    items: [
      {
        itemId: "legacy-card",
        kind: "component",
        title: "Legacy card",
        status: "open",
        actions: "accept-revise",
        preview: { format: "html", content, contentSha256: hash(content) },
        response: null,
      },
    ],
    layout: "single",
    expandRequests: [],
    expandActions: [],
    patchActions: [],
    responseActions: [],
    lastResponseAt: null,
    lastResponseRevision: 0,
    note: null,
    receivedAt: null,
    receivedRevision: 0,
    outcome: null,
    ratings: [{ actionId: "legacy-rating", requestSha256: hash("legacy-rating"), at: ts, value: 4 }],
  };
  await fs.writeFile(
    path.join(dir, "session.json"),
    `${JSON.stringify({ ...legacyDoc, checksum: hash(JSON.stringify(legacyDoc)) })}\n`,
    { mode: 0o600 },
  );

  const loaded = await store.read(sid);
  assert.equal(loaded.status, "open");
  assert.equal(loaded.items[0].rounds, undefined);
  assert.equal(loaded.rating, undefined);
  assert.equal(loaded.ratings, undefined);
  assert.equal((await store.list())[0].rating, undefined);
  const answered = await store.respond(sid, {
    actionId: "legacy-resp-1",
    responses: [{ itemId: "legacy-card", decision: "accept", comment: "Works fine" }],
  });
  assert.equal(answered.result.outcome, "submitted");
  assert.equal(answered.view.status, "submitted");
  assert.equal(answered.view.items[0].response.decision, "accept");
});

test("Repeated round actionId adds one round and rejects conflicting payload", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const made = await store.create(componentRequest("round-idemp-create"));
  const sid = made.result.sessionId;
  await store.respond(sid, {
    actionId: "round-idemp-r1",
    responses: [{ itemId: "banner", decision: "another-round", comment: "Try softer border." }],
  });

  const payload = {
    actionId: "round-idemp-2",
    items: [{ itemId: "banner", preview: { format: "text", content: "Updated banner v2" } }],
  };
  const first = await store.addRound(sid, payload);
  assert.equal(first.result.replay, false);
  assert.equal(first.view.items[0].rounds.length, 1);

  const replay = await store.addRound(sid, payload);
  assert.equal(replay.result.replay, true);
  assert.equal(replay.view.revision, first.view.revision);
  assert.equal(replay.view.items[0].rounds.length, 1);

  await assert.rejects(
    () => store.addRound(sid, {
      actionId: "round-idemp-2",
      items: [{ itemId: "banner", preview: { format: "text", content: "Different content" } }],
    }),
    (err) => err.code === "ACTION_CONFLICT",
  );
});

test("Another round button disables without a comment and sends decision, pick and comment when filled", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s, {
    actionId: "another-round-payload-1",
    workflow: "mixed-chunk",
    title: "Another round payload check",
    brief: "Check payload shape for component and decision another-round.",
    items: [
      {
        itemId: "card",
        kind: "component",
        title: "Card chunk",
        actions: "accept-revise",
        preview: { format: "text", content: "Initial card" },
      },
      {
        itemId: "pick-q",
        kind: "decision",
        title: "Queue mode",
        actions: "submit-revise",
        options: [
          { optionId: "fast", label: "Fast", summary: "Low latency" },
          { optionId: "safe", label: "Safe", summary: "Retry buffer" },
        ],
      },
    ],
  });
  const sid = made.result.sessionId;
  const sent = [];
  const page = await bootPage(t, s, made.path, {
    intercept: async (route, options, reply) => {
      if (options.method === "POST" && route === `${API}/sessions/${sid}/respond`) sent.push(JSON.parse(options.body));
      return reply;
    },
  });
  const { doc } = page;

  // Component item: Another round is disabled with no comment and sends { itemId, decision, comment } with one.
  const cardBtn = doc.querySelector('[data-item="card"] button[data-a2ui-id="act-another-round"]');
  assert.equal(cardBtn.disabled, true);
  const cardComment = doc.querySelector('[data-item="card"] [data-a2ui-id="comment"] textarea');
  cardComment.value = "Use tighter header padding.";
  cardComment.dispatchEvent(new page.dom.window.Event("input", { bubbles: true }));
  assert.equal(cardBtn.disabled, false);
  await page.clickAndSettle(cardBtn);

  // Decision item: Another round is disabled with no pick and no comment; sends decision, pick and comment once filled.
  const pickBtn = doc.querySelector('[data-item="pick-q"] button[data-a2ui-id="act-another-round"]');
  assert.equal(pickBtn.disabled, true);
  const fastRadio = doc.querySelector('[data-item="pick-q"] input[type="radio"][value="fast"]');
  fastRadio.checked = true;
  fastRadio.dispatchEvent(new page.dom.window.Event("change", { bubbles: true }));
  const pickComment = doc.querySelector('[data-item="pick-q"] [data-a2ui-id="comment"] textarea');
  pickComment.value = "Show backoff timings too.";
  pickComment.dispatchEvent(new page.dom.window.Event("input", { bubbles: true }));
  assert.equal(pickBtn.disabled, false);
  await page.clickAndSettle(pickBtn);

  assert.equal(sent.length, 2);
  assert.deepEqual(sent[0].responses, [{ itemId: "card", round: 1, decision: "another-round", comment: "Use tighter header padding." }]);
  assert.deepEqual(sent[1].responses, [{ itemId: "pick-q", round: 1, decision: "another-round", pick: "fast", comment: "Show backoff timings too." }]);
});

test("Chat thread renders past round and saved answer comments as plain text without HTML elements", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s, componentRequest("thread-escape-1"));
  const sid = made.result.sessionId;
  const browser = await owner(s, made.path);
  const htmlPast = '<img src="x" data-injected="1"><b>Round 1 note</b>';
  const htmlCurrent = '<script>window.x=1</script><em>Accepted note</em>';

  assert.equal((await browser.call(`sessions/${sid}/respond`, {
    method: "POST",
    body: { actionId: "esc-r1", responses: [{ itemId: "banner", decision: "another-round", comment: htmlPast }] },
  })).status, 200);
  assert.equal((await s.agent(`sessions/${sid}/round`, {
    method: "POST",
    body: { actionId: "esc-r2", items: [{ itemId: "banner", preview: { format: "text", content: "Round 2 banner" } }] },
  })).status, 200);
  assert.equal((await browser.call(`sessions/${sid}/respond`, {
    method: "POST",
    body: { actionId: "esc-r2-ans", responses: [{ itemId: "banner", decision: "accept", comment: htmlCurrent }] },
  })).status, 200);

  const page = await bootPage(t, s, made.path);
  const itemNode = unfold(page.doc, "banner");
  const r1Owner = itemNode.querySelector('[data-a2ui-id="r1-owner"]');
  const currOwner = itemNode.querySelector('[data-a2ui-id="curr-owner"]');
  assert.ok(r1Owner);
  assert.ok(currOwner);
  assert.equal(r1Owner.querySelector('[data-a2ui-id="r1-dec"]').textContent, "Another round requested");
  assert.equal(r1Owner.querySelector('[data-a2ui-id="r1-comment"]').textContent, htmlPast);
  assert.equal(currOwner.querySelector('[data-a2ui-id="curr-decision"]').textContent, "Accepted");
  assert.equal(currOwner.querySelector('[data-a2ui-id="curr-comment"]').textContent, htmlCurrent);
  assert.equal(itemNode.querySelector("img, b, script, em"), null);
  assert.equal(itemNode.querySelector('[data-a2ui-id="composer"]'), null);
});

test("Feedback Pickr mark on one component item reaches only that item answer and shows read-only after submit", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s, {
    actionId: "fb-pickr-ui-1",
    workflow: "component-review",
    title: "Two component previews",
    brief: "Verify item-scoped Pickr marks, reload persistence, read-only display, and new rounds.",
    items: [
      {
        itemId: "comp-html",
        kind: "component",
        title: "Status badge",
        actions: "accept-revise",
        preview: { format: "html", content: '<!doctype html><body><main><div class="badge">Sync OK</div></main></body>' },
      },
      {
        itemId: "comp-md",
        kind: "component",
        title: "Release checklist",
        actions: "accept-revise",
        preview: { format: "markdown", content: "# Checklist\n\n- Build\n- Verify" },
      },
    ],
  });
  const sid = made.result.sessionId;
  const page1 = await bootPage(t, s, made.path);
  const { doc: doc1, dom: dom1 } = page1;

  // Load comp-html iframe and save a Pickr mark on .badge.
  const frame1 = doc1.querySelector('[data-item="comp-html"] [data-a2ui-id="preview-frame"]');
  const fdoc1 = frame1.contentDocument;
  const fwin1 = frame1.contentWindow;
  fdoc1.open();
  fdoc1.write('<!doctype html><body><main><div class="badge">Sync OK</div></main></body>');
  fdoc1.close();
  frame1.dispatchEvent(new dom1.window.Event("load"));

  const badge = fdoc1.querySelector(".badge");
  badge.dispatchEvent(new fwin1.MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
  badge.dispatchEvent(new fwin1.MouseEvent("click", { bubbles: true, cancelable: true }));
  const popText1 = doc1.getElementById("pickrPopText");
  popText1.value = "Keep badge";
  popText1.dispatchEvent(new dom1.window.Event("input"));
  doc1.getElementById("pickrPopSave").click();

  // Reload into a fresh page sharing localStorage: Pickr draft survives reload and poll.
  const savedStorage = {};
  for (let i = 0; i < dom1.window.localStorage.length; i += 1) {
    const key = dom1.window.localStorage.key(i);
    savedStorage[key] = dom1.window.localStorage.getItem(key);
  }
  const page2 = await bootPage(t, s, made.path, { seedStorage: savedStorage });
  const { doc: doc2, dom: dom2 } = page2;
  await page2.app.load();

  // Another round is enabled by the Pickr mark alone on comp-html; submit comp-html, then accept comp-md without marks.
  await page2.clickAndSettle(doc2.querySelector('[data-item="comp-html"] button[data-a2ui-id="act-another-round"]'));
  await page2.clickAndSettle(doc2.querySelector('[data-item="comp-md"] button[data-a2ui-id="act-accept"]'));

  const viewR1 = (await s.agent(`sessions/${sid}`)).json.view;
  const htmlItemR1 = viewR1.items.find((item) => item.itemId === "comp-html");
  const mdItemR1 = viewR1.items.find((item) => item.itemId === "comp-md");
  assert.deepEqual(htmlItemR1.response.pickr, [{
    component: "div.badge",
    path: "body > main > div.badge",
    comment: "Keep badge",
    text: "Sync OK",
  }]);
  assert.equal(mdItemR1.response.pickr, undefined);

  // Submitted item shows its saved mark read-only with no remove button.
  unfold(doc2, "comp-html");
  const savedRows = doc2.querySelectorAll('[data-pickr-list="comp-html"] [data-pickr-row]');
  assert.equal(savedRows.length, 1);
  assert.equal(savedRows[0].querySelector(".cmp-pickr-path").textContent, "body > main > div.badge");
  assert.equal(savedRows[0].querySelector(".cmp-pickr-comment").textContent, "Keep badge");
  assert.equal(savedRows[0].querySelector(".cmp-pickr-x"), null);

  // Round 2 with a Markdown preview archives round 1's marks read-only, starts with no marks, and saves a Markdown block mark.
  const r2Res = await s.agent(`sessions/${sid}/round`, {
    method: "POST",
    body: {
      actionId: "fb-pickr-r2",
      items: [{ itemId: "comp-html", preview: { format: "markdown", content: "# Plan\n\n- Step one\n- Step two" } }],
    },
  });
  assert.equal(r2Res.status, 200, r2Res.text);
  await page2.app.load();

  assert.equal(doc2.querySelectorAll('[data-pickr-list="comp-html"] [data-pickr-row]').length, 0);
  const archivedPickr = doc2.querySelector('[data-item="comp-html"] [data-a2ui-id="r1-pickr-list"]');
  assert.ok(archivedPickr && archivedPickr.textContent.includes("body > main > div.badge"));

  const stepTwo = doc2.querySelectorAll('[data-item="comp-html"] [data-a2ui-id="preview-stage"] li')[1];
  stepTwo.dispatchEvent(new dom2.window.MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
  doc2.dispatchEvent(new dom2.window.KeyboardEvent("keydown", { key: "c", bubbles: true, cancelable: true }));
  const popText2 = doc2.getElementById("pickrPopText");
  popText2.value = "Tighten step two";
  popText2.dispatchEvent(new dom2.window.Event("input"));
  doc2.getElementById("pickrPopSave").click();
  await page2.clickAndSettle(doc2.querySelector('[data-item="comp-html"] button[data-a2ui-id="act-accept"]'));

  const viewR2 = (await s.agent(`sessions/${sid}`)).json.view;
  const htmlItemR2 = viewR2.items.find((item) => item.itemId === "comp-html");
  assert.deepEqual(htmlItemR2.response.pickr, [{
    component: "li",
    path: "preview > section > ul > li[2]",
    comment: "Tighten step two",
    text: "- Step two",
  }]);
});

async function editOverviewHeading(t) {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s);
  const route = `sessions/${made.result.sessionId}`;
  const { app, browser, doc, dom, clickAndSettle } = await bootPage(t, s, made.path);
  function loadOverview(html) {
    const frame = doc.querySelector('[data-item="q-refresh"] [data-a2ui-id="ov-frame-0"]');
    const inner = frame.contentDocument;
    inner.open();
    inner.write(html);
    inner.close();
    frame.dispatchEvent(new dom.window.Event("load"));
    return inner;
  }
  loadOverview(HOSTILE).querySelector("h1").click();
  const comment = doc.getElementById("pickrPopText");
  comment.value = "Keep the heading.";
  comment.dispatchEvent(new dom.window.Event("input"));
  return { s, route, app, browser, doc, clickAndSettle, loadOverview };
}

async function saveOverviewHeading({ s, route, doc, clickAndSettle }) {
  assert.equal(doc.getElementById("pickrPop").hidden, false);
  doc.getElementById("pickrPopSave").click();
  await clickAndSettle(doc.querySelector('[data-item="q-refresh"] button[data-a2ui-id="act-another-round"]'));
  const { response } = (await s.agent(route)).json.view.items.find((it) => it.itemId === "q-refresh");
  assert.deepEqual(response.pickr, [{
    optionId: "opt-1", component: "h1", path: "body > h1", comment: "Keep the heading.", text: "Sketch",
  }]);
}

test("a Pickr dialog keeps its unsaved comment when another item moves to Done", async (t) => {
  const page = await editOverviewHeading(t);
  const answer = await page.browser.call(`${page.route}/respond`, {
    method: "POST",
    body: { actionId: "answer", responses: [{ itemId: "q-retry", round: 1, decision: "accept", pick: "r-2" }] },
  });
  assert.equal(answer.status, 200);
  await page.app.load();
  await saveOverviewHeading(page);
});

test("a Pickr dialog saves the original mark after a poll adds an item", async (t) => {
  const page = await editOverviewHeading(t);
  const added = await page.s.agent(`${page.route}/append`, {
    method: "POST", body: { actionId: "append", items: componentRequest().items },
  });
  assert.equal(added.status, 200);
  await page.app.load();
  assert.ok(page.doc.querySelector('[data-item="banner"]'));
  await saveOverviewHeading(page);
});

test("a Pickr dialog open during a board rebuild cannot mark the replacement round", async (t) => {
  const { s, route, app, browser, doc, clickAndSettle, loadOverview } = await editOverviewHeading(t);
  // Another client moves q-retry to Done and replaces opt-1 at the same URL before this page polls.
  const answer = await browser.call(`${route}/respond`, {
    method: "POST",
    body: { actionId: "answer", responses: [
      { itemId: "q-retry", round: 1, decision: "accept", pick: "r-2" },
      { itemId: "q-refresh", round: 1, decision: "another-round", comment: "Replace it." },
    ] },
  });
  assert.equal(answer.status, 200);
  const overview = { format: "html", content: "<p>Replacement</p>" };
  const options = [choice("opt-1", { overview }), choice("alt")];
  const round = await s.agent(`${route}/round`, {
    method: "POST", body: { actionId: "replace", items: [{ itemId: "q-refresh", options }] },
  });
  assert.equal(round.status, 200);
  const dialog = doc.getElementById("pickrPop");
  assert.equal(dialog.hidden, false);
  await app.load();
  assert.equal(dialog.hidden, true);
  loadOverview(overview.content);
  doc.getElementById("pickrPopSave").click();

  const item = doc.querySelector('[data-item="q-refresh"]');
  item.querySelector('input[type="radio"][value="opt-1"]').click();
  await clickAndSettle(item.querySelector('button[data-a2ui-id="act-submit"]'));
  const { response } = (await s.agent(route)).json.view.items.find((it) => it.itemId === "q-refresh");
  assert.equal(response.pick, "opt-1");
  assert.equal(response.pickr, undefined);
});

test("FeedbackStore rejects invalid overview targets and keeps the first answer on resubmission", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const { result: { sessionId } } = await store.create(grillTreeRequest());
  const mark = { component: "h1", path: "body > h1", comment: "Keep this." };
  const grill = { itemId: "q-refresh", round: 1, decision: "submit", pick: "opt-1" };
  const decision = { itemId: "q-retry", round: 1, decision: "accept", pick: "r-2" };
  async function refused(actionId, responses) {
    const before = await store.read(sessionId);
    await assert.rejects(store.respond(sessionId, { actionId, responses }), { code: "INVALID_REQUEST" });
    assert.deepEqual(await store.read(sessionId), before);
  }
  await refused("unknown", [decision, { ...grill, pickr: [{ ...mark, optionId: "r-2" }] }]);
  await refused("missing-grill", [{ ...grill, pickr: [mark] }]);
  await refused("missing-decision", [{ ...decision, pickr: [mark] }]);
  await store.respond(sessionId, { actionId: "answer", responses: [grill] });
  const before = await store.read(sessionId);
  const { result } = await store.respond(sessionId, {
    actionId: "answered", responses: [{ ...grill, pickr: [{ ...mark, optionId: "opt-1" }] }],
  });
  assert.equal(result.outcome, "already-submitted");
  assert.deepEqual(await store.read(sessionId), before);
});

test("FeedbackStore refuses Pickr marks without a target and validates Pickr limits", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const made = await store.create({
    actionId: "fb-pickr-store-1",
    workflow: "mixed-chunk",
    title: "Pickr store checks",
    brief: "Verify preview requirement and mark validation.",
    items: [
      {
        itemId: "comp-1",
        kind: "component",
        title: "Card preview",
        actions: "accept-revise",
        preview: { format: "html", content: "<!doctype html><div>Card</div>" },
      },
      {
        itemId: "dec-1",
        kind: "decision",
        title: "Pick direction",
        options: [{ optionId: "a", label: "A", summary: "First" }, { optionId: "b", label: "B", summary: "Second" }],
      },
    ],
  });
  const sid = made.result.sessionId;
  const mark = { component: "div", path: "body > div", comment: "Solid.", text: "Card" };

  // Neither option of this decision has an overview.
  await assert.rejects(
    () => store.respond(sid, { actionId: "no-preview-dec", responses: [{ itemId: "dec-1", round: 1, decision: "submit", pick: "a", pickr: [mark] }] }),
    { code: "INVALID_REQUEST" },
  );

  // Blank comment, client-supplied meaning, duplicate path, and over-limit count are refused on component items.
  await assert.rejects(
    () => store.respond(sid, { actionId: "blank-comment", responses: [{ itemId: "comp-1", round: 1, decision: "accept", pickr: [{ ...mark, comment: "   " }] }] }),
    { code: "INVALID_REQUEST" },
  );
  await assert.rejects(
    () => store.respond(sid, { actionId: "client-meaning", responses: [{ itemId: "comp-1", round: 1, decision: "accept", pickr: [{ ...mark, meaning: "use" }] }] }),
    { code: "INVALID_REQUEST" },
  );
  await assert.rejects(
    () => store.respond(sid, { actionId: "dup-path", responses: [{ itemId: "comp-1", round: 1, decision: "accept", pickr: [mark, { ...mark, comment: "Again." }] }] }),
    { code: "INVALID_REQUEST" },
  );
  const fiftyOne = Array.from({ length: 51 }, (_, i) => ({ ...mark, path: `body > div[${i + 1}]` }));
  await assert.rejects(
    () => store.respond(sid, { actionId: "too-many", responses: [{ itemId: "comp-1", round: 1, decision: "accept", pickr: fiftyOne }] }),
    { code: "INVALID_REQUEST" },
  );

  // Valid marks save without ratings and satisfy another-round without a separate comment; optional legacy rating is ignored.
  const saved = await store.respond(sid, {
    actionId: "ok-pickr",
    responses: [{ itemId: "comp-1", round: 1, decision: "another-round", pickr: [{ ...mark, rating: 4 }] }],
  });
  assert.deepEqual(saved.view.items[0].response.pickr, [{
    component: "div",
    path: "body > div",
    comment: "Solid.",
    text: "Card",
  }]);
});

test("Mixed batch with a stale round response is refused and saves no item of the batch", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const made = await store.create({
    actionId: "fb-stale-batch-1",
    workflow: "component-review",
    title: "Stale round batch guard",
    brief: "Verify a stale round in a mixed batch leaves all items unchanged.",
    items: [
      {
        itemId: "comp-a",
        kind: "component",
        title: "Component A",
        actions: "accept-revise",
        preview: { format: "html", content: "<!doctype html><div>A round 1</div>" },
      },
      {
        itemId: "comp-b",
        kind: "component",
        title: "Component B",
        actions: "accept-revise",
        preview: { format: "text", content: "B round 1" },
      },
    ],
  });
  const sid = made.result.sessionId;

  // Advance comp-a to round 2 while comp-b stays open in round 1.
  await store.respond(sid, {
    actionId: "stale-r1-a",
    responses: [{ itemId: "comp-a", round: 1, decision: "another-round", comment: "Revise A." }],
  });
  await store.addRound(sid, {
    actionId: "stale-r2-a",
    items: [{ itemId: "comp-a", preview: { format: "html", content: "<!doctype html><div>A round 2</div>" } }],
  });

  const staleMark = { component: "div", path: "body > div", comment: "Check round 1", text: "A round 1" };
  await assert.rejects(
    () => store.respond(sid, {
      actionId: "stale-mixed-batch",
      responses: [
        { itemId: "comp-b", round: 1, decision: "accept" },
        { itemId: "comp-a", round: 1, decision: "accept", pickr: [staleMark] },
      ],
    }),
    { code: "STALE_ROUND" },
  );
  const afterRefusal = await store.read(sid);
  assert.equal(afterRefusal.items.find((item) => item.itemId === "comp-a").response, null);
  assert.equal(afterRefusal.items.find((item) => item.itemId === "comp-b").response, null);

  // Sending the current round for both items saves both responses.
  const currentMark = { component: "div", path: "body > div", comment: "Check round 2", text: "A round 2" };
  const saved = await store.respond(sid, {
    actionId: "fresh-mixed-batch",
    responses: [
      { itemId: "comp-b", round: 1, decision: "accept" },
      { itemId: "comp-a", round: 2, decision: "accept", pickr: [currentMark] },
    ],
  });
  assert.equal(saved.result.outcome, "submitted");
  assert.equal(saved.view.items.find((item) => item.itemId === "comp-a").response.decision, "accept");
  assert.equal(saved.view.items.find((item) => item.itemId === "comp-b").response.decision, "accept");
});

test("Stale round refusal in one tab leaves another session's stored pending retry intact for reload", async (t) => {
  const s = await serve(t, await setup(t));
  const madeA = await created(s, componentRequest("fb-stale-tab-a"));
  const madeB = await created(s, componentRequest("fb-pending-tab-b"));
  const sidA = madeA.result.sessionId;
  const sidB = madeB.result.sessionId;
  const respondRouteA = `${API}/sessions/${sidA}/respond`;
  const respondRouteB = `${API}/sessions/${sidB}/respond`;

  let gotStaleA;
  let releaseStaleA;
  const staleHit = new Promise((resolve) => { gotStaleA = resolve; });
  const holdStaleA = new Promise((resolve) => { releaseStaleA = resolve; });
  t.after(() => releaseStaleA?.());

  const pageA = await bootPage(t, s, madeA.path, {
    intercept: async (route, options, reply) => {
      if (options.method === "POST" && route === respondRouteA) {
        assert.equal(reply.status, 409);
        gotStaleA();
        await holdStaleA;
      }
      return reply;
    },
  });

  // Boot tab B before holding tab A so only tab B's request runs while tab A waits.
  let failBOnce = true;
  const pageB = await bootPage(t, s, madeB.path, {
    intercept: async (route, options, reply) => {
      if (options.method === "POST" && route === respondRouteB && failBOnce) {
        failBOnce = false;
        return { ok: true, status: 200, json: async () => ({ malformed: true }) };
      }
      return reply;
    },
  });

  // Advance session A to round 2 on the server while tab A still displays round 1.
  const r1 = await pageA.browser.call(`sessions/${sidA}/respond`, {
    method: "POST",
    body: { actionId: "tab-a-r1", responses: [{ itemId: "banner", round: 1, decision: "another-round", comment: "Revise." }] },
  });
  assert.equal(r1.status, 200, r1.text);
  const r2 = await s.agent(`sessions/${sidA}/round`, {
    method: "POST",
    body: {
      actionId: "tab-a-r2",
      items: [{ itemId: "banner", preview: { format: "html", content: "<!doctype html><div>Banner Round 2</div>" } }],
    },
  });
  assert.equal(r2.status, 200, r2.text);

  // Tab A submits stale round 1; the 409 STALE_ROUND reply is held in flight.
  const staleClick = pageA.clickAndSettle(pageA.doc.querySelector('[data-item="banner"] button[data-a2ui-id="act-accept"]'));
  staleClick.catch(() => {});
  await staleHit;

  // While tab A waits, tab B sends for session B and stores its unconfirmed retry in walkr-compare:pending.
  await pageB.clickAndSettle(pageB.doc.querySelector('[data-item="banner"] button[data-a2ui-id="act-accept"]'));
  const tabBPendingRaw = pageB.dom.window.localStorage.getItem("walkr-compare:pending");
  assert.ok(tabBPendingRaw, "tab B stored its unconfirmed retry");
  const tabBPending = JSON.parse(tabBPendingRaw);
  assert.equal(tabBPending.sessionId, sidB);

  // Share the browser storage state into tab A, then release tab A's STALE_ROUND reply.
  pageA.dom.window.localStorage.setItem("walkr-compare:pending", tabBPendingRaw);
  releaseStaleA();
  await staleClick;

  // Tab A recovers to round 2 and clears its own retry button without deleting tab B's stored pending record.
  assert.equal(pageA.doc.getElementById("resolve").hidden, true);
  assert.equal(pageA.dom.window.localStorage.getItem("walkr-compare:pending"), tabBPendingRaw);

  // Reloading tab B with the surviving pending record retries session B's exact actionId and clears storage on confirm.
  const retriedBodies = [];
  const pageBReloaded = await bootPage(t, s, madeB.path, {
    seedStorage: { "walkr-compare:pending": tabBPendingRaw },
    intercept: async (route, options, reply) => {
      if (options.method === "POST" && route === respondRouteB) retriedBodies.push(JSON.parse(options.body));
      return reply;
    },
  });
  assert.equal(pageBReloaded.doc.getElementById("resolve").hidden, false);
  await pageBReloaded.clickAndSettle(pageBReloaded.doc.getElementById("resolve"));

  assert.deepEqual(retriedBodies, [tabBPending.body]);
  assert.equal(pageBReloaded.dom.window.localStorage.getItem("walkr-compare:pending"), null);
  const viewB = (await s.agent(`sessions/${sidB}`)).json.view;
  assert.equal(viewB.status, "submitted");
  assert.equal(viewB.items[0].response.decision, "accept");
});

// ---- Tiles: the page keeps each item, orders the tiles, and checks the width of a request ----

const tileFrames = `/_walkr/feedback/o/${"a".repeat(64)}`;
const choice = (optionId, extra = {}) => ({ optionId, label: `Label ${optionId}`, summary: `Summary of ${optionId}`, ...extra });

function twelveItemRequest() {
  const decision = (itemId, extra = {}) => ({ itemId, kind: "decision", title: `Decision ${itemId}`, options: [choice(`${itemId}-x`), choice(`${itemId}-y`)], ...extra });
  return {
    actionId: "tiles-twelve",
    workflow: "tile-check",
    title: "Twelve items in all states",
    brief: "Each item stays on the page in each state.",
    layout: "tree",
    items: [
      { itemId: "root", kind: "decision", title: "Root choice", status: "settled", settledAnswer: "Keep the local store" },
      { itemId: "aside", kind: "decision", title: "Set aside", status: "skipped" },
      { itemId: "c-html", kind: "component", title: "Wide table", parentId: "root", preview: { format: "html", content: "<!doctype html><table><tr><td>A</td></tr></table>" } },
      { itemId: "c-md", kind: "component", title: "Notes", preview: { format: "markdown", content: "# Notes\n\n- one\n- two" } },
      decision("d-a", { parentId: "root", branchLabel: "Given the local store" }),
      { itemId: "d-b", kind: "decision", title: "Three options", options: [choice("b-1"), choice("b-2"), choice("b-3")], recommended: "b-2" },
      { itemId: "g-1", kind: "grill", title: "Grill one", parentId: "d-a", options: [choice("g1-x", { expandable: true }), choice("g1-y", { expandable: true })] },
      { itemId: "g-2", kind: "grill", title: "Grill two", parentId: "g-1", options: [choice("g2-x"), choice("g2-y")] },
      decision("d-c"),
      { itemId: "c-txt", kind: "component", title: "Plain text", preview: { format: "text", content: "plain text preview" } },
      decision("d-d"),
      decision("d-e", { parentId: "aside" }),
    ],
  };
}

test("an item is never lost from the page", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const made = await store.create(twelveItemRequest());
  const sid = made.result.sessionId;
  const ids = made.view.items.map((item) => item.itemId).sort();
  assert.equal(ids.length, 12);
  let active = null;
  let step = 0;
  const check = (view) => {
    step += 1;
    const order = tileOrder(view, active);
    active = order.active;
    const placed = [...order.wall, ...order.done];
    assert.deepEqual([...placed].sort(), ids, `step ${step}: each item exactly one time`);
    const layout = layoutMessages(view, order);
    assert.equal(checkA2uiMessages(layout).ok, true, `step ${step}: layout`);
    const slots = layout[0].createSurface.components.filter((c) => c.id.startsWith("slot-")).map((c) => c.id).sort();
    assert.deepEqual(slots, view.items.map((_, idx) => `slot-${idx}`).sort(), `step ${step}: one slot for each item`);
    const surfaces = feedbackSurfaceMessages(view, { frames: tileFrames, activeId: active });
    const itemSurfaces = surfaces.map((msgs) => msgs[0].createSurface?.surfaceId).filter((id) => /^fb-item-\d+$/.test(id ?? "")).sort();
    assert.deepEqual(itemSurfaces, view.items.map((_, idx) => `fb-item-${idx}`).sort(), `step ${step}: one surface for each item`);
    for (const msgs of surfaces) {
      const checked = checkA2uiMessages(msgs);
      assert.equal(checked.ok, true, `step ${step}: ${msgs[0].createSurface?.surfaceId}: ${JSON.stringify(checked.errors ?? checked)}`);
    }
  };
  const answer = async (actionId, responses) => check((await store.respond(sid, { actionId, responses })).view);

  check(made.view);
  await answer("t-1", [{ itemId: "c-html", decision: "accept" }]);
  await answer("t-2", [{ itemId: "d-a", decision: "submit", pick: "d-a-x" }]);
  await answer("t-3", [{ itemId: "c-md", decision: "another-round", comment: "Shorter notes." }]);
  await answer("t-4", [{ itemId: "g-1", decision: "submit", pick: "g1-y" }, { itemId: "g-2", decision: "another-round", comment: "Explain y." }]);
  check((await store.addRound(sid, { actionId: "t-5", items: [{ itemId: "c-md", preview: { format: "markdown", content: "# Notes\n\n- one" } }] })).view);
  await answer("t-6", [{ itemId: "c-md", decision: "accept" }, { itemId: "d-b", decision: "submit", pick: "b-3" }]);
  await answer("t-7", [{ itemId: "c-txt", decision: "accept" }, { itemId: "d-c", decision: "submit", pick: "d-c-y" }, { itemId: "d-d", decision: "submit", pick: "d-d-x" }, { itemId: "d-e", decision: "submit", pick: "d-e-x" }]);
  const last = await store.read(sid);
  assert.equal(tileOrder(last, active).wall.join(), "g-2", "only the item with the agent stays on the wall");
  check(last);
});

test("an item near the byte limit keeps its title, its comment box and its primary button", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  // Wide characters take 3 bytes each, so a valid item can come near the 64 KiB limit of one surface.
  const wide = (count) => "\u754c".repeat(count);
  const surfaceOf = async (pad) => {
    const made = await store.create({
      actionId: `limit-${pad}`,
      workflow: "limit",
      title: "Limit",
      brief: "One item near the byte limit.",
      items: [{
        itemId: "retry",
        kind: "decision",
        title: "Retry budget",
        prompt: "How many retries?",
        summary: wide(80),
        explanation: wide(8000),
        recommended: "two",
        options: [
          { optionId: "one", label: "One retry", explanation: wide(8000) },
          { optionId: "two", label: "Two retries", explanation: wide(pad) },
          { optionId: "three", label: "Three retries", explanation: wide(1000) },
        ],
      }],
    });
    const msgs = itemMessages(made.view, made.view.items[0], 0).messages;
    const components = msgs.flatMap((m) => m.createSurface?.components ?? m.updateComponents?.components ?? []);
    return { msgs, bytes: new TextEncoder().encode(JSON.stringify(msgs)).length, components };
  };
  // The pad puts the full surface over the limit: each added character adds 3 bytes.
  const roomy = await surfaceOf(1000);
  const pad = 1000 + Math.floor((A2UI_LIMITS.bytes - roomy.bytes) / 3) + 1;
  assert.ok(roomy.bytes + (pad - 1000) * 3 > A2UI_LIMITS.bytes, "the full surface would be over the limit");
  const near = await surfaceOf(pad);
  assert.ok(near.bytes <= A2UI_LIMITS.bytes, `${near.bytes} bytes`);
  assert.equal(checkA2uiMessages(near.msgs).ok, true);
  // Find the parts by type and content, not by component ID.
  const has = (what, match) => assert.ok(near.components.some(match), what);
  has("the title", (c) => c.component === "Text" && c.text === "Retry budget");
  has("the whole summary", (c) => c.component === "Text" && c.text === wide(80));
  has("the comment field", (c) => c.component === "TextField");
  has("the primary button", (c) => c.component === "Button" && c.variant === "primary" && c.action?.event?.name === "respond");
});

test("the order after an accept", () => {
  const at = (minute) => `2026-12-05T10:0${minute}:00.000Z`;
  const item = (itemId, response = null, rounds = []) => ({ itemId, kind: "decision", title: itemId, status: "open", response, rounds, options: [choice(`${itemId}-1`), choice(`${itemId}-2`)] });
  const view = (...items) => ({ layout: "list", items });
  const accepted = (minute) => ({ decision: "accept", submittedAt: at(minute) });

  const start = tileOrder(view(item("a"), item("b"), item("c")));
  assert.equal(start.active, "a");
  const afterA = tileOrder(view(item("a", accepted(1)), item("b"), item("c")), start.active);
  assert.equal(afterA.active, "b");
  assert.deepEqual(afterA.wall, ["b", "c"]);
  assert.equal(afterA.done.at(-1), "a");

  // An accept on c while b is active keeps b active; c is the newest Done row.
  const afterC = tileOrder(view(item("a", accepted(1)), item("b"), item("c", accepted(2))), afterA.active);
  assert.equal(afterC.active, "b");
  assert.deepEqual(afterC.done, ["a", "c"]);

  // Another round on b: c is active, and b is the last wall tile.
  const asked = { decision: "another-round", comment: "Again.", submittedAt: at(3) };
  const afterAsk = tileOrder(view(item("a", accepted(1)), item("b", asked), item("c")), afterA.active);
  assert.equal(afterAsk.active, "c");
  assert.deepEqual(afterAsk.wall, ["c", "b"]);

  // The next round of b comes back after the active unit c, not before it.
  const back = tileOrder(view(item("a", accepted(1)), item("b", null, [{ round: 1, response: asked }]), item("c")), afterAsk.active);
  assert.equal(back.active, "c");
  assert.deepEqual(back.wall, ["c", "b"]);
});

test("the width check of a request", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const wide = componentRequest("width-bad");
  wide.items[0].tileWidth = "wide";
  await assert.rejects(() => store.create(wide), (err) => err.code === "INVALID_REQUEST" && /tileWidth/.test(err.message));
  assert.deepEqual(await store.list(), [], "a refused request saves no record");

  const widths = {
    actionId: "width-ok",
    workflow: "tile-check",
    title: "Request widths",
    brief: "Each width is saved.",
    layout: "list",
    items: ["full", "half", "third"].map((tileWidth) => ({ itemId: `w-${tileWidth}`, kind: "decision", title: tileWidth, tileWidth, options: [choice(`${tileWidth}-1`), choice(`${tileWidth}-2`)] })),
  };
  const saved = await store.create(widths);
  assert.deepEqual(saved.view.items.map((item) => item.tileWidth), ["full", "half", "third"]);
  assert.deepEqual((await store.read(saved.result.sessionId)).items.map((item) => item.tileWidth), ["full", "half", "third"]);
  assert.deepEqual(saved.view.items.map(tileWidthOf), ["full", "half", "third"], "the request field wins");
  assert.equal(tileWidthOf({ ...saved.view.items[2], kind: "grill" }), "third", "a grill takes its request tileWidth");

  const plain = await store.create(componentRequest("width-none"));
  const loaded = await store.read(plain.result.sessionId);
  assert.equal(Object.hasOwn(loaded.items[0], "tileWidth"), false, "a record without tileWidth loads");

  // The rule of the page when the request sets no width.
  const component = (format, content) => ({ itemId: "c", kind: "component", title: "C", preview: { format, content } });
  const brief = (count) => ({ itemId: "d", kind: "decision", title: "D", prompt: "Pick one.", options: Array.from({ length: count }, (_, i) => choice(`o${i}`)) });
  assert.equal(tileWidthOf(component("html", "<p>x</p>")), "full");
  assert.equal(tileWidthOf(component("markdown", `# Table\n\n|${" cell |".repeat(14)}`)), "full", "a wide pipe-table row");
  assert.equal(tileWidthOf(component("markdown", "# Table\n\n| a | b |\n| - | - |")), "half", "a short pipe-table row");
  assert.equal(tileWidthOf(component("markdown", "# Short\n\nOne line.")), "half");
  assert.equal(tileWidthOf({ ...brief(2), options: [choice("e1", { expandable: true }), choice("e2", { expandable: true })] }), "full");
  assert.equal(tileWidthOf(brief(2)), "third");
  assert.equal(tileWidthOf(brief(3)), "third");
  assert.equal(tileWidthOf({ ...brief(2), explanation: "More words." }), "half");
  const lone = { layout: "list", items: [brief(2)] };
  const loneLayout = layoutMessages(lone, tileOrder(lone));
  const loneSlot = loneLayout[0].createSurface.components.find((c) => c.id === "slot-0");
  assert.equal(loneSlot["@metadata"].extensions.walkr_tileWidth, "full", "a lone wall tile is full");

  // An explanation-only patch keeps the width of a grill and of a decision with expandable options.
  const rich = await store.create({
    actionId: "width-patch",
    workflow: "tile-check",
    title: "Patch widths",
    brief: "The width holds over a patch.",
    layout: "list",
    items: [
      { itemId: "g", kind: "grill", title: "Grill", options: [choice("g1", { expandable: true }), choice("g2", { expandable: true })] },
      { itemId: "d", kind: "decision", title: "Decision", options: [choice("d1", { expandable: true }), choice("d2", { expandable: true })] },
    ],
  });
  const rsid = rich.result.sessionId;
  const before = rich.view.items.map(tileWidthOf);
  assert.deepEqual(before, ["half", "full"]);
  for (const itemId of ["g", "d"]) {
    const optionIds = [`${itemId}1`, `${itemId}2`];
    await store.requestExpand(rsid, { actionId: `x-${itemId}`, itemId, optionIds });
    await store.patchExpand(rsid, { actionId: `p-${itemId}`, itemId, options: optionIds.map((optionId) => ({ optionId, explanation: "More detail." })) });
  }
  const after = await store.read(rsid);
  assert.equal(after.items.every((item) => item.options.every((opt) => opt.expandable === false && !opt.overview)), true);
  assert.deepEqual(after.items.map(tileWidthOf), before);
});

test("a grilling round from the walkr-grill-me templates gives half-width decision tiles", async (t) => {
  const f = await setup(t);
  const store = new FeedbackStore({ root: f.feedbackRoot });
  const templates = new URL("../skills/walkr-grill-me/templates/", import.meta.url);
  const request = JSON.parse(await fs.readFile(new URL("request.json", templates), "utf8"));
  // As the waiter does (src/planning-wait.js): remove the comments until none is left, then fill each placeholder.
  let overview = await fs.readFile(new URL("overview.html", templates), "utf8"), before;
  do { before = overview; overview = overview.replace(/<!--[\s\S]*?-->/g, ""); } while (overview !== before);
  overview = overview.replace(/{{[\w.]+}}/g, "x");
  const settledForm = request.items.find((item) => item.status === "settled");
  const questionForm = request.items.find((item) => item.status === undefined);
  // The template itself, before the store normalizes it: a half-width decision with a recommended pick.
  assert.deepEqual([questionForm.kind, questionForm.tileWidth, questionForm.actions, questionForm.recommended], ["decision", "half", "submit-revise", "opt-1"]);
  // Each option fills only the overview fields of its own template entry.
  const fill = (form) => form && Object.fromEntries(Object.entries(form).map(([key, value]) => [key, key === "content" ? overview : key === "height" ? 240 : value]));
  const question = (itemId) => ({
    ...questionForm, itemId, parentId: "s-root", branchLabel: "Given the root", title: itemId, prompt: "Choose one",
    options: ["opt-1", "opt-2", "opt-3"].map((optionId, i) => {
      const form = questionForm.options[Math.min(i, questionForm.options.length - 1)];
      return { ...form, optionId, label: `Option ${i + 1}`, summary: "One line", overview: fill(form.overview) };
    }),
  });
  const { previous, ...head } = request;
  const round = {
    ...head, actionId: "wgm-check-r1", title: "Round 1", brief: "Settle three questions.",
    items: [{ ...settledForm, itemId: "s-root", title: "Root", settledAnswer: "Yes", parentId: undefined, branchLabel: undefined },
      ...["q-a", "q-b", "q-c"].map(question)],
  };
  assert.equal(/{{/.test(JSON.stringify(round)), false, "every slot of the templates is filled");
  const saved = await store.create(JSON.parse(JSON.stringify(round)));
  const questions = saved.view.items.filter((item) => item.status === "open");
  assert.deepEqual(questions.map((item) => item.itemId), ["q-a", "q-b", "q-c"]);
  for (const item of questions) {
    assert.equal(tileWidthOf(item), "half", item.itemId);
    assert.equal(item.kind, "decision", item.itemId);
    assert.ok(item.options.every((opt) => opt.overview?.format === "html" && !opt.expandable), `${item.itemId}: each option has its overview`);
  }
});

test("with two columns, the top tile of the second column starts open and a fold by the owner keeps it folded", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const item = (itemId) => ({ itemId, kind: "decision", title: itemId, actions: "submit-revise", recommended: `${itemId}-1`, tileWidth: "half",
    options: [choice(`${itemId}-1`), choice(`${itemId}-2`)] });
  const made = await created(s, { actionId: "two-columns", workflow: "grill-me", title: "Two columns", brief: "Three open items.", layout: "list",
    items: [item("a"), item("b"), item("c"), item("d")] });
  // JSDOM has no layout: the stub gives each wall slot the grid span of a board with two columns, as feedback.css does.
  const prepare = (win) => {
    const base = win.getComputedStyle.bind(win);
    const tracks = { full: 6, half: 3, third: 2 };
    win.getComputedStyle = (node, pseudo) => {
      const style = base(node, pseudo);
      const span = tracks[node?.dataset?.a2uiTileWidth];
      if (!span) return style;
      return new Proxy(style, { get: (target, key) => (key === "gridColumnStart" ? `span ${span}` : (typeof target[key] === "function" ? target[key].bind(target) : target[key])) });
    };
  };
  const page = await bootPage(t, s, made.path, { prepare });
  const { doc } = page;
  const open = (itemId) => doc.querySelector(`[data-item="${itemId}"] button[data-a2ui-id="title"]`)?.getAttribute("aria-expanded") === "true";
  const title = (itemId) => doc.querySelector(`[data-item="${itemId}"] button[data-a2ui-id="title"]`);
  assert.deepEqual(["a", "b", "c", "d"].map(open), [true, true, false, false], "the active tile and the top tile of the second column start open");

  title("b").click();
  assert.equal(open("b"), false, "the owner folds the top tile of the second column");

  doc.querySelector('[data-item="a"] input[type="radio"][value="a-1"]').click();
  await page.clickAndSettle(doc.querySelector('[data-item="a"] button[data-a2ui-id="act-submit"]'));
  assert.equal(open("b"), false, "the folded tile stays folded when it becomes the active tile");
  assert.equal(open("c"), true, "after the answer the next top tile of the second column opens");

  // A fold of a tile that is not a lead holds too: the owner opens d and folds it, then answers b.
  title("d").click();
  assert.equal(open("d"), true, "the owner unfolds a waiting tile");
  title("d").click();
  assert.equal(open("d"), false, "the owner folds it again");
  title("b").click();
  doc.querySelector('[data-item="b"] input[type="radio"][value="b-1"]').click();
  await page.clickAndSettle(doc.querySelector('[data-item="b"] button[data-a2ui-id="act-submit"]'));
  assert.equal(open("c"), true, "c is the active tile");
  assert.equal(open("d"), false, "the folded tile stays folded when it becomes the top tile of the second column");
});

/**
 * JSDOM has no layout. This stub loads `html` into the preview frame of one item and gives it a document of
 * `contentHeight` CSS px: the frame view is as high as the frame (the wrapper height at its zoom), and the document is
 * the higher of the content and the view. It returns the wrapper and a reader of the inner vertical scroll.
 */
function loadFramedPreview(win, itemNode, html, contentHeight) {
  const wrap = itemNode.querySelector('[data-a2ui-id="preview-wrap"]');
  const frame = itemNode.querySelector('[data-a2ui-id="preview-frame"]');
  const zoom = () => (wrap.dataset.zoom === "fit" ? Number(wrap.style.getPropertyValue("--zoom") || 1) : Number.parseFloat(wrap.dataset.zoom) / 100);
  const view = () => Number.parseFloat(frame.style.height) || (Number.parseFloat(wrap.style.height) || 300) / zoom();
  const fdoc = frame.contentDocument;
  fdoc.open();
  fdoc.write(html);
  fdoc.close();
  const root = fdoc.documentElement;
  Object.defineProperty(fdoc, "readyState", { get: () => "complete" });
  Object.defineProperty(root, "scrollHeight", { get: () => Math.max(contentHeight, view()) });
  Object.defineProperty(root, "clientHeight", { get: () => view() });
  Object.defineProperty(frame.contentWindow, "innerHeight", { get: () => view() });
  Object.defineProperty(wrap, "clientWidth", { get: () => 900 });
  frame.dispatchEvent(new win.Event("load"));
  return { wrap, innerScroll: () => root.scrollHeight - root.clientHeight };
}

test("a component preview with fit content gets a frame at the height of its whole document, with no scroll inside", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const body = componentRequest("fit-content");
  body.items[0].preview.fit = "content";
  const made = await created(s, body);
  const { doc, dom } = await bootPage(t, s, made.path);
  const item = doc.querySelector('[data-item="banner"]');
  // Higher than the old frame limit of 1200 px.
  const { wrap, innerScroll } = loadFramedPreview(dom.window, item, "<!doctype html><body><p>Tall status view</p></body>", 2600);
  assert.equal(wrap.style.height, "2600px", "the frame takes the height of the whole document");
  assert.equal(innerScroll(), 0, "the document does not scroll inside the frame");

  item.querySelector('button[data-a2ui-id="preview-z-full"]').click();
  assert.equal(wrap.style.height, "650px", "at 25% the frame takes the height of the document at that zoom");
  assert.equal(innerScroll(), 0, "no scroll inside the frame at 25%");
});

test("a component preview without fit keeps the frame that fills its tile", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s, componentRequest("fill-tile"));
  const { doc, dom } = await bootPage(t, s, made.path);
  const item = doc.querySelector('[data-item="banner"]');
  const { wrap } = loadFramedPreview(dom.window, item, "<!doctype html><body><p>Banner</p></body>", 2600);
  assert.equal(item.closest('[data-a2ui-id^="slot-"]').dataset.fill, "true", "the tile fills the board height");
  assert.equal(wrap.style.height, "", "the frame takes the free height of the tile, not the height of its document");
});

test("Feedback server grants same-origin CSP without scripts to current-round option overviews and keeps archived round overviews opaque", async (t) => {
  const f = await setup(t);
  const s = await serve(t, f);
  const made = await created(s, {
    actionId: "fb-ov-csp-1",
    workflow: "decision-tree",
    title: "Overview CSP scope",
    brief: "Current-round option overviews share origin for height measurement; archived rounds stay opaque.",
    items: [
      {
        itemId: "q-1",
        kind: "decision",
        title: "Pick a path",
        actions: "submit-revise",
        recommended: "opt-1",
        options: [
          { optionId: "opt-1", label: "First", summary: "First path.", overview: { format: "html", content: "<!doctype html><div>Round 1 Option 1</div>" } },
          { optionId: "opt-2", label: "Second", summary: "Second path.", overview: { format: "html", content: "<!doctype html><div>Round 1 Option 2</div>" } },
        ],
      },
    ],
  });
  const sid = made.result.sessionId;
  const browser = await owner(s, made.path);

  const curR1 = await request(s.port, `${browser.frames}/${sid}/q-1/opt-1`);
  assert.equal(curR1.status, 200);
  assert.deepEqual(sandboxTokens(curR1.headers["content-security-policy"]), ["allow-same-origin"]);
  assert.doesNotMatch(curR1.headers["content-security-policy"], /allow-scripts/);
  assert.match(curR1.headers["content-security-policy"], /default-src 'none'/);

  // Ask for another round: once answered, the current overview drops allow-same-origin until a new round opens.
  const rev = await browser.call(`sessions/${sid}/respond`, {
    method: "POST",
    body: { actionId: "resp-ov-1", responses: [{ itemId: "q-1", round: 1, decision: "another-round", pick: "opt-1", comment: "Try another pass." }] },
  });
  assert.equal(rev.status, 200, rev.text);
  const answeredR1 = await request(s.port, `${browser.frames}/${sid}/q-1/opt-1`);
  assert.equal(answeredR1.status, 200);
  assert.deepEqual(sandboxTokens(answeredR1.headers["content-security-policy"]), []);

  // Round 2 moves round 1 to /rounds/1/ (opaque plain sandbox) and opens round 2 (allow-same-origin, no allow-scripts).
  const r2 = await s.agent(`sessions/${sid}/round`, {
    method: "POST",
    body: {
      actionId: "round-ov-2",
      items: [
        {
          itemId: "q-1",
          recommended: "opt-1",
          options: [
            { optionId: "opt-1", label: "First v2", summary: "Updated first.", overview: { format: "html", content: "<!doctype html><div>Round 2 Option 1</div>" } },
            { optionId: "opt-2", label: "Second v2", summary: "Updated second.", overview: { format: "html", content: "<!doctype html><div>Round 2 Option 2</div>" } },
          ],
        },
      ],
    },
  });
  assert.equal(r2.status, 200, r2.text);

  const archivedR1 = await request(s.port, `${browser.frames}/${sid}/q-1/rounds/1/opt-1`);
  assert.equal(archivedR1.status, 200);
  assert.deepEqual(sandboxTokens(archivedR1.headers["content-security-policy"]), []);
  assert.doesNotMatch(archivedR1.headers["content-security-policy"], /allow-scripts/);

  const curR2 = await request(s.port, `${browser.frames}/${sid}/q-1/opt-1`);
  assert.equal(curR2.status, 200);
  assert.deepEqual(sandboxTokens(curR2.headers["content-security-policy"]), ["allow-same-origin"]);
  assert.doesNotMatch(curR2.headers["content-security-policy"], /allow-scripts/);
});

test("normalizeCreate and normalizeRoundContent validate Feedback requests offline", () => {
  const normalized = normalizeCreate({
    actionId: "offline-check-1",
    workflow: "grill-me",
    title: "Offline validation check",
    brief: "Confirm offline validation requires no server or store directory.",
    items: [
      {
        itemId: "status",
        kind: "component",
        title: "Status",
        actions: "accept-only",
        tileWidth: "full",
        preview: { format: "html", content: "<!doctype html><div>Ready</div>" },
      },
      {
        itemId: "call-1",
        kind: "decision",
        title: "Release now?",
        prompt: "Pick one option.",
        actions: "submit-revise",
        recommended: "opt-1",
        tileWidth: "half",
        options: [
          { optionId: "opt-1", label: "Release", summary: "Ship now.", overview: { format: "html", content: "<!doctype html><p>Ship</p>", height: 220 } },
          { optionId: "opt-2", label: "Hold", summary: "Wait.", overview: { format: "html", content: "<!doctype html><p>Hold</p>", height: 220 } },
        ],
      },
    ],
  });
  assert.equal(normalized.items.length, 2);
  assert.equal(tileWidthOf(normalized.items[1]), "half");
  assert.throws(() => normalizeCreate({ actionId: "bad", workflow: "grill-me", title: "Bad", brief: "Empty", items: [] }), { code: "INVALID_REQUEST" });
  const round = normalizeRoundContent(normalized.items[0], { itemId: "status", preview: { format: "html", content: "<!doctype html><div>Updated</div>" } });
  assert.equal(round.preview.format, "html");
});
