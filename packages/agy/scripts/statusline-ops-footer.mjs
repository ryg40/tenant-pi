#!/usr/bin/env node
/**
 * The status line of Antigravity CLI (agy): the rows of the tenantext Pi operations footer (ops-footer).
 *
 * agy runs this script as the command of the statusLine key in <gemini>/antigravity-cli/settings.json
 * (scripts/kit_agy.py writes the key) and sends one JSON object on standard input. The script prints the rows of
 * packages/tenantext/extensions/ops-footer:
 *   - the model row (antigravity/<model> and the effort, the token totals and the cost of the session)
 *   - the folder and Git row (cwd, branch, changed files, worktrees, agent state, duration)
 *   - the context bar (sys, prompt, assistant, think, tools, free, the threshold marks)
 *   - the quota rows of the active Pi profile, one row per provider family (Codex, Claude, Copilot, Antigravity), one row for each Claude account
 *   - the memory and service rows (OpenViking, OpenKnowledge through okknow, servr)
 *   - while ask.py or watch.py of the herdr skill waits on another pane for this pane: one row that names each wait
 *     (see watchLine)
 *   - while the transcript holds an open /goal of agy: a first row at the right, `◎ /goal active (1h)` (see goalStep);
 *     else while this terminal holds the carried goal of its space after a coordinator handoff, the same row with the
 *     state and the start time of that record (carriedRow of shared/goal-row.ts)
 *   - in a coordinator terminal of the Herdr app with a context limit: the next row at the right, `handoff 231k / 315k`,
 *     the context now and the limit of the order to hand off (handoffRow of shared/handoff-row.ts)
 *
 * agy starts this command on each change of its state, with 300 ms between two starts, and drops the run before it. So
 * in each session a full run starts at most one time in 2 seconds. While the agent works, the calls in between print the
 * rows of the last full run. Each other call with a new input waits for its own full run, at most 4 seconds, and then
 * prints the plain line: agy may not call again for a long time (see statusLine).
 *
 * The script never opens <gemini>/antigravity-cli/settings.json or a login file of agy; antigravitySignInMtime of
 * antigravity.ts only calls statSync on the sign-in file. The transcript must be a regular file, not a link; below
 * ~/.gemini/antigravity-cli/ only brain/<id>/.system_generated/logs/transcript.jsonl is read (see scanTranscript and
 * transcriptPath). A run on the foreground waits on no network call: a stale reading starts one detached
 * run with --refresh-quota <meter> or --refresh-usage [slot] under an exclusive flock lock (see withLock). The cache folder
 * <XDG_CACHE_HOME or ~/.cache>/claude-pi-footer/ is shared with the Claude Code status line of the kit.
 * When tenantext or one of its modules cannot load, the script prints one plain line and exits 0.
 *
 * With --report the script prints the text of /ops-footer report (detailedReport of render.ts) and exits 0. It reads no
 * standard input, starts no refresh run and writes no file. The session lines come from the last status-line run of agy
 * in the current folder (see lastSession); the status line keeps those input fields in its session cache (see
 * sessionInput). The skill ops-footer of packages/agy/skills/ runs this mode.
 *
 * Environment:
 *   PI_FOOTER_TENANTEXT  the tenantext package folder (default: ../../tenantext from the real path of this script)
 *   PI_FOOTER_PROFILE    the Pi profile folder of the quota rows (default: see resolveProfileDir); the global
 *                        settings are always ~/.pi/agent
 *   PI_FOOTER_CODEX_POLL the Codex poll period in seconds (default 300, at least 60)
 *   PI_FOOTER_THEME      light | dark (default: the theme of the input, else dark)
 *   PI_FOOTER_WIDTH      a fixed row width in columns (default: terminal_width of the input, else the tty)
 *   PI_FOOTER_MARGIN     the columns kept free with the tty width (default 4)
 *   PI_FOOTER_SYS_WARN   the sys! threshold in tokens (default 60000)
 *   PI_FOOTER_NO_REFRESH 1: start no background refresh run (for offline tests)
 *   PI_FOOTER_DEBUG      1: print errors to standard error before the plain line
 */
import {
  closeSync, constants, fstatSync, lstatSync, mkdirSync, openSync, readFileSync, readSync, readdirSync,
  readlinkSync, realpathSync, renameSync, rmSync, statSync, unlinkSync, writeFileSync,
} from "node:fs";
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { homedir, hostname } from "node:os";
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const SELF = realpathSync(fileURLToPath(import.meta.url));
const HOME = homedir();
const TENANTEXT = process.env.PI_FOOTER_TENANTEXT || resolve(dirname(SELF), "..", "..", "tenantext");
// The global Pi settings: always ~/.pi/agent. PI_CODING_AGENT_DIR selects only the profile (resolveProfileDir).
const PI_AGENT = join(HOME, ".pi", "agent");
const GEMINI_CONFIG = process.env.AGY_CONFIG_DIR || join(HOME, ".gemini", "config");
const AGY_OV_STATE = process.env.AGY_OV_STATE_DIR || join(HOME, ".local", "state", "agy-openviking");
const OV_STATE = join(process.env.OPENVIKING_HOME || join(HOME, ".openviking"), "state");
const CACHE = join(process.env.XDG_CACHE_HOME || join(HOME, ".cache"), "claude-pi-footer");
const CACHE_VERSION = 2;
// The longest wait for hc: after it, hc is killed and the handoff row stays out.
const HC_WAIT_MS = 500;
const NO_REFRESH = process.env.PI_FOOTER_NO_REFRESH === "1";
// The report mode (--report) reads only: it starts no refresh run and writes no cache file.
let READ_ONLY = false;

const readJson = path => { try { return JSON.parse(readFileSync(path, "utf8")); } catch { return undefined; } };
const num = value => typeof value === "number" && Number.isFinite(value) ? value : undefined;
const safeId = value => String(value || "").replace(/[^A-Za-z0-9._-]/g, "-");
const isDir = path => { try { return statSync(path).isDirectory(); } catch { return false; } };
const isFile = path => { try { return statSync(path).isFile(); } catch { return false; } };
// A module of tenantext, by its path below the package folder.
const load = rel => import(pathToFileURL(join(TENANTEXT, rel)).href);
/** The plain line when tenantext cannot render: agy, the model, the used context percent and the folder name. */
// eslint-disable-next-line no-control-regex
const ANSI = /\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])|\x9b[0-?]*[ -/]*[@-~]/g;
// eslint-disable-next-line no-control-regex
const printable = value => String(value ?? "").replace(ANSI, "").replace(/[\x00-\x1f\x7f-\x9f\u2028\u2029]/g, "").trim();
export function fallbackLine(raw, cwd = process.cwd()) {
  try {
    const input = String(raw ?? "").trim() ? JSON.parse(raw) : {};
    const model = printable(input.model?.display_name || input.model?.id) || "agy";
    const pct = num(input.context_window?.used_percentage);
    const dir = printable(basename(String(input.workspace?.current_dir || input.cwd || cwd))) || "?";
    return `agy · ${model}${pct !== undefined ? ` · ${Math.round(pct)}%` : ""} · ${dir}`;
  } catch {
    return "agy";
  }
}

// --- The lower limit --------------------------------------------------------------------------------------------

// The least time between the starts of two full runs of a session; the greatest age of rows that a call prints while the
// agent works; the longest life of a full run and of its claim; the longest wait of a call (agy ends a command after 5 s).
const RUN_PAUSE_MS = 2000, ROWS_AGE_MS = 10_000, RUN_LIFE_MS = 60_000, CALL_WAIT_MS = 4000;
const PARENT = process.ppid;
const COLOR = process.env.NO_COLOR === undefined && process.env.TERM !== "dumb";
const sha256 = text => createHash("sha256").update(text).digest("hex");
/** The ID of the session, else its terminal: agy sends empty IDs before the first prompt. undefined without both. */
function identity(input) {
  const id = input.session_id || input.conversation_id, terminal = process.env.HC_TERMINAL_ID || process.env.HERDR_PANE_ID;
  return id ? String(id) : terminal ? `terminal:${terminal}` : undefined;
}
function sessionBase(input) {
  const id = identity(input) ?? "unknown", name = id.replace(/[^A-Za-z0-9_-]/g, "_");
  return join(CACHE, `agy-session-${name === id ? id : `${name}-${sha256(id).slice(0, 8)}`}`);
}
const themeOf = input => process.env.PI_FOOTER_THEME || (String(input.theme ?? "dark").startsWith("light") ? "light" : "dark");
/** What the rows depend on beside the numbers; the goal, handoff and watch rows are those of the terminal. undefined when only the tty knows the width: then no saved rows fit. */
function viewOf(input) {
  const width = knownWidth(input);
  return width && JSON.stringify([width, themeOf(input), COLOR, input.workspace?.current_dir || input.cwd || process.cwd(),
    mapAgentState(input.agent_state, "?"), process.env.HC_TERMINAL_ID || "", process.env.HERDR_PANE_ID || ""]);
}
/** The size and time of the transcript: agy can write it with no change of the input. */
function transcriptMark(input) {
  try { const { size, mtimeMs } = statSync(transcriptPath(input.transcript_path)); return `${size}:${mtimeMs}`; } catch { return ""; }
}

/**
 * The claim of the last full run: its start, and busy while its process lives, at most RUN_LIFE_MS. undefined with no
 * claim. A claim without content is broken, or another call writes it now: its file time is the start.
 */
function readClaim(path) {
  const claim = readJson(path);
  if (num(claim?.at) === undefined) try { return { at: statSync(path).mtimeMs, busy: false }; } catch { return undefined; }
  let busy = Number.isInteger(claim.pid) && claim.pid > 0 && Math.abs(Date.now() - claim.at) < RUN_LIFE_MS;
  if (busy) try { process.kill(claim.pid, 0); } catch (error) { busy = error?.code === "EPERM"; }
  return { at: claim.at, busy };
}

/**
 * Take the claim with an exclusive create: true; false when another call was first; undefined when it cannot be written.
 * Two calls that both find a dead claim can remove and take it one after the other. That costs at most one more run: a
 * run that the claim does not name saves nothing.
 */
function takeClaim(path, at, dead) {
  try {
    mkdirSync(CACHE, { recursive: true, mode: 0o700 });
    if (dead) rmSync(path, { force: true });
    writeFileSync(path, JSON.stringify({ pid: process.pid, at }), { flag: "wx", mode: 0o600 });
    return true;
  } catch (error) { return error?.code === "EEXIST" ? false : undefined; }
}

