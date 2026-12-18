import { spawn, type ChildProcess } from "node:child_process";
import { appendFileSync, closeSync, existsSync, mkdirSync, mkdtempSync, openSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Box, Text } from "@earendil-works/pi-tui";
import { Type } from "typebox";
import { findSkillScript, KIT_HERDR_SCRIPTS } from "../../src/herdr-skill.ts";
import { SLOTS as CLAUDE_ACCOUNT_SLOTS } from "../../shared/claude-accounts.mjs";

export { findSkillScript };

export const CUSTOM_TYPE = "herdr-watch";
/** A notice of the task ledger of the space: it waits for the next turn and starts none. */
export const LEDGER_TYPE = "herdr-watch-ledger";
/** The ledger, the watcher and the collection of a task are in watch.py of the herdr skill. */
export const WATCH_SCRIPT = "watch.py";
/** The limit of one ledger call of watch.py (--register, --collect, --stop). */
const LEDGER_CALL_SECONDS = 300;
export const DEFAULT_TIMEOUT_SECONDS = 1500;
/** The notification holds at most this many characters of the reply. */
export const REPLY_LIMIT = 12000;
const STDERR_LIMIT = 2000;
const TAIL_LIMIT = 2000;
/** ask.py clips its reply at 8000 characters by default. The output file keeps the full reply. */
const ASK_MAX_CHARS = 1_000_000;
/** A label in the notification has at most this many characters. */
export const LABEL_LIMIT = 80;
/** A pane id or an agent name in the notification has at most this many characters. */
export const PANE_LIMIT = 64;
/** The status of that exit 0: the pane gave no reply. */
export const NO_NEW_REPLY_STATUS = "no new reply, read the screen";
/** The status of an exit 0 when Herdr gave no transcript path for the pane: the Herdr integration of the harness is missing. */
export const NO_TRANSCRIPT_STATUS = "no transcript path, read the screen";
/** spawn.py waits up to 60 seconds for the agent and runs `pi --list-models` once; this bound covers both. */
export const SPAWN_TIMEOUT_SECONDS = 180;
/**
 * spawn.py of an agy pane then sends one first message (the role prompt file) and waits up to 300 seconds for its
 * turn, and up to 120 seconds more for ask.py to end. The limit of an agy spawn covers both waits.
 */
export const AGY_SPAWN_TIMEOUT_SECONDS = SPAWN_TIMEOUT_SECONDS + 300 + 120;
/** After a stop, spawn.py gets this many milliseconds to end on SIGTERM; then its process group gets SIGKILL. */
export const SPAWN_KILL_GRACE_MS = 5000;
/** The extension keeps at most this many characters of each output stream of spawn.py. */
const CAPTURE_LIMIT = 65536;
const KIT_SKILL = resolve(dirname(fileURLToPath(import.meta.url)), "../../skills/herdr");

/** The contract of the herdr skill (contract.json): the exit codes of ask.py and spawn.py and the marker lines of ask.py. */
interface ExitCodes { [name: string]: { code: number; meaning: string } }
interface Contract { ask: { exit: ExitCodes; no_new_reply_line: string; no_transcript_line: string; blocked_line_prefix: string }; spawn: { exit: ExitCodes; started_line_prefix: string }; watch: { exit: ExitCodes } }
const skillJson = (name: string): unknown => JSON.parse(readFileSync(join(KIT_SKILL, name), "utf8"));
const CONTRACT = skillJson("contract.json") as Contract;
const meanings = (codes: ExitCodes): Readonly<Record<number, string>> => Object.fromEntries(Object.values(codes).map(({ code, meaning }) => [code, meaning]));

/** The exit codes of ask.py and their meanings, from contract.json. */
export const EXIT_MEANING = meanings(CONTRACT.ask.exit);
/** The exit codes of spawn.py and their meanings, from contract.json. */
export const SPAWN_EXIT_MEANING = meanings(CONTRACT.spawn.exit);
/** watch.py --register: exit `watched`, the pane has an open task; exit `refused`, its open task is not ours, its terminal changed, or (wait-only) its newest task is a file task that the turn count no longer matches. */
const WATCH_EXIT = { watched: CONTRACT.watch.exit.watched.code, refused: CONTRACT.watch.exit.refused.code };
/** The prefix of the stderr line in which spawn.py names a started agy pane before it waits for the first turn. */
export const SPAWN_STARTED_PREFIX = CONTRACT.spawn.started_line_prefix;
/** ask.py exits with 0 and prints this line when the transcript has no new reply. The screen tail follows it. */
export const NO_NEW_REPLY_LINE = CONTRACT.ask.no_new_reply_line;
/** ask.py exits with 0 and prints this line in place of the NO NEW REPLY line when Herdr gave no transcript path. */
export const NO_TRANSCRIPT_LINE = CONTRACT.ask.no_transcript_line;
/** On exit 4, ask.py prints this line when the prompt was sent (or none was due) and the pane then stopped. */
export const BLOCKED_LINE = CONTRACT.ask.blocked_line_prefix;
/** The answer step of the auto-approval of agy permission cards, beside ask.py (SKILL.md of the herdr skill). */
export const AUTO_APPROVE_SCRIPT = "auto_approve.py";

export const HARNESSES = ["pi", "claude", "agy"] as const;
/** The roles of roles.json of the herdr skill, in its order. */
export const ROLES: readonly string[] = Object.keys((skillJson("roles.json") as { roles: Record<string, unknown> }).roles);

/** `prompt` is absent for a wait-only watch: it sends no prompt. `outcome`: the outcome file of a ledger task. */
interface WatchFiles { dir: string; prompt?: string; stdout: string; stderr: string; outcome?: string }

interface Watch {
	id: string;
	pane: string;
	/** The agent name, for a pane that herdr_spawn started. */
	name?: string;
	/** The scripts directory of the herdr skill, for a pane that herdr_spawn started. */
	scripts?: string;
	label?: string;
	pid: number;
	startedAt: number;
	files: WatchFiles;
	state: "running" | "done" | "stopped";
	endedAt?: number;
	exitCode?: number | null;
	signal?: string | null;
	child?: ChildProcess;
	/** After an exit 4 of ask.py: the answer step of the auto-approval, and the wait that goes on after an answered card. */
	resume?: { script: string; ask: string; cwd: string; deadline: number };
	/** A task of the ledger of the space: a watcher process (watch.py --task) sends and waits; it outlives this session. `ledger`: the ledger file. */
	task?: { key: string; space: string; script: string; ledger?: string };
	/** Why a watch in a terminal of the Herdr app has no task record. */
	note?: string;
}

export interface WatchNotificationDetails {
	id: string;
	pane: string;
	name?: string;
	label?: string;
	status: string;
	exitCode: number | null;
	signal: string | null;
	elapsedMs: number;
	outputFile: string;
	stderrFile: string;
	truncated: boolean;
	/** The key of the task in the ledger of the space, when the watch has one. */
	task?: string;
	/** The id of the outcome of the watcher of that task: a delivery and its acknowledgment name it. */
	outcome?: string;
	/** True when herdr_collect had collected this reply already: the notification does not repeat it. */
	collected?: boolean;
}

/** The outcome that the watcher of a ledger task wrote (outcome.json of its task folder). */
export interface LedgerOutcome { id: string; exit: number | null; stdout?: string; cause?: string }

/** The outcome of the watcher of a ledger task, when it is the outcome of the watcher process of this watch. */
function ledgerOutcome(watch: Watch): LedgerOutcome | undefined {
	if (!watch.task || !watch.files.outcome) return undefined;
	try {
		const value = JSON.parse(readFileSync(watch.files.outcome, "utf8")) as { id?: unknown; exit?: unknown; stdout?: unknown; cause?: unknown; watcher?: { pid?: unknown } };
		if (typeof value.id !== "string" || value.watcher?.pid !== watch.pid) return undefined;
		return {
			id: value.id, exit: typeof value.exit === "number" ? value.exit : null,
			...(typeof value.stdout === "string" ? { stdout: value.stdout } : {}),
			...(Array.isArray(value.cause) ? { cause: value.cause.map(String).join(". Decision: ") } : {}),
		};
	} catch { return undefined; }
}

/** The row of a task in the ledger file, as watch.py wrote it, or undefined (no file, a failed read). */
interface LedgerRow { state?: unknown; send?: unknown; sent_turn?: unknown; outcome?: { id?: unknown } | null; watcher?: { pid?: unknown } | null; files?: { stdout?: unknown } | null }
function ledgerRow(file: string | undefined, key: string): LedgerRow | undefined {
	if (!file) return undefined;
	try {
		const row = (JSON.parse(readFileSync(file, "utf8")) as { tasks?: Record<string, unknown> }).tasks?.[key];
		return row && typeof row === "object" ? row as LedgerRow : undefined;
	} catch { return undefined; }
}

/** True when the ledger file names this task as collected with this outcome (by any session). A failed read is false. */
function ledgerCollected(file: string | undefined, key: string, outcome: string): boolean {
	const task = ledgerRow(file, key);
	return task?.state === "collected" && task.outcome?.id === outcome;
}

