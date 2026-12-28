/**
 * The context limit of a coordinator: at a turn end at or above the limit, the model gets the order to hand off. The
 * goal extension of Pi and the Stop hooks of the full edition use this file; it needs no Pi package at run time.
 *
 * The limit stands only in a local file, `<XDG_CONFIG_HOME or ~/.config>/herdr-skill/handoff.json`:
 * `{"coordinator_tokens": <tokens>}`. No file, or no whole number above 0 in it: no check.
 *
 * The order comes at most once in STEP tokens of a session. The count is written first, and a failed write gives no
 * order, so an order never repeats in a loop. A compaction makes the context small, and the next turn end removes the
 * count.
 */
import { mkdirSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { marker, markerLines, readRaw, safe, terminal } from "./rules.ts";

/** The context grows by this many tokens before the order comes again. */
export const STEP = 10_000;

const configFile = () => join(process.env.XDG_CONFIG_HOME || join(homedir(), ".config"), "herdr-skill", "handoff.json");
const stateDir = () => process.env.HERDR_SKILL_STATE_DIR
  || join(process.env.XDG_STATE_HOME || join(homedir(), ".local", "state"), "herdr-skill");
/** Only a regular file of a bounded size: a named pipe or another file cannot stop the turn end. */
const json = (file: string): any => { try { return JSON.parse(readRaw(file) ?? ""); } catch { return undefined; } };

/** The limit of the local file in tokens, or undefined: no check. */
export function coordinatorLimit(): number | undefined {
  const limit = json(configFile())?.coordinator_tokens;
  return Number.isSafeInteger(limit) && limit > 0 ? limit : undefined;
}

/** True when a handoff of this terminal started and did not fail: an attempt record of handoff.py (handoff_attempt.py)
 *  names it as the old coordinator. An attempt that stopped halfway also counts: it needs `--reconcile`, no new run. */
function started(id: string, created: unknown): boolean {
  const folder = join(stateDir(), "handoff-attempts");
  let names: string[];
  try { names = readdirSync(folder); } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return false;
    throw error;
  }
  return names.some(name => {
    const data = json(join(folder, name));
    return data?.old?.pane === id && data.old.created_ms === created && !(data.phase === "done" && data.outcome === "failed");
  });
}

const thousands = (tokens: number) => `${Math.floor(tokens / 1000)}K`;

const order = (tokens: number, limit: number) => [
  `The context of this session holds ${thousands(tokens)} tokens. The limit of the owner for a coordinator is ${thousands(limit)} (${configFile()}).`,
  "Hand off to a new coordinator now, one time. This is a standing order of the owner: ask no question and open no dialog.",
  "",
  "1. Finish the step in work, not the whole task. Finish a release step that already changes something (a merge, a push, an upload, an installation). Start no new work and no new pane. Wait for no answer and for no other pane.",
  "2. Follow SPAWN.md of the herdr skill, section \"Coordinator handoff\". Write the handoff file into the session folder of this work. Put each open question for the owner into it.",
  "3. Run handoff.py one time. You start this handoff yourself, so pass no --owner-word. Keep the coordinator choice in force. When there is none, name the harness, the account, the model and the thinking level of this session. Give the role models in force as --roles.",
  "",
  "An open goal goes over with the handoff. When a handoff runs already, or when handoff.py refuses, do not start a second one: report its line.",
].join("\n");

interface Coordinator { id: string; created: unknown }

/** This terminal when it is a live coordinator of the Herdr app outside the acceptance turn, else undefined. It reads no file. */
async function coordinator(wait?: number): Promise<Coordinator | undefined> {
  const id = process.env.HC_TERMINAL_ID;
  if (!id) return undefined;
  const found = await terminal(id, wait);
  if (!found || found === "absent" || found.state !== "live") return undefined;
  const labels = found.labels ?? {};
  if (labels["skill.role"] !== "coordinator" || "skill.handoff" in labels) return undefined;
  return { id, created: (found as { created_ms?: unknown }).created_ms };
}

/** The limit for the handoff row: only in a terminal that can get the order, else undefined. The file comes first, so that
 *  a computer without one never runs hc for the row. `wait`: the longest time for hc in ms. */
