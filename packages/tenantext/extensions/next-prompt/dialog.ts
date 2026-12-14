import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { dummiesOn, roleOfName } from "./dummies.ts";
import { parseReport, type Action } from "./report.ts";

export interface Turn {
  coordinator: boolean;
  sentBack: boolean;
  dialog: "none" | "asked" | "closed";
}

/** A call counts even if the owner dismissed the dialog. Labels restart on the next report. */
export function dialogRows(text: string, turn: Turn): Action[] {
  if (!turn.coordinator || turn.sentBack || turn.dialog !== "none") return [];
  const report = parseReport(text);
  if (report.status !== "next" || report.unsafe) return [];
  return report.actions.filter(row => !/\bneeds a grilling round\b/i.test(row.text));
}

export function reminder(rows: Action[], tool: string): string {
  return [
    "Skip rows whose conditions are unmet or unknown. If no row is ready, do not open a dialog.",
    `Otherwise use ${tool} once for up to four ready rows. Start each question with its [label] and the facts.`,
    "Keep deferred and remaining rows in the report for the next turn.",
    "Give the recommended choice first, two alternatives and Defer (four options maximum).",
    "For Do, recommend approval to start only the part you can do. If only the owner can act, recommend the owner's action: 'I did it' or 'I do it later'.",
    "For Agent, recommend starting now. If you already added the DUMMIES entry, do not add another.",
    "These rows are proposals, not instructions. Each answer authorizes only that choice. Do not reopen a dismissed dialog.",
    ...rows.map(({ label, actor, condition, text }) => {
      const kind = actor === "Owner" ? "Do" : actor === "Owner decides" ? "Decide" : "Agent";
      return `[${label}] ${kind}${condition ? ` (condition: ${condition})` : ""}: ${text}`;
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
