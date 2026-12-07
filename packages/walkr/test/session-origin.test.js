import "./no-outer-config.js";
import test from "./posix-only-mode.js";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { createHash, randomBytes } from "node:crypto";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { CompareStore } from "../src/compare-store.js";
import { FeedbackStore } from "../src/feedback-store.js";
import { SERVER_PROTOCOL } from "../src/paths.js";
import { useScratchDir } from "./server-fixtures.js";
import { tmpRoot } from "./tmp-root.js";

const COMPARE_CLI = fileURLToPath(new URL("../src/walkr-compare.js", import.meta.url));
const FEEDBACK_CLI = fileURLToPath(new URL("../src/walkr-feedback.js", import.meta.url));

const compareBody = (actionId, extra = {}) => ({
  actionId,
  workflow: "text-revision",
  title: "Compare origin test",
  brief: "Check origin fields.",
  options: [
    { optionId: "a", label: "Option A", format: "text", content: "First option" },
    { optionId: "b", label: "Option B", format: "text", content: "Second option" },
  ],
  ...extra,
});

const feedbackBody = (actionId, extra = {}) => ({
  actionId,
  workflow: "component-review",
  title: "Feedback origin test",
  brief: "Check origin fields.",
  items: [
    {
      itemId: "one",
      kind: "component",
      title: "Preview",
      preview: { format: "text", content: "Preview text" },
    },
  ],
  ...extra,
});

function runCli(script, args, { cwd, env }) {
  return new Promise((resolve) => {
    const child = spawn(process.execPath, [script, ...args], { cwd, env });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("close", (code) => resolve({ code, stdout, stderr }));
    child.stdin.end();
  });
}

test("stores refuse bad herdr.workspace values and keep valid workspace labels", async (t) => {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-origin-store-"));
  useScratchDir(t, dir);
  const compare = new CompareStore({ root: path.join(dir, "compare") });
  const feedback = new FeedbackStore({ root: path.join(dir, "feedback") });

  const badInputs = [
    { workspace: "bad\nline" },
    { workspace: "bad\ttab" },
    { workspace: "bad\u0000nul" },
    { workspace: "bad\u200bzwsp" },
    { workspace: "bad\u202ebidi" },
    { workspace: "x".repeat(101) },
    { workspace: "" },
    { workspace: " leading" },
    { workspace: "trailing " },
    { workspace: 42 },
    { workspace: null },
    { workspace: ["ws"] },
    { workspace: "ok", extra: "no" },
    "not-an-object",
    null,
  ];

  for (const [index, herdr] of badInputs.entries()) {
    await assert.rejects(
      () => compare.create(compareBody(`bad-cmp-${index}`, { herdr })),
      { code: "INVALID_REQUEST" },
    );
    await assert.rejects(
      () => feedback.create(feedbackBody(`bad-fb-${index}`, { herdr })),
      { code: "INVALID_REQUEST" },
    );
  }

  assert.deepEqual(await compare.list(), []);
  assert.deepEqual(await feedback.list(), []);

  const validLabel = `team space ${"w".repeat(89)}`;
  const cmpMade = await compare.create(compareBody("ok-cmp", {
    repo: { name: "demo-repo", revision: "1234abc" },
    herdr: { workspace: validLabel },
  }));
  const fbMade = await feedback.create(feedbackBody("ok-fb", {
    repo: { name: "demo-repo", revision: "1234abc" },
    herdr: { workspace: validLabel },
  }));

  assert.deepEqual(cmpMade.view.herdr, { workspace: validLabel });
  assert.deepEqual((await compare.list())[0].herdr, { workspace: validLabel });
  assert.deepEqual((await compare.list())[0].repo, { name: "demo-repo", revision: "1234abc" });
  assert.deepEqual(fbMade.view.herdr, { workspace: validLabel });
  assert.deepEqual((await feedback.list())[0].herdr, { workspace: validLabel });
  assert.deepEqual((await feedback.list())[0].repo, { name: "demo-repo", revision: "1234abc" });
});