/** Write the session cache. A run of statusLine adds its rows, only while the claim names it, and then ends the claim. */
function saveSession(path, cache, run, rows) {
  if (run && readJson(run.claim)?.pid !== process.pid) return;
  try {
    writeJson(path, run ? { ...cache, run: { at: run.at, view: run.view, mark: run.mark, rows } } : cache);
    // Without saved rows the claim stays: its start counts for the limit.
    if (run) unlinkSync(run.claim);
  } catch { /* optional */ }
}

/**
 * Do the full run in a process of its own, because agy can end this one before the rows are saved. Its output, "" when
 * it failed or took longer than wait; undefined when it did not start.
 */
async function startRun(job, wait) {
  let child;
  try {
    child = spawn(process.execPath, ["--no-warnings", SELF, "--render"],
      { detached: true, stdio: ["pipe", "pipe", process.env.PI_FOOTER_DEBUG ? "inherit" : "ignore"] });
  } catch { return undefined; }
  const failed = new Promise(done => child.once("error", () => done("")));
  if (!child.pid) return undefined;
  child.stdin.on("error", () => {});
  child.stdin.end(JSON.stringify(job));
  let text = "";
  child.stdout.setEncoding("utf8").on("data", chunk => { text += chunk; });
  const ended = new Promise(done => child.stdout.once("end", () => done(text)));
  return Promise.race([ended, failed, new Promise(done => setTimeout(done, wait, ""))]);
}

/**
 * The text of one call. It prints saved rows at once only when they have the same view, and
 *   - the agent works, and the last full run is at work or started less than RUN_PAUSE_MS ago: agy calls again at the
 *     end of the turn, and that call corrects the rows. A session that ends before it keeps the old rows; or
 *   - the input and the transcript are the same too, no run is at work and the last one started less than RUN_PAUSE_MS ago.
 * Each other call can be the last one for a long time. It waits for the end of the run at work and of the pause, and then
 * does the full run. After CALL_WAIT_MS it prints the saved rows of the same view, of any age, only when the agent works or
 * the input and the transcript are the same. Else it prints the plain line of its own input: possibly no call follows.
 * undefined: no identity or no claim is possible, and this process does the full run.
 */
async function statusLine(raw) {
  let input;
  try { input = JSON.parse(raw); } catch { return undefined; }
  if (!input || typeof input !== "object" || !identity(input)) return undefined;
  const base = sessionBase(input), path = `${base}.run`, view = viewOf(input), digest = sha256(raw);
  const working = mapAgentState(input.agent_state) === "working";
  const lastRun = () => { const stored = readJson(`${base}.json`); return stored?.version === CACHE_VERSION ? stored.run : undefined; };
  // Also true for a start in the near future: the clock can move back.
  const within = (at, limit) => Math.abs(Date.now() - at) < limit;
  const begun = performance.now(), first = lastRun()?.at;
  for (;;) {
    // The claim first: a run that ends between the two reads has saved its rows.
    const claim = readClaim(path), run = lastRun(), mark = `${digest}:${transcriptMark(input)}`;
    const busy = claim?.busy ?? false, pause = within(claim?.at, RUN_PAUSE_MS) || within(run?.at, RUN_PAUSE_MS);
    const rows = view && run?.view === view && typeof run.rows === "string" && run.rows ? run.rows : undefined;
    if (rows && working && (busy || pause) && within(run.at, ROWS_AGE_MS)) return rows;
    if (rows && run.mark === mark && (run.at !== first || (pause && !busy))) return rows;
    const left = CALL_WAIT_MS - (performance.now() - begun);
    if (left <= 0) return rows && (working || run.mark === mark) ? rows : fallbackLine(raw);
    // agy dropped this call and nobody reads its output: where sh does not replace itself, only sh got the signal.
    if (process.ppid !== PARENT) process.exit(0);
    if (!busy && !pause) {
      const at = Date.now(), taken = takeClaim(path, at, claim);
      if (taken === undefined) return undefined;
      // Another run can start and end between the look and the claim.
      if (taken && lastRun()?.at !== run?.at) { rmSync(path, { force: true }); continue; }
      if (taken) {
        const text = await startRun({ raw, at, view, mark, claim: path, caller: process.pid, width: rowWidth(input) }, left);
        if (text !== "") return text;
        continue;
      }
    }
    await new Promise(done => setTimeout(done, 50));
  }
}

// Run only as a command; a test imports the helpers without a run.
const entry = (() => { try { return realpathSync(process.argv[1] ?? ""); } catch { return ""; } })();
let RAW = "";
// Before the first module of tenantext: most calls end here.
if (entry === SELF && !["--report", "--refresh-quota", "--refresh-usage", "--render"].some(flag => process.argv.includes(flag))) {
  try { RAW = readFileSync(0, "utf8"); } catch { /* no standard input */ }
  const text = await statusLine(RAW).catch(() => undefined);
  if (text !== undefined) {
    await new Promise(done => process.stdout.write(text, done));
    process.exit(0);
  }
}

// Keep the plain fallback line available even when the kit module is missing.
// A relocated entry can have only an older kit. Without the validator, allow an absent
// preference only. A link, unsafe parent, unreadable path or any existing preference hides that slot.
function noPreference(provider, slot) {
  try {
    if (!isAbsolute(HOME) || realpathSync(HOME) !== resolve(HOME)) return false;
    let dir = HOME;
    for (const part of ["", ".local", "state", "tenant-pi", "quota-meters"]) {
      dir = join(dir, part);
      const info = lstatSync(dir);
      if (!info.isDirectory() || info.uid !== process.geteuid() || (info.mode & 0o022)) return false;
    }
    lstatSync(join(dir, `${provider}-${slot}.json`));
    return false;
  } catch (error) { return error.code === "ENOENT"; }
}
const { meterEnabled = noPreference, codexMeterEnabled = id => {
  const slot = id === "openai-codex" ? "1" : /^openai-codex-([123])$/.exec(id)?.[1];
  return !slot || meterEnabled("codex", slot);
} } = await load("shared/quota-meters.mjs")
  .catch(() => import("../../tenantext/shared/quota-meters.mjs")).catch(() => ({}));
const { codexSources, visibleCodexReading, refreshCodexReading } = await load("shared/codex-cache.mjs")
  .catch(() => import("../../tenantext/shared/codex-cache.mjs")).catch(() => ({}));

/**
 * The default Pi profile folder: ~/.pi/profiles/tenant-pi when it is a folder; else ~/.pi/profiles/tenant-pi-full
 * (the folder of an older install) or ~/.pi/profiles/main (the name of INSTALL.md), the first that is a folder; else
 * undefined.
 */
export function defaultProfileDir(home = HOME) {
  const profiles = join(home, ".pi", "profiles");
  return ["tenant-pi", "tenant-pi-full", "main"].map(name => join(profiles, name)).find(isDir);
}

/**
 * The Pi profile folder of the quota rows: PI_FOOTER_PROFILE; else PI_CODING_AGENT_DIR (agy under a Pi pane);
 * else the default profile (defaultProfileDir); else the first profile in ~/.pi/profiles/ (by name) with ops-footer/settings.json, then the first
 * with settings.json; else ~/.pi/agent.
 */
export function resolveProfileDir(env = process.env, home = HOME) {
  if (env.PI_FOOTER_PROFILE) return env.PI_FOOTER_PROFILE;
  if (env.PI_CODING_AGENT_DIR && isDir(env.PI_CODING_AGENT_DIR)) return env.PI_CODING_AGENT_DIR;
  const preferred = defaultProfileDir(home);
  if (preferred) return preferred;
  const profiles = join(home, ".pi", "profiles");
  let names = [];
  try { names = readdirSync(profiles).sort(); } catch { /* no profiles folder */ }
  for (const marker of [join("ops-footer", "settings.json"), "settings.json"]) {
    const found = names.find(name => isFile(join(profiles, name, marker)));
    if (found) return join(profiles, found);
  }
  return join(home, ".pi", "agent");
}

const PROFILE = resolveProfileDir();

const realOrResolved = path => { try { return realpathSync(path); } catch { return resolve(path); } };
/**
 * The cache names of a profile-scoped meter (codex-usage, copilot-usage): a short SHA-256 key of the real profile path
 * (no secret). The default profile (defaultProfileDir), compared by real path, keeps <base>.json; each other profile gets <base>-<key>.json and its own
 * lock. The key is also stored in the file, and profileReading accepts only a reading with that key.
 */
export function profileCache(base, profile = PROFILE, home = HOME) {
  const key = createHash("sha256").update(realOrResolved(profile)).digest("hex").slice(0, 8);
  const preferred = defaultProfileDir(home);
  const isDefault = preferred !== undefined && realOrResolved(profile) === realOrResolved(preferred);
  const name = isDefault ? base : `${base}-${key}`;
  return { key, isDefault, name, file: `${name}.json` };
}
/**
 * A stored reading of a profile-scoped meter, only when its profileKey equals the key of the cache, also under the
 * plain name of the default profile. An entry without key or with another key is refused: it costs one refresh.
 */
export function profileReading(stored, cache) {
  if (!stored || typeof stored !== "object") return undefined;
  return stored.profileKey === cache.key ? stored : undefined;
}


function writeJson(path, value) {
  const temporary = `${path}.${process.pid}.tmp`;
  try { writeFileSync(temporary, JSON.stringify(value), { mode: 0o600 }); renameSync(temporary, path); }
  catch (error) { try { unlinkSync(temporary); } catch { /* ignore */ } throw error; }
}
function removeOldTemporaries(now) {
  let names = [];
  try { names = readdirSync(CACHE); } catch { return; }
  for (const name of names) {
    if (!/\.json\.\d+\.tmp$/.test(name)) continue;
    try { if (now - statSync(join(CACHE, name)).mtimeMs > 3_600_000) unlinkSync(join(CACHE, name)); } catch { /* ignore */ }
  }
}

// The lock holder: a python3 child that holds a kernel flock(2) lock on the lock file until its stdin ends. The
// kernel drops the lock when the child exits, also on a crash of either process; the lock file is never deleted.
const LOCK_HOLDER = [
  "import fcntl, os, sys",
  "try:",
  "    fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)",
  "    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)",
  "except OSError:",
  "    sys.exit(1)",
  "sys.stdout.write('1\\n')",
  "sys.stdout.flush()",
  "sys.stdin.read()",
].join("\n");
/**
 * Run task under the lock file <dir>/<name>.lock (mode 0600), or return undefined when another run holds it or the
 * lock cannot be taken (no python3, no folder, a link). The lock is a process-scoped kernel flock lock, so no stale
 * lock stays after a crash, and no run renames or deletes the lock file.
 */
