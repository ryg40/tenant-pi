import { readStoredCredential, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";
import { existsSync } from "node:fs";
import { agentDir } from "../../src/agent-dir.ts";
import { CACHED_LIMITS_MS, codexSource, visibleCodexReading, type CodexCollection, type CodexReading } from "../../shared/codex-cache.mjs";
import { codexMeterEnabled } from "../../shared/quota-meters.mjs";
import type { CodexAccountConfig } from "./settings.ts";
import { fetchCodexLimits, type CodexLimitsResult, type CodexPlan } from "./limits.ts";
import { readSubscription, type CodexSubscription } from "./subscription.ts";
import { readTokenFile, tokenFileNoLogin } from "./token-file.ts";

export const CODEX_STATUS_EVENT = "tenantext:codex:status";
export const CODEX_REFRESH_EVENT = "tenantext:codex:refresh";
export interface CodexStatusSnapshot {
	checkedAt: number;
	staleAfter: number;
	/**
	 * `plan` is an allowlisted, normalized value. It is absent when the payload did not report one or the fetch failed.
	 * `login: false` marks a configured account that has no login. Its state is `unknown` and it has no windows.
	 * `subscription` is the saved period end of an account with a token file, read again at each collection. Absent for a
	 * Pi login (an unsupported source) and for an account with no login. Older snapshots without it stay valid.
	 */
	accounts: Array<{ provider: string; label: string; state: "ok" | "error" | "unknown"; login?: false; plan?: CodexPlan; windows: Array<{
		label: string; remainingPercent: number; resetsAt?: string; unavailable?: boolean;
	}>; subscription?: CodexSubscription }>;
	/** Account names are the gateway service names codex1, codex2, codex3, ... */
	routing?: { state: "ok" | "error" | "unknown"; selectedAccount?: string; preferredAccount?: string;
		blockedUntil?: string; quotaCacheSeconds?: number; summary?: string };
}
/** Errors that mean the login owner has not refreshed the token yet, not that the account is unusable. */
export const CREDENTIAL_ERRORS = new Set(["Token file unreadable or expired", "OAuth access token not found", "HTTP 401"]);
/** The account is configured but nobody logged in. This is not a failure: the footer shows `no login` and no alert. */
export const NO_LOGIN_ERROR = "No login";
/** The longest time a last good reading stands in for a credential failure. */
export { CACHED_LIMITS_MS };
/**
 * A request inside this time gets the cached reading, so a burst of requests gives one fetch. It stays below the footer's
 * default poll time (60 seconds). A reading gets its time when the fetch ends, so a skip time equal to the poll time
 * skips every second poll.
 */
export const CODEX_REFRESH_MIN_MS = 30_000;
/** The lifetime of a reading: two default poll times, so one late poll does not make it stale. */
export const CODEX_STALE_AFTER_MS = 120_000;
type SnapshotAccount = CodexStatusSnapshot["accounts"][number];
export type AccountLimits = Array<{ account: CodexAccountConfig; result: CodexLimitsResult }>;
export type LimitsCollector = (accounts: CodexAccountConfig[], signal: AbortSignal) => Promise<AccountLimits>;

/**
 * Accounts with a token file or a stored Pi login. An account with neither is not configured here, so the footer omits it.
 * A configured token file decides alone: another client owns that login, so a stale Pi login does not count.
 * `explicit` means the user listed the accounts in a settings file. Then an account with no token file setting and no
 * Pi login stays in the list, and the footer shows `no login` for it.
 */
export function presentAccounts(accounts: CodexAccountConfig[], read: (provider: string) => unknown = readStoredCredential,
	exists: (path: string) => boolean = existsSync, explicit = false): CodexAccountConfig[] {
	return accounts.filter((account) => {
		try { return account.tokenFile ? exists(account.tokenFile) : explicit || read(account.provider) !== undefined; } catch { return false; }
	});
}

/** Limits from the account's token file when configured, otherwise from the Pi login. Read-only: the login owner refreshes. */
export async function accountLimits(account: CodexAccountConfig, signal: AbortSignal,
	fetchLimits: typeof fetchCodexLimits = fetchCodexLimits, readToken: typeof readTokenFile = readTokenFile,
	readCredential: (provider: string) => unknown = readStoredCredential,
	noLogin: (path: string) => boolean = tokenFileNoLogin): Promise<CodexLimitsResult> {
	if (account.tokenFile) {
		const token = readToken(account.tokenFile);
		if (token) return fetchLimits(account, token.access, signal, token.accountId);
		// Empty values mean no login. An expired token or an unreadable file keeps the credential error.
		return { success: false, error: noLogin(account.tokenFile) ? NO_LOGIN_ERROR : "Token file unreadable or expired" };
	}
	const credential = readCredential(account.provider) as { type?: string; expires?: number; access?: string } | undefined;
	if (credential === undefined) return { success: false, error: NO_LOGIN_ERROR };
	const access = credential?.type === "oauth" && (credential.expires ?? 0) > Date.now() ? credential.access : undefined;
	return fetchLimits(account, access, signal);
}

/** `explicit` keeps a listed account that has no credential, so the footer can show `no login` for it. */
export const collectLimitsFor = (explicit: boolean): LimitsCollector => async (accounts, signal) => Promise.all(
	accounts.filter(account => (explicit && !account.tokenFile) || codexSource(account, agentDir()) !== false).map(async (account) => {
		try {
			// Read-only: the login owner refreshes. The footer never rotates OAuth tokens.
			const result = await accountLimits(account, signal);
			// The SDK also returns undefined for an unreadable auth file. Only a definite absence clears history.
			if (!account.tokenFile && !result.success && result.error === NO_LOGIN_ERROR && codexSource(account, agentDir()) !== false) {
				return { account, result: { success: false as const, error: "OAuth access token not found" } };
			}
			return { account, result };
		} catch { return { account, result: { success: false as const, error: "Account limits unavailable" } }; }
	}),
);
export const collectLimits: LimitsCollector = collectLimitsFor(false);

export function createCodexStatus(pi: ExtensionAPI, accounts: CodexAccountConfig[], collect: LimitsCollector = collectLimits,
	readPeriod: typeof readSubscription = readSubscription,
	share?: (snapshot: CodexStatusSnapshot | undefined, collection: CodexCollection | { startedAt: number; polling: string[] }) => CodexReading | undefined) {
	let ctx: ExtensionContext | undefined;
	let stopped = false;
	let requested = false;
	let controller: AbortController | undefined;
	let pending: Promise<AccountLimits> | undefined;
	let cached: AccountLimits = [];
	let lastAttempt = 0;
	// Last successful plan and windows per provider. A gateway refreshes its token only on use, so an idle gateway's expired token
	// shows the last reading (state unknown, no error chip) until a window resets or the reading is a day old.
	const lastGood = new Map<string, { at: number; account: SnapshotAccount }>();
	let snapshot: CodexStatusSnapshot = { checkedAt: 0, staleAfter: CODEX_STALE_AFTER_MS, accounts: [], routing: {
		state: "unknown", summary: "Gateway status unavailable.",
	} };
	const enabled = (account: { provider: string }) => codexMeterEnabled(account.provider);
	const publish = () => {
		const visible = { ...snapshot, accounts: snapshot.accounts.filter(enabled) };
		const goodAt = Object.fromEntries([...lastGood].map(([id, good]) => [id, good.at]));
		if (!stopped) pi.events.emit(CODEX_STATUS_EVENT, structuredClone(visibleCodexReading(visible, goodAt, Date.now())));
	};
	// The period end comes from the current file only. It never rides on a last good reading, and a no login row clears it.
	const withPeriod = (entry: SnapshotAccount, now: number): SnapshotAccount => {
		const { subscription: _previous, ...rest } = entry;
		const tokenFile = accounts.find((account) => account.provider === entry.provider)?.tokenFile;
		return tokenFile && entry.login !== false ? { ...rest, subscription: readPeriod(tokenFile, now) } : rest;
	};
	const refresh = (force = false): Promise<AccountLimits> => {
		if (stopped || !ctx || ctx.signal?.aborted) return Promise.resolve([]);
		// Drop disabled rows before a throttle, timeout or in-flight request can keep them visible.
		const shown = snapshot.accounts.filter(enabled);
		if (shown.length !== snapshot.accounts.length) publish();
		if (pending) return pending;
		if (!force && lastAttempt && Date.now() - lastAttempt < CODEX_REFRESH_MIN_MS) {
			// A throttled request sends no quota request, but it reads the local period end again.
			const now = Date.now();
			snapshot = { ...snapshot, accounts: snapshot.accounts.map((entry) => enabled(entry) ? withPeriod(entry, now) : entry) };
			publish();
			return Promise.resolve(cached.filter(({ account }) => enabled(account)));
		}
		const eligible = accounts.filter(enabled);
		if (!eligible.length) { publish(); return Promise.resolve([]); }
		controller = new AbortController();
		const deadline = setTimeout(() => controller?.abort(), 16_000);
		deadline.unref();
		const signals = [controller.signal];
		if (ctx.signal) signals.push(ctx.signal);
		const signal = AbortSignal.any(signals);
		let done = false;
		const task = (async () => {
			let onAbort: () => void = () => {};
			try {
				const cancelled = new Promise<AccountLimits>((resolve) => {
					onAbort = () => resolve([]);
					if (signal.aborted) onAbort();
					else signal.addEventListener("abort", onAbort, { once: true });
				});
				const startedAt = performance.timeOrigin + performance.now();
				// Register the pending start before the collector reads any credential so a concurrent logout observes it.
				if (!stopped && !signal.aborted) share?.(undefined, { startedAt, polling: eligible.map((account) => account.provider) });
				const collected = stopped || signal.aborted ? [] : await Promise.race([collect(eligible, signal), cancelled]);
				const results = collected.filter(({ account }) => enabled(account));
				if (stopped || signal.aborted) return [];
				cached = results;
				const removed: string[] = [];
				for (const account of eligible) {
					if (!collected.some(r => r.account.provider === account.provider && (r.result.success || r.result.error !== NO_LOGIN_ERROR))) {
						removed.push(account.provider);
						lastGood.delete(account.provider);
					}
				}
				const now = Date.now();
				lastAttempt = now;
				snapshot = { ...snapshot, checkedAt: now, accounts: results.map(({ account, result }): SnapshotAccount => {
					if (!result.success && result.error === NO_LOGIN_ERROR) {
						return { provider: account.provider, label: account.provider === "openai-codex" ? "Codex 1" : `Codex ${account.provider.split("-").at(-1)}`,
							state: "unknown" as const, login: false as const, windows: [] };
					}
					const current: SnapshotAccount = {
						provider: account.provider,
						label: account.provider === "openai-codex" ? "Codex 1" : `Codex ${account.provider.split("-").at(-1)}`,
						state: result.success ? (result.windows.some((window) => !window.unavailable) ? "ok" : "unknown") : "error",
						...(result.success && result.plan ? { plan: result.plan } : {}),
						windows: result.success ? result.windows.map((window) => ({ label: window.label, remainingPercent: window.remainingPercent,
							resetsAt: window.resetsAt?.toISOString(), unavailable: window.unavailable })) : [],
					};
					if (current.state === "ok") lastGood.set(account.provider, { at: now, account: current });
					if (result.success || !CREDENTIAL_ERRORS.has(result.error)) return current;
					const last = lastGood.get(account.provider);
					const reset = last?.account.windows.some((window) => window.resetsAt !== undefined && Date.parse(window.resetsAt) <= now);
					return last && !reset && now - last.at < CACHED_LIMITS_MS ? { ...last.account, state: "unknown" as const } : current;
				}).map((entry) => withPeriod(entry, now)) };
				if (share) {
					// Keep skipped slots and slots hidden during a request, but never a logout or an absent source.
					const hidden = accounts.filter(a => !eligible.includes(a)).map(a => a.provider);
					for (const row of collected) {
						if (!results.includes(row) && (row.result.success || row.result.error !== NO_LOGIN_ERROR)) hidden.push(row.account.provider);
					}
					const credentialErrors = results.filter(r => !r.result.success && CREDENTIAL_ERRORS.has(r.result.error)).map(r => r.account.provider);
					const reading = share(snapshot, { startedAt, hidden, credentialErrors, removed });
					if (reading?.snapshot) {
						// The locked merge can supersede a local result, including its fallback for the next poll.
						snapshot = { ...snapshot, ...reading.snapshot };
						// Omit providers superseded by a newer reading or logout, keeping unaffected local results.
						cached = results.filter(({ account, result }) => {
							const winnerStart = reading.starts?.[account.provider] ?? reading.startedAt;
							if (typeof winnerStart === "number" && winnerStart > startedAt) return false;
							return !result.success || snapshot.accounts.some(row => row.provider === account.provider && row.login !== false);
						});
						lastGood.clear();
						for (const account of snapshot.accounts) {
							const at = reading.goodAt[account.provider];
							if (at) lastGood.set(account.provider, { at, account });
						}
					}
				}
				publish();
				return cached;
			} catch { return []; }
			finally { done = true; clearTimeout(deadline); signal.removeEventListener("abort", onAbort); pending = undefined; controller = undefined; }
		})();
		if (!done) pending = task;
		return task;
	};
	const unsubscribe = pi.events.on(CODEX_REFRESH_EVENT, () => {
		if (!ctx) requested = true;
		else void refresh();
	});
	pi.on("session_start", (_event, latest) => {
		ctx = latest;
		publish();
		if (requested) { requested = false; void refresh(); }
	});
	pi.on("model_select", (_event, latest) => { ctx = latest; });
	pi.on("session_shutdown", () => { stopped = true; ctx = undefined; controller?.abort(); unsubscribe(); });
	return {
		refresh(latest: ExtensionContext) { ctx = latest; return refresh(true); },
		setRouting(routing: NonNullable<CodexStatusSnapshot["routing"]>) { snapshot = { ...snapshot, routing }; publish(); },
		report() {
			const routing = snapshot.routing;
			return `## Codex routing\n\n- Preferred account: ${routing?.preferredAccount ?? "not set"}.\n- Last response account: ${routing?.selectedAccount ?? "unknown"}.\n- Blocked-until time: unknown.\n- Quota cache duration: unknown.\n- ${routing?.summary ?? "Gateway status unavailable."}`;
		},
	};
}
