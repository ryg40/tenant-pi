/**
 * The Claude account store: one saved login per slot, and the swap of the live login of Claude Code.
 *
 * Claude Code keeps one login in its config folder (`~/.claude`, or `CLAUDE_CONFIG_DIR`). The store keeps one minimal
 * Claude config folder per slot under `${XDG_STATE_HOME:-~/.local/state}/claude-accounts/<slot>/`. A slot folder holds
 * only login data: `claudeAiOauth` in the macOS Keychain or `.credentials.json`, and `.claude.json` with `oauthAccount`. So
 * `CLAUDE_CONFIG_DIR=<slot folder> claude auth status` works in it. `state.json` names the active slot.
 * `login` runs `claude auth login` in a private folder outside the slots. It updates the live login only for the live slot.
 * `login` and `use` change only `claudeAiOauth` in the live credentials and `oauthAccount` in the live `.claude.json`.
 * Neither touches memory, settings, plugins, skills or sessions. This module never sends an OAuth request: the
 * official `claude` program renews a token. The meters import the read helpers; only the owner's command writes.
 */
import { spawn, spawnSync } from "node:child_process";
import { createHash, hash, randomUUID } from "node:crypto";
import { chmodSync, closeSync, existsSync, lstatSync, mkdirSync, openSync, readdirSync, readFileSync, realpathSync, renameSync, rmSync, writeFileSync, writeSync } from "node:fs";
import { homedir, userInfo } from "node:os";
import { debuglog, isDeepStrictEqual } from "node:util";
import { dirname, join, resolve as resolvePath } from "node:path";

export const SLOTS = ["1", "2", "3"];
const STATE_FILE = "state.json";

export class AccountError extends Error {}

/** The store root. `XDG_STATE_HOME` replaces `~/.local/state` when it is set. */
export const accountsRoot = (env = process.env, home = homedir()) =>
	join(env.XDG_STATE_HOME || join(home, ".local", "state"), "claude-accounts");
export const slotDir = (root, slot) => join(root, slot);
/** The live Claude config folder. */
export const liveDir = (env = process.env, home = homedir()) => env.CLAUDE_CONFIG_DIR || join(home, ".claude");
/** Claude Code keeps `.claude.json` in the home folder, or in `CLAUDE_CONFIG_DIR` when that is set. */
export const liveClaudeJson = (env = process.env, home = homedir()) =>
	env.CLAUDE_CONFIG_DIR ? join(env.CLAUDE_CONFIG_DIR, ".claude.json") : join(home, ".claude.json");
export const isSlot = value => SLOTS.includes(value);
/** Entries of ~/.claude that a slot folder owns and does not share: the login and its backups. */
export const isSlotOwnEntry = entry => entry === ".credentials.json" || entry.startsWith(".credentials.json.") || entry === ".claude.json" || entry === ".last-update-result.json" || entry === "backups";

function record(value) {
	return value !== null && typeof value === "object" && !Array.isArray(value) ? value : undefined;
}
function readJson(path) {
	try { return existsSync(path) ? JSON.parse(readFileSync(path, "utf8")) : undefined; } catch { return undefined; }
}
/** A file that exists but does not parse stops a write: the swap must not replace a file that it cannot read. */
function readJsonStrict(path, label) {
	if (!existsSync(path)) return undefined;
	try { return JSON.parse(readFileSync(path, "utf8")); } catch { throw new AccountError(`A login file does not parse; nothing was changed. Check ${label ?? (path.endsWith(".claude.json") ? ".claude.json" : ".credentials.json")}.`); }
}
const readSlotStrict = slot => path => readJsonStrict(path, `slot ${slot} ${path.endsWith(".claude.json") ? ".claude.json" : ".credentials.json"}`);
/** A temp file in the same folder, then a rename: a reader never sees half a file. */
export function writeAtomic(path, value) {
	mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
	const temporary = `${path}.${process.pid}.${Date.now()}.tmp`;
	try {
		writeFileSync(temporary, `${JSON.stringify(value, null, 2)}\n`, { mode: 0o600 });
		chmodSync(temporary, 0o600);
		renameSync(temporary, path);
	} catch (error) {
		rmSync(temporary, { force: true });
		throw error;
	}
}

