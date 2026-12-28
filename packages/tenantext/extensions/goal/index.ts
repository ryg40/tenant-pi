import { unlinkSync } from "node:fs";
import { join } from "node:path";
import type { AgentBeforeSettleEvent, ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { truncateToWidth, visibleWidth } from "@earendil-works/pi-tui";
import { finalAssistantText } from "../next-prompt/report.ts";
import { handoffRow } from "../../shared/handoff-row.ts";
import { handoffOrder, limitFirst, rowLimit } from "./limit.ts";
import { goalLine } from "./line.ts";
import {
  brief, digestOf, gone, goalDir, GUARD, LIMIT, marker, markerLines, open, parse, readRaw, retire, ROOM, safe, save,
  terminal, TooLong, Unreadable, watching, type Goal, type Holder, type Kind, type State,
} from "./rules.ts";

export { goalDir, type Goal };

const TYPE = "goal";
/** The key of the widget above the editor: the goal row and the handoff row. */
const ROW = "goal-row";
/** The rows read the record and the context limit again after this many milliseconds. */
const ROW_REFRESH_MS = 30_000;
const WORDS = ["pause", "resume", "clear"];
interface Me extends Holder { space?: string }
const sessionFile = (session: string) => join(goalDir(), `session-${safe(session)}.json`);
const fileOf = (me: Me) => me.space ? join(goalDir(), `space-${safe(me.space)}.json`) : sessionFile(me.session);
const holderOf = (me: Me): Holder => ({ session: me.session, ...(me.terminal ? { terminal: me.terminal } : {}) });
/** True when this session holds the goal: a space goal by its terminal, each other goal by its session. */
const heldBy = (me: Me, goal: Goal) => me.space ? goal.holder.terminal === me.terminal : goal.holder.session === me.session;
const errorText = (error: unknown) => error instanceof Error ? error.message : String(error);

const create = (me: Me, text: string, state: State, now = new Date().toISOString()): Goal =>
  ({ v: 1, mode: "goal", text, state, set_at: now, updated_at: now, holds: 0, holder: holderOf(me), ...(me.space ? { space: me.space } : {}) });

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
 *  `/goal clear` that cleared the goal of the session in its place; `goal` is then that goal. `ended` is the text of the
 *  goal of the session that a `/goal clear` cleared while the space has another open goal, which is still to clear. */
interface Where { me: Me; stuck?: string; goal?: Goal; copied?: boolean; cleared?: string; ended?: string }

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
 *  other than for damage, which has its own repair (see the command). `tell` gives the model the end of a goal that the
 *  goal of the space replaced. */
async function locate(ctx: ExtensionContext, tell: (text?: string) => void, clear = false): Promise<Where | undefined> {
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
      if (clear) { clearOwn(me); return { me, ended: goal.text }; }
      ctx.ui.notify(`The space has a goal already, so the goal of this session is cleared. It was: ${clearOwn(me)}`, "warning");
      tell(goal.text);
    } else if (clear) {
      return { me, cleared: clearSession(me, goal), goal };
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

/** The goal message. `set_at` in its details tells a later turn end which goal this session got last. */
const message = (goal: Goal, kind: Kind) => ({ customType: TYPE, content: brief(goal, kind), display: true, details: { set_at: goal.set_at } });
const goalMessages = (branch: readonly unknown[]) =>
  (branch as ReadonlyArray<{ type?: string; customType?: string; details?: { set_at?: unknown; cleared?: boolean } }>)
    .filter(entry => entry.type === "custom_message" && entry.customType === TYPE);
/** A message about a cleared goal is no goal message: it can come after the message of the goal that stays. */
const got = (branch: readonly unknown[], goal: Goal) =>
  goalMessages(branch).filter(entry => !entry.details?.cleared).at(-1)?.details?.set_at === goal.set_at;

/** The message that a goal is cleared. Its text is still in the context of the model. With `text`, the start of the
 *  goal names it, because another goal can stay open. */
const clearedMessage = (text?: string) => ({
  customType: TYPE, display: true, details: { cleared: true },
  content: [text === undefined ? "Each earlier goal of this session is cleared." : "This goal is cleared:",
    ...(text === undefined ? [] : ["<cleared-goal>", text.length > 200 ? `${[...text.slice(0, 400)].slice(0, 200).join("")}...` : text, "</cleared-goal>"]),
    "It is not open any more: do not name it as an open goal, and write no GOAL-MET or GOAL-BLOCKED line for it. A goal message with another goal stays valid."].join("\n"),
});

const age = (iso: string, minutes = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000))) =>
  minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;

