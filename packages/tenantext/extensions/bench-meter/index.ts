import type { ExtensionAPI, ExtensionUIContext } from "@earendil-works/pi-coding-agent";
import { renderBench } from "./render.ts";
import { BenchSession, liveDecode, sampleRequest, serverTimings, type Timings, type UsageCounts } from "./stats.ts";

// Speed bars for benchmark runs. It only reads events: no tool, no command, no message to the model,
// no change of the request. The only write is one `bench-meter` session entry per model request.
export const WIDGET = "bench-meter";
export const ENTRY = "bench-meter";
export const ENV = "TENANTEXT_BENCH_METER";
const TICK_MS = 1000;

/**
 * Off by default. The package load of the normal profile lists every tenantext extension, so the extension
 * turns itself on only when Pi's command line loads it explicitly (`-e`/`--extension` with a path that ends in
 * `bench-meter` or `bench-meter/index.ts`), or when TENANTEXT_BENCH_METER is `on`. `off` wins over `-e`.
 */
export function enabled(argv: readonly string[] = process.argv, env: string | undefined = process.env[ENV]): boolean {
  const setting = env?.trim().toLowerCase();
  if (setting === "off" || setting === "0") return false;
  if (setting === "on" || setting === "1") return true;
  return argv.some((arg, i) => {
    const value = arg === "-e" || arg === "--extension" ? argv[i + 1] : arg.startsWith("--extension=") ? arg.slice(12) : undefined;
    return value !== undefined && /(^|[\\/])bench-meter([\\/]index\.ts)?[\\/]?$/.test(value);
  });
}

interface AssistantLike { role?: string; timestamp?: number; durationMs?: number; usage?: UsageCounts; model?: string; provider?: string; stopReason?: string }
const assistant = (message: unknown): AssistantLike | undefined =>
  message !== null && typeof message === "object" && (message as AssistantLike).role === "assistant" ? message as AssistantLike : undefined;
const finite = (value: unknown): number | undefined => typeof value === "number" && Number.isFinite(value) ? value : undefined;
const round = (value: number | undefined, digits = 2): number | null => value === undefined ? null : Number(value.toFixed(digits));

export default function benchMeter(pi: ExtensionAPI): void {
  if (!enabled()) return;
  const session = new BenchSession();
  let ui: ExtensionUIContext | undefined;
  let requestRender: (() => void) | undefined;
  let timer: ReturnType<typeof setInterval> | undefined;
  let timings: Timings | undefined;
  let timingsAtMs: number | undefined;
  let startMs: number | undefined;
  let firstDeltaMs: number | undefined;
  // The live count of the request that streams now. Display only: the entry and the aggregates never read it.
  let deltas = 0;
  let partialOutput = 0;

  const stopTimer = () => { if (timer) clearInterval(timer); timer = undefined; };
  const reset = () => { timings = undefined; timingsAtMs = undefined; startMs = undefined; firstDeltaMs = undefined; deltas = 0; partialOutput = 0; };
  const live = (nowMs: number) => session.active ? liveDecode(partialOutput > 0 ? partialOutput : deltas, firstDeltaMs, nowMs) : undefined;

  pi.on("session_start", (_event, ctx) => {
    if (!ctx.hasUI) return;
    ui = ctx.ui;
    ui.setWidget(WIDGET, tui => {
      requestRender = () => tui.requestRender();
      return { render: (width: number) => { const now = Date.now(); return renderBench(session, width, now, true, live(now)); }, invalidate() {}, dispose() { requestRender = undefined; } };
    }, { placement: "belowEditor" });
  });

  // The llama.cpp server puts `timings` in its last chunk. Read-only: the chunk is never changed.
  // Pi sends chunks from the provider loop and message_start from the agent loop, with no order between them,
  // so the last chunk can come before message_start. The arrival time ties the timings to their request.
  pi.on("provider_stream_event", event => {
    const found = serverTimings(event.data);
    if (found) { timings = found; timingsAtMs = Date.now(); }
  });

  pi.on("message_start", event => {
    const message = assistant(event.message);
    if (!message) return;
    // Pi sets the timestamp before the HTTP request; message_start fires only after the response headers.
    startMs = finite(message.timestamp) ?? Date.now();
    firstDeltaMs = undefined;
    deltas = 0;
    partialOutput = 0;
    session.begin(startMs);
    if (requestRender && !timer) timer = setInterval(() => requestRender?.(), TICK_MS);
    requestRender?.();
  });

  // Each text, thinking or tool call delta counts as one token: a llama.cpp server sends one token per chunk.
  // A provider that sends a partial `usage.output` during the stream wins over the count.
  pi.on("message_update", event => {
    const message = assistant(event.message);
    if (!message) return;
    if (firstDeltaMs === undefined) firstDeltaMs = Date.now();
    if (/_delta$/.test(event.assistantMessageEvent?.type ?? "")) deltas++;
    partialOutput = finite(message.usage?.output) ?? partialOutput;
  });

  pi.on("message_end", event => {
    const message = assistant(event.message);
    if (!message) return;
    const now = Date.now();
    const start = startMs ?? finite(message.timestamp) ?? now;
    const duration = finite(message.durationMs);
    const endMs = duration !== undefined && duration > 0 ? start + duration : now;
    // Timings that came before this request started belong to an earlier request that had no message_end.
    const own = timings !== undefined && timingsAtMs !== undefined && timingsAtMs >= start ? timings : undefined;
    const sample = sampleRequest({ timings: own, usage: message.usage, startMs: start, firstDeltaMs, endMs });
    session.add(sample);
    stopTimer();
    const decode = session.decode, prefill = session.prefill;
    const speed = (s: typeof sample.decode) => s ? { tps: round(s.tps), tokens: s.tokens, seconds: round(s.seconds, 3), source: s.source } : null;
    pi.appendEntry(ENTRY, {
      v: 1,
      provider: message.provider ?? null,
      model: message.model ?? null,
      stopReason: message.stopReason ?? null,
      startMs: start,
      firstDeltaMs: firstDeltaMs ?? null,
      endMs,
      usage: { input: message.usage?.input ?? null, output: message.usage?.output ?? null, cacheRead: message.usage?.cacheRead ?? null, cacheWrite: message.usage?.cacheWrite ?? null },
      timings: own ?? null,
      decode: speed(sample.decode),
      prefill: speed(sample.prefill),
      draft: sample.draft ? { accepted: sample.draft.accepted, drafted: sample.draft.drafted, percent: round(sample.draft.percent) } : null,
      session: {
        requests: session.samples.length,
        decodeMax: round(decode?.max), decodeAvg: round(decode?.avg),
        prefillMax: round(prefill?.max), prefillAvg: round(prefill?.avg),
        runSeconds: round(session.runSeconds(endMs), 3),
      },
    });
    reset();
    requestRender?.();
  });

  pi.on("session_shutdown", () => {
    stopTimer();
    ui?.setWidget(WIDGET, undefined);
    ui = undefined;
    requestRender = undefined;
  });
}