/**
 * Merge one key into a live file that a running Claude Code session can also write. The file is read again directly
 * before the rename, and the write starts again once when the file changed in between. A write of the session in the
 * short time between the last read and the rename is still lost.
 */
function mergeAtomic(path, key, value, expected) {
	const text = () => { try { return readFileSync(path, "utf8"); } catch { return undefined; } };
	for (let attempt = 0; ; attempt++) {
		const before = text();
		const current = record(readJsonStrict(path)) ?? {};
		if (key === "claudeAiOauth") unchanged(checkOauth(current), expected);
		const temporary = `${path}.${process.pid}.${Date.now()}.tmp`;
		try {
			mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
			writeFileSync(temporary, `${JSON.stringify({ ...current, [key]: value }, null, 2)}\n`, { mode: 0o600 });
			chmodSync(temporary, 0o600);
			if (text() !== before) {
				if (attempt) throw new AccountError("A Claude file is still changing. Close Claude Code.");
				rmSync(temporary, { force: true });
				continue;
			}
			renameSync(temporary, path);
			return;
		} catch (error) {
			rmSync(temporary, { force: true });
			throw error;
		}
	}
}

/** `{ active, switchedAt }`, or undefined when there is no store. */
export function readState(root) {
	const state = record(readJson(join(root, STATE_FILE)));
	if (!state || !isSlot(state.active)) return undefined;
	return { active: state.active, switchedAt: typeof state.switchedAt === "number" ? state.switchedAt : 0 };
}
/** The store exists when its state file names an active slot. Without it every meter behaves as with one login. */
export const storeExists = root => readState(root) !== undefined;

// A redirected HOME does not isolate the macOS Keychain. Never use the system login for a different home.
function keychainService(dir, home) {
	if (process.platform !== "darwin" || realPath(home) !== realPath(userInfo().homedir)) return undefined;
	// Claude hashes the spelling of CLAUDE_CONFIG_DIR, including a trailing slash. No suffix when unset.
	const id = dir && createHash("sha256").update(dir.normalize("NFC")).digest("hex").slice(0, 8);
	return "Claude Code-credentials" + (id ? `-${id}` : "");
}

function keychainAccount(env) {
	const user = env.USER;
	if (!user || !/^[a-zA-Z0-9_.-]+$/.test(user)) throw new AccountError("Check the macOS USER name before accessing the Keychain.");
	return user;
}

function security(action, args, input) {
	// Node's child_process debug output includes spawnSync's stdin.
	if (debuglog("child_process").enabled) throw new AccountError("Disable NODE_DEBUG child_process before accessing the Keychain.");
	// Neither the system tool's output nor JSON syntax errors are safe to put into a message.
	const result = spawnSync("/usr/bin/security", args, { input, encoding: "utf8", env: {}, timeout: 10_000 });
	if (!result.error && result.status === 0) return result.stdout;
	if (!result.error && result.status === 44 && action !== "write") return undefined;
	const cause = result.error?.code === "ETIMEDOUT" ? "access timed out"
		: result.status === 36 ? "the Keychain is locked or interaction is not allowed"
		: result.status === 51 || result.status === 128 ? "access was denied or cancelled"
		: result.status === null ? "the security tool did not finish" : `security exited with code ${result.status}`;
	throw new AccountError(`Keychain ${action} failed: ${cause}.`);
}

function readKeychain(service, user) {
	const text = security("read", ["find-generic-password", "-a", user, "-s", service, "-w"]);
	if (text === undefined) return undefined;
	try {
		const value = record(JSON.parse(text));
		if (value) return value;
	} catch { /* Do not disclose the parser's excerpt. */ }
	throw new AccountError("Keychain read failed: the Claude item is not a JSON object.");
}

class SizeError extends AccountError {}

