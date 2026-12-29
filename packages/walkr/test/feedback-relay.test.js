import "./no-outer-config.js"; // First: no test reads the servr config of the outer user.
import test from "./posix-only-mode.js";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";
import { request, useScratchDir } from "./server-fixtures.js";
import { cliCall, runRelay } from "../src/feedback-relay.js";
import { mountFeedback } from "../src/feedback.js";
import { FeedbackStore } from "../src/feedback-store.js";
import { hash } from "../src/store-files.js";
import { tmpRoot } from "./tmp-root.js";

const API = "/_walkr/feedback/api";
const proof = (text) => `<!doctype html><html><body><h1 data-part="headline">${text}</h1></body></html>`;

// A queue folder and a private Walkr server that the real commands start. `start` runs the program until `until` is true for an event. After `limitMs` it stops the program and fails.
async function setup(t, plan = {}) {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-relay-"));
  const stateDir = path.join(dir, "state"), queue = path.join(dir, "queue"), root = path.join(dir, "walkr", "feedback");
  await fs.mkdir(stateDir, { mode: 0o700 });
  const scratch = useScratchDir(t, dir, { stateDir });
  const env = { ...process.env, HUMAN_REVIEW_STATE_DIR: stateDir, HUMAN_REVIEW_FEEDBACK_ROOT: root, HUMAN_REVIEW_COMPARE_ROOT: path.join(dir, "walkr", "compare"), HUMAN_REVIEW_IDLE_MS: "0" };
  delete env.HUMAN_REVIEW_HOSTED;
  const cli = cliCall({ env });
  await fs.mkdir(queue);
  await fs.writeFile(path.join(queue, "plan.json"), JSON.stringify({ actionId: "heroes", title: "Heroes", brief: "Compare.", builders: [{ name: "ada", designs: 2 }, { name: "bo", designs: 2 }], ...plan }));
  const drop = async (name, content) => {
    const file = path.join(queue, "in", name);
    await fs.mkdir(path.dirname(file), { recursive: true, mode: 0o700 });
    await fs.writeFile(`${file}.tmp`, content);
    await fs.rename(`${file}.tmp`, file);
  };
  const start = async ({ limitMs, until = () => false, wrap = (next, ...args) => next(...args), onEvent } = {}) => {
    const abort = new AbortController(), events = [];
    let expired = false;
    const limit = limitMs && setTimeout(() => { expired = true; abort.abort(); }, limitMs);
    const done = await runRelay(queue, {
      signal: abort.signal, waitSeconds: 0.1, sleep: async () => {}, call: (...args) => wrap(cli, ...args),
      emit: (event) => { events.push(event); onEvent?.(event); if (until(event, events)) abort.abort(); },
    }).finally(() => clearTimeout(limit));
    assert.ok(!expired, `The relay did not end within ${limitMs} ms.`);
    return { done, events, posted: events.filter((e) => e.event === "posted").map((e) => `${e.builder}${e.design}`) };
  };
  const owner = async (sessionId, operation, body) => {
    const { port } = await scratch.captureServerPid();
    const { path: page } = (await request(port, `${API}/sessions/${sessionId}`, { token: JSON.parse(await fs.readFile(path.join(stateDir, "server.json"), "utf8")).token })).json;
    const token = (await request(port, page.split("#")[0])).text.match(/data-token="([a-f0-9]{64})"/)[1];
    const answer = await request(port, `${API}/sessions/${sessionId}/${operation}`, { method: "POST", token, body });
    assert.equal(answer.status, 200, answer.text);
    return answer.json;
  };
  const box = async (name) => Promise.all((await fs.readdir(path.join(queue, "out", name))).sort().map(async (file) => JSON.parse(await fs.readFile(path.join(queue, "out", name, file), "utf8"))));
  const state = async () => JSON.parse(await fs.readFile(path.join(queue, "state", "state.json"), "utf8"));
  return { queue, root, env, cli, drop, start, owner, box, state, addCleanup: scratch.addCleanup };
}
const ref = (itemId, content, round = 1) => ({ itemId, round, contentSha256: hash(content) });
const posts = (count) => (event, events) => events.filter((e) => e.event === "posted").length === count;

