#!/usr/bin/env node
/**
 * Claude Code status line: the tenantext Pi operations footer, layout v4.
 *
 * This script draws nothing itself. It builds the footer's DashboardSnapshot from the Claude Code
 * status line JSON (stdin), the session transcript, Git, and local health checks, and gives it to
 * the Pi footer's own render code in tenant-pi (packages/tenantext/extensions/ops-footer).
 *
 * Rows: model and usage, directory and agent state, context bar, the quota rows of the Pi footer of one Pi profile
 * (one row per provider family: Codex accounts, Claude, Copilot, Google AI Ultra with Antigravity, OpenRouter; one row for each Claude account) with OpenViking status, then services with a problem. Rows that Pi
 * fills from Pi-only sources (LLM Wiki, MCP, work queue) have no source here and stay absent. The waits of `ask.py` and
 * `watch.py` of the herdr skill are a row of the kit panel above the prompt (claude-code/hooks/panel.tsx), not of this script.
 *
 * Quota rows of the Pi profile: PI_FOOTER_PROFILE when set; else ~/.pi/profiles/tenant-pi when it is a folder; else
 * ~/.pi/profiles/tenant-pi-full (the folder of an older install), else ~/.pi/profiles/main. PI_CODING_AGENT_DIR does not select it. A meter gets a
 * row only when that profile loads its extension (<profile>/settings.json `packages`), is logged in for it and has the meter on,
 * by the decision of the Pi extension. A meter with no
 * login, or turned off, gets no row, no placeholder and no request. This script never starts a login and never writes
 * a login file.
 *   Codex       <profile>/codex-accounts/settings.json; an account with a `tokenFile` needs that file with a token
 *               (tenantext codex-accounts/status.ts `presentAccounts`, token-file.ts `tokenFileNoLogin`), an account
 *               without one needs its key in <profile>/auth.json. Shared reading: codex-usage.json, one collection of
 *               every account per 300 s (PI_FOOTER_CODEX_POLL, or `healthPollSeconds` of <profile>/ops-footer/settings.json when that is longer).
 *   Copilot     <profile>/copilot-usage/settings.json `mode` not `off`, and a Copilot provider of the profile
 *               (copilot-usage/detect.ts `copilotProvider`: the `github-copilot` key of <profile>/auth.json, the
 *               COPILOT_GITHUB_TOKEN variable, or a github-copilot default provider or model). Shared reading:
 *               copilot-usage.json, one probe per `pollSeconds` of that file.
 *   Google      the profile loads google-ultra-usage, its `enabled` is not false, and `dpopKey.x` and `dpopKey.y` of the
 *               `google-ai-ultra` key of <profile>/auth.json name the shared reading google-ultra-<id>.json of that login.
 *               Only a Pi footer writes it; this script reads it and asks nothing.
 *   Antigravity <profile>/ops-footer/settings.json `antigravityUsage` not `off`, `agy` on the PATH and, in `auto`, its
 *               sign-in file. Shared reading: antigravity-usage.json, the file of the Pi footer, with its claim rules.
 *   OpenRouter  <profile>/ops-footer/settings.json `openrouterUsage` set to `auto` (the full edition default), and OPENROUTER_API_KEY in the environment
 *               (the Pi footer can also take the key of the Pi `openrouter` provider; this script reads no login file for it).
 *               Shared reading: openrouter-usage.json, the file of the Pi footer, with its claim rules.
 *   Claude      the logic below; <profile>/anthropic-usage/settings.json `mode` `off` removes the row.
 * The foreground run never asks an endpoint: an old reading starts one background run of this script
 * (`--refresh-quota <meter>`). That run takes a lock (the shared directory lock for Codex, else <meter>.lock) and claims the reading with
 * `attemptAt`, so one process of the host asks an endpoint in one poll period. An old reading shows `stale`, as in Pi.
 * The row budget `maximumRows` comes from the profile's footer settings too, so the same rows fit. The time zone of the
 * shown times is `timeZone` of the profile's footer settings, else of ~/.pi/agent/ops-footer/settings.json, else the system zone
 * (an unknown name in the file that sets it gives the system zone, as in Pi).
 *
 * Claude quota chips: `7d` comes from the status line JSON; the footer shows no `5h` window. A model-scoped weekly limit
 * (for example `fable`) is not in that JSON. It comes from the usage reading that Claude Code keeps
 * in ~/.claude.json. When that reading is older than the poll period of the Pi footer
 * (~/.pi/agent/anthropic-usage/settings.json `pollSeconds`), a background run of this script
 * (`--refresh-usage`) asks the usage endpoint one time, with the Claude Code login, as the Pi footer does.
 *
 * Multiple Claude accounts: when the account store of the `claude-account` command exists (tenantext
 * shared/claude-accounts.mjs), the Claude rows of the quota show each slot (`Claude1`, `Claude2`, `Claude3`), and `*`
 * marks the slot of the live login. The `7d` chip of the status line JSON goes on that slot only when the session
 * started at or after the last switch (`switchedAt` of the store state; start = now - `cost.total_duration_ms`). An
 * older session can still use the old account: then the live slot, as the other slots, shows its own reading from
 * ~/.cache/claude-pi-footer/usage-<slot>.json, and the chips of that session are not cached. A reading whose account
 * hash is not the hash of the slot's account is not used. A checkout without that module, or no store, gives the
 * one `Claude` account as before.
 *
 * Session cache (<XDG_CACHE_HOME or ~/.cache>/claude-pi-footer/session-<id>.json): keeps `version`, `scan`, `alerts`,
 * and, when present as finite positive numbers, `input.context_window` (`context_window_size`, `used_tokens`) with
 * `inputAt` (epoch ms), matching the `agy` status line shape so external readers can read the context window.
 *
 * On any error the old one-line script (~/.claude/statusline.sh) runs in its place.
 *
 * Environment:
 *   PI_FOOTER_TENANTEXT  tenantext package root (default: ../.. from the real path of this script)
 *   PI_FOOTER_PROFILE    Pi profile folder for the quota rows (default ~/.pi/profiles/tenant-pi when it is a folder,
 *                        else ~/.pi/profiles/tenant-pi-full, else ~/.pi/profiles/main)
 *   PI_FOOTER_CODEX_POLL Codex poll period in seconds (default 300, at least 60)
 *   PI_FOOTER_THEME      light | dark (default: the Claude Code `theme` setting)
 *   PI_FOOTER_WIDTH      fixed row width in columns (default: terminal width minus PI_FOOTER_MARGIN)
 *   PI_FOOTER_MARGIN     columns that Claude Code keeps around the status line (default 4)
 *   PI_FOOTER_SYS_WARN   `sys!` threshold in tokens (default 60000; the base prompt of Claude Code is about 40k)
 *   PI_FOOTER_NO_REFRESH 1: start no background refresh run (for offline tests)
 *   PI_FOOTER_DEBUG      1: print the error before the fallback output
 */
