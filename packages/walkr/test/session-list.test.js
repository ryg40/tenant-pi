import "./no-outer-config.js"; // First: no test reads the servr config of the outer user.
import test from "./posix-only-mode.js";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";
import { startMirror } from "../mirror/server.js";
import { bootCompare, matchesQuery, sessionRowsHtml } from "../src/compare.js";
import { CompareStore } from "../src/compare-store.js";
import { FeedbackStore } from "../src/feedback-store.js";
import { listen, request, useScratchDir } from "./server-fixtures.js";
import { tmpRoot } from "./tmp-root.js";

// The session list with many sessions: 20 rows, Load more, the search over all sessions, and archive, restore and
// delete in both stores, on their routes and in the page.

const run = promisify(execFile);
const MODES = {
  compare: {
    Store: CompareStore, api: "/_walkr/compare/api", cli: fileURLToPath(new URL("../src/walkr-compare.js", import.meta.url)),
    answer: ["submit", { actionId: "answer", pick: "a" }],
    body: (n, title = `Compare session ${n}`) => ({ actionId: `c-${n}`, workflow: "text-options", title, brief: "Two options.", repo: { name: "demo-repo" },
      options: [{ optionId: "a", label: "A", format: "text", content: "A" }, { optionId: "b", label: "B", format: "text", content: "B" }] }),
  },
  feedback: {
    Store: FeedbackStore, api: "/_walkr/feedback/api", cli: fileURLToPath(new URL("../src/walkr-feedback.js", import.meta.url)),
    answer: ["respond", { actionId: "answer", responses: [{ itemId: "one", decision: "accept" }] }],
    body: (n, title = `Feedback session ${n}`) => ({ actionId: `f-${n}`, workflow: "component-review", title, brief: "One part.",
      items: [{ itemId: "one", kind: "component", title: "One", preview: { format: "text", content: "One" } }] }),
  },
};

async function setup(t) {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-list-"));
  const stateDir = path.join(dir, "state");
  await fs.mkdir(stateDir, { mode: 0o700 });
  const f = { ...useScratchDir(t, dir, { stateDir }), root: path.join(dir, "walkr", "compare"), feedbackRoot: path.join(dir, "walkr", "feedback") };
  return { ...f, stores: { compare: new CompareStore({ root: f.root }), feedback: new FeedbackStore({ root: f.feedbackRoot }) } };
}

async function serve(t, f) {
  const s = await listen(t, f);
  const pagePath = (await s.api("/_walkr/compare/api/page")).json.path;
  const html = (await request(s.port, pagePath)).text;
  const token = /data-token="([a-f0-9]{64})"/.exec(html)[1];
  const post = (mode, id, op, options = {}) => request(s.port, `${MODES[mode].api}/sessions/${id}/${op}`, { token, method: "POST", body: {}, ...options });
  return { ...s, agentToken: s.token, pagePath, html, token, post };
}

const exists = (file) => fs.stat(file).then(() => true, () => false);

test("Shared store logic: archive and delete with a write of the agent at the same time leave one clear state", async (t) => {
  const root = path.join((await setup(t)).dir, "store");
  const store = new CompareStore({ root });
  const id = (await store.create(MODES.compare.body(1))).view.sessionId;
  await Promise.all([store.markSeen(id), store.archive(id)]);
  assert.ok((await store.read(id)).seenAt);
  const [, late] = await Promise.allSettled([store.remove(id), store.markSeen(id)]);
  assert.equal(late.reason?.code, "NOT_FOUND");
  assert.deepEqual([await fs.readdir(path.join(root, "sessions")), await fs.readdir(path.join(root, "archive"))], [[], []]);
});

