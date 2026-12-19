import { hash } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join } from "node:path";
import type { OpenRouterAbsence } from "./types.ts";

/**
 * The OpenRouter row of the money left. The source is the key endpoint of OpenRouter (`GET /api/v1/key`): the limit of the API key, its
 * spend in the current period and the reset time. The credits endpoint (`GET /api/v1/credits`) adds the account balance when
 * the key may read it. Both requests are free. The key goes only into the Authorization header of these two requests: never
 * into the shared reading, the report or an error text.
 */
const API = "https://openrouter.ai/api/v1";
/** At most one request pair in this time, for every Pi session of the computer (the shared reading). */
export const OPENROUTER_POLL_MS = 5 * 60_000;
/** One request, after which the footer stops it. */
const REQUEST_MS = 10_000;
/** A claim with no reading that is younger than this may still have its two requests running. */
const CLAIM_RUNNING_MS = 2 * REQUEST_MS;
/** The next ask after a claim of another session that may still run, as `ANTIGRAVITY_RETRY_MS`. */
export const OPENROUTER_RETRY_MS = 20_000;

/** `interval`: the reset interval of the limit (`daily`, `weekly`, `monthly`), absent for a limit that never resets. */
export interface OpenRouterReading { limit: number; spent: number; interval?: string; resetsAt?: number; balance?: number }
export type OpenRouterResult = { kind: "reading"; at: number; reading: OpenRouterReading } | ({ kind: "none" } & OpenRouterAbsence) | { kind: "failed"; retryMs?: number };

const record = (value: unknown): Record<string, unknown> | undefined =>
  value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : undefined;
const money = (value: unknown): number | undefined => typeof value === "number" && Number.isFinite(value) && value >= 0 && value < 1e9 ? value : undefined;
const finite = (value: unknown): number | undefined => typeof value === "number" && Number.isFinite(value) ? value : undefined;
const INTERVALS = new Set(["daily", "weekly", "monthly"]);
const interval = (value: unknown): string | undefined => typeof value === "string" && INTERVALS.has(value) ? value : undefined;
const resetEpoch = (value: unknown): number | undefined => {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return;
  const time = Date.parse(value);
  return Number.isFinite(time) ? time : undefined;
};

/**
 * The reading of the key payload. `undefined`: an unknown shape. `null`: a key with no limit, so no budget to meter.
 * `data.effective_budget` comes first; the older fields `limit`, `limit_remaining` and `limit_reset` are the fallback.
 * Only the numbers, the reset interval and the reset time are read.
 */
export function parseOpenRouterKey(payload: unknown): OpenRouterReading | null | undefined {
  const data = record(record(payload)?.data);
  if (!data) return;
  const budget = record(data.effective_budget);
  if (budget) {
    const limit = money(budget.limit_usd), spent = money(budget.spend_usd), remaining = money(budget.remaining_usd);
    if (budget.limit_usd === null) return null;
    if (limit !== undefined && (spent !== undefined || remaining !== undefined)) {
      return { limit, spent: spent ?? Math.max(0, limit - remaining!), ...optional(interval(budget.reset_interval), resetEpoch(budget.resets_at)) };
    }
  }
  if (data.limit === null) return null;
  const limit = money(data.limit), remaining = money(data.limit_remaining);
  if (limit === undefined || remaining === undefined) return;
  return { limit, spent: Math.max(0, limit - remaining), ...optional(interval(data.limit_reset), undefined) };
}
const optional = (every?: string, resetsAt?: number) => ({ ...(every ? { interval: every } : {}), ...(resetsAt !== undefined ? { resetsAt } : {}) });
/** The balance of the credits payload: `total_credits` less `total_usage`. `undefined` for any other shape. */
export function parseOpenRouterCredits(payload: unknown): number | undefined {
  const data = record(record(payload)?.data);
  const credits = finite(data?.total_credits), usage = finite(data?.total_usage);
  return credits !== undefined && usage !== undefined && credits >= 0 && usage >= 0 ? credits - usage : undefined;
}

/** The key of the environment variable `OPENROUTER_API_KEY`, trimmed. Not a contract of a key shape: any non-blank value of up to 512 characters. */
export function openrouterEnvKey(env: NodeJS.ProcessEnv = process.env): string | undefined {
  const key = env.OPENROUTER_API_KEY?.trim();
  return key && key.length <= 512 && !/\s/.test(key) ? key : undefined;
}
/**
 * A short hash that ties the shared reading to one key without the key text: the first 16 hex of the SHA-256 of the
 * key. A name, not a password hash. A reading of an earlier release holds the same value.
 */
