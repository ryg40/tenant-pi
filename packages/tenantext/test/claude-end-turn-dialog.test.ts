import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { appendFileSync, copyFileSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import test, { type TestContext } from "node:test";
import { broken, coordinator, decide, detailed, ordinary, waitingDo } from "./end-turn-dialog-fixture.ts";

const source = join(import.meta.dirname, "../claude-code");
const command = JSON.parse(readFileSync(join(source, "hooks/hooks.json"), "utf8")).hooks.Stop[0].hooks[0].command;

const dismissal = [
  { type: "assistant", message: { role: "assistant", content: [{ type: "tool_use", name: "AskUserQuestion" }] } },
  { type: "user", message: { role: "user", content: [{ type: "tool_result", is_error: true }] } },
];

/** `earlier` holds raw transcript lines before the prompt of the turn. */
function fixture(t: TestContext, cached = false, earlier: string[] = []) {
  const env = { ...coordinator(t), NODE_OPTIONS: process.env.NODE_OPTIONS };
  const root = cached ? env.HOME : source;
  if (cached) {
    mkdirSync(join(root, "scripts"));
    for (const file of ["end-turn-dialog.mjs", "owner-popup-hook.mjs"]) {
      copyFileSync(join(source, "scripts", file), join(root, "scripts", file));
    }
    execFileSync("python3", [join(source, "build-skills.py"), join(root, "skills")], { env });
  }
  const transcript = join(env.HOME, "session.jsonl");
  const append = (...entries: object[]) => appendFileSync(transcript, entries.map(e => JSON.stringify(e) + "\n").join(""));
  const reply = { type: "assistant", message: { role: "assistant", content: [{ type: "text", text: detailed }] } };
  appendFileSync(transcript, earlier.map(line => line + "\n").join(""));
  append({ type: "user", message: { role: "user", content: "Report." } });
  const stop = (fields = {}, overrides = {}) => execFileSync("sh", ["-c", command], {
    env: { ...env, CLAUDE_PLUGIN_ROOT: root, CLAUDE_CONFIG_DIR: env.HOME, ...overrides },
    encoding: "utf8", timeout: 5000, input: JSON.stringify({
      hook_event_name: "Stop", transcript_path: transcript, stop_hook_active: false, last_assistant_message: detailed, ...fields,
    }),
  });
  return { env, append, reply, stop, transcript };
}

test("the cached Stop hook blocks once with the report labels and respects an earlier question", t => {
  const { append, reply, stop } = fixture(t, true);
  append(reply);
  const first = JSON.parse(stop());
  assert.equal(first.decision, "block");
  for (const label of ["[A]", "[B]", "[D]", "[E]"]) assert.ok(first.reason.includes(label));
  assert.ok(!first.reason.includes("[C]"));
  assert.equal(stop({ stop_hook_active: true }), "");
  append(...dismissal, reply);
  assert.equal(stop(), "");
});

test("task roles, named agents and disabled reminders override the first tab", t => {
  const { env, append, reply, stop } = fixture(t);
  append(reply);
  writeFileSync(join(env.HOME, "hc"), `#!/bin/sh\necho "$PANE"\n`);
  const firstTab = { PANE: JSON.stringify({ labels: { where: "project / 1" } }) };
  assert.equal(JSON.parse(stop({}, firstTab)).decision, "block");
  for (const [name, role, fields, state, setting] of [
    ...["worker", "reviewer", "researcher", "scout", "unknown"].map(role => [role, role, {}, "on", "on"] as const),
    ["named task", undefined, { agent_type: "security-reviewer" }, "on", "on"],
    ["dummies off", undefined, {}, "off", "on"],
    ["switch off", undefined, {}, "on", " Off "],
  ] as const) {
    writeFileSync(join(env.HOME, "dummies-skill/state.json"), JSON.stringify({ claude: state }));
    const PANE = JSON.stringify({ labels: { where: "project / 1", "skill.role": role } });
    assert.equal(stop(fields, { PANE, TENANTEXT_END_TURN_DIALOG: setting }), "", name);
  }
});

test("a transcript that still lacks the final reply cannot rule out a dismissal", t => {
  const { stop } = fixture(t);
  assert.equal(stop(), "");
});

test("an identical earlier report does not hide a dismissal that reaches the transcript during the wait", t => {
  const { env, append, reply, stop, transcript } = fixture(t);
  append(reply);
  const late = [...dismissal, reply].map(row => JSON.stringify(row)).join("\n");
  // The rows arrive inside the wait itself, so no clock decides the order: the hook waits only after its first look
  // found no dismissal, and it looks again only after the rows are there.
  const preload = join(env.HOME, "late-rows.cjs");
  writeFileSync(preload, `const timers = require("node:timers/promises");
timers.setTimeout = async () => require("node:fs").appendFileSync(${JSON.stringify(transcript)}, ${JSON.stringify(late + "\n")});
require("node:module").syncBuiltinESMExports();
`);
  assert.equal(stop({}, { NODE_OPTIONS: `${env.NODE_OPTIONS ?? ""} --require "${preload}"` }), "");
  assert.ok(readFileSync(transcript, "utf8").includes(late));
});

/** The output of a Stop with this final report. */
function stopWith(t: TestContext, text: string, earlier: string[] = []) {
  const { append, stop } = fixture(t, false, earlier);
  append({ type: "assistant", message: { role: "assistant", content: [{ type: "text", text }] } });
  return stop({ last_assistant_message: text });
}
const blocks = (output: string) => output !== "" && JSON.parse(output).decision === "block";

test("Claude Code: a free Decide row blocks the stop, a row that waits for its condition does not", t => {
  assert.equal(blocks(stopWith(t, decide(""))), true);
  assert.equal(blocks(stopWith(t, decide("*After the review:* "))), false);
});

test("Claude Code: a Do row without the reason why only the owner can do it comes back one time only", t => {
  const text = waitingDo("Your answer starts the checks.");
  const { append, stop } = fixture(t);
  const reply = { type: "assistant", message: { role: "assistant", content: [{ type: "text", text }] } };
  append(reply);
  const output = stop({ last_assistant_message: text });
  assert.equal(blocks(output), true);
  append({ type: "user", message: { role: "user", content: `Stop hook feedback:\n${JSON.parse(output).reason}` } }, reply);
  assert.equal(stop({ last_assistant_message: text }), "");
  assert.equal(blocks(stopWith(t, waitingDo("Only you: the runner is a computer in your room."))), false);
});

test("Claude Code: a Do row that an agent can do blocks the stop, an owner command does not", t => {
  assert.equal(blocks(stopWith(t, waitingDo("Only you: the harness refused it.", "Type `/effort medium` in `demo/coordinator`."))), true);
  assert.equal(blocks(stopWith(t, waitingDo("Only you: an order needs your typed yes.", "Run `commandr order end demo` in a terminal."))), false);
});

test("Claude Code: a malformed report comes back one time only, also after a dialog", t => {
  const { append, stop } = fixture(t);
  const text = (value: string) => ({ type: "assistant", message: { role: "assistant", content: [{ type: "text", text: value }] } });
  append(...dismissal, text(broken));
  const output = stop({ last_assistant_message: broken });
  assert.equal(blocks(output), true);
  append({ type: "user", message: { role: "user", content: `Stop hook feedback:\n${JSON.parse(output).reason}` } }, text(broken));
  assert.equal(stop({ last_assistant_message: broken }), "");
  const noRows = "Work waits.\n\n---\n\n## Owner\n\n- Publish the notes now.";
  assert.equal(blocks(stopWith(t, noRows)), true);
  assert.equal(blocks(stopWith(t, "**REPORT 2** Ready\n\n- [1] Done: ok\n\n**Next:** None. Done.")), true);
  for (const state of ["✓ Done", "✗ Failed", "» Running", "! Blocked", "? Not verified"]) {
    assert.equal(blocks(stopWith(t, `The notes are ready.\n\n## ${state}\n\n- The notes.`)), true, state);
  }
  assert.equal(blocks(stopWith(t, ordinary)), false);
});

test("an open Claude Code goal allows the stop, and a damaged goal entry does not", t => {
  const goal = JSON.stringify({ type: "attachment", attachment: { type: "goal_status", met: false, sentinel: true, condition: "Ship the notes." } });
  assert.equal(blocks(stopWith(t, detailed, [goal])), false);
  assert.equal(blocks(stopWith(t, detailed, [goal.slice(0, -2)])), true);
});

test("a met and a cleared Claude Code goal end the quiet, in the forms of Claude Code 2.1.354", t => {
  const status = (fields: object) => JSON.stringify({ type: "attachment", attachment: { type: "goal_status", condition: "Ship the notes.", ...fields } });
  const set = status({ met: false, sentinel: true }), cleared = status({ met: true, sentinel: true });
  assert.equal(blocks(stopWith(t, detailed, [set, status({ met: true, reason: "The notes are out." })])), true);
  assert.equal(blocks(stopWith(t, detailed, [set, cleared])), true);
  assert.equal(blocks(stopWith(t, detailed, [set, cleared, set])), false);
});

function railFixture(t: TestContext, cached = false) {
  const { env, append, reply, stop } = fixture(t, cached);
  append(reply);
  const dir = join(env.HOME, "packages/tenantext/owner-popup");
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  writeFileSync(join(dir, "producer.ts"), "", { mode: 0o600 }); // Leave the producer's input in the event directory.
  const settings = join(env.HOME, "settings.json");
  writeFileSync(settings, JSON.stringify({ enabled: true, kitRoot: env.HOME }), { mode: 0o600 });
  const rail = { OWNER_POPUP_SETTINGS: settings, OWNER_POPUP_STATE_DIR: env.HOME };
  const events = join(env.HOME, "events");
  const reports = () => readdirSync(events).map(file => JSON.parse(readFileSync(join(events, file), "utf8")).reportText);
  return { env, stop: (fields = {}) => stop(fields, rail), reports };
}

test("the rail receives only the report after the blocked stop", t => {
  const { stop, reports } = railFixture(t);
  assert.equal(JSON.parse(stop()).decision, "block");
  const updated = "The owner chose to wait.\n\n---\n\n## Next\n\nNone. No work is left.";
  assert.equal(stop({ stop_hook_active: true, last_assistant_message: updated }), "");
  const received = reports();
  assert.ok(received.includes(updated));
  assert.ok(!received.includes(detailed));
});

test("a dialog load failure allows the stop and delivers the report", t => {
  const { env, stop, reports } = railFixture(t, true);
  writeFileSync(join(env.HOME, "scripts/end-turn-dialog.mjs"), 'throw Error("load");');
  assert.equal(stop(), "");
  assert.ok(reports().includes(detailed));
});

test("a lookup that ignores SIGTERM cannot hold the rail past the deadline", t => {
  const { env, stop, reports } = railFixture(t);
  writeFileSync(join(env.HOME, "hc"), "#!/bin/sh\ntrap '' TERM\nexec sleep 30\n");
  assert.equal(stop(), "");
  assert.ok(reports().includes(detailed));
});

test("no dialog reminder while the handoff at the context limit is ordered or runs; a refused handoff brings it back", t => {
  const { env, append, reply, stop } = fixture(t);
  const at = (tokens: number) => append({ ...reply, message: { ...reply.message, usage: { input_tokens: tokens } } });
  const reminded = (overrides = {}) => blocks(stop({ session_id: "s1" }, { HERDR_SKILL_STATE_DIR: join(env.HOME, "herdr"), ...overrides }));
  mkdirSync(join(env.HOME, "herdr-skill"));
  writeFileSync(join(env.HOME, "herdr-skill/handoff.json"), JSON.stringify({ coordinator_tokens: 300_000 }));
  at(299_999);
  assert.equal(reminded(), true);
  at(300_000);
  assert.equal(reminded(), false); // the order comes at this turn end
  mkdirSync(join(env.HOME, "herdr/handoff-limit"), { recursive: true });
  writeFileSync(join(env.HOME, "herdr/handoff-limit/s1.json"), JSON.stringify({ tokens: 300_000 }));
  assert.equal(reminded(), false); // the other hook wrote the count first
  at(301_000);
  assert.equal(reminded(), true); // the order came earlier, and no handoff started
  mkdirSync(join(env.HOME, "herdr/handoff-attempts"));
  const attempt = (fields: object) => writeFileSync(join(env.HOME, "herdr/handoff-attempts/a1"), JSON.stringify({ old: { pane: "fixture" }, ...fields }));
  attempt({ phase: "candidate" });
  assert.equal(reminded(), false);
  attempt({ phase: "done", outcome: "failed" });
  assert.equal(reminded(), true);
});