function keychainCommand(service, user, value) {
	// security -w returns hex instead of JSON for non-ASCII data. Escape each UTF-16 unit.
	const json = JSON.stringify(value).replace(/[^ -~]/g, char => "\\u" + char.charCodeAt(0).toString(16).padStart(4, "0"));
	// The interactive parser strips one layer of quotes and backslashes. Quote the ASCII JSON once more.
	const line = `add-generic-password -U -a "${user}" -s "${service}" -w ${JSON.stringify(json)}\n`;
	if (line.length > 4095) throw new SizeError(`Keychain item ${service} needs ${line.length} bytes on stdin. The limit is 4095 bytes. Check for large mcpOAuth entries.`);
	return () => {
		security("write", ["-i"], line);
		const saved = readKeychain(service, user);
		if (!saved || !isDeepStrictEqual(saved.claudeAiOauth, value.claudeAiOauth))
			throw new AccountError(`Keychain verification failed for ${service}. No further login was written.`);
	};
}

function checkOauth(value) {
	if (value && Object.hasOwn(value, "claudeAiOauth") && !record(value.claudeAiOauth))
		throw new AccountError("Invalid Claude login: claudeAiOauth must be an object.");
	return value?.claudeAiOauth;
}

function unchanged(actual, expected) {
	if (!isDeepStrictEqual(actual, expected)) throw new AccountError("The Claude login changed during this command. Close Claude Code and check the accounts.");
}

/** Plan every backup and replacement against the same snapshot. Recheck the destination at the write boundary. */
function credentials(path, dir, home, env, read) {
	const service = keychainService(dir, home), user = service && keychainAccount(env);
	const load = () => {
		const item = service && readKeychain(service, user);
		const file = item ? undefined : read(path);
		const value = item ?? record(file) ?? {};
		return { key: file === undefined ? service : undefined, value, oauth: checkOauth(value) };
	};
	const initial = load();
	let planned = initial;
	const fresh = expected => {
		const actual = load();
		unchanged(actual.key, expected.key);
		unchanged(actual.oauth, expected.oauth);
		return actual.value;
	};
	return {
		oauth: planned.oauth,
		check: () => fresh(initial),
		prepare(oauth, backup) {
			const before = planned, { key, value } = before;
			const next = { ...value, claudeAiOauth: oauth };
			planned = { key, value: next, oauth };
			const keep = backup && before.oauth && before.oauth.refreshToken !== oauth.refreshToken;
			const previous = keep && key && keychainCommand(`${key}.prev`, user, value);
			const replace = key && keychainCommand(key, user, next);
			return commit => {
				let current = fresh(before);
				if (keep) {
					if (!key) writeAtomic(`${path}.prev`, current);
					else if (isDeepStrictEqual(current, value)) previous();
					else keychainCommand(`${key}.prev`, user, current)();
					current = fresh(before);
				}
				const write = !key ? () => mergeAtomic(path, "claudeAiOauth", oauth, before.oauth)
					: isDeepStrictEqual(current, value) ? replace : keychainCommand(key, user, { ...current, claudeAiOauth: oauth });
				if (commit) commit(write);
				else write();
			};
		},
	};
}

export function readClaudeOauth(env = process.env, home = homedir()) {
	return credentials(join(liveDir(env, home), ".credentials.json"), env.CLAUDE_CONFIG_DIR, home, env, readJson).oauth;
}

export function readLogin(credentialsPath, claudeJsonPath, read = readJson, dir = dirname(credentialsPath) === dirname(claudeJsonPath) ? dirname(credentialsPath) : "", home = homedir(), env = process.env) {
	const source = credentials(credentialsPath, dir, home, env, read);
	const account = record(record(read(claudeJsonPath))?.oauthAccount);
	return { ...source, account, claudeJsonPath };
}
export const slotLogin = (root, slot, read = readJson, home = homedir(), env = process.env) =>
	readLogin(join(slotDir(root, slot), ".credentials.json"), join(slotDir(root, slot), ".claude.json"), read, slotDir(root, slot), home, env);
export const liveLogin = (env = process.env, home = homedir(), read = readJson) =>
	readLogin(join(liveDir(env, home), ".credentials.json"), liveClaudeJson(env, home), read, env.CLAUDE_CONFIG_DIR || "", home, env);
const present = value => typeof value === "string" && value.trim() !== "";
const hasLogin = login => present(login.oauth?.accessToken) || present(login.oauth?.refreshToken);
const completeLogin = login => present(login.oauth?.refreshToken) && present(login.account?.accountUuid);

