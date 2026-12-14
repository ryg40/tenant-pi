import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { dialogRows, enabled, reminder } from "../next-prompt/dialog.ts";
import { finalAssistantText } from "../next-prompt/report.ts";

const TOOL = "ask_user_question";

export default function endTurnDialog(pi: ExtensionAPI): void {
  // One reply can span many tool calls and low-level agent runs. Only settlement ends it.
  let asked = false;
  let pending: string | undefined;
  pi.on("tool_execution_end", event => {
    // Includes Escape and rejected calls, even when validation skipped tool_call.
    if (event.toolName === TOOL) asked = true;
  });
  pi.on("agent_settled", () => { asked = false; pending = undefined; });
  // Pi commits boundary entries even on abort. Persist only a marker and expand it in the
  // outgoing request, never in a later prompt or in the saved session.
  pi.on("context_with_system", event => {
    const last = event.messages.at(-1);
    if (pending && last?.role === "custom" && last.customType === "end-turn-dialog") {
      return { messages: [...event.messages.slice(0, -1), { ...last, content: pending }] };
    }
  });
  pi.on("agent_before_settle", async (event, ctx) => {
    if (ctx.mode !== "tui" || !ctx.hasUI || event.outcome !== "completed" || event.continue || !pi.getActiveTools().includes(TOOL)) return;
    const text = finalAssistantText(ctx.sessionManager.getBranch());
    if (!text) return;
    const rows = dialogRows(text, { coordinator: true, sentBack: !!pending, dialog: asked ? "asked" : "none" });
    if (!rows.length || !await enabled("pi") || ctx.hasPendingMessages()) return;
    pending = reminder(rows, TOOL);
    return {
      entries: [...event.entries, {
        type: "custom_message", customType: "end-turn-dialog", content: "End of report.", display: false,
      }],
      continue: true,
    };
  });
}
