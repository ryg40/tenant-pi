// Pure speed math of bench-meter. No I/O, no Pi imports: a benchmark VM copies this file as is.

/** `srv`: numbers from the server's `timings` object. `est`: the client estimate from Pi's event times. */
export type Source = "srv" | "est";

export interface Speed { tps: number; tokens: number; seconds: number; source: Source }
export interface Draft { accepted: number; drafted: number; percent: number }

/** The llama.cpp `timings` object of the last stream chunk. Every field is optional. */
export interface Timings {
  prompt_n?: number; prompt_ms?: number; prompt_per_second?: number;
  predicted_n?: number; predicted_ms?: number; predicted_per_second?: number;
  draft_n?: number; draft_n_accepted?: number;
}

/** The token counts of Pi's `usage`. Pi's `input` already excludes `cacheRead` and `cacheWrite`. */
export interface UsageCounts { input?: number; output?: number; cacheRead?: number; cacheWrite?: number }

export interface RequestInput {
  timings?: Timings;
  usage?: UsageCounts;
  /** The request start (Unix ms). */
  startMs: number;
  /** The first streamed delta (Unix ms); undefined when no delta came. */
  firstDeltaMs?: number;
  /** The end of the response (Unix ms). */
  endMs: number;
}

export interface RequestSample { startMs: number; endMs: number; decode?: Speed; prefill?: Speed; draft?: Draft }

const num = (value: unknown): number | undefined => typeof value === "number" && Number.isFinite(value) ? value : undefined;
const positive = (value: unknown): number | undefined => { const n = num(value); return n !== undefined && n > 0 ? n : undefined; };

/** Read `timings` from one parsed stream chunk, or undefined when the chunk has none. */
export function serverTimings(chunk: unknown): Timings | undefined {
  if (chunk === null || typeof chunk !== "object") return undefined;
  const timings = (chunk as { timings?: unknown }).timings;
  if (timings === null || typeof timings !== "object") return undefined;
  const source = timings as Record<string, unknown>;
  const result: Timings = {};
  for (const key of ["prompt_n", "prompt_ms", "prompt_per_second", "predicted_n", "predicted_ms", "predicted_per_second", "draft_n", "draft_n_accepted"] as const) {
    const value = num(source[key]);
    if (value !== undefined) result[key] = value;
  }
  return Object.keys(result).length > 0 ? result : undefined;
}

/** A speed from a token count and milliseconds. No value when either is 0 or missing. */
export function speed(tokens: number | undefined, ms: number | undefined, source: Source, reported?: number): Speed | undefined {
  const n = positive(tokens), t = positive(ms);
  if (n === undefined || t === undefined) return undefined;
  const seconds = t / 1000;
  return { tps: positive(reported) ?? n / seconds, tokens: n, seconds, source };
}

/** Acceptance of drafted tokens. Only the server gives these numbers; no value without them. */
export function draft(timings: Timings | undefined): Draft | undefined {
  const drafted = positive(timings?.draft_n);
  const accepted = num(timings?.draft_n_accepted);
  if (drafted === undefined || accepted === undefined || accepted < 0) return undefined;
  return { accepted, drafted, percent: accepted / drafted * 100 };
}

/** One request: server timings win per value; otherwise the client estimate. */
export function sampleRequest(input: RequestInput): RequestSample {
  const t = input.timings;
  const u = input.usage ?? {};
  const first = input.firstDeltaMs;
  const prefillTokens = (num(u.input) ?? 0) + (num(u.cacheWrite) ?? 0);
  const estPrefill = first === undefined ? undefined : speed(prefillTokens, first - input.startMs, "est");
  const estDecode = first === undefined ? undefined : speed(u.output, input.endMs - first, "est");
  return {
    startMs: input.startMs,
    endMs: input.endMs,
    prefill: speed(t?.prompt_n, t?.prompt_ms, "srv", t?.prompt_per_second) ?? estPrefill,
    decode: speed(t?.predicted_n, t?.predicted_ms, "srv", t?.predicted_per_second) ?? estDecode,
    draft: draft(t),
  };
}

/**
 * The decode of the request that streams now. `tokens` counts the streamed deltas (text, thinking and tool call),
 * or is the provider's partial `usage.output` when the provider sends one. Display only: never a sample, never an
 * aggregate, never in the session entry.
 */
export interface LiveDecode { tokens: number; tps?: number }

/** The live decode from the first delta to now. No rate before the first delta or when no time passed. */
export function liveDecode(tokens: number, firstDeltaMs: number | undefined, nowMs: number): LiveDecode {
  const n = Math.max(0, num(tokens) ?? 0);
  const t = firstDeltaMs === undefined ? undefined : positive(nowMs - firstDeltaMs);
  return t === undefined || n === 0 ? { tokens: n } : { tokens: n, tps: n / (t / 1000) };
}

export interface Aggregate { max: number; avg: number; tokens: number; seconds: number; sources: Source[] }

/** The highest request value and the token-weighted average (sum of tokens / sum of seconds). */
export function aggregate(speeds: readonly (Speed | undefined)[]): Aggregate | undefined {
  let max = 0, tokens = 0, seconds = 0;
  const sources = new Set<Source>();
  for (const s of speeds) {
    if (!s) continue;
    max = Math.max(max, s.tps);
    tokens += s.tokens;
    seconds += s.seconds;
    sources.add(s.source);
  }
  if (seconds <= 0) return undefined;
  return { max, avg: tokens / seconds, tokens, seconds, sources: [...sources].sort() };
}

/** The session state: every request sample and the request that runs now. */
export class BenchSession {
  readonly samples: RequestSample[] = [];
  private activeStartMs: number | undefined;
  private firstStartMs: number | undefined;

  begin(startMs: number): void {
    this.activeStartMs = startMs;
    if (this.firstStartMs === undefined || startMs < this.firstStartMs) this.firstStartMs = startMs;
  }

  add(sample: RequestSample): void {
    this.samples.push(sample);
    this.activeStartMs = undefined;
    if (this.firstStartMs === undefined || sample.startMs < this.firstStartMs) this.firstStartMs = sample.startMs;
  }

  get active(): boolean { return this.activeStartMs !== undefined; }
  get last(): RequestSample | undefined { return this.samples.at(-1); }
  get decode(): Aggregate | undefined { return aggregate(this.samples.map(s => s.decode)); }
  get prefill(): Aggregate | undefined { return aggregate(this.samples.map(s => s.prefill)); }

  /** Seconds from the start of the first request to the end of the last one, or to now while a request runs. */
  runSeconds(nowMs: number): number | undefined {
    if (this.firstStartMs === undefined) return undefined;
    const lastEnd = this.samples.reduce((end, s) => Math.max(end, s.endMs), this.firstStartMs);
    const end = this.activeStartMs !== undefined ? Math.max(lastEnd, nowMs) : lastEnd;
    return Math.max(0, end - this.firstStartMs) / 1000;
  }
}