/** The output file of the attempt that the watch runs or ran: a ledger watcher names its own file in its outcome, and
 * the ledger row names the file of the running attempt. Never the file of an earlier attempt. */
function attemptStdout(watch: Watch): string {
	if (!watch.task) return watch.files.stdout;
	const outcome = ledgerOutcome(watch);
	if (outcome?.stdout) return outcome.stdout;
	const row = ledgerRow(watch.task.ledger, watch.task.key);
	return row?.watcher?.pid === watch.pid && typeof row.files?.stdout === "string" ? row.files.stdout : watch.files.stdout;
}

/** The line of a notification whose reply herdr_collect had collected already. */
const collectedLine = (key: string | undefined, outcome: string | undefined) =>
	`ledger task: ${key}: herdr_collect collected this reply already (outcome ${outcome}), so it is not repeated here. herdr_collect with show ${key} shows it again.`;

/** The status lines of the output of ask.py without its reply: the text before `--- reply ---`. */
function withoutReply(output: string, keepAll: boolean): string {
	const lines = output.split("\n"), at = lines.indexOf("--- reply ---");
	return at >= 0 ? lines.slice(0, at).join("\n") : keepAll ? output : "";
}

/** The ask.py to start, in the order of findSkillScript. */
export function findAskScript(env: NodeJS.ProcessEnv = process.env, home = homedir(), kitScripts = KIT_HERDR_SCRIPTS): { path?: string; searched: string[] } {
	return findSkillScript("ask.py", env, home, kitScripts);
}

/** The last line of the output that is a JSON object: spawn.py prints its facts as one JSON line. */
export function lastJsonLine(output: string): Record<string, unknown> | undefined {
	for (const line of output.split("\n").reverse()) {
		const trimmed = line.trim();
		if (!trimmed.startsWith("{")) continue;
		try {
			const value: unknown = JSON.parse(trimmed);
			if (value && typeof value === "object" && !Array.isArray(value)) return value as Record<string, unknown>;
		} catch { /* not JSON */ }
	}
	return undefined;
}

/** The pane ID and the name from the last started line of spawn.py on stderr (an agy pane), else undefined. */
export function startedPane(stderr: string): { pane_id: string; name: string } | undefined {
	for (const line of stderr.split("\n").reverse()) {
		if (!line.startsWith(SPAWN_STARTED_PREFIX)) continue;
		try {
			const value = JSON.parse(line.slice(SPAWN_STARTED_PREFIX.length)) as Record<string, unknown>;
			if (typeof value.pane_id === "string" && value.pane_id && typeof value.name === "string" && value.name) return { pane_id: value.pane_id, name: value.name };
		} catch { /* not JSON */ }
	}
	return undefined;
}

/** The limit of spawn.py for a harness: an agy spawn also waits for the first turn. */
export function spawnTimeoutSeconds(harness: string | undefined): number {
	// No harness: a name of the model table gives it, and it can be agy.
	return harness === "agy" || !harness ? AGY_SPAWN_TIMEOUT_SECONDS : SPAWN_TIMEOUT_SECONDS;
}

/** A word that a POSIX shell reads as one argument. */
function shellWord(value: string): string {
	return /^[\w./:@%+=,-]+$/.test(value) ? value : `'${value.replace(/'/g, "'\\''")}'`;
}

/** The command that closes a pane that spawn.py started. */
export function closeCommand(scripts: string, pane: string): string {
	return `python3 ${shellWord(join(scripts, "close.py"))} ${shellWord(pane)}`;
}

/** True when the status lines of the output of ask.py, before `--- reply ---` or `--- screen tail ---`, hold the marker line. */
function hasMarker(output: string, marker: string): boolean {
	for (const line of output.split("\n")) {
		if (line === "--- reply ---" || line === "--- screen tail ---") return false;
		if (line.startsWith(marker)) return true;
	}
	return false;
}

/** True when the status lines of the output of ask.py hold the NO NEW REPLY line. */
export function noNewReply(output: string): boolean {
	return hasMarker(output, NO_NEW_REPLY_LINE);
}

/** The status word of an ended ask.py. `output` is its standard output: an exit 0 without a new reply has its own word. */
export function statusOf(code: number | null | undefined, signal?: string | null, output = ""): string {
	if (code === null || code === undefined) return signal ? `killed by signal ${signal}` : "unknown";
	if (code === 0 && noNewReply(output)) return NO_NEW_REPLY_STATUS;
	if (code === 0 && hasMarker(output, NO_TRANSCRIPT_LINE)) return NO_TRANSCRIPT_STATUS;
	return EXIT_MEANING[code] ?? "unknown exit code, read the output files";
}

/** A tool input for one line of the notification: no control character, line break or bidirectional control, at most `limit` characters. */
export function oneLine(value: string, limit: number): string {
	return head(value.replace(/[\p{Cc}\p{Zl}\p{Zp}\u200E\u200F\u202A-\u202E\u2066-\u2069]+/gu, " ").replace(/\s+/g, " ").trim(), limit).trimEnd();
}

export function formatElapsed(ms: number): string {
	const total = Math.max(0, Math.round(ms / 1000));
	const h = Math.floor(total / 3600), m = Math.floor(total / 60) % 60, s = total % 60;
	return h ? `${h}h ${m}m` : m ? `${m}m ${s}s` : `${s}s`;
}

/** The first `limit` characters, without a split surrogate pair. */
function head(text: string, limit: number): string {
	if (text.length <= limit) return text;
	const end = /[\uD800-\uDBFF]/.test(text[limit - 1] ?? "") ? limit - 1 : limit;
	return text.slice(0, end);
}

function readText(file: string): string {
	try { return readFileSync(file, "utf8"); } catch { return ""; }
}

const titleOf = (watch: Pick<Watch, "id" | "label">) => watch.label ? `${watch.id} (${watch.label})` : watch.id;
const shownPane = (pane: string) => oneLine(pane, PANE_LIMIT);
const paneOf = (watch: Pick<Watch, "pane" | "name">) => watch.name ? `${shownPane(watch.pane)} (${shownPane(watch.name)})` : shownPane(watch.pane);
/** The status of a notification that has a reply: the renderer and the notice show it as a success. */
const isReply = (details: Pick<WatchNotificationDetails, "exitCode" | "status">) => details.exitCode === 0 && details.status === EXIT_MEANING[0];
/** Exit 124 (timeout) and exit 4 (blocked): the pane still works or waits for the user, so the notification has no close line. */
const PANE_STILL_WORKS = new Set([124, 4]);
const exitOf = (watch: Watch) => watch.exitCode !== null && watch.exitCode !== undefined ? String(watch.exitCode) : watch.signal ? `signal ${watch.signal}` : "none";

/**
 * The task notification for the model, and the details for the renderer. A ledger watch gives its reply only with the
 * outcome of its own watcher and exit 0; on an error exit the notification has no reply text. `collected`: herdr_collect
 * has this reply already, so the notification names the task and does not repeat the reply.
 */
export function buildNotification(watch: Watch, outcome?: LedgerOutcome, collected = false): { content: string; details: WatchNotificationDetails } {
	const outputFile = outcome?.stdout ?? attemptStdout(watch);
	const raw = readText(outputFile), stderr = readText(watch.files.stderr).trim();
	const replyOk = !watch.task || (outcome?.exit === 0 && watch.exitCode === 0);
	const stdout = replyOk ? raw : withoutReply(raw, PANE_STILL_WORKS.has(watch.exitCode ?? -1));
	const shown = head(stdout, REPLY_LIMIT), rest = stdout.length - shown.length;
	const status = statusOf(watch.exitCode, watch.signal, stdout);
	const lines = ["<herdr-task-notification>", `task: ${titleOf(watch)}`, `pane: ${paneOf(watch)}`, `status: ${status}`, `exit: ${exitOf(watch)}`, `output file: ${outputFile}`];
	if (collected) {
		lines.push(collectedLine(watch.task?.key, outcome?.id));
	} else {
		if (watch.task && !replyOk) lines.push(`outcome: ${outcome ? outcome.cause ?? `exit ${outcome.exit}` : "the outcome file of the watcher could not be read; call herdr_collect"}. The reply text is left out.`);
		lines.push(`reply (first ${shown.length} characters):`, shown.trimEnd() || "(no output)");
		if (rest > 0) lines.push(`[truncated: ${rest} more characters are in ${outputFile}]`);
		if (stderr) lines.push(`stderr (last ${Math.min(stderr.length, STDERR_LIMIT)} characters, file ${watch.files.stderr}):`, stderr.slice(-STDERR_LIMIT));
		if (watch.scripts && !PANE_STILL_WORKS.has(watch.exitCode ?? -1)) lines.push(`close: ${closeCommand(watch.scripts, watch.pane)}`);
		if (watch.task) lines.push(`ledger task: ${watch.task.key} (herdr_collect marks it collected)`);
	}
	lines.push("</herdr-task-notification>");
	return {
		content: lines.join("\n"),
		details: {
			id: watch.id, pane: shownPane(watch.pane), ...(watch.name ? { name: shownPane(watch.name) } : {}), label: watch.label, status,
			exitCode: watch.exitCode ?? null, signal: watch.signal ?? null,
			elapsedMs: (watch.endedAt ?? Date.now()) - watch.startedAt,
			outputFile, stderrFile: watch.files.stderr, truncated: rest > 0,
			...(watch.task ? { task: watch.task.key } : {}), ...(outcome ? { outcome: outcome.id } : {}), ...(collected ? { collected } : {}),
		},
	};
}

