import type { ContextState } from "../context-meter/snapshot.ts";

export type StatusState = "ok" | "warning" | "error" | "unknown";
export interface StatusSnapshot {
  state: StatusState;
  summary: string;
  details?: string[];
  checkedAt: number;
  staleAfter: number;
}
export interface ContextService {
  render(width: number): string[];
  /** Semantic state: totals, stage, thresholds, weights. The footer never computes its own percentage or stage. */
  state(): ContextState;
  report(): string;
  subscribe(listener: () => void): () => void;
  dispose(): void;
}
export interface GitSnapshot extends StatusSnapshot {
  repo?: string; branch?: string; worktree?: string; worktrees?: number;
  staged?: number; unstaged?: number; untracked?: number; ahead?: number; behind?: number;
}
export type IntegrationSource = "MCP" | "OK" | "OV" | "Wiki" | "Hermes" | "work";
export interface IntegrationSnapshot extends StatusSnapshot {
  source: IntegrationSource;
  active?: number; configured?: number; failed?: number;
  working?: number; blocked?: number; done?: number; prompts?: number;
  background?: number; dirty?: number; review?: boolean; deploy?: boolean;
  index?: "ready" | "building" | "unknown";
  failedNames?: string[];
}
export interface LimitsWindow {
  name: string; percent?: number; unavailable: boolean; resetsAt?: number; remaining?: number; entitlement?: number;
  /** Display text in place of the rounded percent, for example `$18.18` or `99.9%`. */ amount?: string;
}
/**
 * The saved subscription period end of a Codex account: cached evidence, never a billing date. `endsAt` is absent when the source
 * gave no valid date. `providerCheckedAt` is the provider's last check; `collectedAt` is only the local read.
 */
export interface LimitsPeriod { source: "token-file"; endsAt?: number; providerCheckedAt?: number; collectedAt?: number }
export interface LimitsAccount {
  label: string; order: number; state: StatusState; windows: LimitsWindow[];
  /** Allowlisted Codex plan, e.g. `pro_lite`. */ plan?: string;
  /** `false`: the account is configured but has no login. The footer shows `no login` and raises no alert. */
  login?: false;
  /** `true`: the saved login is past its expiry (a Claude slot that is not live). The windows are the last reading, or none. The footer shows `login expired` and raises no error. */
  expired?: true;
  /** Codex accounts with a token file only. Kept apart from the windows and their reset times. */
  period?: LimitsPeriod;
  /** A short fact after the chips of a stacked row, in a long and a short form; for example the source of the OpenRouter money left. Never an alert. */
  note?: { full: string; short: string };
}
export interface LimitsSnapshot extends StatusSnapshot {
  /** Stable identity order: Codex1, Codex2, ... Never sorted by severity, percent, route, or refresh order. */
  accounts: LimitsAccount[];
  /** `selected` is a gateway account name of the form codexN. */
  route: { state: StatusState; selected?: string };
}
export type AgentState = "idle" | "working" | "waiting" | "compacting" | "retrying" | "failed";
export interface SessionSnapshot {
  state: AgentState; provider: string; model: string; thinking: string;
  cwd: string; startedIn: string; hostname: string; remote: boolean; session: string; startedAt: number;
  input: number; output: number; cacheRead: number; cacheWrite: number; cost: number;
  tools: number; pending: boolean;
}
export interface MemoryActivity {
  running: string[];
  last?: string;
  failed?: boolean;
}
/** The one word of `okknow --json doctor` that the OpenKnowledge row shows. */
export type OkknowState = "connected" | "no-credentials" | "unreachable" | "auth-failed" | "error";
/** The state word of `servr --json status` that the servr row shows. `unconfigured` gives no row; an unknown word is `error`. */
export type ServrState = "running" | "stopped" | "error";
/** `url`: the index page, only an http(s) URL with no control character. It is the link target of the row, never row text. */
export interface ServrServer { state: ServrState; url?: string }
/** The sign of the hourly check of OpenViking extractions. `waiting`: archives without a result, or a pause of OpenViking. `no-check`: the check gives no current result. */
export type ExtractionAlarm = { kind: "failing"; percent: number; streak: number } | { kind: "waiting"; archives: number; paused: boolean } | { kind: "no-check" };
export interface MemorySnapshot {
  ov?: MemoryActivity & { added?: number; pendingTokens?: number; threshold?: number; extraction?: ExtractionAlarm };
  /** Present when okknow has an origin, or when the session called an okknow MCP tool. */
  ok?: MemoryActivity & { state?: OkknowState };
  wiki?: MemoryActivity & { state: StatusState; model?: string; sessionModel?: boolean; recalled?: number; suggestCapture: boolean };
  /** Present when the module `servr` has a CLI, and the setting `showServr` is on. */
  servr?: ServrServer;
}
/**
 * Why there is no `Antigravity` row: `no-agy` (not on the PATH), `no-sign-in` (no sign-in file in `auto`), `back-off` (a sign-in
 * request or a stopped run, until `until`), `api-key` (exit code 2) or `off` (the setting).
 */