export async function withLock(name, task, dir = CACHE) {
  const path = join(dir, `${name}.lock`);
  let child;
  try { child = spawn("python3", ["-I", "-c", LOCK_HOLDER, path], { stdio: ["pipe", "pipe", "ignore"] }); }
  catch { return undefined; }
  // A missing python3 is an async error event: the run takes no lock and does not end.
  child.on("error", () => {});
  child.stdin.on("error", () => {});
  const exited = new Promise(done => { child.once("close", done); child.once("error", done); });
  const held = await new Promise(done => {
    let text = "";
    child.stdout.on("data", chunk => { text += chunk; if (text.includes("\n")) done(text === "1\n"); });
    exited.then(() => done(false));
  });
  try { return held ? await task() : undefined; }
  finally { child.stdin.end(); await exited; }
}

function terminalColumns() {
  let pid = process.pid;
  search: for (let depth = 0; depth < 8 && pid > 1; depth++) {
    for (const fd of [2, 1, 0]) {
      let target;
      try { target = readlinkSync(`/proc/${pid}/fd/${fd}`); } catch { continue; }
      if (!/^\/dev\/(pts\/\d+|tty\w+)$/.test(target)) continue;
      const size = spawnSync("stty", ["-F", target, "size"], { encoding: "utf8", timeout: 500, killSignal: "SIGKILL" });
      if (size.signal) break search; // Killed: its output is no answer, and the next one would hang too.
      const columns = Number(String(size.stdout ?? "").trim().split(/\s+/)[1]);
      if (columns > 0) return columns;
    }
    try { pid = Number(readFileSync(`/proc/${pid}/stat`, "utf8").split(") ").pop().split(" ")[1]); } catch { break; }
  }
  const columns = Number(process.env.COLUMNS);
  return columns > 0 ? columns : 120;
}

// --- The agy JSONL transcript scan ------------------------------------------------------------------------------

const textTokens = text => typeof text === "string" ? Math.ceil(text.length / 4) : 0;

export function freshScan(path) {
  return {
    path, offset: 0, dev: null, ino: null, startedAt: null, model: null, lastInputTokens: null,
    totals: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    estimates: { prompt: 0, assistant: 0, think: 0, tools: 0 },
    sys: null, tools: 0, state: "idle", goal: null,
  };
}

function parseTimestamp(value) {
  if (typeof value === "number" && Number.isFinite(value)) return value > 1e12 ? value : value * 1000;
  if (typeof value === "string") { const ms = Date.parse(value); if (Number.isFinite(ms)) return ms; }
  return undefined;
}

/**
 * The /goal of agy in one transcript entry: { at } for a typed `/goal <text>` (agy adds its Slash Command note to the
 * row), null for a reply of the model with the end marker GOAL_COMPLETE or GOAL_CANCELLED, else undefined. A new /goal
 * replaces the old one, and Esc or a restart leaves the goal open. A marker anywhere in a reply ends the line, also a
 * quoted one: the line goes too early rather than stay for a goal that ended.
 */
export function goalStep(entry) {
  const text = typeof entry.content === "string" ? entry.content : "";
  if (entry.type === "USER_INPUT" && /^\s*<USER_REQUEST>\s*\/goal[ \t]+\S/.test(text) && text.includes("/goal is a [Slash Command]")) {
    return { at: parseTimestamp(entry.created_at) ?? null };
  }
  if (entry.type === "PLANNER_RESPONSE" && /<!-- GOAL_(COMPLETE|CANCELLED) -->/.test(text)) return null;
  return undefined;
}

export function handleAgyEntry(scan, entry) {
  if (!entry || typeof entry !== "object") return;
  const goal = goalStep(entry);
  if (goal !== undefined) scan.goal = goal;
  if (scan.startedAt === null) {
    const ts = parseTimestamp(entry.created_at);
    if (ts !== undefined) scan.startedAt = ts;
  }
  const type = entry.type;
  if (type === "USER_INPUT") {
    scan.estimates.prompt += textTokens(entry.content);
    scan.state = "working";
    return;
  }
  if (type === "SYSTEM_MESSAGE") {
    scan.estimates.prompt += textTokens(entry.content);
    return;
  }
  if (type === "GENERIC") {
    scan.estimates.tools += textTokens(typeof entry.content === "string" ? entry.content : JSON.stringify(entry.content ?? ""));
    return;
  }
  if (type === "PLANNER_RESPONSE") {
    if (typeof entry.model === "string" && entry.model) scan.model = entry.model;
    const inp = num(entry.input_tokens) ?? 0;
    const cacheRead = num(entry.cache_read_tokens) ?? 0;
    const out = num(entry.output_tokens) ?? 0;
    if (inp > 0) {
      if (scan.sys === null) scan.sys = Math.max(0, inp - scan.estimates.prompt - scan.estimates.tools);
      scan.lastInputTokens = inp;
      scan.totals.input += inp;
    }
    if (cacheRead > 0) scan.totals.cacheRead += cacheRead;
    if (out > 0) scan.totals.output += out;
    const thinkEst = textTokens(entry.thinking);
    const think = out > 0 ? Math.min(out, thinkEst) : thinkEst;
    scan.estimates.think += think;
    scan.estimates.assistant += out > 0 ? Math.max(0, out - think) : textTokens(entry.content);
    const calls = Array.isArray(entry.tool_calls) ? entry.tool_calls.length : 0;
    scan.tools += calls;
    const status = String(entry.status ?? "").toUpperCase();
    if (status.includes("ERROR") || status.includes("FAIL")) scan.state = "failed";
    else if (calls > 0 || status === "RUNNING" || status === "PENDING") scan.state = "working";
    else scan.state = "idle";
  }
}

const inside = (root, path) => {
  const rel = relative(root, path);
  return !(rel === ".." || rel.startsWith(`..${sep}`) || isAbsolute(rel));
};
/**
 * True when the status line may read the transcript path: a .jsonl path whose own entry and real path both pass the
 * boundary of ~/.gemini/antigravity-cli/: below it, only brain/<id>/.system_generated/logs/transcript.jsonl.
 */
export function transcriptAllowed(path, home = HOME) {
  return Boolean(allowedTranscriptPath(path, home));
}

function allowedTranscriptPath(path, home) {
  if (typeof path !== "string" || !path || !path.endsWith(".jsonl")) return false;
  const root = join(home, ".gemini", "antigravity-cli");
  const roots = [...new Set([resolve(root), realOrResolved(root)])];
  const ok = candidate => roots.every(r => {
    if (!inside(r, candidate)) return true;
    const parts = relative(r, candidate).split(sep);
    return parts.length === 5 && parts[0] === "brain" && /^[A-Za-z0-9._-]+$/.test(parts[1]) && parts[1] !== ".."
      && parts[1] !== "." && parts[2] === ".system_generated" && parts[3] === "logs" && parts[4] === "transcript.jsonl";
  });
  let real;
  try { real = realpathSync(path); } catch {
    // A broken link is not a missing transcript: discard any previous scan.
    try { readlinkSync(path); return false; } catch { return undefined; }
  }
  return ok(resolve(path)) && ok(real) ? real : false;
}

/**
 * The transcript path to read. agy 1.6.1 names ~/.gemini/antigravity/brain/<id>/... in its input and writes the file
 * to ~/.gemini/antigravity-cli/brain/<id>/...: when nothing is at the named path, the same path below antigravity-cli.
 * The boundary of scanTranscript applies to the result.
 */
export function transcriptPath(path, home = HOME) {
  const rel = relative(join(home, ".gemini", "antigravity"), resolve(path));
  if (!rel.startsWith(`brain${sep}`)) return path;
  try { lstatSync(path); return path; } catch { return join(home, ".gemini", "antigravity-cli", rel); }
}

/** Open the transcript whose allowed real path is real. undefined when it cannot open or is not that regular file. */
function openTranscript(path, real, home) {
  let fd;
  try { fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK); } catch { return undefined; }
  try {
    // Check the opened file against the allowed real path, even if a parent link changed during open.
    const opened = fstatSync(fd), info = lstatSync(real);
    if (opened.isFile() && opened.dev === info.dev && opened.ino === info.ino && real === allowedTranscriptPath(path, home)) return { fd, opened };
  } catch { /* The file went away. */ }
  closeSync(fd);
  return undefined;
}

const TAIL_MAX = 8 * 1024 * 1024;
/** The last TAIL_MAX bytes of the transcript as text, inside the boundary of scanTranscript; "" when it cannot be read. */
function transcriptTail(path, home = HOME) {
  const real = allowedTranscriptPath(path, home);
  const file = real && openTranscript(path, real, home);
  if (!file) return "";
  try {
    const tail = Buffer.alloc(Math.min(file.opened.size, TAIL_MAX));
    const read = readSync(file.fd, tail, 0, tail.length, file.opened.size - tail.length);
    return tail.toString("utf8", 0, read);
  } finally { closeSync(file.fd); }
}

/**
 * Read new complete lines only from a regular file inside the transcript boundary. Do not follow a final link.
 * A new file at the path (another dev or inode) or a shorter file starts a fresh scan. When the transcript cannot
 * confirm the goal (no file at the path, or a complete line that does not parse), the goal goes and the other data
 * stays: the goal row goes too early rather than too late. A line without its end waits for the next run.
 */
export function scanTranscript(path, previous, home = HOME) {
  let scan = previous && previous.path === path ? previous : freshScan(path);
  const real = allowedTranscriptPath(path, home);
  if (real === undefined) return { ...scan, goal: null };
  if (!real) return freshScan(path);
  const file = openTranscript(path, real, home);
  if (!file) return freshScan(path);
  const { fd, opened } = file;
  try {
    const size = opened.size;
    if (scan.dev !== opened.dev || scan.ino !== opened.ino || size < scan.offset) {
      scan = freshScan(path);
      scan.dev = opened.dev; scan.ino = opened.ino;
    }
    if (size === scan.offset) return scan;
    const chunk = Buffer.alloc(Math.min(4 * 1024 * 1024, size - scan.offset));
    let carry = Buffer.alloc(0), position = scan.offset;
    while (position < size) {
      const read = readSync(fd, chunk, 0, Math.min(chunk.length, size - position), position);
      if (read <= 0) break;
      position += read;
      const data = carry.length ? Buffer.concat([carry, chunk.subarray(0, read)]) : chunk.subarray(0, read);
      const end = data.lastIndexOf(0x0a);
      if (end < 0) { carry = Buffer.from(data); continue; }
      for (const line of data.subarray(0, end).toString("utf8").split("\n")) {
        if (!line.trim()) continue;
        // A broken line can hold the end marker of the goal.
        try { handleAgyEntry(scan, JSON.parse(line)); } catch { scan.goal = null; }
      }
      carry = Buffer.from(data.subarray(end + 1));
    }
    scan.offset = position - carry.length;
    return scan;
  } finally { closeSync(fd); }
}

