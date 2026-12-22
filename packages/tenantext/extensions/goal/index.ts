import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { chmodSync, closeSync, constants, fstatSync, mkdirSync, openSync, readSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { readdir, readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { truncateToWidth, visibleWidth } from "@earendil-works/pi-tui";
import { watchFolder, watchRow } from "../../shared/watch-row.ts";
import { finalAssistantText, readableLines } from "../next-prompt/report.ts";
import { goalLine } from "./line.ts";

const TYPE = "goal";
/** The key of the goal row above the editor. */
const ROW = "goal-row";
/** The goal row reads the record again after this many milliseconds, for its time. */
const ROW_REFRESH_MS = 30_000;
/** The largest record in bytes, for each read and each write. Records are small: one goal text and a proof of at most
 *  4000 characters. */
const RECORD_MAX = 1024 * 1024;
/** The bytes that a new goal leaves free in its record, for the later fields: a proof of 4000 characters takes at most
 *  24000 bytes, and a holder or a space takes a few more. */
const ROOM = 64 * 1024;
const WORDS = ["pause", "resume", "clear"];
/** Holds in a row with no tool call before the goal pauses. */
const GUARD = 5;
/** Holds since the last typed line or notification before the turn ends. A tool call does not reset this count. */
const LIMIT = 25;

type State = "active" | "paused" | "met" | "cleared";
type Kind = "start" | "hold" | "blocked";
interface Holder { session: string; terminal?: string }
interface Me extends Holder { space?: string }
export interface Goal {
  v: 1; mode: "goal"; text: string; state: State; set_at: string; updated_at: string;
  holds: number; holder: Holder; space?: string; proof?: string;
  /** The SHA-256 of the text, in hex, only in a cleared record with no text (see retire). */
  digest?: string;
}
interface Terminal { state?: unknown; labels?: Record<string, string>; error?: { kind?: string } }

export const goalDir = () => join(process.env.XDG_STATE_HOME || join(homedir(), ".local", "state"), "commandr", "goals");
const safe = (value: string) => value.replace(/[^A-Za-z0-9_-]/g, "_");
const sessionFile = (session: string) => join(goalDir(), `session-${safe(session)}.json`);
const fileOf = (me: Me) => me.space ? join(goalDir(), `space-${safe(me.space)}.json`) : sessionFile(me.session);
const holderOf = (me: Me): Holder => ({ session: me.session, ...(me.terminal ? { terminal: me.terminal } : {}) });
const open = (goal?: Goal) => goal?.state === "active" || goal?.state === "paused";
/** True when this session holds the goal: a space goal by its terminal, each other goal by its session. */
const heldBy = (me: Me, goal: Goal) => me.space ? goal.holder.terminal === me.terminal : goal.holder.session === me.session;
const errorText = (error: unknown) => error instanceof Error ? error.message : String(error);

/** A file at the path of a record that is no regular file of at most RECORD_MAX bytes. Its text is not known: it can
 *  be a goal that older code wrote. */
class Unreadable extends Error {}

/** The text of the record, undefined when there is no record. Only a regular file of at most RECORD_MAX bytes is a
 *  record: each other file throws Unreadable. The open does not wait, also for a named pipe. */
function readRaw(file: string): string | undefined {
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
function parse(raw: string | undefined): Goal | undefined {
  const goal = raw === undefined ? undefined : JSON.parse(raw);
  return goal?.v === 1 && goal.mode === "goal" ? goal : undefined;
}

/** A record that would pass RECORD_MAX bytes, less `room`. Nothing on disk changed. */
class TooLong extends Error {}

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
function save(file: string, goal: Goal, seen?: string, room = 0): boolean {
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

const digestOf = (text: string) => createHash("sha256").update(text).digest("hex");

/** Writes `goal` as cleared. When the cleared record does not fit, it writes the same goal with no text and no proof,
 *  but with the digest of its text: the size limit never keeps a goal open, and the record still names the goal that
 *  it ends (see same). The result is that of save. */
function retire(file: string, goal: Goal, seen?: string): boolean {
  try { return save(file, { ...goal, state: "cleared" }, seen); } catch (error) {
    if (!(error instanceof TooLong)) throw error;
    const { proof: _proof, ...rest } = goal;
    return save(file, { ...rest, text: "", state: "cleared", digest: digestOf(goal.text) }, seen);
  }
}

const create = (me: Me, text: string, state: State, now = new Date().toISOString()): Goal =>
  ({ v: 1, mode: "goal", text, state, set_at: now, updated_at: now, holds: 0, holder: holderOf(me), ...(me.space ? { space: me.space } : {}) });

/** `hc get <id> --json` of the Herdr app: its JSON object, "absent" when hc is not installed, undefined for each other answer.
 *  hc writes a record to stdout and an error to stderr. */
function terminal(id: string): Promise<Terminal | "absent" | undefined> {
  const object = (text: string): Terminal | undefined => {
    try { const found = JSON.parse(text); return found && typeof found === "object" ? found : undefined; } catch { return undefined; }
  };
  return new Promise(done => execFile("hc", ["get", id, "--json"], { timeout: 2000 }, (error, stdout, stderr) => {
    if ((error as NodeJS.ErrnoException | null)?.code === "ENOENT") return done("absent");
    done(object(stdout) ?? object(stderr));
  }));
}

/** A coordinator in a Herdr terminal keys its goal by the space, each other session by its session id, also with an ID of
 *  a terminal that does not exist any more. A terminal with the label skill.handoff is no coordinator yet: its handoff
 *  removes the label after the commit, so the goal of the space stays out of the acceptance turn.
 *  Undefined in a Herdr terminal when hc gives no usable answer (a timeout, no JSON, no state): the key is not known. */
async function whoAmI(ctx: ExtensionContext): Promise<Me | undefined> {
  const session = ctx.sessionManager.getSessionId();
  const id = process.env.HC_TERMINAL_ID;
  if (!id) return { session };
  const found = await terminal(id);
  if (found === "absent" || found?.error?.kind === "not_found") return { session, terminal: id };
  if (typeof found?.state !== "string") return undefined;
  const labels = found.labels ?? {};
  const space = labels["skill.role"] === "coordinator" && !("skill.handoff" in labels) ? labels["herdr.space"] : undefined;
  return { session, terminal: id, ...(space ? { space } : {}) };
}

/** True while a wait of the herdr skill runs for this pane and the goal record of this session or its space is
 *  active: the notification of the wait starts the next turn. It changes nothing. A damaged record throws. */
export async function goalWaits(ctx: ExtensionContext): Promise<boolean> {
  if (!await watching()) return false;
  const me = await whoAmI(ctx);
  return !!me && parse(readRaw(fileOf(me)))?.state === "active";
}

/** Clears the open goal of the session itself, so that it never starts later on its own. It returns the text of that goal.
 *  A session record that does not parse has no goal to clear: it never starts. An unreadable record throws (see
 *  clearBlind). */
function clearOwn(me: Me): string | undefined {
  const goal = ownGoal(me);
  if (!goal) return undefined;
  retire(sessionFile(me.session), goal);
  return goal.text;
}

/** The open goal of the session record. A record that does not parse has none; an unreadable record throws. */
function ownGoal(me: Me): Goal | undefined {
  let goal: Goal | undefined;
  try { goal = parse(readRaw(sessionFile(me.session))); } catch (error) {
    if (error instanceof SyntaxError) return undefined;
    throw error;
  }
  return open(goal) ? goal : undefined;
}

/** Replaces the session record with a cleared record, and never reads it: the way out of an unreadable record. */
const clearBlind = (me: Me) => save(sessionFile(me.session), create(me, "", "cleared"));

/** The same goal in two records: the move to the space copied it. A cleared record with no text names its goal by
 *  the digest of the text (see retire). */
const same = (a: Goal, b: Goal | undefined) => b !== undefined && a.set_at === b.set_at
  && (a.text === b.text || (b.digest !== undefined && b.digest === digestOf(a.text)));

/** Where a coordinator stands. `stuck` gives the cause when the session record may hold an open goal that did not move
 *  or clear; then this command or turn end acts on no goal, and the next one tries again. `goal` is that goal when it was
 *  read. `copied` is true when the space record holds the copy of that goal already. `cleared` is the notice of a
 *  `/goal clear` that cleared the goal of the session in its place. */
interface Where { me: Me; stuck?: string; goal?: Goal; copied?: boolean; cleared?: string }

/** `/goal clear` of the goal of the session: it clears the session record first, then a copy of the same goal that a
 *  move left in the space record. Without `goal` (an unreadable record) it replaces the session record and reads it not.
 *  The other goal of the space stays. The result is the notice. */
function clearSession(me: Me, goal: Goal | undefined): string {
  if (!goal) { clearBlind(me); return "The goal record of this session is replaced with a cleared one. No other goal changed."; }
  clearOwn(me);
  const file = fileOf(me);
  let raw: string | undefined, space: Goal | undefined;
  try { raw = readRaw(file); space = parse(raw); } catch (error) {
    throw new Error(`The goal of this session is cleared, but the space record cannot be read: ${errorText(error)}`);
  }
  if (!open(space) || !same(goal, space)) return `The goal of this session is cleared. No other goal changed. It was: ${goal.text}`;
  if (!retire(file, space!, raw))
    throw new Error("The goal of this session is cleared, but the space record changed during the clear: type /goal clear again");
  return `The goal of this session and its copy in the space are cleared. It was: ${goal.text}`;
}

/** Who this session is. An open goal that a coordinator set for its own session moves to the space. When the space has
 *  an open goal, that one stays, and the goal of the session is cleared. With `clear`, the goal of the session is cleared
 *  in its place and never moves: a clear never writes an open copy. A read of the session record that fails, other than
 *  for no file or a text that does not parse, is no absence: it gives `stuck`. So does a failed read of the space record
 *  other than for damage, which has its own repair (see the command). */
async function locate(ctx: ExtensionContext, clear = false): Promise<Where | undefined> {
  const me = await whoAmI(ctx);
  if (!me?.space) return me && { me };
  const own = sessionFile(me.session);
  let goal: Goal | undefined, space: Goal | undefined;
  try { goal = parse(readRaw(own)); } catch (error) {
    if (!(error instanceof SyntaxError)) return { me, stuck: `The goal record of this session cannot be read: ${errorText(error)}` };
  }
  if (!goal || !open(goal)) return { me };
  try { space = parse(readRaw(fileOf(me))); } catch (error) {
    // A damaged space record stays in its place. Each later read of it fails the same way, so no caller uses another record.
    if (error instanceof SyntaxError || error instanceof Unreadable) return { me };
    return { me, stuck: `The goal record of the space cannot be read: ${errorText(error)}`, goal };
  }
  // True when the space record holds an open copy of the goal of the session.
  let copied = same(goal, space) && open(space);
  try {
    if (open(space) && !same(goal, space)) {
      ctx.ui.notify(`The space has a goal already, so the goal of this session is cleared. It was: ${clearOwn(me)}`, "warning");
    } else if (clear) {
      return { me, cleared: clearSession(me, goal) };
    } else {
      // The copy goes first, then the session record goes. A copy that is there already is the goal of the space.
      if (!same(goal, space)) { save(fileOf(me), { ...goal, space: me.space, holder: holderOf(me) }); copied = true; }
      try { unlinkSync(own); } catch { clearOwn(me); }
      if (copied) ctx.ui.notify("The goal of this session is now the goal of the space.", "info");
    }
  } catch (error) {
    return { me, stuck: errorText(error), goal, copied };
  }
  return { me };
}

/** The notice of a goal of the session that stays in its session record (see locate). */
const stuckNote = (cause: string, copied = false) => copied
  ? `${cause}. The goal of this session is also the goal of the space now, but its session record stays. `
    + "The next goal command or turn end removes it. Type /goal clear to clear both."
  : `${cause}. The goal of this session stays in its session record, and no goal changed. `
    + "The next goal command or turn end tries again. Type /goal clear to clear the goal of this session.";

/** The old holder is gone only when hc says so: its terminal ended, does not exist, or is no coordinator. */
async function gone(holder: Holder): Promise<boolean> {
  if (!holder.terminal) return false;
  const found = await terminal(holder.terminal);
  if (!found || found === "absent") return false;
  if (found.error) return found.error.kind === "not_found";
  return typeof found.state === "string" && (found.state !== "live" || found.labels?.["skill.role"] !== "coordinator");
}

/** True while a wait of `ask.py` or `watch.py` of the herdr skill runs for this pane: its notification starts the next turn. */
async function watching(): Promise<boolean> {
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
const markerLines = (text: string) => readableLines(text.replace(/^( {0,3}>.*)\r?\n(?= {0,3}GOAL-)/gm, "$1 ")).lines;

/** The text of the first `<word>:` line with text on it, and the readable lines after it, or undefined. The line is
 *  outside each code fence and quote, and not indented as a code block. */
function marker(lines: string[], word: string): string | undefined {
  const line = new RegExp(`^ {0,3}${word}:[ \\t]*(\\S.*)$`);
  const at = lines.findIndex(text => line.test(text));
  return at < 0 ? undefined : [line.exec(lines[at])![1], ...lines.slice(at + 1)].join("\n").trim();
}

function brief(goal: Goal, kind: Kind): string {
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

/** The goal message. `set_at` in its details tells a later turn end which goal this session got last. */
const message = (goal: Goal, kind: Kind) => ({ customType: TYPE, content: brief(goal, kind), display: true, details: { set_at: goal.set_at } });
const got = (branch: readonly unknown[], goal: Goal) => {
  const messages = branch as ReadonlyArray<{ type?: string; customType?: string; details?: { set_at?: unknown } }>;
  return messages.filter(entry => entry.type === "custom_message" && entry.customType === TYPE).at(-1)?.details?.set_at === goal.set_at;
};

const age = (iso: string, minutes = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000))) =>
  minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;

export default function goalExtension(pi: ExtensionAPI): void {
  let streak = 0; // Holds since the last tool call or run start.
  let runHolds = 0; // Holds since the last run start: a typed line or a notification.
  let blockedHeld = false; // True after the one hold of this run for a GOAL-BLOCKED line.
  const reset = () => { streak = 0; runHolds = 0; blockedHeld = false; };
  let known: Me | undefined; // Who this session is: the last usable answer of locate, or of whoAmI at the session start.
  let ui: ExtensionContext | undefined; // The context of the session start, for the timer of the goal row.
  let shown: string | undefined; // The text of the goal row on the screen.
  let timer: NodeJS.Timeout | undefined;

  /** The goal row above the editor: the open goal that this session holds, with its time. It reads only the record
   *  files of `known`, never hc. When the space of a coordinator has no open goal, the row shows the open goal of the
   *  session record: the next command or turn end moves it to the space (see locate). When that move fails, that
   *  command or turn end acts on no record, and the next one tries again. A fault gives no row and never stops the
   *  turn. */
  function showRow(ctx = ui) {
    if (ctx?.mode !== "tui") return;
    let row: string | undefined;
    try {
      let goal = known ? parse(readRaw(fileOf(known))) : undefined;
      if (goal && open(goal) && !heldBy(known!, goal)) goal = undefined;
      else if (!open(goal) && known?.space) goal = parse(readRaw(sessionFile(known.session)));
      if (goal && open(goal)) row = goalLine(goal.state as "active" | "paused", goal.set_at);
    } catch { /* A damaged record shows no row: /goal tells about it. */ }
    if (row === shown) return;
    try {
      // A new widget goes past the other widgets above the editor: the row stays next to the editor.
      ctx.ui.setWidget(ROW, row === undefined ? undefined : (_tui, theme) => ({
        render: (width: number) => {
          const text = truncateToWidth(row, width, "");
          return [" ".repeat(Math.max(0, width - visibleWidth(text))) + theme.fg("accent", text)];
        },
        invalidate() {},
      }), { placement: "aboveEditor" });
      shown = row;
    } catch { /* A stale UI must not stop a turn. */ }
  }

  pi.on("session_start", (_event, ctx) => {
    ui = ctx; shown = undefined; known = undefined;
    clearInterval(timer);
    if (ctx.mode !== "tui") return;
    // One hc call at the start; later only a command and a turn end ask hc again.
    void whoAmI(ctx).then(me => { known ??= me; showRow(); }, () => undefined);
    timer = setInterval(() => showRow(), ROW_REFRESH_MS);
    timer.unref?.();
  });
  pi.on("session_shutdown", () => { clearInterval(timer); ui = undefined; });

  /** An idle agent starts the goal now. A working agent gets the goal at the end of a turn, from the record. A manual
   *  compaction and an aborted turn have no such end: then the next typed line or notification starts the goal. */
  function begin(goal: Goal, ctx: ExtensionContext) {
    if (ctx.isIdle()) pi.sendMessage(message(goal, "start"), { triggerTurn: true });
    else ctx.ui.notify("Pi works now. The goal starts at the end of this turn, or with the next typed line or notification.", "info");
  }

  /** The active goal that this session holds, or takes from a gone holder of its space, with the record text as read. */
  async function load(ctx: ExtensionContext) {
    const where = await locate(ctx);
    if (!where) return undefined;
    const { me, stuck } = where;
    known = me;
    if (stuck !== undefined) { ctx.ui.notify(stuckNote(stuck, where.copied), "warning"); return undefined; }
    const file = fileOf(me), raw = readRaw(file), goal = parse(raw);
    if (!goal || goal.state !== "active") return undefined;
    const mine = heldBy(me, goal);
    if (!mine && (!me.space || !(await gone(goal.holder)))) return undefined;
    return { me, file, raw: raw!, goal, took: !mine };
  }

  pi.registerCommand("goal", {
    description: "Keep the session working until a goal is met: /goal <text>, /goal, /goal pause|resume|clear",
    getArgumentCompletions: prefix => WORDS.filter(word => word.startsWith(prefix)).map(word => ({ value: word, label: word })),
    handler: async (args, ctx) => {
      try {
        const arg = args.trim(), where = await locate(ctx, arg === "clear");
        if (!where) return ctx.ui.notify("hc gave no usable answer, so the goal record is not known. Nothing changed. Try again.", "warning");
        const { me, stuck } = where;
        known = me;
        // An open goal of the session did not move or clear: only /goal clear acts, on that goal alone.
        if (stuck !== undefined) {
          if (arg !== "clear") return ctx.ui.notify(stuckNote(stuck, where.copied), "warning");
          return ctx.ui.notify(clearSession(me, where.goal), "info");
        }
        if (where.cleared !== undefined) return ctx.ui.notify(where.cleared, "info");
        const file = fileOf(me);
        let goal: Goal | undefined, damaged = false;
        try { goal = parse(readRaw(file)); } catch (error) {
          if (!(error instanceof SyntaxError || error instanceof Unreadable)) throw error;
          if (arg === "clear") {
            // The goal of the session goes first: when a step fails, no open goal is left behind a cleared record.
            const own = me.space ? clearOwn(me) : undefined;
            try { save(file, create(me, "", "cleared")); } catch (failed) {
              if (own === undefined) throw failed;
              return ctx.ui.notify(`The goal of this session is cleared. The damaged space record stays: ${errorText(failed)}. `
                + "Type /goal clear again to replace it.", "warning");
            }
            return ctx.ui.notify("Goal cleared. A new record replaces the damaged one.", "info");
          }
          if (!arg || WORDS.includes(arg)) return ctx.ui.notify(`The goal record is damaged: ${file}. /goal clear or /goal <text> writes a new one.`, "warning");
          damaged = true;
        }
        if (!arg) {
          if (!goal) return ctx.ui.notify("No goal. Set one with /goal <text>.", "info");
          const other = goal.holder.terminal && goal.holder.terminal !== me.terminal ? goal.holder.terminal : undefined;
          const take = other && goal.state === "active" ? " Type /goal resume to hold it here." : "";
          const proof = goal.proof ? `\nProof: ${goal.proof}` : "";
          return ctx.ui.notify(`Goal: ${goal.state}, set ${age(goal.set_at)} ago, ${goal.holds} holds, held ${other ? `by terminal ${other}` : "here"}.${take}\n${goal.text}${proof}`, "info");
        }
        if (WORDS.includes(arg)) {
          if (!goal || goal.state === "cleared") return ctx.ui.notify("No goal to change. Set one with /goal <text>.", "warning");
          if (arg === "clear") retire(file, goal);
          else {
            goal.state = arg === "pause" ? "paused" : "active";
            if (arg === "resume") { goal.holder = holderOf(me); delete goal.proof; reset(); }
            save(file, goal);
          }
          ctx.ui.notify(`Goal ${arg === "clear" ? "cleared" : goal.state}.`, "info");
          if (arg === "resume") begin(goal, ctx);
          return;
        }
        // The damaged space record skipped the move of the goal of the session (see locate). A new goal there waits for
        // an explicit /goal clear of that goal: a write that fails between the two records never loses its text, and
        // two open goals never stay.
        if (damaged && me.space && ownGoal(me))
          return ctx.ui.notify(`The goal record of the space is damaged: ${file}, and this session has an open goal. `
            + "Nothing changed. Type /goal clear, then set the new goal.", "warning");
        const next = create(me, arg, "active");
        save(file, next, undefined, ROOM);
        reset();
        ctx.ui.notify(open(goal) ? `Goal replaced. The old goal was: ${goal!.text}` : "Goal set.", "info");
        begin(next, ctx);
      } catch (error) {
        if (error instanceof TooLong) ctx.ui.notify(`${error.message}. The record stays as it was.`, "warning");
        else ctx.ui.notify(`goal: ${errorText(error)}`, "error");
      } finally {
        showRow(ctx);
      }
    },
  });

  pi.on("tool_execution_end", () => { streak = 0; });
  // A typed line or a notification starts a run: new counts, and a new hold for a GOAL-BLOCKED line.
  pi.on("before_agent_start", () => reset());

  pi.on("agent_before_settle", async (event, ctx) => {
    if (ctx.mode !== "tui" || event.outcome !== "completed" || event.continue || ctx.hasPendingMessages()) return;
    try {
      const found = await load(ctx);
      if (!found) return;
      const { me, file, raw, goal } = found;
      const branch = ctx.sessionManager.getBranch();
      // A session that never got the text of this goal gets it now, also while a watch runs.
      let kind: Kind = "start";
      if (got(branch, goal)) {
        const lines = markerLines(finalAssistantText(branch) ?? "");
        const proof = marker(lines, "GOAL-MET");
        if (proof) {
          goal.state = "met"; goal.proof = proof.slice(0, 4000);
          if (save(file, goal, raw)) ctx.ui.notify("Goal met. /goal shows the proof.", "info");
          return;
        }
        if (await watching()) return;
        const blocked = marker(lines, "GOAL-BLOCKED") !== undefined;
        if (blocked && blockedHeld) return;
        kind = blocked ? "blocked" : "hold";
      }
      if (streak >= GUARD) {
        goal.state = "paused";
        if (save(file, goal, raw)) ctx.ui.notify(`Goal paused: ${GUARD} holds in a row with no tool call. Type /goal resume to go on.`, "warning");
        return;
      }
      if (runHolds >= LIMIT)
        return ctx.ui.notify(`The turn ends: ${LIMIT} holds since the last typed line or notification. The goal stays active. The next typed line or notification goes on.`, "warning");
      // A message that came during the checks starts the next run; then no hold.
      if (ctx.hasPendingMessages()) return;
      goal.holds++; goal.holder = holderOf(me);
      if (!save(file, goal, raw)) return;
      streak++; runHolds++;
      if (kind === "blocked") blockedHeld = true;
      if (found.took) ctx.ui.notify("This session now holds the goal of the space.", "info");
      return { entries: [...event.entries, { type: "custom_message" as const, ...message(goal, kind) }], continue: true };
    } catch (error) {
      ctx.ui.notify(`goal: ${errorText(error)}. The turn ends with no hold.`, "warning");
      return;
    }
  });
  // The goal row follows each change of the record at a turn end: GOAL-MET, the loop guard, a goal that this session took.
  pi.on("agent_before_settle", (_event, ctx) => { showRow(ctx); });
}
