import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { dummiesOn, roleOfName } from "./dummies.ts";
import { meantReport, parseReport, type Action } from "./report.ts";

export interface Turn {
  coordinator: boolean;
  sentBack: boolean;
  dialog: "none" | "asked" | "closed";
}

function missingContext(row: Action): boolean {
  return row.actor !== "Agent" && !row.context?.length;
}

/** A `Do` row says in its second bullet why only the owner can do it. The mark can be bold. */
function missingReason(row: Action): boolean {
  return row.actor === "Owner" && !/^(?:Only you:|\*\*Only you:\*\*) \S/.test(row.context?.[1] ?? "");
}

// The action is only a command in inline code, a push or a message to a pane. A place can stand before it: "On Fedora, run ...".
const PANE = "`?[\\w.-]+/(?:coordinator|worker|reviewer|researcher|scout)\\d*`?";
const STEP = new RegExp("^(?:(?:On|In) [^,]+, )?(?:" + [
  "(?:run|execute) `",
  "(?:type|paste|enter|send) `[/!]", "send `hc send ",
  "push .*(?:\\bcommits?\\b|\\bbranch\\b|\\btag\\b|`)",
  // "Tell <pane> if ..." asks for a fact that the owner has.
  `(?:tell|notify|inform) ${PANE} (?:that|to|about)\\b`, `ask ${PANE}`,
  "(?:stop|start|restart|close|update|install|remove) [^`]* with `[^` ]+ [^`]+`\\.?$",
].join("|") + ")", "i");
// A second act beside the command, outside inline code: the action is not only a command.
const SECOND_ACT = /\b(?:press|open|click|tap|choose|select|answer|check|confirm|allow|palette)\b/i;
// The same, also in the reason. These words are common in a message ("the scan is on hold"), so they count only at the
// start of a sentence, after a colon, or after "and", "then", "to" or "you".
const PERSON_ACT = /(?:[.!?;:]|\b(?:and|then|to|you))\s+(?:insert|scan|decide|prefer)\b/i;
// What only a person can do or have, in the action or in the reason. A loose list: in doubt the row stays.
const PERSONAL = new RegExp("\\b(?:" + [
  "sign(?:s|ed|ing)?[ -]?(?:in|up)", "log(?:s|ged|ging)?[ -]?(?:in|on)", "accounts?", "browser", "passwords?", "passphrase", "passcode",
  "secrets?", "tokens?", "credentials?", "keychain", "sudo", "(?<!(?:Claude|VS|exit|source) )codes?", "PIN", "touch", "fingerprint", "keys?",
  "phone", "tablet", "physical(?:ly)?", "devices?", "cable", "plug", "buttons?", "hands?", "your (?:room|home|desk)", "own terminal",
  "screens?", "look(?:s|ing)?", "watch", "judg\\w*", "personal", "taste",
].join("|") + ")\\b", "i");
// The same, but only outside inline code: a branch or a path can have such a name.
const DEVICE = /\b(?:USB|sticks?|authenticator)\b/i;
// Commands that a rule keeps for the owner.
const OWNER_COMMAND = /\bcommandr order\b(?! +list\b)|(?<![\w/])\/(?:goal|reload)\b|\bonly (?:when|if) you\b/i;