import { closeSync, constants, fstatSync, mkdirSync, openSync, readFileSync, readSync, readdirSync, readlinkSync, realpathSync, renameSync, rmSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { spawn, spawnSync } from "node:child_process";
import { codexCache, codexSources, refreshCodexReading, visibleCodexReading } from "./codex-cache.mjs";
import { meterEnabled } from "./quota-meters.mjs";
import { homedir, hostname } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { DEFAULT_POLL_SECONDS } from "./claude-accounts.mjs";

const SELF = realpathSync(fileURLToPath(import.meta.url));
const HOME = homedir();
const TENANTEXT = process.env.PI_FOOTER_TENANTEXT || resolve(dirname(SELF), "..", "..");
const PI_AGENT = process.env.PI_CODING_AGENT_DIR || join(HOME, ".pi", "agent");
const isDir = path => { try { return statSync(path).isDirectory(); } catch { return false; } };
const PROFILE = process.env.PI_FOOTER_PROFILE
  || ["tenant-pi", "tenant-pi-full", "main"].map(name => join(HOME, ".pi", "profiles", name)).find(isDir)
  || join(HOME, ".pi", "profiles", "tenant-pi");
const CLAUDE_DIR = process.env.CLAUDE_CONFIG_DIR || join(HOME, ".claude");
const OV_STATE = join(process.env.OPENVIKING_HOME || join(HOME, ".openviking"), "state");
const CACHE = join(process.env.XDG_CACHE_HOME || join(HOME, ".cache"), "claude-pi-footer");
const FALLBACK = join(CLAUDE_DIR, "statusline.sh");
const CACHE_VERSION = 1;
const READ_ONLY = process.argv.slice(2).includes("--report");
const NO_REFRESH = READ_ONLY || process.env.PI_FOOTER_NO_REFRESH === "1";

const readJson = path => { try { return JSON.parse(readFileSync(path, "utf8")); } catch { return undefined; } };
const num = value => typeof value === "number" && Number.isFinite(value) ? value : undefined;
const posNum = value => typeof value === "number" && Number.isFinite(value) && value > 0 ? value : undefined;
const load = rel => import(pathToFileURL(join(TENANTEXT, rel)).href);

/**
 * Write a temporary file and rename it, so a reader never sees half a file. A failed write removes its temporary file.
 * The write is synchronous and a signal handler of Node runs only between two tasks, so with the handlers below a
 * SIGTERM, SIGINT or SIGHUP never stops the run between the write and the rename. A SIGKILL can: a background refresh
 * removes temporary files of the cache folder that are older than one hour.
 */
function writeJson(path, value) {
  if (READ_ONLY) return;
  const temporary = `${path}.${process.pid}.tmp`;
  try { writeFileSync(temporary, JSON.stringify(value), { mode: 0o600 }); renameSync(temporary, path); }
  catch (error) { try { unlinkSync(temporary); } catch { /* No temporary file. */ } throw error; }
}
/** Temporary files of killed runs: `<name>.json.<pid>.tmp`, older than one hour. */
function removeOldTemporaries(now) {
  let names = [];
  try { names = readdirSync(CACHE); } catch { return; }
  for (const name of names) {
    if (!/\.json\.\d+\.tmp$/.test(name)) continue;
    try { if (now - statSync(join(CACHE, name)).mtimeMs > 3_600_000) unlinkSync(join(CACHE, name)); } catch { /* Another run removed it. */ }
  }
}
/**
 * Use the same flock as agy. The lock on the inherited file description lasts until close, even on a crash.
 * Never remove the lock file: another refresh may already hold its own descriptor for it.
 */
async function withLock(name, task) {
  const path = join(CACHE, `${name}.lock`);
  let fd;
  try {
    fd = openSync(path, constants.O_CREAT | constants.O_RDWR | constants.O_NOFOLLOW | constants.O_NONBLOCK, 0o600);
  } catch { return undefined; }
  try {
    if (!fstatSync(fd).isFile()) return undefined;
    const options = { stdio: ["ignore", "ignore", "ignore", fd], timeout: 1000, killSignal: "SIGKILL" };
    let lock = spawnSync("/usr/bin/flock", ["-n", "3"], options);
    if (lock.error?.code === "ENOENT") {
      lock = spawnSync("python3", ["-IS", "-c", "import fcntl; fcntl.flock(3, fcntl.LOCK_EX | fcntl.LOCK_NB)"], options);
    }
    if (lock.status !== 0) return undefined;
    return await task();
  } finally { closeSync(fd); }
}

/** The status line command has no terminal of its own. The width comes from the terminal of the nearest ancestor that has one. */
function terminalColumns() {
  let pid = process.pid;
  for (let depth = 0; depth < 8 && pid > 1; depth++) {
    for (const fd of [2, 1, 0]) {
      let target;
      try { target = readlinkSync(`/proc/${pid}/fd/${fd}`); } catch { continue; }
      if (!/^\/dev\/(pts\/\d+|tty\w+)$/.test(target)) continue;
      const size = spawnSync("stty", ["-F", target, "size"], { encoding: "utf8", timeout: 500 });
      const columns = Number(String(size.stdout ?? "").trim().split(/\s+/)[1]);
      if (columns > 0) return columns;
    }
    try { pid = Number(readFileSync(`/proc/${pid}/stat`, "utf8").split(") ").pop().split(" ")[1]); } catch { break; }
  }
  const columns = Number(process.env.COLUMNS);
  return columns > 0 ? columns : 120;
}

// --- Transcript: session totals, context source estimates, agent state -------------------------------------------

const textTokens = text => typeof text === "string" ? Math.ceil(text.length / 4) : 0;
function contentTokens(content) {
  if (typeof content === "string") return textTokens(content);
  if (!Array.isArray(content)) return 0;
  // Images use a fixed bounded estimate, as in the Pi context meter.
  return content.reduce((sum, block) => sum + (block?.type === "image" ? 1024 : textTokens(block?.text)), 0);
}
const freshScan = path => ({
  path, offset: 0, totals: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  estimates: { prompt: 0, assistant: 0, think: 0, tools: 0 }, sys: null, pending: null, tools: 0, state: "idle",
});
/** Add one finished API message to the totals. The first message also fixes the system estimate. */
function applyMessage(scan, message) {
  const u = message.usage;
  if (!u) return;
  if (scan.sys === null) scan.sys = Math.max(0, u.input + u.cacheRead + u.cacheWrite - scan.estimates.prompt - scan.estimates.tools);
  scan.totals.input += u.input; scan.totals.output += u.output; scan.totals.cacheRead += u.cacheRead; scan.totals.cacheWrite += u.cacheWrite;
  // Thinking text is not in the transcript. The API reports its token count.
  const think = Math.min(u.output, u.think ?? Math.ceil(message.thinkChars / 4));
  scan.estimates.think += think; scan.estimates.assistant += u.output - think;
}
const commit = scan => { if (scan.pending) { applyMessage(scan, scan.pending); scan.pending = null; } };
const LOCAL_COMMAND = /^\s*<(command-name|command-message|local-command-|bash-input|bash-stdout|bash-stderr)/;
function handleEntry(scan, entry) {
  if (!entry || entry.isSidechain) return;
  if (entry.type === "system" && entry.subtype === "compact_boundary") {
    commit(scan);
    scan.estimates = { prompt: 0, assistant: 0, think: 0, tools: 0 };
    return;
  }
  const message = entry.message;
  if (entry.type === "assistant" && message) {
    if (entry.isApiErrorMessage) { commit(scan); scan.state = "failed"; return; }
    if (message.model === "<synthetic>") { commit(scan); scan.state = "idle"; return; }
    // One API message is one transcript line per content block. Every line repeats the usage; count it one time.
    if (!scan.pending || scan.pending.id !== message.id) { commit(scan); scan.pending = { id: message.id, thinkChars: 0, usage: null }; }
    const u = message.usage ?? {};
    scan.pending.usage = {
      input: num(u.input_tokens) ?? 0, output: num(u.output_tokens) ?? 0,
      cacheRead: num(u.cache_read_input_tokens) ?? 0, cacheWrite: num(u.cache_creation_input_tokens) ?? 0,
      think: num(u.output_tokens_details?.thinking_tokens),
    };
    for (const block of Array.isArray(message.content) ? message.content : []) {
      if (block?.type === "thinking") scan.pending.thinkChars += String(block.thinking ?? "").length;
      else if (block?.type === "tool_use") scan.tools++;
    }
    scan.state = message.stop_reason && message.stop_reason !== "tool_use" && message.stop_reason !== "pause_turn" ? "idle" : "working";
    return;
  }
  if (entry.type === "user" && message) {
    commit(scan);
    let first = "";
    if (typeof message.content === "string") { scan.estimates.prompt += textTokens(message.content); first = message.content; }
    else for (const block of Array.isArray(message.content) ? message.content : []) {
      if (block?.type === "text") { scan.estimates.prompt += textTokens(block.text); first ||= String(block.text ?? ""); }
      else if (block?.type === "tool_result") scan.estimates.tools += contentTokens(block.content);
      else if (block?.type === "image") scan.estimates.prompt += 1024;
    }
    // A local command such as /config starts no model turn; it does not change the state.
    if (LOCAL_COMMAND.test(first)) return;
    scan.state = first.startsWith("[Request interrupted by user") ? "idle" : "working";
    return;
  }
  if (entry.type === "attachment" && entry.attachment) scan.estimates.prompt += Math.ceil(JSON.stringify(entry.attachment).length / 4);
}
/** Read only the lines that are new since the last run. */
function scanTranscript(path, previous) {
  let scan = previous && previous.path === path ? previous : freshScan(path);
  let fd;
  try { fd = openSync(path, constants.O_RDONLY | constants.O_NONBLOCK); } catch { return scan; }
  try {
    const info = fstatSync(fd);
    if (!info.isFile()) return scan;
    const size = info.size;
    if (size < scan.offset) scan = freshScan(path);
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
        if (!line) continue;
        try { handleEntry(scan, JSON.parse(line)); } catch { /* A broken line is skipped. */ }
      }
      carry = Buffer.from(data.subarray(end + 1));
    }
    // A last line without a newline is incomplete; the next run reads it again.
    scan.offset = position - carry.length;
  } finally { closeSync(fd); }
  return scan;
}
/** The totals with the unfinished last message included, without a change to the stored scan. */
function scanView(scan) {
  const view = { ...scan, totals: { ...scan.totals }, estimates: { ...scan.estimates } };
  if (scan.pending) applyMessage(view, scan.pending);
  return view;
}

