import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

// Arms at a token threshold after a turn and compacts one time when the run has settled.
// ctx.compact() aborts the running agent first, so the compaction waits for agent_settled:
// after agent_end, Pi can still retry, auto-compact or run queued follow-up messages.
export const ENV = "TENANTEXT_COMPACT_AT_TOKENS";
export const DEFAULT_THRESHOLD = 200_000;
const INSTRUCTIONS = "Keep the current task, the open steps, the decisions made and their reasons, and each file path in use.";

/** The token threshold, or undefined when the extension is off. A bad value keeps the default. */
export function threshold(value: string | undefined = process.env[ENV]): number | undefined {
  const text = value?.trim().toLowerCase();
  if (!text) return DEFAULT_THRESHOLD;
  if (text === "off") return undefined;
  if (!/^\d+$/.test(text)) return DEFAULT_THRESHOLD;
  const number = Number(text);
  return number === 0 ? undefined : number;
}

export default function settledCompact(pi: ExtensionAPI): void {
  const limit = threshold();
  if (limit === undefined) return;
  let armed = false;
  let compacting = false;
  // After a compaction, the token count dates from before it until a new assistant turn ends.
  let stale = false;

  const check = (ctx: ExtensionContext) => {
    if (armed || compacting || stale) return;
    const tokens = ctx.getContextUsage()?.tokens;
    if (tokens == null || tokens < limit) return;
    armed = true;
    if (ctx.hasUI) ctx.ui.notify(`Context at ${tokens} tokens: compaction follows when this run is finished.`, "info");
  };

  pi.on("turn_end", (_event, ctx) => {
    stale = false;
    check(ctx);
  });
  pi.on("agent_end", (_event, ctx) => check(ctx));
  pi.on("session_before_compact", () => { compacting = true; });
  pi.on("session_compact", () => {
    compacting = false;
    armed = false;
    stale = true;
  });
  pi.on("session_compact_failed", () => { compacting = false; });
  pi.on("agent_settled", (event, ctx) => {
    if (!armed || compacting || event.aborted) return;
    // Single-shot print and JSON runs exit after the run; a compaction there would be cut off.
    if (ctx.mode === "print" || ctx.mode === "json") return;
    armed = false;
    compacting = true;
    const failed = (error: Error) => {
      compacting = false;
      if (ctx.hasUI) ctx.ui.notify(`Compaction failed: ${error.message}`, "error");
    };
    try {
      ctx.compact({
        customInstructions: INSTRUCTIONS,
        onComplete: () => {
          compacting = false;
          if (ctx.hasUI) ctx.ui.notify("Compaction done.", "info");
        },
        onError: failed,
      });
    } catch (error) {
      failed(error instanceof Error ? error : new Error(String(error)));
    }
  });
}
