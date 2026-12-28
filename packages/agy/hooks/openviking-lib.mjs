// Shared parts of the OpenViking hook adapters for Antigravity CLI (agy).
//
// The adapters give agy the memory behavior of the OpenViking Claude Code plugin:
// capture (Stop), session recall (SessionStart) and prompt recall (PreInvocation).
// They import the shared modules of the installed plugin by absolute path and call
// them with agy data. This file has no OpenViking import at the top, so the agy
// transcript conversion stays testable without the plugin.
import { createHash } from "node:crypto";
import { mkdir, readFile, readdir, rename, rm, stat, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { isAbsolute, join, relative, resolve } from "node:path";
import { pathToFileURL } from "node:url";

export const CLIENT_ID = "antigravity-cli";
export const SESSION_PREFIX = "agy-";
// Hooks are synchronous for agy. A recall or profile fetch that runs longer than
// this answers with no injection, inside the hook timeout that the kit installer sets (20 s).
export const FETCH_DEADLINE_MS = 15000;

export const isDryRun = () => process.env.AGY_OV_DRY_RUN === "1";

export function dryReport(event, data) {
	process.stderr.write(`${JSON.stringify({ dryRun: true, event, ...data }, null, 2)}\n`);
}

export async function readStdin() {
	const chunks = [];
	for await (const chunk of process.stdin) chunks.push(chunk);
	return Buffer.concat(chunks).toString();
}

/** The hook input as an object. Bad JSON or a non-object throws. The error text quotes no input. */
export function parseInput(raw) {
	let value;
	try {
		value = JSON.parse(raw);
	} catch {
		// The message of JSON.parse holds the start of the input; the hook writes the message to stderr.
		throw new Error("hook input is not valid JSON");
	}
	if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("hook input is not an object");
	return value;
}

export function emit(value) {
	process.stdout.write(`${JSON.stringify(value)}\n`);
}

/** The agy injection envelope. The nested systemMessage form was tested in a live agy session. */
export function injection(text) {
	return text ? { injectSteps: [{ systemMessage: { systemMessage: text } }] } : {};
}

export function safeId(value) {
	return String(value || "").replace(/[^A-Za-z0-9._-]/g, "-");
}

export function workspaceCwd(input) {
	const paths = Array.isArray(input.workspacePaths) ? input.workspacePaths : [];
	return String(input.cwd || paths.find((p) => typeof p === "string" && p.trim()) || process.cwd());
}

export function hashText(text) {
	return createHash("sha256").update(String(text)).digest("hex");
}

// ---------------------------------------------------------------------------
// The installed OpenViking plugin
// ---------------------------------------------------------------------------

const CLAUDE_PLUGINS_DIR = join(".claude", "plugins");
const PLUGIN_CACHE_DIR = join(CLAUDE_PLUGINS_DIR, "cache", "openviking", "openviking-memory");
const OV_MARKETPLACE = "openviking";
const OV_PLUGIN_NAME = "openviking-memory";
const OV_PLUGIN_ID = `${OV_PLUGIN_NAME}@${OV_MARKETPLACE}`;

export const PLUGIN_MODULE_DIRS = ["lib", join("scripts", "shared")];
export const REQUIRED_PLUGIN_MODULES = [
	"agent-hook-runtime.mjs",
	"session-model.mjs",
	"capture-utils.mjs",
	"input-filters.mjs",
];
const PROXY = join("servers", "mcp-proxy.mjs");

// The number at the start of each part; a part without one counts as 0.
const versionParts = (name) => name.split(/[.-]/).map((part) => Number(/^[0-9]+/.exec(part)?.[0] ?? 0));

/** The version order of the plugin folders, the same as compare_versions in scripts/kit_agy.py: compare the parts
 * as numbers, pad the shorter list with zeros, and order equal versions by their name text. */
export function compareVersions(a, b) {
	const pa = versionParts(a);
	const pb = versionParts(b);
	for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
		const d = (pa[i] || 0) - (pb[i] || 0);
		if (d) return d;
	}
	return a < b ? -1 : a > b ? 1 : 0;
}

async function isRegularFile(path) {
	try {
		return (await stat(path)).isFile();
	} catch {
		return false;
	}
}

async function isDirectory(path) {
	try {
		return (await stat(path)).isDirectory();
	} catch {
		return false;
	}
}

