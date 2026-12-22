import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { type TestContext } from "node:test";
import { GUARD, LIMIT, type Goal } from "../extensions/goal/rules.ts";

const ROOT = join(import.meta.dirname, "..");
const CLAUDE_HOOK = join(ROOT, "claude-code", "scripts", "goal-carry.mjs");
const AGY_HOOK = join(ROOT, "..", "agy", "hooks", "goal-carry.mjs");
// The agy hook is in the full edition only: a clone without the agy package (the core edition) skips its cases.
const AGY = existsSync(AGY_HOOK);

/** A scratch state folder with the record of space sp1, a fake `hc` that prints `<hc dir>/<id>.json`, and a transcript. */
function scratch(t: TestContext) {
  const root = mkdtempSync(join(tmpdir(), "goal-carry-test-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  for (const dir of ["bin", "hc", "herdr", "state/commandr/goals"]) mkdirSync(join(root, dir), { recursive: true });
  writeFileSync(join(root, "bin/hc"), ["#!/bin/sh", `f="${join(root, "hc")}/$2"`,
    `if [ -f "$f.json" ]; then cat "$f.json"; else echo '{"error":{"kind":"not_found"}}' >&2; exit 3; fi`, ""].join("\n"), { mode: 0o700 });
  const pane = (id: string, labels: Record<string, string>, state = "live") =>
    writeFileSync(join(root, "hc", `${id}.json`), JSON.stringify({ state, labels: { "herdr.space": "sp1", ...labels } }));
  const file = join(root, "state/commandr/goals/space-sp1.json");
  const record = (fields: Partial<Goal> = {}) => writeFileSync(file, JSON.stringify({
    v: 1, mode: "goal", text: "ship the release", state: "active", set_at: "2026-12-20T08:00:00.000Z",
    updated_at: "2026-12-21T09:00:00.000Z", holds: 0, holder: { session: "s0", terminal: "tN" }, space: "sp1", ...fields,
  }));
  const goal = (): Goal => JSON.parse(readFileSync(file, "utf8"));
  const transcript = join(root, "transcript.jsonl");
  const rows = (list: object[]) => writeFileSync(transcript, list.map(row => `${JSON.stringify(row)}\n`).join(""));
  rows([]);
  /** One run of a hook script as the harness runs it: the input on stdin, its JSON output. */
  const run = (hook: string, mode: string[], input: object, terminal = "tN") => JSON.parse(execFileSync("node", [hook, ...mode], {
    input: JSON.stringify(input),
    env: { PATH: `${join(root, "bin")}:${process.env.PATH}`, HOME: root, XDG_STATE_HOME: join(root, "state"),
      HERDR_SKILL_STATE_DIR: join(root, "herdr"), HC_TERMINAL_ID: terminal },
  }).toString());
  const claude = (input: object = {}, terminal?: string) =>
    run(CLAUDE_HOOK, ["stop"], { session_id: "s1", transcript_path: transcript, prompt_id: "p1", last_assistant_message: "Step one.", background_tasks: [], ...input }, terminal);
  const prompt = (line: string) => run(CLAUDE_HOOK, ["prompt"], { session_id: "s1", prompt: line });
  const agy = (input: object = {}, terminal?: string) =>
    run(AGY_HOOK, [], { conversationId: "c1", transcriptPath: transcript, finalModelOutput: "Step one.", fullyIdle: true, executionNum: 0, ...input }, terminal);
  pane("tN", { "skill.role": "coordinator" });
  return { pane, record, goal, rows, claude, prompt, agy };
}

/** A Stop hook block of the kit in a Claude Code transcript, as Claude Code writes it. */
const feedback = (text: string, promptId = "p1") =>
  ({ type: "user", isMeta: true, rowSource: "hook", promptId, message: { role: "user", content: `Stop hook feedback:\nhold\n<goal>\n${text}\n</goal>\n` } });
const toolCall = { type: "assistant", message: { content: [{ type: "tool_use", id: "t", name: "Bash", input: {} }] } };

test("no hold in a task pane, in the acceptance turn, without a goal or for another live holder; the holder gets it", t => {
  const s = scratch(t);
  s.pane("tW", { "skill.role": "worker" });
  s.pane("tA", { "skill.role": "coordinator", "skill.handoff": "attempt" });
  s.pane("tO", { "skill.role": "coordinator" });
  assert.deepEqual(s.claude(), {}); // no record
  s.record({ holder: { session: "s0", terminal: "tGone" } }); // a gone holder: only the pane decides
  assert.deepEqual(s.claude({}, "tW"), {});
  assert.deepEqual(s.claude({}, "tA"), {});
  if (AGY) {
    assert.deepEqual(s.agy({}, "tW"), { decision: "stop" });
    assert.deepEqual(s.agy({}, "tA"), { decision: "stop" });
  }
  assert.equal(s.goal().holds, 0);
  s.record({ holder: { session: "s0", terminal: "tO" } });
  assert.deepEqual(s.claude(), {});
  s.record({ state: "paused" });
  assert.deepEqual(s.claude(), {});
  s.record();
  const hold = s.claude();
  assert.equal(hold.decision, "block");
  assert.ok(hold.reason.includes("ship the release"));
  assert.equal(s.goal().holds, 1);
  assert.equal(s.goal().set_at, "2026-12-20T08:00:00.000Z");
  assert.equal(s.claude({ prompt_id: undefined }).decision, undefined); // no key for the hold counts: no hold
  if (AGY) assert.equal(s.agy().decision, "continue");
  // A gone holder: the coordinator takes the goal, as Pi does.
  s.pane("tO", { "skill.role": "retired" });
  s.record({ holder: { session: "s0", terminal: "tO" } });
  assert.equal(s.claude().decision, "block");
  assert.equal(s.goal().holder.terminal, "tN");
});

test("the limits end the holds: a pause after the guard, a turn end after the limit or an interrupt, no hold while a command runs", t => {
  const s = scratch(t);
  s.record();
  s.rows(Array.from({ length: GUARD }, () => feedback("ship the release")));
  assert.equal(s.claude().decision, undefined);
  assert.equal(s.goal().state, "paused");
  s.record();
  s.rows([...Array.from({ length: GUARD }, () => feedback("ship the release")), toolCall]);
  assert.equal(s.claude().decision, "block");
  s.record();
  s.rows(Array.from({ length: LIMIT }, () => [feedback("ship the release"), toolCall]).flat());
  assert.equal(s.claude().decision, undefined);
  assert.equal(s.goal().state, "active");
  s.rows([feedback("ship the release", "p0")]); // a hold of an earlier run: a new run starts with new counts
  assert.equal(s.claude({ background_tasks: [{ status: "running" }] }).decision, undefined);
  assert.equal(s.claude().decision, "block");
  s.record();
  assert.equal(s.claude({ last_assistant_message: "GOAL-MET: the release is out, tag v1." }).decision, undefined);
  assert.equal(s.goal().state, "met");
  if (!AGY) return;
  s.record();
  const hold = { type: "SYSTEM_MESSAGE", content: "Stop hook blocked termination: <goal>\nship the release\n</goal>" };
  s.rows([{ type: "USER_INPUT", content: "<USER_REQUEST>\ngo on\n</USER_REQUEST>" }, ...Array.from({ length: GUARD }, () => hold)]);
  assert.deepEqual(s.agy(), { decision: "stop" });
  assert.equal(s.goal().state, "paused");
  s.record();
  s.rows([{ type: "USER_INPUT", content: "<USER_REQUEST>\ngo on\n</USER_REQUEST>" }]);
  assert.deepEqual(s.agy({ executionNum: LIMIT }), { decision: "stop" });
  s.rows([{ type: "USER_INPUT", content: "<USER_REQUEST>\ngo on\n</USER_REQUEST>" }, hold]);
  assert.deepEqual(s.agy({ fullyIdle: false, executionNum: 1 }), { decision: "stop" });
  assert.deepEqual(s.agy({ executionNum: 1, terminationReason: "EXECUTOR_TERMINATION_REASON_USER_CANCELED" }), { decision: "stop" });
  assert.equal(s.agy({ executionNum: 1 }).decision, "continue");
  // agy cuts a long hold in the transcript. The hold still counts, so the marker ends the goal.
  s.record({ text: "long ".repeat(1000).trim() });
  s.rows([]);
  const reason = `Stop hook blocked termination: ${s.agy().reason}`;
  s.rows([{ type: "SYSTEM_MESSAGE", truncated_fields: ["content"],
    content: `${reason.slice(0, 2048)}\n<truncated ${reason.length - 4096} bytes>\n${reason.slice(-2048)}` }]);
  assert.deepEqual(s.agy({ finalModelOutput: "GOAL-MET: done, see the log." }), { decision: "stop" });
  assert.equal(s.goal().state, "met");
});

test("an own /goal of the session replaces the carried goal, and only a typed line changes it", t => {
  const s = scratch(t);
  s.record();
  s.rows([{ type: "attachment", timestamp: "2026-12-21T08:00:00.000Z", attachment: { type: "goal_status", met: false, condition: "older" } }]);
  assert.equal(s.claude().decision, "block"); // a /goal before the carry is not this one
  s.record();
  s.rows([{ type: "attachment", timestamp: "2026-12-21T10:00:00.000Z", attachment: { type: "goal_status", met: false, condition: "new" } }]);
  assert.equal(s.claude().decision, undefined);
  assert.equal(s.goal().state, "cleared");
  s.record({ state: "paused" });
  s.claude(); // the same own goal also ends a paused one
  assert.equal(s.goal().state, "cleared");
  s.record();
  // A message that quotes the command row of a /goal clear changes nothing; the row of the command itself does.
  const clear = { type: "user", timestamp: "2026-12-21T10:00:00.000Z", message: { role: "user", content:
    "<command-name>/goal</command-name>\n<command-message>goal</command-message>\n<command-args>clear</command-args>" } };
  s.rows([{ ...clear, origin: { kind: "human" } }]);
  assert.equal(s.claude().decision, "block");
  s.record(); // the hold above is a later write of the record
  s.rows([clear]);
  assert.equal(s.claude().decision, undefined);
  assert.equal(s.goal().state, "cleared");
  s.record();
  s.rows([]);
  assert.match(s.prompt("/goal clear").systemMessage, /goal/);
  assert.equal(s.goal().state, "cleared");
  // The kit command: pause and clear stop the prompt; resume goes on to a turn whose end holds the goal.
  s.record();
  assert.equal(s.prompt("/carried-goal pause").decision, "block");
  assert.equal(s.goal().state, "paused");
  assert.deepEqual(s.prompt("/tenantext:carried-goal resume"), {});
  assert.equal(s.goal().state, "active");
  if (!AGY) return;
  s.record();
  s.rows([{ type: "USER_INPUT", created_at: "2026-12-21T10:00:00Z", content: "<USER_REQUEST>\n/goal new\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n/goal is a [Slash Command]:\n</ADDITIONAL_METADATA>" }]);
  assert.deepEqual(s.agy(), { decision: "stop" });
  assert.equal(s.goal().state, "cleared");
  // agy: a typed slash command line counts; the same words with no slash command mark do not.
  s.record();
  const typed = (line: string, at: string) => ({ type: "USER_INPUT", created_at: at,
    content: `<USER_REQUEST>\n${line}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n/carried-goal is a [Slash Command]:\n</ADDITIONAL_METADATA>` });
  s.rows([typed("/carried-goal pause", "2030-01-01T00:00:00Z")]);
  assert.deepEqual(s.agy(), { decision: "stop" });
  assert.equal(s.goal().state, "paused");
  s.rows([{ type: "USER_INPUT", created_at: "2030-01-01T00:01:00Z", content: "<USER_REQUEST>\n/carried-goal resume\n</USER_REQUEST>" }]);
  assert.deepEqual(s.agy(), { decision: "stop" });
  assert.equal(s.goal().state, "paused");
  s.rows([typed("/carried-goal resume", "2030-01-01T00:02:00Z")]);
  assert.equal(s.agy().decision, "continue");
  assert.equal(s.goal().state, "active");
});