// --- Other sources ------------------------------------------------------------------------------------------------

/**
 * The account store, when the tenantext checkout has the module and the store has a live slot. Undefined otherwise:
 * then everything works as with one login. An older checkout has no module; the import fails and is ignored.
 */
async function accountStore() {
  const store = await load("shared/claude-accounts.mjs").catch(() => load("claude-code/scripts/claude-accounts.mjs")).catch(() => undefined);
  if (!store) return;
  try {
    const root = store.accountsRoot();
    const sources = store.slotSources(root);
    const live = sources?.find(s => s.active);
    return sources ? { store, root, sources, live, switchedAt: store.readState(root)?.switchedAt ?? 0 } : undefined;
  } catch {
    // Never fall back to the unnumbered cache during an interrupted switch.
    return { sources: [] };
  }
}
/** The Claude quota from the status line JSON. The last reading stays for the time before the first API response. */
function claudeLimits(input, now, scoped, slot) {
  // With an account store the cache is per slot, so the reading of one account never shows for the other.
  const path = join(CACHE, slot ? `rate-limits-${slot}.json` : "rate-limits.json");
  let reading = input.rate_limits && (input.rate_limits.five_hour || input.rate_limits.seven_day) ? { at: now, limits: input.rate_limits } : undefined;
  if (reading) { try { writeJson(path, reading); } catch { /* The cache is optional. */ } }
  else reading = readJson(path) ?? { at: now, limits: {} };
  if (!reading.limits) return undefined;
  const window = (name, value) => {
    if (!value) return undefined;
    const used = num(value.used_percentage), resetsAt = num(value.resets_at) !== undefined ? value.resets_at * 1000 : undefined;
    // An old reading whose window has reset says nothing about the new window.
    if (used === undefined || (resetsAt !== undefined && resetsAt <= now)) return { name, unavailable: true };
    return { name, percent: Math.max(0, Math.min(100, 100 - used)), unavailable: false, resetsAt };
  };
  // The footer shows no 5h window; the cache keeps `five_hour` as the status line JSON gives it.
  const windows = [window("7d", reading.limits.seven_day), ...scoped].filter(Boolean);
  if (!windows.length) return undefined;
  return {
    state: "ok", summary: "ok", checkedAt: reading.at, staleAfter: 15 * 60_000, source: "claude-code", route: { state: "unknown" },
    accounts: [{ label: slot ? `Claude${slot}*` : "Claude", order: slot ? 900 + Number(slot) : 900, state: "ok", windows }],
  };
}
/** The saved login of a slot that is not live, for the `login expired` mark. */
const savedOauth = source => typeof source?.configDir === "string" ? readJson(join(source.configDir, ".credentials.json"))?.claudeAiOauth : undefined;
/**
 * The row of a slot that is not live: its own shared reading. A reading older than a day, or a window that has reset, shows
 * nothing. The mark `login expired` follows `loginExpiredMark` of the account store, the rule of the Pi footer too: the
 * saved login is expired and no reading is fresh. The row then shows the last reading with the mark, or the mark alone,
 * never `error`. A fresh reading shows as `ok` with no mark.
 */
