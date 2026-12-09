#!/usr/bin/env node
/**
 * Install, preview or remove the tracked Claude Code status line in <claude-dir>/settings.json and the key bindings
 * of the kit panel (hooks/panel.tsx of the plugin) in <claude-dir>/keybindings.json.
 *
 * Usage:
 *   node packages/tenantext/claude-code/install-statusline.mjs plan   [--claude-dir DIR] [--replace]
 *   node packages/tenantext/claude-code/install-statusline.mjs apply  [--claude-dir DIR] [--replace]
 *   node packages/tenantext/claude-code/install-statusline.mjs remove [--claude-dir DIR]
 *
 * Ownership follows the agy status-line installer of the full edition: the record <claude-dir>/tenantext/tenant-kit-statusline.json
 * holds {"version": 1, "statusLine": <object or null>}. A statusLine in settings.json is the kit's only while it
 * equals the recorded object as JSON. Without --replace, a user's statusLine stays untouched. Before modifying an
 * existing settings.json, one backup settings.json.bak-<UTC time> is created with O_EXCL.
 *
 * The key bindings: the record <claude-dir>/tenantext/tenant-kit-keybindings.json holds {"version": 1, "bindings":
 * [{context, key, action}]}, the panel bindings that the kit added; a record that names any other binding stops this
 * part. Keys compare as Claude Code parses them (`alt+e` is `meta+e`; modifier order and case do not count). apply
 * adds a panel binding only when no block binds the same chord or a prefix of it (one `skipped:` line otherwise), and
 * never deletes a binding. It writes the record before the key file. remove deletes a recorded binding only when it
 * is the one `Global` binding of its chord and holds the kit action, else it leaves the key and says so; it writes
 * the key file before the record. --replace does not apply to them. A change of an existing keybindings.json makes
 * one backup keybindings.json.bak-<UTC time>.
 *
 * Exit codes: 0 done or user-owned statusLine skipped, 1 refused target or I/O error, 2 usage error.
 */
import {
  chmodSync, closeSync, constants, lstatSync, mkdirSync, openSync, readFileSync, realpathSync, renameSync,
  unlinkSync, writeFileSync,
} from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { accountsRoot, slotOfDir } from "./scripts/claude-accounts.mjs";

const SELF = realpathSync(fileURLToPath(import.meta.url));
export const STATUSLINE_SCRIPT = join(dirname(SELF), "scripts", "statusline-pi-footer.mjs");
export const RECORD_SUBDIR = "tenantext";
export const RECORD_NAME = "tenant-kit-statusline.json";
export const KEYBINDINGS_NAME = "keybindings.json";
export const KEYBINDINGS_RECORD_NAME = "tenant-kit-keybindings.json";
/** The keys of the kit panel (hooks/panel.tsx): its effort switch takes the chords of this engine action. */
export const PANEL_BINDINGS = Object.freeze([
  Object.freeze({ context: "Global", key: "meta+e", action: "app:toggleDiffPreSession" }),
  Object.freeze({ context: "Global", key: "ctrl+x e", action: "app:toggleDiffPreSession" }),
]);

const USAGE = `Usage:
  node packages/tenantext/claude-code/install-statusline.mjs plan   [--claude-dir DIR] [--replace]
  node packages/tenantext/claude-code/install-statusline.mjs apply  [--claude-dir DIR] [--replace]
  node packages/tenantext/claude-code/install-statusline.mjs remove [--claude-dir DIR]

Options:
  --claude-dir DIR  Claude Code config folder (default: $CLAUDE_CONFIG_DIR or ~/.claude)
  --replace         Replace an existing user-owned statusLine (plan and apply only)
  -h, --help        Show this help`;

class UsageError extends Error {}
class RefusalError extends Error {}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** Strict JSON value equality (types included; key order ignored). */
export function sameJson(a, b) {
  if (a === b) return true;
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((item, index) => sameJson(item, b[index]));
  }
  if (isPlainObject(a) && isPlainObject(b)) {
    const keysA = Object.keys(a);
    const keysB = Object.keys(b);
    return keysA.length === keysB.length && keysA.every(key => Object.hasOwn(b, key) && sameJson(a[key], b[key]));
  }
  return false;
}

