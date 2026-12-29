import type { AnthropicStatusSnapshot } from "../anthropic-usage/status.ts";
import { READING_GRACE_MS, SLOTS as CLAUDE_ACCOUNT_SLOTS } from "../../shared/claude-accounts.mjs";
import type { CodexStatusSnapshot } from "../codex-accounts/status.ts";
import type { CopilotStatusSnapshot } from "../copilot-usage/status.ts";
import type { GoogleStatus } from "../google-ultra-usage/status.ts";
import { CLOCK_SKEW_MS, parseZonedTimestamp } from "../../src/period-end.ts";
import { ANTIGRAVITY_POLL_MS, checkAntigravity, type AntigravityOptions, type AntigravityResult } from "./antigravity.ts";
import { checkOpenRouter, dollars, OPENROUTER_POLL_MS, type OpenRouterOptions, type OpenRouterResult } from "./openrouter.ts";
import { checkServr } from "./servr.ts";
import { extractionAlarm } from "./extraction.ts";
import { checkOkknow } from "./okknow.ts";
import type { ServrServer, DashboardSnapshot, ExtractionAlarm, IntegrationSnapshot, IntegrationSource, LimitsAccount, LimitsPeriod, LimitsSnapshot, LimitsWindow, OkknowState, StatusSnapshot, StatusState } from "./types.ts";