async function readJsonFile(path) {
	try {
		return JSON.parse(await readFile(path, "utf8"));
	} catch {
		return null;
	}
}

function isPathSource(value) {
	if (typeof value !== "string") return false;
	const trimmed = value.trim();
	return trimmed !== "" && !/^[A-Za-z][A-Za-z0-9+.-]*:/.test(trimmed);
}

function isInsideDir(candidate, base) {
	const rel = relative(resolve(base), resolve(candidate));
	return rel === "" || (!rel.startsWith("..") && !isAbsolute(rel));
}

/** The module folder (lib/ for 1.x or scripts/shared/ for 0.x) when all required hook modules exist, else null. */
export async function pluginModuleDir(root) {
	if (typeof root !== "string" || !root.trim()) return null;
	for (const rel of PLUGIN_MODULE_DIRS) {
		const dir = join(root, rel);
		const checks = await Promise.all(REQUIRED_PLUGIN_MODULES.map((name) => isRegularFile(join(dir, name))));
		if (checks.every(Boolean)) return dir;
	}
	return null;
}

/** The rule of plugin_missing_parts in scripts/kit_agy.py: the MCP proxy and one complete module folder. */
async function pluginComplete(root) {
	return (await isRegularFile(join(root, PROXY))) && (await pluginModuleDir(root)) !== null;
}

async function missingPartsNote(root) {
	if (await pluginModuleDir(root)) return `missing ${PROXY}`;
	const existing = [];
	for (const rel of PLUGIN_MODULE_DIRS) {
		const dir = join(root, rel);
		if (await isDirectory(dir)) {
			const missing = [];
			for (const name of REQUIRED_PLUGIN_MODULES) {
				if (!(await isRegularFile(join(dir, name)))) missing.push(name);
			}
			existing.push({ rel, missing });
		}
	}
	if (existing.length === 1 && existing[0].missing.length) {
		return `missing ${existing[0].missing.join(", ")} in ${existing[0].rel}/`;
	}
	return "missing required modules in lib/ or scripts/shared/";
}

async function marketplacePluginRoots(home) {
	const pluginsDir = join(home, CLAUDE_PLUGINS_DIR);
	const [known, installed] = await Promise.all([
		readJsonFile(join(pluginsDir, "known_marketplaces.json")),
		readJsonFile(join(pluginsDir, "installed_plugins.json")),
	]);
	const rawInstalled = installed && typeof installed === "object" && installed.plugins && typeof installed.plugins === "object"
		? installed.plugins[OV_PLUGIN_ID]
		: null;
	const installedEntries = (Array.isArray(rawInstalled) ? rawInstalled : [])
		.filter((entry) => entry && typeof entry === "object")
		.sort((a, b) => compareVersions(String(b.version || ""), String(a.version || "")));

	const roots = [];
	const market = known && typeof known === "object" ? known[OV_MARKETPLACE] : null;
	if (market && typeof market === "object" && market.source && typeof market.source === "object"
		&& market.source.source === "directory") {
		const rawDir = (typeof market.source.path === "string" && market.source.path.trim())
			|| (typeof market.installLocation === "string" && market.installLocation.trim())
			|| "";
		if (rawDir && isAbsolute(rawDir)) {
			const marketDir = resolve(rawDir);
			const manifest = await readJsonFile(join(marketDir, ".claude-plugin", "marketplace.json"));
			const manifestPlugins = manifest && typeof manifest === "object" && Array.isArray(manifest.plugins)
				? manifest.plugins
				: [];
			const before = roots.length;
			for (const entry of manifestPlugins) {
				if (!entry || typeof entry !== "object" || entry.name !== OV_PLUGIN_NAME) continue;
				if (isPathSource(entry.source)) {
					roots.push(resolve(marketDir, entry.source.trim()));
				} else if (entry.source && typeof entry.source === "object"
					&& entry.source.source === "directory" && isPathSource(entry.source.path)) {
					roots.push(resolve(marketDir, entry.source.path.trim()));
				}
			}
			if (roots.length === before) {
				for (const entry of installedEntries) {
					const relSource = entry.entryDeclarations?.relativeSource;
					if (isPathSource(relSource)) roots.push(resolve(marketDir, relSource.trim()));
				}
			}
		}
	}

	const cacheBase = join(home, PLUGIN_CACHE_DIR);
	for (const entry of installedEntries) {
		const rawPath = typeof entry.installPath === "string" ? entry.installPath.trim() : "";
		if (!rawPath || !isAbsolute(rawPath)) continue;
		const installPath = resolve(rawPath);
		if (!isInsideDir(installPath, cacheBase)) roots.push(installPath);
	}
	return roots;
}