export function mapAgentState(rawState, fallback) {
  const s = String(rawState ?? "").trim().toLowerCase();
  if (!s) return fallback;
  if (s === "idle" || s === "done" || s === "ready") return "idle";
  if (s === "working" || s === "thinking" || s === "tool_use" || s === "running" || s === "streaming") return "working";
  if (s === "waiting" || s === "blocked" || s === "input_needed") return "waiting";
  if (s === "compacting") return "compacting";
  if (s === "retrying") return "retrying";
  if (s === "failed" || s === "error") return "failed";
  return fallback;
}

export function inferEffort(input, modelId) {
  const direct = input.model?.effort
    ?? (typeof input.effort === "string" ? input.effort : input.effort?.level)
    ?? input.effort_level;
  if (typeof direct === "string" && direct.trim()) return direct.trim().toLowerCase();
  const match = String(modelId ?? "").match(/-(low|medium|high|xhigh|max)$/i);
  if (match) return match[1].toLowerCase();
  if (input.thinking?.enabled) return "on";
  return "off";
}
// --- Shared quota & health sources (same cache & rules as Pi and Claude Code) -----------------------------------

function spawnScript(args) {
  if (NO_REFRESH || READ_ONLY) return;
  try {
    const child = spawn(process.execPath, ["--no-warnings", SELF, ...args], { detached: true, stdio: "ignore" });
    // An async spawn error must not end the foreground footer.
    child.on("error", () => {});
    child.unref();
  } catch { /* next run retries */ }
}

const USAGE_URL = "https://api.anthropic.com/api/oauth/usage";
const USAGE_ATTEMPT_MS = 5 * 60_000;
const usageInterval = store => clamp(
  profileSettings("anthropic-usage")?.pollSeconds ?? readJson(join(PI_AGENT, "anthropic-usage", "settings.json"))?.pollSeconds,
  60, 3600, clamp(store?.DEFAULT_POLL_SECONDS, 60, 3600, 3600),
) * 1000;
const usagePath = (slot, dir = CACHE) => join(dir, slot ? `usage-${slot}.json` : "usage.json");
const quotaPath = name => join(CACHE, `${name}.json`);
const quotaDue = (now, stored, pollMs) => {
  const since = now - (num(stored?.attemptAt) ?? -Infinity);
  return !(since >= 0 && since < pollMs);
};
const CODEX_POLL_SECONDS = Math.max(60, Number(process.env.PI_FOOTER_CODEX_POLL) || 300);
const quotaFloor = healthPollSeconds => 2 * healthPollSeconds * 1000 + 30_000 + 3000;
const resetTime = value => typeof value === "string"
  ? Math.round(Date.parse(value.replace(/(\.\d{3})\d+/, "$1")) / 60_000) * 60_000 : NaN;

function profileCredential(provider) {
  try { return JSON.parse(readFileSync(join(PROFILE, "auth.json"), "utf8").replace(/^\uFEFF/, ""))?.[provider]; }
  catch { return undefined; }
}
const profileSettings = name => readJson(join(PROFILE, name, "settings.json"));

function profileExtension(name) {
  const file = `extensions/${name}/index.ts`, settings = readJson(join(PROFILE, "settings.json"));
  const ends = value => typeof value === "string" && (value === file || value.endsWith(`/${file}`));
  if (Array.isArray(settings?.extensions) && settings.extensions.some(ends)) return true;
  return (Array.isArray(settings?.packages) ? settings.packages : []).some(entry => {
    if (entry && typeof entry === "object" && Array.isArray(entry.extensions)) return entry.extensions.some(ends);
    const source = typeof entry === "string" ? entry : entry?.source;
    if (typeof source !== "string" || !source.startsWith("/")) return false;
    try { return statSync(join(source, file)).isFile(); } catch { return false; }
  });
}

const loadAccountStoreModule = () =>
  load("shared/claude-accounts.mjs").catch(() => load("claude-code/scripts/claude-accounts.mjs")).catch(() => undefined);

async function accountStore(loaded) {
  try {
    const store = loaded ?? await loadAccountStoreModule();
    if (!store) return undefined;
    const root = store.accountsRoot();
    const sources = store.slotSources(root);
    const live = sources?.find(s => s.active);
    return sources ? { store, root, sources, live, switchedAt: store.readState(root)?.switchedAt ?? 0 } : undefined;
  } catch {
    // Never fall back to the unnumbered cache during an interrupted switch.
    return { sources: [] };
  }
}

function ownReading(source, dir = CACHE) {
  const own = readJson(usagePath(source?.slot, dir));
  return source?.accountKey !== undefined && own?.account !== source.accountKey
    ? (own ? { attemptAt: own.attemptAt } : undefined) : own;
}

const usageDue = (now, at, pollMs, limits, own) =>
  (now - at >= pollMs || limits.some(l => resetTime(l?.resets_at) <= now)) && now - (num(own?.attemptAt) ?? 0) >= USAGE_ATTEMPT_MS;

const readingLifetime = (store, pollMs) =>
  (typeof store?.readingLifetimeMs === "function" ? num(store.readingLifetimeMs(pollMs)) : undefined) ?? 2 * pollMs + USAGE_ATTEMPT_MS;

/** The saved login of a slot that is not live, for the `login expired` mark. */
const savedOauth = source => typeof source?.configDir === "string"
  ? readJson(join(source.configDir, ".credentials.json"))?.claudeAiOauth : undefined;

export function slotLimits(source, now, pollMs, active = false, cacheDir = CACHE, store = undefined) {
  const slot = source?.slot, own = ownReading(source, cacheDir);
  const at = num(own?.at), limits = Array.isArray(own?.limits) ? own.limits : [];
  if (own?.loginError) {
    if (now - own.attemptAt >= Math.max(pollMs, USAGE_ATTEMPT_MS)) spawnScript(["--refresh-usage", ...(slot ? [slot] : [])]);
    const label = slot ? `Claude${slot}${active ? "*" : ""}` : "Claude";
    return { state: "error", checkedAt: own.attemptAt, account: { label, order: 900 + Number(slot ?? 0), state: "error", windows: [] } };
  }
  if (usageDue(now, at ?? -Infinity, pollMs, limits, own)) spawnScript(["--refresh-usage", ...(slot ? [slot] : [])]);
  const oauth = active || source?.keychain ? undefined : savedOauth(source);
  const markOf = readingAt => source?.keychain
    ? !active && own?.expired === true && !store.freshReading(readingAt, now, pollMs)
    : typeof store?.loginExpiredMark === "function" && store.loginExpiredMark(oauth, readingAt, now, pollMs);
  const label = slot ? `Claude${slot}${active ? "*" : ""}` : "Claude";
  const order = slot ? 900 + Number(slot) : 900;
  const alone = () => markOf(undefined)
    ? { state: "unknown", checkedAt: now, account: { label, order, state: "unknown", windows: [], expired: true } }
    : undefined;
  if (at === undefined || now - at > 24 * 3_600_000) return alone();
  const windows = limits.map(l => {
    // A `session` (5h) limit gives no window: the footer shows no 5h window.
    const name = l?.kind === "weekly_all" ? "7d"
      : l?.kind === "weekly_scoped" && typeof l.scope?.model?.display_name === "string"
        ? l.scope.model.display_name.toLowerCase().replace(/[^a-z0-9 .-]/g, "").trim().slice(0, 12) || "model"
        : undefined;
    const resetsAt = resetTime(l?.resets_at);
    if (!name || num(l.percent) === undefined || resetsAt <= now) return undefined;
    return { name, percent: Math.max(0, Math.min(100, 100 - l.percent)), unavailable: false, ...(Number.isFinite(resetsAt) ? { resetsAt } : {}) };
  }).filter(Boolean);
  if (!windows.length) return alone();
  const expired = markOf(at);
  const state = expired || now - at >= readingLifetime(store, pollMs) ? "unknown" : "ok";
  return { state, checkedAt: at, account: { label, order, state, windows, ...(expired ? { expired: true } : {}) } };
}

async function anthropicRows(now, pollMs, storeModule) {
  if (!profileExtension("anthropic-usage")) return undefined;
  const accounts = await accountStore(storeModule);
  const lifetime = readingLifetime(accounts?.store ?? storeModule, pollMs);
  if (accounts && !accounts.sources.length) return {
    state: "error", summary: "error", checkedAt: now, staleAfter: 2 * pollMs, source: "claude-code", route: { state: "unknown" },
    accounts: [{ label: "Claude", order: 900, state: "error", windows: [] }],
  };
  if (!accounts) {
    const one = slotLimits(undefined, now, pollMs, false, CACHE, storeModule);
    if (!one) return undefined;
    return {
      state: one.state, summary: one.state, checkedAt: one.checkedAt,
      staleAfter: lifetime, source: "claude-code", route: { state: "unknown" },
      accounts: [one.account],
    };
  }
  const items = accounts.sources.filter(s => meterEnabled("claude", s.slot)).map(s => slotLimits(s, now, pollMs, s.active, CACHE, accounts.store)).filter(Boolean);
  if (!items.length) return undefined;
  const rows = items.map(i => i.account).sort((a, b) => a.order - b.order);
  // Expired rows carry their own mark and do not make the group stale; keep the oldest non-expired reading's time.
  const tracked = items.filter(i => !i.account.expired).map(i => i.checkedAt);
  const checkedAt = tracked.length ? Math.min(...tracked) : 0;
  const state = rows.some(a => a.state === "error") ? "error" : rows.some(a => a.state === "ok") ? "ok" : "unknown";
  return {
    state, summary: state, checkedAt, staleAfter: lifetime,
    source: "claude-code", route: { state: "unknown" }, accounts: rows,
  };
}

