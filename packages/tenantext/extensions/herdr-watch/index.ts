import { spawn, type ChildProcess } from "node:child_process";
import { randomUUID } from "node:crypto";
import { appendFileSync, closeSync, constants, existsSync, lstatSync, mkdirSync, mkdtempSync, openSync, readFileSync, type Stats, statSync, unlinkSync, writeFileSync } from "node:fs";
import { lstat, open, readdir } from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Box, Text, truncateToWidth } from "@earendil-works/pi-tui";
import { Type } from "typebox";
import { watchFolder, watchRow } from "../../shared/watch-row.ts";
import { EDITION_HARNESSES, hasHarness } from "../../src/edition.ts";
import { findSkillScript, KIT_HERDR_SCRIPTS, missingScriptAdvice } from "../../src/herdr-skill.ts";
import { SLOTS as CLAUDE_ACCOUNT_SLOTS } from "../../shared/claude-accounts.mjs";
import { claimAtStart } from "./start.ts";
import { recordWords } from "./words.ts";

export { findSkillScript };

export const CUSTOM_TYPE = "herdr-watch";
/** A notice of the task ledger of the space: it waits for the next turn and starts none. */
export const LEDGER_TYPE = "herdr-watch-ledger";
/** A session entry for a permission card that the auto-approval answered: a restart does not report that card again. */
export const ANSWERED_TYPE = "herdr-watch-answered";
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
/** The status of an exit 0 when each read of the transcript failed. */
export const UNREADABLE_STATUS = "cannot read transcript, read the screen";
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
/** A JSON peek has no replies, but also includes wait metadata beyond the visible page. */
const PEEK_LIMIT = 1_048_576;
/** Protocol 1: complete attempt metadata in peeks and a handoff publisher that ignores SIGUSR1. */
const FOLLOW_PROTOCOL = 1;
const KIT_SKILL = resolve(dirname(fileURLToPath(import.meta.url)), "../../skills/herdr");

/** The contract of the herdr skill (contract.json): the exit codes of ask.py and spawn.py and the marker lines of ask.py. */
interface ExitCodes { [name: string]: { code: number; meaning: string } }
interface Contract { ask: { exit: ExitCodes; no_new_reply_line: string; no_transcript_line: string; unreadable_transcript_line: string; blocked_line_prefix: string; not_sent_line_prefix: string }; spawn: { exit: ExitCodes; started_line_prefix: string }; watch: { exit: ExitCodes; review: { reviews: string; round: string } } }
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
/** ask.py exits with 0 and prints this line when each read of the transcript failed. */
export const UNREADABLE_LINE = CONTRACT.ask.unreadable_transcript_line;
/** On exit 4, ask.py prints this line when the prompt was sent (or none was due) and the pane then stopped. */
export const BLOCKED_LINE = CONTRACT.ask.blocked_line_prefix;
/** On exit 3 or 4, and on exit 2 when the handoff guard refused the send, ask.py prints this line: nothing was sent. */
export const NOT_SENT_LINE = CONTRACT.ask.not_sent_line_prefix;
/** The answer step of the auto-approval of agy permission cards, beside ask.py (SKILL.md of the herdr skill). */
export const AUTO_APPROVE_SCRIPT = "auto_approve.py";

/** The harnesses that herdr_spawn offers: those of this kit edition (src/edition.ts; the core edition starts pi only). */
export const HARNESSES: readonly string[] = EDITION_HARNESSES;
/** The roles of roles.json of the herdr skill, in its order. */
export const ROLES: readonly string[] = Object.keys((skillJson("roles.json") as { roles: Record<string, unknown> }).roles);

/** `prompt` is absent for a wait-only watch: it sends no prompt. `outcome`: the outcome file of a ledger task. */
interface WatchFiles { dir: string; prompt?: string; stdout: string; stderr: string; outcome?: string }

/** A registration owns its slot even before the claim. Legacy scripts create slot zero but reserve no retry. */
interface LedgerLaunch { pid?: number; attempt: number; registered?: number }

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
	/** Any watcher that owns the ledger row outlives this session. An observer never sends or answers. */
	task?: {
		key: string; space: string; script: string; ledger?: string; inherited?: boolean;
		/** Only the watcher can claim the attempt. An approval helper also changes watch.pid. */
		launch?: LedgerLaunch;
	};
	/** Why a watch in a terminal of the Herdr app has no task record. */
	note?: string;
	/** The line about the next step in the duty book, for the result of the tool call. */
	duty?: string;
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
	outputFile?: string;
	stderrFile?: string;
	/** A wake-up only, not a reply: herdr_collect must still return the proof. */
	ledgerOnly?: boolean;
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

interface StoredOutcome {
	id?: unknown; exit?: unknown; stdout?: unknown; cause?: unknown; attempt?: unknown; watcher?: { pid?: unknown };
}

/** A file or a ledger outcome must name the watcher and the attempt. Older files need the ledger's confirmation. */
function ownOutcome(launch: LedgerLaunch, row: LedgerRow | undefined, value?: StoredOutcome | null): value is StoredOutcome & { id: string } {
	if (!launch.pid || typeof value?.id !== "string" || value.watcher?.pid !== launch.pid) return false;
	if (value.attempt !== undefined && value.attempt !== launch.attempt) return false;
	if (!row) return value.attempt === launch.attempt;
	if (!claimedBy(launch, row)) return false;
	// The file can land before the ledger write. A finished row must confirm the same publication.
	return row.watcher ? row.watcher.pid === launch.pid && row.files?.stdout === value.stdout : row.outcome?.id === value.id;
}

function ledgerOutcome(watch: Watch, row?: LedgerRow): LedgerOutcome | undefined {
	const task = watch.task;
	if (!task?.launch || !watch.files.outcome) return undefined;
	try {
		const value = JSON.parse(readFileSync(watch.files.outcome, "utf8")) as StoredOutcome;
		if (!ownOutcome(task.launch, row ?? ledgerRow(task.ledger, task.key), value)) return undefined;
		return {
			id: value.id, exit: typeof value.exit === "number" ? value.exit : null,
			...(typeof value.stdout === "string" ? { stdout: value.stdout } : {}),
			...(Array.isArray(value.cause) ? { cause: value.cause.map(String).join(". Decision: ") } : {}),
		};
	} catch { return undefined; }
}

/** The row of a task in the ledger file, as watch.py wrote it, or undefined (no file, a failed read). */
interface LedgerRow {
	pane?: string; attempt?: number; claim_attempt?: number; claim_pid?: number | null; state?: unknown; send?: unknown; sent_turn?: unknown;
	outcome?: StoredOutcome | null;
	watcher?: { pid?: unknown } | null; files?: { stdout?: unknown } | null;
}

function claimedBy(launch: LedgerLaunch, row: LedgerRow | undefined): boolean {
	if (!launch.pid || row?.attempt !== launch.attempt) return false;
	// A numbered reservation also requires its own claim. Older writers can leave unknown claim fields intact.
	if (launch.registered && row.claim_pid !== launch.pid) return false;
	const publisher = row.watcher ?? (row.state === "ready" || row.state === "blocked" ? row.outcome?.watcher : undefined);
	// Only use a saved PID alone after recovery if it names this attempt.
	return publisher ? publisher.pid === launch.pid : row.claim_attempt === row.attempt && row.claim_pid === launch.pid;
}

/** Only a verified file carries reply text. A verified ledger publication still names the same wake. */
function publication(watch: Watch, row?: LedgerRow): { id: string; file?: LedgerOutcome } | undefined {
	const file = ledgerOutcome(watch, row);
	if (file) return { id: file.id, file };
	const launch = watch.task?.launch;
	if (launch && (row?.state === "ready" || row?.state === "blocked") && ownOutcome(launch, row, row.outcome)) {
		return { id: row.outcome.id };
	}
}

function ledgerRows(file: string | undefined): Record<string, LedgerRow> | undefined {
	if (!file) return undefined;
	try { return JSON.parse(readFileSync(file, "utf8")).tasks; } catch { return undefined; }
}

function ledgerRow(file: string | undefined, key: string): LedgerRow | undefined {
	return ledgerRows(file)?.[key];
}