function summary(watch: Watch, now = Date.now()): string {
	const elapsed = formatElapsed((watch.endedAt ?? now) - watch.startedAt);
	const parts = [watch.id, watch.state, `pane=${shownPane(watch.pane)}`];
	if (watch.name) parts.push(`name=${shownPane(watch.name)}`);
	if (watch.label) parts.push(`label=${watch.label}`);
	if (watch.task) parts.push(`task=${watch.task.key}`);
	parts.push(`elapsed=${elapsed}`);
	if (watch.state === "running") parts.push(`pid=${watch.pid}`);
	else if (watch.endedAt) parts.push(`exit=${exitOf(watch)} (${statusOf(watch.exitCode, watch.signal, readText(attemptStdout(watch)))})`);
	return parts.join("  ");
}

/** Plain data of one watch for tool details. */
function record(watch: Watch) {
	return {
		id: watch.id, pane: watch.pane, name: watch.name ?? null, label: watch.label ?? null, state: watch.state, pid: watch.pid,
		elapsedMs: (watch.endedAt ?? Date.now()) - watch.startedAt, exitCode: watch.exitCode ?? null, signal: watch.signal ?? null,
	};
}

function detail(watch: Watch): string {
	const stdout = attemptStdout(watch);
	const tail = readText(stdout).slice(-TAIL_LIMIT).trimEnd();
	return [
		summary(watch),
		`prompt file: ${watch.files.prompt ?? "none, wait only"}`,
		`output file: ${stdout}`,
		`stderr file: ${watch.files.stderr}`,
		`output tail (last ${TAIL_LIMIT} characters):`,
		tail || "(no output yet; ask.py prints the reply when the pane finishes)",
	].join("\n");
}

/** The first line of the reply in a notification: after the `--- reply ---` line of ask.py when it is there. */
export function firstReplyLine(content: string): string {
	const lines = content.split("\n");
	let from = lines.findIndex(line => line.startsWith("reply (first ")) + 1;
	if (from === 0) return "";
	const marker = lines.indexOf("--- reply ---", from);
	if (marker >= 0) from = marker + 1;
	return lines.slice(from).find(line => line.trim() && line !== "</herdr-task-notification>") ?? "";
}

/** Send a signal to the process group of a watch: ask.py and the herdr client. False when no process of the group is left. */
function signalGroup(pid: number, signal: NodeJS.Signals): boolean {
	try { process.kill(-pid, signal); return true; } catch { return false; }
}

/** Stop the process group of the child (ask.py and the herdr client), else the child alone. */
function terminate(watch: Watch, signal: NodeJS.Signals = "SIGTERM"): void {
	if (signalGroup(watch.pid, signal)) return;
	try { watch.child?.kill(signal); } catch { /* already gone */ }
}

const text = (value: string) => [{ type: "text" as const, text: value }];

interface SpawnRun { code: number | null; signal: string | null; stdout: string; stderr: string; timedOut: boolean; aborted: boolean }

/** Run spawn.py with an argument list and no shell, in a process group of its own. A timeout or an abort ends the group. */
function runSpawn(script: string, args: string[], cwd: string, limitSeconds: number, abort?: AbortSignal, sessionFile?: string): Promise<SpawnRun> {
	return new Promise((done, fail) => {
		// PI_SESSION_FILE names the transcript of this session, as the bash tool of Pi does: spawn.py reads the role models in it.
		const env = sessionFile ? { ...process.env, PI_SESSION_FILE: sessionFile } : process.env;
		const child = spawn("python3", [script, ...args], { cwd, env, detached: true, stdio: ["ignore", "pipe", "pipe"] });
		let stdout = "", stderr = "", timedOut = false, aborted = false;
		child.stdout?.setEncoding("utf8").on("data", (chunk: string) => { stdout = (stdout + chunk).slice(-CAPTURE_LIMIT); });
		child.stderr?.setEncoding("utf8").on("data", (chunk: string) => { stderr = (stderr + chunk).slice(-CAPTURE_LIMIT); });
		let killTimer: NodeJS.Timeout | undefined;
		const send = (signal: NodeJS.Signals) => {
			if (child.pid === undefined) return;
			try { process.kill(-child.pid, signal); } catch { try { child.kill(signal); } catch { /* already gone */ } }
		};
		// SIGTERM first; a spawn.py that ignores it gets SIGKILL after the grace time.
		const stop = () => { send("SIGTERM"); killTimer ??= setTimeout(() => send("SIGKILL"), SPAWN_KILL_GRACE_MS); };
		const onAbort = () => { aborted = true; stop(); };
		const timer = setTimeout(() => { timedOut = true; stop(); }, limitSeconds * 1000);
		const settle = () => { clearTimeout(timer); clearTimeout(killTimer); abort?.removeEventListener("abort", onAbort); };
		abort?.addEventListener("abort", onAbort, { once: true });
		child.once("error", error => { settle(); fail(new Error(`Could not start python3: ${error.message}`)); });
		child.once("close", (code, signal) => { settle(); done({ code, signal, stdout, stderr, timedOut, aborted }); });
	});
}

/** The facts of a started pane from the JSON line of spawn.py. */
export interface SpawnFacts { name: string; say?: string; harness?: string; warning?: string; pane_id: string; model: string | null; model_source: string | null; thinking: string | null; placement: string | null; status: string | null; agy_skip?: boolean; role_models?: Record<string, unknown> }

function spawnFacts(line: Record<string, unknown> | undefined): SpawnFacts | undefined {
	const field = (key: string) => typeof line?.[key] === "string" ? line[key] as string : null;
	const name = field("name"), pane = field("pane_id"), say = field("say"), harness = field("harness"), warning = field("warning");
	if (!name || !pane) return undefined;
	// role_models: the role models in force and the check of spawn.py (SPAWN.md), when spawn.py reports them.
	const roleModels = line?.role_models;
	const audit = roleModels && typeof roleModels === "object" && !Array.isArray(roleModels) ? { role_models: roleModels as Record<string, unknown> } : {};
	return { name, ...(say ? { say } : {}), ...(harness ? { harness } : {}), ...(warning ? { warning } : {}), pane_id: pane, model: field("model"), model_source: field("model_source"), thinking: field("thinking"), placement: field("placement"), status: field("status"), ...(line?.agy_skip === true ? { agy_skip: true } : {}), ...audit };
}

interface SpawnParams {
	harness?: string;
	role: string;
	account?: string;
	model?: string;
	thinking?: string;
	cwd: string;
	prompt?: string;
	prompt_file?: string;
	timeout_seconds?: number;
	label?: string;
	result_file?: string;
	unattended?: boolean;
	strict?: boolean;
	owner_word?: string;
	extra_args?: string[];
}

/** The argument list of spawn.py. The native arguments of the harness follow `--`. */
export function spawnArgs(params: Pick<SpawnParams, "harness" | "role" | "account" | "model" | "thinking" | "cwd" | "unattended" | "strict" | "owner_word" | "extra_args">): string[] {
	const args = [...(params.harness ? ["--harness", params.harness] : []), "--role", params.role];
	if (params.account) args.push("--account", params.account);
	if (params.model?.trim()) args.push("--model", params.model.trim());
	if (params.thinking?.trim()) args.push("--thinking", params.thinking.trim());
	args.push("--cwd", params.cwd);
	if (params.strict) args.push("--strict");
	if (params.unattended) args.push("--unattended");
	if (params.owner_word?.trim()) args.push("--owner-word", params.owner_word.trim());
	if (params.extra_args?.length) args.push("--", ...params.extra_args);
	return args;
}

/** `herdr_spawn` and `herdr_watch_start`: wait on a Herdr pane in the background; the reply arrives later as a task notification. */
// A plain string enum, typed for `Type.Object`: the StringEnum of pi-ai has a pi-schema type outside Pi.
function stringEnum<T extends readonly string[]>(values: T, options: { description: string }) {
	return Type.Unsafe<T[number]>({ type: "string", enum: [...values], ...options });
}