/** Two logins are one account when the account ids match, or, with no id on one side, the refresh tokens match. */
export function sameAccount(a, b) {
	const ua = a.account?.accountUuid, ub = b.account?.accountUuid;
	if (typeof ua === "string" && typeof ub === "string") return ua === ub;
	const ra = a.oauth?.refreshToken, rb = b.oauth?.refreshToken;
	return typeof ra === "string" && ra === rb;
}
/** A short hash of an account id. The shared reading of a slot keeps it, so a reading of another account is not used. */
export const accountKey = uuid => typeof uuid === "string" && uuid ? createHash("sha256").update(uuid).digest("hex").slice(0, 12) : undefined;
export const sameToken = (a, b) => (present(a?.refreshToken) && a.refreshToken === b?.refreshToken) || (present(a?.accessToken) && a.accessToken === b?.accessToken);
/** Resolve each item once. A refused read must stop the action before any write. */
function snapshot(root, env, home, read) {
	const current = liveLogin(env, home, read);
	const saved = Object.fromEntries(SLOTS.map(s => [s, slotLogin(root, s, read === readJsonStrict ? readSlotStrict(s) : read, home, env)]));
	const find = (login, except) => SLOTS.find(s => s !== except && hasLogin(saved[s]) && sameAccount(login, saved[s]));
	return { current, saved, find, live: hasLogin(current) ? find(current) : undefined };
}

/** The slot that holds the account of the live login, or undefined. */
export function slotOfLive(root, env = process.env, home = homedir(), read = readJson) {
	return snapshot(root, env, home, read).live;
}

/**
 * Where each slot's login lives now, for the meters. The live slot reads the live config folder; another slot reads
 * its slot folder. `renewable` is false for the live slot and for the slot the state names active: renewing a saved
 * copy of the live account would rotate its refresh token and end the live login.
 */
export function slotSources(root, env = process.env, home = homedir(), read = readJson) {
	checkPending(root);
	const state = readState(root);
	if (!state) return undefined;
	// Rendering a footer needs only account IDs. Never read a credential to discover a slot.
	const id = path => record(read(path))?.oauthAccount?.accountUuid;
	const current = id(liveClaudeJson(env, home));
	const saved = Object.fromEntries(SLOTS.map(s => [s, id(join(slotDir(root, s), ".claude.json"))]));
	const live = present(current) ? SLOTS.find(s => saved[s] === current) : undefined;
	return SLOTS.map(slot => ({
		slot, active: slot === live, configDir: slot === live ? liveDir(env, home) : slotDir(root, slot),
		renewable: slot !== live && slot !== state.active, accountKey: accountKey(saved[slot]),
	}));
}

function requireSlot(slot) {
	if (!isSlot(slot)) throw new AccountError(`Unknown slot "${String(slot ?? "")}". Use one of: ${SLOTS.join(", ")}.`);
}
const realPath = path => { try { return realpathSync(path); } catch { return resolvePath(path); } };
/** The slot whose folder `dir` resolves to, or undefined. */
export function slotOfDir(dir, root) {
	const target = realPath(dir);
	return SLOTS.find(s => realPath(slotDir(root, s)) === target);
}
/**
 * `adopt` and `use` refuse when the live config folder is a slot folder: in a session of the non-active slot command
 * (claude1, claude2 or claude3), where `CLAUDE_CONFIG_DIR` is a slot folder, or when `~/.claude` is a link to a slot folder.
 * Then the live files are the files of that slot: `use` would write the login of another account into it, and the
 * login of that slot would be lost.
 */
