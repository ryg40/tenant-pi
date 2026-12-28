/**
 * The handoff row: `handoff 231k / 315k`, the context of a coordinator session now and the limit at which it gets the
 * order to hand off. The Pi extension goal shows it, and so do the Claude Code panel and the agy status line of the full
 * edition. The Claude Code plugin has a byte-equal copy of this file in `claude-code/hooks/` (test/shared.test.ts).
 *
 * The module has no `$` and no Node, and it reads nothing. The caller passes the limit of rowLimit
 * (extensions/goal/limit.ts) and the count of tokens that the check of the order uses in its harness.
 */

/** The row warns from this part of the limit. */
const NEAR = 0.9;

export interface HandoffRow { text: string; tone: "dim" | "warning" }

/** Rounded down, so a count below the limit never reads as the limit. A limit that is no multiple of 1000 needs exact numbers for that. */
const short = (tokens: number, limit: number) => tokens < 1000 || limit % 1000 ? String(tokens) : `${Math.floor(tokens / 1000)}k`;

/** The row text and its tone. A count that is not known yet gives only the limit; Pi reports 0 for a new session. */
export function handoffRow(limit: number, tokens?: number | null): HandoffRow {
  if (!tokens || !Number.isFinite(tokens)) return { text: `handoff at ${short(limit, limit)}`, tone: "dim" };
  const numbers = `${short(tokens, limit)} / ${short(limit, limit)}`;
  if (tokens >= limit) return { text: `handoff due ${numbers}`, tone: "warning" };
  return { text: `handoff ${numbers}`, tone: tokens >= limit * NEAR ? "warning" : "dim" };
}