export const keyHash = (key: string): string => hash("sha256", key).slice(0, 16);

const homeOf = (env: NodeJS.ProcessEnv, home?: string): string => home ?? (env.HOME && isAbsolute(env.HOME) ? env.HOME : homedir());
/**
 * One reading for every Pi session of the computer, beside the Antigravity reading:
 * `$XDG_CACHE_HOME/claude-pi-footer/openrouter-usage.json`. Shape: `{ attemptAt, at, key, limit, spent, interval, resetsAt,
 * balance, noLimit, rejected }`. `key` is the hash of `keyHash`, never the key.
 */
export const openrouterReadingPath = (env: NodeJS.ProcessEnv = process.env, home?: string): string =>
  join(env.XDG_CACHE_HOME && isAbsolute(env.XDG_CACHE_HOME) ? env.XDG_CACHE_HOME : join(homeOf(env, home), ".cache"), "claude-pi-footer", "openrouter-usage.json");
interface Stored { attemptAt?: number; at?: number; key?: string; reading?: OpenRouterReading; noLimit?: boolean; rejected?: boolean }
export function readStored(path: string): Stored {
  let v: Record<string, unknown> = {};
  try { v = record(JSON.parse(readFileSync(path, "utf8"))) ?? {}; } catch { /* no file */ }
  const at = finite(v.at), limit = money(v.limit), spent = money(v.spent), balance = finite(v.balance);
  const key = typeof v.key === "string" && /^[0-9a-f]{16}$/.test(v.key) ? v.key : undefined;
  return { attemptAt: finite(v.attemptAt), at, key, noLimit: v.noLimit === true, rejected: v.rejected === true,
    ...(at !== undefined && limit !== undefined && spent !== undefined
      ? { reading: { limit, spent, ...optional(interval(v.interval), finite(v.resetsAt)), ...(balance !== undefined ? { balance } : {}) } } : {}) };
}
function save(path: string, value: unknown): void {
  const temporary = `${path}.${process.pid}.tmp`;
  try {
    mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
    writeFileSync(temporary, JSON.stringify(value), { mode: 0o600 });
    renameSync(temporary, path);
  } catch { try { unlinkSync(temporary); } catch { /* no temporary file */ } }
}
/** A reading whose reset time has passed since the last claim is due at once, also inside the poll period. */
export const resetPassed = (stored: Stored, now: number): boolean => {
  const resetsAt = stored.reading?.resetsAt;
  return resetsAt !== undefined && resetsAt <= now && (stored.attemptAt ?? -Infinity) < resetsAt;
};
/** `true` for the OpenRouter API host over HTTPS only. A provider base URL of another host (a gateway) does not get the footer's request. */
export function isOpenRouterApi(url: unknown): boolean {
  try { const u = new URL(String(url)); return u.protocol === "https:" && u.hostname === new URL(API).hostname; } catch { return false; }
}
/** The part of the Pi model registry that the footer reads. */
export interface OpenRouterRegistry { getAll(): readonly { provider: string; baseUrl: string }[]; getApiKeyForProvider(provider: string): Promise<string | undefined> }
/**
 * The key of the Pi provider `openrouter`, only when each of its models goes to the OpenRouter API host. A provider that points
 * at a gateway holds a gateway key, which the footer never sends to OpenRouter.
 */
export async function registryOpenRouterKey(registry: OpenRouterRegistry): Promise<string | undefined> {
  const models = registry.getAll().filter(m => m.provider === "openrouter");
  if (!models.length || !models.every(m => isOpenRouterApi(m.baseUrl))) return undefined;
  return registry.getApiKeyForProvider("openrouter");
}
/** The stored result of one key: a reading, no limit, a refused key, or nothing yet. */
function storedResult(stored: Stored, hash: string, now: number): OpenRouterResult {
  if (stored.key !== hash || stored.at === undefined || stored.at > now) return { kind: "failed" };
  if (stored.rejected) return { kind: "none", reason: "rejected" };
  if (stored.noLimit) return { kind: "none", reason: "no-limit" };
  return stored.reading ? { kind: "reading", at: stored.at, reading: stored.reading } : { kind: "failed" };
}

