import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import fs, { existsSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { type TestContext } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import endTurnDialog from "../extensions/end-turn-dialog/index.ts";
import goalExtension, { goalDir, type Goal } from "../extensions/goal/index.ts";
import { decide, detailed } from "./end-turn-dialog-fixture.ts";

type Handler = (event: object, ctx: object) => any;
type Entry = { type: string; customType?: string; content?: unknown; details?: { set_at?: string; cleared?: boolean }; [key: string]: unknown };
type Proposal = { continue: boolean; entries: Entry[] };

/**
 * A scratch state folder, a fake `hc` that prints `<hc dir>/<id>.json` when no `<id>.gate` is left (else not_found
 * on stderr, exit 3), and no real pane variables.
 */
function scratch(t: TestContext, terminal?: string) {
  const root = mkdtempSync(join(tmpdir(), "goal-test-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  for (const dir of ["bin", "hc", "herdr", "dummies-skill", "empty"]) mkdirSync(join(root, dir));
  writeFileSync(join(root, "bin/hc"), [
    "#!/bin/sh", `f="$GOAL_TEST_HC/$2"`, `if [ -f "$f.gate" ]; then : > "$f.asked"; while [ -f "$f.gate" ]; do sleep 0.02; done; fi`,
    `if [ -f "$f.json" ]; then cat "$f.json"; else echo '{"error":{"kind":"not_found"}}' >&2; exit 3; fi`, "",
  ].join("\n"), { mode: 0o700 });
  writeFileSync(join(root, "dummies-skill/state.json"), JSON.stringify({ pi: "on", claude: "on" }));
  const env: Record<string, string | undefined> = {
    XDG_STATE_HOME: join(root, "state"), XDG_CONFIG_HOME: root, HERDR_SKILL_STATE_DIR: join(root, "herdr"), GOAL_TEST_HC: join(root, "hc"),
    PATH: `${join(root, "bin")}:${process.env.PATH}`, HC_TERMINAL_ID: terminal, HERDR_PANE_ID: undefined, HERDR_ENV: undefined, TENANTEXT_END_TURN_DIALOG: "on",
  };
  for (const [key, value] of Object.entries(env)) {
    const previous = process.env[key];
    t.after(() => { if (previous === undefined) delete process.env[key]; else process.env[key] = previous; });
    if (value === undefined) delete process.env[key]; else process.env[key] = value;
  }
  const answer = (id: string, text: string) => writeFileSync(join(root, "hc", `${id}.json`), text);
  const pane = (id: string, role: string, state = "live", space = "sp1") =>
    answer(id, JSON.stringify({ state, labels: { ...(role ? { "skill.role": role } : {}), "herdr.space": space } }));
  /** Holds the answer for `id`: `asked` waits until hc is asked for it, `open` lets the answer go. */
  const hold = (id: string) => {
    const file = join(root, "hc", id);
    writeFileSync(`${file}.gate`, "");
    return {
      asked: async () => { for (let i = 0; i < 500 && !existsSync(`${file}.asked`); i++) await sleep(20); assert.ok(existsSync(`${file}.asked`)); },
      open: () => rmSync(`${file}.gate`),
    };
  };
  /** A running wait of the herdr skill for the pane of `id`, as `begin_watch` writes it. */
  const watch = (id: string) => {
    const folder = join(root, "herdr", "watches", `${id}+`);
    mkdirSync(folder, { recursive: true });
    writeFileSync(join(folder, `${process.pid}.json`), JSON.stringify({ pid: process.pid, started: Date.now() / 1000, timeout: 600, name: "worker" }));
    return () => rmSync(join(folder, `${process.pid}.json`));
  };
  return { root, pane, answer, hold, watch };
}

/** A fake Pi session. `branch` holds its entries; a second session with the same branch is a reload of the first. */
function session(id: string, extensions: Array<(pi: ExtensionAPI) => void> = [goalExtension], branch: Entry[] = []) {
  const handlers = new Map<string, Handler[]>();
  const commands = new Map<string, { handler: (args: string, ctx: object) => Promise<void> }>();
  const sent: Array<{ message: Entry; options?: { triggerTurn?: boolean } }> = [];
  const pi = {
    on: (name: string, handler: Handler) => handlers.set(name, [...handlers.get(name) ?? [], handler]),
    registerCommand: (name: string, options: { handler: (args: string, ctx: object) => Promise<void> }) => commands.set(name, options),
    sendMessage: (message: Entry, options?: { triggerTurn?: boolean }) => { sent.push({ message, options }); branch.push({ ...message, type: "custom_message" }); },
    getActiveTools: () => ["ask_user_question"],
  } as unknown as ExtensionAPI;
  for (const extension of extensions) extension(pi);
  const state = { text: "Step one is done.", pending: false, idle: true, tokens: null as number | null };
  const notes: string[] = [];
  const widgets = new Map<string, unknown>();
  const ctx = {
    mode: "tui", hasUI: true, isIdle: () => state.idle, hasPendingMessages: () => state.pending, getContextUsage: () => ({ tokens: state.tokens }),
    ui: { notify: (text: string) => notes.push(text), setWidget: (key: string, content: unknown) => content === undefined ? widgets.delete(key) : widgets.set(key, content) },
    sessionManager: { getSessionId: () => id, getBranch: () => [...branch] },
  };
  const fire = (name: string, event: object = {}) => Promise.all((handlers.get(name) ?? []).map(handler => handler(event, ctx)));
  /** One turn end of Pi: the final reply, then the boundary chain; a continuation appends the proposed entries. */
  async function settle(outcome = "completed"): Promise<Proposal> {
    branch.push({ type: "message", message: { role: "assistant", stopReason: "stop", content: [{ type: "text", text: state.text }] } });
    let proposal: Proposal & { type: string; outcome: string } = { type: "agent_before_settle", outcome, entries: [], continue: false };
    for (const handler of handlers.get("agent_before_settle") ?? []) {
      const result = await handler({ ...proposal }, ctx);
      if (result) proposal = { ...proposal, ...result };
    }
    if (proposal.continue) branch.push(...proposal.entries);
    return proposal;
  }
  type Row = (tui: object, theme: { fg: (color: string, text: string) => string }) => { render: (width: number) => string[] };
  const lines = (content: unknown): string[] => typeof content === "function"
    ? (content as Row)({}, { fg: (_color, text) => text }).render(60) : Array.isArray(content) ? content : [];
  /** The text of the goal row above the editor after its mark, or undefined: the widget line with the goal command. */
  const row = () => [...widgets.values()].flatMap(lines).map(line => line.trim()).find(line => line.includes("/goal"))?.replace(/^\S+ /, "");
  /** The text of the handoff row above the editor, or undefined. */
  const handoff = () => [...widgets.values()].flatMap(lines).map(line => line.trim()).find(line => line.startsWith("handoff"));
  return { state, notes, sent, ctx, branch, fire, settle, row, handoff, goal: (args: string) => commands.get("goal")!.handler(args, ctx) };
}

const files = () => existsSync(goalDir()) ? readdirSync(goalDir()).filter(name => name.endsWith(".json")).map(name => join(goalDir(), name)) : [];
const records = () => files().map(file => JSON.parse(readFileSync(file, "utf8")) as Goal);
const open = (goal: Goal) => goal.state === "active" || goal.state === "paused";
/** The one record of the goal with this text. */
function record(text: string): Goal {
  const found = records().filter(goal => goal.text === text);
  assert.equal(found.length, 1, `one record of "${text}"`);
  return found[0];
}
const hold = (proposal: Proposal) => proposal.continue ? proposal.entries.find(entry => entry.customType === "goal") : undefined;
const held = (proposal: Proposal) => hold(proposal) !== undefined;

test("set, replace, pause, resume and clear a goal of the session", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Write the notes, then test them.");
  const goal = record("Write the notes, then test them.");
  assert.equal(goal.state, "active");
  assert.equal(goal.holder.session, "s1");
  assert.equal(statSync(goalDir()).mode & 0o777, 0o700);
  assert.equal(statSync(files()[0]).mode & 0o777, 0o600);
  assert.equal(s.sent.length, 1);
  assert.equal(s.sent[0].options?.triggerTurn, true);
  await s.goal("Ship the release.");
  assert.equal(records().length, 1);
  assert.equal(record("Ship the release.").state, "active");
  assert.equal(s.sent.length, 2);
  await s.goal("pause");
  assert.equal(record("Ship the release.").state, "paused");
  assert.equal(held(await s.settle()), false);
  await s.goal("resume");
  assert.equal(record("Ship the release.").state, "active");
  assert.equal(s.sent.length, 3);
  // A resume of a met goal removes the old proof.
  s.state.text = "GOAL-MET: the release is out.";
  assert.equal(held(await s.settle()), false);
  assert.equal(record("Ship the release.").state, "met");
  await s.goal("resume");
  assert.equal(record("Ship the release.").state, "active");
  assert.equal(record("Ship the release.").proof, undefined);
  const before = s.sent.length;
  await s.goal("clear");
  assert.equal(record("Ship the release.").state, "cleared");
  assert.equal(held(await s.settle()), false);
  // The next run has one message about the clear in its context, and the clear itself starts no turn.
  const told = s.sent.slice(before);
  assert.equal(told.length, 1);
  assert.equal(told[0].message.details?.cleared, true);
  assert.equal(told[0].options?.triggerTurn, false);
  // No open goal: a second clear and the clear of a met goal send nothing.
  await s.goal("clear");
  assert.equal(s.sent.length, before + 1);
  await s.goal("Check the links.");
  s.state.text = "GOAL-MET: the links work.";
  await s.settle();
  const met = s.sent.length;
  await s.goal("clear");
  assert.equal(s.sent.length, met);
  // A reloaded extension of the same session finds the goal.
  s.state.text = "Step one is done.";
  await s.goal("Keep going.");
  assert.equal(held(await session("s1", [goalExtension], s.branch).settle()), true);
});

test("a turn end holds an active goal and counts the hold", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  const proposal = await s.settle();
  assert.equal(held(proposal), true);
  assert.equal(record("Do two steps.").holds, 1);
  s.state.pending = true;
  assert.equal(held(await s.settle()), false);
  s.state.pending = false;
  assert.equal(held(await s.settle("aborted")), false);
  assert.equal(record("Do two steps.").holds, 1);
});

test("a message that arrives during the checks of a turn end stops the hold", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  let checks = 0;
  s.ctx.hasPendingMessages = () => checks++ > 0;
  assert.equal(held(await s.settle()), false);
  assert.equal(record("Do two steps.").holds, 0);
});