function shellQuote(text) {
  return `'${text.replace(/'/g, "'\\''")}'`;
}

/** The statusLine value written to Claude Code settings.json. */
export function statusLineValue(script = STATUSLINE_SCRIPT) {
  return {
    type: "command",
    command: `node --no-warnings ${shellQuote(script)}`,
    padding: 0,
    refreshInterval: 10,
  };
}

function jsonIndent(rawText) {
  const match = /\n([ \t]+)\S/.exec(rawText ?? "");
  if (!match) return 2;
  return match[1].startsWith("\t") ? "\t" : match[1].length;
}

function utcStamp(now = new Date()) {
  return now.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
}

function statOrNull(path) {
  try {
    return lstatSync(path);
  } catch (error) {
    if (error?.code === "ENOENT") return null;
    throw error;
  }
}

function expandHome(input, home) {
  if (input === "~") return home;
  if (input.startsWith("~/")) return join(home, input.slice(2));
  return input;
}

function parseArgs(argv, env = process.env, home = homedir()) {
  if (argv.length === 1 && (argv[0] === "-h" || argv[0] === "--help" || argv[0] === "help")) {
    return { help: true };
  }
  if (argv.length === 0) throw new UsageError(USAGE);
  const action = argv[0];
  if (action !== "plan" && action !== "apply" && action !== "remove") {
    throw new UsageError(`Unknown action: ${action}\n\n${USAGE}`);
  }
  let claudeDirArg;
  let replace = false;
  for (let i = 1; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "-h" || arg === "--help") return { help: true };
    if (arg === "--replace") {
      replace = true;
    } else if (arg === "--claude-dir") {
      if (claudeDirArg !== undefined) throw new UsageError("Duplicate --claude-dir option.");
      if (i + 1 >= argv.length) throw new UsageError("Missing value for --claude-dir.");
      claudeDirArg = argv[++i];
    } else if (arg.startsWith("--claude-dir=")) {
      if (claudeDirArg !== undefined) throw new UsageError("Duplicate --claude-dir option.");
      claudeDirArg = arg.slice("--claude-dir=".length);
    } else {
      throw new UsageError(`Unknown argument: ${arg}\n\n${USAGE}`);
    }
  }
  if (action === "remove" && replace) {
    throw new UsageError("--replace cannot be used with remove.");
  }
  const root = home && isAbsolute(home) ? accountsRoot(env, home) : undefined;
  let claudeDir;
  if (claudeDirArg !== undefined) {
    if (!claudeDirArg.trim()) throw new UsageError("--claude-dir must not be empty.");
    claudeDir = resolve(expandHome(claudeDirArg, home));
    const slot = root ? slotOfDir(claudeDir, root) : undefined;
    if (slot) {
      throw new RefusalError(`${claudeDir} is the folder of slot ${slot} of the account store. Nothing was changed. Run this command outside a slot session, against ~/.claude.`);
    }
  } else if (env.CLAUDE_CONFIG_DIR) {
    if (!isAbsolute(env.CLAUDE_CONFIG_DIR)) {
      throw new UsageError("CLAUDE_CONFIG_DIR must be an absolute path.");
    }
    const candidate = resolve(env.CLAUDE_CONFIG_DIR);
    if (root && slotOfDir(candidate, root)) {
      claudeDir = join(home, ".claude");
    } else {
      claudeDir = candidate;
    }
  } else {
    if (!home || !isAbsolute(home)) throw new UsageError("HOME must be absolute.");
    claudeDir = join(home, ".claude");
  }
  return { help: false, action, claudeDir, replace };
}