export async function rowLimit(wait?: number): Promise<number | undefined> {
  const limit = coordinatorLimit();
  return limit && await coordinator(wait) ? limit : undefined;
}

const countFile = (session: string) => join(stateDir(), "handoff-limit", `${safe(session)}.json`);

/** The context at or above the limit, with the count of the last order: `raw` is its text, `last` its tokens. */
function over(session: string, size: () => number | null | undefined) {
  const limit = coordinatorLimit(), now = limit ? size() : undefined;
  if (!limit || !Number.isFinite(now)) return undefined;
  const file = countFile(session);
  if (now as number < limit) { rmSync(file, { force: true }); return undefined; }
  const raw = readRaw(file);
  let last: unknown;
  try { last = JSON.parse(raw ?? "").tokens; } catch { /* A damaged count is no count. */ }
  return { limit, now: now as number, file, raw, last: typeof last === "number" ? last : undefined };
}

const due = (now: number, last?: number) => last === undefined || Math.abs(now - last) >= STEP;

/** Writes the count while it still holds the text `seen`. False when another call for the session was first. */
function claim(file: string, seen: string | undefined, tokens: number): boolean {
  mkdirSync(join(stateDir(), "handoff-limit"), { recursive: true, mode: 0o700 });
  const lock = `${file}.lock`, tmp = `${file}.${process.pid}.tmp`;
  try { mkdirSync(lock); } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
    // The holder needs milliseconds: an old lock is of a call that was killed. The next turn end tries again.
    if (Date.now() - (statSync(lock, { throwIfNoEntry: false })?.mtimeMs ?? Date.now()) > 60_000) rmSync(lock, { recursive: true, force: true });
    return false;
  }
  try {
    if (readRaw(file) !== seen) return false;
    writeFileSync(tmp, JSON.stringify({ tokens }), { mode: 0o600 });
    renameSync(tmp, file);
    return true;
  } finally { rmSync(lock, { recursive: true, force: true }); }
}

/**
 * The order to hand off, or undefined. Only a live coordinator terminal of the Herdr app outside the acceptance turn
 * gets it, never a task pane: that check comes before each file. `size` gives the context in tokens. `skip` says that
 * another cause, for example a waiting message, stops the order. `ready` runs only when an order is due and can wait;
 * without its true, no order comes and the next turn end tries again.
 */
export async function handoffOrder(session: string, size: () => number | null | undefined, skip = () => false,
  ready: () => Promise<boolean> = async () => true): Promise<string | undefined> {
  const me = session ? await coordinator() : undefined;
  if (!me) return undefined;
  const wanted = () => {
    const found = over(session, size);
    return found && due(found.now, found.last) && !started(me.id, me.created) && !skip() ? found : undefined;
  };
  if (!wanted() || !await ready()) return undefined;
  // Another call for the session can have been first during the wait. No wait stands between this check and the count.
  const found = wanted();
  return found && claim(found.file, found.raw, found.now) ? order(found.now, found.limit) : undefined;
}

/** True while an order to hand off comes at this turn end, or a handoff of this terminal runs: the open questions go
 *  into the handoff file. False again after an order that started no handoff, for example a refusal of handoff.py. */
export async function handoffPending(session: string, size: () => number | null | undefined): Promise<boolean> {
  const me = session ? await coordinator() : undefined;
  const found = me && over(session, size);
  // The hooks of a turn end run at the same time: the count can hold the order of this turn end already.
  return !!found && (due(found.now, found.last) || found.last === found.now || started(me.id, me.created));
}

/**
 * The one decision of a turn end. The order to hand off comes before a hold of the goal, so the model never gets both.
 * A reply with a GOAL-MET line goes to the goal first: else the goal stays open and goes over to the successor. A fault
 * of the limit check leaves the turn end to the goal.
 */
export async function limitFirst<T>(reply: string, goal: () => Promise<T>, due: () => Promise<string | undefined>, hold: (text: string) => T): Promise<T> {
  const met = marker(markerLines(reply), "GOAL-MET") !== undefined;
  const first = met ? await goal() : undefined;
  let text: string | undefined;
  try { text = await due(); } catch { /* The turn end goes on without the check. */ }
  if (text) return hold(text);
  return met ? first as T : goal();
}