test("no hold while a watch of the herdr skill runs for this pane", async t => {
  const { pane, watch } = scratch(t, "tw");
  pane("tw", "coordinator");
  const s = session("s1");
  await s.goal("Wait for the worker, then merge.");
  const done = watch("tw");
  assert.equal(held(await s.settle()), false);
  done();
  assert.equal(held(await s.settle()), true);
});

test("GOAL-MET outside a fence and a quote ends the goal", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  s.state.text = "```\nGOAL-MET: in a fence\n```\n> GOAL-MET: in a quote";
  assert.equal(held(await s.settle()), true);
  s.state.text = "Both steps are done.\nGOAL-MET: step 1 file a.txt exists; step 2 test passed";
  assert.equal(held(await s.settle()), false);
  const goal = record("Do two steps.");
  assert.equal(goal.state, "met");
  assert.match(goal.proof ?? "", /step 2 test passed/);
  assert.equal(held(await s.settle()), false);
});

test("a GOAL-MET line counts only with its proof on it, and not in a code block", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  for (const text of [
    "GOAL-MET:\nStep 2 is still open.",
    "````\n```\nGOAL-MET: an example inside a longer fence\n```\n````",
    "~~~\n```\nGOAL-MET: an example inside a tilde fence\n```\n~~~",
    "An example:\n\n    GOAL-MET: an indented example",
    "> The rule says:\nGOAL-MET: a line that belongs to the quote",
  ]) {
    s.state.text = text;
    assert.equal(held(await s.settle()), true, text);
    assert.equal(record("Do two steps.").state, "active");
  }
  s.state.text = "Done.\nGOAL-MET: file a.txt exists;\nthe test passed.";
  assert.equal(held(await s.settle()), false);
  assert.equal(record("Do two steps.").state, "met");
  assert.match(record("Do two steps.").proof ?? "", /the test passed/);
});

