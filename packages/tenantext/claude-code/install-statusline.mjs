#!/usr/bin/env node
/**
 * Install, preview or remove the tracked Claude Code status line in <claude-dir>/settings.json.
 *
 * Usage:
 *   node packages/tenantext/claude-code/install-statusline.mjs plan   [--claude-dir DIR] [--replace]
 *   node packages/tenantext/claude-code/install-statusline.mjs apply  [--claude-dir DIR] [--replace]
 *   node packages/tenantext/claude-code/install-statusline.mjs remove [--claude-dir DIR]
 *
 * Ownership follows scripts/kit_agy.py (Status line): the record <claude-dir>/tenantext/tenant-kit-statusline.json
 * holds {"version": 1, "statusLine": <object or null>}. A statusLine in settings.json is the kit's only while it
 * equals the recorded object as JSON. Without --replace, a user's statusLine stays untouched. Before modifying an
 * existing settings.json, one backup settings.json.bak-<UTC time> is created with O_EXCL.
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

const SELF = realpathSync(fileURLToPath(import.meta.url));
export const STATUSLINE_SCRIPT = join(dirname(SELF), "scripts", "statusline-pi-footer.mjs");
export const RECORD_SUBDIR = "tenantext";
export const RECORD_NAME = "tenant-kit-statusline.json";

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
  let claudeDir;
  if (claudeDirArg !== undefined) {
    if (!claudeDirArg.trim()) throw new UsageError("--claude-dir must not be empty.");
    claudeDir = resolve(expandHome(claudeDirArg, home));
  } else if (env.CLAUDE_CONFIG_DIR) {
    if (!isAbsolute(env.CLAUDE_CONFIG_DIR)) {
      throw new UsageError("CLAUDE_CONFIG_DIR must be an absolute path.");
    }
    claudeDir = resolve(env.CLAUDE_CONFIG_DIR);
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

export function runInstall({ action, claudeDir, replace = false, script = STATUSLINE_SCRIPT, say = line => console.log(line) }) {
  const dry = action === "plan";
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

  const settingsPath = join(claudeDir, "settings.json");
  const stateDir = join(claudeDir, RECORD_SUBDIR);
  const recordPath = join(stateDir, RECORD_NAME);
  const settings = readSettings(settingsPath);
  const record = readRecord(stateDir, recordPath);
  const stamp = utcStamp();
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