function refuseInsideSlot(root, env, home) {
	const service = keychainService(env.CLAUDE_CONFIG_DIR, home);
	if (service) {
		const items = [service, ...SLOTS.map(s => keychainService(slotDir(root, s), home))];
		if (new Set(items).size !== items.length) throw new AccountError("The live folder and slots need separate Keychain items. Check CLAUDE_CONFIG_DIR.");
	}
	const slot = slotOfDir(liveDir(env, home), root);
	if (slot) throw new AccountError(`The live config folder (CLAUDE_CONFIG_DIR, or ~/.claude) is the folder of slot ${slot}, as in a session of claude${slot}. Nothing was changed. Run this command in a shell outside that session, with ~/.claude as a real folder.`);
}
function ensureSlotDir(root, slot) {
	mkdirSync(root, { recursive: true, mode: 0o700 });
	chmodSync(root, 0o700);
	mkdirSync(slotDir(root, slot), { recursive: true, mode: 0o700 });
	chmodSync(slotDir(root, slot), 0o700);
}
// The kernel releases the directory lock when the parent closes its descriptor, even after SIGKILL.
// Reserve the home for one writer, including browser sign-in. Lock the store only for the short
// write, status and launcher sections. A launcher can then start while the browser is open.
function withLock(dir, action, wait = false) {
	const fd = openSync(dir, "r");
	try {
		const waitSeconds = wait ? 5 : 0;
		const options = startMs => ({ stdio: ["ignore", "ignore", "ignore", fd], env: {}, timeout: startMs + waitSeconds * 1000 });
		let helper = "/usr/bin/flock";
		// No failed start: on macOS, its short-lived child can still hold the lock.
		let lock = existsSync(helper) && spawnSync(helper, ["-E", "42", ...(wait ? ["-w", String(waitSeconds)] : ["-n"]), "3"], options(3000));
		if (!lock) {
			helper = "/usr/bin/python3";
			// The first Python start on macOS can take several seconds before the lock wait begins.
			lock = spawnSync(helper, ["-IS", "-c", `import fcntl, time
deadline = time.monotonic() + ${waitSeconds}
while True:
    try:
        fcntl.flock(3, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if time.monotonic() >= deadline: raise SystemExit(42)
        time.sleep(0.05)`], options(15_000));
		}
		if (lock.error?.code === "ETIMEDOUT" || lock.signal === "SIGTERM")
			throw new AccountError(`The Claude account lock helper ${helper} did not answer in time.`);
		if (lock.status === 42) throw new AccountError("Another Claude account command is running. Wait for it to finish.");
		if (lock.error || lock.status !== 0) throw new AccountError(`Cannot lock the Claude accounts with ${helper}. Check the helper and file system.`);
		return action();
	} finally { closeSync(fd); }
}

export function withAccountLock(home, action, env = process.env) {
	const root = accountsRoot(env, home);
	return withLock(existsSync(root) ? root : home, action, true);
}

export function checkHome(env, home) {
	if (process.platform !== "darwin") return;
	if (!keychainService("", home) || (env.HOME && realPath(env.HOME) !== realPath(home)))
		throw new AccountError("Use the normal macOS home. A different HOME does not isolate the Keychain.");
	keychainAccount(env);
}

// The private recovery note holds the intended identity and fingerprints, never a login.
// It spans both the live and saved pairs for a sign-in to the live slot.
// A fingerprint is the SHA-256 hex of the JSON text. It names a login by its random tokens; it is no password hash.
// A note of an earlier release holds the same values.
const pendingPath = root => join(root, "pending.json");
const fingerprint = value => hash("sha256", JSON.stringify(value ?? null));
const origin = (env, home) => fingerprint([realPath(home), env.CLAUDE_CONFIG_DIR || "", process.platform === "darwin" && env.USER]);

export function checkPending(root, command, slot, env, home) {
	const note = readJsonStrict(pendingPath(root));
	if (note === undefined) return;
	if (!isSlot(note?.slot) || !["use", "login", "adopt"].includes(note.command) || !present(note.account?.accountUuid))
		throw new AccountError("Invalid Claude recovery note. Check pending.json.");
	if (command !== note.command || slot !== note.slot || origin(env, home) !== note.origin)
		throw new AccountError(`A Claude account change stopped. Use the original environment and finish with: claude-account ${note.command} ${note.slot}`);
	return note;
}

function guard({ current, saved, live }, command, slot) {
	const token = SLOTS.find(s => hasLogin(saved[s]) && sameToken(current.oauth, saved[s].oauth));
	if (!token || token === live) return false;
	if (command === "use" && slot === token) return true;
	throw new AccountError(`The live credentials and .claude.json disagree. Finish with: claude-account use ${token}.`);
}

