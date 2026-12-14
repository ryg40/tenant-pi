import test from "node:test";
import assert from "node:assert/strict";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { fauxAssistantMessage, fauxToolCall } from "@earendil-works/pi-ai/providers/faux";
import extension, { ENV, PANE_ENV } from "../extensions/settled-compact/index.ts";

type Handler = (event: unknown, ctx: unknown) => unknown;

function load(setting: string | undefined, tokens: () => number | null, pane?: string) {
  const handlers = new Map<string, Handler>();
  const pi = {
    on: (name: string, handler: Handler) => { handlers.set(name, handler); },
    getSettings: () => ({ compaction: { keepRecentTokens: 200 } }),
  } as unknown as ExtensionAPI;
  const env = { [ENV]: setting, [PANE_ENV]: pane, TENANTEXT_LIMITS_MODEL: pane && "first/astra" };
  const previous = Object.keys(env).map(key => [key, process.env[key]] as const);
  function set(key: string, value?: string) {
    if (value === undefined) delete process.env[key]; else process.env[key] = value;
  }
  for (const [key, value] of Object.entries(env)) set(key, value);
  try { extension(pi); } finally { for (const [key, value] of previous) set(key, value); }
  let compactions = 0;
  const ctx = {
    mode: "tui", hasUI: false, signal: new AbortController().signal,
    model: { provider: "first", id: "astra" },
    modelRegistry: { streamSimple: (_model: unknown, _context: unknown) => ({ result: async () => fauxAssistantMessage("checkpoint") }) },
    sessionManager: { getEntry: (id: string) => ({ id }) },
    getContextUsage: () => ({ tokens: tokens(), contextWindow: 1_000_000, percent: null }),
    compact: () => { compactions++; },
  };
  const emit = (name: string, event: object = {}) => handlers.get(name)?.({ type: name, ...event }, ctx);
  return { ctx, emit, compactions: () => compactions };
}

const message = fauxAssistantMessage(fauxToolCall("read", {}));
const turn = {
  message, messageEntryId: "call", outcome: "completed", entries: [],
  context: { contextEntries: [
    { sourceEntry: { id: "prior" }, messages: [{ role: "compactionSummary", summary: "prior-checkpoint" }] },
    { sourceEntry: { id: "older" }, messages: [{ role: "user", content: "start" }] },
    { sourceEntry: { id: "reply" }, messages: [fauxAssistantMessage("ready")] },
    { sourceEntry: { id: "task" }, messages: [{ role: "user", content: "work".repeat(400) }] },
    { sourceEntry: { id: "call" }, messages: [message] },
    { sourceEntry: { id: "result" }, messages: [{ role: "toolResult", content: [{ type: "text", text: "ok" }] }] },
  ] },
};

test("a pane limit compacts at the completed tool boundary only for its model", async () => {
  let tokens = 324_999;
  const run = load(undefined, () => tokens, "325000");
  assert.equal(await run.emit("turn_end", turn), undefined);
  tokens++;
  for (const outcome of ["aborted", "error"]) {
    assert.equal(await run.emit("turn_end", { ...turn, outcome }), undefined);
  }
  run.ctx.model.provider = "second";
  assert.equal(await run.emit("turn_end", turn), undefined);
  run.emit("agent_end");
  run.emit("agent_settled");
  assert.equal(run.compactions(), 0);
  run.ctx.model.provider = "first";
  let request: unknown;
  run.ctx.modelRegistry.streamSimple = (_, context) => {
    request = context;
    return { result: async () => fauxAssistantMessage("updated") };
  };
  const result = await run.emit("turn_end", turn) as { entries: { type: string; firstKeptEntryId: string }[] };
  assert.equal(result.entries.find(entry => entry.type === "compaction")?.firstKeptEntryId, "task");
  assert.ok(JSON.stringify(request).includes("prior-checkpoint"));
  assert.equal(run.compactions(), 0);
});

test("a provider abort with partial text leaves the history intact even with a live signal", async () => {
  const run = load(undefined, () => 325_000, "325000");
  run.ctx.modelRegistry.streamSimple = () => ({
    result: async () => fauxAssistantMessage("partial", { stopReason: "aborted" }),
  });
  assert.equal(await run.emit("turn_end", turn), undefined);
});

test("a failed summary defers the next boundary attempt until the run settles", async () => {
  const run = load(undefined, () => 325_000, "325000");
  const resume = run.ctx.modelRegistry.streamSimple;
  run.ctx.modelRegistry.streamSimple = () => { throw new Error("unavailable"); };
  assert.equal(await run.emit("turn_end", turn), undefined);
  let requested = false;
  run.ctx.modelRegistry.streamSimple = (...args) => { requested = true; return resume(...args); };
  assert.equal(await run.emit("turn_end", turn), undefined);
  assert.equal(requested, false);
  run.emit("agent_settled");
  assert.ok(await run.emit("turn_end", turn));
});

test("over the threshold at turn_end compacts one time, only when the run settles", () => {
  const run = load(undefined, () => 450_000);
  run.emit("turn_end");
  run.emit("agent_end");
  assert.equal(run.compactions(), 0);
  run.emit("agent_settled", { aborted: false });
  assert.equal(run.compactions(), 1);
});

test("the default threshold is 400,000 tokens", () => {
  for (const [tokens, expected] of [[399_999, 0], [400_000, 1]]) {
    const run = load(undefined, () => tokens);
    run.emit("turn_end");
    run.emit("agent_end");
    run.emit("agent_settled", { aborted: false });
    assert.equal(run.compactions(), expected);
  }
});

test("a stale count after a compaction does not compact again", () => {
  const run = load("2000", () => 5000);
  run.emit("turn_end");
  run.emit("session_before_compact");
  run.emit("session_compact");
  run.emit("agent_end");
  run.emit("agent_settled", { aborted: false });
  assert.equal(run.compactions(), 0);
});

test("off and 0 turn the extension off", () => {
  for (const setting of ["off", "0", "00"]) {
    const run = load(setting, () => 900_000);
    run.emit("turn_end");
    run.emit("agent_end");
    run.emit("agent_settled", { aborted: false });
    assert.equal(run.compactions(), 0);
  }
});