test("GOAL-BLOCKED gets one hold, the second line ends the turn and the goal stays active", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  s.state.text = "GOAL-BLOCKED: the key is missing";
  assert.equal(held(await s.settle()), true);
  assert.equal(held(await s.settle()), false);
  assert.equal(record("Do two steps.").state, "active");
  s.state.text = "Step two is done.";
  assert.equal(held(await s.settle()), true);
});

test("each new run gets its one hold for GOAL-BLOCKED, and a tool call does not reset it", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  s.state.text = "GOAL-BLOCKED: the key is missing";
  assert.equal(held(await s.settle()), true);
  assert.equal(held(await s.settle()), false);
  await s.fire("before_agent_start");
  assert.equal(held(await s.settle()), true);
  await s.fire("tool_execution_end", { toolName: "bash" });
  assert.equal(held(await s.settle()), false);
});

test("the loop guard pauses after five holds with no tool call", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  for (let i = 0; i < 5; i++) assert.equal(held(await s.settle()), true);
  await s.fire("tool_execution_end", { toolName: "bash" });
  for (let i = 0; i < 5; i++) assert.equal(held(await s.settle()), true);
  assert.equal(held(await s.settle()), false);
  assert.equal(record("Do two steps.").state, "paused");
});

test("a tool call does not reset the limit of holds in one run, and the next run goes on", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  let holds = 0;
  while (holds < 100 && held(await s.settle())) {
    holds++;
    await s.fire("tool_execution_end", { toolName: "bash" });
  }
  assert.ok(holds > 5 && holds < 100, `the holds stop: ${holds}`);
  assert.equal(record("Do two steps.").state, "active");
  await s.fire("before_agent_start");
  assert.equal(held(await s.settle()), true);
});

test("a goal typed while the agent works starts at the turn end from the current record", async t => {
  scratch(t);
  const s = session("s1");
  s.state.idle = false;
  await s.goal("Goal A: write a.txt.");
  await s.goal("Goal B: write b.txt.");
  assert.equal(s.sent.length, 0);
  // The reply of the earlier work has a GOAL-MET line: it does not count for a goal that the session never got.
  s.state.text = "GOAL-MET: the earlier work is done.";
  const entry = hold(await s.settle());
  assert.equal(entry?.details?.set_at, record("Goal B: write b.txt.").set_at);
  assert.match(String(entry?.content), /Goal B: write b\.txt\./);
  assert.doesNotMatch(String(entry?.content), /Goal A/);
  assert.equal(record("Goal B: write b.txt.").state, "active");
  await s.goal("clear");
  assert.equal(held(await s.settle()), false);
});

test("a session that never got the goal text gets it at its turn end, also while a watch runs", async t => {
  const { pane, watch } = scratch(t, "tc");
  pane("tc", "coordinator");
  await session("s-old").goal("Finish the ticket.");
  // A new session in the same terminal: its reply has a GOAL-MET line of other work.
  const fresh = session("s-new");
  fresh.state.text = "GOAL-MET: an old line of another goal.";
  const done = watch("tc");
  assert.equal(hold(await fresh.settle())?.details?.set_at, record("Finish the ticket.").set_at);
  assert.equal(record("Finish the ticket.").state, "active");
  fresh.state.text = "I wait for the worker.";
  assert.equal(held(await fresh.settle()), false);
  done();
  fresh.state.text = "GOAL-MET: the ticket is closed.";
  assert.equal(held(await fresh.settle()), false);
  assert.equal(record("Finish the ticket.").state, "met");
});

test("a new coordinator takes the goal of the space only when the old holder ended", async t => {
  const { pane } = scratch(t, "told");
  pane("told", "coordinator");
  pane("tnew", "coordinator");
  const old = session("s-old");
  await old.goal("Finish the ticket.");
  assert.equal(record("Finish the ticket.").holder.terminal, "told");
  process.env.HC_TERMINAL_ID = "tnew";
  const successor = session("s-new");
  successor.state.text = "HANDOFF-ACCEPTED file read";
  assert.equal(held(await successor.settle()), false);
  await successor.fire("before_agent_start");
  assert.equal(record("Finish the ticket.").holder.terminal, "told");
  pane("told", "retired-coordinator");
  assert.equal(held(await successor.settle()), true);
  assert.deepEqual(record("Finish the ticket.").holder, { session: "s-new", terminal: "tnew" });
  // The retired holder holds no more.
  process.env.HC_TERMINAL_ID = "told";
  assert.equal(held(await old.settle()), false);
});