const states = new Set(["ok", "warning", "error", "unknown"]);
export function state(value: unknown): StatusState {
  return typeof value === "string" && states.has(value) ? value as StatusState : "unknown";
}
export function number(value: unknown, max = Number.MAX_SAFE_INTEGER): number | undefined {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= max ? value : undefined;
}
export function count(value: unknown): number | undefined {
  const n = number(value, 1_000_000);
  return n !== undefined && Number.isInteger(n) ? n : undefined;
}
/** Only display labels, never arbitrary status bodies, URLs, or credential locations. */
export function safeText(value: unknown): string {
  if (typeof value !== "string") return "n/a";
  if (/(?:bearer\s|sk-|eyJ|access.?token|refresh.?token|api.?key|authorization|auth\.json|credentials|\.ssh|\.aws)/i.test(value)) return "[redacted]";
  for (const [key, secret] of Object.entries(process.env)) {
    // Only digits in a TOKEN variable are a count of tokens (MAX_THINKING_TOKENS), not a secret: they hide nothing.
    if (secret && secret.length >= 4 && value.includes(secret) &&
      (/SECRET|PASSWORD|API_KEY|AUTHORIZATION/i.test(key) || /TOKEN/i.test(key) && /\D/.test(secret))) return "[redacted]";
  }
  return value.replace(/[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]/g, "").slice(0, 256);
}
export function freshness(snapshot: StatusSnapshot, now = Date.now()): "fresh" | "stale" | "unknown" {
  return snapshot.checkedAt <= 0 ? "unknown" : now - snapshot.checkedAt >= snapshot.staleAfter ? "stale" : "fresh";
}
export function unknown(summary = "unavailable"): StatusSnapshot {
  return { state: "unknown", summary, checkedAt: 0, staleAfter: 0 };
}
function record(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : undefined;
}
const MAX_LIFETIME_MS = 3_600_000;
/** A quota source publishes two times its poll time, and the longest poll time is 3600 seconds. */
const MAX_QUOTA_LIFETIME_MS = 7_200_000;
/** `floor` is the footer's own minimum: it comes from the footer settings, never from the bus, so the cap does not apply to it. */
function times(v: Record<string, unknown>, now: number, cap = MAX_LIFETIME_MS, floor = 0) {
  return { checkedAt: Math.min(number(v.checkedAt) ?? now, now), staleAfter: Math.max(Math.min(number(v.staleAfter) ?? 60000, cap), floor) };
}
/** Public bus boundary. Summary/details are deliberately ignored. */
export function integrationStatus(value: unknown, now = Date.now()): IntegrationSnapshot | undefined {
  const v = record(value);
  if (!v || !["MCP", "OK", "OV", "Wiki", "Hermes", "work"].includes(String(v.source))) return;
  const out: IntegrationSnapshot = { source: v.source as IntegrationSource, state: state(v.state), summary: state(v.state), ...times(v, now) };
  for (const key of ["active", "configured", "failed", "working", "blocked", "done", "prompts", "background", "dirty"] as const) {
    const n = count(v[key]);
    if (n !== undefined) out[key] = n;
  }
  if (out.source === "MCP" && out.configured !== undefined &&
    ((out.active ?? 0) > out.configured || (out.failed ?? 0) > out.configured)) return;
  if ((out.failed ?? 0) > 0) out.state = "error";
  else if ((out.blocked ?? 0) > 0 && out.state === "ok") out.state = "warning";
  for (const key of ["review", "deploy"] as const) if (typeof v[key] === "boolean") out[key] = v[key];
  if ((out.review || out.deploy) && out.state === "ok") out.state = "warning";
  out.summary = out.state;
  if (["ready", "building", "unknown"].includes(String(v.index))) out.index = v.index as IntegrationSnapshot["index"];
  // Names require an explicit local allow-list. Unknown names never cross the boundary.
  const allowed = new Set((process.env.OPS_FOOTER_MCP_NAMES ?? "").split(",").filter(n => /^[a-zA-Z][a-zA-Z0-9_-]{0,31}$/.test(n)));
  if (Array.isArray(v.failedNames)) out.failedNames = v.failedNames.filter((n): n is string => typeof n === "string" && allowed.has(n)).slice(0, 16).map(safeText);
  return out;
}
/** Preserve the suite's language/guard status without accepting arbitrary status prose. */
export function languageStatus(value: unknown): string | undefined {
  if (typeof value !== "string") return;
  const match = /^plain language (on|off) · guard (passed|armed|off)(?: · ([0-9]{1,9}) flagged)?$/.exec(value);
  if (!match || match[0] !== value) return;
  return `plain language ${match[1]} guard ${match[2]}${match[3] ? ` ${Number(match[3])} flagged` : ""}`;
}
export function publicStatuses(statuses: ReadonlyMap<string, string>, now = Date.now()): IntegrationSnapshot[] {
  const out: IntegrationSnapshot[] = [];
  for (const [key, source] of [["openknowledge", "OK"], ["openviking", "OV"], ["llm-wiki", "Wiki"], ["hermes-memory", "Hermes"]] as const) {
    const raw = statuses.get(key);
    // Exact, fixed tokens only. Arbitrary extension prose is not a health protocol.
    if (raw && states.has(raw)) out.push({ source, state: raw as StatusState, summary: raw, checkedAt: now, staleAfter: 60000 });
    else if (source === "OV" && raw) {
      // The verified OpenViking prefix is public. Its suffix contains a session ID.
      const match = /^OV (✓|✗)(?:\s|$)/u.exec(raw.replace(/\x1b\[[0-9;]*m/g, ""));
      if (match) {
        const health = match[1] === "✓" ? "ok" : "error";
        out.push({ source, state: health, summary: health, checkedAt: now, staleAfter: 60000 });
      }
    }
  }
  return out;
}
function resetEpoch(value: unknown): number | undefined {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return;
  const time = Date.parse(value);
  return Number.isFinite(time) ? time : undefined;
}
/** Mirrors the account extension's normalized plan names. Any other value never crosses the boundary. */
const CODEX_PLANS = new Set(["free", "go", "plus", "pro", "pro_lite", "team", "business", "enterprise", "edu", "unknown"]);
/** Codex orders stay below 900, so every Codex account sorts before Claude (900) and Copilot (1000). The fallback is the last Codex place. */
function accountIdentity(provider: unknown): { label: string; order: number } {
  if (provider === "openai-codex") return { label: "Codex1", order: 1 };
  const match = typeof provider === "string" ? /^openai-codex-(\d{1,3})$/.exec(provider) : null;
  return match ? { label: `Codex${Number(match[1])}`, order: Number(match[1]) } : { label: "Codex", order: 899 };
}
/**
 * The saved period end of one account. Only strict zoned timestamps cross. An `unavailable` state or a provider check time after
 * the local clock gives no date. The footer derives `cached`, `stale` and `past` again at paint time.
 */
function codexPeriod(value: unknown, now: number): LimitsPeriod | undefined {
  const v = record(value);
  if (!v || v.source !== "token-file") return;
  const endsAt = parseZonedTimestamp(v.periodEndsAt), providerCheckedAt = parseZonedTimestamp(v.providerCheckedAt), collectedAt = parseZonedTimestamp(v.collectedAt);
  const period: LimitsPeriod = { source: "token-file", ...(collectedAt !== undefined ? { collectedAt } : {}) };
  if (v.state === "unavailable" || endsAt === undefined || (providerCheckedAt !== undefined && providerCheckedAt - now > CLOCK_SKEW_MS)) return period;
  return { ...period, endsAt, ...(providerCheckedAt !== undefined ? { providerCheckedAt } : {}) };
}
/** Accept the `CodexStatusSnapshot` shape but whitelist every field. No runtime provider import, no pre-formatted strings. */
/** `lifetimeFloor` is the shortest lifetime the footer gives a quota reading: see `quotaLifetimeFloor` in `runtime.ts`. */
export function codexStatus(value: unknown, now = Date.now(), lifetimeFloor = 0): LimitsSnapshot | undefined {
  const v = record(value);
  if (!v || !Array.isArray(v.accounts)) return;
  const typed = value as CodexStatusSnapshot;
  const accounts: LimitsAccount[] = [];
  let severity: StatusState = "ok";
  for (const raw of typed.accounts.slice(0, 8)) {
    const account = record(raw);
    if (!account) continue;
    // Only the literal boolean crosses. An account with no login has no windows and does not change the severity.
    if (account.login === false) { accounts.push({ ...accountIdentity(account.provider), state: "unknown", windows: [], login: false }); continue; }
    const s = state(account.state);
    if (s !== "ok") severity = s === "error" ? "error" : severity === "ok" ? "unknown" : severity;
    const windows: LimitsWindow[] = [];
    for (const rawWindow of Array.isArray(account.windows) ? account.windows.slice(0, 8) : []) {
      const w = record(rawWindow);
      if (!w) continue;
      const percent = number(w.remainingPercent, 100);
      // Duration labels (`5h`, `7d`, `90m`) or fixed names. Slot names such as `primary` do not state a duration and become `window`.
      const name = typeof w.label === "string" && /^(?:[1-9]\d{0,2}[mhd]|week|weekly|daily)$/i.test(w.label) ? w.label.toLowerCase() : "window";
      // The footer shows no 5h window: no chip, no alert, no severity.
      if (name === "5h") continue;
      if (w.unavailable === true || percent === undefined) { windows.push({ name, unavailable: true }); if (severity === "ok") severity = "unknown"; }
      else { windows.push({ name, percent, unavailable: false, resetsAt: resetEpoch(w.resetsAt) }); if (percent <= 10 && severity !== "error") severity = "warning"; }
    }
    const plan = typeof account.plan === "string" && CODEX_PLANS.has(account.plan) ? account.plan : undefined;
    const period = codexPeriod(account.subscription, now);
    accounts.push({ ...accountIdentity(account.provider), state: s, windows, ...(plan ? { plan } : {}), ...(period ? { period } : {}) });
  }
  // Identity order only. A low window changes styling inside its group, never the group order.
  accounts.sort((a, b) => a.order - b.order);
  const routing = record(v.routing);
  const routeState = state(routing?.state);
  const selected = routing?.selectedAccount;
  const route: LimitsSnapshot["route"] = { state: routeState, ...(typeof selected === "string" && /^codex[1-9][0-9]*$/.test(selected) ? { selected } : {}) };
  if (routeState === "error") severity = "error";
  if (!accounts.length && severity === "ok") severity = "unknown";
  return { state: severity, summary: severity, accounts, route, ...times(v, now, MAX_QUOTA_LIFETIME_MS, lifetimeFloor) };
}
/** No model names or free text cross the bus into the Google row. */
export function googleStatus(value: unknown, now = Date.now()): LimitsSnapshot | undefined {
  const v = record(value);
  if (!v || (v.state !== "ok" && v.state !== "unknown")) return;
  const status = value as Exclude<GoogleStatus, { state: "absent" }>;
  const checkedAt = number(status.checkedAt, now) ?? 0;
  const percent = status.state === "ok" ? number(status.remaining, 100) : undefined;
  const resetsAt = status.state === "ok" ? number(status.resetsAt, 8.64e15) : undefined;
  const available = checkedAt > 0 && percent !== undefined && resetsAt !== undefined && resetsAt > now;
  const window: LimitsWindow = available
    ? { name: "month", percent, amount: `${percent.toFixed(1)}%`, resetsAt, unavailable: false }
    : { name: "month", unavailable: true };
  const severity = available ? percent <= 10 ? "warning" : "ok" : "unknown";
  return { state: severity, summary: severity, checkedAt, staleAfter: 300_000,
    accounts: [{ label: "Google", order: 1050, state: available ? "ok" : "unknown", windows: [window] }],
    route: { state: "unknown" } };
}

/** A poll can fall just before the five-minute limit. Show the age until the next poll, never cross a reset. */
export function currentGoogle(snapshot: LimitsSnapshot | undefined, now: number): LimitsSnapshot | undefined {
  if (!snapshot || snapshot.state === "unknown") return snapshot;
  const account = snapshot.accounts[0], window = account.windows[0];
  if ((window.resetsAt ?? 0) <= now) return googleStatus({ state: "unknown", checkedAt: snapshot.checkedAt }, now);
  if (freshness(snapshot, now) === "fresh") return snapshot;
  const minutes = Math.floor((now - snapshot.checkedAt) / 60_000);
  return { ...snapshot, accounts: [{ ...account, windows: [{ ...window, amount: `${window.amount} (${minutes}m old)` }] }] };
}

/** Copilot quota as one `Copilot` account after the Codex accounts. `absent` or a malformed value clears the meter. */
export function copilotStatus(value: unknown, now = Date.now(), lifetimeFloor = 0): (LimitsSnapshot & { source?: string; plan?: string }) | undefined {
  const v = record(value);
  if (!v || !Array.isArray(v.windows) || (v.state !== "ok" && v.state !== "error")) return;
  const typed = value as CopilotStatusSnapshot;
  const windows: LimitsWindow[] = [];
  let severity: StatusState = v.state === "error" ? "error" : "ok";
  for (const raw of typed.windows.slice(0, 4)) {
    const w = record(raw);
    if (!w || !["premium", "chat", "compl"].includes(String(w.label))) continue;
    const percent = number(w.remainingPercent, 100);
    if (percent === undefined) { windows.push({ name: String(w.label), unavailable: true }); continue; }
    windows.push({ name: String(w.label), percent, unavailable: false, resetsAt: resetEpoch(w.resetsAt), remaining: number(w.remaining), entitlement: number(w.entitlement) });
    if (percent <= 10 && severity === "ok") severity = "warning";
  }
  // A plan whose every quota is unlimited has nothing to meter.
  if (severity !== "error" && !windows.length) return;
  const source = typeof v.source === "string" && /^[a-z-]{1,16}$/.test(v.source) ? v.source : undefined;
  const plan = typeof v.plan === "string" && /^[a-z_]{1,40}$/.test(v.plan) ? v.plan : undefined;
  return { state: severity, summary: severity, accounts: [{ label: "Copilot", order: 1000, state: v.state === "error" ? "error" : "ok", windows }],
    route: { state: "unknown" }, source, plan, ...times(v, now, MAX_QUOTA_LIFETIME_MS, lifetimeFloor) };
}
/** Mirrors the plan values of the Anthropic extension. Any other value never crosses the boundary. */
const ANTHROPIC_PLANS = new Set(["free", "pro", "max", "team", "enterprise"]);
/** The `7d` window and the known model-scoped weekly windows. Any other label, `5h` too, never crosses the boundary. */
const ANTHROPIC_WINDOWS = new Set(["7d", "opus", "sonnet", "fable"]);
const ANTHROPIC_SOURCES = new Set(["claude-code", "pi"]);
/** The slots of the account store (`claude-account`). Any other slot never crosses the boundary. */
const ANTHROPIC_SLOTS = new Set<string>(CLAUDE_ACCOUNT_SLOTS);
/** The windows of one reading through the label allow-list, and the severity they give. */
function anthropicWindows(rawWindows: unknown, state: unknown): { windows: LimitsWindow[]; severity: StatusState } {
  const windows: LimitsWindow[] = [];
  // `unknown`: the last request failed and the windows are the last good reading. It shows no error chip.
  let severity: StatusState = state === "error" ? "error" : state === "unknown" ? "unknown" : "ok";
  // The label filter comes first, so unknown windows cannot push a known one out of the row.
  for (const raw of Array.isArray(rawWindows) ? rawWindows : []) {
    if (windows.length >= ANTHROPIC_WINDOWS.size) break;
    const w = record(raw);
    if (!w || typeof w.label !== "string" || !ANTHROPIC_WINDOWS.has(w.label)) continue;
    const percent = number(w.remainingPercent, 100);
    if (percent === undefined) continue;
    windows.push({ name: w.label, percent, unavailable: false, resetsAt: resetEpoch(w.resetsAt) });
    if (percent <= 10 && severity !== "error") severity = "warning";
  }
  return { windows, severity };
}
const accountState = (state: unknown): StatusState => state === "error" ? "error" : state === "unknown" ? "unknown" : "ok";
const rankState = (s: StatusState) => ({ ok: 0, unknown: 1, warning: 2, error: 3 })[s];
/**
 * Anthropic quota as one `Claude` account after the Codex accounts and before Copilot. With an account store, one
 * `Claude<slot>` account per slot (`Claude1`, `Claude2`, `Claude3`); the active one has the label mark `*`. `absent`
 * or a malformed value clears the meter.
 */
export function anthropicStatus(value: unknown, now = Date.now(), lifetimeFloor = 0): (LimitsSnapshot & { source?: string; plan?: string }) | undefined {
  const v = record(value);
  if (!v || !Array.isArray(v.windows) || (v.state !== "ok" && v.state !== "error" && v.state !== "unknown")) return;
  const typed = value as AnthropicStatusSnapshot;
  const source = typeof v.source === "string" && ANTHROPIC_SOURCES.has(v.source) ? v.source : undefined;
  const plan = typeof v.plan === "string" && ANTHROPIC_PLANS.has(v.plan) ? v.plan : undefined;
  if (Array.isArray(v.accounts)) {
    const accounts: LimitsAccount[] = [];
    let severity: StatusState = "ok";
    let earliest: { checkedAt: number; staleAfter: number } | undefined;
    let hasUntimed = false;
    const consider = (timing: { checkedAt: number; staleAfter: number }) => {
      if (timing.checkedAt <= 0) return;
      if (!earliest || timing.checkedAt + timing.staleAfter < earliest.checkedAt + earliest.staleAfter) earliest = timing;
    };
    for (const raw of v.accounts.slice(0, ANTHROPIC_SLOTS.size)) {
      const a = record(raw);
      if (!a || typeof a.slot !== "string" || !ANTHROPIC_SLOTS.has(a.slot) || accounts.some(x => x.order === 900 + Number(a.slot))) continue;
      if (a.state !== "ok" && a.state !== "error" && a.state !== "unknown") continue;
      const { windows, severity: s } = anthropicWindows(a.windows, a.state);
      // Only the literal boolean crosses. An expired login is never an error: it keeps its last windows, or none.
      const expired = a.expired === true && a.state !== "error";
      if (s !== "error" && !windows.length && !expired) continue;
      const accountPlan = typeof a.plan === "string" && ANTHROPIC_PLANS.has(a.plan) ? a.plan : undefined;
      accounts.push({ label: `Claude${a.slot}${a.active === true ? "*" : ""}`, order: 900 + Number(a.slot), state: accountState(a.state),
        windows: a.state === "error" ? [] : windows, ...(accountPlan ? { plan: accountPlan } : {}), ...(expired ? { expired: true as const } : {}) });
      if (rankState(s) > rankState(severity)) severity = s;
      // Expired rows carry their own mark and do not make the group stale. A saved reading keeps its own deadline
      // independent of the footer's health poll minimum; other rows take the minimum before the earliest deadline wins.
      if (!expired) {
        if (number(a.checkedAt) !== undefined && number(a.staleAfter) !== undefined) {
          consider(a.saved === true
            ? times(a, now, MAX_QUOTA_LIFETIME_MS + READING_GRACE_MS, 0)
            : times(a, now, MAX_QUOTA_LIFETIME_MS, lifetimeFloor));
        } else hasUntimed = true;
      }
    }
    if (!accounts.length) return;
    accounts.sort((a, b) => a.order - b.order);
    if (hasUntimed) consider(times(v, now, MAX_QUOTA_LIFETIME_MS + READING_GRACE_MS, lifetimeFloor));
    const timing = earliest ?? { checkedAt: 0, staleAfter: 0 };
    return { state: severity, summary: severity, accounts, route: { state: "unknown" }, source, plan, ...timing };
  }
  const { windows, severity } = anthropicWindows(typed.windows, v.state);
  // A reading with no valid window has nothing to meter.
  if (severity !== "error" && !windows.length) return;
  return { state: severity, summary: severity, accounts: [{ label: "Claude", order: 900, state: accountState(v.state), windows: v.state === "error" ? [] : windows, ...(plan ? { plan } : {}) }],
    route: { state: "unknown" }, source, plan, ...times(v, now, MAX_QUOTA_LIFETIME_MS, lifetimeFloor) };
}
/**
 * The `7d` window of one pool, with the pool name in front of the window name: `Gemini 7d`, `Claude 7d`. Alert keys and texts
 * stay distinct per pool. A `5h` window of a caller or an old cache is left out.
 */
const poolWindows = (pool: string, windows: LimitsWindow[]): LimitsWindow[] => windows.filter(w => w.name === "7d").map(w => ({ ...w, name: `${pool} ${w.name}` }));
/**
 * The Antigravity reading as one `Antigravity` account after Copilot: the Gemini pool, then the first group whose name starts
 * with Claude ("Claude and GPT models"). A reading with no window in either pool has nothing to meter.
 * The lifetime is three poll periods, so one skipped or failed poll shows no `stale`.
 */
export function antigravityStatus(result: AntigravityResult, lifetimeFloor = 0): DashboardSnapshot["antigravity"] {
  if (result.kind !== "reading") return;
  const claude = result.reading.other.find(g => /^Claude\b/i.test(g.name));
  const windows = [...poolWindows("Gemini", result.reading.windows), ...poolWindows("Claude", claude?.windows ?? [])];
  if (!windows.length) return;
  let severity: StatusState = "ok";
  for (const w of windows) if ((w.percent ?? 100) <= 10) severity = "warning";
  return { state: severity, summary: severity, accounts: [{ label: "Antigravity", order: 1100, state: "ok", windows }],
    route: { state: "unknown" }, other: result.reading.other, checkedAt: result.at, staleAfter: Math.max(3 * ANTIGRAVITY_POLL_MS, lifetimeFloor) };
}

/** The window name of a budget by its reset interval; `total` for a limit that never resets. */
const BUDGET_WINDOWS: Readonly<Record<string, string>> = { daily: "daily", weekly: "weekly", monthly: "month" };
/** The fixed US dollar scale of the OpenRouter chip: empty at $0 left, full at $25 left or more. */
export const OPENROUTER_SCALE_DOLLARS = 25;
/**
 * The money that the key can still spend. The account balance when the credits endpoint answered; the limit left
 * (limit less spend) when it did not, or when the limit left is smaller than the balance. `undefined` with neither.
 */
export function openrouterLeft(reading: { limit?: number; spent: number; balance?: number }): { left: number; source: "balance" | "limit" } | undefined {
  const limitLeft = reading.limit !== undefined && reading.limit > 0 ? reading.limit - reading.spent : undefined;
  if (reading.balance !== undefined && (limitLeft === undefined || reading.balance <= limitLeft)) return { left: reading.balance, source: "balance" };
  return limitLeft !== undefined ? { left: limitLeft, source: "limit" } : undefined;
}
/**
 * The OpenRouter money left as one `OpenRouter` account after Antigravity. The chip fills with the money left on a fixed $25
 * scale and shows the dollars (`left $18.18`); a limit chip (no balance, or a smaller limit left) is named by the reset
 * interval and keeps the reset time. The low alert of the other quota rows uses the same percent, so an empty chip is the alarm.
 * The note says where the amount comes from. The lifetime is three poll periods.
 */
export function openrouterStatus(result: OpenRouterResult, lifetimeFloor = 0): DashboardSnapshot["openrouter"] {
  if (result.kind !== "reading" || !(result.reading.limit > 0)) return;
  const { limit, spent, interval, resetsAt, balance } = result.reading;
  const { left, source } = openrouterLeft(result.reading)!;
  const percent = Math.max(0, Math.min(100, left / OPENROUTER_SCALE_DOLLARS * 100));
  const severity: StatusState = percent <= 10 ? "warning" : "ok";
  const window = source === "balance" ? { name: "left", percent, amount: dollars(left), unavailable: false }
    : { name: BUDGET_WINDOWS[interval ?? ""] ?? "total", percent, amount: dollars(left), unavailable: false, resetsAt };
  const note = source === "balance" ? { full: `${dollars(left)} left of the balance`, short: `${dollars(left)} left` }
    : { full: `${dollars(left)} left of the key limit${balance === undefined ? " (no balance)" : ""}`, short: `${dollars(left)} left (limit)` };
  return { state: severity, summary: severity, spent, limit, ...(interval ? { interval } : {}), ...(balance !== undefined ? { balance } : {}),
    accounts: [{ label: "OpenRouter", order: 1200, state: "ok", windows: [window], note }],
    route: { state: "unknown" }, checkedAt: result.at, staleAfter: Math.max(3 * OPENROUTER_POLL_MS, lifetimeFloor) };
}

export type HealthFetch = typeof fetch;
export type OkknowCheck = typeof checkOkknow;
export type ServrCheck = typeof checkServr;
export type AntigravityCheck = (track: (stop: () => void) => () => void, options: Pick<AntigravityOptions, "usage">) => Promise<AntigravityResult>;
export type OpenRouterCheck = (track: (stop: () => void) => () => void, options: Pick<OpenRouterOptions, "key">) => Promise<OpenRouterResult>;
export class HealthAdapter {
  private controllers = new Set<AbortController>();
  private disposed = false;
  private fetcher: HealthFetch;
  private okknowCheck: OkknowCheck;
  private servrCheck: ServrCheck;
  private antigravityCheck: AntigravityCheck;
  private openrouterCheck: OpenRouterCheck;
  private stops = new Set<() => void>();
  constructor(fetcher: HealthFetch = fetch, okknowCheck: OkknowCheck = checkOkknow, servrCheck: ServrCheck = checkServr, antigravityCheck: AntigravityCheck = checkAntigravity,
    openrouterCheck: OpenRouterCheck = checkOpenRouter) {
    this.fetcher = fetcher; this.okknowCheck = okknowCheck; this.servrCheck = servrCheck; this.antigravityCheck = antigravityCheck; this.openrouterCheck = openrouterCheck;
  }
  /** The OpenRouter budget from the key endpoint, in the background, through the shared reading of the computer. */
  async openrouter(key?: OpenRouterOptions["key"]): Promise<OpenRouterResult> {
    if (this.disposed) return { kind: "failed" };
    return this.openrouterCheck(stop => { this.stops.add(stop); return () => this.stops.delete(stop); }, { key });
  }
  /** The Antigravity reading from `agy -p "/usage"`, in the background, through the shared reading of the computer. */
  async antigravity(usage: "auto" | "on" = "auto"): Promise<AntigravityResult> {
    if (this.disposed) return { kind: "failed" };
    return this.antigravityCheck(stop => { this.stops.add(stop); return () => this.stops.delete(stop); }, { usage });
  }
  /** The okknow state from its CLI, in the background. `undefined`: okknow has no origin or no CLI. */
  async okknow(): Promise<OkknowState | undefined> {
    if (this.disposed) return undefined;
    return this.okknowCheck(stop => { this.stops.add(stop); return () => this.stops.delete(stop); });
  }
  /** The servr state from the `servr` CLI, in the background. `undefined`: no CLI. */
  async servr(): Promise<ServrServer | undefined> {
    if (this.disposed) return undefined;
    return this.servrCheck(stop => { this.stops.add(stop); return () => this.stops.delete(stop); });
  }
  /** The sign of the hourly check of failed and waiting OpenViking extractions, from its state file. `undefined`: no sign. */
  extraction(): ExtractionAlarm | undefined {
    return this.disposed ? undefined : extractionAlarm();
  }
  async check(source: "OK" | "OV", url: string, timeout: number, lifetime: number): Promise<IntegrationSnapshot> {
    const controller = new AbortController();
    this.controllers.add(controller);
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      if (this.disposed) throw new Error("stopped");
      const response = await Promise.race([
        this.fetcher(url, { method: "GET", redirect: "error", signal: controller.signal, cache: "no-store" }),
        new Promise<never>((_, reject) => {
          controller.signal.addEventListener("abort", () => reject(new Error("stopped")), { once: true });
          timer = setTimeout(() => controller.abort(), timeout);
        }),
      ]);
      // Do not read or log the body, headers, URL, or error text.
      void response.body?.cancel().catch(() => {});
      return { source, state: response.ok ? "ok" : "error", summary: response.ok ? "accessible" : "unavailable", checkedAt: Date.now(), staleAfter: lifetime };
    } catch {
      return { source, state: "error", summary: "unavailable", checkedAt: Date.now(), staleAfter: lifetime };
    } finally {
      clearTimeout(timer); controller.abort(); this.controllers.delete(controller);
    }
  }
  dispose(): void {
    this.disposed = true; for (const controller of this.controllers) controller.abort(); this.controllers.clear();
    for (const stop of this.stops) stop(); this.stops.clear();
  }
}
