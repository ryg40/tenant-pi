import assert from "node:assert/strict";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import test, { type TestContext } from "node:test";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import extension from "../extensions/end-turn-dialog/index.ts";
import { dialogRows, malformed, reminder, type Turn } from "../extensions/next-prompt/dialog.ts";
import { broken, coordinator, decide, detailed, ordinary, waitingDo } from "./end-turn-dialog-fixture.ts";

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
  const withContext = deferred + "\n    - The runner checks the editor.\n    - Only you: the runner is a computer in your room.";
  assert.match(reminder(dialogRows(deferred, turn), "ask_user_question"), /rewrite/i);
  const ready = withContext.replace("*After review:* ", "");
  const prompt = reminder(dialogRows(ready, turn), "ask_user_question");
  assert.match(prompt, /^\[A\] Do: Start the runner\.$/m);
  assert.doesNotMatch(prompt, /checks the editor|in your room/);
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
  return (await piStops(t, text, 1))[0];
}

/** The same for `count` turn ends of one run, with no settlement between them. */
async function piStops(t: TestContext, text: string, count: number, asked = false, handoff = false): Promise<boolean[]> {
  const env = { ...coordinator(t), TENANTEXT_END_TURN_DIALOG: "on", HERDR_SKILL_STATE_DIR: "" };
  if (handoff) { // The context is above the limit, and an attempt of this terminal runs.
    env.HERDR_SKILL_STATE_DIR = join(env.HOME, "herdr");
    mkdirSync(join(env.HOME, "herdr-skill"));
    writeFileSync(join(env.HOME, "herdr-skill/handoff.json"), JSON.stringify({ coordinator_tokens: 300_000 }));
    for (const folder of ["handoff-limit", "handoff-attempts"]) mkdirSync(join(env.HOME, "herdr", folder), { recursive: true });
    writeFileSync(join(env.HOME, "herdr/handoff-limit/s1.json"), JSON.stringify({ tokens: 300_000 }));
    writeFileSync(join(env.HOME, "herdr/handoff-attempts/a1"), JSON.stringify({ old: { pane: "fixture" }, phase: "candidate" }));
  }
  for (const [key, value] of Object.entries({ ...env, XDG_STATE_HOME: env.HOME })) {
    const previous = process.env[key];
    t.after(() => { if (previous === undefined) delete process.env[key]; else process.env[key] = previous; });
    process.env[key] = value;
  }
  const handlers = new Map<string, (event: object, ctx: object) => any>();
  extension({ on: (name: string, handler: () => void) => handlers.set(name, handler), getActiveTools: () => ["ask_user_question"] } as unknown as ExtensionAPI);
  const message = { role: "assistant", stopReason: "stop", content: [{ type: "text", text }] };
  const ctx = {
    mode: "tui", hasUI: true, hasPendingMessages: () => false, getContextUsage: () => ({ tokens: 301_000 }),
    sessionManager: { getSessionId: () => "s1", getBranch: () => [{ type: "message", message }] },
  };
  if (asked) handlers.get("tool_execution_end")!({ toolName: "ask_user_question" }, ctx);
  const reminded: boolean[] = [];
  for (let i = 0; i < count; i++) {
    reminded.push((await handlers.get("agent_before_settle")!({ outcome: "completed", entries: [] }, ctx))?.continue === true);
  }
  return reminded;
}

test("Pi: a free Decide row and a Before row get a reminder, a row that waits for its condition gets none", async t => {
  assert.equal(await piReminds(t, decide("")), true);
  assert.equal(await piReminds(t, decide("*Before the merge:* ")), true);
  assert.equal(await piReminds(t, decide("*After the review:* ")), false);
});

test("Pi: a Do row without the reason why only the owner can do it comes back one time only", async t => {
  assert.deepEqual(await piStops(t, waitingDo("Your answer starts the checks."), 2), [true, false]);
  assert.deepEqual(await piStops(t, waitingDo("Only you: the runner is a computer in your room."), 1), [false]);
});

test("a Do row that an agent can do comes back, a sign-in and an owner command stay", async t => {
  const refused = "Only you: the permission check refused this step.";
  for (const step of ["Push the 13 commits: type `! git push origin main` in this chat.",
    "Tell `demo/coordinator` that the run is on hold.", "Type `/effort medium` in `demo/coordinator`.",
    "Tell `demo/coordinator` that the scan is on hold.", "Run `git push origin usb-fix`."]) {
    assert.deepEqual(await piStops(t, waitingDo(refused, step), 2), [true, false], step);
    const prompt = reminder(dialogRows(waitingDo(refused, step), turn), "ask_user_question");
    assert.ok(prompt.split("\n").some(line => /condition/.test(line) && /\byet\b/.test(line)), step); // The row waits for its review.
    assert.ok(prompt.includes("[A]") && prompt.includes("Decide: Allow me to"), step);
    assert.ok(!prompt.split("\n").includes(`[A] Do: ${step}`), step); // No "I did it" question for this row.
  }
  for (const [step, reason] of [["Run `example auth login`.", "Only you: the sign-in needs your account."],
    ["Run `commandr order add --all 'Hold the run'` in a terminal.", "Only you: an order needs your typed yes."],
    ["Run `lsblk` and insert the USB stick into the computer.", "Only you: you have the stick."],
    ["Run `demo`. Scan the QR image.", "Only you: your camera can read the image."]]) {
    assert.deepEqual(await piStops(t, waitingDo(reason, step), 1), [false], step);
  }
});

test("a ready sign-in row without its reason keeps its Do and is put into a pane", () => {
  const step = "Run `example auth login`.";
  const ready = waitingDo("Your answer starts the sign-in.", step).replace("*After the review:* ", "");
  const prompt = reminder(dialogRows(ready, turn), "ask_user_question");
  assert.ok(prompt.split("\n").includes(`[A] Do: ${step}`));
  assert.match(prompt, /keep\s+.Do.[\s\S]*sign-in[\s\S]*\bpane\b[\s\S]*do\s+not\s+start\s+it/i);
});

test("a malformed report has a cause, a readable report and a text with no report have none", () => {
  const rows = detailed.replaceAll("- **[", "- [").replaceAll("]**", "]");
  for (const text of [broken, rows, `${detailed}\n\n## Notes\n\nMore.`, compact.replace("**Next:**", "Next:"),
    "The notes are ready.\n\n## ✓ Done\n\n- Wrote the notes.", "Done.\n\n---\n\n## Next\n\nNone. Done.\n\n## Notes\n\nMore."]) assert.ok(malformed(text), text);
  for (const text of [compact, detailed, "No report.", "## Owner\n\nThe owner module is new.", ordinary]) assert.equal(malformed(text), undefined, text);
});

test("Pi: a malformed report comes back one time only, also after a dialog", async t => {
  assert.deepEqual(await piStops(t, broken, 2), [true, false]);
  assert.deepEqual(await piStops(t, broken, 2, true), [true, false]);
});

test("Pi: nothing comes back while the handoff at the context limit runs", async t => {
  for (const text of [broken, decide("")]) assert.deepEqual(await piStops(t, text, 1, false, true), [false]);
});
