import {
  DEFAULT_COMPACTION_SETTINGS, findCutPoint, generateSummaryWithUsage, SettingsManager,
  type ExtensionAPI, type ExtensionContext, type SessionMessageEntry, type TurnEndEvent,
} from "@earendil-works/pi-coding-agent";

export const ENV = "TENANTEXT_COMPACT_AT_TOKENS";
export const PANE_ENV = "TENANTEXT_PANE_COMPACT_AT_TOKENS";
export const DEFAULT_THRESHOLD = 400_000;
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

// ctx.compact() aborts the run. Pi instead accepts a compaction draft at turn_end, after it
// saves all tool results and before it checks the projected context for native compaction.
async function compactTurn(pi: ExtensionAPI, event: TurnEndEvent, ctx: ExtensionContext, target: string) {
  const model = ctx.model;
  const signal = ctx.signal;
  if (!model || signal?.aborted || event.outcome !== "completed" || event.message.role !== "assistant"
      || event.message.stopReason === "length" || event.entries.some(entry => entry.type === "compaction")) return;

  // Use only projected conversation messages: Pi replays the system prompt and applies context edits.
  const messages: SessionMessageEntry[] = [];
  let previous: string | undefined;
  for (const { sourceEntry, messages: projected } of event.context.contextEntries) {
    for (const message of projected) {
      if (message.role === "compactionSummary") previous = message.summary;
      else if (message.role !== "system") messages.push({ ...sourceEntry, type: "message", message });
    }
  }
  const { compaction: settings, retry } = pi.getSettings();
  const keep = settings?.modelOverrides?.[target]?.keepRecentTokens
    ?? settings?.keepRecentTokens ?? DEFAULT_COMPACTION_SETTINGS.keepRecentTokens;
  // Pi's cut never separates a tool result from its call. Keep at least the latest assistant batch
  // if the entire conversation fits the retention budget (for example, a small pane limit).
  const { firstKeptEntryIndex } = findCutPoint(messages, 0, messages.length, keep);
  const cut = firstKeptEntryIndex || messages.findIndex(entry => entry.id === event.messageEntryId);
  if (cut <= 0 || !ctx.sessionManager.getEntry(messages[cut].id)) return;
  // The helper returns text and usage only. Inspect the stream's shared result on each retry.
  let complete = false;
  const { text, usage } = await generateSummaryWithUsage(
    messages.slice(0, cut).map(entry => entry.message), model, undefined, undefined, undefined,
    signal, INSTRUCTIONS, previous, ctx.thinkingLevel, async (...args) => {
      const stream = ctx.modelRegistry.streamSimple(...args);
      complete = (await stream.result()).stopReason === "stop";
      return stream;
    }, undefined, SettingsManager.inMemory({ retry }).getRetrySettings(),
  );
  if (signal?.aborted || ctx.model !== model) return;
  if (!complete || !text.trim()) throw new Error("Compaction returned an incomplete or empty summary.");
  return { entries: [...event.entries, {
    type: "compaction" as const, summary: text, firstKeptEntryId: messages[cut].id, usage,
  }] };
}

export default function settledCompact(pi: ExtensionAPI): void {
  const limit = threshold();
  const target = process.env.TENANTEXT_LIMITS_MODEL;
  const pane = Number(process.env[PANE_ENV]);
  const limited = (ctx: ExtensionContext) => Number.isSafeInteger(pane) && pane > 0
    && ctx.model && `${ctx.model.provider}/${ctx.model.id}` === target;
  if (limit === undefined && !target) return;
  let armed = false;
  let compacting = false;
  let boundaryFailed = false;
  // After a compaction, the token count dates from before it until a new assistant turn ends.
  let stale = false;

  const check = (ctx: ExtensionContext) => {
    if (limit === undefined || limited(ctx) || armed || compacting || stale) return;
    const tokens = ctx.getContextUsage()?.tokens;
    if (tokens == null || tokens < limit) return;
    armed = true;
    if (ctx.hasUI) ctx.ui.notify(`Context at ${tokens} tokens: compaction follows when this run is finished.`, "info");
  };

  pi.on("turn_end", async (event, ctx) => {
    stale = false;
    if (!target || !limited(ctx)) return check(ctx);
    armed = false;
    if (compacting || boundaryFailed || (ctx.getContextUsage()?.tokens ?? 0) < pane) return;
    const signal = ctx.signal;
    try {
      return await compactTurn(pi, event, ctx, target);
    } catch {
      boundaryFailed = true;
      if (ctx.hasUI && !signal?.aborted) {
        ctx.ui.notify("Turn compaction failed. Pi can still compact this run.", "warning");
      }
    }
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
    boundaryFailed = false;
    if (!armed || limited(ctx) || compacting || event.aborted) return;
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