export type AntigravityAbsence = { reason: "no-agy" | "no-sign-in" | "api-key" | "off" } | { reason: "back-off"; until: number };
/**
 * Why there is no `OpenRouter` row: `no-key` (no key in `OPENROUTER_API_KEY` or the `openrouter` provider of Pi), `no-limit`
 * (the key has no budget limit), `rejected` (the key endpoint refused the key) or `off` (the setting).
 */
export type OpenRouterAbsence = { reason: "no-key" | "no-limit" | "zero-limit" | "rejected" | "off" };
export interface DashboardSnapshot {
  session: SessionSnapshot; git: GitSnapshot; limits?: LimitsSnapshot;
  /** GitHub Copilot quota, one account ordered after every Codex account. Absent when no local credential reached the endpoint. */
  copilot?: LimitsSnapshot & { source?: string; plan?: string };
  /** Anthropic subscription quota, one `Claude` account after every Codex account and before Copilot. Absent when no active credential gave a reading. */
  anthropic?: LimitsSnapshot & { source?: string; plan?: string };
  /** Google AI Ultra's monthly allowance, separate from the weekly Antigravity pool. */
  google?: LimitsSnapshot;
  /** Antigravity quota, one `Antigravity` account after Google: the Gemini group. `other`: the groups that only the report shows. Absent with no reading. */
  antigravity?: LimitsSnapshot & { other: { name: string; windows: LimitsWindow[] }[] };
  /** Why the footer shows no `Antigravity` row; only `/ops-footer report` shows it. Absent with a row, or with no known reason. */
  antigravityAbsent?: AntigravityAbsence;
  /** The budget of the OpenRouter API key, one `OpenRouter` account after Antigravity. Absent with no reading. */
  openrouter?: LimitsSnapshot & { spent: number; limit: number; interval?: string; balance?: number };
  /** Why the footer shows no `OpenRouter` row; only `/ops-footer report` shows it. */
  openrouterAbsent?: OpenRouterAbsence;
  integrations: IntegrationSnapshot[]; extensionStatuses: number; conflict: boolean;
  languageStatus?: string;
  memory?: MemorySnapshot;
}
export const OWNERSHIP = "tenantext:ops-footer:ownership";
export const OWNERSHIP_QUERY = "tenantext:ops-footer:query";
export const INTEGRATION_STATUS = "tenantext:ops-footer:status";
export const CODEX_STATUS = "tenantext:codex:status";
export const CODEX_REFRESH = "tenantext:codex:refresh";
export const COPILOT_STATUS = "tenantext:copilot:status";
export const COPILOT_REFRESH = "tenantext:copilot:refresh";
export const GOOGLE_STATUS = "tenantext:google-ultra:status";
export const GOOGLE_REFRESH = "tenantext:google-ultra:refresh";
export const ANTHROPIC_STATUS = "tenantext:anthropic:status";
export const ANTHROPIC_REFRESH = "tenantext:anthropic:refresh";