test("Shared store logic: a path that is not private, a second copy and a blocked folder change nothing", async (t) => {
  const root = path.join((await setup(t)).dir, "store");
  const store = new CompareStore({ root });
  const id = (await store.create(MODES.compare.body(1))).view.sessionId;
  const listed = path.join(root, "sessions", id), archive = path.join(root, "archive");

  await fs.mkdir(archive, { mode: 0o755 });
  await fs.chmod(archive, 0o755);
  await assert.rejects(store.archive(id), { code: "UNSAFE_PATH" });
  await fs.chmod(archive, 0o700);

  const bytes = await fs.readFile(path.join(listed, "session.json"));
  await fs.cp(listed, path.join(archive, id), { recursive: true });
  await fs.chmod(path.join(archive, id), 0o700);
  await assert.rejects(store.archive(id), { code: "RECOVERY_REQUIRED" });
  await assert.rejects(store.restore(id), { code: "RECOVERY_REQUIRED" });
  await assert.rejects(store.remove(id), { code: "RECOVERY_REQUIRED" });
  assert.deepEqual(await fs.readFile(path.join(listed, "session.json")), bytes);
  assert.deepEqual(await fs.readFile(path.join(archive, id, "session.json")), bytes);
  await fs.rm(path.join(archive, id), { recursive: true });

  if (process.getuid() !== 0) {
    await fs.chmod(path.join(root, "sessions"), 0o500);
    await assert.rejects(store.archive(id), { code: "UNSAFE_PATH" });
    await fs.chmod(path.join(root, "sessions"), 0o700);
  }
  assert.equal((await store.list()).length, 1);

  // A folder that an earlier delete could not remove goes with the next delete.
  const left = path.join(archive, ".deleted-20260101T000000Z-000000000000");
  await fs.mkdir(left);
  await store.archive(id);
  assert.deepEqual((await store.history({ archived: true })).map((item) => item.sessionId), [id]);
  await store.remove(id);
  assert.equal(await exists(left), false);
});

async function archivedFeedback(t) {
  const { stores: { feedback: store } } = await setup(t);
  const id = (await store.create(MODES.feedback.body(1))).view.sessionId;
  await store.respond(id, { actionId: "answer", responses: [{ itemId: "one", decision: "another-round", comment: "Change the preview." }] });
  await store.archive(id);
  const round = { actionId: "next", items: [{ itemId: "one", preview: { format: "text", content: "Revised" } }] };
  return { store, id, round, listed: path.join(store.root, "sessions", id), archived: path.join(store.root, "archive", id) };
}

test("a new Feedback round puts an archived session back in the list", async (t) => {
  const { store, id, round, listed, archived } = await archivedFeedback(t);
  await store.addRound(id, round);
  const record = JSON.parse(await fs.readFile(path.join(listed, "session.json"), "utf8"));
  assert.equal(record.round, 2);
  assert.equal(record.items[0].preview.content, round.items[0].preview.content);
  await assert.rejects(fs.stat(archived), { code: "ENOENT" });
  assert.deepEqual((await store.list()).map((item) => item.sessionId), [id]);
});

test("a replay of a Feedback round finishes a failed move out of the archive", async (t) => {
  const { store, id, round, listed, archived } = await archivedFeedback(t);
  // A nonempty folder without a record blocks the move, also when the test runs as root.
  await fs.mkdir(listed, { mode: 0o700 });
  await fs.writeFile(path.join(listed, "block"), "keep");
  await assert.rejects(store.addRound(id, round), { code: "WRITE_FAILED" });
  await fs.rename(listed, path.join(store.root, "blocked"));

  assert.equal((await store.addRound(id, round)).result.replay, true);
  assert.equal((await store.read(id)).round, 2);
  await assert.rejects(fs.stat(archived), { code: "ENOENT" });
  assert.deepEqual((await store.list()).map((item) => item.sessionId), [id]);
});

