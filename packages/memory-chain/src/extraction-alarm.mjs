// The alarm for failed and waiting OpenViking extractions. OpenViking writes one marker into each finished archive of a
// session: `.done`, or `.failed.json` when the archive ended as failed (a failed extraction or a cancelled task, for example).
// An archive with no marker waits, for example during a pause or behind an earlier archive of its session. The README, part
// "The extraction alarm", lists the known causes and says when to cancel. One run counts the markers of the last 24 hours
// and the archives that wait, and writes the result to one state file, which the status row of the kit reads. It writes
// nothing into the store.
import { chmodSync, mkdirSync, readdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { stateDir } from "./switch.mjs";

export const WINDOW_MS = 24 * 60 * 60 * 1000;
/** The alarm starts above this share of failures with at least MIN_FAILURES, or at MAX_STREAK failures in a row. */
export const MAX_RATE = 0.02;
export const MIN_FAILURES = 2;
export const MAX_STREAK = 5;
/**
 * An archive with no marker counts as waiting after this time. OpenViking can try for much longer. During a pause, the
 * archive waits until the pause ends. When the model fails for this archive but answers other calls, the error decides:
 * - 429, 5xx, connection: at least 24 hours. Without an end when fewer than 10 other archives call the model in 24 hours, or
 *   when more than 20% of the others have a failed call each day; many restarts with few archives have the same effect.
 * - Timeout, unknown provider error, 403, 404: failed after 5 counted failures. A failure counts only when the model answered
 *   another call after the failure before it.
 * The README names the other causes of a wait. A cancel of the oldest waiting archive of a session ends its wait.
 */
export const WAIT_MS = 2 * 60 * 60 * 1000;
/** An archive that did not change for this time does not count as waiting: as a rule, it stays from an old crash, and nothing works on it. */
export const WAIT_WINDOW_MS = 30 * 24 * 60 * 60 * 1000;
export const STATE_FILE = "extraction-alarm.json";
/** OpenViking writes its pauses into this file beside the store: `{ accounts: { <account>: … } }`. No file: no pause since its installation. */
export const PAUSE_FILE = "session_extraction_pause.json";

const folders = (dir) => readdirSync(dir, { withFileTypes: true }).filter((entry) => entry.isDirectory()).map((entry) => join(dir, entry.name));
/** The folders in `dir`, or none when it does not exist: a user with no session, a session with no archive. */
function foldersIfAny(dir) {
	try { return folders(dir); } catch (error) {
		if (error?.code === "ENOENT" || error?.code === "ENOTDIR") return [];
		throw error;
	}
}
function changed(path) {
	try { return statSync(path).mtimeMs; } catch (error) {
		if (error?.code === "ENOENT") return 0;
		throw error;
	}
}

/**
 * The time since which an archive with no marker waits: its messages, or the newest retry (`.failure-before-<task>.json`).
 * The time of the folder and of `.meta.json` is no measure, because an attempt during a pause can change them.
 */
function waitsSince(archive, folderTime) {
	const times = readdirSync(archive).filter((name) => name === "messages.jsonl" || name.startsWith(".failure-before-")).map((name) => changed(join(archive, name)));
	return Math.max(0, ...times) || folderTime;
}

/**
 * The markers of the last WINDOW_MS, as `{ at, failed }`, and the number of archives that wait. `store` is the folder that holds the accounts
 * (`<store>/<account>/user/<user>/sessions/<session>/history/<archive>`). A retry that worked leaves `.done`, which wins.
 */
export function readStore(store, now) {
	const accounts = folders(store).map((account) => join(account, "user")).filter((dir) => changed(dir));
	if (!accounts.length) throw Object.assign(new Error("no account"), { code: "ENOSTORE" });
	const markers = [];
	let waiting = 0, archives = 0;
	for (const session of accounts.flatMap(foldersIfAny).flatMap((user) => foldersIfAny(join(user, "sessions")))) {
		for (const archive of foldersIfAny(join(session, "history"))) {
			archives += 1;
			// A new marker changes the time of its folder, so an older folder holds no marker of the period.
			const folderTime = changed(archive);
			if (folderTime < now - WAIT_WINDOW_MS) continue;
			const done = changed(join(archive, ".done")), at = done || changed(join(archive, ".failed.json"));
			if (at >= now - WINDOW_MS) markers.push({ at, failed: !done });
			else if (!at && waitsSince(archive, folderTime) < now - WAIT_MS) waiting += 1;
		}
	}
	// Accounts and no archive at all: a new server, or a store with another folder layout. The check knows nothing then.
	if (!archives) throw Object.assign(new Error("no archive"), { code: "ENOARCHIVE" });
	return { markers, waiting };
}

/** The number of accounts whose extraction OpenViking pauses now. A file that is not as expected is an error, not "no pause". */
export function readPaused(store) {
	let text;
	try { text = readFileSync(join(dirname(resolve(store)), PAUSE_FILE), "utf8"); } catch (error) {
		if (error?.code === "ENOENT") return 0;
		throw error;
	}
	let accounts;
	try { accounts = JSON.parse(text)?.accounts; } catch { /* not JSON */ }
	if (!accounts || typeof accounts !== "object") throw Object.assign(new Error("pause file"), { code: "EPAUSEFILE" });
	return Object.keys(accounts).length;
}

/**
 * The counts and the decision. `streak` is the number of failures since the last archive that worked. `alarm` is the
 * verdict on the whole; `failing` says that the failures alone give the alarm.
 */
export function judge(markers, waiting = 0, paused = 0) {
	const total = markers.length, failed = markers.filter((marker) => marker.failed).length;
	const newest = [...markers].sort((a, b) => b.at - a.at);
	const lastDone = newest.findIndex((marker) => !marker.failed);
	const streak = lastDone < 0 ? total : lastDone;
	const rate = total ? failed / total : 0;
	const failing = (failed >= MIN_FAILURES && rate > MAX_RATE) || streak >= MAX_STREAK;
	return { done: total - failed, failed, rate: Number(rate.toFixed(4)), streak, waiting, paused, failing, alarm: failing || waiting > 0 || paused > 0 };
}

/** One run: read the store, write the state file (mode 0600). A store that cannot be read is a state too, not a quiet pass. */
export function check({ store, env = process.env, now = Date.now(), file = join(stateDir(env), STATE_FILE) }) {
	let result;
	try {
		const { markers, waiting } = readStore(store, now);
		result = judge(markers, waiting, readPaused(store));
	} catch (error) { result = { error: String(error?.code ?? "error") }; }
	const state = { version: 1, checkedAt: new Date(now).toISOString(), windowHours: WINDOW_MS / 3_600_000, ...result };
	mkdirSync(join(file, ".."), { recursive: true, mode: 0o700 });
	const part = `${file}.${process.pid}.part`;
	writeFileSync(part, `${JSON.stringify(state)}\n`, { mode: 0o600 });
	chmodSync(part, 0o600);
	renameSync(part, file);
	return state;
}

/** The command. Exit code 0 (also with an alarm: the state file carries it), 1 for a store that cannot be read, 2 for a bad argument. */
export function main(argv, { env = process.env, stdout = process.stdout, stderr = process.stderr } = {}) {
	if (argv.length !== 2 || argv[0] !== "--store" || !argv[1]) {
		stderr.write("Usage: extraction-alarm.mjs --store <folder>\n");
		return 2;
	}
	const state = check({ store: argv[1], env });
	stdout.write(`${JSON.stringify(state)}\n`);
	return state.error ? 1 : 0;
}