test("the relay posts first designs before second designs; only a failed job lets the others pass, and only it is tried again", async (t) => {
  const q = await setup(t, { builders: [{ name: "ada", designs: 3 }, { name: "bo", designs: 2 }, { name: "cy", designs: 1 }], jobTimeoutSeconds: 4 });
  for (const n of [1, 2, 3]) await q.drop(`ada/${n}.html`, proof(`Ada ${n}`));
  await q.drop("bo/1.html", proof("Bo 1"));
  // The timeout of cy opens the second designs. The refusal of bo opens the thirds.
  const first = await q.start({
    until: posts(4),
    onEvent: (event) => { if (event.event === "posted" && event.builder === "bo") void q.drop("bo/2.html", "<script>1</script>"); },
  });
  // The order inside one group is free.
  assert.deepEqual(first.posted.map((job) => job.at(-1)), ["1", "1", "2", "3"]);
  assert.deepEqual(first.events.filter((e) => e.event === "failed").map((e) => `${e.builder}${e.design}`).sort(), ["bo2", "cy1"]);
  assert.deepEqual(first.done.unposted.map((job) => `${job.builder}${job.design}`).sort(), ["bo2", "cy1"]);
  await q.drop("bo/2.html", proof("Bo 2"));
  await q.drop("cy/1.html", proof("Late"));
  const second = await q.start({ until: posts(2) });
  assert.deepEqual(second.posted, ["cy1", "bo2"]);
});

test("a new start repeats an uncertain post with the same request, and posts and delivers nothing two times", async (t) => {
  const q = await setup(t);
  for (const name of ["ada", "bo"]) for (const n of [1, 2]) await q.drop(`${name}/${n}.html`, proof(`${name} ${n}`));
  const sent = [];
  // The server saves the request, but its answer is lost, and then the renderer is lost.
  const lose = (command) => {
    const abort = { lost: false };
    return { abort, wrap: async (next, name, ...words) => {
      if (abort.lost) throw new Error("The renderer is lost.");
      if (["create", "append"].includes(name)) sent.push(await fs.readFile(words.at(-1), "utf8"));
      const answer = await next(name, ...words);
      if (name === command) { abort.lost = true; throw new Error("The answer is lost."); }
      return answer;
    } };
  };
  for (const command of ["create", "append"]) {
    const { done } = await q.start(lose(command));
    assert.equal(done.reason, "unavailable");
    // A change of the file now must not change the request that the server may have saved.
    await q.drop({ "design-1": "ada/1.html", "design-2": "bo/1.html" }[JSON.parse(sent.at(-1)).items[0].itemId], proof("Changed"));
  }
  const last = await q.start({ until: posts(3), wrap: async (next, name, ...words) => {
    if (name === "append") sent.push(await fs.readFile(words.at(-1), "utf8"));
    return next(name, ...words);
  } });
  assert.equal(sent[0], sent[1]);
  assert.equal(sent[2], sent[3]);
  assert.equal(last.events.find((e) => e.event === "posted").replay, true);
  const { sessions } = await q.cli("list");
  assert.equal(sessions.length, 1);
  const { items } = await q.cli("view", sessions[0].sessionId);
  assert.deepEqual(Object.fromEntries(items.map((item) => [item.itemId, item.preview.content])),
    { "design-1": proof("ada 1"), "design-2": proof("bo 1"), "design-3": proof("ada 2"), "design-4": proof("bo 2") });

  // The renderer is lost after it wrote a delivery file and before it saved the state.
  const before = await q.state();
  const sessionId = sessions[0].sessionId;
  await q.owner(sessionId, "splice", { sessionId, actionId: "ask", kind: "request", target: "all", proof: ref("design-1", proof("ada 1")), comment: "Larger; rm -rf /" });
  await q.start({ until: (e) => e.event === "delivery" && e.for === "bo" });
  await fs.writeFile(path.join(q.queue, "state", "state.json"), JSON.stringify(before));
  const again = await q.start({ wrap: (() => { let turns = 0; return (next, name, ...words) => { if (name === "wait" && ++turns > 2) throw Object.assign(new Error("end"), { code: "NOT_FOUND" }); return next(name, ...words); }; })() });
  assert.deepEqual(again.events.filter((e) => e.event === "delivery"), []);
  for (const name of ["ada", "bo"]) assert.deepEqual((await q.box(name)).map((m) => m.comment), ["Larger; rm -rf /"]);
});

