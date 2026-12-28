/**
 * The carried goal of a space in Claude Code and agy. A coordinator handoff gives the open goal of the owner to the new
 * coordinator: handoff.py of the herdr skill writes the record of this extension (`space-<space>.json`) at the commit,
 * with the new terminal as holder and the first start time. The hooks of the kit then hold each turn end of that
 * coordinator with the text, the markers and the limits of the Pi extension (rules.ts), until a GOAL-MET line.
 *
 * No hold: outside a coordinator terminal of the Herdr app, in the acceptance turn of a handoff (label skill.handoff),
 * without an active record, for a record of another live holder, while a wait of the herdr skill or a background
 * command runs, and after a /goal of the session itself: that goal replaces the carried one (the record becomes
 * cleared). An error throws, and the hook then lets the turn end.
 *
 * The owner's words `/carried-goal status|pause|resume|clear` come only from a typed line: the UserPromptSubmit hook
 * of Claude Code, and in agy the USER_INPUT row of a typed slash command. The text of a goal never comes from a
 * handoff file, a tool output or an agent message: only from the record, which only an owner's /goal starts.
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import {
  brief, digestOf, gone, goalDir, GUARD, LIMIT, marker, markerLines, open, parse, readRaw, retire, safe, save, terminal,
  Unreadable, watching,
  type Goal, type Kind,
} from "./rules.ts";

export const COMMAND = "carried-goal";
export const WORDS = ["status", "pause", "resume", "clear"] as const;
export type Word = (typeof WORDS)[number];

/** A coordinator terminal of the Herdr app, its space, and the session of the harness. */
export interface Me { terminal: string; space: string; session: string }

/** What a hook reads at a turn end, from its input and the transcript of the session. */
export interface Turn {
  /** The final reply of the turn. */
  reply: string;
  /** The session set a /goal of its own after the last write of the record: it replaces the carried goal. */
  own: boolean;
  /** A background command of the harness runs: its end starts the next turn. */
  busy: boolean;
  /** The session got a hold of this goal before. */
  got: boolean;
  /** Holds of this goal since the last tool call of this run. */
  streak: number;
  /** Holds of this goal in this run: since the last typed line or notification. */
  run: number;
  /** A hold of this run answered a GOAL-BLOCKED line. */
  blockedHeld: boolean;
}

export interface Outcome { hold?: string; notice?: string }
export interface Found { file: string; raw: string; goal: Goal }

export const spaceFile = (space: string) => join(goalDir(), `space-${safe(space)}.json`);
/** The mark of the holds of this goal in a transcript: short and on the first line of a hold, so it stays in a row that
 *  agy cuts. It names the text and the start of the goal. */
const holdMark = (goal: Goal) => `[goal ${digestOf(`${goal.set_at}\n${goal.text}`).slice(0, 16)}]`;
/** The text with the mark at the end of its first line. A text with no line break stays as it is. */
const marked = (text: string, goal: Goal) => {
  const end = text.indexOf("\n");
  return end < 0 ? text : `${text.slice(0, end)} ${holdMark(goal)}${text.slice(end)}`;
};
/** True for a hold text of this goal. An older hold has no mark: its whole goal block counts. */
const holdOf = (text: string, goal: Goal) => {
  const lead = text.split("<goal>\n")[0]; // the text of a goal can quote the mark of another one
  return lead.includes(holdMark(goal)) || !/\[goal [0-9a-f]{16}\]/.test(lead) && text.includes(`<goal>\n${goal.text}\n</goal>`);
};
const blockedHead = (goal: Goal) => brief(goal, "blocked").split("\n")[0];
const after = (time: unknown, goal: Goal) => typeof time === "string" && Date.parse(time) > Date.parse(goal.updated_at);

/** True when a space record of this computer has an open goal. Else a Stop hook needs no hc call. */
export function anyOpen(): boolean {
  let names: string[];
  try { names = readdirSync(goalDir()); } catch { return false; }
  return names.some(name => {
    if (!/^space-.+\.json$/.test(name)) return false;
    try { return open(parse(readRaw(join(goalDir(), name)))); } catch { return false; }
  });
}

/** This terminal when it is a coordinator of the Herdr app outside the acceptance turn of a handoff, else undefined. */
export async function whereAmI(session: string, env: NodeJS.ProcessEnv = process.env): Promise<Me | undefined> {
  const id = env.HC_TERMINAL_ID;
  if (!id) return undefined;
  const found = await terminal(id);
  if (!found || found === "absent" || typeof found.state !== "string") return undefined;
  const labels = found.labels ?? {};
  const space = labels["herdr.space"];
  if (labels["skill.role"] !== "coordinator" || "skill.handoff" in labels || !space) return undefined;
  return { terminal: id, space, session };
}