function readSettings(settingsPath) {
  const info = statOrNull(settingsPath);
  if (!info) return { exists: false, rawBytes: null, rawText: "", data: {}, mode: 0o600 };
  if (info.isSymbolicLink()) {
    throw new RefusalError(`skipped: ${settingsPath} is a link; the kit writes nothing through it`);
  }
  if (!info.isFile()) {
    throw new RefusalError(`skipped: ${settingsPath} is not a regular file; the kit changes nothing in it`);
  }
  let rawBytes;
  try {
    rawBytes = readFileSync(settingsPath);
  } catch {
    throw new RefusalError(`skipped: ${settingsPath} cannot be read; the kit changes nothing in it`);
  }
  const rawText = rawBytes.toString("utf8");
  let data;
  try {
    data = rawText.trim() ? JSON.parse(rawText) : {};
  } catch {
    throw new RefusalError(`skipped: ${settingsPath} is not valid JSON; the kit changes nothing in it`);
  }
  if (!isPlainObject(data)) {
    throw new RefusalError(`skipped: ${settingsPath} is not a JSON object; the kit changes nothing in it`);
  }
  return { exists: true, rawBytes, rawText, data, mode: info.mode & 0o777 };
}

function readRecord(stateDir, recordPath) {
  const dirInfo = statOrNull(stateDir);
  if (dirInfo) {
    if (dirInfo.isSymbolicLink()) {
      throw new RefusalError(`skipped: ${stateDir} is a link; the kit writes nothing through it`);
    }
    if (!dirInfo.isDirectory()) {
      throw new RefusalError(`skipped: ${stateDir} is not a folder; the kit changes nothing`);
    }
  }
  const info = statOrNull(recordPath);
  if (!info) return { exists: false, value: null, mode: 0o600 };
  if (info.isSymbolicLink()) {
    throw new RefusalError(`skipped: ${recordPath} is a link; the kit sets and deletes no statusLine`);
  }
  if (!info.isFile()) {
    throw new RefusalError(`skipped: ${recordPath} is not a regular file; the kit sets and deletes no statusLine`);
  }
  let data;
  try {
    data = JSON.parse(readFileSync(recordPath, "utf8"));
  } catch {
    throw new RefusalError(`skipped: ${recordPath} is not valid JSON; the kit sets and deletes no statusLine`);
  }
  if (!isPlainObject(data) || data.version !== 1 || !Object.hasOwn(data, "statusLine")
    || (data.statusLine !== null && !isPlainObject(data.statusLine))) {
    throw new RefusalError(`skipped: ${recordPath} is not a record of version 1 with a statusLine object or null; the kit sets and deletes no statusLine`);
  }
  return { exists: true, value: data.statusLine, mode: info.mode & 0o777 };
}

function createBackup(settingsPath, rawBytes, mode, stamp, dry) {
  const base = `${settingsPath}.bak-${stamp}`;
  for (let n = 1; ; n++) {
    const candidate = n === 1 ? base : `${base}-${n}`;
    if (dry) {
      if (!statOrNull(candidate)) return candidate;
      continue;
    }
    let fd;
    try {
      fd = openSync(candidate, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | (constants.O_NOFOLLOW ?? 0), mode);
    } catch (error) {
      if (error?.code === "EEXIST") continue;
      throw error;
    }
    try {
      writeFileSync(fd, rawBytes);
    } finally {
      closeSync(fd);
    }
    chmodSync(candidate, mode);
    return candidate;
  }
}