test("a new coordinator in its handoff takes no goal of the space until the handoff removes its label", async t => {
  const { pane, answer } = scratch(t, "told");
  pane("told", "coordinator");
  await session("s-old").goal("Finish the ticket.");
  pane("told", "retired-coordinator");
  answer("tnew", JSON.stringify({ state: "live", labels: { "skill.role": "coordinator", "herdr.space": "sp1", "skill.handoff": "a1" } }));
  process.env.HC_TERMINAL_ID = "tnew";
  const successor = session("s-new");
  successor.state.text = "HANDOFF-ACCEPTED file read";
  assert.equal(held(await successor.settle()), false);
  assert.equal(record("Finish the ticket.").holder.terminal, "told");
  pane("tnew", "coordinator");
  assert.equal(held(await successor.settle()), true);
  assert.deepEqual(record("Finish the ticket.").holder, { session: "s-new", terminal: "tnew" });
});

test("the goal row shows the open goal that this session holds, with the time since it was set", async t => {
  const { pane } = scratch(t, "told");
  pane("told", "coordinator");
  pane("tnew", "coordinator");
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2026-12-21T10:00:00Z") });
  const old = session("s-old");
  await old.goal("Finish the ticket.");
  assert.equal(old.row(), "/goal active (<1m)");
  t.mock.timers.setTime(Date.parse("2026-12-21T12:59:00Z"));
  await old.goal("pause");
  assert.equal(old.row(), "/goal paused (2h)");
  await old.goal("resume");
  // Another terminal holds the goal: no row, until this session takes it from the ended holder.
  process.env.HC_TERMINAL_ID = "tnew";
  const successor = session("s-new");
  await successor.settle();
  assert.equal(successor.row(), undefined);
  pane("told", "coordinator", "finished");
  await successor.settle();
  assert.equal(successor.row(), "/goal active (2h)");
  successor.state.text = "GOAL-MET: the ticket is closed.";
  await successor.settle();
  assert.equal(successor.row(), undefined);
  // A reload shows the goal again; the clear removes it.
  successor.state.text = "Step one is done.";
  await successor.goal("Next ticket.");
  const reloaded = session("s-new", [goalExtension], successor.branch);
  await reloaded.fire("session_start");
  for (let i = 0; i < 100 && !reloaded.row(); i++) await sleep(20);
  assert.equal(reloaded.row(), "/goal active (<1m)");
  await reloaded.goal("clear");
  assert.equal(reloaded.row(), undefined);
  await reloaded.fire("session_shutdown");
});

test("a takeover follows only a known answer of hc: a finished or removed terminal", async t => {
  const { root, pane, answer } = scratch(t, "told");
  pane("told", "coordinator");
  pane("tnew", "coordinator");
  await session("s-old").goal("Finish the ticket.");
  process.env.HC_TERMINAL_ID = "tnew";
  for (const text of ["not json", "{}", '{"labels":{}}', '{"error":{"kind":"timeout"}}']) {
    answer("told", text);
    assert.equal(held(await session("s-new").settle()), false, text);
  }
  pane("told", "coordinator", "finished");
  assert.equal(held(await session("s-new").settle()), true);
  process.env.HC_TERMINAL_ID = "told";
  pane("told", "coordinator");
  await session("s-old").goal("Next ticket.");
  rmSync(join(root, "hc", "told.json"));
  process.env.HC_TERMINAL_ID = "tnew";
  assert.equal(held(await session("s-new").settle()), true);
});

test("a typed /goal pause during the takeover check of a turn end wins", async t => {
  const { pane, hold } = scratch(t, "told");
  pane("told", "coordinator");
  pane("tnew", "coordinator");
  await session("s-old").goal("Finish the ticket.");
  process.env.HC_TERMINAL_ID = "tnew";
  const successor = session("s-new");
  pane("told", "coordinator", "finished");
  const check = hold("told");
  const settling = successor.settle();
  await check.asked();
  await successor.goal("pause");
  check.open();
  assert.equal(record("Finish the ticket.").state, "paused");
  assert.equal(held(await settling), false);
  assert.equal(record("Finish the ticket.").state, "paused");
});

test("in a Herdr terminal, an unusable hc answer changes no goal; a missing hc keys by the session", async t => {
  const { root, pane, answer } = scratch(t, "tc");
  const s = session("s1");
  answer("tc", "not json");
  await s.goal("Fix the build.");
  assert.equal(records().length, 0);
  pane("tc", "coordinator");
  await s.goal("Fix the build.");
  assert.equal(record("Fix the build.").space, "sp1");
  answer("tc", "{}");
  assert.equal(held(await s.settle()), false);
  await s.goal("pause");
  assert.equal(record("Fix the build.").state, "active");
  assert.equal(record("Fix the build.").holds, 0);
  process.env.PATH = join(root, "empty");
  await s.goal("Fix the docs.");
  assert.equal(record("Fix the docs.").space, undefined);
  assert.equal(held(await s.settle()), true);
});

test("an ID of a terminal that does not exist any more keys the goal by the session", async t => {
  scratch(t, "told");
  const s = session("s1");
  await s.goal("Fix the build.");
  assert.equal(record("Fix the build.").space, undefined);
  assert.equal(held(await s.settle()), true);
});

test("a goal set before the label coordinator moves to the space", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "");
  const s = session("s1");
  await s.goal("Merge the branch.");
  assert.equal(record("Merge the branch.").space, undefined);
  pane("tc", "coordinator");
  // A reload shows the goal of the session while the space has none; only a turn end or a command moves it.
  const reloaded = session("s1", [goalExtension], s.branch);
  await reloaded.fire("session_start");
  for (let i = 0; i < 100 && !reloaded.row(); i++) await sleep(20);
  assert.equal(reloaded.row(), "/goal active (<1m)");
  assert.equal(record("Merge the branch.").space, undefined);
  await reloaded.fire("session_shutdown");
  assert.equal(held(await s.settle()), true);
  const goal = record("Merge the branch.");
  assert.equal(goal.space, "sp1");
  assert.equal(goal.holds, 1);
});