type Fetch = typeof fetch;
/** One GET with the key. `status` 0: no answer in time, or a network error. The error text never leaves this function. */
async function get(fetcher: Fetch, path: string, key: string, track: (stop: () => void) => () => void): Promise<{ status: number; body?: unknown }> {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), REQUEST_MS);
  const untrack = track(() => controller.abort());
  try {
    const response = await fetcher(`${API}${path}`, { method: "GET", redirect: "error", cache: "no-store", signal: controller.signal,
      headers: { Authorization: `Bearer ${key}`, Accept: "application/json" } });
    if (!response.ok) { void response.body?.cancel().catch(() => {}); return { status: response.status }; }
    return { status: response.status, body: await response.json() };
  } catch { return { status: 0 }; }
  finally { clearTimeout(timer); untrack(); }
}

export interface OpenRouterOptions {
  env?: NodeJS.ProcessEnv; home?: string; now?: () => number; fetch?: Fetch;
  /** The second key source after `OPENROUTER_API_KEY`: in Pi, the key of the `openrouter` provider through the model registry. */
  key?: () => Promise<string | undefined> | string | undefined;
}
/**
 * The OpenRouter reading, through the shared file. No key gives no row and no request. A claim `attemptAt` younger than
 * `OPENROUTER_POLL_MS` for the same key gives the last reading with no request; otherwise this session claims the requests.
 * A refused key (401 or 403) gives no row until the next poll. A failed request keeps the last reading of the key.
 */
export async function checkOpenRouter(track: (stop: () => void) => () => void = () => () => {}, options: OpenRouterOptions = {}): Promise<OpenRouterResult> {
  const env = options.env ?? process.env, clock = options.now ?? Date.now;
  let key = openrouterEnvKey(env);
  if (!key && options.key) {
    try { const other = (await options.key())?.trim(); key = other && other.length <= 512 && !/\s/.test(other) ? other : undefined; } catch { key = undefined; }
  }
  if (!key) return { kind: "none", reason: "no-key" };
  const hash = keyHash(key), path = openrouterReadingPath(env, options.home), stored = readStored(path), now = clock();
  const last = storedResult(stored, hash, now);
  const since = now - (stored.attemptAt ?? -Infinity);
  if (stored.key === hash && since >= 0 && since < OPENROUTER_POLL_MS && !resetPassed(stored, now)) {
    // Another session may still wait for its two requests: ask again soon, not after the whole poll period.
    return last.kind === "failed" && since < CLAIM_RUNNING_MS ? { kind: "failed", retryMs: OPENROUTER_RETRY_MS } : last;
  }
  const keep = stored.key === hash ? stored : {};
  save(path, { ...plain(keep), attemptAt: now, key: hash });
  const fetcher = options.fetch ?? fetch;
  const answer = await get(fetcher, "/key", key, track);
  const done = clock();
  if (answer.status === 401 || answer.status === 403) {
    save(path, { attemptAt: now, at: done, key: hash, rejected: true });
    return { kind: "none", reason: "rejected" };
  }
  if (answer.status !== 200) return last;
  const reading = parseOpenRouterKey(answer.body);
  if (reading === undefined) return last;
  if (reading === null) {
    save(path, { attemptAt: now, at: done, key: hash, noLimit: true });
    return { kind: "none", reason: "no-limit" };
  }
  // The balance is optional: a key that may not read the credits gives a row with no balance.
  const credits = await get(fetcher, "/credits", key, track);
  const balance = credits.status === 200 ? parseOpenRouterCredits(credits.body) : undefined;
  const full: OpenRouterReading = { ...reading, ...(balance !== undefined ? { balance } : {}) };
  const at = clock();
  save(path, { attemptAt: now, at, key: hash, ...full });
  return { kind: "reading", at, reading: full };
}
const plain = (stored: Stored) => stored.reading && stored.at !== undefined ? { at: stored.at, ...stored.reading }
  : stored.at !== undefined && (stored.noLimit || stored.rejected) ? { at: stored.at, ...(stored.noLimit ? { noLimit: true } : { rejected: true }) } : {};

/** `$3.40`, `$47.25`, `$150`: cents below 100 dollars, whole dollars from 100. An amount that rounds to zero has no minus sign. */
export const dollars = (n: number): string => {
  const abs = Math.abs(n), text = abs < 100 ? abs.toFixed(2) : Math.round(abs).toString();
  return `${n < 0 && Number(text) !== 0 ? "-" : ""}$${text}`;
};