function slotLimits(source, now, pollMs, store, active = false) {
  const slot = source?.slot, own = ownReading(source);
  const at = num(own?.at), limits = Array.isArray(own?.limits) ? own.limits : [];
  if (own?.loginError) {
    if (now - own.attemptAt >= Math.max(pollMs, USAGE_ATTEMPT_MS)) spawnScript(["--refresh-usage", ...(slot ? [slot] : [])]);
    const label = slot ? `Claude${slot}${active ? "*" : ""}` : "Claude";
    return { state: "error", checkedAt: own.attemptAt, account: { label, order: 900 + Number(slot ?? 0), state: "error", windows: [] } };
  }
  if (due(now, at ?? -Infinity, pollMs, limits, own)) spawnRefresh(slot);
  const oauth = active || source?.keychain ? undefined : savedOauth(source);
  const markOf = readingAt => source?.keychain
    ? !active && own?.expired === true && !store.freshReading(readingAt, now, pollMs)
    : typeof store?.loginExpiredMark === "function" && store.loginExpiredMark(oauth, readingAt, now, pollMs);
  const label = `Claude${slot}${active ? "*" : ""}`, order = 900 + Number(slot);
  const alone = () => markOf(undefined) ? { state: "unknown", checkedAt: now, account: { label, order, state: "unknown", windows: [], expired: true } } : undefined;
  if (at === undefined || now - at > 24 * 3_600_000) return alone();
  const windows = limits.map(l => {
    // A `session` (5h) limit gives no window: the footer shows no 5h window.
    const name = l?.kind === "weekly_all" ? "7d" : l?.kind === "weekly_scoped" && typeof l.scope?.model?.display_name === "string"
      ? l.scope.model.display_name.toLowerCase().replace(/[^a-z0-9 .-]/g, "").trim().slice(0, 12) || "model" : undefined;
    const resetsAt = resetTime(l?.resets_at);
    if (!name || num(l.percent) === undefined || resetsAt <= now) return undefined;
    return { name, percent: Math.max(0, Math.min(100, 100 - l.percent)), unavailable: false, ...(Number.isFinite(resetsAt) ? { resetsAt } : {}) };
  }).filter(Boolean);
  if (!windows.length) return alone();
  // An old reading keeps its own time, so the quota group shows it as stale.
  const expired = markOf(at);
  const state = expired || now - at > 2 * pollMs + USAGE_ATTEMPT_MS ? "unknown" : "ok";
  return { state, checkedAt: at, account: { label, order, state, windows, ...(expired ? { expired: true } : {}) } };
}
const USAGE_URL = "https://api.anthropic.com/api/oauth/usage";
const USAGE_ATTEMPT_MS = 5 * 60_000;
const clamp = (value, low, high, fallback) => num(value) === undefined ? fallback : Math.max(low, Math.min(high, Math.floor(value)));
const usageInterval = () => clamp(readJson(join(PI_AGENT, "anthropic-usage", "settings.json"))?.pollSeconds, 60, 3600, DEFAULT_POLL_SECONDS) * 1000;
const usagePath = slot => join(CACHE, slot ? `usage-${slot}.json` : "usage.json");
/** The reading of this script for a slot (or for the one login). A reading of another account than the slot's own reads as none, except its claim time. */
function ownReading(source) {
  const own = readJson(usagePath(source?.slot));
  return source?.accountKey !== undefined && own?.account !== source.accountKey ? (own ? { attemptAt: own.attemptAt } : undefined) : own;
}
const due = (now, at, pollMs, limits, own) =>
  (now - at >= pollMs || limits.some(l => resetTime(l?.resets_at) <= now)) && now - (num(own?.attemptAt) ?? 0) >= USAGE_ATTEMPT_MS;
// The request runs in its own process, so the status line never waits for the network.
function spawnRefresh(slot) { spawnScript(["--refresh-usage", ...(slot ? [slot] : [])]); }
function spawnScript(args) {
  if (NO_REFRESH) return;
  try {
    const child = spawn(process.execPath, ["--no-warnings", SELF, ...args], { detached: true, stdio: "ignore" });
    child.on("error", () => {});
    child.unref();
  } catch { /* The next run tries again. */ }
}
// The endpoint gives microseconds. Whole minutes keep the reset text equal to the `7d` chip, which the status line JSON gives in whole seconds.
const resetTime = value => typeof value === "string" ? Math.round(Date.parse(value.replace(/(\.\d{3})\d+/, "$1")) / 60_000) * 60_000 : NaN;
/**
 * Model-scoped weekly limits, for example Fable, as windows of the Claude account. The newer of two readings wins:
 * the one Claude Code keeps in ~/.claude.json, and the one of this script. An old reading starts a background refresh.
 */
function scopedWindows(now, pollMs, source, switchedAt = 0) {
  const slot = source?.slot, own = ownReading(source);
  const kept = readJson(process.env.CLAUDE_CONFIG_DIR ? join(CLAUDE_DIR, ".claude.json") : join(HOME, ".claude.json"))?.cachedUsageUtilization;
  // The reading that Claude Code keeps belongs to the account of its time: one from before the last switch is not used.
  const reading = [{ at: own?.at, limits: own?.limits }, { at: num(kept?.fetchedAtMs) >= switchedAt ? kept.fetchedAtMs : undefined, limits: kept?.utilization?.limits }]
    .filter(r => num(r.at) !== undefined && Array.isArray(r.limits)).sort((a, b) => b.at - a.at)[0];
  const scoped = (reading?.limits ?? []).filter(l => l?.kind === "weekly_scoped" && typeof l.scope?.model?.display_name === "string" && num(l.percent) !== undefined);
  const age = reading ? now - reading.at : Infinity;
  if (due(now, now - age, pollMs, scoped, own)) spawnRefresh(slot);
  return scoped.map(l => {
    const name = l.scope.model.display_name.toLowerCase().replace(/[^a-z0-9 .-]/g, "").trim().slice(0, 12) || "model";
    const resetsAt = resetTime(l.resets_at);
    // A reading that is too old, or whose window has reset, is not a reading of the current window.
    if (age > 2 * pollMs + USAGE_ATTEMPT_MS || resetsAt <= now) return { name, unavailable: true };
    return { name, percent: Math.max(0, Math.min(100, 100 - l.percent)), unavailable: false, ...(Number.isFinite(resetsAt) ? { resetsAt } : {}) };
  });
}
/** One read-only request to the usage endpoint. It follows no redirect and reads no error body. Only the fields the footer reads are kept. */
async function refreshUsage(slot) {
  mkdirSync(CACHE, { recursive: true, mode: 0o700 });
  if (slot && !meterEnabled("claude", slot)) return;
  const accounts = await accountStore();
  if (!slot && accounts) return;
  const source = accounts?.sources.find(s => s.slot === slot);
  if (slot && !source) return;
  // The lock makes the read and the claim below one step for the processes of this host.
  await withLock(slot ? `usage-${slot}` : "usage", async () => {
    const previous = ownReading(source) ?? {};
    // Claim the attempt first: parallel sessions then send one request, not one each.
    const minimum = previous.loginError ? Math.max(USAGE_ATTEMPT_MS, usageInterval()) : USAGE_ATTEMPT_MS;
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
      method: "GET", headers: { Accept: "application/json", "anthropic-beta": "oauth-2025-04-20", Authorization: `Bearer ${credential.token}` },
      redirect: "error", signal: AbortSignal.timeout(15_000),
    });
    if (!response.ok) { void response.body?.cancel().catch(() => {}); return; }
    const payload = await response.json();
    if (!Array.isArray(payload?.limits)) return;
    const limits = payload.limits.map(l => ({ kind: l?.kind, percent: l?.percent, resets_at: l?.resets_at, scope: { model: { display_name: l?.scope?.model?.display_name } } }));
    // The row of a slot that is not live has no status line JSON: it needs `5h` and `7d` from the reading too.
    for (const [key, kind] of [["five_hour", "session"], ["seven_day", "weekly_all"]]) {
      if (!limits.some(l => l.kind === kind) && num(payload[key]?.utilization) !== undefined) limits.push({ kind, percent: payload[key].utilization, resets_at: payload[key].resets_at, scope: { model: {} } });
    }
    writeJson(usagePath(slot), { attemptAt: Date.now(), at: Date.now(), limits, ...(source?.accountKey !== undefined ? { account: source.accountKey } : {}) });
  });
}
/** The health URLs of the Pi footer settings, with the same poll period. One check per period for all sessions. */
async function healthChecks(settings, now) {
  const urls = Object.entries(settings.healthUrls ?? {}).filter(([source, url]) => ["OK", "OV"].includes(source) && typeof url === "string" && /^https?:\/\//.test(url));
  if (READ_ONLY || !urls.length) return [];
  const path = join(CACHE, "health.json");
  const cached = readJson(path) ?? {};
  const period = settings.healthPollSeconds * 1000, timeout = Math.min(settings.healthTimeoutMs, 1000);
  let changed = false;
  await Promise.all(urls.map(async ([source, url]) => {
    if (cached[source]?.url === url && now - cached[source].at < period) return;
    let state = "error", summary = "unavailable";
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(timeout), redirect: "error" });
      if (response.ok) { state = "ok"; summary = "ok"; } else summary = `HTTP ${response.status}`;
    } catch { /* Refused, timed out, or not reachable. */ }
    cached[source] = { url, state, summary, at: Date.now() };
    changed = true;
  }));
  if (changed) { try { writeJson(path, cached); } catch { /* The cache is optional. */ } }
  // Two poll periods plus one fetch, as in the Pi footer: one late poll shows no `stale`.
  return urls.map(([source]) => ({ source, state: cached[source].state, summary: cached[source].summary, checkedAt: cached[source].at, staleAfter: 2 * period + 33_000 }));
}
/** OpenViking activity from the state files of the OpenViking Claude Code plugin, for this session only. */
function openVikingMemory(sessionId, now) {
  const recent = entry => entry && entry.cc_session_id === sessionId && num(entry.ts) !== undefined && now - entry.ts < 30 * 60_000;
  const capture = readJson(join(OV_STATE, "last-capture.json")), recall = readJson(join(OV_STATE, "last-recall.json"));
  const memory = { running: [] };
  const events = [];
  if (recent(recall) && recall.count > 0) events.push({ ts: recall.ts, last: "recall", failed: false });
  if (capture && capture.cc_session_id === sessionId) {
    if (num(capture.pending_tokens) !== undefined && num(capture.commit_threshold) !== undefined) { memory.pendingTokens = capture.pending_tokens; memory.threshold = capture.commit_threshold; }
    else if (num(capture.commit_count) !== undefined) memory.added = capture.commit_count;
    if (recent(capture)) events.push({ ts: capture.ts, last: "capture", failed: capture.turns_failed > 0 });
  }
  const latest = events.sort((a, b) => b.ts - a.ts)[0];
  if (latest) { memory.last = latest.last; memory.failed = latest.failed; }
  return memory;
}
/** The sign of the hourly check of failed and waiting OpenViking extractions, when there is one. */
async function extractionSign(now) {
  const { extractionAlarm } = await load("extensions/ops-footer/extraction.ts");
  const extraction = extractionAlarm(now);
  return extraction ? { extraction } : {};
}
function pluginEnabled(name) {
  const enabled = readJson(join(CLAUDE_DIR, "settings.json"))?.enabledPlugins ?? {};
  return Object.entries(enabled).some(([id, on]) => on && id.startsWith(`${name}@`));
}