function atomicWriteJson(path, value, indent, mode, expectedBytes) {
  const text = `${JSON.stringify(value, null, indent)}\n`;
  let tmp;
  let fd;
  for (let attempt = 0; attempt < 64; attempt++) {
    const candidate = join(dirname(path), `.${basename(path)}.${process.pid}.${attempt}.tmp`);
    try {
      fd = openSync(candidate, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | (constants.O_NOFOLLOW ?? 0), mode);
      tmp = candidate;
      break;
    } catch (error) {
      if (error?.code === "EEXIST") continue;
      throw error;
    }
  }
  if (tmp === undefined) throw new RefusalError(`refused: could not allocate temporary file for ${path}`);
  try {
    writeFileSync(fd, text, "utf8");
    closeSync(fd);
    fd = undefined;
    chmodSync(tmp, mode);
    if (expectedBytes !== undefined) {
      const currentInfo = statOrNull(path);
      if (expectedBytes === null) {
        if (currentInfo !== null) {
          throw new RefusalError(`skipped: ${path} appeared during the run; nothing was overwritten`);
        }
      } else {
        if (!currentInfo || currentInfo.isSymbolicLink() || !currentInfo.isFile() || !readFileSync(path).equals(expectedBytes)) {
          throw new RefusalError(`skipped: ${path} changed during the run; nothing was overwritten`);
        }
      }
    }
    renameSync(tmp, path);
    tmp = undefined;
  } finally {
    if (fd !== undefined) {
      try { closeSync(fd); } catch { /* ignore */ }
    }
    if (tmp !== undefined) {
      try { unlinkSync(tmp); } catch { /* ignore */ }
    }
  }
}

function writeRecord(stateDir, recordPath, value, oldValue, exists, mode, dry, say) {
  if (sameJson(value, oldValue) && (exists || value === null)) return;
  say(`write: ${recordPath}`);
  if (dry) return;
  if (!statOrNull(stateDir)) mkdirSync(stateDir, { mode: 0o700 });
  atomicWriteJson(recordPath, { version: 1, statusLine: value }, 2, exists ? mode : 0o600, undefined);
}

const sameBinding = (a, b) => a.context === b.context && a.key === b.key && a.action === b.action;

const KEY_NAMES = { esc: "escape", return: "enter", del: "delete", space: " ", "↑": "up", "↓": "down", "←": "left", "→": "right" };

/**
 * A key of keybindings.json as the parser of Claude Code 2.1.334 reads it: one entry per keystroke of the chord, each
 * `ctrl+alt+shift+super+<key>` in this order and in lower case. `alt`, `opt`, `option` and `meta` are one modifier,
 * as the key match of Claude Code treats them; `control` is `ctrl`; `cmd`, `command` and `win` are `super`.
 */
export function chordOf(text) {
  const strokes = text === " " ? ["space"] : text.trim().split(/\s+/);
  return strokes.map(stroke => {
    const mods = new Set();
    let key = "";
    for (const part of stroke.split("+")) {
      const name = part.toLowerCase();
      if (name === "ctrl" || name === "control") mods.add("ctrl");
      else if (name === "alt" || name === "opt" || name === "option" || name === "meta") mods.add("alt");
      else if (name === "shift") mods.add("shift");
      else if (name === "cmd" || name === "command" || name === "super" || name === "win") mods.add("super");
      else key = KEY_NAMES[name] ?? name;
    }
    return [...["ctrl", "alt", "shift", "super"].filter(mod => mods.has(mod)), key].join("+");
  });
}

const sameChord = (a, b) => a.length === b.length && a.every((stroke, n) => stroke === b[n]);
const isPrefix = (short, long) => short.length < long.length && short.every((stroke, n) => stroke === long[n]);

/** The blocks of a keybindings.json object that hold a `bindings` object. */
function bindingBlocks(data) {
  return (Array.isArray(data.bindings) ? data.bindings : []).filter(block => isPlainObject(block) && isPlainObject(block.bindings));
}

/** Every binding of a keybindings.json object: {block, context, key, action, chord}. */
function allBindings(data) {
  return bindingBlocks(data).flatMap(block => Object.entries(block.bindings)
    .map(([key, action]) => ({ block, context: block.context, key, action, chord: chordOf(key) })));
}