/** The open goal of the space that this terminal holds, or takes from a gone holder, with the record text as read. A
 *  paused goal gets no hold (decide), but a /goal of the session replaces it too. */
export async function held(me: Me): Promise<Found | undefined> {
  const file = spaceFile(me.space), raw = readRaw(file), goal = parse(raw);
  if (!goal || !open(goal)) return undefined;
  if (goal.holder.terminal !== me.terminal && !(await gone(goal.holder))) return undefined;
  return { file, raw: raw!, goal };
}

/** The decision of a turn end by the rules of the Pi extension: the text of a hold, or no hold with a notice. */
export async function decide(me: Me, turn: Turn, found: Found): Promise<Outcome> {
  const { file, raw, goal } = found;
  if (turn.own) {
    return retire(file, goal, raw) ? { notice: "The /goal of this session replaces the carried goal of the space." } : {};
  }
  if (goal.state !== "active") return {};
  // A session that never got the text of this goal gets it now, also while a wait or a background command runs.
  let kind: Kind = "start";
  if (turn.got) {
    const lines = markerLines(turn.reply);
    const proof = marker(lines, "GOAL-MET");
    if (proof) {
      goal.state = "met"; goal.proof = proof.slice(0, 4000);
      return save(file, goal, raw) ? { notice: `Goal met. /${COMMAND} status shows the proof.` } : {};
    }
    if (turn.busy || await watching()) return {};
    const blocked = marker(lines, "GOAL-BLOCKED") !== undefined;
    if (blocked && turn.blockedHeld) return {};
    kind = blocked ? "blocked" : "hold";
  }
  if (turn.streak >= GUARD) {
    goal.state = "paused";
    return save(file, goal, raw)
      ? { notice: `Goal paused: ${GUARD} holds in a row with no tool call. Type /${COMMAND} resume to go on.` } : {};
  }
  if (turn.run >= LIMIT)
    return { notice: `The turn ends: ${LIMIT} holds since the last typed line or notification. The goal stays active.` };
  goal.holds++; goal.holder = { session: me.session, terminal: me.terminal };
  return save(file, goal, raw) ? { hold: marked(brief(goal, kind), goal) } : {};
}

const minutes = (iso: string) => Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000));

const CHANGED = "The record changed at the same time. Nothing changed. Try again.";

/** The owner's word for the goal of the space, as /goal pause|resume|clear does in Pi. The result is a line for the owner. */
export function command(me: Me, word: Word): string {
  const file = spaceFile(me.space);
  let raw: string | undefined, goal: Goal | undefined;
  try { raw = readRaw(file); goal = parse(raw); } catch (error) {
    if (!(error instanceof SyntaxError || error instanceof Unreadable)) throw error;
    return `The goal record is damaged: ${file}. Nothing changed. In Pi, /goal clear writes a new one.`;
  }
  if (word === "status") {
    if (!goal) return "No goal in this space.";
    const holder = goal.holder.terminal === me.terminal ? "here" : `by terminal ${goal.holder.terminal ?? "(none)"}`;
    const proof = goal.proof ? `\nProof: ${goal.proof}` : "";
    return `Goal: ${goal.state}, set ${minutes(goal.set_at)} min ago, ${goal.holds} holds, held ${holder}.\n${goal.text}${proof}`;
  }
  if (!goal || goal.state === "cleared") return "No goal to change in this space.";
  if (word === "clear") return retire(file, goal, raw) ? "Goal cleared." : CHANGED;
  goal.state = word === "pause" ? "paused" : "active";
  if (word === "resume") { goal.holder = { session: me.session, terminal: me.terminal }; delete goal.proof; }
  return save(file, goal, raw) ? `Goal ${goal.state}.` : CHANGED;
}

/** True when a typed line at `at` came after the last write of the record of the space: it is not applied yet. */
export function unapplied(me: Me, at: string): boolean {
  const goal = parse(readRaw(spaceFile(me.space)));
  return !goal || Date.parse(at) > Date.parse(goal.updated_at);
}

/** The word of a typed `/carried-goal [word]` line (also with the plugin name), "own" for a typed `/goal <args>` of
 *  Claude Code, else undefined. A word that is not known gives "status". */
export function typedLine(line: string): Word | "own" | undefined {
  const text = line.trim();
  const kit = new RegExp(`^/(?:tenantext:)?${COMMAND}(?:\\s+(\\S+))?\\s*$`).exec(text);
  if (kit) return (WORDS as readonly string[]).includes(kit[1] ?? "status") ? (kit[1] ?? "status") as Word : "status";
  return /^\/goal\s+\S/.test(text) ? "own" : undefined;
}

