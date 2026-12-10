import test from "node:test";
import assert from "node:assert/strict";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import extension, { ENTRY, ENV, enabled } from "../extensions/bench-meter/index.ts";
import { BenchSession, aggregate, draft, sampleRequest, serverTimings } from "../extensions/bench-meter/stats.ts";

// A llama.cpp last chunk: the shape of its `timings` object.
const chunk = {
  choices: [{ delta: {}, finish_reason: "stop" }],
  timings: { prompt_n: 2000, prompt_ms: 1000, prompt_per_second: 2000, predicted_n: 300, predicted_ms: 3000, predicted_per_second: 100, draft_n: 200, draft_n_accepted: 150 },
};

test("server timings win over the client estimate", () => {
  const sample = sampleRequest({
    timings: serverTimings(chunk), usage: { input: 100, output: 50, cacheRead: 1900 },
    startMs: 0, firstDeltaMs: 500, endMs: 5500,
  });
  assert.deepEqual(sample.prefill, { tps: 2000, tokens: 2000, seconds: 1, source: "srv" });
  assert.deepEqual(sample.decode, { tps: 100, tokens: 300, seconds: 3, source: "srv" });
});

test("without server timings the estimate uses Pi's event times; Pi's input already excludes the cache", () => {
  const sample = sampleRequest({ usage: { input: 1000, output: 200, cacheRead: 5000, cacheWrite: 1000 }, startMs: 1000, firstDeltaMs: 2000, endMs: 6000 });
  assert.deepEqual(sample.prefill, { tps: 2000, tokens: 2000, seconds: 1, source: "est" });
  assert.deepEqual(sample.decode, { tps: 50, tokens: 200, seconds: 4, source: "est" });
  assert.equal(sample.draft, undefined);
  // No value when a divisor or the token count is 0.
  const empty = sampleRequest({ usage: { input: 0, output: 10 }, startMs: 0, firstDeltaMs: 0, endMs: 0 });
  assert.equal(empty.prefill, undefined);
  assert.equal(empty.decode, undefined);
  assert.equal(sampleRequest({ usage: { input: 5, output: 5 }, startMs: 0, endMs: 10 }).decode, undefined);
});

test("draft percent comes only from server draft numbers", () => {
  assert.deepEqual(draft(serverTimings(chunk)), { accepted: 150, drafted: 200, percent: 75 });
  assert.equal(draft(serverTimings({ timings: { predicted_n: 10, predicted_ms: 100 } })), undefined);
  assert.equal(draft({ draft_n: 0, draft_n_accepted: 0 }), undefined);
  assert.equal(draft(undefined), undefined);
  assert.equal(serverTimings({ choices: [] }), undefined);
});

test("max is the highest request; avg is weighted by tokens", () => {
  const agg = aggregate([
    { tps: 100, tokens: 100, seconds: 1, source: "srv" },
    { tps: 10, tokens: 100, seconds: 10, source: "est" },
    undefined,
  ]);
  assert.equal(agg?.max, 100);
  assert.equal(agg?.avg, 200 / 11);
  assert.deepEqual(agg?.sources, ["est", "srv"]);
  assert.equal(aggregate([undefined]), undefined);
});

test("run time spans the first request start to the last end, and runs live during a request", () => {
  const session = new BenchSession();
  session.begin(1000);
  assert.equal(session.runSeconds(3000), 2);
  session.add(sampleRequest({ usage: {}, startMs: 1000, endMs: 4000 }));
  session.begin(10_000);
  session.add(sampleRequest({ usage: {}, startMs: 10_000, endMs: 12_000 }));
  assert.equal(session.runSeconds(99_000), 11);
});

type Handler = (event: unknown, ctx: unknown) => unknown;

