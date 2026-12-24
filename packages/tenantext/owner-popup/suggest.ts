import { spawn, type ChildProcess } from "node:child_process";
import { mkdtempSync, rmSync, statSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { agentDir } from "../src/agent-dir.ts";
import { PLAIN_LANGUAGE_LINE } from "../src/rules.ts";
import { loadSettings } from "../src/settings.ts";
import { FIXED_DECISION_OPTIONS, makeOptions, type OwnerRow, type RowOption } from "./rows.ts";

/**
 * Isolated writer (Pi luna medium) for `Owner decides` rows that the strict splitter refused.
 * Runs Pi in print/json streaming mode in a clean temp working directory using the profile's PI_CODING_AGENT_DIR
 * with extensions off (`-ne`), loading `codex-accounts` only for explicit `litellm-codex/` gateway models.
 * Enforces hard output (4,000 chars) and wall-clock (10 s) caps because Pi exposes no output-token cap flag.
 */

export const WRITER_MODEL = "openai-codex/gpt-6-luna";
export const WRITER_THINKING = "medium";
export const GATEWAY_MODEL_PREFIX = "litellm-codex/";
export const WRITER_LIMITS = Object.freeze({
	maxChars: 4000,
	timeoutMs: 10_000,
	maxOptionsPerRow: 5,
	minOptionChars: 2,
	maxOptionChars: 120,
});

export const WRITER_SYSTEM_PROMPT =
	"You write short concrete decision options for owner tasks. Output only JSON Lines: one {\"label\":\"...\",\"options\":[\"...\"]} object per line, no prose, no code fences.";

const HERE = dirname(fileURLToPath(import.meta.url));
export const DEFAULT_CODEX_EXTENSION = resolve(HERE, "../extensions/codex-accounts/index.ts");

const WRITER_ENV_KEYS = [
	"PATH",
	"HOME",
	"USER",
	"LOGNAME",
	"LANG",
	"LC_ALL",
	"LC_CTYPE",
	"TZ",
	"TMPDIR",
	"TEMP",
	"TMP",
	"XDG_CONFIG_HOME",
	"XDG_STATE_HOME",
	"XDG_CACHE_HOME",
	"XDG_DATA_HOME",
	"XDG_RUNTIME_DIR",
	"NODE_EXTRA_CA_CERTS",
	"SSL_CERT_FILE",
	"SSL_CERT_DIR",
] as const;

const WRITER_GATEWAY_ENV_KEYS = [
	"TENANTEXT_LITELLM_BASE_URL",
	"TENANTEXT_LITELLM_API_KEY",
] as const;

const STDERR_SCAN_CARRY_CHARS = 64;
const STDERR_DRAIN_GRACE_MS = 50;
const NO_LOGIN_RE = /\bno api key(?: found)? for\s+\S+/i;
const AUTH_FAILED_RE = /\bauthentication failed for\s+\S+/i;
const WORD_CHAR_RE = /\w/;
const MULTI_WS_RE = /\s{2,}/g;

function createLoginErrorScanner(carryChars = STDERR_SCAN_CARRY_CHARS) {
	let carry = "";
	let carryAfterWord = false;
	let noLogin = false;
	let authFailed = false;

	return {
		push(chunk: string): void {
			if (!chunk || (noLogin && authFailed)) return;
			const prefix = carryAfterWord ? "_" : "";
			const normalized = `${prefix}${carry}${chunk}`.replace(MULTI_WS_RE, "  ");
			if (!noLogin && NO_LOGIN_RE.test(normalized)) noLogin = true;
			if (!authFailed && AUTH_FAILED_RE.test(normalized)) authFailed = true;
			if (noLogin && authFailed) {
				carry = "";
				carryAfterWord = false;
				return;
			}
			if (normalized.length > carryChars) {
				const cut = normalized.length - carryChars;
				carryAfterWord = WORD_CHAR_RE.test(normalized.charAt(cut - 1));
				carry = normalized.slice(cut);
			} else if (carryAfterWord) {
				carry = normalized.slice(1);
			} else {
				carry = normalized;
			}
		},
		clearCarry(): void {
			carry = "";
			carryAfterWord = false;
		},
		noLogin(): boolean {
			return noLogin;
		},
		authFailed(): boolean {
			return authFailed;
		},
	};
}

function killChildProcessGroup(child: ChildProcess, useProcessGroup: boolean): void {
	const pid = child.pid;
	if (pid === undefined || pid <= 0) return;
	if (useProcessGroup) {
		try {
			process.kill(-pid, "SIGKILL");
			return;
		} catch {
			// A missing process group is no error; fall through to direct child kill if the child still lives.
		}
	}
	if (child.exitCode === null && child.signalCode === null) {
		try {
			child.kill("SIGKILL");
		} catch {
			// ignore
		}
	}
}

export function isGatewayModel(model: string): boolean {
	return model.startsWith(GATEWAY_MODEL_PREFIX);
}

export function isNoLoginMessage(text: string): boolean {
	return NO_LOGIN_RE.test(text);
}

export function isAuthFailedMessage(text: string): boolean {
	return AUTH_FAILED_RE.test(text);
}

function safeDiagToken(value: string): string {
	return value.replace(/[\x00-\x1f\x7f]+/g, " ").trim();
}

function isExistingDirectory(path: string): boolean {
	try {
		return statSync(path).isDirectory();
	} catch {
		return false;
	}
}

function processHomedir(): string | undefined {
	try {
		return homedir() || undefined;
	} catch {
		return undefined;
	}
}

function resolveAgentPath(raw: string, home: string | undefined): string | undefined {
	if (!raw.trim()) return undefined;
	if (raw === "~") return home ? resolve(home) : undefined;
	if (raw.startsWith("~/")) return home ? resolve(join(home, raw.slice(2))) : undefined;
	return resolve(raw);
}

/**
 * Resolve the Pi agent directory for the writer to one absolute path: explicit `config.piAgentDir`,
 * else `PI_CODING_AGENT_DIR` of the caller environment, else `<HOME>/.pi/agent` (matching Pi and `src/agent-dir.ts`).
 * Keeps non-empty path text without trimming spaces and returns undefined when none can be resolved.
 */
export function resolveWriterAgentDir(
	config: Pick<WriterConfig, "piAgentDir" | "env">,
	source?: NodeJS.ProcessEnv,
): string | undefined {
	const env = source ?? config.env ?? process.env;
	const home = env.HOME || (env === process.env ? processHomedir() : undefined);
	if (config.piAgentDir !== undefined) {
		return resolveAgentPath(config.piAgentDir, home);
	}
	if (env.PI_CODING_AGENT_DIR !== undefined && env.PI_CODING_AGENT_DIR.trim() !== "") {
		return resolveAgentPath(env.PI_CODING_AGENT_DIR, home);
	}
	return home ? resolve(agentDir({ PI_CODING_AGENT_DIR: undefined }, home)) : undefined;
}

/** Build the exact `pi` CLI arguments for one isolated writer call. `rules` adds the plain language line. */
export function buildWriterArgs(
	config: Pick<WriterConfig, "model" | "thinking" | "codexExtensionPath"> = {},
	rules = true,
): string[] {
	const model = config.model ?? WRITER_MODEL;
	const thinking = config.thinking ?? WRITER_THINKING;
	const codexExt = config.codexExtensionPath ?? DEFAULT_CODEX_EXTENSION;
	return [
		"-p",
		"--mode",
		"json",
		"--no-session",
		"-ne",
		...(isGatewayModel(model) ? ["-e", codexExt] : []),
		"-ns",
		"-np",
		"-nc",
		"-nt",
		"--no-mcp",
		"--no-themes",
		"--offline",
		"--no-approve",
		"--model",
		model,
		"--thinking",
		thinking,
		"--system-prompt",
		rules ? `${WRITER_SYSTEM_PROMPT} ${PLAIN_LANGUAGE_LINE}` : WRITER_SYSTEM_PROMPT,
	];
}

/**
 * Build a minimal child environment for isolated `pi`: never forwards unrelated credentials or HC_* vars.
 * Forwards `TENANTEXT_LITELLM_*` only when `includeGatewayEnv` is true (explicit `litellm-codex/` models).
 */
export function buildWriterEnv(
	source: NodeJS.ProcessEnv,
	resolvedAgentDir: string,
	includeGatewayEnv = false,
): NodeJS.ProcessEnv {
	const out: NodeJS.ProcessEnv = {};
	for (const key of WRITER_ENV_KEYS) {
		if (source[key] !== undefined) out[key] = source[key];
	}
	if (includeGatewayEnv) {
		for (const key of WRITER_GATEWAY_ENV_KEYS) {
			if (source[key] !== undefined) out[key] = source[key];
		}
	}
	out.PI_CODING_AGENT_DIR = resolvedAgentDir;
	return out;
}

export interface WriterConfig {
	piBin?: string;
	piAgentDir?: string;
	codexExtensionPath?: string;
	model?: string;
	thinking?: string;
	maxChars?: number;
	timeoutMs?: number;
	env?: NodeJS.ProcessEnv;
}

export interface WriterTimings {
	firstOutputMs: number | null;
	firstRowMs: number | null;
	totalMs: number;
	charsRead: number;
	stoppedByCap: boolean;
	timedOut: boolean;
	exitCode: number | null;
}

export interface WriterResult {
	suggestions: Map<string, RowOption[]>;
	timings: WriterTimings;
	reason?: string;
}

/** Build the writer prompt sent on stdin (never on argv). Contains excerpt and open rows only. */
export function buildWriterPrompt(excerpt: string, openRows: readonly Pick<OwnerRow, "label" | "text">[]): string {
	const lines = [
		"You are a task session; reply only with the JSON lines asked for.",
		"For each task below, write 3 short concrete owner answers (2 to 120 chars each).",
		"Reply with one JSON object per line: {\"label\":\"<LABEL>\",\"options\":[\"<option 1>\",\"<option 2>\",\"<option 3>\"]}.",
	];
	if (excerpt.trim()) {
		lines.push("", "Context excerpt:", excerpt.trim());
	}
	lines.push("", "Open tasks:");
	for (const row of openRows) {
		lines.push(`- [${row.label}] ${row.text}`);
	}
	return `${lines.join("\n")}\n`;
}

/** Combine writer options with the two fixed answers (capped at 5 candidates for the decider). */
export function mergeWriterOptions(rawOptions: readonly string[]): RowOption[] | null {
	const cleaned: string[] = [];
	const seen = new Set<string>();
	for (const item of rawOptions) {
		if (typeof item !== "string") continue;
		const text = item.replace(/\s+/g, " ").trim();
		if (text.length < WRITER_LIMITS.minOptionChars || text.length > WRITER_LIMITS.maxOptionChars) continue;
		const key = text.toLowerCase();
		if (seen.has(key)) continue;
		seen.add(key);
		cleaned.push(text);
		if (cleaned.length >= 3) break;
	}
	if (cleaned.length === 0) return null;
	for (const fixed of FIXED_DECISION_OPTIONS) {
		if (cleaned.length >= WRITER_LIMITS.maxOptionsPerRow) break;
		if (!seen.has(fixed.toLowerCase())) {
			seen.add(fixed.toLowerCase());
			cleaned.push(fixed);
		}
	}
	return makeOptions(cleaned);
}

/** Extract assistant text delta or error text from one Pi `--mode json` event line. */
function extractDeltaFromJsonEvent(line: string): { delta: string; fallbackFullText?: string; errorMessage?: string } {
	const trimmed = line.trim();
	if (!trimmed) return { delta: "" };
	let parsed: unknown;
	try {
		parsed = JSON.parse(trimmed);
	} catch {
		return { delta: "" };
	}
	if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return { delta: "" };
	const obj = parsed as Record<string, unknown>;

	// Pi `--mode json` streaming event: message_update -> assistantMessageEvent.text_delta
	if (obj.type === "message_update" && obj.assistantMessageEvent && typeof obj.assistantMessageEvent === "object") {
		const inner = obj.assistantMessageEvent as Record<string, unknown>;
		if (inner.type === "text_delta" && typeof inner.delta === "string") {
			return { delta: inner.delta };
		}
	}
	// Direct text_delta event (convenience for test fakes)
	if (obj.type === "text_delta" && typeof obj.delta === "string") {
		return { delta: obj.delta };
	}
	// Direct error event
	if (obj.type === "error") {
		const errText = typeof obj.error === "string" ? obj.error : typeof obj.message === "string" ? obj.message : undefined;
		if (errText) return { delta: "", errorMessage: errText };
	}
	// Final assistant message fallback if no text_delta events were emitted, or assistant error message
	if (obj.type === "message_end" && obj.message && typeof obj.message === "object") {
		const msg = obj.message as Record<string, unknown>;
		if (msg.role === "assistant") {
			if ((msg.stopReason === "error" || msg.stopReason === "aborted") && typeof msg.errorMessage === "string" && msg.errorMessage.trim()) {
				return { delta: "", errorMessage: msg.errorMessage };
			}
			if (Array.isArray(msg.content)) {
				const text = msg.content
					.filter((p): p is { type: "text"; text: string } =>
						Boolean(p) && typeof p === "object" && (p as Record<string, unknown>).type === "text" && typeof (p as Record<string, unknown>).text === "string",
					)
					.map((p) => p.text)
					.join("\n");
				if (text) return { delta: "", fallbackFullText: text };
			}
		}
	}
	// Raw row object printed directly (for simple stubs)
	if (typeof obj.label === "string" && Array.isArray(obj.options)) {
		return { delta: `${trimmed}\n` };
	}
	return { delta: "" };
}

/**
 * Stateful line parser for streamed writer output.
 * Handles split chunks, doubled labels (keeps first valid), broken lines, and garbage gracefully.
 */
export function createWriterLineParser(
	allowedLabels: ReadonlySet<string>,
	onRow: (label: string, options: RowOption[]) => void,
) {
	let textBuffer = "";
	const emitted = new Set<string>();

	function parseLine(rawLine: string): void {
		const line = rawLine.trim();
		if (!line || line.startsWith("```") || !line.startsWith("{")) return;
		let parsed: unknown;
		try {
			parsed = JSON.parse(line);
		} catch {
			return;
		}
		if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return;
		const obj = parsed as Record<string, unknown>;
		if (typeof obj.label !== "string" || !allowedLabels.has(obj.label)) return;
		if (emitted.has(obj.label)) return;
		if (!Array.isArray(obj.options)) return;
		const merged = mergeWriterOptions(obj.options.filter((v): v is string => typeof v === "string"));
		if (!merged) return;
		emitted.add(obj.label);
		onRow(obj.label, merged);
	}

	return {
		pushText(chunk: string): void {
			if (!chunk) return;
			textBuffer += chunk;
			let newlineAt = textBuffer.indexOf("\n");
			while (newlineAt >= 0) {
				const line = textBuffer.slice(0, newlineAt);
				textBuffer = textBuffer.slice(newlineAt + 1);
				parseLine(line);
				newlineAt = textBuffer.indexOf("\n");
			}
		},
		flush(): void {
			if (textBuffer.trim()) {
				parseLine(textBuffer);
			}
			textBuffer = "";
		},
		hasEmitted(label: string): boolean {
			return emitted.has(label);
		},
	};
}

/**
 * Run isolated Pi in print/json mode for rows that the splitter refused.
 * Emits each completed row via `onRow` as soon as its line completes.
 */
export async function runWriter(
	excerpt: string,
	openRows: readonly Pick<OwnerRow, "label" | "text">[],
	config: WriterConfig = {},
	onRow?: (label: string, candidates: RowOption[]) => void,
): Promise<WriterResult> {
	const suggestions = new Map<string, RowOption[]>();
	if (openRows.length === 0) {
		return {
			suggestions,
			timings: {
				firstOutputMs: null,
				firstRowMs: null,
				totalMs: 0,
				charsRead: 0,
				stoppedByCap: false,
				timedOut: false,
				exitCode: 0,
			},
		};
	}

	const maxChars = config.maxChars ?? WRITER_LIMITS.maxChars;
	const timeoutMs = config.timeoutMs ?? WRITER_LIMITS.timeoutMs;
	const piBin = config.piBin ?? "pi";
	const model = config.model ?? WRITER_MODEL;
	const sourceEnv = config.env ?? process.env;
	const resolvedAgentDir = resolveWriterAgentDir(config, sourceEnv);
	if (!resolvedAgentDir || !isExistingDirectory(resolvedAgentDir)) {
		const safeModel = safeDiagToken(model);
		const reason = resolvedAgentDir
			? `Pi agent directory ${safeDiagToken(resolvedAgentDir)} is missing for writer model ${safeModel}; set piAgentDir or PI_CODING_AGENT_DIR to an existing Pi agent directory.`
			: `No Pi agent directory is configured for writer model ${safeModel}; set piAgentDir or PI_CODING_AGENT_DIR.`;
		return {
			suggestions,
			reason,
			timings: {
				firstOutputMs: null,
				firstRowMs: null,
				totalMs: 0,
				charsRead: 0,
				stoppedByCap: false,
				timedOut: false,
				exitCode: null,
			},
		};
	}

	const allowedLabels = new Set(openRows.map((r) => r.label));
	const prompt = buildWriterPrompt(excerpt, openRows);
	// `-ne` keeps the tenantext extension out, so the writer reads the rules switch of the profile itself.
	const args = buildWriterArgs(config, loadSettings(join(resolvedAgentDir, "tenantext", "settings.json")).rules);
	const childEnv = buildWriterEnv(sourceEnv, resolvedAgentDir, isGatewayModel(model));

	const workDir = mkdtempSync(join(tmpdir(), "owner-popup-writer-cwd-"));

	const t0 = performance.now();
	const stderrScanner = createLoginErrorScanner(STDERR_SCAN_CARRY_CHARS);
	const track: {
		firstOutputMs: number | null;
		firstRowMs: number | null;
		charsRead: number;
		stoppedByCap: boolean;
		timedOut: boolean;
		sawTextDelta: boolean;
		sawAssistantError: boolean;
		sawAssistantNoLogin: boolean;
		sawAssistantAuthFailed: boolean;
		fallbackText: string;
		spawnErrorCode: string | null;
	} = {
		firstOutputMs: null,
		firstRowMs: null,
		charsRead: 0,
		stoppedByCap: false,
		timedOut: false,
		sawTextDelta: false,
		sawAssistantError: false,
		sawAssistantNoLogin: false,
		sawAssistantAuthFailed: false,
		fallbackText: "",
		spawnErrorCode: null,
	};

	const parser = createWriterLineParser(allowedLabels, (label, options) => {
		if (track.firstRowMs === null) track.firstRowMs = performance.now() - t0;
		suggestions.set(label, options);
		onRow?.(label, options);
	});

	try {
		const exitCode = await new Promise<number | null>((resolveDone) => {
			let settled = false;
			let exited = false;
			let exitCodeValue: number | null = null;
			let stdoutEnded = false;
			let stderrEnded = false;
			let stderrDrainTimer: NodeJS.Timeout | undefined;
			let stderrDrainCheck: NodeJS.Immediate | undefined;
			const useProcessGroup = process.platform !== "win32";
			const child = spawn(piBin, args, {
				cwd: workDir,
				env: childEnv,
				stdio: ["pipe", "pipe", "pipe"],
				...(useProcessGroup ? { detached: true } : {}),
			});

			const destroyPipes = () => {
				for (const stream of [child.stdin, child.stdout, child.stderr]) {
					if (stream && !stream.destroyed) {
						try {
							stream.destroy();
						} catch {
							// ignore
						}
					}
				}
			};

			const clearStderrDrain = () => {
				if (stderrDrainTimer) {
					clearTimeout(stderrDrainTimer);
					stderrDrainTimer = undefined;
				}
				if (stderrDrainCheck) {
					clearImmediate(stderrDrainCheck);
					stderrDrainCheck = undefined;
				}
			};

			const finish = (code: number | null) => {
				if (settled) return;
				settled = true;
				clearTimeout(timer);
				clearStderrDrain();
				stderrScanner.clearCarry();
				killChildProcessGroup(child, useProcessGroup);
				destroyPipes();
				try {
					child.unref();
				} catch {
					// ignore
				}
				if (!track.sawTextDelta && track.fallbackText) {
					const allowed = track.fallbackText.slice(0, Math.max(0, maxChars - track.charsRead));
					track.charsRead += allowed.length;
					parser.pushText(allowed);
				}
				parser.flush();
				resolveDone(code);
			};

			// A wrapper must wait for its child when it wants the diagnostics of that child.
			const startStderrDrain = () => {
				if (settled || stderrEnded || !exited || !stdoutEnded || stderrDrainTimer || stderrDrainCheck) return;
				const graceMs = Math.min(STDERR_DRAIN_GRACE_MS, Math.max(0, timeoutMs));
				stderrDrainTimer = setTimeout(() => {
					stderrDrainTimer = undefined;
					if (settled || stderrEnded) return;
					// Run after one I/O poll turn so buffered stderr from an exited child drains before teardown.
					// Keep this immediate ref'd so libuv does not sleep until the outer deadline before running it.
					stderrDrainCheck = setImmediate(() => {
						stderrDrainCheck = undefined;
						if (!settled && !stderrEnded) finish(exitCodeValue);
					});
				}, graceMs);
				stderrDrainTimer.unref();
			};

			const maybeSettle = () => {
				if (settled || !exited || !stdoutEnded) return;
				if (stderrEnded) {
					finish(exitCodeValue);
				} else {
					startStderrDrain();
				}
			};

			const timer = setTimeout(() => {
				track.timedOut = true;
				finish(exited ? exitCodeValue : child.exitCode);
			}, timeoutMs);
			timer.unref();

			let stdoutLineBuf = "";
			const processEventLine = (eventLine: string) => {
				if (settled || track.stoppedByCap) return;
				const { delta, fallbackFullText, errorMessage } = extractDeltaFromJsonEvent(eventLine);
				if (errorMessage) {
					track.sawAssistantError = true;
					if (isNoLoginMessage(errorMessage)) track.sawAssistantNoLogin = true;
					if (isAuthFailedMessage(errorMessage)) track.sawAssistantAuthFailed = true;
				}
				if (fallbackFullText) track.fallbackText = fallbackFullText;
				if (!delta) return;
				track.sawTextDelta = true;
				if (track.firstOutputMs === null) track.firstOutputMs = performance.now() - t0;
				const remaining = maxChars - track.charsRead;
				if (delta.length >= remaining) {
					const slice = delta.slice(0, Math.max(0, remaining));
					track.charsRead += slice.length;
					parser.pushText(slice);
					track.stoppedByCap = true;
					finish(exited ? exitCodeValue : child.exitCode);
					return;
				}
				track.charsRead += delta.length;
				parser.pushText(delta);
			};

			child.stdout.setEncoding("utf8");
			child.stdout.on("error", () => {
				// Stream may error during teardown or pipe close.
			});
			child.stdout.on("data", (chunk: string) => {
				if (settled || track.stoppedByCap) return;
				stdoutLineBuf += chunk;
				let nl = stdoutLineBuf.indexOf("\n");
				while (nl >= 0) {
					const line = stdoutLineBuf.slice(0, nl);
					stdoutLineBuf = stdoutLineBuf.slice(nl + 1);
					processEventLine(line);
					if (settled || track.stoppedByCap) return;
					nl = stdoutLineBuf.indexOf("\n");
				}
			});

			child.stdout.on("end", () => {
				if (settled) return;
				if (!track.stoppedByCap && stdoutLineBuf.trim()) {
					processEventLine(stdoutLineBuf);
				}
				stdoutLineBuf = "";
				stdoutEnded = true;
				maybeSettle();
			});

			child.stderr.setEncoding("utf8");
			child.stderr.on("error", () => {
				// Stream may error during teardown or pipe close.
			});
			child.stderr.on("data", (chunk: string) => {
				if (settled) return;
				stderrScanner.push(chunk);
			});
			child.stderr.on("end", () => {
				stderrEnded = true;
				maybeSettle();
			});

			child.on("error", (err: NodeJS.ErrnoException) => {
				track.spawnErrorCode = err.code ?? "ERROR";
				finish(null);
			});
			child.on("exit", (code) => {
				exited = true;
				exitCodeValue = code;
				maybeSettle();
			});
			child.on("close", (code) => {
				if (!settled && !stdoutEnded && !track.stoppedByCap && !track.timedOut && stdoutLineBuf.trim()) {
					processEventLine(stdoutLineBuf);
					stdoutLineBuf = "";
				}
				finish(code);
			});

			child.stdin.on("error", () => {
				// Child may close stdin early on error.
			});
			child.stdin.end(prompt);
		});

		let reason: string | undefined;
		if (suggestions.size === 0) {
			const safeModel = safeDiagToken(model);
			const safeDir = safeDiagToken(resolvedAgentDir);
			const slash = model.indexOf("/");
			const provider = slash > 0 ? safeDiagToken(model.slice(0, slash)) : "";
			const sawNoLogin = stderrScanner.noLogin() || track.sawAssistantNoLogin;
			const sawAuthFailed = stderrScanner.authFailed() || track.sawAssistantAuthFailed;
			if (sawNoLogin) {
				reason = provider
					? `No login for provider ${provider} (writer model ${safeModel}) in Pi agent directory ${safeDir}.`
					: `No login for writer model ${safeModel} in Pi agent directory ${safeDir}.`;
			} else if (sawAuthFailed) {
				reason = provider
					? `Authentication failed for provider ${provider} (writer model ${safeModel}) in Pi agent directory ${safeDir}: login failed or expired, or no network.`
					: `Authentication failed for writer model ${safeModel} in Pi agent directory ${safeDir}: login failed or expired, or no network.`;
			} else if (track.spawnErrorCode) {
				reason = `Writer program ${safeDiagToken(piBin)} failed to start for model ${safeModel} (${track.spawnErrorCode}).`;
			} else if (track.timedOut) {
				reason = `Writer timed out after ${timeoutMs} ms for model ${safeModel} in Pi agent directory ${safeDir}.`;
			} else if (track.stoppedByCap) {
				reason = `Writer reached the output cap of ${maxChars} chars for model ${safeModel} in Pi agent directory ${safeDir}.`;
			} else if (exitCode !== 0) {
				reason = `Writer exited with code ${exitCode ?? "unknown"} for model ${safeModel} in Pi agent directory ${safeDir}.`;
			} else if (track.sawAssistantError) {
				reason = `Writer model ${safeModel} returned an error in Pi agent directory ${safeDir}.`;
			}
		}

		return {
			suggestions,
			...(reason ? { reason } : {}),
			timings: {
				firstOutputMs: track.firstOutputMs === null ? null : Number(track.firstOutputMs.toFixed(1)),
				firstRowMs: track.firstRowMs === null ? null : Number(track.firstRowMs.toFixed(1)),
				totalMs: Number((performance.now() - t0).toFixed(1)),
				charsRead: track.charsRead,
				stoppedByCap: track.stoppedByCap,
				timedOut: track.timedOut,
				exitCode,
			},
		};
	} finally {
		rmSync(workDir, { recursive: true, force: true });
	}
}