/** Prepare the entire action before changing either login, including both generations of a live sign-in. */
function change(context, view, signedIn, recovery) {
	const { root, command, slot, env, home, now } = context;
	const { current, saved, live, find } = view;
	const adopting = command === "adopt", switching = command === "use";
	const target = saved[slot];
	const finish = !recovery && guard(view, command, slot);
	const toLive = recovery ? recovery.toLive : switching || (!adopting && live === slot);
	const destination = toLive ? current : target;
	const next = recovery ? { oauth: destination.oauth, account: recovery.account }
		: adopting ? current : switching ? target : signedIn;
	if (!completeLogin(next)) {
		const source = switching ? `Slot ${slot}` : "The Claude login";
		throw new AccountError(`${source} needs a refresh token and an account ID. Check: claude-account status`);
	}
	if (adopting && hasLogin(target) && present(target.account?.accountUuid) && !sameAccount(target, next))
		throw new AccountError(`Slot ${slot} holds the login of another account. Nothing was changed.`);
	if (!switching) {
		const other = find(next, slot);
		if (other) throw new AccountError(`Slot ${other} already holds this account. Choose another account.`);
	}
	if (switching && !recovery && !finish && hasLogin(current) && !live)
		throw new AccountError("The live login is saved in no slot. A switch would lose it. Save it first: claude-account adopt <slot>.");

	const outgoing = !recovery && !finish && toLive && live && completeLogin(current) && saved[live];
	const save = outgoing && outgoing.prepare(current.oauth, true);
	const replace = !recovery && (!switching || live !== slot) && destination.prepare(next.oauth, !toLive);
	const mirror = command === "login" && toLive && target.prepare(next.oauth, true);
	const note = recovery ?? { command, slot, origin: origin(env, home), toLive, account: next.account,
		previous: destination.account?.accountUuid ?? null, before: fingerprint(destination.oauth), after: fingerprint(next.oauth) };
	const account = (login, data) => mergeAtomic(login.claudeJsonPath, "oauthAccount", data);

	const checkDestination = () => {
		destination.check();
		unchanged(readJsonStrict(destination.claudeJsonPath)?.oauthAccount?.accountUuid, destination.account?.accountUuid);
	};
	const apply = () => {
		if (recovery) checkDestination();
		if (save) {
			ensureSlotDir(root, live);
			current.check();
			save();
			current.check();
			account(outgoing, current.account);
		}
		if (replace) {
			if (!toLive) ensureSlotDir(root, slot);
			if (adopting) current.check();
			if (switching) target.check();
			replace(write => {
				const path = pendingPath(root), prior = readJsonStrict(path);
				writeAtomic(path, note);
				try { write(); }
				catch (error) {
					// Retire only this attempt's note, and only if the old pair is intact.
					try {
						checkDestination();
						if (prior) writeAtomic(path, prior);
						else rmSync(path);
					} catch { /* An uncertain write still needs recovery. */ }
					throw error;
				}
			});
			if (adopting) current.check();
			// A later renewal may change both tokens. Record the successful write before changing the ID.
			writeAtomic(pendingPath(root), { ...note, written: true });
		}
		if (replace || recovery) account(destination, next.account);
		if (mirror) {
			ensureSlotDir(root, slot);
			mirror();
			account(target, next.account);
		}
		if (command !== "login") writeAtomic(join(root, STATE_FILE), { active: slot, switchedAt: now });
		rmSync(pendingPath(root), { force: true });
	};
	try {
		mkdirSync(root, { recursive: true, mode: 0o700 });
		withLock(root, apply, true);
	} catch (error) {
		if (error instanceof SizeError) throw Object.assign(error, { partial: true });
		const cause = error instanceof AccountError ? error.message : "Could not finish writing the Claude account.";
		throw Object.assign(new AccountError(`${cause} Check the account store before continuing with: claude-account ${command} ${slot}`), { partial: true });
	}
	if (switching) return { slot, previous: finish || recovery ? undefined : live, changed: live !== slot };
	return adopting ? { slot } : { slot, status: 0 };
}

