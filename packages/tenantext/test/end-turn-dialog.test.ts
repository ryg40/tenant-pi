import assert from "node:assert/strict";
import test, { type TestContext } from "node:test";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import extension from "../extensions/end-turn-dialog/index.ts";
import { dialogRows, reminder, type Turn } from "../extensions/next-prompt/dialog.ts";
import { coordinator, decide, detailed } from "./end-turn-dialog-fixture.ts";

const compact = `**REPORT 1** The notes are ready
- **[1]** Done: Wrote the notes.
**Next:**
- **[a]** Owner decides: Publish now or wait.
- **[b]** Owner: Open the account.
- **[c]** Owner decides: Pick a design. This needs a grilling round.
- **[d]** Agent: Check the notes.
- **[e]** Agent, After approval: Publish the notes.`;
const turn: Turn = { coordinator: true, sentBack: false, dialog: "none" };

test("both forms separate conditions from question lines and skip grilling", () => {
  for (const text of [compact, detailed]) {
    const prompt = reminder(dialogRows(text, turn), "ask_user_question");
    assert.match(prompt, /^\[a\] Decide: Publish now or wait\.$/im);
    assert.match(prompt, /^\[b\] Do: Open the account\.$/im);
    assert.doesNotMatch(prompt, /\[c\]|grilling/i);
    assert.match(prompt, /^\[d\] Check the notes\.$/im);
    assert.ok(prompt.split("\n").some(line => !line.startsWith("[") && /\[e\]/i.test(line) && line.includes("After approval")));
    assert.match(prompt, /^\[e\] Publish the notes\.$/im);
  }
});

test("a missing Owner explanation gets one rewrite request, even for a deferred row", () => {
  const deferred = "Work waits.\n\n---\n\n## Owner\n\n- **[A]** *After review:* Do: Start the runner.";
  const withContext = deferred + "\n    - The runner checks the editor.\n    - Your answer starts the checks.";
  assert.match(reminder(dialogRows(deferred, turn), "ask_user_question"), /rewrite/i);
  const ready = withContext.replace("*After review:* ", "");
  const prompt = reminder(dialogRows(ready, turn), "ask_user_question");
  assert.match(prompt, /^\[A\] Do: Start the runner\.$/m);
  assert.doesNotMatch(prompt, /checks the editor|starts the checks/);
  assert.doesNotMatch(prompt, /rewrite/i);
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

/** One Pi turn end of a coordinator with this final report: true when the extension asks for a continuation. */
async function piReminds(t: TestContext, text: string): Promise<boolean> {
  const env = { ...coordinator(t), TENANTEXT_END_TURN_DIALOG: "on" };
  for (const [key, value] of Object.entries({ ...env, XDG_STATE_HOME: env.HOME })) {
    const previous = process.env[key];
    t.after(() => { if (previous === undefined) delete process.env[key]; else process.env[key] = previous; });
    process.env[key] = value;
  }
  const handlers = new Map<string, (event: object, ctx: object) => any>();
  extension({ on: (name: string, handler: () => void) => handlers.set(name, handler), getActiveTools: () => ["ask_user_question"] } as unknown as ExtensionAPI);
  const message = { role: "assistant", stopReason: "stop", content: [{ type: "text", text }] };
  const ctx = {
    mode: "tui", hasUI: true, hasPendingMessages: () => false,
    sessionManager: { getSessionId: () => "s1", getBranch: () => [{ type: "message", message }] },
  };
  return (await handlers.get("agent_before_settle")!({ outcome: "completed", entries: [] }, ctx))?.continue === true;
}

test("Pi: a free Decide row and a Before row get a reminder, a row that waits for its condition gets none", async t => {
  assert.equal(await piReminds(t, decide("")), true);
  assert.equal(await piReminds(t, decide("*Before the merge:* ")), true);
  assert.equal(await piReminds(t, decide("*After the review:* ")), false);
});