test("a goal set before the label coordinator never starts later when the space has a goal already", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "coordinator");
  const s = session("s1");
  await s.goal("Goal of the space.");
  pane("tc", "");
  await s.goal("Goal before the label.");
  pane("tc", "coordinator");
  // The proof is for the goal that the session got last, not for the goal of the space.
  s.state.text = "GOAL-MET: the goal before the label is done.";
  const entry = hold(await s.settle());
  assert.equal(entry?.details?.set_at, record("Goal of the space.").set_at);
  assert.equal(record("Goal of the space.").state, "active");
  // The model learns that its last goal ended.
  assert.equal(s.sent.filter(({ message }) => message.details?.cleared).length, 1);
  await s.goal("clear");
  assert.equal(held(await s.settle()), false);
  assert.deepEqual(records().map(goal => goal.state), ["cleared", "cleared"]);
  // Two goals set while Pi works have no goal message yet. A clear of both still tells the model.
  s.state.idle = false;
  await s.goal("Second goal of the space.");
  pane("tc", "");
  await s.goal("Second goal of the session.");
  pane("tc", "coordinator");
  const before = s.sent.length;
  await s.goal("clear");
  assert.deepEqual(records().map(goal => goal.state), ["cleared", "cleared"]);
  assert.equal(s.sent.slice(before).filter(({ message }) => message.details?.cleared).length, 1, "the model learns of the clear one time");
});

test("/goal clear of a damaged space record also clears the goal that the session set before the label", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "");
  const s = session("s1");
  await s.goal("Goal before the label.");
  writeFileSync(join(goalDir(), "space-sp1.json"), "{broken");
  pane("tc", "coordinator");
  await s.goal("clear");
  assert.equal(s.sent.filter(({ message }) => message.details?.cleared).length, 1);
  assert.equal(held(await s.settle()), false);
  assert.deepEqual(records().map(goal => goal.state), ["cleared", "cleared"]);
});

test("a new goal over a damaged space record retires the goal that the session set before the label", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "");
  const s = session("s1");
  await s.goal("Old work.");
  // Older code accepted a goal of 1 MiB characters: a valid space record over the read limit counts as damaged.
  const now = new Date().toISOString();
  writeFileSync(join(goalDir(), "space-sp1.json"), JSON.stringify({ v: 1, mode: "goal", text: "x".repeat(1024 * 1024), state: "paused",
    set_at: now, updated_at: now, holds: 0, holder: { session: "s0", terminal: "tc" }, space: "sp1" }));
  pane("tc", "coordinator");
  // The session still has an open goal: a new goal waits for an explicit /goal clear, and nothing changes.
  await s.goal("New work.");
  assert.equal(record("Old work.").state, "active");
  assert.equal(records().some(goal => goal.text === "New work."), false);
  await s.goal("clear");
  await s.goal("New work.");
  const placed = JSON.parse(readFileSync(join(goalDir(), "space-sp1.json"), "utf8")) as Goal;
  assert.deepEqual([placed.text, placed.state], ["New work.", "active"]);
  // The terminal loses its label: the session record has no open goal any more.
  pane("tc", "");
  assert.equal(held(await s.settle()), false, "the old goal of the session got a hold");
  // Another coordinator of the space clears the new goal: the old goal of the session never moves back.
  pane("tc", "coordinator");
  process.env.HC_TERMINAL_ID = "tc2";
  pane("tc2", "coordinator");
  await session("s2").goal("clear");
  process.env.HC_TERMINAL_ID = "tc";
  assert.equal(held(await s.settle()), false, "the old goal of the session got a hold");
  assert.equal(records().some(goal => goal.state === "active" || goal.state === "paused"), false, "an open goal is left");
});

test("a new goal over a damaged space record that cannot be replaced keeps the full goal of the session", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "");
  const s = session("s1");
  await s.goal("Old work.");
  // A session record at the size limit: its cleared copy does not fit.
  const own = join(goalDir(), "session-s1.json"), json = readFileSync(own, "utf8");
  const text = "x".repeat(1024 * 1024 - Buffer.byteLength(json) + "Old work.".length);
  writeFileSync(own, json.replace("Old work.", text));
  // A directory at the path of the space record: it is damaged, and each write to it fails.
  mkdirSync(join(goalDir(), "space-sp1.json"));
  pane("tc", "coordinator");
  await s.goal("New work.");
  const kept = JSON.parse(readFileSync(own, "utf8")) as Goal;
  assert.equal(kept.text === text && open(kept), true, "the goal of the session is lost");
});

test("a clear at the size limit after an interrupted move never starts the cleared goal again", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "coordinator");
  // The move published the active copy in the space, then stopped before it removed the session record.
  const now = new Date().toISOString();
  const goal = (text: string, space?: string) => ({ v: 1, mode: "goal", text, state: "active", set_at: now, updated_at: now, holds: 0,
    holder: { session: "s1", terminal: "tc" }, ...(space ? { space } : {}) });
  const form = (value: object) => `${JSON.stringify(value, null, 2)}\n`;
  const text = "x".repeat(1024 * 1024 - Buffer.byteLength(form(goal("", "sp1"))));
  mkdirSync(goalDir(), { recursive: true });
  writeFileSync(join(goalDir(), "space-sp1.json"), form(goal(text, "sp1")));
  writeFileSync(join(goalDir(), "session-s1.json"), form(goal(text)));
  assert.equal(statSync(join(goalDir(), "space-sp1.json")).size, 1024 * 1024);
  // Another coordinator of the space clears the goal.
  process.env.HC_TERMINAL_ID = "tc2";
  pane("tc2", "coordinator");
  await session("s2").goal("clear");
  process.env.HC_TERMINAL_ID = "tc";
  assert.equal(held(await session("s1").settle()), false, "the cleared goal got a hold");
  assert.equal(records().some(open), false, "an open goal is left");
});