async function cachePluginRoots(home) {
	const base = join(home, PLUGIN_CACHE_DIR);
	let entries;
	try {
		entries = await readdir(base);
	} catch {
		return [];
	}
	return entries.sort(compareVersions).reverse().map((name) => join(base, name));
}

/**
 * The first OpenViking plugin folder that holds the MCP proxy and all required hook modules (in lib/ or scripts/shared/),
 * the same folder that the installer chooses (resolve_plugin in scripts/kit_agy.py):
 * 1. AGY_OV_PLUGIN_ROOT when set (explicit override; fails if incomplete)
 * 2. the in-place directory source from Claude Code's openviking marketplace / installed plugins metadata
 * 3. cache versions under ~/.claude/plugins/cache/openviking/openviking-memory/ from newest to oldest
 */
export async function pluginRoot({ env = process.env, home = homedir() } = {}) {
	const override = typeof env.AGY_OV_PLUGIN_ROOT === "string" ? env.AGY_OV_PLUGIN_ROOT.trim() : "";
	if (override) {
		const root = resolve(override);
		if (await pluginComplete(root)) return root;
		throw new Error(`OpenViking plugin at AGY_OV_PLUGIN_ROOT (${root}): ${await missingPartsNote(root)}`);
	}
	const seen = new Set();
	const candidates = [];
	for (const candidate of [...await marketplacePluginRoots(home), ...await cachePluginRoots(home)]) {
		const normalized = resolve(candidate);
		if (!seen.has(normalized)) {
			seen.add(normalized);
			candidates.push(normalized);
		}
	}
	for (const candidate of candidates) {
		if (await pluginComplete(candidate)) return candidate;
	}
	const checked = candidates.length
		? `checked: ${candidates.join(", ")}`
		: `no marketplace source or cache in ${join(home, PLUGIN_CACHE_DIR)}`;
	throw new Error(`no complete OpenViking plugin found (${checked})`);
}

export async function loadPlugin(options) {
	const root = await pluginRoot(options);
	const dir = await pluginModuleDir(root);
	const load = (name) => import(pathToFileURL(join(dir, name)).href);
	const [runtime, sessionModel, captureUtils, inputFilters, pendingQueue] = await Promise.all([
		load("agent-hook-runtime.mjs"),
		load("session-model.mjs"),
		load("capture-utils.mjs"),
		load("input-filters.mjs"),
		// Optional: without it the commit sweep replays nothing.
		load("pending-queue.mjs").catch(() => ({})),
	]);
	// From the pending queue only the replay of the commit sweep.
	const { replayPending } = pendingQueue;
	return { root, moduleDir: dir, ...runtime, ...sessionModel, ...captureUtils, ...inputFilters, replayPending };
}

/**
 * The recall values of the kit for agy: no lookup for a task notice, the text of an <hc> message without its wrapper,
 * no resources and no session folders in the automatic recall, and a small profile at the start.
 */
export const RECALL_DEFAULTS = Object.freeze([
	["OPENVIKING_RECALL_QUERY_FILTERS", "recallQueryFilters", [
		String.raw`d|^\s*<(herdr-)?task-notification\b|`, String.raw`s|^\s*<hc\b[^>]*>||`, String.raw`s|</hc>\s*$||`,
	]],
	["OPENVIKING_RECALL_EXCLUDE_URIS", "recallExcludeUris", ["viking://resources", "viking://~/resources", "viking://~/sessions"]],
	["OPENVIKING_PROFILE_TOKEN_BUDGET", "profileTokenBudget", 2000],
]);
/** The profile budget of the plugin when nobody sets one (`lib/config-schema.mjs` of the plugin). */
const PLUGIN_PROFILE_BUDGET = 10000;

/**
 * The plugin configuration of a hook with the recall values of the kit. A variable that is set wins, also an empty one;
 * a value of the OpenViking configuration file wins too. The plugin does not say where a value comes from, so a list with
 * an entry and a budget other than the plugin default count as values of the user.
 */