function execute(command, slot, { env = process.env, home = homedir(), now = Date.now(), claude = "claude", run = spawnSync } = {}) {
	requireSlot(slot);
	checkHome(env, home);
	const root = accountsRoot(env, home);
	refuseInsideSlot(root, env, home);
	return withLock(home, () => {
		const context = { root, command, slot, env, home, now };
		const note = checkPending(root, command, slot, env, home);
		const view = snapshot(root, env, home, readJsonStrict);
		if (note) {
			const item = note.toLive ? view.current : view.saved[slot];
			const id = item.account?.accountUuid ?? null;
			if (id !== note.previous && id !== note.account.accountUuid)
				throw new AccountError("The account ID changed after the interruption. Check: claude-account status");
			const key = fingerprint(item.oauth);
			if (key !== note.before && SLOTS.some(s => s !== slot && sameToken(item.oauth, view.saved[s].oauth)))
				throw new AccountError("The interrupted login now matches another slot. Check the accounts before recovery.");
			// Under the previous ID, a renewal and a new sign-in to the previous account look alike.
			if (key === note.after || (note.written && id === note.account.accountUuid && key !== note.before)) {
				if (command !== "adopt") return change(context, view, undefined, note);
				// Adoption never writes the live item. Save its latest renewal on a retry.
				unchanged(view.current.account?.accountUuid, note.account.accountUuid);
				return change(context, view);
			}
			if (key !== note.before || note.written || id !== note.previous)
				throw new AccountError("The login owner is uncertain after the interrupted write. Check: claude-account status");
			// The old pair is intact. A cancelled browser retry must not strand the note.
			rmSync(pendingPath(root));
		}
		if (command !== "login") return change(context, view);
		guard(view, command, slot);
		return signIn(context, claude, run);
	});
}

export const adopt = (slot, options) => execute("adopt", slot, options);
export const use = (slot, options) => execute("use", slot, options);
export const login = (slot, options) => execute("login", slot, options);

function signIn(context, claude, run) {
	const { root, slot, env, home } = context;
	// A directory removal cannot clear a stale Keychain entry. Never sign in over an existing one.
	const staging = keychainService("", home) ? `.login-${slot}-${randomUUID()}` : `.login-${slot}`;
	const dir = join(root, staging), service = keychainService(dir, home);
	if (service) {
		const dirs = [env.CLAUDE_CONFIG_DIR, ...SLOTS.map(s => slotDir(root, s))];
		if (dirs.some(d => keychainService(d, home) === service) || readKeychain(service, keychainAccount(env)))
			throw new AccountError("The temporary Keychain item already exists. Retry sign-in.");
	}
	rmSync(dir, { recursive: true, force: true });
	try {
		ensureSlotDir(root, staging);
		const result = run(claude, ["auth", "login"], { stdio: "inherit", env: { ...env, CLAUDE_CONFIG_DIR: dir } });
		if (result.error) throw new AccountError(`Could not start ${claude}. Check that it is on PATH.`);
		if (result.status !== 0) return { slot, status: result.status ?? 1 };
		const signedIn = slotLogin(root, staging, readJsonStrict, home, env);
		return change(context, snapshot(root, env, home, readJsonStrict), signedIn);
	} finally {
		try { rmSync(dir, { recursive: true, force: true }); }
		catch { console.error(`Warning: Could not remove the temporary sign-in folder ${staging}.`); }
		if (service) {
			try { security("cleanup", ["delete-generic-password", "-a", keychainAccount(env), "-s", service]); }
			catch { console.error(`Warning: Could not remove the temporary Keychain item ${service}.`); }
		}
	}
}

/** Entry names that are real (not symlinks) in the slot folder and also exist in `~/.claude`, so they are not shared. */
function unsharedEntries(root, slot, home) {
	const main = join(home, ".claude"), dir = slotDir(root, slot);
	if (realPath(main) === realPath(dir)) return [];
	let entries;
	try { entries = readdirSync(main); } catch { return []; }
	const found = [];
	for (const entry of entries) {
		if (isSlotOwnEntry(entry)) continue;
		try {
			if (!lstatSync(join(dir, entry)).isSymbolicLink()) found.push(entry);
		} catch { /* Absent in slot: shared on next mirror. */ }
	}
	return found.sort();
}

