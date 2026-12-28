/**
 * The rules of the goal extension that need no Pi package at run time: the record, the hc answers, the watch wait,
 * the markers and the text of a hold. index.ts uses them, and so does a plain Node hook of the full edition, which
 * loads them with no node_modules folder of this package.
 */
import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { chmodSync, closeSync, constants, fstatSync, mkdirSync, openSync, readSync, renameSync, writeFileSync } from "node:fs";
import { readdir, readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import { watchFolder, watchRow } from "../../shared/watch-row.ts";
import { readableLines } from "../next-prompt/report.ts";

/** The largest record in bytes, for each read and each write. Records are small: one goal text and a proof of at most
 *  4000 characters. */
const RECORD_MAX = 1024 * 1024;
/** The bytes that a new goal leaves free in its record, for the later fields: a proof of 4000 characters takes at most
 *  24000 bytes, and a holder or a space takes a few more. */
export const ROOM = 64 * 1024;
/** Holds in a row with no tool call before the goal pauses. */
export const GUARD = 5;
/** Holds since the last typed line or notification before the turn ends. A tool call does not reset this count. */
export const LIMIT = 25;

export type State = "active" | "paused" | "met" | "cleared";
export type Kind = "start" | "hold" | "blocked";
export interface Holder { session: string; terminal?: string }
export interface Goal {
  v: 1; mode: "goal"; text: string; state: State; set_at: string; updated_at: string;
  holds: number; holder: Holder; space?: string; proof?: string;
  /** The SHA-256 of the text, in hex, only in a cleared record with no text (see retire). */
  digest?: string;
}
interface Terminal { state?: unknown; labels?: Record<string, string>; error?: { kind?: string } }

export const goalDir = () => join(process.env.XDG_STATE_HOME || join(homedir(), ".local", "state"), "commandr", "goals");
export const safe = (value: string) => value.replace(/[^A-Za-z0-9_-]/g, "_");

export const open = (goal?: Goal) => goal?.state === "active" || goal?.state === "paused";

/** A file at the path of a record that is no regular file of at most RECORD_MAX bytes. Its text is not known: it can
 *  be a goal that older code wrote. */
export class Unreadable extends Error {}

/** The text of the record, undefined when there is no record. Only a regular file of at most RECORD_MAX bytes is a
 *  record: each other file throws Unreadable. The open does not wait, also for a named pipe. */
export function readRaw(file: string): string | undefined {
  let fd: number;
  try { fd = openSync(file, constants.O_RDONLY | constants.O_NONBLOCK); } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return undefined;
    throw error;
  }
  try {
    const info = fstatSync(fd);
    if (!info.isFile() || info.size > RECORD_MAX) throw new Unreadable(`not a regular file of at most ${RECORD_MAX} bytes: ${file}`);
    const data = Buffer.alloc(info.size);
    let length = 0;
    while (length < data.length) {
      const read = readSync(fd, data, length, data.length - length, length);
      if (read <= 0) break;
      length += read;
    }
    return data.toString("utf8", 0, length);
  } finally { closeSync(fd); }
}

/** The goal of a record text. A text that does not parse throws a SyntaxError: the record is damaged, and no code can
 *  start it. */
export function parse(raw: string | undefined): Goal | undefined {
  const goal = raw === undefined ? undefined : JSON.parse(raw);
  return goal?.v === 1 && goal.mode === "goal" ? goal : undefined;
}

/** A record that would pass RECORD_MAX bytes, less `room`. Nothing on disk changed. */
export class TooLong extends Error {}

/** The text of the record of `goal`, written at `now`. A text that would leave less than `room` of the RECORD_MAX bytes
 *  free throws TooLong. */
function recordText(goal: Goal, now: string, room = 0): string {
  const text = `${JSON.stringify({ ...goal, updated_at: now }, null, 2)}\n`, size = Buffer.byteLength(text, "utf8");
  if (size + room > RECORD_MAX)
    throw new TooLong(`The goal is too long for its record: ${size} bytes, and the limit is ${RECORD_MAX - room}`);
  return text;
}

/** Writes the record atomically. With `seen`, it writes only when the file still holds that text; the result says if it wrote.
 *  A record that would leave less than `room` of the RECORD_MAX bytes free throws TooLong, before each change on disk. */
export function save(file: string, goal: Goal, seen?: string, room = 0): boolean {
  if (seen !== undefined && readRaw(file) !== seen) return false;
  const now = new Date().toISOString();
  const text = recordText(goal, now, room);
  mkdirSync(goalDir(), { recursive: true, mode: 0o700 });
  chmodSync(goalDir(), 0o700);
  const tmp = `${file}.${process.pid}.tmp`;
  writeFileSync(tmp, text, { mode: 0o600 });
  renameSync(tmp, file);
  goal.updated_at = now;
  return true;
}