// ---------------------------------------------------------------------------------------------------------------------
// Claude Code 2.1.353. A Stop hook block is a user row `Stop hook feedback:\n<reason>` with rowSource "hook" and the
// promptId of the turn; each typed line or notification gets a new promptId. A /goal of the session writes an attachment
// row `goal_status` (again after a compaction) and the typed row `<command-name>/goal</command-name>`. A /goal clear
// writes a `goal_status` row with `met: true` or a system row "Goal cleared". Only a row that Claude Code wrote itself
// counts, never a message that quotes one: contract.json of the herdr skill has the form of a command row, as for ask.py.

interface Row { [key: string]: any }
/** The JSON rows of a transcript that `keep` selects, without those of a subagent. `line` is the index in the file. */
const rows = (text: string, keep: (line: string) => boolean): Row[] => text.split("\n").flatMap((line, index) => {
  if (!line || !keep(line)) return [];
  try {
    const row = JSON.parse(line);
    return row && typeof row === "object" && !row.isSidechain ? [{ ...row, line: index }] : [];
  } catch { return []; }
});
const FEEDBACK = "Stop hook feedback:";
const LOCAL = JSON.parse(readFileSync(join(import.meta.dirname, "../../skills/herdr/contract.json"), "utf8")).local_command as
  { rows: { command: string }; input_fields: string[] };
const COMMAND_ROW = new RegExp(`^(?:${LOCAL.rows.command})$`);
/** True for the row of a typed `/goal <args>`. */
const ownCommand = (row: Row) => {
  const text = row.message?.content;
  return row.type === "user" && !row.isMeta && !LOCAL.input_fields.some(field => row[field]) && typeof text === "string"
    && text.startsWith("<command-name>/goal</command-name>") && COMMAND_ROW.test(text)
    && /<command-args>\s*\S[\s\S]*<\/command-args>/.test(text);
};

export interface ClaudeStop {
  prompt_id?: string; last_assistant_message?: string; background_tasks?: Array<{ status?: unknown }>;
}

/** The turn facts of Claude Code from its transcript text and the Stop input. */
export function claudeTurn(text: string, input: ClaudeStop, goal: Goal): Turn {
  const head = blockedHead(goal), prompt = input.prompt_id;
  const list = rows(text, line => line.includes(FEEDBACK) || line.includes('"tool_use"') || line.includes('"goal_status"')
    || line.includes("<command-name>/goal</command-name>") || line.includes("Goal cleared"));
  const content = (row: Row) => row.message?.content;
  const hold = (row: Row) => row.type === "user" && typeof content(row) === "string" && content(row).startsWith(FEEDBACK)
    && holdOf(content(row), goal);
  const own = list.some(row => after(row.timestamp, goal) && (
    (row.type === "attachment" && row.attachment?.type === "goal_status")
    || (row.type === "system" && row.subtype === "local_command" && typeof row.content === "string"
      && /^\s*(?:<local-command-stdout>\s*)?Goal cleared\b/.test(row.content))
    || ownCommand(row)));
  const mine = list.filter(row => hold(row) && prompt !== undefined && row.promptId === prompt);
  let streak = 0;
  for (let i = list.length - 1; i >= 0; i--) {
    const row = list[i];
    if (row.type === "assistant" && Array.isArray(content(row)) && content(row).some((part: Row) => part?.type === "tool_use")) break;
    if (hold(row) && row.promptId === prompt) streak++;
  }
  return {
    reply: String(input.last_assistant_message ?? ""),
    own,
    busy: (input.background_tasks ?? []).some(task => task?.status === "running"),
    got: list.some(hold),
    streak,
    run: mine.length,
    blockedHeld: mine.some(row => content(row).includes(head)),
  };
}

// ---------------------------------------------------------------------------------------------------------------------
// agy 1.6.1. A typed line is a USER_INPUT row `<USER_REQUEST>\n<text>\n</USER_REQUEST>`; a typed slash command adds the
// metadata `/<name> is a [Slash Command]:`. A Stop hook continuation is a SYSTEM_MESSAGE row with its reason. A tool
// call is a PLANNER_RESPONSE with tool_calls.

export interface AgyStop {
  conversationId?: string; transcriptPath?: string; finalModelOutput?: string; fullyIdle?: boolean; executionNum?: number;
}

/** The transcript file of an agy conversation. agy 1.6.1 names `~/.gemini/antigravity/...` in its input, and writes the
 *  file to `~/.gemini/antigravity-cli/...`. Undefined when no candidate exists. */
export function agyTranscript(input: AgyStop, home = homedir()): string | undefined {
  const given = typeof input.transcriptPath === "string" ? input.transcriptPath : "";
  const id = typeof input.conversationId === "string" && /^[A-Za-z0-9-]+$/.test(input.conversationId) ? input.conversationId : "";
  const candidates = [given, given.replace("/.gemini/antigravity/", "/.gemini/antigravity-cli/"),
    id ? join(home, ".gemini", "antigravity-cli", "brain", id, ".system_generated", "logs", "transcript.jsonl") : ""];
  return candidates.find(path => path && existsSync(path));
}