export default function herdrWatch(pi: ExtensionAPI) {
	const watches = new Map<string, Watch>();
	let stateDir: string | undefined;
	let counter = 0;
	let closed = false;
	let ui: ExtensionContext | undefined;
	/** The replies (`key:outcome`) whose success notification reached the context of this session (message_end): herdr_collect does not repeat them. */
	const delivered = new Set<string>();
	/** The replies (`key:outcome`) that herdr_collect of this session acknowledged: a queued notification does not repeat them. */
	const acked = new Set<string>();
	/** The ledger keys that this session registered with a prompt. A card is answered only for such a task, and only when
	 * the ledger also has the receipt of its send; an earlier send to the same pane is no proof. */
	const sentKeys = new Set<string>();
	const mayAnswer = (watch: Watch) => {
		const stdout = attemptStdout(watch);
		if (!hasMarker(readText(stdout), BLOCKED_LINE)) return false;
		const task = watch.task;
		if (!task) return true;
		const row = ledgerRow(task.ledger, task.key);
		// Each attempt has its own output file. A failed outcome write can leave the watcher in the row.
		return sentKeys.has(task.key) && row?.send === "sent" && typeof row.sent_turn === "number"
			&& row.files?.stdout === stdout && (row.state === "blocked" || (row.state === "sent" && row.watcher?.pid === watch.pid));
	};
	/** True in a coordinator session (the role of its terminal, from the ledger peek at the session start): it gets the pre-report rule of herdr_collect. */
	let coordinator = false;
	// A watcher of a ledger task outlives the session and Pi: only a session-owned ask.py ends with them.
	const onExit = () => { for (const watch of watches.values()) if (watch.state === "running" && !watch.task) terminate(watch); };
	let exitHook = false;

	function deliver(watch: Watch): void {
		if (closed) return;
		const outcome = ledgerOutcome(watch), task = watch.task;
		const collected = !!(task && outcome && (acked.has(`${task.key}:${outcome.id}`) || ledgerCollected(task.ledger, task.key, outcome.id)));
		const { content, details } = buildNotification(watch, outcome, collected);
		try {
			pi.sendMessage({ customType: CUSTOM_TYPE, content, display: true, details }, { triggerTurn: true, deliverAs: "followUp" });
		} catch { /* the runtime is gone */ }
		try {
			if (ui?.hasUI) ui.ui.notify(`herdr-watch ${titleOf(watch)}: pane ${paneOf(watch)} finished: ${details.status} (exit ${exitOf(watch)})`, isReply(details) ? "info" : "warning");
		} catch { /* a stale context */ }
	}

	function finish(watch: Watch, code: number | null, signal: string | null): void {
		if (watch.endedAt !== undefined) return;
		watch.endedAt = Date.now();
		watch.exitCode = code;
		watch.signal = signal;
		watch.child = undefined;
		if (watch.state !== "running") return;
		// A stop is durable and silent, also when another session (a successor) recorded it: no notification follows.
		if (watch.task && ledgerRow(watch.task.ledger, watch.task.key)?.state === "stopped") {
			watch.state = "stopped";
			return;
		}
		watch.state = "done";
		deliver(watch);
	}

	function readPrompt(params: { prompt?: string; prompt_file?: string }, ctx: ExtensionContext): string {
		if ((params.prompt === undefined) === (params.prompt_file === undefined)) throw new Error("Give exactly one of prompt and prompt_file.");
		let prompt = params.prompt;
		if (params.prompt_file !== undefined) {
			const file = resolve(ctx.cwd, params.prompt_file);
			try { prompt = readFileSync(file, "utf8"); } catch (error) { throw new Error(`Cannot read prompt_file ${file}: ${error instanceof Error ? error.message : String(error)}`); }
		}
		if (!prompt?.trim()) throw new Error("The prompt is empty.");
		return prompt;
	}

	function timeoutOf(value: number | undefined): number {
		const timeout = value ?? DEFAULT_TIMEOUT_SECONDS;
		if (!Number.isInteger(timeout) || timeout < 1) throw new Error("timeout_seconds must be a whole number of 1 or more.");
		return timeout;
	}

	/** Run python3 with `argv` for a watch in a process group of its own; its stdout goes to the output file (`out` "w" starts it new). */
	function startAsk(watch: Watch, argv: string[], cwd: string, out: "w" | "a", err: "w" | "a"): ChildProcess {
		const stdout = openSync(watch.files.stdout, out), stderr = openSync(watch.files.stderr, err);
		try {
			// A process group of its own, so a stop also ends the herdr client that ask.py waits on.
			return spawn("python3", argv, { cwd, detached: true, stdio: ["ignore", stdout, stderr] });
		} finally {
			closeSync(stdout);
			closeSync(stderr);
		}
	}

	/** Follow a running child of a watch: a signal to it ends its group, and its end goes to `done`. */
	function follow(watch: Watch, child: ChildProcess, done: (code: number | null, signal: string | null) => void): void {
		watch.pid = child.pid as number;
		watch.child = child;
		// The child runs, so "close" follows its exit. An "error" now is a failed kill; the watch goes on.
		child.on("error", () => {});
		// A signal from another process can end ask.py alone; SIGTERM to its group then ends the herdr client too.
		// After a stop or a shutdown the group got SIGTERM already, and a second one does no harm.
		child.once("exit", (_code, signal) => { if (signal) signalGroup(child.pid as number, "SIGTERM"); });
		child.once("close", (code, signal) => done(code, signal));
	}

	/**
	 * The end of ask.py. Exit 4 after a BLOCKED line: the agy auto-approval helper of the full edition, when present, makes the check of watch.py --blocked. When it
	 * answered an agy permission card (exit 0), ask.py --wait-only goes on with the time that is left; else the
	 * notification has exit 4 as before, with the line of the answer step in the stderr text.
	 */
	function askEnded(watch: Watch, code: number | null, signal: string | null): void {
		const resume = watch.resume;
		if (code !== 4 || signal || !resume || watch.state !== "running" || closed || !mayAnswer(watch)) {
			finish(watch, code, signal);
			return;
		}
		let output = "";
		const child = spawn("python3", [resume.script, "answer", "--pane", watch.pane], { cwd: resume.cwd, detached: true, stdio: ["ignore", "pipe", "pipe"] });
		if (child.pid === undefined) {
			child.once("error", () => finish(watch, code, signal));
			return;
		}
		child.stdout?.setEncoding("utf8").on("data", (chunk: string) => { output = (output + chunk).slice(-CAPTURE_LIMIT); });
		child.stderr?.setEncoding("utf8").on("data", (chunk: string) => { output = (output + chunk).slice(-CAPTURE_LIMIT); });
		follow(watch, child, (answerCode, answerSignal) => {
			try { if (output.trim()) appendFileSync(watch.files.stderr, `${output.trimEnd()}\n`); } catch { /* the folder is gone */ }
			if (answerCode !== 0 || answerSignal || watch.state !== "running" || closed) {
				finish(watch, code, signal);
				return;
			}
			const left = Math.max(1, Math.ceil((resume.deadline - Date.now()) / 1000));
			let next: ChildProcess;
			try {
				next = watch.task ? startWatcher(watch, true, resume.cwd, left)
					: startAsk(watch, [resume.ask, watch.pane, "--wait-only", "--timeout", String(left), "--max-chars", String(ASK_MAX_CHARS)], resume.cwd, "w", "a");
			} catch {
				finish(watch, code, signal);
				return;
			}
			if (next.pid === undefined) {
				next.once("error", () => finish(watch, code, signal));
				return;
			}
			follow(watch, next, (c, s) => askEnded(watch, c, s));
		});
	}

	/**
	 * Start ask.py on a pane as a child process and register the watch. herdr_watch_start and herdr_spawn share it.
	 * Without a prompt, ask.py runs with --wait-only: it sends nothing and prints the last reply when the pane settles.
	 */
	/** watch.py beside ask.py, in a terminal of the Herdr app (HC_TERMINAL_ID): then each watch is a task of the ledger of the space. */
	function ledgerScript(ask = findAskScript().path): string | undefined {
		if (!process.env.HC_TERMINAL_ID || !ask) return undefined;
		const script = join(dirname(ask), WATCH_SCRIPT);
		return existsSync(script) ? script : undefined;
	}

	const sessionArgs = (ctx: ExtensionContext) => {
		const file = ctx.sessionManager?.getSessionFile?.();
		return file ? ["--session", file] : [];
	};

	/** One ledger call of watch.py, and the last JSON line of its output. */
	async function ledgerCall(script: string, args: string[], cwd: string, abort?: AbortSignal) {
		const run = await runSpawn(script, args, cwd, LEDGER_CALL_SECONDS, abort);
		return { ...run, json: lastJsonLine(run.stdout) };
	}

	/** Start the watcher of a ledger task: a session of its own and no pipe, so it outlives this session and Pi. */
	function startWatcher(watch: Watch, waitOnly: boolean, cwd: string, timeout?: number): ChildProcess {
		const task = watch.task as NonNullable<Watch["task"]>;
		const args = [task.script, "--task", task.key, "--space", task.space, ...(waitOnly ? ["--wait-only"] : []), ...(timeout ? ["--timeout", String(timeout)] : [])];
		return spawn("python3", args, { cwd, detached: true, stdio: "ignore" });
	}

	/**
	 * Record the task in the ledger of the space before the send, then start its watcher. Undefined when the ledger did not
	 * record it: the caller keeps the session-owned ask.py, and the note says that a restart loses the reply.
	 */
	async function launchTask(watch: Watch, input: { pane: string; timeout: number; result?: string }, script: string, ctx: ExtensionContext): Promise<ChildProcess | string> {
		const args = ["--register", "--pane", input.pane, ...(watch.files.prompt ? ["--prompt-file", watch.files.prompt] : ["--wait-only"]),
			...(input.result ? ["--result", input.result] : []), "--timeout", String(input.timeout), ...(watch.label ? ["--label", watch.label] : []), ...sessionArgs(ctx)];
		let reg: Awaited<ReturnType<typeof ledgerCall>>;
		try { reg = await ledgerCall(script, args, ctx.cwd); } catch (error) { return error instanceof Error ? error.message : String(error); }
		const json = reg.json as { key?: unknown; space?: unknown; rearm?: unknown; watched?: unknown; final?: unknown; state?: unknown; ledger?: unknown; files?: { stdout?: unknown; stderr?: unknown; prompt?: unknown; outcome?: unknown } } | undefined;
		if (reg.code === WATCH_EXIT.watched && json?.final) {
			throw new Error(`The turn of the pane ${shownPane(input.pane)} has the final task ${String(json.key)} (${String(json.state)}): one task per turn, and a stop is not revived. No watch starts; herdr_collect with show ${String(json.key)} shows a collected reply.`);
		}
		if (reg.code === WATCH_EXIT.watched && json?.watched) {
			throw new Error(`The pane ${shownPane(input.pane)} has an open task ${String(json.key)}: a running watcher, a send in progress or a reply that waits for a collect. No second watch starts; call herdr_collect.`);
		}
		const files = json?.files;
		if (reg.code !== 0 || typeof json?.key !== "string" || typeof json.space !== "string" || typeof files?.stdout !== "string" || typeof files.stderr !== "string") {
			// The open task of the pane is not ours, or its terminal changed: no other wait reads that pane.
			if (reg.code === WATCH_EXIT.refused) throw new Error(reg.stderr.trim().slice(-STDERR_LIMIT));
			return reg.stderr.trim().split("\n").pop() || `watch.py --register exit ${reg.code ?? reg.signal}`;
		}
		watch.task = { key: json.key, space: json.space, script, ...(typeof json.ledger === "string" ? { ledger: json.ledger } : {}) };
		if (watch.files.prompt) sentKeys.add(json.key);
		// A wait for a task that this session did not register with a prompt (of another session or owner, or a pane with no task) answers no permission card.
		else if (!sentKeys.has(json.key)) watch.resume = undefined;
		watch.files = {
			dir: dirname(files.stdout), ...(watch.files.prompt ? { prompt: typeof files.prompt === "string" ? files.prompt : watch.files.prompt } : {}),
			stdout: files.stdout, stderr: files.stderr, ...(typeof files.outcome === "string" ? { outcome: files.outcome } : {}),
		};
		return startWatcher(watch, !watch.files.prompt || json.rearm === true, ctx.cwd);
	}

	async function launch(input: { pane: string; prompt?: string; timeout: number; label?: string; ask: string; name?: string; scripts?: string; result?: string }, ctx: ExtensionContext): Promise<Watch> {
		// The rule of delegate.py: a result file with content would end the wait at once with an old result.
		if (input.result && existsSync(input.result) && statSync(input.result).size > 0) throw new Error(`The result file has content already, so the wait would end at once: ${input.result}. Use a new path.`);
		stateDir ??= mkdtempSync(join(tmpdir(), "herdr-watch-"));
		const id = `w${++counter}`;
		const dir = join(stateDir, id);
		mkdirSync(dir, { recursive: true });
		const files: WatchFiles = { dir, stdout: join(dir, "stdout.txt"), stderr: join(dir, "stderr.txt") };
		if (input.prompt !== undefined) {
			files.prompt = join(dir, "prompt.md");
			writeFileSync(files.prompt, input.prompt);
		}
		const send = files.prompt === undefined ? ["--wait-only"] : ["--file", files.prompt];
		const watch: Watch = {
			id, pane: input.pane, name: input.name, scripts: input.scripts, label: oneLine(input.label ?? "", LABEL_LIMIT) || undefined,
			pid: 0, startedAt: Date.now(), files, state: "running",
		};
		const answer = join(dirname(input.ask), AUTO_APPROVE_SCRIPT);
		if (existsSync(answer)) watch.resume = { script: answer, ask: input.ask, cwd: ctx.cwd, deadline: watch.startedAt + input.timeout * 1000 };
		const script = ledgerScript(input.ask);
		const task = script ? await launchTask(watch, input, script, ctx) : undefined;
		if (typeof task === "string") watch.note = `No task record in the ledger (${task}): a restart or a coordinator change loses this reply.`;
		// The ordinary ask.py (no ledger task): only a watch that sends its prompt itself has the proof of the send, so a
		// wait-only watch answers no card. An earlier send of this session to the same pane is no proof of this turn.
		if (typeof task !== "object" && input.prompt === undefined) watch.resume = undefined;
		const child = task && typeof task !== "string" ? task
			: startAsk(watch, [input.ask, input.pane, ...send, "--timeout", String(input.timeout), "--max-chars", String(ASK_MAX_CHARS)], ctx.cwd, "w", "w");
		if (child.pid === undefined) {
			const message = await new Promise<string>(done => child.once("error", e => done(e.message)));
			throw new Error(`Could not start python3: ${message}`);
		}
		watches.set(id, watch);
		follow(watch, child, (code, signal) => askEnded(watch, code, signal));
		if (!exitHook && !watch.task) { process.on("exit", onExit); exitHook = true; }
		ui = ctx;
		return watch;
	}

	const watchLines = (watch: Watch, timeout: number) => [
		`Started watch ${titleOf(watch)} on pane ${shownPane(watch.pane)} (pid ${watch.pid}, timeout ${timeout}s).`,
		"Do not wait or poll: continue with other work.",
		"The reply arrives as a <herdr-task-notification> message when the pane finishes.",
		...(watch.task ? [`Ledger task ${watch.task.key}: its watcher outlives this session; herdr_collect collects the reply also after a restart or a coordinator change.`] : []),
		...(watch.note ? [watch.note] : []),
	];
	const fileLines = (files: WatchFiles) => [`prompt file: ${files.prompt ?? "none, wait only"}`, `output file: ${files.stdout}`, `stderr file: ${files.stderr}`];

	async function start(params: { pane: string; prompt?: string; prompt_file?: string; timeout_seconds?: number; label?: string; wait_only?: boolean; result_file?: string }, ctx: ExtensionContext) {
		if (closed) throw new Error("The session shuts down; no new watch starts.");
		const pane = params.pane.trim();
		if (!pane || pane.startsWith("-")) throw new Error("pane must be a pane id or an agent name.");
		if (params.wait_only && (params.prompt !== undefined || params.prompt_file !== undefined)) throw new Error("wait_only takes no prompt and no prompt_file.");
		const prompt = params.wait_only ? undefined : readPrompt(params, ctx);
		const timeout = timeoutOf(params.timeout_seconds);
		const ask = findAskScript();
		if (!ask.path) throw new Error(`ask.py of the herdr skill was not found. Searched: ${ask.searched.join(", ")}. Set HERDR_SKILL_DIR to the skill directory or install the herdr skill.`);
		const result = params.result_file?.trim() ? resolve(ctx.cwd, params.result_file.trim()) : undefined;
		const watch = await launch({ pane, prompt, timeout, label: params.label, ask: ask.path, result }, ctx);
		const body = [...watchLines(watch, timeout), ...fileLines(watch.files)].join("\n");
		return { content: text(body), details: { id: watch.id, pane, pid: watch.pid, files: watch.files, ...(watch.task ? { task: watch.task.key } : {}) } };
	}

	/** herdr_spawn: start a task session with spawn.py, then watch it with the prompt. A failed start starts no watch. */
	async function spawnAndWatch(params: SpawnParams, abort: AbortSignal | undefined, ctx: ExtensionContext) {
		if (closed) throw new Error("The session shuts down; no new pane starts.");
		if (params.role === "coordinator") {
			throw new Error("herdr_spawn starts task sessions only. A coordinator is a primary session, not a task session. "
				+ "For a coordinator handoff, use /handoff_coordinator, or run handoff.py --file <handoff.md> of the herdr skill one time in bash. "
				+ "Do not start a coordinator with spawn.py or herdr_spawn, and do not wait on a pane by hand.");
		}
		const cwd = params.cwd.trim();
		if (!isAbsolute(cwd)) throw new Error("cwd must be an absolute path.");
		if (params.extra_args?.includes("--unattended")) throw new Error("--unattended is an option of spawn.py, not a native argument. Set unattended to true.");
		const prompt = readPrompt(params, ctx);
		const timeout = timeoutOf(params.timeout_seconds);
		const found = findSkillScript("spawn.py");
		if (!found.path) throw new Error(`spawn.py of the herdr skill was not found. Searched: ${found.searched.join(", ")}. Set HERDR_SKILL_DIR to the skill directory or install the herdr skill.`);
		const scripts = dirname(found.path), ask = join(scripts, "ask.py");
		if (!existsSync(ask)) throw new Error(`ask.py of the herdr skill was not found beside spawn.py: ${ask}.`);
		if (abort?.aborted) throw new Error("The tool call was stopped before spawn.py started. No pane was started.");

		const limit = spawnTimeoutSeconds(params.harness);
		const run = await runSpawn(found.path, spawnArgs({ ...params, cwd }), ctx.cwd, limit, abort, ctx.sessionManager?.getSessionFile?.());
		const facts = spawnFacts(lastJsonLine(run.stdout));
		// An agy spawn that was stopped in the wait for its first turn printed no JSON line, but named its pane on stderr.
		const started = facts ? undefined : startedPane(run.stderr);
		const fail = (lines: string[]) => {
			const out = run.stdout.trim(), err = run.stderr.trim();
			const pane = facts ?? started;
			if (pane) lines.push(`pane: ${pane.pane_id} (${pane.name})`);
			// Exit 4: the pane waits for the decision of the user, so the result has no close command.
			if (pane && run.code !== 4) lines.push(`close: ${closeCommand(scripts, pane.pane_id)}`);
			lines.push(`stderr (last ${Math.min(err.length, STDERR_LIMIT)} characters):`, err.slice(-STDERR_LIMIT) || "(empty)");
			lines.push(`stdout (last ${Math.min(out.length, TAIL_LIMIT)} characters):`, out.slice(-TAIL_LIMIT) || "(empty)");
			return {
				content: text(lines.join("\n")), isError: true,
				details: { spawn: facts ?? null, ...(started ? { started } : {}), exitCode: run.code, signal: run.signal, timedOut: run.timedOut, aborted: run.aborted },
			};
		};
		const orphan = "A new pane can be open without a task: list the panes with panes.py of the herdr skill and close it with close.py.";
		const startedLine = started ? `The pane ${started.pane_id} (${started.name}) started and waited for its first turn. Close it with the close line, or read its screen.` : orphan;
		if (run.timedOut) return fail([`spawn.py did not finish in ${limit} seconds and was stopped. No watch was started.`, startedLine]);
		if (run.aborted) return fail(["The tool call was stopped while spawn.py ran. No watch was started.", startedLine]);
		if (run.code !== 0) {
			const exit = run.code ?? (run.signal ? `signal ${run.signal}` : "none");
			const lines = [`spawn.py failed: exit ${exit} (${SPAWN_EXIT_MEANING[run.code ?? -1] ?? "unknown exit code"}). No watch was started.`];
			if (run.code === 4 && facts) lines.push(`The question is the screen text at the end of the stderr text below. Show it to the user and wait for the decision. When that text is empty, read the question with \`last-reply.py ${facts.pane_id}\` of the herdr skill. Then send the task with herdr_watch_start, or close the pane.`);
			return fail(lines);
		}
		if (!facts) return fail(["spawn.py exited with 0 but printed no JSON line with name and pane_id. No watch was started."]);
		if (abort?.aborted || closed) {
			return fail([`The tool call was stopped after the pane started. The pane ${facts.pane_id} (${facts.name}) runs without a task. No watch was started.`,
				"Send the task with herdr_watch_start, or close the pane."]);
		}

		let watch: Watch;
		try {
			const result = params.result_file?.trim() ? resolve(cwd, params.result_file.trim()) : undefined;
			watch = await launch({ pane: facts.pane_id, prompt, timeout, label: params.label, ask, name: facts.name, scripts, result }, ctx);
		} catch (error) {
			return fail([`The pane ${facts.pane_id} (${facts.name}) started, but the watch did not start: ${error instanceof Error ? error.message : String(error)}`,
				"Send the task with herdr_watch_start, or close the pane."]);
		}
		const model = facts.model ? `${facts.model}${facts.model_source ? ` (${facts.model_source})` : ""}` : "not reported";
		const body = [
			`Started pane ${facts.pane_id} (${facts.say ? `${facts.name}, say ${facts.say}` : facts.name}): harness ${facts.harness ?? params.harness}, role ${params.role}, model ${model}, thinking ${facts.thinking ?? "harness default"}, placement ${facts.placement ?? "unknown"}.`,
			...(facts.agy_skip ? ["agy_skip: on (--dangerously-skip-permissions, session-only trustedWorkspaces)."] : []),
			// The warning of spawn.py, for example an --account override of a bad account of the model table.
			...(facts.warning ? [`Warning: ${facts.warning}`] : []),
			...watchLines(watch, timeout),
			`After you verify the result, close the pane: ${closeCommand(scripts, facts.pane_id)}`,
			...fileLines(watch.files),
		].join("\n");
		return { content: text(body), details: { spawn: facts, id: watch.id, pane: facts.pane_id, name: facts.name, pid: watch.pid, files: watch.files, ...(watch.task ? { task: watch.task.key } : {}) } };
	}

	function list(): string {
		return watches.size ? [...watches.values()].map(watch => summary(watch)).join("\n") : "No herdr watches in this session.";
	}

	function shutdown(): void {
		closed = true;
		for (const watch of watches.values()) {
			if (watch.state !== "running") continue;
			// The watcher of a ledger task goes on and publishes its outcome in the ledger; Pi does not wait for it.
			if (watch.task) { watch.child?.unref(); continue; }
			watch.state = "stopped";
			terminate(watch);
		}
		if (exitHook) { process.off("exit", onExit); exitHook = false; }
	}

	/**
	 * After a start, a reload, a new or a resumed session: list the open tasks of the ledger that this pane may collect. It
	 * reads no reply and changes nothing (--peek), and its notice waits for the next turn: it starts no turn and sends no input.
	 */
	async function recover(ctx: ExtensionContext): Promise<void> {
		const script = ledgerScript();
		if (!script) return;
		let run: Awaited<ReturnType<typeof ledgerCall>>;
		try { run = await ledgerCall(script, ["--collect", "--peek", "--json", ...sessionArgs(ctx)], ctx.cwd); } catch { return; }
		const groups = run.json?.groups as Record<string, Array<{ line?: unknown; authority?: unknown }>> | undefined;
		if (run.code === 0) coordinator = run.json?.role === "coordinator";
		if (closed || run.code !== 0 || !groups) return;
		const open = Object.values(groups).flat().filter(row => row.authority === true);
		if (!open.length) return;
		const content = ["<herdr-task-ledger>", `This pane may collect ${open.length} open task(s) of the space. Call herdr_collect before your next report: it collects each finished reply one time.`,
			typeof run.json?.text === "string" ? run.json.text : "", "</herdr-task-ledger>"].join("\n");
		try { pi.sendMessage({ customType: LEDGER_TYPE, content, display: true, details: { open: open.length } }, { deliverAs: "nextTurn" }); } catch { /* the runtime is gone */ }
		try { if (ctx.hasUI) ctx.ui.notify(`herdr-watch: ${open.length} open task(s) in the ledger of this space; herdr_collect collects them.`, "info"); } catch { /* a stale context */ }
	}

	pi.on("session_start", (_event, ctx) => {
		ui = ctx;
		if (ctx.hasUI) void recover(ctx);
	});
	pi.on("session_shutdown", () => shutdown());
	// A notification of a ledger reply enters the context of this session here. When herdr_collect took that reply while the
	// notification waited in the queue, it names the task and does not repeat the reply. Else a success counts as received:
	// herdr_collect then gives a short line for it. The outcome id, not the key, counts: a timeout notice never stands for a reply.
	pi.on("message_end", event => {
		const message = event.message as { role?: string; customType?: string; details?: WatchNotificationDetails };
		const d = message.details;
		if (message.role !== "custom" || message.customType !== CUSTOM_TYPE || typeof d?.task !== "string" || typeof d.outcome !== "string" || d.collected) return undefined;
		const id = `${d.task}:${d.outcome}`;
		const ledger = [...watches.values()].find(watch => watch.task?.key === d.task)?.task?.ledger;
		if (acked.has(id) || ledgerCollected(ledger, d.task, d.outcome)) {
			const content = ["<herdr-task-notification>", `task: ${titleOf(d)}`, `pane: ${paneOf(d)}`, `status: ${d.status}`, collectedLine(d.task, d.outcome), "</herdr-task-notification>"].join("\n");
			return { message: { ...event.message, content, details: { ...d, collected: true } } as typeof event.message };
		}
		// Delivered only for the proof that it carried: a cut reply is not whole (watch.py also never counts a notice for a result file).
		if (d.exitCode === 0 && !d.truncated) delivered.add(id);
		return undefined;
	});
	// The pre-report rule of herdr_collect goes to a coordinator session only, not to a task session.
	pi.on("before_agent_start", event => {
		const options = (event as { systemPromptOptions?: { toolGuidelines?: Record<string, string[]> } }).systemPromptOptions;
		if (coordinator && options?.toolGuidelines) options.toolGuidelines.herdr_collect = [...COLLECT_RULES];
	});

	pi.registerMessageRenderer<{ open?: number }>(LEDGER_TYPE, (message, { expanded, outputPad }, theme) => {
		const body = typeof message.content === "string" ? message.content : message.content.map(part => part.type === "text" ? part.text : "").join("\n");
		const box = new Box(outputPad, 1, t => theme.bg("customMessageBg", t));
		box.addChild(new Text(`${theme.fg("warning", `herdr-watch ledger · ${message.details?.open ?? 0} open task(s) · call herdr_collect`)}${expanded ? `\n${body}` : ""}`, 0, 0));
		return box;
	});

	pi.registerMessageRenderer<WatchNotificationDetails>(CUSTOM_TYPE, (message, { expanded, outputPad }, theme) => {
		const d = message.details;
		const body = typeof message.content === "string" ? message.content : message.content.map(part => part.type === "text" ? part.text : "").join("\n");
		const headline = d
			? `herdr-watch ${titleOf(d)} · pane ${paneOf(d)} · ${d.status} · exit ${d.exitCode ?? d.signal ?? "none"} · ${formatElapsed(d.elapsedMs)}`
			: "herdr-watch";
		const color = d && isReply(d) ? "success" : "warning";
		const replyLine = firstReplyLine(body);
		const second = expanded ? body : theme.fg("dim", replyLine.length > 160 ? `${replyLine.slice(0, 160)}...` : replyLine);
		const box = new Box(outputPad, 1, t => theme.bg("customMessageBg", t));
		box.addChild(new Text(`${theme.fg(color, headline)}${second ? `\n${second}` : ""}`, 0, 0));
		return box;
	});

	// Each tool runs one at a time with the other tool calls of a batch: a prompt_file that a tool of the same batch writes is complete before a watch reads it.
	pi.registerTool({
		name: "herdr_spawn",
		label: "Herdr spawn",
		executionMode: "sequential",
		description: "Start a task session in a new Herdr pane with spawn.py of the herdr skill, send it the task, and wait for its reply in the background. "
			+ `The call returns when spawn.py has started the pane (about 10 to 60 seconds, at most ${SPAWN_TIMEOUT_SECONDS} seconds; an agy pane also waits for the turn of its first message, the role prompt file, at most ${AGY_SPAWN_TIMEOUT_SECONDS} seconds), with the pane id, the agent name and a task id. `
			+ "Then the watch runs in the background. When the pane finishes, the reply arrives as a <herdr-task-notification> message that starts a turn. "
			+ "A failed start returns an error and starts no watch.",
		promptSnippet: "Start a task session in a new Herdr pane, send the task, and get its reply later as a task notification",
		promptGuidelines: [
			"Start every task session (researcher, scout, worker, reviewer) with herdr_spawn: one call starts the pane, sends the task and watches it. Do not run spawn.py and the blocking ask.py in the shell for it.",
			"Use the blocking ask.py of the herdr skill only when the user says to wait for the reply or not to use the watch.",
			"For a fan-out, call herdr_spawn once for each task in one turn, then continue; the notifications arrive one by one.",
			"After a <herdr-task-notification> of a herdr_spawn pane, verify the result, then close the pane with the command in its close line. "
				+ "A notification with a timeout or a blocked status has no close line: the pane still works or waits for the user, so do not close it.",
		],
		parameters: Type.Object({
			harness: Type.Optional(stringEnum(HARNESSES, { description: "The agent program: pi, claude or agy (the Antigravity CLI; it gets the role prompt and the task like the other harnesses). Omit it only when model is a name of the model table of the owner: its row gives the harness." })),
			role: stringEnum(ROLES, { description: "The role of the task session. coordinator is refused: a coordinator is a primary session." }),
			account: Type.Optional(stringEnum(CLAUDE_ACCOUNT_SLOTS, { description: "As spawn.py --account. claude: start claude1, claude2 or claude3 in place of claude. With a name of the model table (in model, or named by the role models in force or models.json): that account of its row, for one launch, also for pi; it starts even when the meter shows that account bad, with a warning. spawn.py refuses it for another harness with an exact model ID." })),
			model: Type.Optional(Type.String({ description: "A name of the model table of the owner (for example opus5.5xhigh or astra medium; SPAWN.md, \"Model table\"): the row gives the harness, the account, the model ID and, at the end of the name, the level. Else pi: provider/model or a name that pi --list-models finds one time. claude: a model ID or a CLI alias. agy: a slug of agy models. Omit it only when the role models in force or models.json of the herdr skill name a model for the role and the harness: without a model, spawn.py starts no pi or claude pane and the call returns its exit 2; agy starts with its default model. With role models in force, give the same launch or omit it: spawn.py resolves a table name on both sides and compares the harness, the account, the model ID and the level. Another launch, a role choice that does not resolve, or a model, provider, thinking or effort flag in extra_args (for claude also --settings), is refused with exit 5 unless owner_word is given. An exact model ID skips name resolution. Pi limits still match the final provider/model. With limits for this role, put --model before -- and omit --model and --provider from extra_args." })),
			thinking: Type.Optional(Type.String({ description: "off, minimal, low, medium, high, xhigh or max. Omit it for the level of the role models in force (same harness and account; an agy slug that carries an effort keeps it), else of models.json or of the harness." })),
			cwd: Type.String({ description: "Absolute working directory of the new agent" }),
			prompt: Type.Optional(Type.String({ description: "The task text. Give this or prompt_file." })),
			prompt_file: Type.Optional(Type.String({ description: "Path of a file with the task. Give this or prompt." })),
			timeout_seconds: Type.Optional(Type.Integer({ minimum: 1, description: `Seconds that ask.py waits for the reply. Default ${DEFAULT_TIMEOUT_SECONDS}.` })),
			label: Type.Optional(Type.String({ description: "A short label for the notification" })),
			result_file: Type.Optional(Type.String({ description: "In a pane of the Herdr app: the result file that the task writes. The watcher then waits for this file, not for the end of the turn, and herdr_collect shows its verdict line. Elsewhere it is ignored." })),
			unattended: Type.Optional(Type.Boolean({ description: "claude write roles only: allow edits in advance; the auto mode still decides each shell command. Only when the user asks for an unattended worker. Default false." })),
			strict: Type.Optional(Type.Boolean({ description: "Hard tool limits of the role (SPAWN.md). Only when the user asks for them. Default false." })),
			owner_word: Type.Optional(Type.String({ description: "A later word of the owner for this task or this role, as spawn.py --owner-word. Only when the owner chose inputs that differ from the role models in force (exit 5 of spawn.py); give the words of the owner." })),
			extra_args: Type.Optional(Type.Array(Type.String(), { description: "Native arguments of the harness, passed after --" })),
		}),
		execute: async (_id, params, signal, _onUpdate, ctx) => spawnAndWatch(params, signal, ctx),
	});

	pi.registerTool({
		name: "herdr_watch_start",
		label: "Herdr watch start",
		executionMode: "sequential",
		description: "Send a prompt to an agent in a Herdr pane that exists and wait for its reply in the background. With wait_only, send nothing and only wait for the reply of the turn that runs. Returns at once with a task id. When the pane finishes, the reply arrives as a <herdr-task-notification> message that starts a turn. Runs ask.py of the herdr skill. For a new task session, use herdr_spawn.",
		promptSnippet: "Send a prompt to a Herdr pane and get its reply later as a task notification",
		promptGuidelines: [
			"Send a prompt to a pane that exists with herdr_watch_start, not with the blocking ask.py, unless the user says to wait for the reply or not to use the watch.",
			"After herdr_spawn or herdr_watch_start, do not wait, sleep or poll for the reply. Continue with other work or end the turn; the reply arrives as a <herdr-task-notification> message.",
			"Act on a <herdr-task-notification> by its status line: a reply, no new reply or no transcript path (read the screen), a pane blocked on a question, or a timeout while the pane still works.",
			"To wait again for a pane that still works, for example after a timeout, call herdr_watch_start with wait_only true and no prompt. Never send the prompt again.",
		],
		parameters: Type.Object({
			pane: Type.String({ description: "Pane id or agent name of the Herdr pane" }),
			prompt: Type.Optional(Type.String({ description: "The prompt text. Give this or prompt_file, or wait_only." })),
			prompt_file: Type.Optional(Type.String({ description: "Path of a file with the prompt. Give this or prompt, or wait_only." })),
			wait_only: Type.Optional(Type.Boolean({ description: "true: send no prompt; wait until the pane settles and get its last reply. Give no prompt and no prompt_file then. Default false." })),
			timeout_seconds: Type.Optional(Type.Integer({ minimum: 1, description: `Seconds that ask.py waits for the reply. Default ${DEFAULT_TIMEOUT_SECONDS}.` })),
			label: Type.Optional(Type.String({ description: "A short label for the notification" })),
			result_file: Type.Optional(Type.String({ description: "In a pane of the Herdr app: the result file that the task writes. The watcher then waits for this file, not for the end of the turn, and herdr_collect shows its verdict line. Elsewhere it is ignored." })),
		}),
		execute: async (_id, params, _signal, _onUpdate, ctx) => start(params, ctx),
	});

	pi.registerTool({
		name: "herdr_watch_status",
		label: "Herdr watch status",
		executionMode: "sequential",
		description: "List the Herdr pane watches of this session (id, pane, label, running or done, elapsed time, exit code), or show one watch with the tail of its output.",
		parameters: Type.Object({
			id: Type.Optional(Type.String({ description: "A task id from herdr_watch_start. Omit it to list all watches." })),
		}),
		execute: async (_id, params) => {
			if (params.id === undefined) return { content: text(list()), details: { watches: [...watches.values()].map(record) } };
			const watch = watches.get(params.id);
			if (!watch) throw new Error(`No watch with id ${params.id}. ${list()}`);
			return { content: text(detail(watch)), details: { watches: [record(watch)] } };
		},
	});

	pi.registerTool({
		name: "herdr_watch_stop",
		label: "Herdr watch stop",
		executionMode: "sequential",
		description: "Stop one Herdr pane watch: SIGTERM to its ask.py process or its watcher. The pane itself keeps running; only the wait stops. A task of the ledger stays stopped: no later session collects or waits on it again.",
		parameters: Type.Object({ id: Type.String({ description: "A task id from herdr_watch_start, or the key of a ledger task from herdr_collect" }) }),
		execute: async (_id, params, signal, _onUpdate, ctx) => {
			// The id of the watch, or the key of its ledger task: a key stops its running attempt (after a re-arm, the new
			// one). A key with no running watch here is stopped in the ledger, also when an earlier attempt of it is done.
			const watch = watches.get(params.id) ?? [...watches.values()].find(item => item.task?.key === params.id && item.state === "running");
			const script = ledgerScript();
			if (!watch && script && /^[0-9a-f]{16}$/.test(params.id)) {
				const run = await ledgerCall(script, ["--stop", params.id], ctx.cwd, signal);
				return { content: text(run.code === 0 ? run.stdout.trim() : `The stop failed: ${run.stderr.trim().slice(-STDERR_LIMIT)}`), isError: run.code !== 0, details: { task: params.id, exitCode: run.code } };
			}
			if (!watch) throw new Error(`No watch with id ${params.id}. ${list()}`);
			if (watch.state !== "running") return { content: text(`Watch ${titleOf(watch)} is ${watch.state} already.`), details: { id: watch.id, state: watch.state } };
			// Stopped before any signal: the end of the watcher that the stop causes gives no notification and no turn.
			watch.state = "stopped";
			let note = "";
			if (watch.task) {
				// The ledger records the stop too, so no later session waits on this task again.
				const run = await ledgerCall(watch.task.script, ["--stop", watch.task.key], ctx.cwd, signal).catch((error: unknown) => ({ code: null, stderr: String(error) }));
				if (run.code !== 0) note = ` The ledger did not record the stop (${run.stderr.trim().slice(-STDERR_LIMIT)}): another session can still collect or wait on task ${watch.task.key}.`;
			}
			terminate(watch);
			const body = `Stopped watch ${titleOf(watch)}. No notification follows for it. The pane ${shownPane(watch.pane)} keeps running: the prompt can be delivered already. Read its last reply later with last-reply.py of the herdr skill.${note}`;
			return { content: text(body), ...(note ? { isError: true } : {}), details: { id: watch.id, state: watch.state, ...(watch.task ? { task: watch.task.key } : {}) } };
		},
	});

	/**
	 * herdr_collect: one page of the ledger of the space with the finished replies that fit on it (watch.py --collect).
	 * The replies of the page count as collected only after the acknowledgment (watch.py --ack) of their outcomes; a reply
	 * without it comes again at the next call. `show`: the reply of one collected task again (watch.py --show).
	 */
	async function collect(params: { show?: string }, abort: AbortSignal | undefined, ctx: ExtensionContext) {
		const script = ledgerScript();
		if (!script) throw new Error("herdr_collect needs a pane of the Herdr app (HC_TERMINAL_ID) and watch.py of the herdr skill beside ask.py. Here, read each task pane with last-reply.py of the herdr skill.");
		if (params.show !== undefined) {
			if (!/^[0-9a-f]{16}$/.test(params.show)) throw new Error("show takes the 16-character key of a ledger task.");
			const run = await ledgerCall(script, ["--show", params.show], ctx.cwd, abort);
			if (run.code === 0) return { content: text(run.stdout.trim()), details: { show: params.show } };
			return { content: text(`herdr_collect show failed (exit ${run.code ?? run.signal}): ${run.stderr.trim().slice(-STDERR_LIMIT)}`), isError: true, details: { show: params.show, exitCode: run.code } };
		}
		const run = await ledgerCall(script, ["--collect", "--json", ...sessionArgs(ctx), ...(delivered.size ? ["--delivered", [...delivered].join(",")] : [])], ctx.cwd, abort);
		const json = run.json as { text?: unknown; ledger?: unknown; next_check?: unknown; remaining?: unknown; collected?: Array<{ key?: unknown; outcome?: unknown }>; groups?: unknown } | undefined;
		if (run.code !== 0 || typeof json?.text !== "string") {
			return { content: text(`herdr_collect failed (exit ${run.code ?? run.signal}). Nothing was collected; each finished reply stays ready.\n${run.stderr.trim().slice(-STDERR_LIMIT)}`), isError: true, details: { exitCode: run.code } };
		}
		const items = (json.collected ?? []).filter(item => typeof item.key === "string" && typeof item.outcome === "string").map(item => `${item.key}:${item.outcome}`);
		const done: string[] = [];
		let note = "";
		if (items.length) {
			const ack = await ledgerCall(script, ["--ack", items.join(","), "--json", ...sessionArgs(ctx)], ctx.cwd, abort).catch((error: unknown) => ({ code: null, stderr: String(error), json: undefined }));
			const result = ack.json as { acked?: unknown[]; refused?: Array<{ key?: unknown; why?: unknown }> } | undefined;
			const ok = new Set((result?.acked ?? []).filter((key): key is string => typeof key === "string"));
			for (const item of items) {
				const key = item.split(":")[0];
				if (!ok.has(key)) continue;
				acked.add(item);
				delivered.delete(item);
				done.push(key);
			}
			const why = (result?.refused ?? []).map(item => `${String(item.key)}: ${String(item.why)}`).join("; ") || ack.stderr.trim().slice(-STDERR_LIMIT);
			if (done.length < items.length) note = `\nNot acknowledged (${why}): ${items.filter(item => !ok.has(item.split(":")[0])).join(", ")}. These replies stay ready and come again at the next herdr_collect, marked as shown before.`;
		}
		return { content: text(json.text + note), ...(note ? { isError: true } : {}), details: { ledger: json.ledger, next_check: json.next_check ?? null, collected: done, remaining: json.remaining ?? 0, groups: json.groups } };
	}

	/** The pre-report rule of herdr_collect for a coordinator session (before_agent_start adds it). */
	const COLLECT_RULES = [
		"Before each report to the user, call herdr_collect until it shows no more ready replies. Use each reply it collects, and show its ledger: requested, done with proof, running with the agent, blocked with the decision, next check.",
		"Do not report a task as running when herdr_collect shows its reply. A blocked task needs the decision in its line; do not read or close its pane without it.",
	];

	pi.registerTool({
		name: "herdr_collect",
		label: "Herdr collect",
		executionMode: "sequential",
		description: "Collect each finished task reply of this space one time and show the task ledger: requested, done with proof, running with the agent, blocked with the decision, and the next check. "
			+ "One call gives one page: a long reply comes as its file path, its size and a part, and the page says how many ready replies wait for the next call. "
			+ "It also takes the tasks of an earlier coordinator when the handoff journal names this pane as its accepted successor, or when that coordinator has ended and this pane holds the coordinator record of the space. "
			+ "It reads nothing of a pane whose live terminal differs from its record, sends no input, starts no turn and closes nothing.",
		promptSnippet: "Collect the finished task replies of this space and show the task ledger",
		parameters: Type.Object({
			show: Type.Optional(Type.String({ description: "The key of a collected task: show its reply again, and collect nothing." })),
		}),
		execute: async (_id, params, signal, _onUpdate, ctx) => collect(params, signal, ctx),
	});

	pi.registerCommand(CUSTOM_TYPE, {
		description: "List the Herdr pane watches of this session; /herdr-watch <id> shows one with the tail of its output",
		handler: async (args, ctx) => {
			const id = args.trim();
			const watch = id ? watches.get(id) : undefined;
			ctx.ui.notify(id ? (watch ? detail(watch) : `No watch with id ${id}.\n${list()}`) : list(), "info");
		},
	});
}
