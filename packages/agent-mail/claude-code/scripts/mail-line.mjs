// The agent-mail check line, shared by the Claude Code hook check-hook.mjs and the Pi extension
// extensions/agent-mail. It runs `agent_mail.py check --one-line` with the 5-minute cache of the command and
// returns the one line only when mail waits. Each failure gives null: no command, no tracker, no token, missing
// labels, an untrusted tracker host, a timeout or any other exit. It never throws.
// The check runs with --trusted-only: a tracker from `git config tracker.api` must have a host of
// AGENT_MAIL_TRUSTED_HOSTS, else the command sends no request. A failed or timed-out check writes a stamp, keyed by
// the tracker, and the hooks skip the check for FAIL_PAUSE_MS after it.
import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { closeSync, constants, existsSync, fstatSync, mkdirSync, openSync, readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

// The task roles of the herdr skill (packages/tenantext/skills/herdr/roles.json).
export const ROLES = ["coordinator", "researcher", "scout", "worker", "reviewer"];
// A role from the environment goes to --role only in this form.
const ROLE_FORM = /^[a-z][a-z0-9_-]{0,39}$/;
// The wait for the check. The Claude Code hook has a timeout of 10 seconds.
export const CHECK_TIMEOUT_MS = 3000;
// After a failed or timed-out check, the hooks run no check for this time.
export const FAIL_PAUSE_MS = 5 * 60 * 1000;
const RECORD_MAX_BYTES = 64 * 1024;

/** The home folder: HOME, else the home of the user. */
export function homeOf(env) {
	return env.HOME && env.HOME.startsWith("/") ? env.HOME : homedir();
}

/** The command copy that `install.sh --with agent-mail` writes, beside the kit Betterleaks rules. */
export function commandPath(home) {
	return join(home, ".local", "share", "tenant-pi", "agent-mail", "agent_mail.py");
}

/**
 * The role for --role: AGENT_MAIL_ROLE, else HERDR_ROLE, else the role in the herdr skill record of this pane, else
 * null. The record is <folder>/panes/<id>.json, as record_path of the herdr skill (_common.py): <folder> is
 * HERDR_SKILL_STATE_DIR, else $XDG_STATE_HOME/herdr-skill, else ~/.local/state/herdr-skill; <id> is HC_TERMINAL_ID
 * (herdr-core), else HERDR_PANE_ID (Herdr 1), with `:` and `/` replaced by `_`. The hook does not ask herdr-core
 * whether the record is current, so an old record of a reused pane address can give an old role.
 */
export function resolveRole(env, home = homeOf(env)) {
	for (const name of ["AGENT_MAIL_ROLE", "HERDR_ROLE"]) {
		const value = (env[name] || "").trim().toLowerCase();
		if (value) return ROLE_FORM.test(value) ? value : null;
	}
	const state = env.HERDR_SKILL_STATE_DIR
		|| join(env.XDG_STATE_HOME && env.XDG_STATE_HOME.startsWith("/") ? env.XDG_STATE_HOME : join(home, ".local", "state"), "herdr-skill");
	for (const id of [env.HC_TERMINAL_ID, env.HERDR_PANE_ID]) {
		if (!id || !id.trim()) continue;
		try {
			const raw = readFileSync(join(state, "panes", id.trim().replace(/[:/]/g, "_") + ".json"));
			if (raw.length > RECORD_MAX_BYTES) continue;
			const role = JSON.parse(raw.toString("utf8"))?.role;
			if (ROLES.includes(role)) return role;
		} catch {
			// No record, or no valid one: try the next pane variable.
		}
	}
	return null;
}

/** The arguments of the check: --role only with a role; the command accepts a check with no role. */
export function checkArgs(command, role) {
	return [command, "check", "--one-line", "--trusted-only", ...(role ? ["--role", role] : [])];
}

/** The cache folder of agent_mail.py: AGENT_MAIL_CACHE_DIR, else $XDG_CACHE_HOME/agent-mail, else ~/.cache/agent-mail. */
export function cacheDir(env, home) {
	const own = (env.AGENT_MAIL_CACHE_DIR || "").trim();
	if (own.startsWith("/")) return own;
	const xdg = (env.XDG_CACHE_HOME || "").trim();
	return join(xdg.startsWith("/") ? xdg : join(home, ".cache"), "agent-mail");
}

/** The tracker of the check as agent_mail.py finds it: TRACKER_API, else `git config --get tracker.api` of cwd. */
async function trackerOf(env, cwd, run) {
	const own = (env.TRACKER_API || "").trim();
	if (own) return own;
	const result = await run("git", ["config", "--get", "tracker.api"], { cwd, env, timeout: 2000 });
	return result && result.code === 0 ? String(result.stdout || "").trim() : "";
}

/** The failure stamp of one tracker. */
export function stampPath(env, home, tracker) {
	const key = createHash("sha256").update(tracker).digest("hex").slice(0, 24);
	return join(cacheDir(env, home), "hook-failed-" + key);
}

function pausedByStamp(path, now) {
	try {
		const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
		try {
			if (!fstatSync(fd).isFile()) return false;
			const at = Number(readFileSync(fd, "utf8"));
			return Number.isFinite(at) && now - at >= 0 && now - at < FAIL_PAUSE_MS;
		} finally { closeSync(fd); }
	} catch {
		return false;
	}
}

function writeStamp(path, now) {
	try {
		mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
		const tmp = path + "." + process.pid + ".tmp";
		// "wx": create a new file only, so the write never follows or reuses an existing path.
		writeFileSync(tmp, String(now), { mode: 0o600, flag: "wx" });
		renameSync(tmp, path);
	} catch {
		// No stamp: the next hook runs the check again.
	}
}

/**
 * The line `agent-mail: ...` when mail waits, else null.
 * run(file, args, options) is a test seam with the result of execFile: { code, stdout }.
 */
export async function mailLine({ env = process.env, cwd = process.cwd(), run = runFile } = {}) {
	try {
		const home = homeOf(env);
		const command = commandPath(home);
		// No install, no check: the hook adds no process start to a session of a host without the module.
		if (!existsSync(command)) return null;
		const stamp = stampPath(env, home, await trackerOf(env, cwd, run));
		if (pausedByStamp(stamp, Date.now())) return null;
		const result = await run("python3", checkArgs(command, resolveRole(env, home)), {
			cwd, env, timeout: CHECK_TIMEOUT_MS,
		});
		if (!result || result.code !== 0) {
			writeStamp(stamp, Date.now());
			return null;
		}
		try {
			unlinkSync(stamp);
		} catch {
			// No stamp.
		}
		const line = String(result.stdout || "").split("\n").map((one) => one.trim()).find(Boolean);
		return line && line.startsWith("agent-mail:") ? line : null;
	} catch {
		return null;
	}
}

function runFile(file, args, options) {
	return new Promise((resolve) => {
		execFile(file, args, { ...options, encoding: "utf8", maxBuffer: 64 * 1024, killSignal: "SIGKILL" },
			(error, stdout) => resolve({ code: error ? (typeof error.code === "number" ? error.code : -1) : 0, stdout }));
	});
}
