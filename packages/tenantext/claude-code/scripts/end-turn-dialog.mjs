// Optional Stop check in a child of the rail launcher. The cached plugin has either built skills or the kit's user skill links.
import { closeSync, existsSync, fstatSync, openSync, readSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

function sharedModule() {
  const built = join(import.meta.dirname, "../skills/dummies/scripts/dialog.ts");
  if (existsSync(built)) return built;
  const source = "extensions/next-prompt/dialog.ts";
  const local = join(import.meta.dirname, "../..", source);
  if (existsSync(local)) return local;
  const skill = realpathSync(join(homedir(), ".claude/skills/dummies"));
  if (!skill.endsWith("/packages/tenantext/skills/coordinator-skills/dummies")) return;
  return join(skill, "../../..", source);
}

// A negative answer is reliable only between this stop's final reply and the actual prompt.
// Tool results and Stop feedback also have the user role. Missing evidence means no block.
// With `afterDialog`, a question of this turn does not count: a malformed report comes back also after a dialog.
function turnHistory({ transcript_path, last_assistant_message, prompt_id }, afterDialog = false) {
  let fd;
  try {
    fd = openSync(transcript_path, "r");
    const size = fstatSync(fd).size;
    const tail = Buffer.alloc(Math.min(size, 8 * 1024 * 1024));
    if (readSync(fd, tail, 0, tail.length, size - tail.length) !== tail.length) return "uncertain";
    const lines = tail.toString("utf8").split("\n");
    let sawReply = false;
    for (let i = lines.length - 1; i >= (size > tail.length ? 1 : 0); i--) {
      if (!lines[i]) continue;
      const entry = JSON.parse(lines[i]);
      if (entry.isSidechain) continue;
      const parts = entry.message?.content;
      if (entry.type === "assistant") {
        if (!Array.isArray(parts)) return "uncertain";
        if (!afterDialog && parts.some(p => p.type === "tool_use" && p.name === "AskUserQuestion")) return "asked";
        if (!sawReply) {
          const texts = parts.filter(p => p.type === "text").map(p => p.text);
          if (!texts.includes(last_assistant_message) && texts.join("") !== last_assistant_message) return "uncertain";
        }
        sawReply = true;
      }
      if (entry.type === "system" && entry.subtype === "stop_hook_summary") return "asked";
      if (entry.type !== "user") continue;
      if (typeof parts === "string" && parts.startsWith("Stop hook feedback:")) return "asked";
      if (entry.isMeta || entry.rowSource === "hook" || entry.isCompactSummary || entry.isVisibleInTranscriptOnly || "toolUseResult" in entry) continue;
      if (typeof parts === "string" || (Array.isArray(parts) && parts.length &&
          parts.every(p => p.type === "text" || p.type === "image"))) {
        return sawReply && (!prompt_id || prompt_id === entry.promptId) ? "clear" : "uncertain";
      }
    }
    return "uncertain";
  } catch {
    return "uncertain"; // The file or its last line may still be in flight.
  } finally {
    if (fd !== undefined) closeSync(fd);
  }
}

/**
 * True when the Claude Code `/goal` of this session is open in the transcript. The last goal line decides. The forms of
 * Claude Code 2.1.354: a `goal_status` entry with `met: false` sets the goal (`sentinel: true`) or finds it not met, so
 * the goal is open. One with `met: true` ends it: a check found it met, or with `sentinel: true` `/goal clear` ran. A
 * `system` line "Goal cleared" also ends it. Claude Code keeps a goal over a rewind and a resume, so the lines count in
 * file order, also on a branch that a rewind left. Only the last 8 MiB count; each check of a running goal writes a new
 * line. An unknown form, a damaged goal line and a file that cannot be read count as no goal, so the reminder comes.
 */
export function transcriptGoal(transcript_path) {
  let fd;
  try {
    fd = openSync(transcript_path, "r");
    const size = fstatSync(fd).size;
    const tail = Buffer.alloc(Math.min(size, 8 * 1024 * 1024));
    if (readSync(fd, tail, 0, tail.length, size - tail.length) !== tail.length) return false;
    let goal;
    for (const line of tail.toString("utf8").split("\n").slice(size > tail.length ? 1 : 0)) {
      if (!line.includes('"goal_status"') && !line.includes("Goal cleared")) continue;
      const entry = JSON.parse(line);
      if (entry.isSidechain === true || entry.isMeta === true) continue;
      const status = entry.type === "attachment" && entry.attachment?.type === "goal_status" ? entry.attachment : undefined;
      if (status) {
        const text = typeof status.condition === "string" ? status.condition.trim() : "";
        const known = status.sentinel === true || status.sentinel === undefined;
        goal = status.met === false && known && text ? text : undefined;
      } else if (entry.type === "system" && typeof entry.content === "string" &&
          /^\s*(?:<local-command-stdout>\s*)?Goal cleared\b/.test(entry.content)) {
        goal = undefined;
      }
    }
    return goal !== undefined;
  } catch {
    return false;
  } finally {
    if (fd !== undefined) closeSync(fd);
  }
}

process.once("message", async input => {
  const file = sharedModule();
  if (!file) return;
  const { correction, enabled, dialogRows, malformed, quiet, quietForGoal, reminder } = await import(pathToFileURL(file).href);
  const cause = malformed(input.last_assistant_message);
  const rows = dialogRows(input.last_assistant_message, { coordinator: true, sentBack: false, dialog: "none" });
  if (!cause && (!rows.length || quiet(rows)) || !await enabled("claude")) return;
  if (!cause && await quietForGoal(() => transcriptGoal(input.transcript_path))) return;
  // The Stop hooks run at the same time. While goal-carry.mjs orders the handoff or the handoff runs, the questions go
  // into the handoff file: no dialog reminder then.
  try { if (await (await import("./context-limit.mjs")).handoffPending(input)) return; } catch { /* No check. */ }
  if (turnHistory(input, !!cause) !== "clear") return;
  if (cause) return void process.send(correction(cause));
  // An identical earlier reply can match before Claude Code flushes a dismissal.
  await delay(100);
  if (turnHistory(input) === "clear") process.send(reminder(rows, "AskUserQuestion"));
});