for (const end of ["closed", "archived", "deleted", "full"]) {
  test(`a session that is ${end} stops the relay, names the designs that it did not post, and gets no replacement`, async (t) => {
    const many = end === "full";
    const q = await setup(t, many ? { builders: [{ name: "ada", designs: 12 }] } : {});
    await q.drop("ada/1.html", proof("One"));
    if (!many) await q.drop("bo/1.html", proof("Two"));
    const { done: { sessionId } } = await q.start({ until: posts(many ? 1 : 2) });
    // Saved while no relay runs. The refusal of the waiting design must not hide it.
    const ask = ["closed", "archived"].includes(end);
    if (ask) await q.owner(sessionId, "splice", { sessionId, actionId: "ask", kind: "request", target: "all", proof: ref("design-1", proof("One")), comment: "Larger." });
    if (end === "closed") {
      // A post that never arrived: each new start tries it first.
      await q.drop("ada/2.html", proof("Three"));
      await q.start({ wrap: (next, command, ...words) => { if (command === "append") throw new Error("No server."); return next(command, ...words); } });
      await q.owner(sessionId, "splice", { sessionId, actionId: "pick", kind: "pick", proof: ref("design-1", proof("One")) });
      await q.owner(sessionId, "splice", { sessionId, actionId: "end", kind: "end" });
      const outcome = path.join(q.queue, "outcome.json");
      await fs.writeFile(outcome, JSON.stringify({ actionId: "o", summary: "Done." }));
      await q.cli("outcome", sessionId, outcome);
    } else if (many) {
      const items = Array.from({ length: 11 }, (_, i) => ({ itemId: `design-${i + 2}`, kind: "component", title: "By hand", preview: { format: "html", content: proof(`Hand ${i}`) } }));
      const file = path.join(q.queue, "hand.json");
      await fs.writeFile(file, JSON.stringify({ actionId: "hand", items }));
      await q.cli("append", sessionId, file);
    } else {
      await q.owner(sessionId, "archive", {});
      if (end === "deleted") await q.owner(sessionId, "delete", {});
    }
    await q.drop("ada/2.html", proof("Three"));
    const { done, posted } = await q.start();
    assert.deepEqual([done.reason, posted], [end, []]);
    assert.deepEqual(done.unposted.map((job) => job.itemId).sort(), many ? Array.from({ length: 11 }, (_, i) => `design-${i + 2}`).sort() : ["design-3", "design-4"]);
    if (ask) for (const name of ["ada", "bo"]) assert.equal((await q.box(name)).filter((m) => m.kind === "request").length, 1, name);
    const store = new FeedbackStore({ root: q.root });
    assert.equal((await store.list()).length + (await store.history({ archived: true })).length, end === "deleted" ? 0 : 1);
  });
}

test("the relay moves its revision only after it saved the answers of a ready reply, never to the revision of an append", async (t) => {
  const q = await setup(t);
  await q.drop("ada/1.html", proof("One"));
  await q.drop("bo/1.html", proof("Two"));
  const { done: { sessionId } } = await q.start({ until: posts(2) });
  await q.drop("ada/2.html", proof("Three"));
  const answer = { ...ref("design-1", proof("One")), decision: "another-round", comment: "Shorter." };
  const lost = path.join(q.queue, "out", "ada"), away = path.join(q.queue, "away");
  const { done: broken } = await q.start({
    wrap: async (next, command, ...words) => {
      // The answer arrives just before the append, so the append has the later revision.
      if (command === "append") await q.owner(sessionId, "respond", { sessionId, actionId: "a1", responses: [answer] });
      const reply = await next(command, ...words);
      if (command === "wait" && reply.status === "ready") await fs.rename(lost, away); // The save of the answer fails.
      return reply;
    },
  });
  // The last line of an unexpected error names the answer that did not go over.
  assert.deepEqual([broken.reason, broken.undelivered.map((m) => [m.for, m.kind])], ["error", [["ada", "answer"]]]);
  assert.equal((await q.state()).cursor, 0);
  await fs.rename(away, lost);
  let ready;
  await q.start({
    until: (event) => event.kind === "answer",
    wrap: async (next, command, ...words) => {
      const reply = await next(command, ...words);
      if (reply.status === "ready") ready = reply.revision;
      return reply;
    },
  });
  assert.deepEqual((await q.box("ada")).map((m) => [m.kind, m.comment]), [["answer", "Shorter."]]);
  assert.deepEqual(await q.box("bo"), []);
  assert.equal((await q.state()).cursor, ready);

  // A builder that reads no more: its unread file and each later message go to the coordinator.
  await q.drop("ada/done", "");
  await q.owner(sessionId, "splice", { sessionId, actionId: "late", kind: "request", target: "design", proof: ref("design-1", proof("One")), comment: "Late note." });
  await q.start({ until: (event) => event.kind === "request" });
  assert.deepEqual((await q.box("coordinator")).filter((m) => m.comment).map((m) => [m.late, m.comment]), [
    [["ada"], "Shorter."], [["ada"], "Late note."]]);
});