for (const space of [true, false]) test(`/goal clear of a record at the size limit leaves no open goal (${space ? "space" : "session"})`, async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", space ? "coordinator" : "");
  const s = session("s1");
  await s.goal("Work.");
  // A move or older code can fill a record to the limit; its cleared copy is one byte longer.
  const [file] = files(), json = readFileSync(file, "utf8");
  writeFileSync(file, json.replace("Work.", "x".repeat(1024 * 1024 - Buffer.byteLength(json) + "Work.".length)));
  assert.equal(statSync(file).size, 1024 * 1024);
  await s.goal("clear");
  assert.equal(records().some(goal => goal.state === "active" || goal.state === "paused"), false, "an open goal is left");
  assert.equal(held(await s.settle()), false);
});

test("a task pane never takes the goal of the space", async t => {
  const { pane } = scratch(t, "tcoord");
  pane("tcoord", "coordinator", "finished");
  pane("tworker", "worker");
  mkdirSync(goalDir(), { recursive: true });
  writeFileSync(join(goalDir(), "space-sp1.json"), JSON.stringify({
    v: 1, mode: "goal", text: "Space goal.", state: "active", set_at: new Date().toISOString(), updated_at: new Date().toISOString(), holds: 0, holder: { session: "s-c", terminal: "tcoord" },
  }));
  process.env.HC_TERMINAL_ID = "tworker";
  const worker = session("s-w");
  assert.equal(held(await worker.settle()), false);
  assert.equal(record("Space goal.").holder.terminal, "tcoord");
  await worker.goal("Fix the test.");
  assert.equal(record("Fix the test.").space, undefined);
  assert.equal(record("Space goal.").state, "active");
  assert.equal(held(await worker.settle()), true);
  assert.equal(record("Space goal.").holder.terminal, "tcoord");
});

test("a damaged record: /goal says so, /goal clear and /goal <text> write a new one", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  const [file] = files();
  writeFileSync(file, "{broken");
  await s.goal("");
  await s.goal("pause");
  assert.equal(readFileSync(file, "utf8"), "{broken");
  await s.goal("clear");
  assert.equal((JSON.parse(readFileSync(file, "utf8")) as Goal).state, "cleared");
  writeFileSync(file, "{broken");
  await s.goal("A new goal.");
  assert.equal(record("A new goal.").state, "active");
});

test("a named pipe at the path of a record is a damaged record, and its read does not wait", async t => {
  scratch(t);
  mkdirSync(goalDir(), { recursive: true });
  const file = join(goalDir(), "session-s1.json");
  execFileSync("mkfifo", [file]);
  // A read that waits for a writer of the pipe never ends: /goal clear runs in a child, and the parent stops it.
  const child = [
    "const { default: goal } = await import(process.argv[1]);",
    "let command;",
    "goal({ on() {}, registerCommand: (_name, options) => { command = options; }, sendMessage() {} });",
    "const ui = { notify() {}, setWidget() {} };",
    "await command.handler('clear', { mode: 'tui', isIdle: () => true, ui, sessionManager: { getSessionId: () => 's1', getBranch: () => [] } });",
  ].join("\n");
  const run = spawnSync(process.execPath, ["--no-warnings", "--input-type=module", "-e", child, new URL("../extensions/goal/index.ts", import.meta.url).href],
    { encoding: "utf8", timeout: 20_000 });
  assert.equal(run.signal, null, "the read of the record waited for a writer of the pipe");
  assert.equal(run.status, 0, run.stderr);
  // A pipe that stays would stop each read of the test: the file type comes first.
  assert.ok(lstatSync(file).isFile(), "the pipe stays");
  assert.equal(record("").state, "cleared");
});

test("a goal text that would pass the size limit of the record keeps the old record readable and its row", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Keep the old goal.");
  assert.equal(s.row(), "/goal active (<1m)");
  const [file] = files(), before = readFileSync(file, "utf8");
  await s.goal("x".repeat(1024 * 1024));
  assert.ok(readFileSync(file, "utf8") === before, "the old record changed");
  assert.equal(s.row(), "/goal active (<1m)");
  assert.equal(hold(await s.settle())?.details?.set_at, record("Keep the old goal.").set_at);
});

test("a goal of the session that cannot move to the space leaves the finished goal of the space as it is", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "coordinator");
  const s = session("s1");
  await s.goal("Finished work.");
  s.state.text = "GOAL-MET: the work is done.";
  await s.settle();
  s.state.text = "Step one is done.";
  const space = join(goalDir(), "space-sp1.json"), finished = readFileSync(space, "utf8");
  pane("tc", "worker");
  await s.goal("Old work.");
  await s.goal("pause");
  // Older code could write a session record at the size limit: its move to the space does not fit.
  const own = join(goalDir(), "session-s1.json"), json = readFileSync(own, "utf8");
  writeFileSync(own, json.replace("Old work.", "x".repeat(1024 * 1024 - Buffer.byteLength(json) + "Old work.".length)));
  pane("tc", "coordinator");
  const start = s.sent.length;
  await s.goal("resume");
  assert.ok(readFileSync(space, "utf8") === finished, "the finished goal of the space changed");
  const setAt = (JSON.parse(finished) as Goal).set_at;
  assert.equal(s.sent.slice(start).some(entry => entry.message.details?.set_at === setAt), false, "the finished goal started again");
  assert.equal(held(await s.settle()), false);
  // The way out: /goal clear clears the goal of the session alone.
  await s.goal("clear");
  assert.ok(readFileSync(space, "utf8") === finished, "the finished goal of the space changed");
  assert.equal(records().some(goal => goal.state === "active" || goal.state === "paused"), false);
  assert.equal(s.row(), undefined);
});