/**
 * One `Claude` account, or with an account store one account per slot: the live slot from the status line JSON, the others from
 * their readings. A session that started before the last switch can still use the old account, so its JSON does not go on
 * the live slot: that slot then shows its own reading, and the session's chips are not cached.
 */
async function anthropicRows(input, now, pollMs) {
  const accounts = await accountStore();
  if (accounts && !accounts.sources.length) return {
    state: "error", summary: "error", checkedAt: now, staleAfter: 2 * pollMs, source: "claude-code", route: { state: "unknown" },
    accounts: [{ label: "Claude", order: 900, state: "error", windows: [] }],
  };
  if (!accounts) {
    if (!ownReading()?.loginError) return claudeLimits(input, now, scopedWindows(now, pollMs));
    const error = slotLimits(undefined, now, pollMs);
    return { state: "error", summary: "error", checkedAt: error.checkedAt, staleAfter: 2 * pollMs, source: "claude-code", route: { state: "unknown" }, accounts: [error.account] };
  }
  const duration = num(input.cost?.total_duration_ms);
  const showLive = accounts.live && meterEnabled("claude", accounts.live.slot);
  const current = showLive && !ownReading(accounts.live)?.loginError && duration !== undefined && now - duration >= accounts.switchedAt;
  const fromSession = current ? claudeLimits(input, now, scopedWindows(now, pollMs, accounts.live, accounts.switchedAt), accounts.live.slot) : undefined;
  const fromReading = !showLive || current ? undefined : slotLimits(accounts.live, now, pollMs, accounts.store, true);
  const live = fromSession ?? (fromReading ? { accounts: [fromReading.account], checkedAt: fromReading.checkedAt } : undefined);
  const others = accounts.sources.filter(s => !s.active && meterEnabled("claude", s.slot)).map(s => slotLimits(s, now, pollMs, accounts.store)).filter(Boolean);
  if (!live && !others.length) return undefined;
  const rows = [...(live ? live.accounts : []), ...others.map(o => o.account)].sort((a, b) => a.order - b.order);
  // Expired rows carry their own mark and do not make the group stale; keep the oldest non-expired reading's time.
  const tracked = [live?.checkedAt, ...others.filter(o => !o.account.expired).map(o => o.checkedAt)].filter(t => t !== undefined);
  const checkedAt = tracked.length ? Math.min(...tracked) : 0;
  const state = rows.some(a => a.state === "error") ? "error" : rows.some(a => a.state === "ok") ? "ok" : "unknown";
  return { state, summary: state, checkedAt, staleAfter: 2 * pollMs + USAGE_ATTEMPT_MS, source: "claude-code", route: { state: "unknown" }, accounts: rows };
}

// --- Quota meters of the Pi profile --------------------------------------------------------------------------------

/** The value of one key of <profile>/auth.json, as Pi's `readStoredCredential` reads it (pi-coding-agent core/auth-storage.js). */
function profileCredential(provider) {
  try { return JSON.parse(readFileSync(join(PROFILE, "auth.json"), "utf8").replace(/^\uFEFF/, ""))?.[provider]; } catch { return undefined; }
}
const profileSettings = name => readJson(join(PROFILE, name, "settings.json"));
/**
 * Whether the profile loads the tenantext extension `name` (<profile>/settings.json): a package entry whose `extensions`
 * filter names `extensions/<name>/index.ts`, a package entry with no filter whose source folder has that file, or a
 * top-level `extensions` path that ends with it. A profile that does not load the extension has the meter off.
 */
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
const quotaPath = name => join(CACHE, `${name}.json`);
/** The zone name when the runtime knows it, as `validTimeZone` of ops-footer/settings.ts; else `undefined` (the system zone). */
function validTimeZone(value) {
  if (typeof value !== "string" || !value.trim() || value.length > 64) return undefined;
  try { return new Intl.DateTimeFormat("en-US", { timeZone: value.trim() }).resolvedOptions().timeZone; } catch { return undefined; }
}
/** A reading is due when no process claimed it in the poll period. A claim from a clock that went back does not hold. */
const quotaDue = (now, stored, pollMs) => { const since = now - (num(stored?.attemptAt) ?? -Infinity); return !(since >= 0 && since < pollMs); };
/** Codex poll period of the status line in seconds (default 300; PI_FOOTER_CODEX_POLL sets another value, at least 60). */
const CODEX_POLL_SECONDS = Math.max(60, Number(process.env.PI_FOOTER_CODEX_POLL) || 300);
/** Mirrors `quotaLifetimeFloor` of tenantext ops-footer/runtime.ts:41 (two poll periods, one fetch of 30 s, 3 s margin). */
const quotaFloor = healthPollSeconds => 2 * healthPollSeconds * 1000 + 30_000 + 3000;

/**
 * The Codex accounts that have a login. Mirrors `presentAccounts` (tenantext codex-accounts/status.ts:50-53) and the no-login
 * rule of `accountLimits` (status.ts:62-69, token-file.ts `tokenFileNoLogin`): a `tokenFile` decides alone; without one, the
 * key of the account in <profile>/auth.json. A configured account without a login gets no row here (Pi shows `no login`).
 */