test("a failure that a full disk kept from its builder goes over at the next start", async (t) => {
  const q = await setup(t);
  await q.drop("ada/1.html", "no proof");
  let disk;
  const { done } = await q.start({ limitMs: 60000, onEvent: (event) => {
    if (event.event === "started") disk = t.mock.method(fs, "link", async () => { throw Object.assign(new Error("no space"), { code: "ENOSPC" }); });
  } });
  disk.mock.restore();
  assert.deepEqual([done.reason, done.undelivered], ["error", [{ for: "ada", kind: "failed", itemId: "design-1" }]]);
  await q.start({ limitMs: 60000, until: (event) => event.event === "delivery" });
  assert.deepEqual((await q.box("ada")).map((m) => [m.kind, m.design]), [["failed", 1]]);
});

test("no file leaves the queue folder through a link", async (t) => {
  const q = await setup(t);
  const outside = path.join(path.dirname(q.queue), "outside");
  await fs.mkdir(outside);
  await fs.mkdir(path.join(q.queue, "out"));
  await fs.symlink(outside, path.join(q.queue, "out", "ada"));
  await assert.rejects(q.start(), { code: "UNSAFE_PATH" });
  assert.deepEqual(await fs.readdir(outside), []);
});

test("a builder name stays out of the renderer state and off the page until the reveal", async (t) => {
  const q = await setup(t, { builders: [{ name: "ada", designs: 1 }, { name: "bo", designs: 1 }] });
  await q.drop("bo/1.html", proof("Two"));
  await q.start({ until: posts(1) });
  await q.drop("ada/1.html", proof("One"));
  await q.start({ until: (event) => event.event === "failed", wrap: async (next, command, ...words) => {
    if (command === "append") throw Object.assign(new Error("Feedback INVALID_REQUEST. The proof of Ada is empty."), { code: "INVALID_REQUEST" });
    return next(command, ...words);
  } });
  const [{ sessionId }] = (await q.cli("list")).sessions;
  const store = new FeedbackStore({ root: q.root });
  const view = await store.read(sessionId);
  const failed = view.relay.progress.jobs.find((job) => job.state === "failed");
  assert.equal(failed.itemId, "design-1");
  await assert.rejects(store.recordProgress(sessionId, { state: "running", jobs: [{ ...failed, reason: "By ADA" }], received: [], read: [] }), { code: "INVALID_REQUEST" });
  const dom = new JSDOM('<div id="work"></div>', { url: "http://localhost" });
  t.after(() => dom.window.close());
  const host = dom.window.document.getElementById("work");
  const ui = mountFeedback(dom.window, host, { pickrAttach: () => ({}), pickrDetach() {}, pickrReadable: () => true, pickrLayout() {}, canSend: () => true });
  ui.render({ view, frames: "/_walkr/feedback/o/aa", locked: false });
  host.querySelector('[data-a2ui-id="thread"]').click();
  assert.ok(host.textContent.includes(failed.reason));
  assert.doesNotMatch(host.textContent, /\bada\b|\bbo\b/i);
  host.querySelector('[data-a2ui-id="reveal"]').click();
  assert.ok(host.querySelector('[data-a2ui-id="label"]').textContent.endsWith("bo"));
  ui.close();
});

test("a pick wakes wait, takes a receipt and no longer waits for the owner", async (t) => {
  const q = await setup(t, { builders: [{ name: "ada", designs: 1 }] });
  await q.drop("ada/1.html", proof("One"));
  const { done: { sessionId } } = await q.start({ until: posts(1) });
  await q.owner(sessionId, "splice", { sessionId, actionId: "p", kind: "pick", proof: ref("design-1", proof("One")) });
  const reply = await q.cli("wait", sessionId, "--timeout", "1", "--after-revision", "0");
  assert.deepEqual([reply.status, reply.choice], ["ready", ref("design-1", proof("One"))]);
  await q.cli("received", sessionId);
  assert.equal((await q.cli("list")).sessions[0].awaitsAgent, true);
  assert.equal((await q.start()).done.reason, "picked");
  assert.equal((await q.box("ada"))[0].picked.itemId, "design-1");
});