for (const [mode, { Store, body }] of Object.entries(MODES)) {
  test(`${mode} store: archive and restore move the record unchanged, and delete removes it for good`, async (t) => {
    const root = path.join((await setup(t)).dir, "store");
    const store = new Store({ root });
    const first = (await store.create(body(1))).view.sessionId, second = (await store.create(body(2))).view.sessionId;
    const listed = path.join(root, "sessions", first), archived = path.join(root, "archive", first);
    const bytes = await fs.readFile(path.join(listed, "session.json"));

    await assert.rejects(store.remove(first), { code: "INVALID_TRANSITION" });
    assert.deepEqual(await store.archive(first), { result: { archived: true, replay: false } });
    assert.deepEqual(await store.archive(first), { result: { archived: true, replay: true } });
    assert.equal(await exists(listed), false);
    assert.deepEqual(await fs.readFile(path.join(archived, "session.json")), bytes);
    assert.equal((await fs.stat(path.join(root, "archive"))).mode & 0o777, 0o700);
    assert.deepEqual((await store.list()).map((item) => item.sessionId), [second]);
    assert.deepEqual((await store.history()).map((item) => item.sessionId), [second]);
    assert.deepEqual((await store.history({ archived: true })).map((item) => item.sessionId), [first]);

    // The agent still reaches an archived session, and a repeated create finds it and makes no second one.
    assert.equal((await store.read(first)).title, body(1).title);
    assert.deepEqual((await store.create(body(1))).result, { sessionId: first, replay: true });
    await store.markSeen(first);
    assert.equal(await exists(listed), false, "a write keeps the session in the archive");

    assert.deepEqual(await store.restore(first), { result: { archived: false, replay: false } });
    assert.equal((await store.restore(first)).result.replay, true);
    assert.deepEqual((await store.list()).map((item) => item.sessionId), [first, second].sort());

    await store.archive(first);
    await store.archive(second);
    const backup = path.join(root, "archive", ".deleted-backup");
    await fs.mkdir(backup);
    await fs.writeFile(path.join(backup, "notes"), "keep");
    assert.deepEqual(await store.remove(first), { result: { deleted: true, sessionId: first } });
    assert.equal(await exists(archived), false);
    assert.deepEqual((await store.history({ archived: true })).map((item) => item.sessionId), [second]);
    assert.equal(await fs.readFile(path.join(backup, "notes"), "utf8"), "keep");
    for (const call of [() => store.read(first), () => store.markSeen(first), () => store.archive(first), () => store.restore(first), () => store.remove(first)]) {
      await assert.rejects(call, { code: "NOT_FOUND" });
    }
    assert.equal(await exists(listed), false);
    assert.throws(() => store.archive("../x"), { code: "INVALID_ID" });
  });

  test(`${mode} routes: only the page credential archives, restores and deletes, by POST and with the request guards`, async (t) => {
    const f = await setup(t);
    const s = await serve(t, f);
    const id = (await f.stores[mode].create(body(1))).view.sessionId;
    for (const op of ["archive", "restore", "delete"]) {
      const agent = await s.post(mode, id, op, { token: s.agentToken });
      assert.deepEqual([agent.status, agent.json.error.code], [403, "FORBIDDEN"], op);
      assert.equal((await s.post(mode, id, op, { token: "0".repeat(64) })).status, 401, op);
      assert.equal((await s.post(mode, id, op, { method: "GET", body: undefined })).status, 405, op);
      assert.equal((await s.post(mode, id, op, { body: { force: true } })).status, 400, op);
      // Through a local front (a Host of another port), a page of another origin cannot write.
      assert.equal((await s.post(mode, id, op, { headers: { host: "127.0.0.1:1", origin: "http://localhost:2" } })).status, 403, op);
      assert.equal((await s.post(mode, "20260101T000000Z-000000000000", op)).status, 404, op);
    }
    assert.equal((await s.post(mode, id, "delete")).status, 409, "a listed session needs the archive first");
    const rows = async (route) => (await request(s.port, `/_walkr/compare/api/${route}`, { token: s.token })).json.rows.map((row) => row.ref);
    assert.deepEqual([await rows("history"), await rows("archive")], [[id], []]);
    assert.equal((await s.post(mode, id, "archive")).status, 200);
    assert.deepEqual([await rows("history"), await rows("archive")], [[], [id]]);
    const [op, answer] = MODES[mode].answer;
    assert.equal((await s.post(mode, id, op, { body: answer })).status, 200, "the owner can still answer an archived session");
    assert.equal((await s.post(mode, id, "restore")).status, 200);
    assert.deepEqual(await rows("history"), [id]);
    await s.post(mode, id, "archive");
    assert.equal((await s.post(mode, id, "delete")).status, 200);
    const gone = await request(s.port, `${MODES[mode].api}/sessions/${id}`, { token: s.token });
    assert.deepEqual([gone.status, gone.json.error.code], [404, "NOT_FOUND"]);
    assert.deepEqual([await rows("history"), await rows("archive")], [[], []]);
  });

  test(`${mode} command: the wait of a deleted session ends with exit 1 and a clear text, and makes no session`, async (t) => {
    const f = await setup(t);
    const env = { ...process.env, HUMAN_REVIEW_STATE_DIR: f.stateDir, HUMAN_REVIEW_COMPARE_ROOT: f.root, HUMAN_REVIEW_FEEDBACK_ROOT: f.feedbackRoot };
    delete env.HUMAN_REVIEW_HOSTED;
    const cli = (...words) => run(process.execPath, [MODES[mode].cli, "--here", ...words], { env, timeout: 20000 });
    const file = path.join(f.dir, "create.json");
    await fs.writeFile(file, JSON.stringify(body(1)));
    const made = JSON.parse((await cli("create", file)).stdout);
    const { port } = await f.captureServerPid();
    const token = /data-token="([a-f0-9]{64})"/.exec((await request(port, new URL(made.url).pathname)).text)[1];
    const post = (op) => request(port, `${MODES[mode].api}/sessions/${made.sessionId}/${op}`, { token, method: "POST", body: {} });
    assert.equal((await post("archive")).status, 200);
    assert.equal(JSON.parse((await cli("wait", made.sessionId, "--timeout", "0.1")).stdout).status, "timeout", "an archived session can still be waited for");
    assert.deepEqual(JSON.parse((await cli("list")).stdout).sessions, []);
    const waiting = cli("wait", made.sessionId, "--timeout", "15").then(() => null, (error) => error);
    assert.equal((await post("delete")).status, 200);
    const ended = await waiting;
    assert.equal(ended.code, 1);
    assert.match(ended.stderr, /\bNOT_FOUND\b/);
    const root = mode === "compare" ? f.root : f.feedbackRoot;
    assert.deepEqual([await fs.readdir(path.join(root, "sessions")), await fs.readdir(path.join(root, "archive"))], [[], []]);
  });
}