async function codexAccounts(writable) {
  if (!profileExtension("codex-accounts")) return undefined;
  const [{ codexAccountsSettingsPath, loadCodexAccountsSettings }, { tokenFileNoLogin }] = await Promise.all([
    load("extensions/codex-accounts/config.ts"), load("extensions/codex-accounts/token-file.ts")]);
  let settings;
  try { settings = loadCodexAccountsSettings(codexAccountsSettingsPath(PROFILE)); } catch { return undefined; }
  const cache = codexCache(PROFILE, HOME);
  return { settings, cache, ...codexSources(settings, PROFILE, tokenFileNoLogin, cache, writable) };
}
async function codexRows(now, adapters, footer) {
  const found = await codexAccounts(!NO_REFRESH);
  if (!found?.present.length) return undefined;
  const pollMs = Math.max(CODEX_POLL_SECONDS, footer.healthPollSeconds) * 1000;
  const { stored } = found;
  if (quotaDue(now, stored, pollMs)) spawnScript(["--refresh-quota", "codex"]);
  const snapshot = stored?.snapshot;
  if (!snapshot || !Array.isArray(snapshot.accounts)) return undefined;
  const accounts = snapshot.accounts.filter(a => a?.login !== false && found.present.some(p => p.provider === a?.provider));
  const visible = visibleCodexReading({ ...snapshot, accounts }, stored.goodAt, now);
  if (!visible.accounts.length) return undefined;
  return adapters.codexStatus(visible, now, quotaFloor(pollMs / 1000));
}
async function refreshCodex() {
  const found = await codexAccounts(true);
  if (!found?.present.length) return;
  const footer = profileSettings("ops-footer") ?? {};
  const pollMs = Math.max(CODEX_POLL_SECONDS, num(footer.healthPollSeconds) ?? 60) * 1000;
  const { cache } = found;
  // The Pi credential reader needs the selected profile before the first status import.
  process.env.PI_CODING_AGENT_DIR = PROFILE;
  await refreshCodexReading(cache, found.settings, pollMs, () => load("extensions/codex-accounts/status.ts"), found);
}

/**
 * Whether the profile has the Copilot meter on and a Copilot login. Mirrors `refresh` of copilot-usage/status.ts:58, with
 * the inputs of copilot-usage/index.ts:24. In `on` mode Pi probes also without a Pi provider; here a provider is needed.
 */
async function copilotMeter() {
  if (!profileExtension("copilot-usage")) return undefined;
  const [{ copilotSettingsPath, loadCopilotSettings }, { copilotProvider }] = await Promise.all([
    load("extensions/copilot-usage/settings.ts"), load("extensions/copilot-usage/detect.ts")]);
  const settings = loadCopilotSettings(copilotSettingsPath(PROFILE), process.env);
  if (settings.mode === "off") return undefined;
  const detect = { env: process.env, sources: settings.sources, domain: settings.domain,
    readPiCredential: () => profileCredential("github-copilot"), readPiSettings: () => readJson(join(PROFILE, "settings.json")) };
  return copilotProvider(detect) ? { settings, detect } : undefined;
}
async function copilotRows(now, adapters, footer) {
  const meter = await copilotMeter();
  if (!meter) return undefined;
  const stored = readJson(quotaPath("copilot-usage"));
  if (quotaDue(now, stored, meter.settings.pollSeconds * 1000)) spawnScript(["--refresh-quota", "copilot"]);
  return stored?.snapshot ? adapters.copilotStatus(stored.snapshot, now, quotaFloor(footer.healthPollSeconds)) : undefined;
}
async function refreshCopilot() {
  const meter = await copilotMeter();
  if (!meter) return;
  await withLock("copilot-usage", async () => {
    const previous = readJson(quotaPath("copilot-usage")) ?? {};
    if (!quotaDue(Date.now(), previous, meter.settings.pollSeconds * 1000)) return;
    writeJson(quotaPath("copilot-usage"), { ...previous, attemptAt: Date.now() });
    const { createCopilotStatus } = await load("extensions/copilot-usage/status.ts");
    const snapshot = await createCopilotStatus({ settings: () => meter.settings, detect: () => meter.detect, emit: () => {} }).refresh(true);
    writeJson(quotaPath("copilot-usage"), { attemptAt: Date.now(), at: Date.now(), snapshot });
  });
}

/**
 * The Antigravity row from the shared reading of the Pi footer. The gate mirrors `checkAntigravity` (tenantext
 * ops-footer/antigravity.ts:188-200) and the setting of ops-footer/settings.ts:43; the stored windows pass the checks of
 * `storedWindows` (antigravity.ts:115). A due reading starts a background run of `checkAntigravity` itself.
 */
async function antigravityRows(now, adapters, footer) {
  if (!profileExtension("ops-footer")) return undefined;
  const ag = await load("extensions/ops-footer/antigravity.ts");
  const setting = profileSettings("ops-footer")?.antigravityUsage;
  const usage = setting === "on" || setting === "off" ? setting : "auto";
  if (usage === "off" || !ag.agyCommand(process.env)) return undefined;
  let signedIn;
  try { const s = statSync(ag.antigravitySignInPath(HOME)); signedIn = s.isFile() ? s.mtimeMs : undefined; } catch { signedIn = undefined; }
  if (usage === "auto" && signedIn === undefined) return undefined;
  const stored = readJson(ag.antigravityReadingPath(process.env)) ?? {};
  const backoffAt = num(stored.backoffAt), backoffUntil = num(stored.backoffUntil);
  if (backoffAt !== undefined && backoffUntil !== undefined && backoffAt <= now && now < backoffUntil && backoffUntil - backoffAt <= ag.ANTIGRAVITY_BACKOFF_MS
    && !(signedIn !== undefined && signedIn > backoffAt)) return undefined;
  // The Pi footer asks one poll period and 2 seconds after its last ask (ops-footer/runtime.ts:10).
  if (quotaDue(now, stored, ag.ANTIGRAVITY_POLL_MS + 2000)) spawnScript(["--refresh-quota", "antigravity"]);
  const at = num(stored.at);
  if (at === undefined || at > now) return undefined;
  const windows = list => (Array.isArray(list) ? list.slice(0, 2) : []).flatMap(w => {
    const percent = num(w?.percent);
    return (w?.name === "5h" || w?.name === "7d") && percent !== undefined && percent >= 0 && percent <= 100 ? [{ name: w.name, percent, unavailable: false, resetsAt: num(w.resetsAt) }] : [];
  });
  const other = (Array.isArray(stored.other) ? stored.other.slice(0, 8) : []).flatMap(g => typeof g?.name === "string" && /^[A-Za-z0-9][A-Za-z0-9 .,&()+-]{0,47}$/.test(g.name)
    && /(?:^|\s)models$/i.test(g.name) ? [{ name: g.name, windows: windows(g.windows) }] : []);
  return adapters.antigravityStatus({ kind: "reading", at, reading: { windows: windows(stored.windows), other } }, quotaFloor(footer.healthPollSeconds));
}
async function refreshAntigravity() {
  if (!profileExtension("ops-footer")) return;
  const ag = await load("extensions/ops-footer/antigravity.ts");
  const setting = profileSettings("ops-footer")?.antigravityUsage;
  if (setting === "off") return;
  // checkAntigravity keeps every rule of the Pi footer: the gate, the back-off and the claim `attemptAt` of the shared file.
  await withLock("antigravity-usage", () => ag.checkAntigravity(undefined, { usage: setting === "on" ? "on" : "auto" }));
}
/**
 * The Google AI Ultra row from the shared reading of the Pi login of the profile (google-ultra-usage/shared.ts
 * `sharedReadingPath`). Only `dpopKey.x` and `dpopKey.y` of the `google-ai-ultra` key of <profile>/auth.json give the file
 * name: without them no file is read and no row shows. This script never asks Google; a Pi footer refreshes the reading.
 * `fileSharedStore` checks the file, and keeps a reading until the next poll of a Pi footer; the view applies `currentGoogle`.
 */
