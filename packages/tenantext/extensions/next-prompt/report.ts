/**
 * The reader of the report forms of the dummies skill: "Compact report syntax 2" and "Detailed report syntax 2"
 * (both in SYNTAX.md of the skill), and the older "Detailed report syntax 1" that sessions which started before the
 * change still write.
 * It reads text and session entries; it has no side effect.
 */

/** The accepted text of a suggestion has at most this count of characters. A longer candidate gives no suggestion. */
export const MAX_CHARS = 100;

const REPORT = /^\*\*REPORT [1-9][0-9]*(?: \((?:[2-9]|[1-9][0-9]+) turns\))?\*\* \S(?:.*\S)?$/;
const OUTCOME = /^\*\*OUTCOME\*\* \S(?:.*\S)?$/;
const ITEM = /^- \*\*\[([1-9][0-9]*)\]\*\* (Done|Failed|Unverified|Running|Blocked|Proposal|Needs approval|Retired): \S(?:.*\S)?$/;
const WARNING = /^\*\*Warning:\*\* \S(?:.*\S)?$/;
const NEXT = /^\*\*Next:\*\*$/;
// A condition holds no colon, except one between two digits: a time such as 08:45.
export const ACTION = /^- \*\*\[([a-z]+)\]\*\* (Agent|Owner decides|Owner)(?:, ((?:[^:]|(?<=[0-9]):(?=[0-9]))+))?: (\S(?:.*\S)?)$/;
const CONTEXT = /^ {4}- (\S(?:.*\S)?)$/;
const NONE = /^\*\*Next:\*\* None\. \S(?:.*\S)?$/;
// Detailed report syntax 1. A heading of level 2, the Next heading, its action and none lines, and the page entry line.
const HEADING = /^## \S/;
const DETAILED_NEXT = "## Next";
const DETAILED_ACTION = /^- \*\*\[([A-Z]+)\]\*\* (Agent|Owner decides|Owner)(?:, ((?:[^:]|(?<=[0-9]):(?=[0-9]))+))?: (\S(?:.*\S)?)$/;
const DETAILED_NONE = /^None\. \S(?:.*\S)?$/;
const ADDED = /^added: \S/;
// Detailed report syntax 2. The rule line, the two action headings and their action lines. A condition is in
// italics after the label. `Decide` and `Do` give the actor values `Owner decides` and `Owner`. An Agent text
// starts with no `*` and no actor word, so a malformed condition or a misplaced owner row matches no pattern.
const RULE = "---";
const OWNER_HEADING = "## Owner";
const AGENT_HEADING = "## Agent";
export const OWNER_ACTION = /^- \*\*\[([A-Z]+)\]\*\* (?:\*((?:[^:*]|(?<=[0-9]):(?=[0-9]))+):\* )?(Decide|Do): (\S(?:.*\S)?)$/;
export const AGENT_ACTION = /^- \*\*\[([A-Z]+)\]\*\* (?:\*((?:[^:*]|(?<=[0-9]):(?=[0-9]))+):\* )?(?!\*|(?:Agent|Owner decides|Owner|Decide|Do)[:,])(\S(?:.*\S)?)$/;
const STATE_HEADING = /^## (?:✓ Done|✗ Failed|» Running|! Blocked|\? Not verified)$/;
// The start of an action row of syntax 2. Below `## Owner` or `## Agent` it makes an action block, not a subject
// heading of syntax 1. After the last block it makes the report ambiguous.
const ROW_START = /^- \*\*\[[A-Z]+\]\*\*(?= )/;
// A list line that looks like an action row, also with a wrong label or leading spaces. After the last block of
// syntax 2 it makes the report ambiguous.
const LATE_ROW = /^[ \t]*[-*+] \*\*\[/;
// A plain warning anywhere in the readable lines. A loose test: a line with a wrong end still counts.
const WARNING_START = /^\*\*Warning:\*\*/;
// A warning in a quote line counts in each syntax, also when the other quote lines are skipped.
const QUOTE_WARNING = /^> \*\*Warning:\*\* /;
// A fence opens with three or more backticks or tildes after at most three spaces.
const FENCE_OPEN = /^ {0,3}(`{3,}|~{3,})/;
const QUOTE = /^>/;
// An empty line holds nothing or spaces only.
const EMPTY = /^ *$/;
// The characters that a draft never holds, in both syntaxes: each control character (the tab too), each format
// character (the zero-width, hidden and bidirectional controls are format characters), and the line and paragraph
// separators. A test of the categories also covers each new character of these categories.
const UNSAFE = /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u;
// The characters that make a detailed message ambiguous in both readers: the unsafe characters other than the tab.
// A carriage return that is not before a line feed stays in its line, so it is one of them. The regular expressions
// of the two readers read some of these characters in different ways, so no reader parses a line that holds one.
const HIDDEN = /[^\P{Cc}\t]|[\p{Cf}\p{Zl}\p{Zp}]/u;

export interface Action { label: string; actor: "Agent" | "Owner decides" | "Owner"; condition?: string; text: string; context?: string[] }
export type Report =
  /** `detail` names the mistake when the message is a report (meantReport). */
  | { status: "missing"; detail: string }
  | { status: "ambiguous"; detail: string }
  | { status: "none" }
  | { status: "next"; items: ReadonlyMap<string, string>; actions: readonly Action[]; warning: boolean; unsafe: boolean };

export type Suggestion =
  | { kind: "suggestion"; action: string; text: string }
  | { kind: "none"; reason: "no-final-message" | "missing" | "ambiguous" | "no-next" | "owner" | "conditional" | "approval" | "unlinked" | "unsafe" | "overlong" };

/**
 * The lines that a program reads: each line outside a code fence that is not a quote. A line ends at a line feed,
 * with an optional carriage return before it.
 * A fence closes at the next line of only the same character, at least as many times, after at most
 * three spaces and before spaces only. An open fence runs to the end of the message.
 * `warning` is true when a readable line is a plain warning or a quote line outside a fence is a quote warning,
 * at any place of the message: one rule for each syntax.
 */
export function readableLines(text: string): { lines: string[]; warning: boolean } {
  const out: string[] = [];
  let quoteWarning = false;
  let close: RegExp | undefined;
  for (const line of text.split(/\r?\n/)) {
    if (close) { if (close.test(line)) close = undefined; continue; }
    const fence = FENCE_OPEN.exec(line);
    if (fence) { close = new RegExp(`^ {0,3}${fence[1][0] === "`" ? "`" : "~"}{${fence[1].length},} *$`); continue; }
    if (!QUOTE.test(line)) out.push(line);
    else if (QUOTE_WARNING.test(line)) quoteWarning = true;
  }
  return { lines: out, warning: quoteWarning || out.some(line => WARNING_START.test(line)) };
}

/**
 * Bijective base-26 from `first`: a..z, aa..az, ba..zz, aaa... for syntax 2, and A..Z, AA... for the detailed form.
 * No label-length or action-count cap.
 */
function nextActionLabel(label: string, first = "a"): string {
  const last = String.fromCharCode(first.charCodeAt(0) + 25);
  for (let i = label.length - 1; i >= 0; i--) {
    if (label[i] !== last) return label.slice(0, i) + String.fromCharCode(label.charCodeAt(i) + 1) + first.repeat(label.length - i - 1);
  }
  return first.repeat(label.length + 1);
}

/**
 * The pattern of the lines that compete with a compact report below a detailed heading: the `action` or `none`
 * lines of syntax 1 below `## Next`, and each line that starts as an action row below `## Owner` and `## Agent`.
 */
function competitor(heading: string): ((line: string) => boolean) | undefined {
  if (heading === DETAILED_NEXT) return line => DETAILED_ACTION.test(line) || DETAILED_NONE.test(line);
  if (heading === OWNER_HEADING || heading === AGENT_HEADING) return line => ROW_START.test(line);
  return undefined;
}

/**
 * True when a `## Next`, `## Owner` or `## Agent` line is followed, after at most one empty line, by a competing
 * line. A competing line holds no hidden character; the hidden test comes first. The regular expressions of the
 * two readers read `.` and `\S` in different ways only for hidden characters, so the answer is the same in both.
 */
function hasDetailedBlock(lines: readonly string[]): boolean {
  return lines.some((line, i) => {
    const test = competitor(line);
    if (!test) return false;
    let below = i + 1;
    if (below < lines.length && EMPTY.test(lines[below])) below++;
    return below < lines.length && !HIDDEN.test(lines[below]) && test(lines[below]);
  });
}

/** The index of the first non-empty line, or of the next one after an `added` line. */
function headline(lines: readonly string[]): number {
  const first = lines.findIndex(line => !EMPTY.test(line));
  return ADDED.test(lines[first]) ? lines.findIndex((line, i) => i > first && !EMPTY.test(line)) : first;
}

/** Only the immediately preceding action in this block can own a context line. */
function appendContext(action: Action, line: string): boolean {
  const match = CONTEXT.exec(line);
  if (!match) return false;
  (action.context ??= []).push(match[1]);
  return true;
}

/** An empty line ends the action block. A detached bullet cannot silently drop its context. */
function detachedContext(lines: readonly string[], end: number): boolean {
  while (end < lines.length && EMPTY.test(lines[end])) end++;
  return end < lines.length && CONTEXT.test(lines[end]);
}

/**
 * Parse detailed report syntax 2: the `---` line, then `## Owner` and `## Agent` in this order, each at most one
 * time and each with one or more action lines. The labels run in one sequence over both sections. No `##` heading
 * follows the actions; the text after the last block gives no action. A `## Next` line in the message is a mix
 * of the two detailed syntaxes, so the caller makes it ambiguous before this step.
 */
function parseDetailed2(lines: readonly string[], warning: boolean): Report {
  if (lines.some(line => HIDDEN.test(line))) return { status: "ambiguous", detail: "a control, format or separator character in the text" };
  const sections = lines.flatMap((line, i) => line === OWNER_HEADING || line === AGENT_HEADING ? [i] : []);
  const names = sections.map(i => lines[i]);
  if (names.length > 2 || new Set(names).size !== names.length || names[0] === AGENT_HEADING && names.length === 2) {
    return { status: "ambiguous", detail: "the Owner and Agent headings must stand one time each, Owner first" };
  }
  let last = lines.length - 1;
  while (!HEADING.test(lines[last])) last--;
  if (last !== sections[sections.length - 1]) return { status: "missing", detail: "a ## heading after the Owner and Agent sections" };
  let rule = sections[0] - 1;
  if (rule >= 0 && EMPTY.test(lines[rule])) rule--;
  if (rule < 0 || lines[rule] !== RULE) return { status: "ambiguous", detail: "no --- line before the actions" };
  const first = headline(lines);
  if (!isParagraph(lines[first])) return { status: "ambiguous", detail: "no result paragraph before the first heading" };
  const actions: Action[] = [];
  let label = "A";
  let end = 0;
  for (const [n, section] of sections.entries()) {
    if (n > 0 && lines.slice(end, section).some(line => !EMPTY.test(line))) {
      return { status: "ambiguous", detail: "text between the Owner and Agent sections" };
    }
    const owner = lines[section] === OWNER_HEADING;
    const count = actions.length;
    end = section + 1;
    if (end < lines.length && EMPTY.test(lines[end])) end++;
    for (; end < lines.length && !EMPTY.test(lines[end]); end++) {
      if (actions.length > count && appendContext(actions[actions.length - 1], lines[end])) continue;
      const match = (owner ? OWNER_ACTION : AGENT_ACTION).exec(lines[end]);
      if (!match) return { status: "ambiguous", detail: "line in an action section matches no pattern" };
      const [found, condition, verb, text] = owner ? match.slice(1) : [match[1], match[2], undefined, match[3]];
      if (found !== label) return { status: "ambiguous", detail: "action labels must restart at A and follow base-26 order" };
      const actor = owner ? (verb === "Decide" ? "Owner decides" : "Owner") : "Agent";
      actions.push({ label, actor, ...(condition ? { condition } : {}), text });
      label = nextActionLabel(label, "A");
    }
    if (actions.length === count) return { status: "ambiguous", detail: "action heading with no action" };
  }
  if (detachedContext(lines, end)) return { status: "ambiguous", detail: "context after an empty line" };
  if (lines.slice(end).some(line => LATE_ROW.test(line))) return { status: "ambiguous", detail: "action row after an empty line" };
  return { status: "next", items: new Map(), actions, warning, unsafe: lines.slice(first, end).some(line => UNSAFE.test(line)) };
}

/** A result paragraph starts with no `#` and no `---`. */
function isParagraph(line: string): boolean {
  return !line.startsWith("#") && !line.startsWith(RULE);
}

/** True when an `## Owner` or `## Agent` line is followed, after at most one empty line, by an action row. */
function hasSyntax2Block(lines: readonly string[]): boolean {
  return lines.some((line, i) => {
    if (line !== OWNER_HEADING && line !== AGENT_HEADING) return false;
    const below = i + 1 < lines.length && EMPTY.test(lines[i + 1]) ? i + 2 : i + 1;
    return below < lines.length && ROW_START.test(lines[below]);
  });
}

/** A message with no action block and no `## Next` heading. */
function missingRows(lines: readonly string[]): Report {
  return { status: "missing", detail: lines.includes(OWNER_HEADING) || lines.includes(AGENT_HEADING)
    ? "no action row below the Owner or Agent heading" : "no Owner, Agent or Next heading with the next actions" };
}

/**
 * True when the writer meant a report, also a broken one. A heading `Next`, `Owner` or `Agent` alone is no proof: an
 * ordinary answer can hold it. The proof is a compact head line, a state heading of the detailed form, or an action
 * heading with an action row below it or its `---` line above it. Below `---`, `## Next` also needs the word None.
 */
export function meantReport(text: string): boolean {
  const { lines } = readableLines(text);
  return lines.some((line, i) => {
    if (REPORT.test(line) || OUTCOME.test(line) || STATE_HEADING.test(line)) return true;
    const next = line === DETAILED_NEXT;
    if (!next && line !== OWNER_HEADING && line !== AGENT_HEADING) return false;
    const above = lines[i > 0 && EMPTY.test(lines[i - 1]) ? i - 2 : i - 1];
    const below = lines[i + 1 < lines.length && EMPTY.test(lines[i + 1]) ? i + 2 : i + 1] ?? "";
    return LATE_ROW.test(below) || above === RULE && (!next || /^None\b/.test(below));
  });
}

/**
 * Parse a detailed message, for a message with no compact head line. A message with an action block below
 * `## Owner` or `## Agent` is detailed syntax 2; with a `## Next` line too, it mixes the two syntaxes and is
 * ambiguous. Else syntax 1 (and the `## Next` None block of syntax 2, which is the same) needs one `## Next` line,
 * and it must be the last level-2 heading; an `## Owner` or `## Agent` subject heading over other text can stand
 * before it. The block ends at the first empty line after its last line; the text after it gives no action.
 */
function parseDetailed(lines: readonly string[], warning: boolean): Report {
  const nexts = lines.flatMap((line, i) => line === DETAILED_NEXT ? [i] : []);
  if (hasSyntax2Block(lines)) {
    if (nexts.length > 0) return { status: "ambiguous", detail: "a Next heading and an Owner or Agent action block" };
    return parseDetailed2(lines, warning);
  }
  if (nexts.length === 0) return missingRows(lines);
  if (lines.some(line => HIDDEN.test(line))) return { status: "ambiguous", detail: "a control, format or separator character in the text" };
  if (nexts.length > 1) return { status: "ambiguous", detail: "two Next headings" };
  const next = nexts[0];
  let last = lines.length - 1;
  while (!HEADING.test(lines[last])) last--;
  if (last !== next) return { status: "missing", detail: "a ## heading after the Next section" };
  const first = headline(lines);
  if (!isParagraph(lines[first])) return { status: "ambiguous", detail: "no result paragraph before the first heading" };
  const actions: Action[] = [];
  let label = "A";
  let none = false;
  let end = next + 1;
  if (end < lines.length && EMPTY.test(lines[end])) end++;
  for (; end < lines.length && !EMPTY.test(lines[end]); end++) {
    const line = lines[end];
    if (none) return { status: "ambiguous", detail: "line after the None line" };
    if (actions.length === 0 && DETAILED_NONE.test(line)) { none = true; continue; }
    const match = DETAILED_ACTION.exec(line);
    if (!match) return { status: "ambiguous", detail: "line in the Next block matches no pattern" };
    const [, found, actor, condition, action] = match;
    if (found !== label) return { status: "ambiguous", detail: "action labels must restart at A and follow base-26 order" };
    actions.push({ label, actor: actor as Action["actor"], ...(condition ? { condition } : {}), text: action });
    label = nextActionLabel(label, "A");
  }
  if (none) return { status: "none" };
  if (actions.length === 0) return { status: "ambiguous", detail: "Next heading with no action and no None line" };
  return { status: "next", items: new Map(), actions, warning, unsafe: lines.slice(first, end).some(line => UNSAFE.test(line)) };
}

/**
 * Parse syntax 2, or the detailed syntax when the message has no syntax 2 head line. A syntax 2 message is
 * ambiguous when it also holds a detailed action block; a `## Next` heading over ordinary text leaves it syntax 2.
 * Each step reads the lines of `readableLines`.
 * Legacy uppercase and mixed blocks fail closed; no subject relation is inferred.
 */
export function parseReport(text: string): Report {
  const { lines, warning: anyWarning } = readableLines(text);
  const heads = lines.flatMap((line, i) => REPORT.test(line) || OUTCOME.test(line) ? [i] : []);
  if (heads.length === 0) return parseDetailed(lines, anyWarning);
  if (hasDetailedBlock(lines)) return { status: "ambiguous", detail: "a compact head line and a detailed Next block" };
  if (heads.length > 1) return { status: "ambiguous", detail: "two report lines" };
  const items = new Map<string, string>();
  const actions: Action[] = [];
  let label = "a";
  const warning = anyWarning;
  let unsafe = UNSAFE.test(lines[heads[0]]);
  // 0 items, 1 warnings, 2 next actions, 3 after the none line. The block ends at an empty line after stage 2 or 3.
  let stage = 0;
  for (let i = heads[0] + 1; i < lines.length; i++) {
    const line = lines[i];
    if (EMPTY.test(line)) {
      if (stage === 2 && actions.length === 0) return { status: "ambiguous", detail: "next line with no action below it" };
      if (stage === 2 && detachedContext(lines, i)) return { status: "ambiguous", detail: "context after an empty line" };
      if (stage >= 2) break;
      continue;
    }
    unsafe ||= UNSAFE.test(line);
    let match: RegExpExecArray | null;
    if (stage === 3) return { status: "ambiguous", detail: "line after the none line" };
    if (actions.length && appendContext(actions[actions.length - 1], line)) continue;
    if (NONE.test(line)) {
      if (stage === 2) return { status: "ambiguous", detail: "second next line" };
      stage = 3;
    } else if ((match = ITEM.exec(line))) {
      if (stage > 0) return { status: "ambiguous", detail: "item out of order" };
      if (match[1] !== String(items.size + 1)) return { status: "ambiguous", detail: "item numbers must restart at 1 and increase by 1" };
      items.set(match[1], match[2]);
    } else if (WARNING.test(line)) {
      if (stage > 1) return { status: "ambiguous", detail: "warning out of order" };
      stage = 1;
    } else if (NEXT.test(line)) {
      if (stage === 2) return { status: "ambiguous", detail: "second next line" };
      stage = 2;
    } else if (stage === 2 && (match = ACTION.exec(line))) {
      const [, found, actor, condition, action] = match;
      if (found !== label) return { status: "ambiguous", detail: "action labels must restart at a and follow base-26 order" };
      actions.push({ label, actor: actor as Action["actor"], ...(condition ? { condition } : {}), text: action });
      label = nextActionLabel(label);
    } else {
      return { status: "ambiguous", detail: "line in the block matches no pattern" };
    }
  }
  if (items.size === 0) return { status: "ambiguous", detail: "no report items" };
  if (stage === 3) return { status: "none" };
  if (stage < 2) return { status: "missing", detail: "no **Next:** line below the report line" };
  if (actions.length === 0) return { status: "ambiguous", detail: "next line with no action below it" };
  return { status: "next", items, actions, warning, unsafe };
}

/** The proposed accepted text. The owner confirms the form at acceptance. */
export function acceptedText(action: Action): string {
  return `Continue action ${action.label}: ${action.text}`;
}

/** Independent labels cannot establish safe subject linkage. Any report-wide restriction suppresses the draft. */
export function suggestFromReport(report: Report): Suggestion {
  if (report.status === "missing" || report.status === "ambiguous") return { kind: "none", reason: report.status };
  if (report.status === "none") return { kind: "none", reason: "no-next" };
  if (report.unsafe) return { kind: "none", reason: "unsafe" };
  if (report.actions.some(action => action.actor !== "Agent")) return { kind: "none", reason: "owner" };
  if (report.actions.some(action => action.condition !== undefined)) return { kind: "none", reason: "conditional" };
  const states = [...report.items.values()];
  if (states.includes("Needs approval")) return { kind: "none", reason: "approval" };
  if (report.warning || states.some(state => state === "Retired" || state === "Proposal" || state === "Blocked")) {
    return { kind: "none", reason: "unlinked" };
  }
  const first = report.actions[0];
  const text = acceptedText(first);
  if ([...text].length > MAX_CHARS) return { kind: "none", reason: "overlong" };
  return { kind: "suggestion", action: first.label, text };
}

interface EntryLike { type?: unknown; message?: { role?: unknown; stopReason?: unknown; content?: unknown } }

/**
 * The text of the final assistant message of a branch, or undefined.
 * The last message of the branch must be an assistant message that stopped normally. A later user message,
 * tool result or custom message means that the report is not the current one. Tool output is never read.
 */
export function finalAssistantText(branch: readonly unknown[]): string | undefined {
  for (let i = branch.length - 1; i >= 0; i--) {
    const entry = branch[i] as EntryLike | undefined;
    if (!entry || (entry.type !== "message" && entry.type !== "custom_message")) continue;
    const message = entry.message;
    if (entry.type !== "message" || message?.role !== "assistant" || message.stopReason !== "stop") return undefined;
    if (!Array.isArray(message.content)) return undefined;
    return message.content
      .filter((part): part is { type: "text"; text: string } => part?.type === "text" && typeof part.text === "string")
      .map(part => part.text).join("\n");
  }
  return undefined;
}

/** The suggestion of a session branch. */
export function suggestFromBranch(branch: readonly unknown[]): Suggestion {
  const text = finalAssistantText(branch);
  if (text === undefined) return { kind: "none", reason: "no-final-message" };
  return suggestFromReport(parseReport(text));
}