export default function goalExtension(pi: ExtensionAPI): void {
  let streak = 0; // Holds since the last tool call or run start.
  let runHolds = 0; // Holds since the last run start: a typed line or a notification.
  let blockedHeld = false; // True after the one hold of this run for a GOAL-BLOCKED line.
  const reset = () => { streak = 0; runHolds = 0; blockedHeld = false; };
  let known: Me | undefined; // Who this session is: the last usable answer of locate, or of whoAmI at the session start.
  let ui: ExtensionContext | undefined; // The context of the session start, for the timer of the rows.
  let shown = "[]"; // The rows on the screen, as JSON.
  let limit: number | undefined; // The context limit, only for a coordinator (rowLimit).
  let asking = false; // A read of the limit runs.
  let timer: NodeJS.Timeout | undefined;

  /** The rows above the editor. The goal row shows the open goal that this session holds, with its time. It reads only
   *  the record files of `known`, never hc. When the space of a coordinator has no open goal, the row shows the open goal of the
   *  session record: the next command or turn end moves it to the space (see locate). When that move fails, that
   *  command or turn end acts on no record, and the next one tries again. The
   *  handoff row shows the count of the check that orders the handoff (handoffOrder below). A fault gives no row and
   *  never stops the turn. */
  function showRow(ctx = ui) {
    if (ctx?.mode !== "tui") return;
    const rows: Array<{ text: string; tone: "accent" | "dim" | "warning" }> = [];
    try {
      let goal = known ? parse(readRaw(fileOf(known))) : undefined;
      if (goal && open(goal) && !heldBy(known!, goal)) goal = undefined;
      else if (!open(goal) && known?.space) goal = parse(readRaw(sessionFile(known.session)));
      if (goal && open(goal)) rows.push({ text: goalLine(goal.state as "active" | "paused", goal.set_at), tone: "accent" });
    } catch { /* A damaged record shows no row: /goal tells about it. */ }
    try { if (limit) rows.push(handoffRow(limit, ctx.getContextUsage()?.tokens)); } catch { /* No count: no row. */ }
    const next = JSON.stringify(rows);
    if (next === shown) return;
    try {
      // A new widget goes past the other widgets above the editor: the rows stay next to the editor.
      ctx.ui.setWidget(ROW, !rows.length ? undefined : (_tui, theme) => ({
        render: (width: number) => rows.map(row => {
          const text = truncateToWidth(row.text, width, "");
          return " ".repeat(Math.max(0, width - visibleWidth(text))) + theme.fg(row.tone, text);
        }),
        invalidate() {},
      }), { placement: "aboveEditor" });
      shown = next;
    } catch { /* A stale UI must not stop a turn. */ }
  }

  /** Reads the context limit and the role of this terminal, then draws the rows. No caller waits for it. */
  async function readLimit(ctx = ui) {
    if (asking || ctx?.mode !== "tui") return;
    asking = true;
    try { limit = await rowLimit(); } catch { limit = undefined; } finally { asking = false; }
    showRow(ctx);
  }
  const followLimit = (ctx?: ExtensionContext) => void readLimit(ctx).catch(() => { /* The session ended meanwhile. */ });

  pi.on("session_start", (_event, ctx) => {
    ui = ctx; shown = "[]"; known = undefined;
    clearInterval(timer);
    if (ctx.mode !== "tui") return;
    // One hc call for the goal at the start; later only a command and a turn end ask hc again for it.
    void whoAmI(ctx).then(me => { known ??= me; showRow(); }, () => undefined);
    followLimit();
    timer = setInterval(() => { showRow(); followLimit(); }, ROW_REFRESH_MS);
    timer.unref?.();
  });
  pi.on("session_shutdown", () => { clearInterval(timer); ui = undefined; });

  /** Tells the model that a goal is cleared, and starts no turn: an idle session stores the message for the next run, a
   *  working one adds it at the end of the turn. Without `text` the record did not name its goal: then only a session
   *  whose last goal message is about a goal gets the message. */
  function tell(ctx: ExtensionContext, text?: string) {
    const last = goalMessages(ctx.sessionManager.getBranch()).at(-1);
    if (text === undefined && (!last || last.details?.cleared)) return;
    pi.sendMessage(clearedMessage(text), { triggerTurn: false });
  }

  /** An idle agent starts the goal now. A working agent gets the goal at the end of a turn, from the record. A manual
   *  compaction and an aborted turn have no such end: then the next typed line or notification starts the goal. */
  function begin(goal: Goal, ctx: ExtensionContext) {
    if (ctx.isIdle()) pi.sendMessage(message(goal, "start"), { triggerTurn: true });
    else ctx.ui.notify("Pi works now. The goal starts at the end of this turn, or with the next typed line or notification.", "info");
  }

  /** The active goal that this session holds, or takes from a gone holder of its space, with the record text as read. */
  async function load(ctx: ExtensionContext) {
    const where = await locate(ctx, text => tell(ctx, text));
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
      let ended: string | undefined; // A goal of the session that this clear ended, with no notice yet.
      try {
        const arg = args.trim(), where = await locate(ctx, text => tell(ctx, text), arg === "clear");
        ended = where?.ended;
        if (!where) return ctx.ui.notify("hc gave no usable answer, so the goal record is not known. Nothing changed. Try again.", "warning");
        const { me, stuck } = where;
        known = me;
        // An open goal of the session did not move or clear: only /goal clear acts, on that goal alone.
        if (stuck !== undefined) {
          if (arg !== "clear") return ctx.ui.notify(stuckNote(stuck, where.copied), "warning");
          ctx.ui.notify(clearSession(me, where.goal), "info");
          return tell(ctx, where.goal?.text);
        }
        if (where.cleared !== undefined) { ctx.ui.notify(where.cleared, "info"); return tell(ctx, where.goal?.text); }
        const file = fileOf(me);
        let goal: Goal | undefined, damaged = false;
        try { goal = parse(readRaw(file)); } catch (error) {
          if (!(error instanceof SyntaxError || error instanceof Unreadable)) throw error;
          if (arg === "clear") {
            // The goal of the session goes first: when a step fails, no open goal is left behind a cleared record.
            const own = me.space ? clearOwn(me) : undefined;
            try { save(file, create(me, "", "cleared")); } catch (failed) {
              if (own === undefined) throw failed;
              tell(ctx, own);
              return ctx.ui.notify(`The goal of this session is cleared. The damaged space record stays: ${errorText(failed)}. `
                + "Type /goal clear again to replace it.", "warning");
            }
            ctx.ui.notify("Goal cleared. A new record replaces the damaged one.", "info");
            return tell(ctx);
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
          if (ended !== undefined) {
            ctx.ui.notify(`The goal of this session and the goal of the space are cleared. The goal of this session was: ${ended}`, "info");
            ended = undefined;
            // Both goals are known, so the message goes out also when no goal message is in the branch (see tell).
            return pi.sendMessage(clearedMessage(), { triggerTurn: false });
          }
          ctx.ui.notify(`Goal ${arg === "clear" ? "cleared" : goal.state}.`, "info");
          if (arg === "clear" && open(goal)) tell(ctx, goal.text);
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
        // The clear of the goal of the space did not end.
        if (ended !== undefined) { ctx.ui.notify(`The goal of this session is cleared. It was: ${ended}`, "warning"); tell(ctx, ended); }
        showRow(ctx);
      }
    },
  });

  pi.on("tool_execution_end", () => { streak = 0; });
  // A typed line or a notification starts a run: new counts, and a new hold for a GOAL-BLOCKED line.
  pi.on("before_agent_start", () => reset());

  // One handler decides: at the context limit the order to hand off, else the hold of the goal. The dialog reminder of
  // end-turn-dialog runs later and skips a turn end that goes on.
  pi.on("agent_before_settle", async (event, ctx) => {
    if (ctx.mode !== "tui" || event.outcome !== "completed" || event.continue || ctx.hasPendingMessages()) return;
    return limitFirst<Awaited<ReturnType<typeof holdGoal>>>(finalAssistantText(ctx.sessionManager.getBranch()) ?? "", () => holdGoal(event, ctx),
      () => handoffOrder(ctx.sessionManager.getSessionId(), () => ctx.getContextUsage()?.tokens, () => ctx.hasPendingMessages(), () => goalMoved(ctx)),
      content => ({ entries: [...event.entries, { type: "custom_message" as const, customType: "handoff-limit", content, display: true }], continue: true }));
  });

  /** The handoff gives only the goal of the space to the successor. So a goal that this session set before it got the label
   *  coordinator moves there first. False with a notice when an open goal can still sit in the session record. */
  async function goalMoved(ctx: ExtensionContext): Promise<boolean> {
    let cause: string | undefined;
    try {
      const where = await locate(ctx, text => tell(ctx, text));
      cause = !where ? "hc gave no usable answer" : where.stuck
        ?? (ownGoal(where.me) ? "it did not move to the goal record of the space" : undefined);
    } catch (error) { cause = errorText(error); }
    if (cause !== undefined)
      ctx.ui.notify(`No handoff at the context limit: the goal of this session would stay behind (${cause}). The next turn end tries again. /goal shows more.`, "warning");
    return cause === undefined;
  }

  async function holdGoal(event: AgentBeforeSettleEvent, ctx: ExtensionContext) {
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
  }
  // The goal row follows each change of the record at a turn end: GOAL-MET, the loop guard, a goal that this session took.
  pi.on("agent_before_settle", (_event, ctx) => { showRow(ctx); followLimit(ctx); });
  // The context changes with each reply and with a compaction.
  pi.on("turn_end", (_event, ctx) => { showRow(ctx); });
  pi.on("session_compact", (_event, ctx) => { showRow(ctx); });
}