async function googleRows(now, adapters, footer) {
  if (!profileExtension("google-ultra-usage")) return undefined;
  const [{ googleUsageEnabled, POLL_MS }, { fileSharedStore, sharedReadingPath }] = await Promise.all([
    load("extensions/google-ultra-usage/settings.ts"), load("extensions/google-ultra-usage/shared.ts")]);
  if (!googleUsageEnabled(PROFILE)) return undefined;
  const key = profileCredential("google-ai-ultra")?.dpopKey, x = key?.x, y = key?.y;
  if (typeof x !== "string" || typeof y !== "string") return undefined;
  const reading = fileSharedStore(sharedReadingPath({ dpopKey: { x, y } })).read(now, POLL_MS + quotaFloor(footer.healthPollSeconds));
  return reading ? adapters.googleStatus(reading, now) : undefined;
}
async function openrouterSource() {
  if (!profileExtension("ops-footer")) return;
  const { parseSettings } = await load("extensions/ops-footer/settings.ts");
  if (parseSettings(profileSettings("ops-footer")).openrouterUsage === "off") return;
  return load("extensions/ops-footer/openrouter.ts");
}
/**
 * The OpenRouter row from the shared reading of the Pi footer, for the key of OPENROUTER_API_KEY only: a reading of another
 * key (another hash) is not shown. A due reading starts a background run of `checkOpenRouter` itself.
 */
async function openrouterRows(now, adapters, footer) {
  const or = await openrouterSource();
  if (!or) return undefined;
  const key = or.openrouterEnvKey(process.env);
  if (!key) return undefined;
  const stored = or.readStored(or.openrouterReadingPath(process.env));
  const hash = or.keyHash(key);
  if (stored.key !== hash || quotaDue(now, stored, or.OPENROUTER_POLL_MS + 2000) || or.resetPassed(stored, now)) spawnScript(["--refresh-quota", "openrouter"]);
  if (stored.key !== hash || !stored.reading || stored.at === undefined || stored.at > now) return undefined;
  return adapters.openrouterStatus({ kind: "reading", at: stored.at, reading: stored.reading }, quotaFloor(footer.healthPollSeconds));
}
async function refreshOpenRouter() {
  const or = await openrouterSource();
  if (!or) return;
  // checkOpenRouter keeps every rule of the Pi footer: the key gate and the claim `attemptAt` of the shared file.
  await withLock("openrouter-usage", () => or.checkOpenRouter(undefined, {}));
}
async function refreshQuota(meter) {
  mkdirSync(CACHE, { recursive: true, mode: 0o700 });
  removeOldTemporaries(Date.now());
  if (meter === "codex") await refreshCodex();
  else if (meter === "copilot") await refreshCopilot();
  else if (meter === "antigravity") await refreshAntigravity();
  else if (meter === "openrouter") await refreshOpenRouter();
}

// --- Paint --------------------------------------------------------------------------------------------------------

/**
 * Text inks for the light theme of Claude Code. They are mid-tones: dark enough for a light terminal, and still
 * visible when the terminal is dark. The bar and the chips keep the footer's own block colors.
 */
const LIGHT_INKS = { text: "88;94;108", muted: "112;118;132", dim: "140;145;158", accent: "140;84;196", success: "0;138;98", warning: "176;116;0", error: "208;62;52" };
function footerPaint(theme, ansiPaint, plainPaint) {
  if (process.env.NO_COLOR !== undefined || process.env.TERM === "dumb") return plainPaint;
  if (theme !== "light") return ansiPaint;
  return { ...ansiPaint, fg: (kind, text) => `\x1b[38;2;${LIGHT_INKS[kind] ?? LIGHT_INKS.text}m${text}\x1b[39m` };
}

// --- Compose ------------------------------------------------------------------------------------------------------

/**
 * Context window fields for session-<id>.json, following the input.context_window / inputAt shape of the agy status
 * line. Keeps only finite positive numbers: context_window_size and the computed used_tokens.
 */
export function sessionContextWindow(input) {
  const window = input?.context_window;
  if (!window || typeof window !== "object" || Array.isArray(window)) return undefined;
  const windowSize = posNum(window.context_window_size);
  const used = num(window.total_input_tokens) !== undefined
    ? posNum(window.total_input_tokens)
    : windowSize !== undefined && posNum(window.used_percentage) !== undefined
      ? posNum(window.used_percentage / 100 * windowSize)
      : undefined;
  if (windowSize === undefined && used === undefined) return undefined;
  return {
    ...(windowSize !== undefined ? { context_window_size: windowSize } : {}),
    ...(used !== undefined ? { used_tokens: used } : {}),
  };
}

