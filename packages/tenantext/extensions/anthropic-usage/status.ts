import { AccountError } from "../../shared/claude-accounts.mjs";
import { detectAnthropicCredentials, SOURCE_LABELS, type AnthropicCredential, type AnthropicPlan, type AnthropicSourceId, type DetectOptions } from "./detect.ts";
import type { AnthropicUsageSettings } from "./settings.ts";
import { ATTEMPT_MS, type SharedStore } from "./shared.ts";
import { fetchAnthropicUsage, type AnthropicUsageResult, type AnthropicWindow } from "./usage.ts";

export const ANTHROPIC_STATUS_EVENT = "tenantext:anthropic:status";
export const ANTHROPIC_REFRESH_EVENT = "tenantext:anthropic:refresh";

/** The longest time a last good reading stands in for a failed request. The Codex status uses the same limit. */
export const CACHED_READING_MS = 24 * 60 * 60 * 1000;
/**
 * Public bus shape. `absent` means no active credential gave a reading; the footer shows nothing. It never holds a token.
 * `unknown` means the last request failed and the windows are the last good reading; the footer shows them with no error chip.
 */
export interface AnthropicStatusSnapshot {
	checkedAt: number;
	staleAfter: number;
	state: "ok" | "error" | "absent" | "unknown";
	source?: AnthropicSourceId;
	plan?: AnthropicPlan;
	windows: AnthropicWindow[];
	error?: string;
	/** Present only with an account store (`claude-account`): one entry per slot. The fields above are then those of the active slot. */
	accounts?: AnthropicAccountSnapshot[];
}
/** One slot of the account store. `active`: the slot holds the live Claude Code login. */
export interface AnthropicAccountSnapshot {
	slot: string;
	active: boolean;
	state: AnthropicStatusSnapshot["state"];
	plan?: AnthropicPlan;
	windows: AnthropicWindow[];
	checkedAt: number;
	staleAfter: number;
	/** The saved login of a slot that is not live is past its expiry. The windows are the last good reading, or none. */
	expired?: boolean;
	/** `true`: `windows`, `checkedAt` and `staleAfter` come from a saved shared reading, not this meter's own poll. */
	saved?: boolean;
}
export interface AnthropicProbe { credential?: AnthropicCredential; result?: AnthropicUsageResult; tried: { source: AnthropicSourceId; detail: string; error?: string }[] }
export type Fetcher = (credential: AnthropicCredential, signal: AbortSignal) => Promise<AnthropicUsageResult>;

/** Try each active credential until one is accepted. Any failure but a refused login stops the walk: the next token would fail the same way. */
export async function probeAnthropic(detect: DetectOptions, signal: AbortSignal, fetcher: Fetcher = fetchAnthropicUsage): Promise<AnthropicProbe> {
	return probeCredentials(detectAnthropicCredentials(detect), signal, fetcher);
}

async function probeCredentials(credentials: AnthropicCredential[], signal: AbortSignal, fetcher: Fetcher = fetchAnthropicUsage): Promise<AnthropicProbe> {
	const tried: AnthropicProbe["tried"] = [];
	let last: AnthropicProbe = { tried };
	for (const credential of credentials) {
		if (signal.aborted) break;
		const result = await fetcher(credential, signal);
		tried.push({ source: credential.source, detail: credential.detail, error: result.success ? undefined : result.error });
		if (result.success) return { credential, result, tried };
		last = { credential, result, tried };
		if (!result.auth) break;
	}
	return last;
}

export interface AnthropicStatusOptions {
	settings: () => AnthropicUsageSettings;
	detect: () => DetectOptions;
	/** Only a saved file login can check expiry between polls without a Keychain prompt. */
	checkFileExpiry?: () => boolean;
	emit: (event: string, value: unknown) => void;
	fetcher?: Fetcher;
	clock?: () => number;
	/** The reading that every client of the Claude Code login shares (shared.ts). Absent: this meter asks on its own. */
	shared?: SharedStore;
}
/** Markdown table of usage windows for `/anthropic-usage` reports. Empty when there are no windows. */
export function anthropicWindowTable(windows: readonly AnthropicWindow[]): string[] {
	if (!windows.length) return [];
	return ["", "| Window | Used | Remaining | Reset |", "| --- | ---: | ---: | --- |",
		...windows.map(w => `| ${w.label} | ${(100 - w.remainingPercent).toFixed(0)}% | ${w.remainingPercent.toFixed(0)}% | ${w.resetsAt ?? "not reported"} |`)];
}