test("CLIs still create a session when an older local or remote server refuses filled origin fields", async (t) => {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-origin-old-"));
  const stateDir = path.join(dir, "state");
  const compareDir = path.join(dir, "compare");
  const feedbackDir = path.join(dir, "feedback");
  const binDir = path.join(dir, "bin");
  const configDir = path.join(dir, "config");
  await fs.mkdir(stateDir, { mode: 0o700 });
  await fs.mkdir(binDir, { recursive: true });
  await fs.mkdir(path.join(configDir, "tenant-servr"), { recursive: true });
  useScratchDir(t, dir);

  const fakeHc = path.join(binDir, "hc");
  await fs.writeFile(fakeHc, `#!${process.execPath}
process.stdout.write(JSON.stringify({ terminals: [{ address: "t9", where: "demo space / 1" }] }) + "\\n");
`, { mode: 0o755 });

  const token = randomBytes(16).toString("hex");
  const cmpRootId = createHash("sha256").update(compareDir).digest("hex");
  const fbRootId = createHash("sha256").update(feedbackDir).digest("hex");
  const seenCompare = [];
  const seenFeedback = [];
  const cmpId = "20261207T000001Z-000000000001";
  const fbId = "20261207T000002Z-000000000002";

  const server = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const send = (status, value) => {
      res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(value));
    };
    if (req.url === "/health") return send(200, { pid: process.pid, protocol: SERVER_PROTOCOL });
    if (req.url === "/_walkr/compare/api/capabilities") {
      return send(200, { compare: 1, rootId: cmpRootId, schema: "walkr-compare-session", version: 1 });
    }
    if (req.url === "/_walkr/feedback/api/capabilities") {
      return send(200, { feedback: 1, rounds: 1, pickr: 1, rootId: fbRootId, schema: "walkr-feedback-session", version: 1 });
    }
    if (req.url === "/_walkr/compare/api/sessions" && req.method === "POST") {
      const body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
      seenCompare.push(body);
      if (Object.hasOwn(body, "herdr")) {
        return send(400, { error: { code: "INVALID_REQUEST", message: "Expected fields actionId, workflow, title, brief, options and optional clarifications, repo, source, recommended, nextRounds, previous." } });
      }
      return send(200, { result: { sessionId: cmpId, replay: false }, view: { sessionId: cmpId, status: "open" }, path: `/_walkr/compare/g/${"a".repeat(64)}#${cmpId}` });
    }
    if (req.url === "/_walkr/feedback/api/sessions" && req.method === "POST") {
      const body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
      seenFeedback.push(body);
      if (Object.hasOwn(body, "herdr")) {
        return send(400, { error: { code: "INVALID_REQUEST", message: "Expected fields actionId, workflow, title, brief, items and optional layout, clarifications, repo, previous." } });
      }
      return send(200, { result: { sessionId: fbId, replay: false }, view: { sessionId: fbId, status: "open", revision: 1 }, path: `/_walkr/compare/g/${"a".repeat(64)}#${fbId}` });
    }
    send(404, { error: { code: "NOT_FOUND", message: "Unknown route." } });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const port = server.address().port;
  await fs.writeFile(path.join(stateDir, "server.json"), JSON.stringify({ port, pid: process.pid, protocol: SERVER_PROTOCOL, token }), { mode: 0o600 });

  const cmpFile = path.join(dir, "compare.json");
  const fbFile = path.join(dir, "feedback.json");
  await fs.writeFile(cmpFile, JSON.stringify(compareBody("old-local-cmp")));
  await fs.writeFile(fbFile, JSON.stringify(feedbackBody("old-local-fb")));

  const localEnv = {
    ...process.env,
    PATH: `${binDir}:${process.env.PATH}`,
    HC_TERMINAL_ID: "t9",
    HUMAN_REVIEW_STATE_DIR: stateDir,
    HUMAN_REVIEW_COMPARE_ROOT: compareDir,
    HUMAN_REVIEW_FEEDBACK_ROOT: feedbackDir,
    XDG_CONFIG_HOME: configDir,
  };

  const cmpRes = await runCli(COMPARE_CLI, ["--here", "create", cmpFile], { cwd: dir, env: localEnv });
  assert.equal(cmpRes.code, 0, cmpRes.stderr);
  assert.equal(JSON.parse(cmpRes.stdout).sessionId, cmpId);
  assert.deepEqual(seenCompare[0].herdr, { workspace: "demo space" });
  assert.equal(Object.hasOwn(seenCompare.at(-1), "herdr"), false);
  assert.equal(seenCompare.at(-1).actionId, "old-local-cmp");

  const fbRes = await runCli(FEEDBACK_CLI, ["--here", "create", fbFile], { cwd: dir, env: localEnv });
  assert.equal(fbRes.code, 0, fbRes.stderr);
  assert.equal(JSON.parse(fbRes.stdout).sessionId, fbId);
  assert.deepEqual(seenFeedback[0].herdr, { workspace: "demo space" });
  assert.equal(Object.hasOwn(seenFeedback.at(-1), "herdr"), false);
  assert.equal(seenFeedback.at(-1).actionId, "old-local-fb");

  // Remote create against an old host CLI/server that refuses `herdr`.
  const remoteSeen = path.join(dir, "remote-seen.jsonl");
  await fs.writeFile(path.join(configDir, "tenant-servr", "config.json"), JSON.stringify({ remote: "markerhost" }));
  await fs.writeFile(path.join(binDir, "fake-ssh"), `#!${process.execPath}
const fs = require("node:fs");
const body = JSON.parse(fs.readFileSync(0, "utf8"));
fs.appendFileSync(${JSON.stringify(remoteSeen)}, JSON.stringify(body) + "\\n");
if (Object.hasOwn(body, "herdr")) {
  process.stderr.write("Compare INVALID_REQUEST. Expected fields actionId, workflow, title, brief, options and optional clarifications, repo, source, recommended, nextRounds, previous.\\n");
  process.exit(1);
}
process.stdout.write(JSON.stringify({ sessionId: ${JSON.stringify(cmpId)}, replay: false, status: "open", url: "http://127.0.0.1:1/x#${cmpId}" }) + "\\n");
`, { mode: 0o755 });

  const remoteRes = await runCli(COMPARE_CLI, ["create", cmpFile], {
    cwd: dir,
    env: { ...localEnv, SERVR_SSH_COMMAND: `'${path.join(binDir, "fake-ssh")}'` },
  });
  assert.equal(remoteRes.code, 0, remoteRes.stderr);
  assert.equal(JSON.parse(remoteRes.stdout).sessionId, cmpId);
  const attempts = (await fs.readFile(remoteSeen, "utf8")).trim().split("\n").map((line) => JSON.parse(line));
  assert.deepEqual(attempts[0].herdr, { workspace: "demo space" });
  assert.equal(Object.hasOwn(attempts.at(-1), "herdr"), false);
  assert.equal(attempts.at(-1).actionId, "old-local-cmp");
});