/** The slots without a token: the active mark, the plan, the token expiry, and unshared entry names. The email only with `email: true`. */
export function status(options = {}) {
	return withAccountLock(options.home ?? homedir(), () => accountStatus(options), options.env);
}

function accountStatus({ env = process.env, home = homedir(), now = Date.now(), email = false }) {
	const root = accountsRoot(env, home);
	const recovery = existsSync(pendingPath(root))
		? "Interrupted Claude change. Only saved slots are shown. Retry the original command before signing in. If it refuses, follow Recovery in docs/claude-accounts.md before moving pending.json. After a refused retry of use or any login, sign in again in the affected folder. Confirm the account there with claude auth status."
		: undefined;
	const state = readState(root), { live: detected, current, saved } = snapshot(root, env, home, readJson);
	const live = recovery ? undefined : detected;
	const liveSaved = !hasLogin(current) || live !== undefined;
	const slots = SLOTS.map(slot => {
		const login = slot === live ? current : saved[slot];
		const expiresAt = typeof login.oauth?.expiresAt === "number" ? login.oauth.expiresAt : undefined;
		return {
			slot, active: slot === live, login: hasLogin(login),
			plan: typeof login.oauth?.subscriptionType === "string" ? login.oauth.subscriptionType : undefined,
			token: expiresAt === undefined ? "none" : expiresAt > now ? "valid" : "expired", expiresAt,
			unshared: slot === live && realPath(liveDir(env, home)) !== realPath(slotDir(root, slot)) ? [] : unsharedEntries(root, slot, home),
			...(email && typeof login.account?.emailAddress === "string" ? { email: login.account.emailAddress } : {}),
		};
	});
	return { store: state !== undefined, stateActive: state?.active, liveSaved, slots, recovery };
}

/** One renewal try per slot in each period, the same for every client (the Pi meter and the status line). */
export const RENEW_PERIOD_MS = 60 * 60_000;
/**
 * Claim the one renewal try of a slot that is not live in the current period of `RENEW_PERIOD_MS`, for every client.
 * The claim is the exclusive create of `<cacheDir>/renew-<slot>-<period>.json`: when two clients start together, one
 * create fails. A claim file of an earlier period is removed. Not verified: that `claude auth status` renews an
 * expired token.
 */
export function claimRenew(cacheDir, slot, now) {
	const period = Math.floor(now / RENEW_PERIOD_MS), name = `renew-${slot}-${period}.json`;
	try {
		mkdirSync(cacheDir, { recursive: true, mode: 0o700 });
		const fd = openSync(join(cacheDir, name), "wx", 0o600);
		try { writeSync(fd, JSON.stringify({ attemptAt: now })); } finally { closeSync(fd); }
	} catch { return false; }
	try {
		for (const file of readdirSync(cacheDir)) if (file !== name && file.startsWith(`renew-${slot}-`) && file.endsWith(".json")) rmSync(join(cacheDir, file), { force: true });
	} catch { /* An old claim file is harmless. */ }
	return true;
}
/** Run `claude auth status` in the slot folder. SIGTERM after `timeoutMs`, SIGKILL `killMs` later; it always resolves. */
export function renewSlot(configDir, { env = process.env, home = env.HOME ?? homedir(), claude = "claude", timeoutMs = 20_000, killMs = 2_000 } = {}) {
	return new Promise(resolve => {
		try { checkHome(env, home); checkPending(accountsRoot(env, home)); }
		catch { resolve(false); return; }
		let child;
		try { child = spawn(claude, ["auth", "status"], { stdio: "ignore", env: { ...env, CLAUDE_CONFIG_DIR: configDir } }); }
		catch { resolve(false); return; }
		let done = false, kill;
		const end = ok => { if (done) return; done = true; clearTimeout(term); clearTimeout(kill); resolve(ok); };
		const term = setTimeout(() => {
			try { child.kill("SIGTERM"); } catch { /* It has ended. */ }
			kill = setTimeout(() => { try { child.kill("SIGKILL"); } catch { /* It has ended. */ } end(false); }, killMs);
		}, timeoutMs);
		child.on("error", () => end(false));
		child.on("exit", code => end(code === 0));
	});
}
