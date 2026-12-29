import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { type TestContext } from "node:test";
import { handoffRow } from "../shared/handoff-row.ts";
import { GUARD, LIMIT, type Goal } from "../extensions/goal/rules.ts";

const ROOT = join(import.meta.dirname, "..");
const CLAUDE_HOOK = join(ROOT, "claude-code", "scripts", "goal-carry.mjs");
const AGY_HOOK = join(ROOT, "..", "agy", "hooks", "goal-carry.mjs");
// The agy hook is in the full edition only: a clone without the agy package (the core edition) skips its cases.
const AGY = existsSync(AGY_HOOK);
const CLAUDE_ROW = join(ROOT, "claude-code", "scripts", "handoff-row.mjs");
const AGY_LINE = join(ROOT, "..", "agy", "scripts", "statusline-ops-footer.mjs");

const BELOW = `require("child_process").spawnSync(process.execPath, [process.argv[1]], { stdio: "inherit" })`;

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
      HERDR_SKILL_STATE_DIR: join(root, "herdr"), HC_TERMINAL_ID: terminal }, timeout: 20_000,
  }).toString());
  const claude = (input: object = {}, terminal?: string) =>
    run(CLAUDE_HOOK, ["stop"], { session_id: "s1", transcript_path: transcript, prompt_id: "p1", last_assistant_message: "Step one.", background_tasks: [], ...input }, terminal);
  const prompt = (line: string) => run(CLAUDE_HOOK, ["prompt"], { session_id: "s1", prompt: line });
  /** `print`: the hook runs below a process with the argument -p, as in an `agy -p` run. */
  const agy = (input: object = {}, terminal?: string, print = false) =>
    run(...(print ? ["-e", [BELOW, "--", AGY_HOOK, "-p"]] : [AGY_HOOK, []]) as [string, string[]], { conversationId: "c1", transcriptPath: transcript, finalModelOutput: "Step one.", fullyIdle: true, executionNum: 0, ...input }, terminal);
  pane("tN", { "skill.role": "coordinator" });
  /** The local file with the context limit, and an attempt record of handoff.py for the terminal tN. */
  const limit = (text: string) => { mkdirSync(join(root, ".config/herdr-skill"), { recursive: true }); writeFileSync(join(root, ".config/herdr-skill/handoff.json"), text); };
  const attempt = (fields: object) => {
    mkdirSync(join(root, "herdr/handoff-attempts"), { recursive: true });
    writeFileSync(join(root, "herdr/handoff-attempts/a1"), JSON.stringify({ old: { pane: "tN" }, ...fields }));
  };
  return { root, transcript, pane, record, goal, rows, claude, prompt, agy, limit, attempt };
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

/** The last model reply of a transcript, with a context of `tokens`: a row of Claude Code and a row of agy. */
const reply = (tokens: number, fields: object = {}) => ({ type: "assistant", message: { role: "assistant", content: [],
  usage: { input_tokens: 2, cache_read_input_tokens: tokens - 1002, cache_creation_input_tokens: 1000, output_tokens: 900 } }, ...fields });
const planner = (tokens: number) => ({ type: "PLANNER_RESPONSE", status: "DONE", content: "", input_tokens: 1000, cache_read_tokens: tokens - 1000 });
const LIMIT_FILE = JSON.stringify({ coordinator_tokens: 300_000 });