export function createAnthropicStatus(options: AnthropicStatusOptions) {
	const clock = options.clock ?? Date.now;
	let snapshot: AnthropicStatusSnapshot = { checkedAt: 0, staleAfter: 300_000, state: "absent", windows: [] };
	let probe: AnthropicProbe | undefined;
	// The last successful reading. A failed request in `auto` shows it until a window resets or the reading is a day old.
	let lastGood: AnthropicStatusSnapshot | undefined;
	// The time of the last poll attempt (or adopted shared reading), for the poll schedule only; `snapshot.checkedAt` stays the reading time.
	let attemptedAt = 0;
	let pending: Promise<AnthropicStatusSnapshot> | undefined;
	let controller: AbortController | undefined;
	let stopped = false, retryAt = 0;
	// `shared`: the windows came from the shared reading. `waiting`: another client asked less than five minutes ago.
	let fromShared = false, waiting = false;
	const publish = () => { if (!stopped) options.emit(ANTHROPIC_STATUS_EVENT, structuredClone(snapshot)); };
	const refresh = (force = false, minimumMs?: number): Promise<AnthropicStatusSnapshot> => {
		const settings = options.settings();
		if (stopped || settings.mode === "off") {
			probe = undefined; lastGood = undefined; attemptedAt = 0;
			snapshot = { checkedAt: clock(), staleAfter: 300_000, state: "absent", windows: [], error: "Meter off" };
			publish(); return Promise.resolve(snapshot);
		}
		if (pending) return pending;
		const now = clock(), pollMs = settings.pollSeconds * 1000;
		const early = !force && (now < retryAt || (attemptedAt && now - attemptedAt < (minimumMs ?? pollMs)));
		let credentials: AnthropicCredential[] = [];
		try {
			if (!early || options.checkFileExpiry?.()) credentials = detectAnthropicCredentials({ ...options.detect(), sources: settings.sources, now });
		} catch (error) {
			if (!(error instanceof AccountError)) throw error;
			probe = undefined; fromShared = waiting = false;
			retryAt = clock() + pollMs;
			snapshot = { checkedAt: clock(), staleAfter: pollMs * 2, state: "error", windows: [], error: error.message };
			publish(); return Promise.resolve(snapshot);
		}
		if (early) { publish(); return Promise.resolve(snapshot); }
		const login = credentials[0];
		const shared = login?.source === "claude-code" ? options.shared : undefined;
		if (shared && login) {
			const reading = shared.read();
			// A newer reading of another client counts as a check at its own time, so this meter asks only when that reading is old.
			if (reading.at !== undefined && reading.at <= now && now - reading.at < pollMs && reading.at > (lastGood?.checkedAt ?? 0) && reading.windows.length) {
				snapshot = { checkedAt: reading.at, staleAfter: pollMs * 2, state: "ok", source: "claude-code", ...(login.plan ? { plan: login.plan } : {}), windows: reading.windows };
				lastGood = snapshot; attemptedAt = reading.at; probe = undefined; fromShared = true; waiting = false;
			}
		}
		const age = now - attemptedAt;
		if (!force && attemptedAt && age < (minimumMs ?? pollMs)) { publish(); return Promise.resolve(snapshot); }
		// Only one client asks in five minutes. The others take its reading on a later refresh.
		if (shared && !shared.claim(now)) {
			waiting = true;
			retryAt = (shared.read().attemptAt ?? now) + ATTEMPT_MS;
			publish(); return Promise.resolve(snapshot);
		}
		waiting = false;
		controller = new AbortController();
		const signal = controller.signal;
		pending = (async () => {
			try {
				probe = await probeCredentials(credentials, signal, options.fetcher);
				if (stopped || signal.aborted) return snapshot;
				const staleAfter = settings.pollSeconds * 2000;
				fromShared = false;
				if (probe.result?.success && probe.credential) {
					const at = clock();
					attemptedAt = at;
					snapshot = { checkedAt: at, staleAfter, state: "ok", source: probe.credential.source,
						...(probe.credential.plan ? { plan: probe.credential.plan } : {}), windows: probe.result.usage.windows };
					lastGood = snapshot;
					if (shared && probe.credential.source === "claude-code") shared.write(snapshot.checkedAt, snapshot.windows);
				} else if (!probe.tried.length) {
					// No active credential: the login is absent or expired. An earlier reading does not stand in for it.
					lastGood = undefined;
					const at = clock();
					attemptedAt = at;
					snapshot = { checkedAt: at, staleAfter, state: settings.mode === "on" ? "error" : "absent", windows: [], error: "No active Anthropic credential found" };
				} else {
					const error = probe.result && !probe.result.success ? probe.result.error : "Request failed";
					const now = clock();
					attemptedAt = now;
					const reset = lastGood?.windows.some(w => w.resetsAt !== undefined && Date.parse(w.resetsAt) <= now);
					// `auto`: one failed request does not hide the row. `on` asks for an error chip.
					if (settings.mode !== "on" && lastGood && !reset && now - lastGood.checkedAt < CACHED_READING_MS) snapshot = { ...lastGood, staleAfter, state: "unknown", error };
					else snapshot = { checkedAt: now, staleAfter, state: settings.mode === "on" ? "error" : "absent", windows: [], error };
				}
				publish();
				return snapshot;
			} catch { return snapshot; }
			finally { pending = undefined; controller = undefined; }
		})();
		return pending;
	};
	return {
		refresh,
		snapshot: () => snapshot,
		stop() { stopped = true; controller?.abort(); },
		report(): string {
			const settings = options.settings();
			const lines = [`## Anthropic usage`, "", `- Mode: ${settings.mode}. Sources: ${settings.sources.join(", ")}.`];
			if (snapshot.state === "ok" && snapshot.source) lines.push(`- Source: ${SOURCE_LABELS[snapshot.source]}.${snapshot.plan ? ` Plan: ${snapshot.plan}.` : ""}`);
			else lines.push(`- State: ${snapshot.state}${snapshot.error ? ` (${snapshot.error})` : ""}.${snapshot.state === "unknown" ? " The windows are the last good reading." : ""}`);
			if (fromShared) lines.push(`- Reading: shared with the other clients of the Claude Code login, taken ${new Date(snapshot.checkedAt).toISOString()}.`);
			if (waiting) lines.push("- Waiting: another client asked less than 5 minutes ago. This meter takes its reading.");
			for (const t of probe?.tried ?? []) lines.push(`- Tried ${SOURCE_LABELS[t.source]} (${t.detail}): ${t.error ?? "accepted"}.`);
			lines.push(...anthropicWindowTable(snapshot.windows));
			return lines.join("\n");
		},
	};
}