// A fake `pi` that records each call, loads the extension with the setting on, and feeds it events.
function loadFake() {
  const calls: string[] = [];
  const entries: { type: string; data: Record<string, unknown> }[] = [];
  const handlers = new Map<string, Handler[]>();
  const widget: { render?: (width: number) => string[] } = {};
  const record = (name: string) => (..._args: unknown[]) => { calls.push(name); };
  const pi = new Proxy({
    on: (name: string, handler: Handler) => { handlers.set(name, [...handlers.get(name) ?? [], handler]); },
    appendEntry: (type: string, data: Record<string, unknown>) => { entries.push({ type, data }); },
  } as Record<string, unknown>, { get: (target, key: string) => target[key] ?? record(key) }) as unknown as ExtensionAPI;
  const ui = new Proxy({} as Record<string, unknown>, {
    get: (_target, key: string) => key === "setWidget"
      ? (name: string, factory: unknown, options: unknown) => { calls.push(`ui.setWidget:${name}:${JSON.stringify(options)}`); if (typeof factory === "function") Object.assign(widget, factory({ requestRender() {} }, {})); }
      : record(`ui.${key}`),
  });
  const ctx = { hasUI: true, mode: "tui", ui };
  const previous = process.env[ENV];
  process.env[ENV] = "on";
  try { extension(pi); } finally { if (previous === undefined) delete process.env[ENV]; else process.env[ENV] = previous; }
  const results: unknown[] = [];
  const emit = async (name: string, event: object = {}) => { for (const h of handlers.get(name) ?? []) results.push(await h({ type: name, ...event }, ctx)); };
  return { calls, entries, results, emit, widget };
}

test("loading and feeding events registers no tool and sends nothing to the model", async () => {
  const { calls, entries, results, emit } = loadFake();
  const message = { role: "assistant", timestamp: Date.now() - 2000, usage: { input: 10, output: 20, cacheRead: 0, cacheWrite: 0 } };
  await emit("session_start", { reason: "startup" });
  await emit("message_start", { message: { role: "user" } });
  await emit("message_start", { message });
  await emit("provider_stream_event", { provider: "p", api: "openai-completions", model: "m", data: chunk });
  await emit("message_update", { message, assistantMessageEvent: { type: "text_delta", delta: "x" } });
  await emit("message_end", { message: { ...message, durationMs: 2000 } });
  await emit("session_shutdown", {});

  for (const forbidden of ["registerTool", "registerCommand", "registerProvider", "sendMessage", "sendUserMessage", "ui.setFooter"]) {
    assert.ok(!calls.some(c => c === forbidden), `${forbidden} called: ${calls.join(", ")}`);
  }
  const uiCalls = calls.filter(c => c.startsWith("ui."));
  assert.ok(uiCalls.length > 0 && uiCalls.every(c => c.startsWith("ui.setWidget:")), `ui calls: ${uiCalls.join(", ")}`);
  assert.equal(uiCalls[0], `ui.setWidget:bench-meter:{"placement":"belowEditor"}`);
  assert.equal(entries.length, 1);
  assert.equal(entries[0].type, ENTRY);
  assert.equal((entries[0].data.decode as { source: string }).source, "srv");
  // No handler returns a value: no event result can change the message, the request or its headers.
  assert.ok(results.every(r => r === undefined));
});

test("server timings count for the request that was running when they came, in either event order", async () => {
  const { entries, emit } = loadFake();
  const stream = { provider: "p", api: "openai-completions", model: "m", data: chunk };
  const usage = { input: 10, output: 20, cacheRead: 0, cacheWrite: 0 };
  await emit("session_start", { reason: "startup" });
  // (a) The last chunk reaches the extension before message_start, after the request's timestamp: its timings count.
  const own = { role: "assistant", timestamp: Date.now() - 2000, usage };
  await emit("provider_stream_event", stream);
  await emit("message_start", { message: own });
  await emit("message_end", { message: { ...own, durationMs: 2000 } });
  // (b) Timings from a request with no message_end, kept before the next request's timestamp: not used.
  await emit("provider_stream_event", stream);
  const next = { role: "assistant", timestamp: Date.now() + 60_000, usage };
  await emit("message_start", { message: next });
  await emit("message_update", { message: next, assistantMessageEvent: { type: "text_delta", delta: "x" } });
  await emit("message_end", { message: { ...next, durationMs: 2000 } });
  await emit("session_shutdown", {});

  assert.equal(entries.length, 2);
  assert.equal((entries[0].data.decode as { source: string }).source, "srv");
  assert.deepEqual(entries[0].data.timings, serverTimings(chunk));
  assert.equal((entries[1].data.decode as { source: string }).source, "est");
  assert.equal(entries[1].data.timings, null);
});