test("the mirror lists the archive of its root and marks the page read-only", async (t) => {
  const f = await setup(t);
  const id = (await f.stores.compare.create(MODES.compare.body(1))).view.sessionId;
  const mirror = await startMirror({ root: f.root });
  f.addCleanup(mirror.close);
  const pagePath = (await request(mirror.port, "/")).headers.location;
  const token = /data-token="([a-f0-9]{64})"/.exec((await request(mirror.port, pagePath)).text)[1];
  const answer = (await request(mirror.port, "/_walkr/compare/api/history", { token })).json;
  assert.deepEqual([answer.rows.length, answer.readOnly], [1, true]);
  for (const op of ["archive", "restore", "delete"]) {
    assert.equal((await request(mirror.port, `/_walkr/compare/api/sessions/${id}/${op}`, { token, method: "POST", body: {} })).status, 403, op);
  }
});

test("the search matches the title, the origin, the workflow and the session ID in any case, each word of it", () => {
  const item = { ref: "20261208T100000Z-abcdef012345", title: "Queue Options", workflow: "cfn-options", repo: { name: "Order-App" }, herdr: { workspace: "Space Nine" } };
  for (const query of ["", "  ", "queue", "ORDER-app", "cfn", "ABCDEF", "nine", "queue nine"]) assert.equal(matchesQuery(item, query), true, query);
  for (const query of ["missing", "queue missing"]) assert.equal(matchesQuery(item, query), false, query);
  assert.equal(matchesQuery({ ref: "unreadable", title: "Broken" }, "order"), false);
});

test("the drawn rows escape the title in the controls, and a row of no session has none", () => {
  const html = sessionRowsHtml([{ ref: "20261208T100000Z-abcdef012345", type: "compare", title: '"><img src=x>', status: "open" },
    { ref: "unreadable", type: "compare", title: "The Compare root is not readable", state: "Not readable", error: "X" }]);
  assert.doesNotMatch(html, /<img/);
  assert.equal(html.match(/data-act="archive"/g).length, 1);
  assert.doesNotMatch(sessionRowsHtml([{ ref: "20261208T100000Z-abcdef012345", type: "compare", title: "x", status: "open" }], null, { readOnly: true }), /data-act/);
});