async function main(raw) {
  const input = JSON.parse(raw);
  const now = Date.now();
  const [{ layouts, defaultLayout }, { ansiPaint, plainPaint }, { alertKeys, ALERT_DECAY_MS }, { snapshot, contextState }, { GitAdapter }, adapters] = await Promise.all([
    load("extensions/ops-footer/layouts/index.ts"), load("extensions/ops-footer/paint.ts"),
    load("extensions/ops-footer/render.ts"), load("extensions/context-meter/snapshot.ts"),
    load("extensions/ops-footer/git.ts"), load("extensions/ops-footer/adapters.ts"),
  ]);
  if (!READ_ONLY) mkdirSync(CACHE, { recursive: true, mode: 0o700 });

  // The row budget and the thresholds are the ones of the Pi footer on this machine.
  const footer = readJson(join(PI_AGENT, "ops-footer", "settings.json")) ?? {};
  // The quota rows are the ones of the Pi profile, so its row budget and its poll period apply to them.
  const profileFooter = profileSettings("ops-footer") ?? {};
  const quotaFooter = { healthPollSeconds: clamp(profileFooter.healthPollSeconds, 10, 3600, 60) };
  const settings = {
    enabled: true, placement: "belowEditor", maximumRows: clamp(profileFooter.maximumRows ?? footer.maximumRows, 3, 12, 8), minimumRows: 1,
    healthPollSeconds: clamp(footer.healthPollSeconds, 10, 3600, 60), healthTimeoutMs: clamp(footer.healthTimeoutMs, 100, 10000, 2000),
    gitCacheMs: 1000, gitIdlePollSeconds: 15, showHealthyServices: footer.showHealthyServices === true,
    showUnavailableOptionalSources: footer.showUnavailableOptionalSources === true, healthUrls: footer.healthUrls ?? {},
  };
  // The profile value comes first. An unknown zone name of the file that sets it gives the system zone, as in Pi.
  const timeZone = validTimeZone(profileFooter.timeZone !== undefined ? profileFooter.timeZone : footer.timeZone);
  if (timeZone) settings.timeZone = timeZone;
  const meterFile = readJson(join(PI_AGENT, "context-meter", "settings.json")) ?? {};
  const meter = {
    enabled: true, preparePercent: num(meterFile.preparePercent) ?? 60, transitionPercent: num(meterFile.transitionPercent) ?? 75,
    criticalPercent: num(meterFile.criticalPercent) ?? 90, systemPromptWarningTokens: Number(process.env.PI_FOOTER_SYS_WARN) || 60_000,
  };

  // The poll period for the usage endpoint is the one of the Pi footer. Without that file: one hour.
  const usagePollMs = usageInterval();

  const sessionId = String(input.session_id ?? "unknown").replace(/[^A-Za-z0-9_-]/g, "_");
  const cachePath = join(CACHE, `session-${sessionId}.json`);
  const stored = readJson(cachePath);
  const cache = stored?.version === CACHE_VERSION ? stored : { version: CACHE_VERSION, scan: null, alerts: {} };
  cache.scan = input.transcript_path ? scanTranscript(input.transcript_path, cache.scan) : freshScan("");
  const scan = scanView(cache.scan);

  const cwd = input.workspace?.current_dir || input.cwd || process.cwd();
  const startedIn = input.workspace?.project_dir || cwd;
  // A failed meter of the profile gives no row; it never takes the status line down.
  const quiet = promise => promise.catch(error => { if (process.env.PI_FOOTER_DEBUG) console.error(error); return undefined; });
  const [git, integrations, limits, copilot, google, antigravity, openrouter] = await Promise.all([new GitAdapter(1500, 1000).refresh(cwd, true), healthChecks(settings, now),
    quiet(codexRows(now, adapters, quotaFooter)), quiet(copilotRows(now, adapters, quotaFooter)), quiet(googleRows(now, adapters, quotaFooter)),
    quiet(antigravityRows(now, adapters, quotaFooter)), quiet(openrouterRows(now, adapters, quotaFooter))]);
  const claudeOff = loadMode(profileSettings("anthropic-usage")) === "off";

  const window = input.context_window ?? {};
  const used = num(window.total_input_tokens) ?? (num(window.used_percentage) !== undefined && num(window.context_window_size) !== undefined ? window.used_percentage / 100 * window.context_window_size : undefined);
  const contextWindow = sessionContextWindow(input);
  if (contextWindow && posNum(now) !== undefined) {
    cache.input = { context_window: contextWindow };
    cache.inputAt = now;
  } else {
    delete cache.input;
    delete cache.inputAt;
  }
  const modelId = String(input.model?.id ?? input.model?.display_name ?? "claude");
  const estimates = { sys: scan.sys ?? 0, ...scan.estimates };
  const state = contextState(snapshot(`anthropic/${modelId}`, used, num(window.context_window_size), scan.sys ?? undefined, estimates, meter), meter);
  const context = { state: () => state, render: () => [], report: () => "", subscribe: () => () => {}, dispose() {} };

  const data = {
    session: {
      state: scan.state, provider: "anthropic", model: modelId,
      thinking: input.effort?.level ?? (input.thinking?.enabled ? "on" : "off"),
      cwd, startedIn, hostname: hostname(), remote: Boolean(process.env.SSH_CONNECTION),
      session: input.session_name || "unnamed", startedAt: now - (num(input.cost?.total_duration_ms) ?? 0),
      input: scan.totals.input, output: scan.totals.output, cacheRead: scan.totals.cacheRead, cacheWrite: scan.totals.cacheWrite,
      cost: num(input.cost?.total_cost_usd) ?? 0, tools: scan.tools, pending: false,
    },
    git, limits, copilot, google, antigravity, openrouter, anthropic: claudeOff ? undefined : await anthropicRows(input, now, usagePollMs), integrations, extensionStatuses: 0, conflict: false,
    ...(integrations.some(s => s.source === "OV") || pluginEnabled("openviking-memory") ? { memory: { ov: { ...openVikingMemory(input.session_id, now), ...(await extractionSign(now)) } } } : {}),
  };

  // An alert that does not change paints muted after ten minutes, as in Pi. The first time of each alert key is kept per session.
  const keys = alertKeys(data, context, settings, now);
  cache.alerts = Object.fromEntries(keys.map(key => [key, cache.alerts?.[key] ?? now]));
  const aged = key => now - (cache.alerts[key] ?? now) >= ALERT_DECAY_MS;

  const claude = readJson(join(CLAUDE_DIR, "settings.json")) ?? {};
  const theme = process.env.PI_FOOTER_THEME || (String(claude.theme ?? "dark").startsWith("light") ? "light" : "dark");
  const margin = process.env.PI_FOOTER_MARGIN !== undefined ? Number(process.env.PI_FOOTER_MARGIN) || 0 : 4;
  const width = Number(process.env.PI_FOOTER_WIDTH) > 0 ? Number(process.env.PI_FOOTER_WIDTH)
    : Math.max(20, terminalColumns() - margin - 2 * (num(claude.statusLine?.padding) ?? 0));
  const { above, below } = layouts[defaultLayout](data, context, settings, width, footerPaint(theme, ansiPaint, plainPaint), now, aged);
  process.stdout.write([...above, ...below].join("\n"));

  try { writeJson(cachePath, cache); } catch { /* The cache is optional. */ }
  // Remove the caches of old sessions now and then.
  if (!READ_ONLY && now % 100 === 0) {
    for (const name of readdirSync(CACHE)) {
      if (!name.startsWith("session-")) continue;
      try { if (now - statSync(join(CACHE, name)).mtimeMs > 14 * 86_400_000) rmSync(join(CACHE, name)); } catch { /* Another session removed it. */ }
    }
  }
}

/** The `mode` of anthropic-usage/settings.ts:20 with the override of settings.ts:32. */
function loadMode(value) {
  const env = process.env.TENANTEXT_ANTHROPIC_USAGE;
  if (env === "auto" || env === "on" || env === "off") return env;
  return value?.mode === "auto" || value?.mode === "on" || value?.mode === "off" ? value.mode : "auto";
}

async function cli(argv) {
  for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"]) {
    process.on(signal, () => process.exit(128 + ({ SIGHUP: 1, SIGINT: 2, SIGTERM: 15 })[signal]));
  }
  const at = flag => argv.indexOf(flag);
  if (READ_ONLY) return main("{}");
  const refreshQuotaArg = at("--refresh-quota") >= 0 ? argv[at("--refresh-quota") + 1] : undefined;
  if (refreshQuotaArg) {
    try { await refreshQuota(refreshQuotaArg); } catch (error) { if (process.env.PI_FOOTER_DEBUG) console.error(error); }
    process.exit(0);
  }
  if (at("--refresh-usage") >= 0) {
    const slot = argv[at("--refresh-usage") + 1];
    try { await refreshUsage(slot && /^[0-9]$/.test(slot) ? slot : undefined); } catch (error) { if (process.env.PI_FOOTER_DEBUG) console.error(error); }
    process.exit(0);
  }
  const raw = readFileSync(0, "utf8");
  try { await main(raw); }
  catch (error) {
    if (process.env.PI_FOOTER_DEBUG) console.error(error);
    const old = spawnSync("bash", [FALLBACK], { input: raw, encoding: "utf8", timeout: 5000 });
    process.stdout.write(old.stdout ?? "");
  }
}

// Run only as a command; a test imports the helpers without a run.
const entry = (() => { try { return realpathSync(process.argv[1] ?? ""); } catch { return ""; } })();
if (entry === SELF) await cli(process.argv.slice(2));