test("the context limit orders the handoff of a coordinator only, once in 10,000 tokens, before the hold of a goal", t => {
  const s = scratch(t);
  // An order holds the turn and writes a new count of tokens; the hold of a goal writes none.
  const counts = () => { const dir = join(s.root, "herdr/handoff-limit"); return existsSync(dir) ? readdirSync(dir).map(name => readFileSync(join(dir, name), "utf8")).join() : ""; };
  const ordered = (run: () => { decision?: string; reason?: string }) => {
    const before = counts(), out = run();
    return ["block", "continue"].includes(out.decision ?? "") && !!out.reason && counts() !== before;
  };
  s.rows([reply(310_000)]);
  assert.deepEqual(s.claude(), {}); // no local file
  s.limit(LIMIT_FILE);
  s.pane("tW", { "skill.role": "worker" });
  s.pane("tR", { "skill.role": "reviewer" });
  s.pane("tA", { "skill.role": "coordinator", "skill.handoff": "attempt" });
  for (const id of ["tW", "tR", "tA", "tGone"]) assert.deepEqual(s.claude({}, id), {});
  assert.deepEqual(s.claude({ agent_id: "a" }), {});
  assert.deepEqual(s.claude({ background_tasks: [{ status: "running", command: "python3 /x/handoff.py --file h.md" }] }), {});
  s.rows([{ ...reply(310_000), message: { ...reply(310_000).message, content: [{ type: "tool_use", id: "q1", name: "AskUserQuestion" }] } }]);
  assert.deepEqual(s.claude(), {}); // an open dialog
  s.rows([reply(299_999), reply(900_000, { isSidechain: true })]);
  assert.deepEqual(s.claude(), {});
  s.record();
  s.rows([reply(310_000)]);
  assert.ok(ordered(() => s.claude()));
  assert.equal(s.goal().holds, 0);
  assert.ok(!ordered(() => s.claude())); // the goal holds this turn end, the order does not come again
  assert.equal(s.goal().holds, 1);
  s.rows([reply(319_999)]);
  assert.ok(!ordered(() => s.claude()));
  s.rows([reply(320_000)]);
  assert.ok(ordered(() => s.claude()));
  s.rows([reply(365_000), { type: "system", subtype: "compact_boundary" }]);
  assert.ok(!ordered(() => s.claude()));
  // The goal is met at the turn end that also passes the limit: it does not go over to the successor.
  s.rows([feedback("ship the release"), reply(340_000)]);
  assert.ok(ordered(() => s.claude({ last_assistant_message: "GOAL-MET: the release is out." })));
  assert.equal(s.goal().state, "met");
  if (!AGY) return;
  s.rows([planner(299_999)]);
  assert.deepEqual(s.agy(), { decision: "stop" });
  s.rows([planner(310_000)]);
  assert.deepEqual(s.agy({}, "tW"), { decision: "stop" });
  assert.deepEqual(s.agy({ rootConversationId: "c0" }), { decision: "stop" });
  assert.deepEqual(s.agy({}, undefined, true), { decision: "stop" });
  assert.ok(ordered(() => s.agy()));
  assert.deepEqual(s.agy(), { decision: "stop" });
});