test("the extension is off unless the command line loads it or the setting turns it on", () => {
  const cases: [string, string[], string | undefined, boolean][] = [
    ["no -e and no setting", ["node", "pi", "-p", "x"], undefined, false],
    ["-e path to bench-meter/index.ts", ["node", "pi", "-e", "/opt/kit/extensions/bench-meter/index.ts"], undefined, true],
    ["--extension= path to the bench-meter folder", ["node", "pi", "--extension=/x/bench-meter"], undefined, true],
    ["-e path of another extension", ["node", "pi", "-e", "/opt/kit/extensions/not-bench-meter/index.ts"], undefined, false],
    ["setting on", ["node", "pi"], "on", true],
    ["setting off wins over -e", ["node", "pi", "-e", "/opt/kit/extensions/bench-meter/index.ts"], "off", false],
  ];
  for (const [name, argv, env, want] of cases) assert.equal(enabled(argv, env), want, name);
});

test("while off, loading registers no handler and makes no call on pi", () => {
  const calls: string[] = [];
  const pi = new Proxy({} as Record<string, unknown>, { get: (_target, key: string) => (..._args: unknown[]) => { calls.push(key); } }) as unknown as ExtensionAPI;
  const previous = process.env[ENV];
  process.env[ENV] = "off";
  try { extension(pi); } finally { if (previous === undefined) delete process.env[ENV]; else process.env[ENV] = previous; }
  assert.deepEqual(calls, []);
});

// A recorded shape of a long thinking turn: message_start, thinking deltas, then the last chunk with `timings`.
async function streamTurn(fake: ReturnType<typeof loadFake>, deltas: number, onStream?: () => Promise<void>) {
  const message = { role: "assistant", timestamp: 1_000_000, usage: { input: 10, output: 0, cacheRead: 0, cacheWrite: 0 } };
  await fake.emit("session_start", { reason: "startup" });
  await fake.emit("message_start", { message });
  for (let i = 0; i < deltas; i++) {
    await fake.emit("message_update", { message, assistantMessageEvent: { type: "thinking_delta", contentIndex: 0, delta: "tok", partial: message } });
  }
  await onStream?.();
  await fake.emit("provider_stream_event", { provider: "p", api: "openai-completions", model: "m", data: chunk });
  await fake.emit("message_end", { message: { ...message, durationMs: 5000, usage: { ...message.usage, output: 300 } } });
}

test("while a request streams, the decode row shows a live rate and token count, never srv", async () => {
  const fake = loadFake();
  let during: string[] = [];
  await streamTurn(fake, 40, async () => {
    await new Promise(resolve => setTimeout(resolve, 30));
    during = fake.widget.render?.(120) ?? [];
  });
  const decodeRow = during[0] ?? "";
  assert.match(decodeRow, /\blive\b/);
  assert.match(decodeRow, /live \d+(\.\d+)? tok\/s/);
  assert.match(decodeRow, /\b40 tok\b/);
  assert.doesNotMatch(decodeRow, /\bsrv\b/);
  // After message_end the decode row shows the server value of the finished request, with no live mark.
  const after = fake.widget.render?.(120)[0] ?? "";
  assert.match(after, /\bsrv\b/);
  assert.doesNotMatch(after, /\blive\b/);
});

test("the live count changes neither the session entry nor the srv values: one entry per request", async () => {
  const withLive = loadFake(), without = loadFake();
  await streamTurn(withLive, 250);
  await streamTurn(without, 1);
  assert.equal(withLive.entries.length, 1);
  const strip = (data: Record<string, unknown>) => ({ ...data, firstDeltaMs: typeof data.firstDeltaMs });
  assert.deepEqual(strip(withLive.entries[0].data), strip(without.entries[0].data));
  assert.deepEqual(withLive.entries[0].data.decode, { tps: 100, tokens: 300, seconds: 3, source: "srv" });
});