/**
 * The limits of a Claude usage response: the entries of payload.limits, then five_hour and seven_day (utilization)
 * for a kind that limits does not hold. A response with only five_hour and seven_day gives two limits.
 */
export function usageLimits(payload) {
  if (!payload || typeof payload !== "object") return [];
  const limits = (Array.isArray(payload.limits) ? payload.limits : [])
    .map(l => ({ kind: l?.kind, percent: l?.percent, resets_at: l?.resets_at, scope: { model: { display_name: l?.scope?.model?.display_name } } }));
  for (const [key, kind] of [["five_hour", "session"], ["seven_day", "weekly_all"]]) {
    if (!limits.some(l => l.kind === kind) && num(payload[key]?.utilization) !== undefined) {
      limits.push({ kind, percent: payload[key].utilization, resets_at: payload[key].resets_at, scope: { model: {} } });
    }
  }
  return limits;
}

async function refreshUsage(slot) {
  mkdirSync(CACHE, { recursive: true, mode: 0o700 });
  if (slot && !meterEnabled("claude", slot)) return;
  const accounts = await accountStore();
  if (!slot && accounts) return;
  const source = accounts?.sources.find(s => s.slot === slot);
  if (slot && !source) return;
  await withLock(slot ? `usage-${slot}` : "usage", async () => {
    const previous = ownReading(source) ?? {};
    const minimum = previous.loginError ? Math.max(USAGE_ATTEMPT_MS, usageInterval(accounts?.store)) : USAGE_ATTEMPT_MS;
    if (Date.now() - (num(previous.attemptAt) ?? 0) < minimum) return;
    const claim = { ...previous, attemptAt: Date.now(), loginError: false };
    writeJson(usagePath(slot), claim);
    const { detectAnthropicCredentials } = await load("extensions/anthropic-usage/detect.ts");
    const env = source && !source.active ? { ...process.env, CLAUDE_CONFIG_DIR: source.configDir } : process.env;
    let credential, inactive = false;
    try {
      credential = detectAnthropicCredentials({ sources: ["claude-code"], env, onInactiveClaude: () => { inactive = true; } })[0];
    } catch {
      writeJson(usagePath(slot), { attemptAt: Date.now(), loginError: true, account: source?.accountKey });
      return;
    }
    // Cache the expiry result, never the login. A render must not prompt for Keychain access.
    if (source?.keychain && !source.active && inactive !== (previous.expired === true))
      writeJson(usagePath(slot), { ...claim, account: source.accountKey, expired: inactive });
    if (!credential) return;
    const response = await fetch(USAGE_URL, {
      method: "GET",
      headers: { Accept: "application/json", "anthropic-beta": "oauth-2025-04-20", Authorization: `Bearer ${credential.token}` },
      redirect: "error", signal: AbortSignal.timeout(15_000),
    });
    if (!response.ok) { void response.body?.cancel().catch(() => {}); return; }
    const limits = usageLimits(await response.json());
    if (!limits.length) return;
    writeJson(usagePath(slot), { attemptAt: Date.now(), at: Date.now(), limits, ...(source?.accountKey !== undefined ? { account: source.accountKey } : {}) });
  });
}

async function codexAccounts(writable) {
  if (!profileExtension("codex-accounts")) return undefined;
  const [{ codexAccountsSettingsPath, loadCodexAccountsSettings }, { tokenFileNoLogin }] = await Promise.all([
    load("extensions/codex-accounts/config.ts"),
    load("extensions/codex-accounts/token-file.ts"),
  ]);
  let settings;
  try { settings = loadCodexAccountsSettings(codexAccountsSettingsPath(PROFILE)); } catch { return undefined; }
  const cache = profileCache("codex-usage");
  if (codexSources) return { settings, cache, ...codexSources(settings, PROFILE, tokenFileNoLogin, cache, writable) };
  const stored = profileReading(readJson(quotaPath(cache.name)), cache);
  // No cache helper: retain the older kit's scoped display, but never write or poll without a safe merger.
  const present = settings.accounts.filter(a => codexMeterEnabled(a.provider) &&
    (a.tokenFile ? isFile(a.tokenFile) && !tokenFileNoLogin(a.tokenFile) : profileCredential(a.provider) !== undefined));
  return { settings, cache, stored, present };
}

async function codexRows(now, adapters, footer) {
  const found = await codexAccounts(!READ_ONLY && !NO_REFRESH);
  if (!found?.present.length) return undefined;
  const pollMs = Math.max(CODEX_POLL_SECONDS, footer.healthPollSeconds) * 1000;
  const { stored } = found;
  if (refreshCodexReading && quotaDue(now, stored, pollMs)) spawnScript(["--refresh-quota", "codex"]);
  const snapshot = stored?.snapshot;
  if (!snapshot || !Array.isArray(snapshot.accounts)) return undefined;
  const accounts = snapshot.accounts.filter(a => a?.login !== false && found.present.some(p => p.provider === a?.provider));
  const visible = visibleCodexReading ? visibleCodexReading({ ...snapshot, accounts }, stored.goodAt, now)
    : { ...snapshot, accounts: accounts.filter(a => a.state === "ok" || a.state === "error") };
  if (!visible.accounts.length) return undefined;
  return adapters.codexStatus(visible, now, quotaFloor(pollMs / 1000));
}

async function refreshCodex() {
  if (!refreshCodexReading) return;
  const found = await codexAccounts(true);
  if (!found?.present.length) return;
  const footer = profileSettings("ops-footer") ?? {};
  const pollMs = Math.max(CODEX_POLL_SECONDS, num(footer.healthPollSeconds) ?? 60) * 1000;
  const { cache } = found;
  // The Pi credential reader needs the selected profile before the first status import.
  process.env.PI_CODING_AGENT_DIR = PROFILE;
  await withLock(cache.name, () => refreshCodexReading(cache, found.settings, pollMs, () => load("extensions/codex-accounts/status.ts"), found));
}

async function copilotMeter() {
  if (!profileExtension("copilot-usage")) return undefined;
  const [{ copilotSettingsPath, loadCopilotSettings }, { copilotProvider }] = await Promise.all([
    load("extensions/copilot-usage/settings.ts"),
    load("extensions/copilot-usage/detect.ts"),
  ]);
  const settings = loadCopilotSettings(copilotSettingsPath(PROFILE), process.env);
  if (settings.mode === "off") return undefined;
  const detect = {
    env: process.env, sources: settings.sources, domain: settings.domain,
    readPiCredential: () => profileCredential("github-copilot"),
    readPiSettings: () => readJson(join(PROFILE, "settings.json")),
  };
  return copilotProvider(detect) ? { settings, detect } : undefined;
}

async function copilotRows(now, adapters, footer) {
  const meter = await copilotMeter();
  if (!meter) return undefined;
  const cache = profileCache("copilot-usage");
  const stored = profileReading(readJson(quotaPath(cache.name)), cache);
  if (quotaDue(now, stored, meter.settings.pollSeconds * 1000)) spawnScript(["--refresh-quota", "copilot"]);
  return stored?.snapshot ? adapters.copilotStatus(stored.snapshot, now, quotaFloor(footer.healthPollSeconds)) : undefined;
}

async function refreshCopilot() {
  const meter = await copilotMeter();
  if (!meter) return;
  const cache = profileCache("copilot-usage");
  await withLock(cache.name, async () => {
    const previous = profileReading(readJson(quotaPath(cache.name)), cache) ?? {};
    if (!quotaDue(Date.now(), previous, meter.settings.pollSeconds * 1000)) return;
    writeJson(quotaPath(cache.name), { ...previous, profileKey: cache.key, attemptAt: Date.now() });
    const { createCopilotStatus } = await load("extensions/copilot-usage/status.ts");
    const snapshot = await createCopilotStatus({ settings: () => meter.settings, detect: () => meter.detect, emit: () => {} }).refresh(true);
    writeJson(quotaPath(cache.name), { profileKey: cache.key, attemptAt: Date.now(), at: Date.now(), snapshot });
  });
}

async function antigravityRows(now, adapters, footer) {
  if (!profileExtension("ops-footer")) return undefined;
  const ag = await load("extensions/ops-footer/antigravity.ts");
  const setting = profileSettings("ops-footer")?.antigravityUsage;
  const usage = setting === "on" || setting === "off" ? setting : "auto";
  if (usage === "off" || !ag.agyCommand(process.env)) return undefined;
  const signedIn = ag.antigravitySignInMtime(HOME);
  if (usage === "auto" && signedIn === undefined) return undefined;
  const stored = readJson(ag.antigravityReadingPath(process.env)) ?? {};
  const backoffAt = num(stored.backoffAt), backoffUntil = num(stored.backoffUntil);
  if (backoffAt !== undefined && backoffUntil !== undefined && backoffAt <= now && now < backoffUntil
    && backoffUntil - backoffAt <= ag.ANTIGRAVITY_BACKOFF_MS && !(signedIn !== undefined && signedIn > backoffAt)) return undefined;
  if (quotaDue(now, stored, ag.ANTIGRAVITY_POLL_MS + 2000)) spawnScript(["--refresh-quota", "antigravity"]);
  const at = num(stored.at);
  if (at === undefined || at > now) return undefined;
  const windows = list => (Array.isArray(list) ? list.slice(0, 2) : []).flatMap(w => {
    const percent = num(w?.percent);
    return (w?.name === "5h" || w?.name === "7d") && percent !== undefined && percent >= 0 && percent <= 100
      ? [{ name: w.name, percent, unavailable: false, resetsAt: num(w.resetsAt) }] : [];
  });
  const other = (Array.isArray(stored.other) ? stored.other.slice(0, 8) : []).flatMap(g =>
    typeof g?.name === "string" && /^[A-Za-z0-9][A-Za-z0-9 .,&()+-]{0,47}$/.test(g.name) && /(?:^|\s)models$/i.test(g.name)
      ? [{ name: g.name, windows: windows(g.windows) }] : []);
  return adapters.antigravityStatus({ kind: "reading", at, reading: { windows: windows(stored.windows), other } }, quotaFloor(footer.healthPollSeconds));
}

async function refreshAntigravity() {
  if (!profileExtension("ops-footer")) return;
  const ag = await load("extensions/ops-footer/antigravity.ts");
  const setting = profileSettings("ops-footer")?.antigravityUsage;
  if (setting === "off") return;
  await withLock("antigravity-usage", () => ag.checkAntigravity(undefined, { usage: setting === "on" ? "on" : "auto" }));
}