/** watch.py --collect --peek --json. Only the script decides who may collect and which waits the handoff covers. */
interface PeekRow {
	key?: string; authority?: boolean; state?: string; pane?: string; outcome?: string | null;
	exit?: number | null; handoff?: boolean; interrupted?: boolean; attempt?: number; claim_pid?: number | null;
	/** The stored outcome that a late result replaces. The ledger keeps the old one until a collect. */
	replaces?: string | null;
}

const interruption = (attempt: number) => `interrupted-${attempt}`;
const wakeId = (key: string, outcome: string) => `${key}:${outcome}`;

/** The writer replaces the file. A read error is never proof that it stayed unchanged. */
function ledgerStamp(file: string): string | undefined {
	try {
		const { dev, ino, mtimeNs, ctimeNs } = statSync(file, { bigint: true });
		return `${dev}:${ino}:${mtimeNs}:${ctimeNs}`;
	} catch (error) { return (error as NodeJS.ErrnoException).code === "ENOENT" ? "missing" : undefined; }
}

/** True when the ledger file names this task as collected with this outcome (by any session). A failed read is false. */
function ledgerCollected(file: string | undefined, key: string, outcome: string): boolean {
	const task = ledgerRow(file, key);
	return task?.state === "collected" && task.outcome?.id === outcome;
}

/** The output file of the attempt that the watch runs or ran: a ledger watcher names its own file in its outcome, and
 * the ledger row names the file of the running attempt. Never the file of an earlier attempt. */