/** The next call of the fs function `name` on `path` fails with an I/O error, until the test ends. */
function failOnce(t: TestContext, name: "unlinkSync" | "renameSync" | "openSync", path: string) {
  const original = fs[name] as (...args: unknown[]) => unknown;
  let fired = false;
  (fs as Record<string, unknown>)[name] = (...args: unknown[]) => {
    if (!fired && args[name === "renameSync" ? 1 : 0] === path) { fired = true; throw Object.assign(new Error("simulated EIO"), { code: "EIO" }); }
    return original(...args);
  };
  syncBuiltinESMExports();
  t.after(() => { (fs as Record<string, unknown>)[name] = original; syncBuiltinESMExports(); });
}

/** A coordinator session s1 in terminal tc with a finished goal of the space, and a goal of its session set before the label. */
async function finishedSpace(t: TestContext, state: "active" | "paused") {
  const { pane } = scratch(t, "tc");
  pane("tc", "coordinator");
  const s = session("s1");
  await s.goal("Finished work.");
  s.state.text = "GOAL-MET: the work is done.";
  await s.settle();
  s.state.text = "Step one is done.";
  const space = join(goalDir(), "space-sp1.json"), finished = readFileSync(space, "utf8");
  pane("tc", "worker");
  await s.goal("Old work.");
  if (state === "paused") await s.goal("pause");
  pane("tc", "coordinator");
  return { s, pane, space, finished, own: join(goalDir(), "session-s1.json"), setAt: (JSON.parse(finished) as Goal).set_at };
}

test("a goal of the session from older code, over the read limit, changes no goal of the space", async t => {
  const { s, pane, space, finished, own, setAt } = await finishedSpace(t, "paused");
  // Older code accepted a goal of 1 MiB characters: its record has more bytes than the read limit.
  pane("tc", "worker");
  const json = readFileSync(own, "utf8");
  writeFileSync(own, json.replace("Old work.", "x".repeat(1024 * 1024)));
  assert.ok(statSync(own).size > 1024 * 1024);
  pane("tc", "coordinator");
  const start = s.sent.length;
  await s.goal("resume");
  assert.ok(readFileSync(space, "utf8") === finished, "the finished goal of the space changed");
  assert.equal(s.sent.slice(start).some(entry => entry.message.details?.set_at === setAt), false, "the finished goal started again");
  assert.equal(held(await s.settle()), false);
  assert.ok(readFileSync(space, "utf8") === finished, "the finished goal of the space changed");
  // The way out: /goal clear replaces the session record, and never reads it.
  await s.goal("clear");
  assert.ok(readFileSync(space, "utf8") === finished, "the finished goal of the space changed");
  assert.equal(records().some(goal => goal.state === "active" || goal.state === "paused"), false);
  assert.equal(held(await s.settle()), false);
});

test("/goal clear of a goal set before the label leaves no active copy when a file step fails", async t => {
  const { s, space, finished, own } = await finishedSpace(t, "active");
  failOnce(t, "unlinkSync", own);
  await s.goal("clear");
  assert.equal(records().some(goal => goal.state === "active" || goal.state === "paused"), false, "an open goal is left");
  assert.equal(held(await s.settle()), false);
  assert.ok(readFileSync(space, "utf8") === finished, "the finished goal of the space changed");
});

test("a failed clear of the goal set before the label stops the hold of the space goal at that turn end", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "coordinator");
  const s = session("s1");
  await s.goal("Space work.");
  pane("tc", "worker");
  await s.goal("Own work.");
  pane("tc", "coordinator");
  failOnce(t, "renameSync", join(goalDir(), "session-s1.json"));
  assert.equal(held(await s.settle()), false);
  assert.equal(record("Own work.").state, "active");
  // The next turn end clears the goal of the session and holds the goal of the space.
  assert.equal(held(await s.settle()), true);
  assert.equal(record("Own work.").state, "cleared");
});

test("an error lets the turn end with a notice", async t => {
  scratch(t);
  const s = session("s1");
  await s.goal("Do two steps.");
  writeFileSync(files()[0], "{broken");
  const notes = s.notes.length;
  assert.equal(held(await s.settle()), false);
  assert.ok(s.notes.length > notes);
});

const reminded = (proposal: Proposal) => proposal.continue && proposal.entries.some(entry => entry.customType === "end-turn-dialog");
/** The two extensions in the order of `pi.extensions`: Pi runs their handlers in that order. */
function piOrder() {
  const list: string[] = JSON.parse(readFileSync(join(import.meta.dirname, "../package.json"), "utf8")).pi.extensions;
  return list.indexOf("./extensions/goal/index.ts") < list.indexOf("./extensions/end-turn-dialog/index.ts")
    ? [goalExtension, endTurnDialog] : [endTurnDialog, goalExtension];
}

test("goal goes first, and the two end in a bounded number of continuations", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "coordinator");
  process.env.TENANTEXT_END_TURN_DIALOG = "strict"; // A hold gets no reminder, also in strict mode.
  const s = session("s1", piOrder());
  await s.goal("Do two steps.");
  s.state.text = detailed;
  const first = await s.settle();
  assert.equal(held(first), true);
  assert.equal(reminded(first), false);
  let continuations = 1;
  while (continuations < 50 && (await s.settle()).continue) continuations++;
  assert.ok(continuations <= 6, `continuations: ${continuations}`);
  assert.equal(record("Do two steps.").state, "paused");
});

test("a hold and a goal that waits for a pane stop the reminder, and a damaged goal record does not", async t => {
  const { pane, watch } = scratch(t, "tc");
  pane("tc", "coordinator");
  const s = session("s1", piOrder());
  await s.goal("Do two steps.");
  s.state.text = detailed;
  assert.equal(reminded(await s.settle()), false);
  watch("tc");
  assert.equal(reminded(await s.settle()), false);
  writeFileSync(files()[0], "{broken");
  assert.equal(reminded(await s.settle()), true);
});