test("the handoff row has the limit and the count of the order, and a task pane or a broken file gives no row", t => {
  const s = scratch(t);
  /** One run of a script for the row: no error text, and its output. */
  const show = (script: string, args: string[], input: object, terminal: string) => {
    const out = spawnSync(process.execPath, ["--no-warnings", script, ...args], { input: JSON.stringify(input), encoding: "utf8", timeout: 20_000,
      env: { PATH: `${join(s.root, "bin")}:${process.env.PATH}`, HOME: s.root, XDG_STATE_HOME: join(s.root, "state"), NO_COLOR: "1",
        HERDR_SKILL_STATE_DIR: join(s.root, "herdr"), HC_TERMINAL_ID: terminal, PI_FOOTER_NO_REFRESH: "1", PI_FOOTER_WIDTH: "100" } });
    assert.equal(out.status, 0);
    assert.equal(out.stderr, "");
    return out.stdout;
  };
  const claude = (terminal = "tN", transcript = s.transcript) => {
    const { limit, tokens } = JSON.parse(show(CLAUDE_ROW, [transcript], {}, terminal));
    return limit === undefined ? undefined : handoffRow(limit, tokens).text;
  };
  const agy = (terminal = "tN") => {
    rmSync(join(s.root, ".cache"), { recursive: true, force: true }); // no saved rows: each call is a full run
    return show(AGY_LINE, [], { session_id: "c1", transcript_path: s.transcript, workspace: { current_dir: s.root } }, terminal)
      .split("\n").map(line => line.trim()).find(line => line.startsWith("handoff"));
  };
  /** Adds rows. The last line has no line feed yet: the row and the order both read it. */
  const add = (...list: object[]) => appendFileSync(s.transcript, list.map(row => `\n${JSON.stringify(row)}`).join(""));
  // The same transcript gives the row and the order. A new state folder forgets the last order.
  const harnesses = [{ row: claude, order: () => s.claude().decision === "block", rows: (tokens: number) => [reply(tokens), reply(900_000, { isSidechain: true })] },
    ...(AGY ? [{ row: agy, order: () => s.agy().decision === "continue", rows: (tokens: number) => [planner(tokens), { ...planner(900_000), status: "RUNNING" }] }] : [])];
  s.pane("tW", { "skill.role": "worker" });
  s.pane("tA", { "skill.role": "coordinator", "skill.handoff": "attempt" });
  for (const { row, order, rows } of harnesses) {
    rmSync(join(s.root, "herdr"), { recursive: true });
    mkdirSync(join(s.root, "herdr"));
    rmSync(join(s.root, ".config"), { recursive: true, force: true });
    add(...rows(310_000));
    assert.equal(row(), undefined); // no local file
    for (const text of ["{", '{"coordinator_tokens":"300000"}']) {
      s.limit(text);
      assert.equal(row(), undefined, text);
    }
    s.limit(LIMIT_FILE);
    for (const id of ["tW", "tA", "tGone"]) assert.equal(row(id), undefined, id);
    add(...rows(299_999));
    const below = row() ?? "";
    assert.match(below, /299k.*300k/);
    assert.doesNotMatch(below, /due/);
    assert.equal(order(), false);
    add(...rows(300_000).reverse()); // here the counted row is the one with no line feed
    assert.match(row() ?? "", /due/);
    assert.equal(order(), true);
  }
  assert.match(claude("tN", join(s.root, "none")) ?? "", /300k/); // a new session has no transcript yet
  // An hc that answers and then hangs, also after SIGTERM, is killed: its output is no answer.
  writeFileSync(join(s.root, "bin/hc"), `#!/bin/sh\ntrap '' TERM\ncat "${join(s.root, "hc")}/$2.json"\nexec sleep 15\n`);
  assert.equal(claude(), undefined);
  assert.match(handoffRow(315_999, 315_001).text, /315001.*315999/); // below the limit, so not both as 315k
});

test("a started handoff gets no second order, and a broken file lets the turn end", t => {
  const s = scratch(t);
  s.limit(LIMIT_FILE);
  s.rows([reply(310_000)]);
  for (const fields of [{ phase: "candidate" }, { phase: "done", outcome: "delivered" }, { phase: "done", outcome: "unknown" }]) {
    s.attempt(fields);
    assert.deepEqual(s.claude(), {}, JSON.stringify(fields));
  }
  s.attempt({ phase: "done", outcome: "failed" }); // the old coordinator still owns the work
  for (const text of ["{", "[]", "null", '{"coordinator_tokens":"300000"}', '{"coordinator_tokens":-1}']) {
    s.limit(text);
    assert.deepEqual(s.claude(), {}, text);
  }
  const file = join(s.root, ".config/herdr-skill/handoff.json");
  rmSync(file);
  execFileSync("mkfifo", [file]); // a read of it would wait for ever
  assert.deepEqual(s.claude(), {});
  rmSync(file);
  s.limit(LIMIT_FILE);
  writeFileSync(s.transcript, '{"usage" broken\n\0\n');
  assert.deepEqual(s.claude(), {});
  assert.deepEqual(s.claude({ transcript_path: join(s.root, "none") }), {});
  s.record(); // a fault of the check leaves the turn end to the goal
  assert.equal(s.goal().holds, 0);
  assert.equal(s.claude().decision, "block");
  assert.equal(s.goal().holds, 1);
  s.record({ state: "cleared" });
  s.rows([reply(310_000)]);
  writeFileSync(join(s.root, "herdr/handoff-limit"), ""); // the count cannot be written: no order, so no loop
  assert.deepEqual(s.claude(), {});
  rmSync(join(s.root, "herdr/handoff-limit"));
  assert.equal(s.claude().decision, "block");
});