function attemptStdout(watch: Watch): string {
	if (!watch.task || watch.task.inherited) return watch.files.stdout;
	const row = ledgerRow(watch.task.ledger, watch.task.key);
	const outcome = ledgerOutcome(watch, row);
	if (outcome?.stdout) return outcome.stdout;
	return watch.task.launch && claimedBy(watch.task.launch, row) && typeof row?.files?.stdout === "string" ? row.files.stdout : watch.files.stdout;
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
	return harness === "agy" || (!harness && hasHarness("agy")) ? AGY_SPAWN_TIMEOUT_SECONDS : SPAWN_TIMEOUT_SECONDS;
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
	if (code === 0 && hasMarker(output, UNREADABLE_LINE)) return UNREADABLE_STATUS;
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
	// A refused send (the NOT SENT line, for example the handoff guard on exit 2) has no reply: its status lines stay.
	const stdout = replyOk ? raw : withoutReply(raw, PANE_STILL_WORKS.has(watch.exitCode ?? -1) || hasMarker(raw, NOT_SENT_LINE));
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

/** A notice never carries reply text, a previous card's output, or a command to close the pane. */
function ledgerNotice(watch: Watch, outcome: string, status: string, superseded = false): ReturnType<typeof buildNotification> {
	const key = watch.task!.key, pane = shownPane(watch.pane);
	const action = superseded ? "This notice needs no action. Leave the current wait unchanged." : "Collect before acting. This notification contains no reply.";
	const content = ["<herdr-task-notification>", `task: ${watch.id}`, `pane: ${pane}`, `status: ${status}`,
		`ledger task: ${key}. ${action}`, "</herdr-task-notification>"].join("\n");
	return { content, details: { id: watch.id, pane, status, task: key, outcome, ledgerOnly: true,
		exitCode: watch.exitCode ?? null, signal: watch.signal ?? null, elapsedMs: (watch.endedAt ?? Date.now()) - watch.startedAt, truncated: false } };
}

function summary(watch: Watch, now = Date.now()): string {
	const elapsed = formatElapsed((watch.endedAt ?? now) - watch.startedAt);
	const parts = [watch.id, watch.state, `pane=${shownPane(watch.pane)}`];
	if (watch.name) parts.push(`name=${shownPane(watch.name)}`);
	if (watch.label) parts.push(`label=${watch.label}`);
	if (watch.task) parts.push(`task=${watch.task.key}`);
	parts.push(`elapsed=${elapsed}`);
	if (watch.state === "running") parts.push(watch.child ? `pid=${watch.pid}` : "following ledger");
	else if (watch.endedAt) parts.push(`exit=${exitOf(watch)} (${statusOf(watch.exitCode, watch.signal, readText(attemptStdout(watch)))})`);
	return parts.join("  ");
}

/** Plain data of one watch for tool details. */
function record(watch: Watch) {
	return {
		id: watch.id, pane: watch.pane, name: watch.name ?? null, label: watch.label ?? null, state: watch.state,
		pid: watch.task?.inherited && !watch.child ? null : watch.pid, ...(watch.task ? { task: watch.task.key } : {}),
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
	if (!watch.child || watch.child.exitCode !== null || watch.child.signalCode !== null || signalGroup(watch.pid, signal)) return;
	try { watch.child?.kill(signal); } catch { /* already gone */ }
}

const text = (value: string) => [{ type: "text" as const, text: value }];

interface SpawnRun { code: number | null; signal: string | null; stdout: string; stdoutCut: boolean; stderr: string; timedOut: boolean; aborted: boolean }

/** Run spawn.py with an argument list and no shell, in a process group of its own. A timeout or an abort ends the group. */
function runSpawn(script: string, args: string[], cwd: string, limitSeconds: number, abort?: AbortSignal, sessionFile?: string, stdoutLimit = CAPTURE_LIMIT): Promise<SpawnRun> {
	return new Promise((done, fail) => {
		// PI_SESSION_FILE names the transcript of this session, as the bash tool of Pi does: spawn.py reads the role models in it.
		const env = sessionFile ? { ...process.env, PI_SESSION_FILE: sessionFile } : process.env;
		const child = spawn("python3", [script, ...args], { cwd, env, detached: true, stdio: ["ignore", "pipe", "pipe"] });
		let stdout = "", stderr = "", stdoutCut = false, timedOut = false, aborted = false;
		child.stdout?.setEncoding("utf8").on("data", (chunk: string) => {
			stdoutCut ||= stdout.length + chunk.length > stdoutLimit;
			stdout = (stdout + chunk).slice(-stdoutLimit);
		});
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
		child.once("close", (code, signal) => { settle(); done({ code, signal, stdout, stdoutCut, stderr, timedOut, aborted }); });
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
	then?: string;
	duty?: string;
	reviews?: string;
	round?: number;
	unattended?: boolean;
	strict?: boolean;
	owner_word?: string;
	extra_args?: string[];
}

/** The next step after a result (`then`) and the name of its duty in the duty book of the space (duty.py). */
interface NextStep { then?: string; duty?: string }

/** What a review task reviews (`reviews`) and the number of its review round. */
interface Review { reviews?: string; round?: number }

/** The review options of watch.py --register. Throw for a form that contract.json does not allow, before a pane starts or a prompt goes out. */
function reviewArgs({ reviews, round }: Review): string[] {
	const form = CONTRACT.watch.review;
	const fits = (pattern: string, value: string) => new RegExp(`^(?:${pattern})$`).test(value);
	if (reviews !== undefined && !fits(form.reviews, reviews)) throw new Error("reviews needs one commit, range (<a>..<b>), task key or pane address, at most 200 characters and no path. Nothing was started or sent.");
	if (round !== undefined && !fits(form.round, String(round))) throw new Error("round needs a whole number from 1 to 99. Nothing was started or sent.");
	return [...(reviews === undefined ? [] : ["--reviews", reviews]), ...(round === undefined ? [] : ["--round", String(round)])];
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
const DUTY_PARAMETERS = {
	then: Type.Optional(Type.String({ description: "In a pane of the Herdr app: what you do after the result, at most 1000 characters. It goes into the duty book of the space in the same write as the task, and herdr_collect shows it beside the reply. The duty stays open until duty.py close of the herdr skill gets a proof." })),
	duty: Type.Optional(Type.String({ description: "The name of the duty of then. Several tasks can share one name, for example the reviewers of one round. An open duty of that name gets this task; a closed name is refused before anything starts." })),
};

const REVIEW_PARAMETERS = {
	reviews: Type.Optional(Type.String({ description: "Role reviewer only, in a pane of the Herdr app: what the task reviews, as one full commit hash, range <a>..<b> of full hashes, task key or pane address. The task row of the ledger keeps it. Elsewhere it is ignored." })),
	round: Type.Optional(Type.Integer({ minimum: 1, maximum: 99, description: "Role reviewer only, in a pane of the Herdr app: the number of the review round. Elsewhere it is ignored." })),
};

function stringEnum<T extends readonly string[]>(values: T, options: { description: string }) {
	return Type.Unsafe<T[number]>({ type: "string", enum: [...values], ...options });
}

/** The same records and rules as the Claude Code panel. Only ESRCH proves that a process is gone. */
async function readWatchRow(folder: string) {
	const seen = new Map<string, Stats>();
	return watchRow(folder, Date.now(), {
		list: async dir => {
			if (!(await lstat(dir)).isDirectory()) return [];
			return (await readdir(dir, { withFileTypes: true })).map(entry => ({ name: entry.name, isFile: entry.isFile() }));
		},
		read: async path => {
			const file = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
			try {
				const stat = await file.stat();
				if (!stat.isFile()) return "";
				seen.set(path, stat);
				return await file.readFile("utf8");
			} finally { await file.close(); }
		},
		alive: async pid => {
			try { process.kill(pid, 0); return true; }
			catch (error) { return (error as NodeJS.ErrnoException).code !== "ESRCH"; }
		},
		remove: async path => {
			// The writer can replace a record between the read and the process check.
			const before = seen.get(path), now = lstatSync(path);
			if (before && before.dev === now.dev && before.ino === now.ino && before.ctimeMs === now.ctimeMs) unlinkSync(path);
		},
	});
}

function showWatchRow(ctx: ExtensionContext) {
	if (ctx.mode !== "tui") return;
	const folder = watchFolder(process.env);
	if (!folder) return;
	let row: string | undefined;
	let requestRender: (() => void) | undefined;
	let busy = false, stopped = false;
	const refresh = async () => {
		if (busy || stopped) return;
		busy = true;
		try {
			const next = await readWatchRow(folder);
			if (stopped || next === row) return;
			if (next === undefined) {
				ctx.ui.setWidget(CUSTOM_TYPE, undefined);
				requestRender = undefined;
			} else if (row === undefined) {
				// Replacing a widget moves it past the other widgets above the editor.
				ctx.ui.setWidget(CUSTOM_TYPE, (tui, theme) => {
					requestRender = () => tui.requestRender();
					return { render: width => [truncateToWidth(theme.fg("accent", row ?? next), width)], invalidate() {} };
				});
			} else {
				row = next;
				requestRender?.();
				return;
			}
			row = next;
		} catch { /* A stale UI must not stop the watch. */ }
		finally { busy = false; }
	};
	return { refresh, hide() {
		stopped = true;
		try { if (row !== undefined) ctx.ui.setWidget(CUSTOM_TYPE, undefined); } catch { /* A stale UI must not stop recovery. */ }
	} };
}

/** `kitScripts`: the scripts folder of the herdr skill in this kit; a test gives a folder of fake scripts. Pi passes `pi` alone. */
export default function herdrWatch(pi: ExtensionAPI, { kitScripts = KIT_HERDR_SCRIPTS }: { kitScripts?: string } = {}) {
	const watches = new Map<string, Watch>();
	let row: ReturnType<typeof showWatchRow>;
	let timer: NodeJS.Timeout | undefined;
	const lifetime = new AbortController();
	// A wake belongs to its attempt, not the latest row for its key. Only message_end confirms delivery.
	type PendingWake = { watch: Watch; attempt?: number; message: ReturnType<typeof buildNotification>; /** An abort kept it from Pi. */ held?: boolean };
	const pending = new Map<string, PendingWake>();
	const handled = new Set<string>(); // Confirmed notifications, answered cards and acknowledged replies.
	const covered = (id: string) => pending.has(id) || handled.has(id);
	function resolveWake(id: string) {
		pending.delete(id);
		handled.add(id);
	}
	let idleLedger: { file: string; stamp: string } | undefined;
	let incomplete = false;
	let compatiblePeek: boolean | undefined;
	const followed = new Set<string>();
	// Only the ledger can stop a key permanently. A failed stop silences just the local attempt.
	const stopping = new Set<string>();
	const stoppedAttempts = new Map<string, number>();
	let registering = 0;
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
		return !!task.launch && claimedBy(task.launch, row) && sentKeys.has(task.key) && row?.send === "sent" && typeof row.sent_turn === "number"
			&& row.files?.stdout === stdout && (row.state === "blocked" || (row.state === "sent" && row.watcher?.pid === watch.pid));
	};
	let coordinator: boolean | undefined;
	/** The open tasks that this session registered or that the last answered check let this terminal collect, each with its
	 * ledger file. A session with no role follows its own tasks too. */
	const owned = new Map<string, string | undefined>();
	/** Refused checks in a row. A refusal proves nothing about the role or the tasks: only an answered check changes them. */
	let refusals = 0;
	/** Registrations and collects that worked. A check that started before one is older: it takes back nothing that one proved. */
	let registrations = 0;
	// A handoff observer can become the only publisher. Never terminate its process group on release.
	function release(watch: Watch) {
		if (!watch.task) return terminate(watch);
		if (!watch.child) return;
		watch.child.unref();
		if (!watch.task.inherited || ledgerRow(watch.task.ledger, watch.task.key)?.watcher?.pid === watch.pid) return;
		// Only the observer gets this signal. watch.py ignores it from just before the claim.
		try { watch.child.kill("SIGUSR1"); } catch { /* already gone */ }
	}
	const onExit = () => {
		lifetime.abort();
		for (const watch of watches.values()) release(watch);
	};
	let exitHook = false;

	function track(watch: Watch) {
		watches.set(watch.id, watch);
		if (!exitHook && (!watch.task || watch.task.inherited)) { process.on("exit", onExit); exitHook = true; }
	}

	function deliver({ content, details }: ReturnType<typeof buildNotification>, wake?: PendingWake): void {
		if (closed) return;
		try {
			pi.sendMessage({ customType: CUSTOM_TYPE, content, display: true, details }, { triggerTurn: true, deliverAs: "followUp" });
			if (wake) wake.held = false;
		} catch { return; } // Keep the wake pending for the next authorized peek.
		try {
			if (ui?.hasUI) ui.ui.notify(`herdr-watch ${titleOf(details)}: pane ${paneOf(details)} finished: ${details.status} (exit ${details.exitCode ?? details.signal ?? "none"})`, isReply(details) ? "info" : "warning");
		} catch { /* a stale context */ }
	}

	/** A final task, or a stop of this attempt, cancels the wake. */
	const cancelled = ({ watch, attempt }: PendingWake, current?: LedgerRow) => current?.state === "stopped" || current?.state === "collected"
		|| (attempt !== undefined && stoppedAttempts.get(watch.task!.key) === attempt);

	function sendWake(wake: PendingWake, current?: LedgerRow) {
		// Pi does not expose custom follow-ups in hasPendingMessages. Keep them here until Pi settles.
		if (coordinator && ui?.isIdle?.() === false) return;
		// A wake in the queue of a run that aborts goes out again when that run settles.
		// Without a user interface no check and no timer can send a held wake.
		if (ui?.hasUI && ui.signal?.aborted) { wake.held = true; return; }
		const { watch, attempt, message } = wake;
		// An unclaimed retry has no number. The next real attempt supersedes it, even if it uses the predicted number.
		const next = attempt === undefined ? watch.task!.launch!.attempt : attempt + 1;
		deliver(current?.attempt !== undefined && current.attempt >= next
			? ledgerNotice(watch, message.details.outcome!, `earlier wait superseded by attempt ${current.attempt}`, true)
			: message, wake);
	}

	/** The last way out of a wake that an abort held, for the timer: no peek sent it. Like finish, it reads only the row.
	 * A coordinator sends its wakes only after an authorized peek. */
	function sendHeld(ctx: ExtensionContext): boolean {
		if (coordinator || !ctx.isIdle?.()) return false;
		let sent = false;
		for (const [id, wake] of pending) {
			if (!wake.held || stopping.has(wake.watch.task!.key)) continue;
			const { ledger, key } = wake.watch.task!, current = ledgerRow(ledger, key);
			if (cancelled(wake, current)) { pending.delete(id); continue; }
			sendWake(wake, current);
			sent ||= !wake.held;
		}
		return sent;
	}

	/** Close and peek both offer a wake here. A retry sends the stored wake, never a reconstruction from the row. */
	function offer(watch: Watch, attempt: number | undefined, message: ReturnType<typeof buildNotification>, current?: LedgerRow) {
		const id = wakeId(watch.task!.key, message.details.outcome!);
		if (covered(id)) return;
		const wake = { watch, attempt, message };
		pending.set(id, wake);
		sendWake(wake, current);
	}

	function finish(watch: Watch, code: number | null, signal: string | null): void {
		if (watch.endedAt !== undefined) return;
		watch.endedAt = Date.now();
		watch.exitCode = code;
		watch.signal = signal;
		watch.child = undefined;
		if (watch.state !== "running") return;
		const task = watch.task;
		const row = task && ledgerRow(task.ledger, task.key);
		watch.state = row?.state === "stopped" ? "stopped" : "done";
		if (closed || watch.state === "stopped" || row?.state === "collected") return;
		if (!task?.launch) return deliver(buildNotification(watch));
		const launch = task.launch, result = publication(watch, row);
		// Without a reservation or claim the next number is only a prediction. Another launch can use it.
		const attempt = result || claimedBy(launch, row) ? launch.attempt : launch.registered;
		const outcome = result?.id ?? (attempt === undefined ? `unclaimed-${randomUUID()}` : interruption(attempt));
		const message = result?.file ? buildNotification(watch, result.file)
			: ledgerNotice(watch, outcome, `${result ? row?.state : "wait interrupted"}; call herdr_collect`);
		offer(watch, attempt, message, row);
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
		// Capture this decision before the helper runs. A later card has a different publication ID.
		const task = watch.task;
		const card = task && publication(watch, ledgerRow(task.ledger, task.key));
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
			const answered = answerCode === 0 && !answerSignal;
			if (answered && task && card) {
				resolveWake(wakeId(task.key, card.id));
				// The row keeps the card until the next claim. Only the session file carries the answer past a restart.
				try { pi.appendEntry(ANSWERED_TYPE, { task: task.key, outcome: card.id }); }
				catch {
					try {
						if (ui?.hasUI) ui.ui.notify(`herdr-watch ${titleOf(watch)}: the answered approval card ${card.id} of pane ${paneOf(watch)} (task ${task.key}) was not saved in the session. A restart can report it again.`, "warning");
					} catch { /* a stale context */ }
				}
			}
			if (!answered || watch.state !== "running" || closed) {
				finish(watch, code, signal);
				return;
			}
			const left = Math.max(1, Math.ceil((resume.deadline - Date.now()) / 1000));
			let next: ChildProcess;
			try {
				next = watch.task ? startWatcher(watch, true, resume.cwd, left)
					: startAsk(watch, [resume.ask, watch.pane, "--wait-only", "--timeout", String(left), "--max-chars", String(ASK_MAX_CHARS)], resume.cwd, "w", "a");
			} catch {
				finish(watch, null, null);
				return;
			}
			if (next.pid === undefined) {
				next.once("error", () => finish(watch, null, null));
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
	function ledgerScript(ask = findAskScript(process.env, homedir(), kitScripts).path): string | undefined {
		if (!process.env.HC_TERMINAL_ID || !ask) return undefined;
		const script = join(dirname(ask), WATCH_SCRIPT);
		return existsSync(script) ? script : undefined;
	}

	const sessionArgs = (ctx: ExtensionContext) => {
		const file = ctx.sessionManager?.getSessionFile?.();
		return file ? ["--session", file] : [];
	};

	const dutyArgs = (step: NextStep) => [...(step.then === undefined ? [] : ["--then", step.then]), ...(step.duty === undefined ? [] : ["--duty", step.duty])];

	/** Refuse a bad duty before a pane starts or a prompt goes out. watch.py --register checks it again under the ledger lock. */
	async function checkDuty(step: NextStep, ask: string, ctx: ExtensionContext, abort?: AbortSignal) {
		const args = dutyArgs(step);
		if (!args.length) return;
		const script = join(dirname(ask), "duty.py");
		if (!ledgerScript(ask) || !existsSync(script)) throw new Error("then and duty need a pane of the Herdr app (HC_TERMINAL_ID) with watch.py and duty.py of the herdr skill beside ask.py. Nothing was started or sent.");
		const run = await ledgerCall(script, ["check", ...args], ctx.cwd, abort);
		if (run.code !== 0) throw new Error(`The duty was refused, so nothing was started or sent: ${run.stderr.trim().slice(-STDERR_LIMIT) || `duty.py exit ${run.code ?? run.signal}`}`);
	}

	/** One ledger call of watch.py, and the last JSON line of its output. */
	async function ledgerCall(script: string, args: string[], cwd: string, abort?: AbortSignal) {
		const signal = abort ? AbortSignal.any([abort, lifetime.signal]) : lifetime.signal;
		if (signal.aborted) throw new Error("Ledger call cancelled.");
		const run = await runSpawn(script, args, cwd, LEDGER_CALL_SECONDS, signal, undefined, args.includes("--peek") ? PEEK_LIMIT : CAPTURE_LIMIT);
		return { ...run, json: lastJsonLine(run.stdout) };
	}

	/** Start the watcher of a ledger task: a session of its own and no pipe, so it outlives this session and Pi. */
	function startWatcher(watch: Watch, waitOnly: boolean, cwd: string, timeout?: number, registered?: number): ChildProcess {
		const task = watch.task as NonNullable<Watch["task"]>;
		const attempt = registered || (ledgerRow(task.ledger, task.key)?.attempt ?? 0) + 1;
		const args = [task.script, "--task", task.key, "--space", task.space, ...(waitOnly ? ["--wait-only"] : []),
			...(timeout ? ["--timeout", String(timeout)] : []), ...(registered ? ["--attempt", String(registered)] : [])];
		// Retire the previous launch even if starting a retry fails before it gets a PID.
		task.launch = { attempt, registered };
		const child = spawn("python3", args, { cwd, detached: true, stdio: "ignore" });
		task.launch.pid = child.pid;
		return child;
	}

	/**
	 * Record the task in the ledger of the space before the send, then start its watcher. Undefined when the ledger did not
	 * record it: the caller keeps the session-owned ask.py, and the note says that a restart loses the reply.
	 */
	async function launchTask(watch: Watch, input: { pane: string; timeout: number; result?: string } & NextStep & Review, script: string, ctx: ExtensionContext): Promise<ChildProcess | Watch | string> {
		const args = ["--register", "--pane", input.pane, ...(watch.files.prompt ? ["--prompt-file", watch.files.prompt] : ["--wait-only"]),
			...(input.result ? ["--result", input.result] : []), "--timeout", String(input.timeout), ...(watch.label ? ["--label", watch.label] : []), ...sessionArgs(ctx), ...dutyArgs(input), ...reviewArgs(input)];
		let reg: Awaited<ReturnType<typeof ledgerCall>>;
		registering++;
		try { reg = await ledgerCall(script, args, ctx.cwd); }
		catch (error) {
			if (closed) throw error;
			return error instanceof Error ? error.message : String(error);
		} finally { registering--; }
		const json = reg.json as { key?: unknown; space?: unknown; attempt?: unknown; rearm?: unknown; watched?: unknown; final?: unknown; state?: unknown; ledger?: unknown; files?: { stdout?: unknown; stderr?: unknown; prompt?: unknown; outcome?: unknown } } | undefined;
		if (closed) throw new Error("The session shut down during registration.");
		const checked = reg.code === WATCH_EXIT.watched || reg.code === WATCH_EXIT.refused ? await recheck(ctx) : undefined;
		if (reg.code === WATCH_EXIT.watched && json?.final) {
			throw new Error(`The turn of the pane ${shownPane(input.pane)} has the final task ${String(json.key)} (${String(json.state)}): one task per turn, and a stop is not revived. No watch starts; herdr_collect with show ${String(json.key)} shows a collected reply.`);
		}
		if (reg.code === WATCH_EXIT.watched && json?.watched) {
			const attached = typeof json.key === "string" && checked?.get(json.key);
			if (!watch.scripts && attached) return attached;
			throw new Error(`The pane ${shownPane(input.pane)} has an open task ${String(json.key)}: a running watcher, a send in progress or a reply that waits for a collect. No second watch starts; call herdr_collect.`);
		}
		const files = json?.files;
		if (reg.code !== 0 || typeof json?.key !== "string" || typeof json.space !== "string" || typeof files?.stdout !== "string" || typeof files.stderr !== "string") {
			// The open task of the pane is not ours, or its terminal changed: no other wait reads that pane.
			if (reg.code === WATCH_EXIT.refused) throw new Error(reg.stderr.trim().slice(-STDERR_LIMIT));
			return reg.stderr.trim().split("\n").pop() || `watch.py --register exit ${reg.code ?? reg.signal}`;
		}
		owned.set(json.key, typeof json.ledger === "string" ? json.ledger : undefined);
		registrations++;
		refusals = 0;
		const duty = (reg.json as { duty?: { id?: unknown; then?: unknown } }).duty;
		if (duty && typeof duty.id === "string") watch.duty = `then: ${typeof duty.then === "string" ? duty.then : "no next step is recorded"} (open duty ${duty.id})`;
		watch.task = { key: json.key, space: json.space, script, ...(typeof json.ledger === "string" ? { ledger: json.ledger } : {}) };
		if (watch.files.prompt) sentKeys.add(json.key);
		// A wait for a task that this session did not register with a prompt (of another session or owner, or a pane with no task) answers no permission card.
		else if (!sentKeys.has(json.key)) watch.resume = undefined;
		watch.files = {
			dir: dirname(files.stdout), ...(watch.files.prompt ? { prompt: typeof files.prompt === "string" ? files.prompt : watch.files.prompt } : {}),
			stdout: files.stdout, stderr: files.stderr, ...(typeof files.outcome === "string" ? { outcome: files.outcome } : {}),
		};
		const registered = typeof json.attempt === "number" && Number.isSafeInteger(json.attempt) && json.attempt > 0
			? json.attempt : json.rearm ? undefined : 0;
		return startWatcher(watch, !watch.files.prompt || json.rearm === true, ctx.cwd, undefined, registered);
	}

	function makeWatch(input: { pane: string; prompt?: string; name?: string; scripts?: string; label?: string }): Watch {
		stateDir ??= mkdtempSync(join(tmpdir(), "herdr-watch-"));
		const id = `w${++counter}`;
		const dir = join(stateDir, id);
		mkdirSync(dir, { recursive: true });
		const files: WatchFiles = { dir, stdout: join(dir, "stdout.txt"), stderr: join(dir, "stderr.txt") };
		if (input.prompt !== undefined) {
			files.prompt = join(dir, "prompt.md");
			writeFileSync(files.prompt, input.prompt);
		}
		return {
			id, pane: input.pane, name: input.name, scripts: input.scripts, label: oneLine(input.label ?? "", LABEL_LIMIT) || undefined,
			pid: 0, startedAt: Date.now(), files, state: "running",
		};
	}

	async function launch(input: { pane: string; prompt?: string; timeout: number; label?: string; ask: string; name?: string; scripts?: string; result?: string } & NextStep & Review, ctx: ExtensionContext): Promise<Watch> {
		// The rule of delegate.py: a result file with content would end the wait at once with an old result.
		if (input.result && existsSync(input.result) && statSync(input.result).size > 0) throw new Error(`The result file has content already, so the wait would end at once: ${input.result}. Use a new path.`);
		const watch = makeWatch(input);
		const { files } = watch;
		const send = files.prompt === undefined ? ["--wait-only"] : ["--file", files.prompt];
		const answer = join(dirname(input.ask), AUTO_APPROVE_SCRIPT);
		if (existsSync(answer)) watch.resume = { script: answer, ask: input.ask, cwd: ctx.cwd, deadline: watch.startedAt + input.timeout * 1000 };
		const script = ledgerScript(input.ask);
		const task = script ? await launchTask(watch, input, script, ctx) : undefined;
		if (typeof task === "object" && "state" in task) return task;
		if (typeof task === "string") watch.note = `No task record in the ledger (${task}): a restart or a coordinator change loses this reply.`;
		if (typeof task === "string" && dutyArgs(input).length) watch.duty = "then: NOT RECORDED, because the task has no ledger record. Record the next step with duty.py add.";
		else if (script && input.prompt !== undefined && !dutyArgs(input).length) watch.duty = "then: no next step is recorded for this task (then).";
		// The ordinary ask.py (no ledger task): only a watch that sends its prompt itself has the proof of the send, so a
		// wait-only watch answers no card. An earlier send of this session to the same pane is no proof of this turn.
		if (typeof task !== "object" && input.prompt === undefined) watch.resume = undefined;
		const child = task && typeof task !== "string" ? task
			: startAsk(watch, [input.ask, input.pane, ...send, "--timeout", String(input.timeout), "--max-chars", String(ASK_MAX_CHARS)], ctx.cwd, "w", "w");
		if (child.pid === undefined) {
			const message = await new Promise<string>(done => child.once("error", e => done(e.message)));
			throw new Error(`Could not start python3: ${message}`);
		}
		track(watch);
		follow(watch, child, (code, signal) => askEnded(watch, code, signal));
		ui = ctx;
		return watch;
	}

	const watchLines = (watch: Watch, timeout: number) => [
		`Started watch ${titleOf(watch)} on pane ${shownPane(watch.pane)} (pid ${watch.pid}, timeout ${timeout}s).`,
		"Do not wait or poll: continue with other work.",
		"The reply arrives as a <herdr-task-notification> message when the pane finishes.",
		...(watch.task ? [`Ledger task ${watch.task.key}: its watcher outlives this session; herdr_collect collects the reply also after a restart or a coordinator change.`] : []),
		...(watch.note ? [watch.note] : []),
		...(watch.duty ? [watch.duty] : []),
	];
	const fileLines = (files: WatchFiles) => [`prompt file: ${files.prompt ?? "none, wait only"}`, `output file: ${files.stdout}`, `stderr file: ${files.stderr}`];

	async function start(params: { pane: string; prompt?: string; prompt_file?: string; timeout_seconds?: number; label?: string; wait_only?: boolean; result_file?: string } & NextStep & Review, ctx: ExtensionContext) {
		if (closed) throw new Error("The session shuts down; no new watch starts.");
		const pane = params.pane.trim();
		if (!pane || pane.startsWith("-")) throw new Error("pane must be a pane id or an agent name.");
		if (params.wait_only && (params.prompt !== undefined || params.prompt_file !== undefined)) throw new Error("wait_only takes no prompt and no prompt_file.");
		const review = reviewArgs(params);
		const prompt = params.wait_only ? undefined : readPrompt(params, ctx);
		const timeout = timeoutOf(params.timeout_seconds);
		const ask = findAskScript(process.env, homedir(), kitScripts);
		if (!ask.path) throw new Error(`ask.py of the herdr skill was not found. Searched: ${ask.searched.join(", ")}. ${missingScriptAdvice(kitScripts)}`);
		const result = params.result_file?.trim() ? resolve(ctx.cwd, params.result_file.trim()) : undefined;
		await checkDuty(params, ask.path, ctx);
		const watch = await launch({ pane, prompt, timeout, label: params.label, ask: ask.path, result, then: params.then, duty: params.duty, reviews: params.reviews, round: params.round }, ctx);
		if (watch.task?.inherited) {
			const status = watch.state === "running" ? "The original deadline stays in effect." : "Call herdr_collect for the outcome.";
			const lost = dutyArgs(params).length ? " The next step was not recorded: use duty.py add or duty.py then of the herdr skill." : "";
			const unrecorded = review.length ? " The values of reviews and round were not recorded." : "";
			const body = `No prompt was sent. Attached to watch ${watch.id} for ledger task ${watch.task.key} on pane ${shownPane(watch.pane)}. ${status}${lost}${unrecorded}`;
			return { content: text(body), details: { id: watch.id, pane: watch.pane, task: watch.task.key, attached: true, promptSent: false } };
		}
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
		if (reviewArgs(params).length && params.role !== "reviewer") throw new Error("reviews and round are for the role reviewer only. No pane was started.");
		const prompt = readPrompt(params, ctx);
		const timeout = timeoutOf(params.timeout_seconds);
		const found = findSkillScript("spawn.py", process.env, homedir(), kitScripts);
		if (!found.path) throw new Error(`spawn.py of the herdr skill was not found. Searched: ${found.searched.join(", ")}. ${missingScriptAdvice(kitScripts)}`);
		const scripts = dirname(found.path), ask = join(scripts, "ask.py");
		if (!existsSync(ask)) throw new Error(`ask.py of the herdr skill was not found beside spawn.py: ${ask}.`);
		await checkDuty(params, ask, ctx, abort);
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
			watch = await launch({ pane: facts.pane_id, prompt, timeout, label: params.label, ask, name: facts.name, scripts, result, then: params.then, duty: params.duty, reviews: params.reviews, round: params.round }, ctx);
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
		clearInterval(timer);
		row?.hide();
		row = undefined;
		onExit();
		for (const watch of watches.values()) {
			if (watch.state === "running" && !watch.task) watch.state = "stopped";
		}
		if (exitHook) { process.off("exit", onExit); exitHook = false; }
	}

	/** A handoff child may only observe another process's outcome. Its exit code and pid are not that outcome's.
	 * Read a fresh authorized peek on exit. If the child is lost, the timer still follows the same key. */
	function followTask(watch: Watch, ctx: ExtensionContext) {
		const task = watch.task!;
		const child = startAsk(watch, [task.script, "--task", task.key, "--space", task.space, "--wait-only", "--handoff"], ctx.cwd, "w", "w");
		if (!child.pid) { child.once("error", () => {}); return; }
		followed.add(task.key);
		follow(watch, child, () => {
			watch.child = undefined;
			if (!closed && watch.state === "running") void recheck(ctx);
		});
	}

	/** A ledger wake-up deliberately carries no reply. Only collect can check the pane and return the proof. */
	function wake(watch: Watch, row: PeekRow, outcome: string, current: LedgerRow) {
		const status = `${row.interrupted ? "wait interrupted" : row.state} in the ledger; call herdr_collect`;
		watch.state = "done";
		watch.endedAt = Date.now();
		watch.exitCode = typeof row.exit === "number" ? row.exit : null;
		release(watch);
		offer(watch, row.attempt ?? current.attempt ?? 0, ledgerNotice(watch, outcome, status), current);
	}

	function reconcile(ctx: ExtensionContext, script: string, space: string, ledger: string, rows: PeekRow[], retry: Set<string>) {
		// Take the stamp before the read, so a concurrent registration invalidates it. Even a foreign
		// open row needs peeks: a journal entry or the owner's exit can grant authority without a write.
		const stamp = ledgerStamp(ledger);
		const tasks = ledgerRows(ledger);
		if (stamp && (stamp === "missing" || (tasks && Object.values(tasks).every(t => t.state === "collected" || t.state === "stopped")))) {
			idleLedger = { file: ledger, stamp };
		}
		if (!tasks) return;
		// The peek grants authority over the key, not just its latest attempt. A final task cancels all its wakes.
		const authorized = new Set(rows.filter(r => r.authority === true && r.state !== "stopped" && r.state !== "collected").map(r => r.key));
		for (const [id, wake] of pending) {
			const key = wake.watch.task!.key, current = tasks[key];
			if (!current || cancelled(wake, current)) {
				pending.delete(id);
			} else if (authorized.has(key) && !stopping.has(key) && retry.has(id) && ctx.isIdle?.()) {
				sendWake(wake, current);
			}
		}
		const attached = new Map<string, Watch>();
		const active = new Map<string, Watch>();
		const inherited = new Map<string, Watch>();
		for (const w of watches.values()) {
			if (!w.task) continue;
			if (w.state === "running") active.set(w.task.key, w);
			if (w.task.inherited) inherited.set(w.task.key, w);
		}
		for (const row of rows) {
			const key = row.key;
			if (row.authority !== true || !key || !/^[0-9a-f]{16}$/.test(key) || stopping.has(key)) continue;
			// A stop or acknowledgment can land while the peek checks the other terminals.
			const current = tasks[key];
			if (!current || current.state === "stopped" || current.state === "collected") continue;
			if (current.attempt !== undefined && stoppedAttempts.get(key) === current.attempt) continue;
			const pane = row.pane ?? current.pane;
			if (typeof pane !== "string" || !pane || row.state === "collected" || row.state === "stopped") continue;
			let watch = active.get(key);
			// The original watcher owns delivery and any decision to resume after an approval.
			if (watch && !watch.task?.inherited) continue;
			if (!watch && registering) continue;
			// A new claim invalidates the snapshot. A peek can recover an outcome from disk
			// while the stored row still says sent, but only for that attempt.
			if ((row.attempt !== undefined && current.attempt !== undefined && row.attempt !== current.attempt)
				|| (row.claim_pid !== undefined && row.claim_pid !== current.claim_pid)) {
				if (watch) attached.set(key, watch);
				continue;
			}
			const ended = row.state === "ready" || row.state === "blocked";
			if (ended && current.state !== "sent" && current.outcome?.id && current.outcome.id !== row.outcome && current.outcome.id !== row.replaces) continue;
			if (!ended && current.state !== "sent" && current.state !== "requested") continue;
			const interrupted = interruption(row.attempt ?? current.attempt ?? 0);
			const outcome = row.interrupted ? interrupted : ended ? row.outcome : undefined;
			if (ended && !outcome) continue;
			// A local close also covers the startup grace period before a peek reports the interruption.
			if (covered(wakeId(key, outcome ?? interrupted))) {
				const previous = inherited.get(key);
				if (previous) attached.set(key, previous);
				continue;
			}
			// A legacy peek can authorize pending local wakes, but cannot start an inherited wait.
			if (!compatiblePeek) continue;
			if (!watch) {
				watch = makeWatch({ pane });
				watch.task = { key, space, script, ledger, inherited: true };
				track(watch);
			}
			attached.set(key, watch);
			// No snapshot for an owner restart or a manual takeover: follow by peek alone.
			const handoff = row.handoff === true;
			if (handoff && !followed.has(key)) {
				try { followTask(watch, ctx); } catch { /* The next peek can retry a failed launch. */ }
			}
			// A handoff may resume an interrupted attempt. Do not announce its old exit instead of the new result.
			if (outcome && !(handoff && watch.child)) wake(watch, row, outcome, current);
		}
		for (const [key, watch] of active) {
			if (!watch.task?.inherited || attached.has(key)) continue;
			// No longer authorized, collected, or stopped. Release only the observer.
			watch.state = tasks[key]?.state === "collected" ? "done" : "stopped";
			watch.endedAt = Date.now();
			release(watch);
		}
		return compatiblePeek ? attached : undefined;
	}

	const own = (rows: PeekRow[], ledger: unknown) => {
		for (const { key } of rows) if (key) owned.set(key, typeof ledger === "string" ? ledger : undefined);
	};
	const openRows = (groups: object) => (Object.values(groups).flat() as PeekRow[])
		.filter(row => row.authority === true && row.state !== "collected" && row.state !== "stopped");

	async function recover(ctx: ExtensionContext, startup: boolean) {
		const script = ledgerScript();
		if (closed || !ctx.hasUI || !script) return;
		idleLedger = undefined;
		// Do not retry a new send that races this peek. Never queue two copies while a turn runs.
		const retry = new Set(ctx.isIdle?.() ? pending.keys() : []);
		const registered = registrations;
		const run = await ledgerCall(script, ["--collect", "--peek", "--json", ...sessionArgs(ctx)], ctx.cwd);
		if (closed) return;
		if (run.code !== 0 && !run.stdoutCut) {
			// A temporary hc failure is not proof that the terminal uses another backend.
			if (/the task ledger needs a pane of the Herdr app|no herdr-core command|HC_TERMINAL_ID is not a terminal address/.test(run.stderr)
				|| /this process does not descend from the terminal|the terminal is not live/.test(run.stderr)) {
				coordinator ??= false;
				// An open task keeps the timer: only an authorized check can send its wake. The row can only end that.
				for (const [key, file] of owned) {
					// The ledger drops an old final row. A failed read proves nothing.
					const tasks = ledgerRows(file);
					if (tasks && ["collected", "stopped", undefined].includes(tasks[key]?.state as string | undefined)) owned.delete(key);
				}
				if (registrations !== registered) return;
				refusals = owned.size ? refusals + 1 : 1; // One refusal can be a brief fault: report the second.
				if (refusals === 2) ctx.ui.notify("herdr-watch: the ledger check is refused. Notifications of open tasks can wait until a check passes. Call herdr_collect.", "error");
			}
			return;
		}
		const { groups, space, ledger, role } = run.json ?? {};
		if (run.stdoutCut || !groups || typeof groups !== "object") {
			if (incomplete) return;
			incomplete = true;
			ctx.ui.notify("herdr-watch: incomplete ledger peek. Automatic notifications may stop. Call herdr_collect.", "error");
			return;
		}
		incomplete = false;
		refusals = 0;
		compatiblePeek = run.json?.follow_protocol === FOLLOW_PROTOCOL;
		// null is a known answer: this terminal has no role. An older watch.py can omit the field.
		if (registrations === registered || !coordinator) coordinator = role === undefined ? undefined : role === "coordinator";
		const rows = Object.values(groups).flat() as PeekRow[];
		const open = openRows(groups);
		if (registrations === registered) owned.clear();
		own(open, ledger);
		const attached = typeof space === "string" && typeof ledger === "string" ? reconcile(ctx, script, space, ledger, rows, retry) : undefined;
		if (!startup) return attached;
		if (!open.length) return;
		const content = ["<herdr-task-ledger>", `This pane may collect ${open.length} open task(s) of the space. Call herdr_collect before your next report: it collects each finished reply one time.`,
			typeof run.json?.text === "string" ? run.json.text : "", "</herdr-task-ledger>"].join("\n");
		try { pi.sendMessage({ customType: LEDGER_TYPE, content, display: true, details: { open: open.length } }, { deliverAs: "nextTurn" }); } catch { /* the runtime is gone */ }
		try { if (ctx.hasUI) ctx.ui.notify(`herdr-watch: ${open.length} open task(s) in the ledger of this space; herdr_collect collects them.`, "info"); } catch { /* a stale context */ }
	}

	// Serialize peeks. A tool or child that finishes during a peek needs one more read, not that older snapshot.
	let peeking: ReturnType<typeof recover> | undefined;
	async function recheck(ctx: ExtensionContext, startup = false) {
		if (peeking) await peeking;
		if (closed) return;
		peeking ??= recover(ctx, startup).catch(() => undefined).finally(() => { peeking = undefined; });
		return peeking;
	}

	pi.on("session_start", (_event, ctx) => {
		ui = ctx;
		clearInterval(timer);
		row?.hide();
		row = showWatchRow(ctx);
		void row?.refresh();
		if (ctx.hasUI && process.env.HC_TERMINAL_ID) {
			// Restore only notifications that led to a reply. A usage limit may have cut off the last turn.
			// An answered card needs no reply: the answer was the decision.
			let answered = false;
			for (const entry of (ctx.sessionManager?.getBranch?.() ?? []).slice().reverse()) {
				if (entry.type === "custom" && entry.customType === ANSWERED_TYPE) {
					const d = entry.data as { task?: unknown; outcome?: unknown } | undefined;
					if (typeof d?.task === "string" && typeof d.outcome === "string") resolveWake(wakeId(d.task, d.outcome));
					continue;
				}
				if (entry.type === "message" && entry.message.role === "assistant" && entry.message.stopReason === "stop") answered = true;
				if (!answered || entry.type !== "custom_message" || entry.customType !== CUSTOM_TYPE) continue;
				const d = entry.details as WatchNotificationDetails | undefined;
				if (d?.task && d.outcome) resolveWake(wakeId(d.task, d.outcome));
			}
			// The check reads the role of this pane, so it comes after a claim.
			const claim = claimAtStart(ctx, kitScripts);
			if (claim) void claim.then(() => recheck(ctx, true));
			else void recheck(ctx, true);
		}
		if (!row && !(ctx.hasUI && process.env.HC_TERMINAL_ID)) return;
		timer = setInterval(() => {
			void row?.refresh();
			// A wake sent here starts a turn. Its end checks the other wakes.
			if (peeking || sendHeld(ctx) || ((coordinator === false || refusals) && !owned.size)) return;
			if (idleLedger && !registering && ![...watches.values()].some(w => w.state === "running")
				&& ledgerStamp(idleLedger.file) === idleLedger.stamp) return;
			void recheck(ctx);
		}, 10_000);
		timer.unref?.();
	});
	pi.on("session_shutdown", shutdown);
	recordWords(pi, () => {
		const watch = ledgerScript(), duty = watch && join(dirname(watch), "duty.py");
		return duty && existsSync(duty) ? duty : process.env.HC_TERMINAL_ID && coordinator ? "" : undefined;
	});
	pi.on("agent_settled", (_event, ctx) => {
		// Escape clears the queue of Pi, but an abort by RPC keeps it: a second copy now would wake the session twice.
		if (pending.size && (coordinator || (owned.size && ctx.mode !== "rpc"))) void recheck(ctx);
	});
	// A notification of a ledger reply enters the context of this session here. When herdr_collect took that reply while the
	// notification waited in the queue, it names the task and does not repeat the reply. Else a success counts as received:
	// herdr_collect then gives a short line for it. The outcome id, not the key, counts: a timeout notice never stands for a reply.
	pi.on("message_end", event => {
		const message = event.message as { role?: string; customType?: string; details?: WatchNotificationDetails };
		const d = message.details;
		if (message.role !== "custom" || message.customType !== CUSTOM_TYPE || typeof d?.task !== "string" || typeof d.outcome !== "string" || d.collected) return undefined;
		const id = wakeId(d.task, d.outcome);
		resolveWake(id);
		const ledger = [...watches.values()].find(watch => watch.task?.key === d.task)?.task?.ledger;
		if (acked.has(id) || ledgerCollected(ledger, d.task, d.outcome)) {
			const content = ["<herdr-task-notification>", `task: ${titleOf(d)}`, `pane: ${paneOf(d)}`, `status: ${d.status}`, collectedLine(d.task, d.outcome), "</herdr-task-notification>"].join("\n");
			return { message: { ...event.message, content, details: { ...d, collected: true } } as typeof event.message };
		}
		// Delivered only for the proof that it carried: a cut reply is not whole (watch.py also never counts a notice for a result file).
		if (!d.ledgerOnly && d.exitCode === 0 && !d.truncated) delivered.add(id);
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
			+ `The call returns when spawn.py has started the pane (about 10 to 60 seconds, at most ${SPAWN_TIMEOUT_SECONDS} seconds${hasHarness("agy")
				? `; an agy pane also waits for the turn of its first message, the role prompt file, at most ${AGY_SPAWN_TIMEOUT_SECONDS} seconds` : ""}), with the pane id, the agent name and a task id. `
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
			harness: Type.Optional(stringEnum(HARNESSES, { description: hasHarness("claude") || hasHarness("agy")
				? "The agent program: pi, claude or agy (the Antigravity CLI; it gets the role prompt and the task like the other harnesses). Omit it only when model is a name of the model table of the owner: its row gives the harness."
				: "The agent program: pi, the only harness of this kit edition. Omit it only when model is a name of the model table of the owner: its row gives the harness." })),
			role: stringEnum(ROLES, { description: "The role of the task session. coordinator is refused: a coordinator is a primary session." }),
			// A kit edition without the harness claude keeps the account of a row of the model table (spawn.py --account).
			account: Type.Optional(hasHarness("claude")
				? stringEnum(CLAUDE_ACCOUNT_SLOTS, { description: "As spawn.py --account. claude: start claude1, claude2 or claude3 in place of claude. With a name of the model table (in model, or named by the role models in force or models.json): that account of its row, for one launch, also for pi; it starts even when the meter shows that account bad, with a warning. spawn.py refuses it for another harness with an exact model ID." })
				: Type.String({ description: "As spawn.py --account: with a name of the model table (in model, or named by the role models in force or models.json), that account of its row, for one launch. It starts even when the meter shows that account bad, with a warning. spawn.py refuses it with an exact model ID." })),
			model: Type.Optional(Type.String({ description: "A name of the model table of the owner (for example opus5.6xhigh or astra medium; SPAWN.md, \"Model table\"): the row gives the harness, the account, the model ID and, at the end of the name, the level. Else pi: provider/model or a name that pi --list-models finds one time. "
				+ (hasHarness("claude") ? "claude: a model ID or a CLI alias. " : "") + (hasHarness("agy") ? "agy: a slug of agy models. " : "")
				+ "Omit it only when no role models of the owner are in force and models.json of the herdr skill names a model for the role and the harness: without a model, spawn.py starts no "
				+ (hasHarness("claude") ? "pi or claude pane" : "pi pane") + " and the call returns its exit 2" + (hasHarness("agy") ? "; agy starts with its default model" : "") + ". With role models in force, give the same launch, also the level: spawn.py cannot see each choice, and without a model it can start the local default. It resolves a table name on both sides and compares the harness, the account, the model ID and the level. Another launch, a role choice that does not resolve, or a model, provider, thinking or effort flag in extra_args" + (hasHarness("claude") ? " (for claude also --settings)" : "") + ", is refused with exit 5 unless owner_word is given. An exact model ID skips name resolution. Pi limits still match the final provider/model. With limits for this role, put --model before -- and omit --model and --provider from extra_args." })),
			thinking: Type.Optional(Type.String({ description: "off, minimal, low, medium, high, xhigh or max. With role models of the owner in force, give their level" + (hasHarness("agy") ? " (an agy slug that carries an effort keeps it)" : "") + ". Else omit it for the level of models.json or of the harness." })),
			cwd: Type.String({ description: "Absolute working directory of the new agent" }),
			prompt: Type.Optional(Type.String({ description: "The task text. Give this or prompt_file." })),
			prompt_file: Type.Optional(Type.String({ description: "Path of a file with the task. Give this or prompt." })),
			timeout_seconds: Type.Optional(Type.Integer({ minimum: 1, description: `Seconds that ask.py waits for the reply. Default ${DEFAULT_TIMEOUT_SECONDS}.` })),
			label: Type.Optional(Type.String({ description: "A short label for the notification" })),
			result_file: Type.Optional(Type.String({ description: "In a pane of the Herdr app: the result file that the task writes. The watcher then waits for this file, not for the end of the turn, and herdr_collect shows its verdict line. Elsewhere it is ignored." })),
			...DUTY_PARAMETERS,
			...REVIEW_PARAMETERS,
			...(hasHarness("claude") ? {
				unattended: Type.Optional(Type.Boolean({ description: "claude write roles only: allow edits in advance; the auto mode still decides each shell command. Only when the user asks for an unattended worker. Default false." })),
			} : {}),
			strict: Type.Optional(Type.Boolean({ description: "Hard tool limits of the role (SPAWN.md). Only when the user asks for them. Default false." })),
			owner_word: Type.Optional(Type.String({ description: "A later word of the owner for this task or this role, as spawn.py --owner-word. Only when the owner chose inputs that differ from the role models in force (exit 5 of spawn.py); give the words of the owner." })),
			extra_args: Type.Optional(Type.Array(Type.String(), { description: "Native arguments of the harness, passed after --" })),
		}),
		// account has another schema in each edition and unattended is in the full edition only, so their static type is unknown here.
		execute: async (_id, params, signal, _onUpdate, ctx) => spawnAndWatch(params as SpawnParams, signal, ctx),
	});

	pi.registerTool({
		name: "herdr_watch_start",
		label: "Herdr watch start",
		executionMode: "sequential",
		description: "Send a prompt to an agent in a Herdr pane that exists and wait for its reply in the background. With wait_only, send nothing and only wait for the reply of the turn that runs. Returns at once with a task id. When the pane finishes, the reply arrives as a <herdr-task-notification> message that starts a turn. For an automatic inherited wait, attach without sending a prompt. For a new task session, use herdr_spawn.",
		promptSnippet: "Send a prompt to a Herdr pane and get its reply later as a task notification",
		promptGuidelines: [
			"Send a prompt to a pane that exists with herdr_watch_start, not with the blocking ask.py, unless the user says to wait for the reply or not to use the watch.",
			"After herdr_spawn or herdr_watch_start, do not wait, sleep or poll for the reply. Continue with other work or end the turn; the reply arrives as a <herdr-task-notification> message.",
			"Act on a <herdr-task-notification> by its status line: a reply, no new reply, no transcript path or an unreadable transcript (read the screen), a pane blocked on a question, or a timeout while the pane still works.",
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
			...DUTY_PARAMETERS,
			...REVIEW_PARAMETERS,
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
		description: "Stop one Herdr pane watch: SIGTERM to its ask.py process or its watcher. The pane itself keeps running. When the ledger confirms the stop, no later session collects or waits on that task.",
		parameters: Type.Object({ id: Type.String({ description: "A task id from herdr_watch_start, or the key of a ledger task from herdr_collect" }) }),
		execute: async (_id, params, signal, _onUpdate, ctx) => {
			// The id of the watch, or the key of its ledger task: a key stops its running attempt (after a re-arm, the new
			// one). A key with no running watch here is stopped in the ledger, also when an earlier attempt of it is done.
			const watch = watches.get(params.id) ?? [...watches.values()].find(item => item.task?.key === params.id && item.state === "running");
			const script = ledgerScript();
			const stopTask = async (path: string, key: string) => {
				stopping.add(key);
				try { return await ledgerCall(path, ["--stop", key], ctx.cwd, signal); }
				finally { stopping.delete(key); }
			};
			if (!watch && script && /^[0-9a-f]{16}$/.test(params.id)) {
				const run = await stopTask(script, params.id);
				return { content: text(run.code === 0 ? run.stdout.trim() : `The stop failed: ${run.stderr.trim().slice(-STDERR_LIMIT)}`), isError: run.code !== 0, details: { task: params.id, exitCode: run.code } };
			}
			if (!watch) throw new Error(`No watch with id ${params.id}. ${list()}`);
			if (watch.state !== "running") return { content: text(`Watch ${titleOf(watch)} is ${watch.state} already.`), details: { id: watch.id, state: watch.state } };
			// Stopped before any signal: the end of the watcher that the stop causes gives no notification and no turn.
			watch.state = "stopped";
			let note = "";
			if (watch.task) {
				const { key, ledger } = watch.task;
				const attempt = ledgerRow(ledger, key)?.attempt;
				const run = await stopTask(watch.task.script, key).catch((error: unknown) => ({ code: null, stderr: String(error) }));
				if (run.code !== 0) {
					if (attempt !== undefined) stoppedAttempts.set(key, attempt);
					note = ` The ledger did not confirm the stop (${run.stderr.trim().slice(-STDERR_LIMIT)}). Check task ${key} with herdr_collect.`;
				}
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
		if (run.json?.role === "coordinator") coordinator = true;
		// The check after this collect can be refused: the timer then still follows the open tasks of this page.
		own(openRows(json.groups ?? {}), json.ledger);
		registrations++;
		refusals = 0;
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
				resolveWake(item);
				delivered.delete(item);
				done.push(key);
			}
			const why = (result?.refused ?? []).map(item => `${String(item.key)}: ${String(item.why)}`).join("; ") || ack.stderr.trim().slice(-STDERR_LIMIT);
			if (done.length < items.length) note = `\nNot acknowledged (${why}): ${items.filter(item => !ok.has(item.split(":")[0])).join(", ")}. These replies stay ready and come again at the next herdr_collect, marked as shown before.`;
		}
		// Collect can finish before the first peek. Check this script's protocol and any completed peek.
		const automatic = ctx.hasUI && run.json?.role === "coordinator" && run.json.follow_protocol === FOLLOW_PROTOCOL
			&& compatiblePeek !== false && !incomplete;
		const header = automatic ? "Inherited waits: automatic\n" : incomplete ? "Incomplete ledger peek. Check inherited waits manually.\n" : "";
		return { content: text(header + json.text + note), ...(note ? { isError: true } : {}), details: { automatic, ledger: json.ledger, next_check: json.next_check ?? null, collected: done, remaining: json.remaining ?? 0, groups: json.groups } };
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
			+ "It reads nothing of a pane whose live terminal differs from its record, sends no input and closes nothing. In Pi, only a first line of 'Inherited waits: automatic' confirms automatic follow of inherited waits.",
		promptSnippet: "Collect the finished task replies of this space and show the task ledger",
		parameters: Type.Object({
			show: Type.Optional(Type.String({ description: "The key of a collected task: show its reply again, and collect nothing." })),
		}),
		execute: async (_id, params, signal, _onUpdate, ctx) => {
			try { return await collect(params, signal, ctx); }
			finally { void recheck(ctx); }
		},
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