/**
 * Plan the panel bindings for a copy of a keybindings.json object; `recorded` holds only panel bindings.
 *
 * apply: a binding is added only when no block binds the same chord or a prefix of it, in any context. Claude Code
 * 2.1.334 takes the last matching binding of the file over all active contexts, and starts a longer chord before it
 * takes a shorter one, so a kit binding after a `Chat` binding of the key would hide it at the prompt. A chord that
 * only the kit action holds in `Global` stays: the kit's while recorded, else the user's. apply never deletes.
 *
 * remove: a recorded binding goes only when it is the one `Global` binding of its chord, with its recorded key and
 * the kit action. Each other case leaves the file as it is, with one line.
 *
 * Returns the new object, the bindings the kit owns after the run, and one line per decision.
 */
export function planBindings(data, action, recorded) {
  const next = structuredClone(data);
  const owned = [];
  const lines = [];
  const isRecorded = entry => recorded.some(item => sameBinding(item, entry));
  for (const entry of PANEL_BINDINGS) {
    const chord = chordOf(entry.key);
    const bindings = allBindings(next);
    const same = bindings.filter(item => item.context === entry.context && sameChord(item.chord, chord));
    if (action === "remove") {
      if (!isRecorded(entry)) continue;
      const [only] = same;
      if (same.length === 1 && only.key === entry.key && only.action === entry.action) {
        delete only.block.bindings[only.key];
        if (Object.keys(only.block.bindings).length === 0 && Object.keys(only.block).every(key => key === "context" || key === "bindings")) {
          next.bindings = next.bindings.filter(block => block !== only.block);
        }
        lines.push(`keybindings: remove ${entry.key} -> ${entry.action} (${entry.context})`);
      } else {
        lines.push(`skipped: ${entry.key} has ${same.length} ${entry.context} bindings in the file, not the one binding to ${entry.action} that the kit added; the kit leaves the file as it is for this key`);
      }
      continue;
    }
    const conflict = bindings.find(item => (sameChord(item.chord, chord) && (item.context !== entry.context || item.action !== entry.action))
      || isPrefix(item.chord, chord));
    if (conflict) {
      const how = isPrefix(conflict.chord, chord) ? `its prefix ${conflict.key}` : conflict.key;
      lines.push(`skipped: ${entry.key}: ${how} is bound to ${JSON.stringify(conflict.action)} in the context ${JSON.stringify(conflict.context)}; the kit adds no ${entry.action} binding for it`);
      // A kit binding that is still in the file stays the kit's, so that remove can find it.
      if (isRecorded(entry) && same.some(item => item.key === entry.key && item.action === entry.action)) owned.push(entry);
    } else if (same.length) {
      if (isRecorded(entry)) owned.push(entry);
      else lines.push(`keybindings: ${entry.key} -> ${entry.action} (${entry.context}) is the user's binding; the kit leaves it`);
    } else {
      if (!Array.isArray(next.bindings)) next.bindings = [];
      let block = bindingBlocks(next).find(item => item.context === entry.context);
      if (!block) {
        block = { context: entry.context, bindings: {} };
        next.bindings.push(block);
      }
      block.bindings[entry.key] = entry.action;
      owned.push(entry);
      lines.push(`keybindings: add ${entry.key} -> ${entry.action} (${entry.context})`);
    }
  }
  return { next, owned, lines };
}

function readBindingsRecord(stateDir, recordPath) {
  const dirInfo = statOrNull(stateDir);
  if (dirInfo && (dirInfo.isSymbolicLink() || !dirInfo.isDirectory())) {
    throw new RefusalError(`skipped: ${stateDir} is not a folder; the kit changes no key binding`);
  }
  const info = statOrNull(recordPath);
  if (!info) return { exists: false, value: [], mode: 0o600 };
  const refuse = () => new RefusalError(`skipped: ${recordPath} is not a regular record of version 1 with a bindings list; the kit changes no key binding`);
  if (info.isSymbolicLink() || !info.isFile()) throw refuse();
  let data;
  try {
    data = JSON.parse(readFileSync(recordPath, "utf8"));
  } catch {
    throw refuse();
  }
  const isEntry = item => isPlainObject(item) && ["context", "key", "action"].every(name => typeof item[name] === "string");
  if (!isPlainObject(data) || data.version !== 1 || !Array.isArray(data.bindings) || !data.bindings.every(isEntry)) throw refuse();
  // The kit adds only the panel bindings, so a record that names another binding is not the kit's.
  const foreign = data.bindings.find(item => !PANEL_BINDINGS.some(entry => sameBinding(entry, item)));
  if (foreign) {
    throw new RefusalError(`skipped: ${recordPath} names ${foreign.key} -> ${foreign.action} (${foreign.context}), not a key of the kit panel; the kit changes no key binding`);
  }
  return { exists: true, value: PANEL_BINDINGS.filter(entry => data.bindings.some(item => sameBinding(entry, item))), mode: info.mode & 0o777 };
}