/** A `Do` row that an agent can do itself: only a command, a push or a message, and nothing in it needs a person. */
export function agentCanDo(row: Action): boolean {
  const text = row.text.replaceAll("**", "");
  const all = `${text}\n${row.context?.[1]?.replaceAll("**", "") ?? ""}`;
  const noCode = (part: string) => part.replace(/`[^`]*`/g, "");
  return row.actor === "Owner" && STEP.test(text) && !SECOND_ACT.test(noCode(text)) && !PERSON_ACT.test(noCode(all)) &&
    !PERSONAL.test(all) && !DEVICE.test(noCode(all)) && !OWNER_COMMAND.test(all);
}

/** The report needs one rewrite for this row, also when the row waits for its condition. */
function incomplete(row: Action): boolean {
  return missingContext(row) || missingReason(row) || agentCanDo(row);
}

function needsGrilling(row: Action): boolean {
  return /\bneeds a grilling round\b/i.test(row.text);
}

/** A call counts even if the owner dismissed the dialog. Labels restart on the next report. */
export function dialogRows(text: string, turn: Turn): Action[] {
  if (!turn.coordinator || turn.sentBack || turn.dialog !== "none") return [];
  const report = parseReport(text);
  if (report.status !== "next" || report.unsafe) return [];
  // Grilling skips the question, not the rules about the bullets of every Owner row.
  return report.actions.filter(row => !needsGrilling(row) || incomplete(row));
}

/** The exact cause when the text holds a report that no program can read, else undefined. A text with no report is no mistake. */
export function malformed(text: string): string | undefined {
  const report = parseReport(text);
  if (report.status !== "ambiguous" && report.status !== "missing") return undefined;
  return meantReport(text) ? report.detail : undefined;
}

/** The one request to correct a malformed report. It asks for no dialog: the owner can have answered one in this turn. */
export function correction(cause: string): string {
  return `No program can read your last report: ${cause}. Write the whole report once more in the form that this session uses (COMPACT.md or DETAILED.md of the dummies skill), with this mistake corrected and the same facts. Do no other work for it. Open no second dialog for a decision that you asked in this turn, and add no second DUMMIES entry.`;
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
 * True when the rows get no reminder: no question row is ready, each Owner row has its context bullets and its reason, and
 * no `Do` row is a step that the agent can do.
 * When a reminder comes, it still names each row of `dialogRows`, also the rows that wait.
 */
export function quiet(rows: Action[]): boolean {
  return !strict() && !rows.some(row => incomplete(row) || (!needsGrilling(row) && ready(row)));
}

/** True when an open goal stops the reminder. A check that fails counts as no goal, so the reminder comes. */
export async function quietForGoal(open: () => boolean | Promise<boolean>): Promise<boolean> {
  if (strict()) return false;
  try { return await open() === true; } catch { return false; }
}

const OWNER_STEPS = "Never do a step that \"Limits that stay\" keeps for the owner (publish, delete, cost, secret, restart, deploy) without a question, also inside the task. A push needs the owner's word or standing permission.";
// These two rules come first on every path: each later line can tell the agent to act or to ask.
const WAIT = "A row whose condition is unmet or unknown stays in the report with its condition: do and ask nothing for it yet.";
const REFUSED = "After a refusal of the harness, do not repeat or bypass the step and change no setting: report it and write `Decide: Allow me to <step>`. An answer of the owner does not lift the refusal by itself.";

export function reminder(rows: Action[], tool: string): string {
  const names = (found: Action[]) => found.map(row => `[${row.label}]`).join(", ");
  const labels = names(rows.filter(row => missingReason(row) && !agentCanDo(row)));
  const steps = names(rows.filter(agentCanDo));
  const rewrite = [rows.some(missingContext)
    ? "Rewrite the report once in syntax 2 with two context bullets directly below each Owner row (no empty line; start each line with four spaces and `- `): what the named thing is, then what the answer starts or stops." : "",
    labels ? `${labels}: this Do row does not say why only the owner can do it.` : "",
    steps ? `${steps}: this Do row is only a command, a push or a message.` : "",
    labels || steps ? [
      "For each Do row named here, the first match wins:",
      "1. A person must act: keep `Do` and start the second bullet with `Only you: ` and that act. Put a ready sign-in command, with no secret, into a pane beside this one, do not start it, and say so in the row.",
      "2. The step is ready, not refused, and permitted by the task or the standing permission of the owner: do it and remove the row after success.",
      "3. Otherwise: write `Decide: Allow me to <step>` and keep a condition of the row.",
    ].join("\n") : "",
  ].filter(Boolean).join("\n");
  const first = `${WAIT}\n${REFUSED}`;
  // No "I did it" question for a step of the agent.
  const questions = rows.filter(row => !needsGrilling(row) && !agentCanDo(row));
  if (!questions.length) return labels || steps ? `${first}\n${rewrite}\nAsk the ready new Decide rows in one dialog with ${tool}, at most four together.\n${OWNER_STEPS}` : `${first}\n${rewrite}`;
  return [
    first,
    ...(rewrite ? [rewrite] : []),
    "If no row is ready, do not open a dialog.",
    `Otherwise use ${tool} once for up to four ready rows${rewrite ? ", also new Decide rows" : ""}. For each question, copy only the line beginning with its [label]${rewrite ? ", or its corrected text" : ""}.`,
    "Keep the remaining rows in the report.",
    "Give the recommended choice first, two alternatives and Defer (four options maximum). Describe each choice briefly.",
    "For Do, recommend the owner's action: 'I did it' or 'I do it later'.",
    `A ready Agent row inside the task or the standing permission of the owner, and not refused, needs no question: do it and report it. ${OWNER_STEPS} For another Agent row, recommend starting now. If you already added the DUMMIES entry, do not add another.`,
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