export function loadHookConfig(plugin, cwd, env = process.env) {
	const cfg = { ...plugin.loadAgentHookConfig(CLIENT_ID, cwd) };
	for (const [variable, key, value] of RECALL_DEFAULTS) {
		const own = Array.isArray(value) ? cfg[key]?.length : cfg[key] !== undefined && cfg[key] !== PLUGIN_PROFILE_BUDGET;
		if (env[variable] === undefined && !own) cfg[key] = value;
	}
	return cfg;
}

/** The OpenViking session id of an agy conversation. */
export function ovSessionId(plugin, conversationId) {
	return plugin.deriveHarnessSessionId(SESSION_PREFIX, safeId(conversationId));
}

/** Resolve `promise`, or `fallback` after `ms`. A hook must answer in time. */
export function withDeadline(promise, ms, fallback) {
	let timer;
	return Promise.race([
		promise,
		new Promise((resolve) => { timer = setTimeout(() => resolve(fallback), ms); }),
	]).finally(() => clearTimeout(timer));
}

// ---------------------------------------------------------------------------
// The agy transcript
// ---------------------------------------------------------------------------

/** JSONL steps in step order. Lines that do not parse are skipped. */
export function parseTranscript(content) {
	const steps = [];
	for (const line of String(content || "").split("\n")) {
		if (!line.trim()) continue;
		try {
			const step = JSON.parse(line);
			if (step && typeof step === "object") steps.push(step);
		} catch { /* a partial last line */ }
	}
	return steps.sort((a, b) => (Number(a.step_index) || 0) - (Number(b.step_index) || 0));
}

/**
 * The user's own text of a USER_INPUT step. agy wraps the prompt in
 * <USER_REQUEST> and adds blocks of its own (time, setting changes).
 */
export function userText(content) {
	let text = String(content || "");
	// Greedy: a prompt can hold the text </USER_REQUEST>; the request ends at the last closing tag.
	const request = text.match(/<USER_REQUEST>\n?([\s\S]*)\n?<\/USER_REQUEST>/);
	if (request) text = request[1];
	return text
		.replace(/<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>[\s\S]*?<\/\1>/g, "")
		.trim();
}

function isHumanInput(step) {
	return step.type === "USER_INPUT" && (!step.source || step.source === "USER_EXPLICIT");
}

function hasToolCalls(step) {
	return Array.isArray(step.tool_calls) && step.tool_calls.length > 0;
}

/**
 * One turn for each prompt of the user, in order: the user text and the last
 * final assistant text (a PLANNER_RESPONSE with text and no tool call), or null.
 * Thinking, tool calls, tool output (GENERIC steps), system messages and
 * hook-injected inputs (source SYSTEM_SDK) are left out.
 *
 * `closed` is true when a later prompt of the user exists. Only the newest turn
 * can be open: agy can still add text to it.
 */
export function stepsToTurns(steps) {
	const turns = [];
	let turn = null;
	for (const step of steps) {
		if (isHumanInput(step)) {
			if (turn) turn.closed = true;
			turn = { userStep: Number(step.step_index), user: userText(step.content), assistant: null, closed: false };
			turns.push(turn);
			continue;
		}
		if (!turn || step.type !== "PLANNER_RESPONSE" || hasToolCalls(step)) continue;
		const text = typeof step.content === "string" ? step.content.trim() : "";
		if (text) turn.assistant = text;
	}
	return turns;
}

/**
 * True when the Stop input says that the conversation is idle: agy adds no more
 * steps to the newest turn (`fullyIdle`, and no active continuation).
 */
export function isIdleStop(input) {
	return input?.fullyIdle === true && input?.continuationActive !== true;
}

/**
 * The turns to send: the turns after the cursor (the user step of the last
 * turn that was sent) that are closed. At an idle Stop the newest turn is closed
 * too. A turn without a final assistant text goes with its user text alone.
 */
export function newTurns(turns, lastUserStep, idle = false) {
	const cursor = Number.isFinite(lastUserStep) ? lastUserStep : -1;
	return turns.filter((t) => t.userStep > cursor && (t.closed || idle));
}

// ---------------------------------------------------------------------------
// State per conversation: ~/.local/state/agy-openviking/<conversationId>.json
// ---------------------------------------------------------------------------

export function stateDir() {
	return process.env.AGY_OV_STATE_DIR || join(homedir(), ".local", "state", "agy-openviking");
}

function stateFile(conversationId) {
	return join(stateDir(), `${safeId(conversationId)}.json`);
}