/** 45 sessions, Compare and Feedback in turn. Number 1 is the oldest. The IDs of one second have no order, so the test takes the order of the page. */
async function page45(t, { hash = null } = {}) {
  const f = await setup(t);
  for (let n = 1; n <= 45; n += 1) {
    const mode = n % 2 ? "compare" : "feedback";
    await f.stores[mode].create(MODES[mode].body(n, n === 2 ? "Needle in the stack" : undefined));
  }
  const s = await serve(t, f);
  const all = (await request(s.port, "/_walkr/compare/api/history", { token: s.token })).json.rows;
  const dom = new JSDOM(s.html, { url: `http://127.0.0.1:${s.port}${s.pagePath}${hash ? `#${hash(all)}` : ""}`, pretendToBeVisual: true });
  f.addCleanup(() => dom.window.close());
  const fetchImpl = async (route, options = {}) => {
    const answer = await request(s.port, route, { method: options.method, headers: options.headers, rawBody: options.body });
    return { ok: answer.status === 200, status: answer.status, json: async () => answer.json };
  };
  const app = bootCompare(dom.window, { fetch: fetchImpl, refreshMs: 60000 });
  f.addCleanup(() => app.close());
  await app.ready;
  const doc = dom.window.document, $ = (id) => doc.getElementById(id);
  const until = async (check, what) => {
    const deadline = Date.now() + 20_000;
    while (!(await check())) {
      if (Date.now() >= deadline) assert.fail(`Timed out: ${what}`);
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
  };
  const search = (text) => { $("search").value = text; $("search").dispatchEvent(new dom.window.Event("input")); };
  const rows = () => [...$("sessions").children];
  const row = (ref) => rows().find((li) => li.querySelector("button").dataset.session === ref);
  const act = (ref, name) => row(ref).querySelector(`[data-act="${name}"]`);
  return { f, s, all, app, doc, $, until, search, rows, row, act, window: dom.window };
}

test("the list puts sessions that wait for the owner first, newest first in each group", async (t) => {
  const f = await setup(t);
  const waiting = [], others = [];
  t.mock.timers.enable({ apis: ["Date"], now: Date.UTC(2026, 0, 1) });
  for (let n = 1; n <= 24; n += 1) {
    t.mock.timers.tick(1000);
    const mode = n % 2 ? "feedback" : "compare";
    const store = f.stores[mode], { body, answer } = MODES[mode];
    const { view } = await store.create(body(n));
    if (n === 1 || n === 12) waiting.unshift(view.sessionId);
    else {
      await store[answer[0]](view.sessionId, answer[1]);
      others.unshift(view.sessionId);
    }
  }
  const s = await serve(t, f);
  const { rows } = (await s.api("/_walkr/compare/api/history")).json;
  assert.deepEqual(rows.map((row) => row.ref), [...waiting, ...others]);
});

test("the page draws 20 rows, Load more adds 20, and the search and the filter read all sessions", async (t) => {
  const p = await page45(t);
  assert.deepEqual([p.rows().length, p.$("more").hidden], [20, false]);
  assert.match(p.$("rowCount").textContent, /^20 of 45\b/);
  assert.match(p.$("waitCount").textContent, /^45\b/, "the count covers the rows that are not drawn");
  p.$("more").click();
  assert.deepEqual([p.rows().length, p.$("more").hidden], [40, false]);
  await p.app.load();
  assert.equal(p.rows().length, 40, "a poll keeps the loaded rows");
  p.$("more").click();
  assert.deepEqual([p.rows().length, p.$("more").hidden], [45, true]);
  await p.until(() => p.doc.activeElement === p.rows()[40].querySelector("button"), "the focus on the first new row");

  p.search("nEEdle");
  assert.deepEqual([p.rows().length, p.$("more").hidden], [1, true]);
  p.search("compare session");
  assert.match(p.$("rowCount").textContent, /^20 of 23\b/);
  p.$("typeFilter").value = "feedback:component-review";
  p.$("typeFilter").dispatchEvent(new p.window.Event("change"));
  assert.deepEqual([p.rows().length, p.$("empty").hidden, p.$("guide").hidden], [0, false, true]);
  p.search("");
  assert.match(p.$("rowCount").textContent, /^20 of 22\b/);
});

test("a poll that changes nothing keeps the row nodes, and a change keeps the focus", async (t) => {
  const p = await page45(t);
  const [first, second] = p.rows();
  const ref = second.querySelector("button").dataset.session;
  p.act(ref, "archive").focus();
  await p.app.load();
  assert.equal(p.rows()[0], first);
  assert.equal(p.doc.activeElement, p.act(ref, "archive"));
  const mode = p.all[0].type;
  await p.f.stores[mode].markSeen(p.all[0].ref);
  await p.app.load();
  assert.equal(p.doc.activeElement, p.act(ref, "archive"));
});

test("archive, restore and delete in the page, with a question for an open session and for each delete", async (t) => {
  const p = await page45(t);
  for (const mode of ["compare", "feedback"]) {
    const { ref, title } = p.all.find((item) => item.type === mode);
    p.act(ref, "archive").click();
    assert.match(p.row(ref).querySelector(".cmp-row-question").textContent, /\bagent\b/i);
    await p.until(() => p.doc.activeElement === p.act(ref, "cancel"), "the focus on Cancel");
    p.doc.activeElement.dispatchEvent(new p.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    assert.equal(p.row(ref).querySelector(".cmp-row-question"), null, "Escape cancels");
    assert.ok((await p.f.stores[mode].list()).some((item) => item.sessionId === ref));

    p.act(ref, "archive").click();
    p.act(ref, "confirm").click();
    await p.until(() => !p.row(ref) && /^44\b/.test(p.$("waitCount").textContent), "the archived row to leave");
    await p.until(() => p.$("sessions").contains(p.doc.activeElement), "the focus on the next row");

    p.$("listArchived").click();
    await p.until(() => p.row(ref), "the archive");
    assert.deepEqual([p.rows().length, p.$("listArchived").getAttribute("aria-pressed")], [1, "true"]);
    p.act(ref, "restore").click();
    await p.until(() => !p.row(ref), "the restored row to leave the archive");
    assert.equal(p.$("empty").hidden, false);
    assert.match(p.$("waitCount").textContent, /^45\b/);

    await p.f.stores[mode].archive(ref);
    await p.app.load();
    p.row(ref).querySelector("button").click();
    await p.until(() => p.$("title").textContent === title, "the archived session to open");
    p.act(ref, "delete").click();
    assert.ok(p.row(ref).querySelector(".cmp-row-question").textContent.includes(title));
    p.act(ref, "confirm").click();
    await p.until(() => !p.row(ref), "the deleted row to leave");
    assert.deepEqual([p.window.location.hash, p.$("alert").hidden], ["", true]);
    await assert.rejects(p.f.stores[mode].read(ref), { code: "NOT_FOUND" });

    await p.f.stores[mode].create(MODES[mode].body(`again-${mode}`));
    p.$("listActive").click();
    await p.until(() => /^45\b/.test(p.$("waitCount").textContent), "the list again");
  }
});

test("a direct link opens a session that is not among the drawn rows, also an archived one; a refused action shows its reason", async (t) => {
  const p = await page45(t, { hash: (all) => all[44].ref });
  assert.equal(p.row(p.all[44].ref), undefined);
  assert.equal(p.$("title").textContent, p.all[44].title);
  await p.f.stores[p.all[44].type].archive(p.all[44].ref);
  await p.app.load();
  assert.deepEqual([p.$("title").textContent, p.$("alert").hidden], [p.all[44].title, true]);
  assert.match(p.$("rowCount").textContent, /^20 of 44\b/);

  const { ref, type } = p.all[0];
  p.act(ref, "archive").click();
  await p.f.stores[type].archive(ref);
  await p.f.stores[type].remove(ref);
  p.act(ref, "confirm").click();
  await p.until(() => !p.$("alert").hidden, "the reason");
  await p.until(() => !p.row(ref), "the list that the server has now");
});
