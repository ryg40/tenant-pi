import assert from "node:assert/strict";
import test from "node:test";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import extension from "../extensions/end-turn-dialog/index.ts";
import { dialogRows, type Turn } from "../extensions/next-prompt/dialog.ts";
import { coordinator, detailed } from "./end-turn-dialog-fixture.ts";

const compact = `**REPORT 1** The notes are ready
- **[1]** Done: Wrote the notes.
**Next:**
- **[a]** Owner decides: Publish now or wait.
- **[b]** Owner: Open the account.
- **[c]** Owner decides: Pick a design. This needs a grilling round.
- **[d]** Agent: Check the notes.
- **[e]** Agent, After approval: Publish the notes.`;
const turn: Turn = { coordinator: true, sentBack: false, dialog: "none" };

test("both forms keep Decide, Do, Agent and the condition, but skip grilling", () => {
  for (const text of [compact, detailed]) {
    const rows = dialogRows(text, turn);
    assert.deepEqual(rows.map(row => [row.label.toLowerCase(), row.actor, row.condition]), [
      ["a", "Owner decides", undefined], ["b", "Owner", undefined],
      ["d", "Agent", undefined], ["e", "Agent", "After approval"],
    ]);
  }
});

test("no reminder for missing or ambiguous reports, task sessions, repeats or dismissed dialogs", () => {
  assert.deepEqual(dialogRows("No report.", turn), []);
  assert.deepEqual(dialogRows(compact + "\n" + detailed, turn), []);
  for (const guard of [{ coordinator: false }, { sentBack: true }, { dialog: "asked" }, { dialog: "closed" }] as const) {
    assert.deepEqual(dialogRows(detailed, { ...turn, ...guard }), []);
  }
});

test("Pi requests one continuation with the report labels before final settlement", async t => {
  // Replacing process.env leaves the child process with the original PATH on macOS.
  const env = { ...coordinator(t), TENANTEXT_END_TURN_DIALOG: "on" };
  for (const [key, value] of Object.entries(env)) {
    const previous = process.env[key];
    t.after(() => {
      if (previous === undefined) delete process.env[key];
      else process.env[key] = previous;
    });
    process.env[key] = value;
  }
  const handlers = new Map<string, (event: object, ctx: object) => any>();
  extension({
    on: (name: string, handler: () => void) => handlers.set(name, handler),
    getActiveTools: () => ["ask_user_question"],
  } as unknown as ExtensionAPI);
  const message = { role: "assistant", stopReason: "stop", content: [{ type: "text", text: detailed }] };
  const ctx = { mode: "tui", hasUI: true, hasPendingMessages: () => false, sessionManager: { getBranch: () => [{ type: "message", message }] } };
  const stop = () => handlers.get("agent_before_settle")!({ outcome: "completed", entries: [] }, ctx);
  const first = await stop();
  assert.equal(first.continue, true);
  const messages = first.entries.map((entry: object) => ({ ...entry, role: "custom" }));
  const request = handlers.get("context_with_system")!({ messages }, ctx);
  const text = request.messages.map((m: { content: string }) => m.content).join("\n");
  for (const label of ["[A]", "[B]", "[D]", "[E]"]) assert.ok(text.includes(label));
  assert.ok(!text.includes("[C]"));
  assert.equal(await stop(), undefined);
  handlers.get("agent_settled")!({}, ctx);
  handlers.get("tool_execution_end")!({ toolName: "ask_user_question", isError: true }, ctx);
  assert.equal(await stop(), undefined);
});
