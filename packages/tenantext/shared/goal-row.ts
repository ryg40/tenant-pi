/**
 * The goal row: `◎ /goal active (1h)`, the state of an open goal and the time since the owner set it. The Pi extension
 * goal shows it for its own goal. The full edition also shows it for a carried goal: the goal of the space that a
 * coordinator handoff gave to this terminal. Its Claude Code panel has a byte-equal copy of this file in
 * `claude-code/hooks/` (test/shared.test.ts).
 *
 * The module has no `$` and no Node: the caller passes the file system calls. It imports nothing, so that a status line
 * script can load it on each run.
 */

/**
 * The row text. The time is the largest whole unit since the owner set the goal: `<1m`, `12m`, `1h`, `2d`. A time that
 * is not known gives no time part.
 */
export function goalLine(state: "active" | "paused", since: string | number | null | undefined, now = Date.now()): string {
  const at = typeof since === "string" ? Date.parse(since) : since ?? Number.NaN;
  if (!Number.isFinite(at)) return `◎ /goal ${state}`;
  const minutes = Math.floor(Math.max(0, now - at) / 60_000);
  const age = minutes < 1 ? "<1m" : minutes < 60 ? `${minutes}m` : minutes < 1440 ? `${Math.floor(minutes / 60)}h` : `${Math.floor(minutes / 1440)}d`;
  return `◎ /goal ${state} (${age})`;
}

/** The variables that name the terminal and the state folder. */
export type GoalEnv = { HC_TERMINAL_ID?: string; XDG_STATE_HOME?: string; HOME?: string };

/** The largest record in bytes that is read: the limit of the Pi extension goal (rules.ts). */
const RECORD_MAX = 1024 * 1024;

/** The file system calls of the row. `list` rejects when the folder cannot be read. `size`: bytes. */
export type GoalIo = {
  list: (folder: string) => Promise<readonly { name: string; isFile: boolean; size: number }[]>;
  read: (path: string) => Promise<string>;
};

/**
 * The row of the carried goal: the open goal of a space whose record names this terminal as its holder, else undefined.
 * It reads only the record files of the Pi extension goal (`<XDG_STATE_HOME or ~/.local/state>/commandr/goals/`), one
 * listing and the space records, and never runs hc. Only a regular file `space-<key>.json` of at most
 * RECORD_MAX bytes counts. A record that does not parse is skipped.
 */
export async function carriedRow(env: GoalEnv, now: number, io: GoalIo): Promise<string | undefined> {
  const terminal = env.HC_TERMINAL_ID;
  const state = env.XDG_STATE_HOME || (env.HOME ? `${env.HOME}/.local/state` : "");
  if (!terminal || !state) return undefined;
  const folder = `${state}/commandr/goals`;
  let entries: readonly { name: string; isFile: boolean; size: number }[];
  try { entries = await io.list(folder); } catch { return undefined; }
  for (const entry of entries) {
    if (!entry.isFile || !(entry.size <= RECORD_MAX) || !/^space-[A-Za-z0-9_-]+\.json$/.test(entry.name)) continue;
    let goal: { v?: unknown; mode?: unknown; state?: unknown; set_at?: unknown; holder?: { terminal?: unknown } } | null;
    try { goal = JSON.parse(await io.read(`${folder}/${entry.name}`)); } catch { continue; }
    if (goal?.v !== 1 || goal.mode !== "goal" || goal.holder?.terminal !== terminal) continue;
    if (goal.state === "active" || goal.state === "paused")
      return goalLine(goal.state, typeof goal.set_at === "string" ? goal.set_at : undefined, now);
  }
  return undefined;
}