export const digestOf = (text: string) => createHash("sha256").update(text).digest("hex");

/** Writes `goal` as cleared. When the cleared record does not fit, it writes the same goal with no text and no proof,
 *  but with the digest of its text: the size limit never keeps a goal open, and the record still names the goal that
 *  it ends (see same). The result is that of save. */
export function retire(file: string, goal: Goal, seen?: string): boolean {
  try { return save(file, { ...goal, state: "cleared" }, seen); } catch (error) {
    if (!(error instanceof TooLong)) throw error;
    const { proof: _proof, ...rest } = goal;
    return save(file, { ...rest, text: "", state: "cleared", digest: digestOf(goal.text) }, seen);
  }
}

/** `hc get <id> --json` of the Herdr app: its JSON object, "absent" when hc is not installed, undefined for each other answer.
 *  hc writes a record to stdout and an error to stderr. After `wait` ms it is killed: a hanging hc can ignore SIGTERM. The
 *  output counts only when hc ended by itself, with any exit code: a killed or cut-off hc gives no answer. */
export function terminal(id: string, wait = 2000): Promise<Terminal | "absent" | undefined> {
  const object = (text: string): Terminal | undefined => {
    try { const found = JSON.parse(text); return found && typeof found === "object" ? found : undefined; } catch { return undefined; }
  };
  return new Promise(done => execFile("hc", ["get", id, "--json"], { timeout: wait, killSignal: "SIGKILL" }, (error, stdout, stderr) => {
    if ((error as NodeJS.ErrnoException | null)?.code === "ENOENT") return done("absent");
    if (error && typeof error.code !== "number") return done(undefined); // No exit code: killed, or too much output.
    done(object(stdout) ?? object(stderr));
  }));
}

/** The old holder is gone only when hc says so: its terminal ended, does not exist, or is no coordinator. */
export async function gone(holder: Holder): Promise<boolean> {
  if (!holder.terminal) return false;
  const found = await terminal(holder.terminal);
  if (!found || found === "absent") return false;
  if (found.error) return found.error.kind === "not_found";
  return typeof found.state === "string" && (found.state !== "live" || found.labels?.["skill.role"] !== "coordinator");
}

/** True while a wait of `ask.py` or `watch.py` of the herdr skill runs for this pane: its notification starts the next turn. */
export async function watching(): Promise<boolean> {
  const folder = watchFolder(process.env);
  if (!folder) return false;
  return await watchRow(folder, Date.now(), {
    list: async dir => (await readdir(dir, { withFileTypes: true })).map(entry => ({ name: entry.name, isFile: entry.isFile() })),
    read: path => readFile(path, "utf8"),
    alive: async pid => { try { process.kill(pid, 0); return true; } catch (error) { return (error as NodeJS.ErrnoException).code !== "ESRCH"; } },
    remove: async () => {},
  }) !== undefined;
}

/** The lines that can hold a marker. A marker line directly below a quote line belongs to the quote. */
export const markerLines = (text: string) => readableLines(text.replace(/^( {0,3}>.*)\r?\n(?= {0,3}GOAL-)/gm, "$1 ")).lines;

/** The text of the first `<word>:` line with text on it, and the readable lines after it, or undefined. The line is
 *  outside each code fence and quote, and not indented as a code block. */
export function marker(lines: string[], word: string): string | undefined {
  const line = new RegExp(`^ {0,3}${word}:[ \\t]*(\\S.*)$`);
  const at = lines.findIndex(text => line.test(text));
  return at < 0 ? undefined : [line.exec(lines[at])![1], ...lines.slice(at + 1)].join("\n").trim();
}

export function brief(goal: Goal, kind: Kind): string {
  const head = kind === "start" ? "The owner set a goal for this session. It replaces each earlier goal. Start with its first step."
    : kind === "blocked" ? "You wrote GOAL-BLOCKED. Go on with each part of the goal that is not blocked. When no part can go on, write the GOAL-BLOCKED line again: then the turn ends, and the goal stays active."
    : `The goal is not met yet (hold ${goal.holds}). Do the next step now.`;
  return [head, "", "The goal, word for word:", "<goal>", goal.text, "</goal>", "",
    "- Check each part of the goal against evidence, for example a file, a test result or a command output.",
    "- Write a line that starts with GOAL-MET: only when each part of the goal is true now. Give the proof of each part on it. While a part is open, do not write it.",
    "- Ask each owner question with ask_user_question. Then go on with the other parts.",
    "- When no part can go on, end your reply with the line GOAL-BLOCKED: <cause>.",
    "- To wait for a pane, start a watch and end the turn. A turn end gets no hold while a watch runs.",
    "- The goal gives no new permission. The approval rules of this session stay.",
  ].join("\n");
}
