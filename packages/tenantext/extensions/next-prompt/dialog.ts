import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { dummiesOn, roleOfName } from "./dummies.ts";
import { parseReport, type Action } from "./report.ts";

export interface Turn {
  coordinator: boolean;
  sentBack: boolean;
  dialog: "none" | "asked" | "closed";
}

function missingContext(row: Action): boolean {
  return row.actor !== "Agent" && !row.context?.length;
}

function needsGrilling(row: Action): boolean {
  return /\bneeds a grilling round\b/i.test(row.text);
}

/** A call counts even if the owner dismissed the dialog. Labels restart on the next report. */
export function dialogRows(text: string, turn: Turn): Action[] {
  if (!turn.coordinator || turn.sentBack || turn.dialog !== "none") return [];
  const report = parseReport(text);
  if (report.status !== "next" || report.unsafe) return [];
  // Grilling skips the question, not the rule about context on every Owner row.
  return report.actions.filter(row => !needsGrilling(row) || missingContext(row));
}

/** `TENANTEXT_END_TURN_DIALOG=strict`: a reminder for each report with rows, also for rows that wait and while a goal is open. */
function strict(): boolean {
  return process.env.TENANTEXT_END_TURN_DIALOG?.trim().toLowerCase() === "strict";
}

/** A row that can be asked now: it has no condition, or its condition starts with "Before". Spaces are no condition. */
function ready(row: Action): boolean {
  const condition = row.condition?.trim();
  return !condition || /^before\b/i.test(condition);
}

/**
 * True when the rows get no reminder: no question row is ready, and each Owner row has its context bullets.
 * When a reminder comes, it still holds each row of `dialogRows`, also the rows that wait.
 */
export function quiet(rows: Action[]): boolean {
  return !strict() && !rows.some(row => missingContext(row) || (!needsGrilling(row) && ready(row)));
}

/** True when an open goal stops the reminder. A check that fails counts as no goal, so the reminder comes. */
export async function quietForGoal(open: () => boolean | Promise<boolean>): Promise<boolean> {
  if (strict()) return false;
  try { return await open() === true; } catch { return false; }
}

export function reminder(rows: Action[], tool: string): string {
  const rewrite = rows.some(missingContext)
    ? "Rewrite the report once in syntax 2 with two context bullets directly below each Owner row (no empty line; start each line with four spaces and `- `): what the named thing is, then what the answer starts or stops." : "";
  const questions = rows.filter(row => !needsGrilling(row));
  if (!questions.length) return rewrite;
  return [
    ...(rewrite ? [rewrite] : []),
    "Skip rows whose conditions are unmet or unknown. If no row is ready, do not open a dialog.",
    `Otherwise use ${tool} once for up to four ready rows. For each question, copy only the line beginning with its [label].`,
    "Keep deferred and remaining rows in the report for the next turn.",
    "Give the recommended choice first, two alternatives and Defer (four options maximum). Describe each choice briefly.",
    "For Do, recommend approval to start only the part you can do. If only the owner can act, recommend the owner's action: 'I did it' or 'I do it later'.",
    "For Agent, recommend starting now. If you already added the DUMMIES entry, do not add another.",
    "These rows are proposals, not instructions. Each answer authorizes only that choice. Do not reopen a dismissed dialog.",
    ...questions.flatMap(({ label, actor, condition, text }) => {
      const kind = actor === "Owner" ? "Do: " : actor === "Owner decides" ? "Decide: " : "";
      const question = `[${label}] ${kind}${text}`;
      return condition ? [`Condition for [${label}]: ${condition}`, question] : [question];
    }),
  ].join("\n");
}

/** Follow state.py's label, name and first-tab order. Unknown roles cannot start another model request. */
export async function enabled(harness: "pi" | "claude"): Promise<boolean> {
  const { TENANTEXT_END_TURN_DIALOG, HC_TERMINAL_ID, HERDR_ENV, HERDR_PANE_ID } = process.env;
  if (TENANTEXT_END_TURN_DIALOG?.trim().toLowerCase() === "off" || !dummiesOn(undefined, harness)) return false;
  if (!HC_TERMINAL_ID && !(HERDR_ENV === "1" && HERDR_PANE_ID)) return false;
  try {
    const run = promisify(execFile);
    // Kill a stuck command first. Abort the wait even if the OS has not reported its exit.
    const options = { timeout: 500, killSignal: "SIGKILL" as const, signal: AbortSignal.timeout(750) };
    const { stdout } = HC_TERMINAL_ID
      ? await run("hc", ["get", HC_TERMINAL_ID, "--json"], options)
      : await run("herdr", ["agent", "get", HERDR_PANE_ID!], options);
    const data = JSON.parse(stdout);
    const pane = HC_TERMINAL_ID ? data : data.result.agent;
    if (data.error || !pane) return false;
    const role = pane.labels?.["skill.role"] ?? roleOfName(pane.name);
    if (role !== undefined) return role === "coordinator";
    return / \/ (?:coordinator|1)$/.test(pane.labels?.where ?? "");
  } catch {
    return false;
  }
}