test("a relay that waits for the owner longer than the job timeout goes on", async (t) => {
  const q = await setup(t, { builders: [{ name: "ada", designs: 1 }], jobTimeoutSeconds: 0.5 });
  await q.drop("ada/1.html", proof("One"));
  let posted = Infinity;
  const { done } = await q.start({
    onEvent: (event) => { if (event.event === "posted") posted = Date.now(); },
    wrap: async (next, command, ...words) => {
      if (command === "wait" && Date.now() - posted > 1000) {
        posted = Infinity;
        await q.owner(words[0], "splice", { sessionId: words[0], actionId: "p", kind: "pick", proof: ref("design-1", proof("One")) });
      }
      return next(command, ...words);
    },
  });
  assert.equal(done.reason, "picked");
});

test("one of two starts takes the lock of a dead relay, and none takes the lock of a live one", async (t) => {
  const q = await setup(t);
  const relays = new Set();
  // Before the folder goes: end each relay that still runs, and wait for its exit.
  q.addCleanup(() => Promise.all([...relays].filter((child) => child.exitCode === null && child.signalCode === null).map((child) => {
    const ended = once(child, "exit");
    child.kill("SIGKILL");
    return ended;
  })));
  // The real command. The answer is true when its first line says that it runs this queue, and false when it ends with no output. Any other output fails.
  const launch = async () => {
    const child = spawn(process.execPath, [fileURLToPath(new URL("../src/walkr-feedback.js", import.meta.url)), "relay", q.queue], { env: q.env, stdio: ["ignore", "pipe", "ignore"] });
    relays.add(child);
    // "close" comes after the last output, so a relay that prints and ends is not taken for a refusal.
    const line = await Promise.race([once(createInterface({ input: child.stdout }), "line").then(([text]) => text), once(child, "close").then(() => null)]);
    if (line !== null) {
      const { event, queue } = JSON.parse(line);
      assert.deepEqual({ event, queue }, { event: "started", queue: q.queue });
    }
    return { child, runs: line !== null };
  };
  for (let turn = 0; turn < 3; turn += 1) {
    const pair = await Promise.all([launch(), launch()]);
    assert.equal(pair.filter((relay) => relay.runs).length, 1);
    assert.equal((await launch()).runs, false);
    const { child } = pair.find((relay) => relay.runs);
    child.kill("SIGKILL");
    await once(child, "exit");
  }
  // A lock that no program can read is not a dead one.
  const state = path.join(q.queue, "state"), locks = (await fs.readdir(state)).filter((name) => name.startsWith("lock-"));
  for (const name of locks) await fs.writeFile(path.join(state, name), "");
  assert.equal((await launch()).runs, false);
  // Only a regular file proves an end: not a link to one, a FIFO or a folder.
  const top = path.join(state, `lock-${Math.max(...locks.map((name) => Number.parseInt(name.slice(5), 10)))}.json`), ended = path.join(q.queue, "ended.json");
  await fs.writeFile(ended, '{"ended":true}');
  for (const make of [() => fs.symlink(ended, top), () => execFileSync("mkfifo", [top]), () => fs.mkdir(top)]) {
    await fs.rm(top, { recursive: true });
    await make();
    assert.equal((await launch()).runs, false);
  }
  await fs.rm(top, { recursive: true });
  await fs.copyFile(ended, top);
  assert.equal((await launch()).runs, true);
});

test("a damaged or missing state is refused and stays as it is", async (t) => {
  const q = await setup(t);
  await q.drop("ada/1.html", proof("One"));
  await q.start({ until: posts(1) });
  const file = path.join(q.queue, "state", "state.json"), good = await q.state();
  for (const bad of ["null", JSON.stringify({ ...good, deliveries: null }), JSON.stringify({ ...good, sessionId: null }), JSON.stringify({ ...good, plan: null }), null]) {
    if (bad === null) await fs.unlink(file);
    else await fs.writeFile(file, bad);
    await assert.rejects(q.start({ until: () => true }), (error) => error.message.includes(file));
    assert.equal(await fs.readFile(file, "utf8").catch(() => null), bad);
  }
  assert.equal((await q.cli("list")).sessions.length, 1);
});