/**
 * The key bindings of the kit panel in <claude-dir>/keybindings.json, with the record tenant-kit-keybindings.json.
 * The record never names less than the file holds of the kit: apply writes it before the key file, remove after it.
 */
function installKeybindings({ action, claudeDir, stamp, say }) {
  const dry = action === "plan";
  const path = join(claudeDir, KEYBINDINGS_NAME);
  const stateDir = join(claudeDir, RECORD_SUBDIR);
  const recordPath = join(stateDir, KEYBINDINGS_RECORD_NAME);
  const file = readSettings(path);
  if (Object.hasOwn(file.data, "bindings") && !Array.isArray(file.data.bindings)) {
    throw new RefusalError(`skipped: ${path} key bindings is not a list; the kit changes no key binding`);
  }
  const record = readBindingsRecord(stateDir, recordPath);
  const { next, owned, lines } = planBindings(file.data, action === "remove" ? "remove" : "apply", record.value);
  for (const line of lines) say(line);
  const saveRecord = () => {
    if (sameJson(owned, record.value) && (record.exists || owned.length === 0)) return;
    say(`write: ${recordPath}`);
    if (dry) return;
    if (!statOrNull(stateDir)) mkdirSync(stateDir, { mode: 0o700 });
    atomicWriteJson(recordPath, { version: 1, bindings: owned }, 2, record.exists ? record.mode : 0o600, undefined);
  };
  if (action !== "remove") saveRecord();
  if (sameJson(next, file.data)) {
    say(`keybindings: unchanged (${path})`);
  } else {
    say(`write: ${path}`);
    if (file.exists) say(`backup: ${createBackup(path, file.rawBytes, file.mode, stamp, dry)}`);
    if (!dry) atomicWriteJson(path, next, jsonIndent(file.rawText), file.mode, file.exists ? file.rawBytes : null);
  }
  if (action === "remove") saveRecord();
}

/** Install, preview or remove both parts. A refused part does not stop the other; the run then ends with exit 1. */
export function runInstall({ action, claudeDir, replace = false, script = STATUSLINE_SCRIPT, say = line => console.log(line) }) {
  const dirInfo = statOrNull(claudeDir);
  if (!dirInfo) {
    if (action === "remove") {
      say(`statusline: ${claudeDir} is absent; nothing to remove`);
      return 0;
    }
    throw new RefusalError(`statusline: ${claudeDir} is absent; run Claude Code once or pass an existing --claude-dir`);
  }
  if (dirInfo.isSymbolicLink()) {
    throw new RefusalError(`skipped: ${claudeDir} is a link; the kit writes nothing through it`);
  }
  if (!dirInfo.isDirectory()) {
    throw new RefusalError(`skipped: ${claudeDir} is not a folder`);
  }
  const stamp = utcStamp();
  const refused = [];
  for (const part of [installStatusLine, installKeybindings]) {
    try {
      part({ action, claudeDir, replace, script, stamp, say });
    } catch (error) {
      if (!(error instanceof RefusalError)) throw error;
      refused.push(error.message);
    }
  }
  if (refused.length) throw new RefusalError(refused.join("\n"));
  return 0;
}