export async function readState(conversationId) {
	try {
		const value = JSON.parse(await readFile(stateFile(conversationId), "utf8"));
		return value && typeof value === "object" ? value : {};
	} catch {
		return {};
	}
}

export async function writeState(conversationId, value) {
	const file = stateFile(conversationId);
	await mkdir(stateDir(), { recursive: true, mode: 0o700 });
	const tmp = `${file}.${process.pid}.tmp`;
	await writeFile(tmp, `${JSON.stringify(value)}\n`, { encoding: "utf8", mode: 0o600 });
	await rename(tmp, file);
}

/** Run `fn` under a lock folder of the conversation. Returns null when the lock stays taken. */
export async function withStateLock(conversationId, fn, waitMs = 5000) {
	const lock = `${stateFile(conversationId)}.lock`;
	await mkdir(stateDir(), { recursive: true, mode: 0o700 });
	const deadline = Date.now() + waitMs;
	for (;;) {
		try {
			await mkdir(lock, { mode: 0o700 });
			break;
		} catch (error) {
			if (error?.code !== "EEXIST") throw error;
			try {
				if (Date.now() - (await stat(lock)).mtimeMs > 60_000) {
					await rm(lock, { recursive: true, force: true });
					continue;
				}
			} catch { /* the lock went away */ }
			if (Date.now() >= deadline) return null;
			await new Promise((resolve) => setTimeout(resolve, 50));
		}
	}
	try {
		return await fn();
	} finally {
		await rm(lock, { recursive: true, force: true }).catch(() => {});
	}
}

// ---------------------------------------------------------------------------
// The commit sweep
// ---------------------------------------------------------------------------

// agy has no session-end event. OpenViking makes long-term memories from a
// session only at a commit, so a short conversation that never reaches the
// token threshold of the capture is committed here, when it is idle.
export const SWEEP_IDLE_MS = 30 * 60 * 1000;
// The sweep deletes the state file of a conversation that is not due, has no write in the pending queue, and whose
// state file and transcript have had no activity for this time, as the status line deletes its session files. When
// the conversation continues later, its capture sends its turns again.
export const STATE_KEEP_MS = 14 * 24 * 60 * 60 * 1000;

/** The last step that was sent. State files from before `sentStep` have only the cursor. */
function sentStepOf(state) {
	const step = Number.isFinite(state.sentStep) ? state.sentStep : state.lastUserStep;
	return Number.isFinite(step) ? step : null;
}

/**
 * The state after a capture whose new turns were all filtered out: the cursor moves to `cursor` and nothing is sent.
 * A state with no sent step gets `committedStep: cursor`, so the sweep does not take the cursor for a sent batch. A
 * state with a sent step keeps it as `sentStep`, so its batch stays due or committed as before.
 */
export function filteredState(state, cursor) {
	const sent = sentStepOf(state);
	return sent === null
		? { ...state, lastUserStep: cursor, committedStep: cursor }
		: { ...state, lastUserStep: cursor, sentStep: sent };
}

/** The time of the last activity: the state file or the transcript, the newer one. */
async function lastActivityMs(file, state) {
	let newest = (await stat(file)).mtimeMs;
	if (state.transcriptPath) {
		try { newest = Math.max(newest, (await stat(state.transcriptPath)).mtimeMs); } catch { /* gone */ }
	}
	return newest;
}

/**
 * True when the state file and the transcript have had no activity for STATE_KEEP_MS. With no `transcriptPath`, or a
 * transcript that cannot be read, the activity of the conversation is unknown, and the state is not expired.
 */
async function expired(file, state) {
	if (!state.transcriptPath) return false;
	try {
		const [own, transcript] = await Promise.all([stat(file), stat(state.transcriptPath)]);
		return Date.now() - Math.max(own.mtimeMs, transcript.mtimeMs) > STATE_KEEP_MS;
	} catch {
		return false;
	}
}

/** The folder of the plugin pending queue, by the rule of pending-queue.mjs. */
function pendingDir() {
	return process.env.OPENVIKING_PENDING_DIR || join(homedir(), ".openviking", "pending");
}

/** The scans of the queue folder in one sweep, at most: the first one and the rescans after a rename race. */
const QUEUE_SCANS = 3;