async function okknowRow(now) {
  const { okknowCommand, OKKNOW_CACHE_MS } = await load("extensions/ops-footer/okknow.ts");
  if (!okknowCommand()) return undefined;
  const stored = readJson(quotaPath("okknow"));
  if (quotaDue(now, stored, OKKNOW_CACHE_MS)) spawnScript(["--refresh-quota", "okknow"]);
  return typeof stored?.state === "string" ? { running: [], state: stored.state } : undefined;
}

async function refreshOkknow() {
  const { checkOkknow, OKKNOW_CACHE_MS } = await load("extensions/ops-footer/okknow.ts");
  await withLock("okknow", async () => {
    const previous = readJson(quotaPath("okknow")) ?? {};
    if (!quotaDue(Date.now(), previous, OKKNOW_CACHE_MS)) return;
    writeJson(quotaPath("okknow"), { ...previous, attemptAt: Date.now() });
    const state = await checkOkknow();
    writeJson(quotaPath("okknow"), { attemptAt: Date.now(), at: Date.now(), ...(state ? { state } : {}) });
  });
}

async function servrRow(now, showServr) {
  if (showServr === false) return undefined;
  const { servrCommand, SERVR_CACHE_MS } = await load("extensions/ops-footer/servr.ts");
  if (!servrCommand()) return undefined;
  const stored = readJson(quotaPath("servr"));
  if (quotaDue(now, stored, SERVR_CACHE_MS)) spawnScript(["--refresh-quota", "servr"]);
  return stored?.server && typeof stored.server.state === "string" ? stored.server : undefined;
}

async function refreshServr() {
  const { checkServr, SERVR_CACHE_MS } = await load("extensions/ops-footer/servr.ts");
  await withLock("servr", async () => {
    const previous = readJson(quotaPath("servr")) ?? {};
    if (!quotaDue(Date.now(), previous, SERVR_CACHE_MS)) return;
    writeJson(quotaPath("servr"), { ...previous, attemptAt: Date.now() });
    const server = await checkServr();
    writeJson(quotaPath("servr"), { attemptAt: Date.now(), at: Date.now(), ...(server ? { server } : {}) });
  });
}

async function refreshQuota(meter) {
  mkdirSync(CACHE, { recursive: true, mode: 0o700 });
  removeOldTemporaries(Date.now());
  if (meter === "codex") await refreshCodex();
  else if (meter === "copilot") await refreshCopilot();
  else if (meter === "antigravity") await refreshAntigravity();
  else if (meter === "okknow") await refreshOkknow();
  else if (meter === "servr") await refreshServr();
  else if (meter === "health") await refreshHealth();
}