/** The `statusLine` key of <claude-dir>/settings.json, with the record tenant-kit-statusline.json. */
function installStatusLine({ action, claudeDir, replace, script, stamp, say }) {
  const dry = action === "plan";
  const settingsPath = join(claudeDir, "settings.json");
  const stateDir = join(claudeDir, RECORD_SUBDIR);
  const recordPath = join(stateDir, RECORD_NAME);
  const settings = readSettings(settingsPath);
  const record = readRecord(stateDir, recordPath);
  const present = Object.hasOwn(settings.data, "statusLine");
  const owned = present && record.value !== null && sameJson(settings.data.statusLine, record.value);

  if (action === "remove") {
    if (!settings.exists) {
      say(`statusline: ${settingsPath} is absent; nothing to remove`);
      writeRecord(stateDir, recordPath, null, record.value, record.exists, record.mode, false, say);
      return 0;
    }
    if (!present) {
      say(`statusline: no statusLine key in ${settingsPath}; nothing to remove`);
      writeRecord(stateDir, recordPath, null, record.value, record.exists, record.mode, false, say);
      return 0;
    }
    if (!owned) {
      say(`skipped: ${settingsPath} key statusLine is not the one in the record ${recordPath}; leaving it unchanged`);
      writeRecord(stateDir, recordPath, null, record.value, record.exists, record.mode, false, say);
      return 0;
    }
    say("statusline: remove the ops-footer status line of the kit");
    const next = { ...settings.data };
    delete next.statusLine;
    say(`write: ${settingsPath}`);
    say(`backup: ${createBackup(settingsPath, settings.rawBytes, settings.mode, stamp, false)}`);
    atomicWriteJson(settingsPath, next, jsonIndent(settings.rawText), settings.mode, settings.rawBytes);
    writeRecord(stateDir, recordPath, null, record.value, record.exists, record.mode, false, say);
    return 0;
  }

  const scriptInfo = statOrNull(script);
  if (!scriptInfo || !scriptInfo.isFile()) {
    throw new RefusalError(`statusline: tracked script is missing at ${script}`);
  }
  const wanted = statusLineValue(script);

  if (present && !owned && !replace) {
    say(`skipped: ${settingsPath} key statusLine is not the one in the record ${recordPath}; leaving it unchanged (pass --replace to replace it)`);
    return 0;
  }

  if (present && sameJson(settings.data.statusLine, wanted)) {
    if (owned) {
      say(`statusline: unchanged (${settingsPath})`);
      return 0;
    }
    // User-owned value already equals wanted and --replace was explicitly given: adopt into record.
    say(`statusline: adopts matching statusLine in ${settingsPath}`);
    writeRecord(stateDir, recordPath, wanted, record.value, record.exists, record.mode, dry, say);
    return 0;
  }

  if (present && !owned && replace) {
    say(`replaced: ${settingsPath} key statusLine (--replace)`);
  }
  say(`statusline: ${wanted.command}`);
  const next = { ...settings.data, statusLine: wanted };
  say(`write: ${settingsPath}`);
  if (settings.exists) {
    say(`backup: ${createBackup(settingsPath, settings.rawBytes, settings.mode, stamp, dry)}`);
  }
  if (!dry) {
    atomicWriteJson(settingsPath, next, jsonIndent(settings.rawText), settings.mode, settings.exists ? settings.rawBytes : null);
  }
  writeRecord(stateDir, recordPath, wanted, record.value, record.exists, record.mode, dry, say);
  return 0;
}

function cli(argv) {
  try {
    const parsed = parseArgs(argv);
    if (parsed.help) {
      console.log(USAGE);
      return 0;
    }
    return runInstall(parsed);
  } catch (error) {
    if (error instanceof UsageError) {
      console.error(error.message);
      return 2;
    }
    if (error instanceof RefusalError) {
      console.error(error.message);
      return 1;
    }
    console.error(`install-statusline failed: ${error?.code ?? error?.message ?? "error"}`);
    return 1;
  }
}

const entry = (() => { try { return realpathSync(process.argv[1] ?? ""); } catch { return ""; } })();
if (entry === SELF) process.exitCode = cli(process.argv.slice(2));