/** The entry of a queue file under the first of `names` that exists, "moved" when none exists, null when it cannot be read or parsed. */
async function readQueueEntry(dir, names) {
	for (const name of names) {
		try {
			return JSON.parse(await readFile(join(dir, name), "utf8"));
		} catch (error) {
			if (error?.code === "ENOENT") continue;
			return null;
		}
	}
	return "moved";
}

/**
 * The session ids of the entries in the pending queue. Unlike the plugin
 * listPending(), this includes the `*.processing` entries: a replay that the
 * hook exit cut off leaves its entry claimed for up to 10 minutes, and its
 * message is still not on the server. A file that is renamed between the scan
 * and the read is read under the other suffix. A file under neither name was
 * moved by a replay of another process (for example to a new retry number), so
 * the folder is scanned again, QUEUE_SCANS times at most. A file that cannot be
 * read or parsed is skipped, as listPending() does: the plugin never replays it,
 * so it must not stop the commits. With `strict` (the cleanup of old state
 * files), such a file gives null: its session is unknown. A queue folder that
 * cannot be read throws, and the sweep then commits nothing in this run.
 */
async function queuedSessionIds(strict = false) {
	const dir = pendingDir();
	for (let scan = 1; ; scan++) {
		let files;
		try { files = await readdir(dir); } catch (error) {
			if (error?.code === "ENOENT") return new Set();
			throw error;
		}
		const ids = new Set();
		let moved = false;
		for (const name of files) {
			let other;
			if (name.endsWith(".json")) other = `${name.slice(0, -".json".length)}.processing`;
			else if (name.endsWith(".processing")) other = `${name.slice(0, -".processing".length)}.json`;
			else continue;
			const entry = await readQueueEntry(dir, [name, other]);
			if (entry === "moved") moved = true;
			else if (entry === null && strict) return null;
			else if (entry?.sessionId) ids.add(entry.sessionId);
		}
		if (!moved || scan >= QUEUE_SCANS) return ids;
	}
}

/** After this many 404 answers to the commit of one batch, the batch is not due any more. */
export const COMMIT_MISS_LIMIT = 3;

/** True when a write failed because the session does not exist on the server. */
function isSessionMissing(res) {
	return res?.status === 404 || String(res?.error?.code || "").toUpperCase() === "NOT_FOUND";
}

/**
 * Commit each other agy conversation that has sent but uncommitted messages and
 * no activity for SWEEP_IDLE_MS. `committedStep` in the state file records the
 * commit, so each batch of messages is committed once. The current conversation
 * is never committed here. Stops at `deadline` (a Date.now() value). Never throws.
 *
 * Before the first commit the sweep replays the pending queue of the plugin: a
 * capture that ran while OpenViking was down queued its messages there, and a
 * commit before the replay would commit a session without them. A sweep whose
 * replay does not end before the deadline commits nothing, and a session with
 * writes still in the queue (also an entry that a replay has claimed) is not
 * committed. A batch whose commit answers 404 COMMIT_MISS_LIMIT times is not
 * tried again; a new batch is. A state file that is not due is deleted when
 * its state file and transcript have had no activity for STATE_KEEP_MS and a
 * read of the queue, with no replay, shows no write of its session. With no
 * known transcript activity, or a queue or queue entry that cannot be read,
 * the state file stays.
 */