/** The content of a row. agy cuts the middle out of a content over 4096 bytes, also a tag, the metadata or a marker: such
 *  a row counts only as the same row of the full log beside the transcript (agy_full_row of ask.py), else this throws. */
const whole = (row: Row, path: string): string => {
  const text = typeof row.content === "string" ? row.content : "";
  if (!Array.isArray(row.truncated_fields) || !row.truncated_fields.includes("content")) return text;
  try {
    const full = JSON.parse(readFileSync(join(dirname(path), "transcript_full.jsonl"), "utf8").split("\n")[row.line]);
    const raw = Buffer.from(full.content, "utf8");
    const compact = `${raw.subarray(0, 2048)}\n<truncated ${raw.length - 4096} bytes>\n${raw.subarray(-2048)}`;
    if (raw.length > 4096 && compact === text && Number.isInteger(row.step_index) && row.created_at
      && ["type", "step_index", "created_at", "source", "status"].every(key => full[key] === row[key])) return full.content;
  } catch { /* the same as a row that differs */ }
  throw new Error("the full agy log does not confirm a cut row");
};
/** The typed line of a row and its metadata. The line ends at the last closing tag before the metadata. */
const request = (row: Row, path: string) => {
  const found = /^<USER_REQUEST>\n?([\s\S]*)<\/USER_REQUEST>\s*((?:<ADDITIONAL_METADATA>|<USER_SETTINGS_CHANGE>)[\s\S]*|$)/
    .exec(whole(row, path));
  return found ? { line: found[1].trim(), meta: found[2] } : undefined;
};
/** True for a USER_INPUT row of a typed slash command `/<name>`. */
const slash = (row: Row, name: string, path: string) => {
  if (row.type !== "USER_INPUT" || !new RegExp(`^<USER_REQUEST>\\s*/${name}(\\s|<)`).test(String(row.content))) return false;
  const typed = request(row, path);
  return !!typed && new RegExp(`^/${name}(\\s|$)`).test(typed.line) && typed.meta.includes(`/${name} is a [Slash Command]:`);
};

/** The owner's word of the last typed line of an agy transcript (text and path) when it is `/carried-goal [word]`, with
 *  its time. */
export function agyWord(text: string, path: string): { word: Word; at: string } | undefined {
  const last = rows(text, line => line.includes('"USER_INPUT"')).filter(row => row.type === "USER_INPUT").at(-1);
  if (!last || !slash(last, COMMAND, path)) return undefined;
  const word = typedLine(request(last, path)!.line);
  return word && word !== "own" ? { word, at: String(last.created_at ?? "") } : undefined;
}

/** The context of an agy conversation in tokens: the input side of its last model reply (transcript_tokens of role_set.py). */
export function agyTokens(text: string): number | undefined {
  const last = rows(text, line => line.includes('"PLANNER_RESPONSE"')).filter(row => row.type === "PLANNER_RESPONSE" && row.status === "DONE").at(-1);
  return Number.isFinite(last?.input_tokens) ? last!.input_tokens + (last!.cache_read_tokens ?? 0) : undefined;
}

/** The turn facts of agy from its transcript (text and path) and the Stop input. */
export function agyTurn(text: string, path: string, input: AgyStop, goal: Goal): Turn {
  const head = blockedHead(goal);
  const list = rows(text, line => line.includes('"USER_INPUT"') || line.includes('"SYSTEM_MESSAGE"') || line.includes('"PLANNER_RESPONSE"'));
  const hold = (row: Row) => row.type === "SYSTEM_MESSAGE" && typeof row.content === "string" && holdOf(row.content, goal);
  let start = -1;
  list.forEach((row, i) => { if (row.type === "USER_INPUT") start = i; });
  const mine = list.slice(start + 1).filter(hold);
  let streak = 0;
  for (let i = list.length - 1; i > start; i--) {
    const row = list[i];
    if (row.type === "PLANNER_RESPONSE" && Array.isArray(row.tool_calls) && row.tool_calls.length) break;
    if (hold(row)) streak++;
  }
  const last = list.filter(row => row.type === "PLANNER_RESPONSE" && typeof row.content === "string").at(-1);
  const reply = typeof input.finalModelOutput === "string" ? input.finalModelOutput : last ? whole(last, path) : "";
  // executionNum counts the continuations of this turn: a lower bound of the holds when a row is missing.
  const continued = Number.isInteger(input.executionNum) ? input.executionNum! : 0;
  return {
    reply,
    own: list.some(row => after(row.created_at, goal) && slash(row, "goal", path)),
    busy: input.fullyIdle === false,
    got: list.some(hold),
    streak,
    run: Math.max(mine.length, continued),
    blockedHeld: mine.some(row => row.content.includes(head)),
  };
}