/** The OK and OV health URLs of the merged footer settings. */
const healthTargets = settings => Object.entries(settings.healthUrls ?? {}).filter(([source, url]) =>
  ["OK", "OV"].includes(source) && typeof url === "string" && /^https?:\/\//.test(url));

/** The health rows from health.json only; a missing or stale reading starts one background refresh. */
function healthChecks(settings, now) {
  const urls = healthTargets(settings);
  if (!urls.length) return [];
  const cached = readJson(join(CACHE, "health.json")) ?? {};
  const period = settings.healthPollSeconds * 1000;
  const fresh = ([source, url]) => cached[source]?.url === url && num(cached[source].at) !== undefined
    && now - cached[source].at < period;
  if (!urls.every(fresh)) spawnScript(["--refresh-quota", "health"]);
  return urls.map(([source, url]) => cached[source]?.url === url && num(cached[source].at) !== undefined
    ? { source, state: cached[source].state, summary: cached[source].summary, checkedAt: cached[source].at,
      staleAfter: 2 * period + 33_000 }
    : { source, state: "unknown", summary: "checking", checkedAt: now, staleAfter: 2 * period + 33_000 });
}

async function refreshHealth() {
  const settings = footerSettings();
  const urls = healthTargets(settings);
  if (!urls.length) return;
  await withLock("health", async () => {
    const path = join(CACHE, "health.json");
    const cached = readJson(path) ?? {};
    const period = settings.healthPollSeconds * 1000, timeout = settings.healthTimeoutMs;
    let changed = false;
    await Promise.all(urls.map(async ([source, url]) => {
      if (cached[source]?.url === url && Date.now() - cached[source].at < period) return;
      let state = "error", summary = "unavailable";
      try {
        const response = await fetch(url, { signal: AbortSignal.timeout(timeout), redirect: "error" });
        void response.body?.cancel().catch(() => {});
        if (response.ok) { state = "ok"; summary = "ok"; } else summary = `HTTP ${response.status}`;
      } catch { /* unreachable */ }
      cached[source] = { url, state, summary, at: Date.now() };
      changed = true;
    }));
    if (changed) writeJson(path, cached);
  });
}

function agyOpenVikingEnabled() {
  const hooks = readJson(join(GEMINI_CONFIG, "hooks.json"));
  return Boolean(hooks?.openviking && typeof hooks.openviking === "object");
}

export function openVikingMemory(sessionId, now, agyStateDir = AGY_OV_STATE, ovState = OV_STATE) {
  const memory = { running: [] };
  // No session id: no cursor matches (an empty id would match the cursors of other sessions).
  if (typeof sessionId !== "string" || !sessionId) return memory;
  const events = [];
  const agyStatePath = join(agyStateDir, `${safeId(sessionId)}.json`);
  const agyState = readJson(agyStatePath);
  if (agyState && num(agyState.sentStep) !== undefined) {
    let ts;
    try { ts = statSync(agyStatePath).mtimeMs; } catch { ts = undefined; }
    if (ts !== undefined) events.push({ ts, last: agyState.committedStep === agyState.sentStep ? "commit" : "capture", failed: false });
  }
  const recent = entry => entry && (entry.cc_session_id === sessionId || entry.session_id === `agy-${safeId(sessionId)}`)
    && num(entry.ts) !== undefined && now - entry.ts < 30 * 60_000;
  const capture = readJson(join(ovState, "last-capture.json"));
  const recall = readJson(join(ovState, "last-recall.json"));
  if (recent(recall) && recall.count > 0) events.push({ ts: recall.ts, last: "recall", failed: false });
  if (capture && (capture.cc_session_id === sessionId || capture.session_id === `agy-${safeId(sessionId)}`)) {
    if (num(capture.pending_tokens) !== undefined && num(capture.commit_threshold) !== undefined) {
      memory.pendingTokens = capture.pending_tokens;
      memory.threshold = capture.commit_threshold;
    } else if (num(capture.commit_count) !== undefined) {
      memory.added = capture.commit_count;
    }
    if (recent(capture)) events.push({ ts: capture.ts, last: "capture", failed: capture.turns_failed > 0 });
  }
  const latest = events.sort((a, b) => b.ts - a.ts)[0];
  if (latest) { memory.last = latest.last; memory.failed = latest.failed; }
  return memory;
}

const LIGHT_INKS = { text: "88;94;108", muted: "112;118;132", dim: "140;145;158", accent: "140;84;196", success: "0;138;98", warning: "176;116;0", error: "208;62;52" };
function footerPaint(theme, ansiPaint, plainPaint) {
  if (!COLOR) return plainPaint;
  if (theme !== "light") return ansiPaint;
  return { ...ansiPaint, fg: (kind, text) => `\x1b[38;2;${LIGHT_INKS[kind] ?? LIGHT_INKS.text}m${text}\x1b[39m` };
}

function loadMode(value) {
  const env = process.env.TENANTEXT_ANTHROPIC_USAGE;
  if (env === "auto" || env === "on" || env === "off") return env;
  return value?.mode === "auto" || value?.mode === "on" || value?.mode === "off" ? value.mode : "auto";
}

export function currentWindowUsed(window, scan) {
  const size = num(window.context_window_size);
  const cu = window.current_usage;
  if (cu && typeof cu === "object") {
    const fields = [cu.input_tokens, cu.cache_read_input_tokens, cu.cache_creation_input_tokens].map(num);
    // A measured 0 is a reading; only absent fields fall through.
    if (fields.some(value => value !== undefined)) return fields.reduce((total, value) => total + (value ?? 0), 0);
  }
  if (num(window.used_percentage) !== undefined && size !== undefined && size > 0) {
    return Math.round(window.used_percentage / 100 * size);
  }
  // total_input_tokens is the sum of the session, not the fill of the window: never a fallback here.
  return num(scan.lastInputTokens);
}

/** The healthUrls of ~/.pi/agent/ops-footer/settings.json, with the entries of the profile footer settings on top. */
export function mergeHealthUrls(globalFooter, profileFooter) {
  const urls = value => value && typeof value === "object" && !Array.isArray(value) ? value : {};
  return { ...urls(globalFooter?.healthUrls), ...urls(profileFooter?.healthUrls) };
}

const clamp = (value, low, high, fallback) =>
  num(value) === undefined ? fallback : Math.max(low, Math.min(high, Math.floor(value)));

/** The zone name when the runtime knows it, as `validTimeZone` of ops-footer/settings.ts; else `undefined` (the system zone). */
function validTimeZone(value) {
  if (typeof value !== "string" || !value.trim() || value.length > 64) return undefined;
  try { return new Intl.DateTimeFormat("en-US", { timeZone: value.trim() }).resolvedOptions().timeZone; } catch { return undefined; }
}

/**
 * The footer settings of the render and of the health refresh: ~/.pi/agent, then the profile. `timeZone` is the value of the
 * profile, else of ~/.pi/agent; an unknown name of the file that sets it gives the system zone, as in Pi.
 */
export function footerSettings(profile = PROFILE, home = HOME) {
  const footer = readJson(join(home, ".pi", "agent", "ops-footer", "settings.json")) ?? {};
  const profileFooter = readJson(join(profile, "ops-footer", "settings.json")) ?? {};
  const timeZone = validTimeZone(profileFooter.timeZone !== undefined ? profileFooter.timeZone : footer.timeZone);
  return {
    ...(timeZone ? { timeZone } : {}),
    enabled: true, placement: "belowEditor",
    maximumRows: clamp(profileFooter.maximumRows ?? footer.maximumRows, 3, 12, 8), minimumRows: 1,
    healthPollSeconds: clamp(footer.healthPollSeconds, 10, 3600, 60),
    healthTimeoutMs: clamp(footer.healthTimeoutMs, 100, 10000, 2000),
    gitCacheMs: 1000, gitIdlePollSeconds: 15,
    showHealthyServices: footer.showHealthyServices === true,
    showUnavailableOptionalSources: footer.showUnavailableOptionalSources === true,
    showServr: profileFooter.showServr ?? footer.showServr,
    quotaPollSeconds: clamp(profileFooter.healthPollSeconds, 10, 3600, 60),
    healthUrls: mergeHealthUrls(footer, profileFooter),
  };
}

// --- Compose ----------------------------------------------------------------------------------------------------

/**
 * The fields of the status-line input that the rows use. The status line keeps them in its session cache, so the report
 * mode can show the last state of a session; no other field of the input is stored.
 */
export function sessionInput(input) {
  const pick = (value, keys) => value && typeof value === "object" && !Array.isArray(value)
    ? Object.fromEntries(keys.filter(key => value[key] !== undefined && (typeof value[key] !== "object" || value[key] === null)).map(key => [key, value[key]]))
    : undefined;
  const window = pick(input.context_window, ["context_window_size", "used_percentage", "total_input_tokens", "total_output_tokens"]);
  const usage = pick(input.context_window?.current_usage, ["input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"]);
  const out = {
    session_id: input.session_id, conversation_id: input.conversation_id, transcript_path: input.transcript_path,
    workspace: pick(input.workspace, ["current_dir", "project_dir"]), cwd: input.cwd,
    model: pick(input.model, ["id", "display_name", "effort"]),
    effort: typeof input.effort === "string" ? input.effort : pick(input.effort, ["level"]), effort_level: input.effort_level,
    thinking: pick(input.thinking, ["enabled"]),
    context_window: window || usage ? { ...window, ...(usage ? { current_usage: usage } : {}) } : undefined,
    cost: pick(input.cost, ["total_duration_ms", "total_cost_usd", "total_usd"]),
    agent_state: input.agent_state, session_name: input.session_name, terminal_width: input.terminal_width,
  };
  return Object.fromEntries(Object.entries(out).filter(([, value]) => value !== undefined));
}

/** The modules of tenantext that the rows and the report use. */
const footerModules = () => Promise.all([
  load("extensions/ops-footer/layouts/index.ts"),
  load("extensions/ops-footer/paint.ts"),
  load("extensions/ops-footer/render.ts"),
  load("extensions/context-meter/snapshot.ts"),
  load("extensions/ops-footer/git.ts"),
  load("extensions/ops-footer/adapters.ts"),
]);

/** The data of the rows from the input: the same for the status line and the report. */
async function collect(input, now, modules, cache) {
  const [, , , { snapshot, contextState }, { GitAdapter }, adapters] = modules;
  if (!READ_ONLY) try { mkdirSync(CACHE, { recursive: true, mode: 0o700 }); } catch { /* a read-only sandbox */ }

  const { showServr, quotaPollSeconds, ...settings } = footerSettings();
  const quotaFooter = { healthPollSeconds: quotaPollSeconds };
  const meterFile = readJson(join(PROFILE, "context-meter", "settings.json"))
    ?? readJson(join(PI_AGENT, "context-meter", "settings.json")) ?? {};
  const meter = {
    enabled: true,
    preparePercent: num(meterFile.preparePercent) ?? 60,
    transitionPercent: num(meterFile.transitionPercent) ?? 75,
    criticalPercent: num(meterFile.criticalPercent) ?? 90,
    systemPromptWarningTokens: Number(process.env.PI_FOOTER_SYS_WARN) || 60_000,
  };
  cache.scan = typeof input.transcript_path === "string" && input.transcript_path
    ? scanTranscript(transcriptPath(input.transcript_path), cache.scan) : freshScan("");
  const scan = cache.scan;

  const cwd = input.workspace?.current_dir || input.cwd || process.cwd();
  const startedIn = input.workspace?.project_dir || cwd;
  const quiet = promise => promise.catch(error => { if (process.env.PI_FOOTER_DEBUG) console.error(error); return undefined; });

  const claudeOff = loadMode(profileSettings("anthropic-usage")) === "off";
  const integrations = healthChecks(settings, now);
  const [git, limits, copilot, antigravity, ok, servr, storeModule] = await Promise.all([
    new GitAdapter(1500, 1000).refresh(cwd, true),
    quiet(codexRows(now, adapters, quotaFooter)),
    quiet(copilotRows(now, adapters, quotaFooter)),
    quiet(antigravityRows(now, adapters, quotaFooter)),
    quiet(okknowRow(now)),
    quiet(servrRow(now, showServr)),
    claudeOff ? undefined : loadAccountStoreModule(),
  ]);
  const usagePollMs = usageInterval(storeModule);
  const anthropic = claudeOff ? undefined : await quiet(anthropicRows(now, usagePollMs, storeModule));

  const window = input.context_window ?? {};
  const used = currentWindowUsed(window, scan);
  const modelId = String(input.model?.id ?? input.model?.display_name ?? scan.model ?? "agy");
  const estimates = { sys: scan.sys ?? 0, ...scan.estimates };
  const snap = snapshot(`antigravity/${modelId}`, used, num(window.context_window_size) || undefined, scan.sys ?? undefined, estimates, meter);
  const state = contextState(snap, meter);
  const context = { state: () => state, render: () => [], report: () => contextReport(snap, meter), subscribe: () => () => {}, dispose() {} };

  const memory = {};
  if (integrations.some(s => s.source === "OV") || agyOpenVikingEnabled()) {
    memory.ov = openVikingMemory(input.session_id ?? input.conversation_id, now);
    const extraction = (await load("extensions/ops-footer/extraction.ts")).extractionAlarm(now);
    if (extraction) memory.ov.extraction = extraction;
  }
  if (ok) memory.ok = ok;
  if (servr) memory.servr = servr;

  const startedAt = num(input.cost?.total_duration_ms) !== undefined
    ? now - num(input.cost.total_duration_ms)
    : (scan.startedAt ?? now);

  const data = {
    session: {
      state: mapAgentState(input.agent_state, scan.state),
      provider: "antigravity",
      model: modelId,
      thinking: inferEffort(input, modelId),
      cwd, startedIn, hostname: hostname(), remote: Boolean(process.env.SSH_CONNECTION),
      session: input.session_name || "unnamed",
      startedAt,
      input: num(window.total_input_tokens) ?? scan.totals.input,
      output: num(window.total_output_tokens) ?? scan.totals.output,
      cacheRead: scan.totals.cacheRead,
      cacheWrite: scan.totals.cacheWrite,
      cost: num(input.cost?.total_cost_usd) ?? num(input.cost?.total_usd) ?? 0,
      tools: scan.tools,
      pending: false,
    },
    git, limits, copilot, antigravity, anthropic,
    integrations, extensionStatuses: 0, conflict: false,
    ...(Object.keys(memory).length ? { memory } : {}),
  };
  return { data, context, settings };
}

/** The context lines of the report: the agy form of the context-meter report. */
export function contextReport(snap, meter) {
  const next = snap.percent === undefined ? undefined
    : [meter.preparePercent, meter.transitionPercent, meter.criticalPercent].find(n => n > snap.percent);
  return [
    `Model: ${snap.model}`,
    `Context window: ${snap.window ?? "unknown"} tokens`,
    `Current context: ${snap.used ?? "unknown"} tokens (${snap.percent === undefined ? "?" : Math.floor(snap.percent * 100) / 100}%)`,
    `Stage: ${snap.stage}; next threshold: ${next === undefined ? "none or unknown" : `${next}%`}`,
    `System prompt: ${snap.system ?? "unknown"} estimated tokens (from the agy transcript).`,
    `Source estimates: ${Object.entries(snap.estimates).map(([key, value]) => `${key}=${value}`).join(", ")}.`,
  ].join("\n");
}

/**
 * The watch line: the running waits of `ask.py` and `watch.py` of the herdr skill in the pane of this session, for
 * example `watch: tenant-pi/worker1 12m`, else undefined. agy gives its status line its own environment, so
 * HC_TERMINAL_ID and HERDR_PANE_ID name the pane; the folder key is the one of watch_dir in the skill's _common.py.
 * One readdir. Only a regular file whose JSON object names its own process ID and a start is a record: a record whose
 * process is gone, or that is far past its timeout, is removed; every other entry is skipped and stays.
 */
export function watchLine(env = process.env, now = Date.now()) {
  const ids = [env.HC_TERMINAL_ID || "", env.HERDR_PANE_ID || ""];
  if (!ids[0] && !ids[1]) return undefined;
  const state = env.HERDR_SKILL_STATE_DIR || join(env.XDG_STATE_HOME || join(HOME, ".local", "state"), "herdr-skill");
  const folder = join(state, "watches", ids.map(id => id.replace(/[^A-Za-z0-9_-]/g, "_")).join("+"));
  let names = [];
  try { names = readdirSync(folder).filter(name => /^\d+\.json$/.test(name)); } catch { return undefined; }
  const alive = pid => { try { process.kill(pid, 0); return true; } catch (error) { return error?.code === "EPERM"; } };
  const watches = [];
  for (const name of names) {
    const path = join(folder, name);
    const record = (() => { try { return lstatSync(path).isFile() ? readJson(path) : undefined; } catch { return undefined; } })();
    const pid = Number(name.slice(0, -5));
    const started = num(record?.started);
    const timeout = num(record?.timeout);
    if (record?.pid !== pid || started === undefined) continue; // Not a record of the skill: never shown, never removed.
    if (!alive(pid) || (timeout !== undefined && now / 1000 > started + timeout + 600)) {
      try { unlinkSync(path); } catch { /* Another run removed it. */ }
      continue;
    }
    const shown = typeof record.name === "string" ? record.name : typeof record.target === "string" ? record.target : "?";
    // eslint-disable-next-line no-control-regex
    watches.push({ name: shown.replace(/[\x00-\x1f\x7f-\x9f]/g, "").slice(0, 40), seconds: Math.max(0, now / 1000 - started) });
  }
  if (!watches.length) return undefined;
  const age = s => s < 60 ? `${Math.floor(s)}s` : s < 3600 ? `${Math.floor(s / 60)}m` : `${Math.floor(s / 3600)}h${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}m`;
  watches.sort((a, b) => b.seconds - a.seconds);
  return `watch: ${watches.length > 3 ? `${watches.length} running, longest ${age(watches[0].seconds)}` : watches.map(w => `${w.name} ${age(w.seconds)}`).join(" · ")}`;
}

/** The rows of a full run, or the plain line when it fails. `run` is the job of statusLine; its rows go to the cache. */
async function fullRun(raw, run) {
  try { return await main(raw, run) || fallbackLine(raw); }
  catch (error) {
    if (process.env.PI_FOOTER_DEBUG) console.error(error);
    const rows = fallbackLine(raw);
    if (run) try { // The limit counts for a failed run too.
      const path = `${sessionBase(JSON.parse(raw))}.json`, stored = readJson(path);
      const cache = stored?.version === CACHE_VERSION ? stored : { version: CACHE_VERSION, scan: null, alerts: {} };
      saveSession(path, cache, run, rows);
    } catch { /* optional */ }
    return rows;
  }
}

async function main(raw, run) {
  const input = raw.trim() ? JSON.parse(raw) : {};
  const now = Date.now();
  const modules = await footerModules();
  const [{ layouts, defaultLayout }, { ansiPaint, plainPaint }, { alertKeys, ALERT_DECAY_MS }] = modules;

  const cachePath = `${sessionBase(input)}.json`;
  const stored = readJson(cachePath);
  const cache = stored?.version === CACHE_VERSION ? stored : { version: CACHE_VERSION, scan: null, alerts: {} };
  const { data, context, settings } = await collect(input, now, modules, cache);
  cache.input = sessionInput(input);
  cache.inputAt = now;

  const keys = alertKeys(data, context, settings, now);
  cache.alerts = Object.fromEntries(keys.map(key => [key, cache.alerts?.[key] ?? now]));
  const aged = key => now - (cache.alerts[key] ?? now) >= ALERT_DECAY_MS;

  const paint = footerPaint(themeOf(input), ansiPaint, plainPaint);
  const width = run?.width ?? rowWidth(input);
  const { above, below } = layouts[defaultLayout](data, context, settings, width, paint, now, aged);
  let watch;
  try { // The watch row is optional: a failure gives no row and keeps the other rows.
    const line = watchLine(process.env, now);
    if (line) watch = paint.fg("accent", (await load("extensions/ops-footer/widgets.ts")).fit(line, width));
  } catch { watch = undefined; }
  let goal;
  try { // The goal row is optional in the same way. It is the first row, at the right, next to the input box above it.
    const row = cache.scan?.goal
      ? (await load("extensions/goal/line.ts")).goalLine("active", cache.scan.goal.at, now)
      : await (await load("shared/goal-row.ts")).carriedRow(process.env, now, {
        list: async dir => readdirSync(dir, { withFileTypes: true }).map(entry => ({ name: entry.name, isFile: entry.isFile(),
          size: statSync(join(dir, entry.name), { throwIfNoEntry: false })?.size ?? Infinity })),
        read: async path => readFileSync(path, "utf8"),
      });
    if (row) {
      const { fit, justify } = await load("extensions/ops-footer/widgets.ts");
      const text = paint.fg("accent", fit(row, width));
      goal = justify("", text, width) ?? text;
    }
  } catch { goal = undefined; }
  let handoff;
  try { // The handoff row is optional in the same way. Outside the Herdr app nothing loads.
    // hc starts only here: slow work of this process would use up its time. It answers in a few milliseconds.
    const limit = process.env.HC_TERMINAL_ID ? await (await load("extensions/goal/limit.ts")).rowLimit(HC_WAIT_MS) : undefined;
    if (limit) {
      // The transcript and the count of the Stop hook that gives the order (hooks/goal-carry.mjs), read anew on each run.
      const { agyTokens, agyTranscript } = await load("extensions/goal/carry.ts");
      const path = agyTranscript({ transcriptPath: input.transcript_path, conversationId: input.conversation_id ?? input.session_id });
      const { fit, justify } = await load("extensions/ops-footer/widgets.ts");
      const row = (await load("shared/handoff-row.ts")).handoffRow(limit, agyTokens(transcriptTail(path)));
      const text = paint.fg(row.tone, fit(row.text, width));
      handoff = justify("", text, width) ?? text;
    }
  } catch { handoff = undefined; }
  const rows = [...(goal ? [goal] : []), ...(handoff ? [handoff] : []), ...above, ...below, ...(watch ? [watch] : [])].join("\n");
  saveSession(cachePath, cache, run, rows);
  if (now % 100 === 0) {
    try {
      for (const name of readdirSync(CACHE)) {
        if (!name.startsWith("agy-session-")) continue;
        try { if (now - statSync(join(CACHE, name)).mtimeMs > 14 * 86_400_000) rmSync(join(CACHE, name)); } catch { /* ignore */ }
      }
    } catch { /* ignore */ }
  }
  return rows;
}

/** The row width that the environment or the input gives, else undefined. */
function knownWidth(input) {
  if (Number(process.env.PI_FOOTER_WIDTH) > 0) return Number(process.env.PI_FOOTER_WIDTH);
  return num(input.terminal_width) > 0 ? Math.max(20, num(input.terminal_width) - 2) : undefined;
}
function rowWidth(input) {
  const margin = process.env.PI_FOOTER_MARGIN !== undefined ? Number(process.env.PI_FOOTER_MARGIN) || 0 : 4;
  return knownWidth(input) ?? Math.max(20, terminalColumns() - margin);
}

/**
 * The newest session cache of the status line whose folder is cwd: the last status-line input of the agy session in
 * that folder. undefined when no status line of agy ran there.
 */
export function lastSession(cwd = process.cwd(), cacheDir = CACHE) {
  const real = realOrResolved(cwd);
  let names = [];
  try { names = readdirSync(cacheDir).filter(name => /^agy-session-.*\.json$/.test(name)); } catch { return undefined; }
  let best;
  for (const name of names) {
    const path = join(cacheDir, name);
    const stored = readJson(path);
    const input = stored?.version === CACHE_VERSION && stored.input && typeof stored.input === "object" ? stored.input : undefined;
    const at = num(stored?.inputAt);
    const folder = input?.workspace?.current_dir || input?.cwd;
    if (!input || at === undefined || typeof folder !== "string" || realOrResolved(folder) !== real) continue;
    if (!best || at > best.at) best = { at, input, scan: stored.scan ?? null };
  }
  return best;
}

// The lines of the Pi report that are false for agy, with the agy text in their place ("" drops the line).
const PI_ONLY_LINES = new Map([
  ["Footer ownership: ops-footer when enabled; Pi default when disabled.",
    "Footer: the statusLine key of ~/.gemini/antigravity-cli/settings.json runs this script. install.sh sets it. In --with, "
    + "name agy and each other module and AWS row that you use: the run removes the agy parts of a module that you leave out, and turns off an AWS row that you leave out."],
  ["Retry backoff has no public extension event. The state stays working until agent_settled.", ""],
  ["ANTHROPIC not detected (see /anthropic-usage)", "ANTHROPIC not detected (no Claude reading of the Pi profile)"],
  ["COPILOT not detected (see /copilot-usage)", "COPILOT not detected (no Copilot reading of the Pi profile)"],
]);

/**
 * The text of /ops-footer report for agy: detailedReport of the Pi footer with the data of the status line. The session
 * lines come from the last status-line run of agy in this folder; with none, they say that they need a live session.
 * Reads only: no refresh run, no cache write, no standard input.
 */
export async function report(now = Date.now(), cwd = process.cwd()) {
  const previous = READ_ONLY;
  READ_ONLY = true;
  try {
    const modules = await footerModules();
    const [, , { detailedReport }] = modules;
    const last = lastSession(cwd);
    const input = last ? { ...last.input } : {};
    if (last && num(input.cost?.total_duration_ms) !== undefined) {
      input.cost = { ...input.cost, total_duration_ms: input.cost.total_duration_ms + Math.max(0, now - last.at) };
    }
    const cache = { scan: last?.scan ?? null };
    const { data, context, settings } = await collect(input, now, modules, cache);
    const id = String(input.session_id || input.conversation_id || "unknown");
    const head = last
      ? `agy session lines: from the last status line of session ${id} in this folder, ${Math.max(0, Math.round((now - last.at) / 1000))}s ago.`
      : "agy session lines: no status line of agy ran in this folder. The model, token, cost, context and OpenViking session lines need a live agy session with the kit status line.";
    const body = detailedReport(data, context, now, last ? { settings, width: rowWidth(input) } : undefined, settings.timeZone)
      .split("\n").map(line => PI_ONLY_LINES.has(line) ? PI_ONLY_LINES.get(line) : line).filter(Boolean).join("\n");
    return `${head}\n${body}\n`;
  } finally {
    READ_ONLY = previous;
  }
}

async function cli(argv) {
  for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"]) {
    process.on(signal, () => process.exit(128 + ({ SIGHUP: 1, SIGINT: 2, SIGTERM: 15 })[signal]));
  }
  const at = flag => argv.indexOf(flag);
  if (at("--report") < 0 && at("--refresh-quota") >= 0) {
    try { await refreshQuota(argv[at("--refresh-quota") + 1]); } catch (error) { if (process.env.PI_FOOTER_DEBUG) console.error(error); }
    process.exit(0);
  }
  if (at("--report") < 0 && at("--refresh-usage") >= 0) {
    const slot = argv[at("--refresh-usage") + 1];
    try { await refreshUsage(slot && /^[0-9]$/.test(slot) ? slot : undefined); }
    catch (error) { if (process.env.PI_FOOTER_DEBUG) console.error(error); }
    process.exit(0);
  }
  if (at("--report") >= 0) {
    // No standard input: the report needs none, and agy runs the command with no status-line JSON.
    try { process.stdout.write(await report()); }
    catch (error) {
      if (process.env.PI_FOOTER_DEBUG) console.error(error);
      process.stdout.write("agy ops-footer report: the footer code of tenantext did not load.\n");
    }
    process.exit(0);
  }
  if (at("--render") >= 0) {
    // The full run that statusLine started: it saves the rows, ends its claim and prints for a call that still waits.
    process.stdout.on("error", () => {});
    setTimeout(() => process.exit(0), RUN_LIFE_MS);
    let text = "";
    try {
      const run = JSON.parse(readFileSync(0, "utf8")), claim = readJson(run.claim);
      // Take the claim over from the call. When it names another run by now, this one is not needed.
      if (claim?.pid === run.caller && claim.at === run.at) {
        writeJson(run.claim, { pid: process.pid, at: run.at });
        text = await fullRun(run.raw, run);
      }
    } catch (error) { if (process.env.PI_FOOTER_DEBUG) console.error(error); }
    await new Promise(done => process.stdout.write(text, done));
    process.exit(0);
  }
  process.stdout.write(await fullRun(RAW));
}

if (entry === SELF) await cli(process.argv.slice(2));
