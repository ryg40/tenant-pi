import test from "node:test";
import assert from "node:assert/strict";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import extension, { ENV } from "../extensions/settled-compact/index.ts";

type Handler = (event: unknown, ctx: unknown) => unknown;

function load(setting: string | undefined, tokens: () => number | null) {
  const handlers = new Map<string, Handler>();
  const pi = { on: (name: string, handler: Handler) => { handlers.set(name, handler); } } as unknown as ExtensionAPI;
  const previous = process.env[ENV];
  if (setting === undefined) delete process.env[ENV]; else process.env[ENV] = setting;
  try { extension(pi); } finally { if (previous === undefined) delete process.env[ENV]; else process.env[ENV] = previous; }
  let compactions = 0;
  const ctx = {
    mode: "tui", hasUI: false,
    getContextUsage: () => ({ tokens: tokens(), contextWindow: 1_000_000, percent: null }),
    compact: () => { compactions++; },
  };
  const emit = (name: string, event: object = {}) => handlers.get(name)?.({ type: name, ...event }, ctx);
  return { emit, compactions: () => compactions };
}

test("over the threshold at turn_end compacts one time, only when the run settles", () => {
  const run = load(undefined, () => 250_000);
  run.emit("turn_end");
  run.emit("agent_end");
  assert.equal(run.compactions(), 0);
  run.emit("agent_settled", { aborted: false });
  assert.equal(run.compactions(), 1);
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