export async function sweepIdleCommits(plugin, cfg, currentConversationId, { cwd, deadline, log = () => {} } = {}) {
	const result = { committed: [], failed: [], candidates: [] };
	// The sessions that still have queued writes after the replay, or null when
	// the replay did not end. It runs once, before the first commit.
	let stillQueued;
	const replayOnce = async () => {
		if (stillQueued !== undefined) return stillQueued;
		stillQueued = null;
		const wait = deadline - Date.now();
		if (wait <= 0) return stillQueued;
		const { fetchJSON } = plugin.makeAgentFetchJSON(cfg, cwd, { defaultTimeoutMs: wait, requireJsonBody: true });
		const work = (async () => {
			// consumeRetries false: the Stop hook runs often, and a replay that fails
			// while OpenViking is down must not use up the retries of SessionStart.
			const replay = plugin.replayPending
				? await plugin.replayPending(fetchJSON, log, { consumeRetries: false })
				: await plugin.replayAgentPending(fetchJSON, log);
			if (replay?.replayed || replay?.failed) log("pending-replay", replay);
			return await queuedSessionIds();
		})().catch((error) => {
			log("sweep-skip", { reason: "pending queue failed", error: String(error?.message || error) });
			return false;
		});
		stillQueued = await withDeadline(work, wait, null);
		if (stillQueued === null) log("sweep-skip", { reason: "pending replay did not end" });
		if (!stillQueued) stillQueued = null;
		return stillQueued;
	};
	try {
		const current = safeId(currentConversationId);
		const now = Date.now();
		let names;
		try { names = await readdir(stateDir()); } catch { return result; }
		for (const name of names) {
			if (Date.now() >= deadline) break;
			if (!name.endsWith(".json")) continue;
			const conversationId = name.slice(0, -".json".length);
			if (!conversationId || conversationId === current) continue;
			try {
				const due = (state) => {
					const sent = sentStepOf(state);
					if (sent === null || state.committedStep === sent) return null;
					const miss = state.commitMiss;
					if (miss?.step === sent && miss.n >= COMMIT_MISS_LIMIT) return null;
					return sent;
				};
				const first = await readState(conversationId);
				if (due(first) === null) {
					const file = stateFile(conversationId);
					if (isDryRun() || !(await expired(file, first))) continue;
					// Under the lock, so a capture that runs now keeps its state.
					await withStateLock(conversationId, async () => {
						const state = await readState(conversationId);
						if (due(state) !== null || !(await expired(file, state))) return;
						// The queue is read here, with no replay, so a cleanup never changes the shared
						// queue, and a write that was queued during this sweep keeps the cursor. A write of
						// the session in the queue, a queue or an entry that cannot be read, or a read that
						// ends after the deadline: a later replay can still need the cursor and the commit
						// record, and the state file stays.
						const queued = await withDeadline(queuedSessionIds(true).catch(() => null), deadline - Date.now(), null);
						if (!queued || queued.has(ovSessionId(plugin, conversationId)) || Date.now() >= deadline) return;
						// Again after the queue read: agy writes the transcript of a resumed turn before its
						// Stop hook takes this lock.
						if (!(await expired(file, state))) return;
						await rm(file, { force: true });
					}, 0);
					continue;
				}
				if (now - (await lastActivityMs(stateFile(conversationId), first)) < SWEEP_IDLE_MS) continue;
				const sessionId = ovSessionId(plugin, conversationId);
				result.candidates.push(sessionId);
				if (isDryRun()) continue;
				const queued = await replayOnce();
				if (!queued) break;
				// Its messages are still in the queue: a commit now would miss them.
				if (queued.has(sessionId)) continue;
				await withStateLock(conversationId, async () => {
					const state = await readState(conversationId);
					const sent = due(state);
					if (sent === null) return;
					const wait = deadline - Date.now();
					if (wait <= 0) return;
					const { fetchJSON } = plugin.makeAgentFetchJSON(cfg, state.cwd || cwd, { defaultTimeoutMs: wait, requireJsonBody: true });
					const res = await withDeadline(
						plugin.commitAgentSession(fetchJSON, sessionId, log, { keep_recent_count: 0 }), wait, null);
					// A commit past the deadline, or a retryable failure that could not be
					// queued for replay, stays due. A missing session (404: the messages
					// can still be on their way) stays due for COMMIT_MISS_LIMIT misses of
					// the same batch. Another failure that the plugin calls not retryable
					// is not tried again for this batch.
					if (!res || res.pendingEnqueueFailed) return;
					const { commitMiss, ...rest } = state;
					if (!res.ok && !res.pendingQueued && isSessionMissing(res)) {
						const n = commitMiss?.step === sent ? (Number(commitMiss.n) || 0) + 1 : 1;
						await writeState(conversationId, { ...rest, commitMiss: { step: sent, n } });
						if (n === COMMIT_MISS_LIMIT) log("sweep-give-up", { sessionId, step: sent, misses: n });
						result.failed.push(sessionId);
						return;
					}
					await writeState(conversationId, { ...rest, committedStep: sent });
					if (res.ok || res.pendingQueued) result.committed.push(sessionId);
					else result.failed.push(sessionId);
				}, 0);
			} catch (error) {
				log("sweep-error", { conversationId, error: String(error?.message || error) });
			}
		}
	} catch (error) {
		log("sweep-error", { error: String(error?.message || error) });
	}
	if (isDryRun()) dryReport("sweep", result);
	else if (result.candidates.length) log("sweep", result);
	return result;
}