test("strict mode reminds for a row that waits and while a goal waits for a pane", async t => {
  const { pane, watch } = scratch(t, "tc");
  pane("tc", "coordinator");
  process.env.TENANTEXT_END_TURN_DIALOG = " Strict ";
  const s = session("s1", piOrder());
  await s.goal("Do two steps.");
  s.state.text = decide("*After the review:* ");
  assert.equal(reminded(await s.settle()), false);
  watch("tc");
  assert.equal(reminded(await s.settle()), true);
});

test("the turn end that meets a goal, and a second GOAL-BLOCKED, get the reminder", async t => {
  const { pane } = scratch(t, "tc");
  pane("tc", "coordinator");
  const s = session("s1", piOrder());
  await s.goal("Do two steps.");
  await s.fire("tool_execution_end", { toolName: "ask_user_question" }); // A dialog earlier in the run.
  s.state.text = `GOAL-BLOCKED: the owner decides A.\n\n${detailed}`;
  assert.equal(held(await s.settle()), true);
  assert.equal(reminded(await s.settle()), true);
  await s.fire("agent_settled");
  await s.fire("before_agent_start");
  s.state.text = `GOAL-MET: both steps are done.\n\n${detailed}`;
  assert.equal(reminded(await s.settle()), true);
  assert.equal(record("Do two steps.").state, "met");
});

test("at the context limit a coordinator gets the order to hand off once, before the goal and the dialog reminder", async t => {
  const { root, pane } = scratch(t, "tN");
  const ordered = (proposal: Proposal) => proposal.entries.filter(entry => entry.customType === "handoff-limit").length;
  const s = session("s1", [goalExtension, endTurnDialog]);
  s.state.text = detailed;
  s.state.tokens = 310_000;
  pane("tN", "coordinator");
  assert.equal(ordered(await s.settle()), 0); // no local file
  mkdirSync(join(root, "herdr-skill"));
  writeFileSync(join(root, "herdr-skill/handoff.json"), JSON.stringify({ coordinator_tokens: 300_000 }));
  pane("tN", "worker");
  assert.equal(ordered(await s.settle()), 0);
  pane("tN", "coordinator");
  await s.goal("Ship the release.");
  s.state.tokens = 299_999;
  assert.equal(ordered(await s.settle()), 0);
  s.state.tokens = 310_000;
  const first = await s.settle();
  assert.equal(ordered(first), 1);
  assert.equal(first.entries.length, 1); // no hold and no dialog reminder beside it
  assert.equal(first.continue, true);
  const next = await s.settle();
  assert.equal(ordered(next), 0);
  assert.ok(held(next));
  s.state.tokens = null; // after a compaction, before the next reply
  assert.equal(ordered(await s.settle()), 0);
  assert.equal(ordered(await s.settle("aborted")), 0);
});

test("the handoff row changes to due at the count that gives the order, and no task pane has it", async t => {
  const { root, pane } = scratch(t, "tN");
  const s = session("s1");
  const file = join(root, "herdr-skill/handoff.json");
  const ordered = (proposal: Proposal) => proposal.entries.some(entry => entry.customType === "handoff-limit");
  /** One turn end, then only a wait for the row, which reads the limit after it. The wait also lasts until no hc runs: a
   *  read that still ran at the next turn end would keep that one from its own read. */
  const end = async (tokens: number | null, wanted: RegExp | undefined) => {
    s.state.tokens = tokens;
    const order = ordered(await s.settle());
    const good = () => wanted ? wanted.test(s.handoff() ?? "") : s.handoff() === undefined;
    for (const stop = Date.now() + 10_000; (!good() || process.getActiveResourcesInfo().includes("ProcessWrap")) && Date.now() < stop;) await sleep(20);
    assert.ok(good(), `${tokens}: ${s.handoff()}`);
    return order;
  };
  const limit = () => writeFileSync(file, JSON.stringify({ coordinator_tokens: 300_000 }));
  pane("tN", "coordinator");
  await end(310_000, undefined); // no local file
  mkdirSync(join(root, "herdr-skill"));
  limit();
  for (const unknown of [null, 0]) await end(unknown, /^\D*300k$/);
  await s.goal("Ship the release.");
  assert.equal(await end(299_999, /^(?!.*due).*299k.*300k/), false);
  assert.ok(s.row()); // the goal row stays beside it
  assert.equal(await end(300_000, /due/), true);
  // The row goes away each time, and comes back before the next case.
  for (const change of [() => pane("tN", "worker"), () => writeFileSync(file, "{"), () => rmSync(file)]) {
    change();
    assert.equal(await end(330_000, undefined), false);
    pane("tN", "coordinator");
    limit();
    await end(299_999, /299k/);
  }
  assert.deepEqual(s.notes.filter(note => !note.startsWith("Goal")), []);
});

test("the goal of the session goes to the space before the order to hand off; when it cannot, no order comes", async t => {
  const { root, pane } = scratch(t, "tN");
  const orders = (proposals: Proposal[]) => proposals.flatMap(p => p.entries).filter(entry => entry.customType === "handoff-limit").length;
  mkdirSync(join(root, "herdr-skill"));
  writeFileSync(join(root, "herdr-skill/handoff.json"), JSON.stringify({ coordinator_tokens: 300_000 }));
  const s = session("s1"), twin = session("s1");
  pane("tN", ""); // no role label yet
  await s.goal("Ship the release.");
  pane("tN", "coordinator");
  s.state.tokens = twin.state.tokens = 310_000;
  const space = join(goalDir(), "space-sp1.json");
  mkdirSync(space); // the record of the space cannot be read or written
  assert.equal(orders([await s.settle()]), 0);
  assert.ok(s.notes.some(note => /\s\/goal\s/.test(note))); // the notice of the missing order names the command that shows the cause
  rmSync(space, { recursive: true });
  // Two turn ends at the same time get one order.
  assert.equal(orders(await Promise.all([s.settle(), twin.settle()])), 1);
  assert.equal(record("Ship the release.").space, "sp1");
});
