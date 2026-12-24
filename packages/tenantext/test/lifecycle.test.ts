import assert from "node:assert/strict";
import { chmod, mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import test from "node:test";
import {
  createAgentSession, DefaultResourceLoader, formatSkillsForPrompt, ModelRuntime, SessionManager, SettingsManager,
  type BeforeAgentStartEvent, type ExtensionAPI, type ExtensionContext, type ExtensionFactory, type Skill,
} from "@earendil-works/pi-coding-agent";
import { getModel } from "@earendil-works/pi-ai/compat";
import { createAssistantMessageEventStream, getCurrentSystemPrompt } from "@earendil-works/pi-ai";
import { registerBashMode } from "../extensions/command-rules/bash-mode.ts";
import { scriptRule } from "../shared/bash-mode-rules.mjs";
import tenantext from "../src/index.ts";
import { estimateContextFilesChars, type PromptOptionsLike } from "../src/report.ts";
import { RULES_BLOCK, estimateTokensFromText } from "../src/rules.ts";

async function fixture(t: test.TestContext, basePrompt = "BASE", options: PromptOptionsLike = {}) {
  const dir = await mkdtemp(join(tmpdir(), "tenantext-lifecycle-"));
  const previous = process.env.PI_CODING_AGENT_DIR;
  const previousNoJob = process.env.SERVR_TRAVELR_NO_JOB;
  process.env.PI_CODING_AGENT_DIR = dir;
  process.env.SERVR_TRAVELR_NO_JOB = "1";
  t.after(async () => {
    if (previous === undefined) delete process.env.PI_CODING_AGENT_DIR;
    else process.env.PI_CODING_AGENT_DIR = previous;
    if (previousNoJob === undefined) delete process.env.SERVR_TRAVELR_NO_JOB;
    else process.env.SERVR_TRAVELR_NO_JOB = previousNoJob;
    await rm(dir, { recursive: true, force: true });
  });
  const handlers = new Map<string, (event: any, ctx: any) => any>();
  const commands = new Map<string, { handler: (args: string, ctx: any) => any }>();
  const notes: Array<{ title: string; body: string }> = [];
  const notifications: string[] = [];
  tenantext({
    on(name: string, handler: any) { handlers.set(name, handler); return () => handlers.delete(name); },
    registerCommand(name: string, command: any) { commands.set(name, command); },
    registerEntryRenderer() {},
    appendEntry(_name: string, data: { title: string; body: string }) { notes.push(data); },
  } as unknown as ExtensionAPI);
  let currentPrompt = basePrompt;
  const ctx = {
    isIdle: () => false,
    getSystemPrompt: () => currentPrompt,
    getSystemPromptOptions: () => options,
    getContextUsage: () => undefined,
    sessionManager: { getBranch: () => [] },
    ui: { notify: (message: string) => notifications.push(message), setStatus() {} },
  } as unknown as ExtensionContext;
  await handlers.get("session_start")!({}, ctx);
  return { dir, handlers, commands, notes, notifications, ctx,
    setSystemPrompt(prompt: string) { currentPrompt = prompt; },
  };
}

function startEvent(messageType: "user" | "custom"): BeforeAgentStartEvent {
  const base = {
    type: "before_agent_start" as const,
    systemPrompt: "BASE\n\nSTATIC MEMORY",
    systemPromptOptions: {} as BeforeAgentStartEvent["systemPromptOptions"],
  };
  return messageType === "user"
    ? { ...base, messageType, prompt: "project conventions" }
    : { ...base, messageType, message: {
      role: "custom", customType: "background-completion", content: "background job completed", display: true, timestamp: 1,
    } };
}

for (const messageType of ["user", "custom"] as const) {
  test(`the actual handler preserves static rules and prompt order for ${messageType} turns`, async (t) => {
    const f = await fixture(t);
    const event = startEvent(messageType);
    const result = await f.handlers.get("before_agent_start")!(event, f.ctx);
    assert.deepEqual(result, { systemPrompt: `${RULES_BLOCK}\n\n${event.systemPrompt}` });
    assert.equal(event.systemPrompt, "BASE\n\nSTATIC MEMORY", "the incoming prompt stays unchanged");
    await f.commands.get("tenantext")!.handler("off", f.ctx);
    assert.equal(await f.handlers.get("before_agent_start")!(event, f.ctx), undefined);
    await f.commands.get("tenantext")!.handler("on", f.ctx);
    assert.deepEqual(await f.handlers.get("before_agent_start")!(event, f.ctx), result);
  });
}

test("custom before_agent_start injects rules without treating a completion as human input", async (t) => {
  const f = await fixture(t);
  assert.ok(await f.handlers.get("before_agent_start")!(startEvent("custom"), f.ctx));
  await f.handlers.get("agent_start")!({}, f.ctx);
  await f.handlers.get("before_provider_request")!({}, f.ctx);
  assert.deepEqual(f.notes.map((note) => note.title), [
    "tenantext guard: unverified run", "tenantext guard: request before human prompt",
  ]);
  assert.equal(f.notifications.length, 2);
  assert.deepEqual(await f.handlers.get("input")!({ source: "extension", text: "queued extension prompt" }, f.ctx), { action: "handled" });
  assert.deepEqual(await f.handlers.get("input")!({ source: "interactive", text: "human prompt" }, f.ctx), { action: "continue" });
  const count = f.notes.length;
  await f.handlers.get("before_agent_start")!(startEvent("user"), f.ctx);
  await f.handlers.get("agent_start")!({}, f.ctx);
  await f.handlers.get("before_provider_request")!({}, f.ctx);
  assert.equal(f.notes.length, count, "the human prompt clears the audit condition, not the custom lifecycle event");
});

const reportSkills: Skill[] = [{
  name: "fixture", description: "Read the fixture", filePath: "/fixture/SKILL.md",
  baseDir: "/fixture", sourceInfo: { path: "/fixture/SKILL.md", source: "fixture", scope: "temporary", origin: "top-level" },
  disableModelInvocation: false,
}];
const reportOptions = {
  selectedTools: ["read"], skills: reportSkills,
  contextFiles: [{ path: "/fixture/AGENTS.md", content: "fixture context" }],
  appendSystemPrompt: "fixture appendix", promptGuidelines: ["fixture guideline"],
};
const baseChars = 4000;
const reportBase = "b".repeat(baseChars);
const extensionAddition = "\n\n" + "e".repeat(198);
const expectedCore = estimateTokensFromText("x".repeat(baseChars
  - formatSkillsForPrompt(reportSkills).length
  - estimateContextFilesChars(reportOptions.contextFiles)
  - reportOptions.appendSystemPrompt.length
  - reportOptions.promptGuidelines.reduce((n, rule) => n + rule.length + 3, 0)));

async function report(f: Awaited<ReturnType<typeof fixture>>) {
  await f.commands.get("tenantext")!.handler("context", f.ctx);
  return f.notes.at(-1)!.body;
}

function assertReport(body: string, hasTurn: boolean) {
  assert.ok(body.includes(`| Core prompt + tool guidance | ${expectedCore.toLocaleString("en-US")} |`), body);
  if (hasTurn) assert.ok(body.includes("| Other extensions (last turn) | 50 |"), body);
  else assert.ok(!body.includes("Other extensions (last turn)"), body);
  const total = expectedCore + estimateTokensFromText(formatSkillsForPrompt(reportSkills))
    + estimateTokensFromText("x".repeat(estimateContextFilesChars(reportOptions.contextFiles)))
    + estimateTokensFromText(reportOptions.appendSystemPrompt)
    + estimateTokensFromText("x".repeat(reportOptions.promptGuidelines.reduce((n, rule) => n + rule.length + 3, 0)))
    + estimateTokensFromText(RULES_BLOCK) + (hasTurn ? 50 : 0);
  assert.ok(body.includes(`| **System prompt total** | **${total.toLocaleString("en-US")}** |`), body);
}

async function startReportedTurn(f: Awaited<ReturnType<typeof fixture>>, messageType: "user" | "custom") {
  const event = { ...startEvent(messageType), systemPrompt: reportBase + extensionAddition };
  // Pi replaces this getter only on the turn context; the session getter still reads the base.
  const turnCtx = { ...f.ctx, getSystemPrompt: () => event.systemPrompt };
  const result = await f.handlers.get("before_agent_start")!(event, turnCtx);
  assert.equal(result.systemPrompt, `${RULES_BLOCK}\n\n${event.systemPrompt}`);
  f.setSystemPrompt(result.systemPrompt);
}

test("custom-first context report keeps the base separate from earlier extension additions", async (t) => {
  const f = await fixture(t, "before resource discovery", reportOptions);
  f.setSystemPrompt(reportBase);
  await startReportedTurn(f, "custom");
  assertReport(await report(f), true);
  await f.handlers.get("input")!({ source: "interactive", text: "first user prompt" }, f.ctx);
  assertReport(await report(f), true);
  await startReportedTurn(f, "user");
  assertReport(await report(f), true);
});

test("user-first context report snapshots resources rather than a later chained prompt", async (t) => {
  const f = await fixture(t, "before resource discovery", reportOptions);
  f.setSystemPrompt(reportBase);
  await f.handlers.get("input")!({ source: "interactive", text: "first user prompt" }, f.ctx);
  assertReport(await report(f), false);
  await startReportedTurn(f, "user");
  assertReport(await report(f), true);
});

/** A real Pi session with these extensions. `prompts` collects the system prompt that each model request carries. */
async function realSession(t: test.TestContext, f: Awaited<ReturnType<typeof fixture>>, extensionFactories: ExtensionFactory[], tools: string[] = []) {
  t.mock.method(globalThis, "fetch", () => assert.fail("no real network request is allowed"));
  const settingsManager = SettingsManager.inMemory({
    compaction: { enabled: false }, retry: { enabled: false }, cacheWarming: "off",
  });
  const resourceLoader = new DefaultResourceLoader({
    cwd: f.dir, agentDir: f.dir, settingsManager, systemPrompt: reportBase,
    noExtensions: true, noSkills: true, noThemes: true, noPromptTemplates: true, noContextFiles: true,
    extensionFactories,
  });
  await resourceLoader.reload();
  assert.deepEqual(resourceLoader.getExtensions().errors, []);
  const modelRuntime = await ModelRuntime.create({ authPath: join(f.dir, "auth.json"), modelsPath: null, refreshOnCreate: false });
  t.mock.method(modelRuntime, "hasConfiguredAuth", () => true);
  t.mock.method(modelRuntime, "streamSimple", () => assert.fail("no real model request is allowed"));
  const { session } = await createAgentSession({
    cwd: f.dir, agentDir: f.dir, modelRuntime, resourceLoader, settingsManager,
    model: getModel("anthropic", "claude-sonnet-4-6"), thinkingLevel: "off",
    tools, sessionManager: SessionManager.inMemory(f.dir),
  });
  t.after(() => session.dispose());
  const prompts: string[] = [];
  session.agent.streamFunction = async (model, context) => {
    prompts.push(getCurrentSystemPrompt(context.messages) ?? "");
    const message = {
      role: "assistant" as const, content: [{ type: "text" as const, text: "offline reply" }],
      api: model.api, provider: model.provider, model: model.id, stopReason: "stop" as const, timestamp: Date.now(),
      usage: { input: 1, output: 1, cacheRead: 0, cacheWrite: 0, totalTokens: 2,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
    };
    const stream = createAssistantMessageEventStream();
    stream.push({ type: "done", reason: "stop", message });
    stream.end(message);
    return stream;
  };
  await session.bindExtensions({ onError: (error) => assert.fail(JSON.stringify(error)) });
  const checkReport = async (base: string, extensionTokens: number) => {
    await session.prompt("/tenantext context");
    const note = session.sessionManager.getEntries().reverse().find((entry) => entry.type === "custom" && entry.customType === "tenantext-note");
    assert.ok(note?.type === "custom");
    const body = (note.data as { body: string }).body;
    assert.ok(body.includes(`| Core prompt + tool guidance | ${estimateTokensFromText(base).toLocaleString("en-US")} |`), body);
    assert.ok(body.includes(`| Other extensions (last turn) | ${extensionTokens} |`), body);
  };
  return { session, prompts, checkReport };
}

/** An extension that returns a whole prompt, as openviking-pi does. */
const wholePrompt: ExtensionFactory = (pi) => {
  pi.on("before_agent_start", (event) => ({ systemPrompt: event.systemPrompt + extensionAddition }));
};

for (const messageType of ["custom", "user"] as const) {
  test(`real Pi runner preserves the base report when ${messageType} starts first`, async (t) => {
    const f = await fixture(t);
    const { session, prompts, checkReport } = await realSession(t, f, [wholePrompt, tenantext]);
    const base = session.systemPrompt;
    if (messageType === "custom") {
      await session.sendCustomMessage({ customType: "background-completion", content: "done", display: true }, { triggerTurn: true });
      await checkReport(base, 50);
    }
    await session.prompt("first user prompt");
    await checkReport(base, 50);
    assert.deepEqual(prompts, prompts.map(() => `${RULES_BLOCK}\n\n${base}${extensionAddition}`));
    assert.equal(prompts.length, messageType === "custom" ? 2 : 1);
  });
}

const count = (text: string, part: string) => text.split(part).length - 1;
for (const [name, factories, bashMode, forced] of [
  ["tenantext runs before bash-mode", [tenantext, registerBashMode], true, false],
  ["tenantext runs before an extension that returns a whole prompt", [tenantext, wholePrompt], false, true],
  ["tenantext runs after an extension that returns a whole prompt", [wholePrompt, tenantext], false, true],
] as [string, ExtensionFactory[], boolean, boolean][]) {
  test(`real Pi runner sends the rule block one time, and not after off: ${name}`, async (t) => {
    const f = await fixture(t);
    const { session, prompts, checkReport } = await realSession(t, f, factories, ["read", "bash"]);
    const base = session.systemPrompt;
    if (bashMode) await session.prompt("/bash-mode on");
    await session.prompt("first");
    await session.prompt("second");
    if (!forced) await checkReport(base, 0);
    await session.prompt("/tenantext off");
    await session.prompt("third");
    assert.deepEqual(prompts.map((prompt) => count(prompt, RULES_BLOCK)), [1, 1, 0]);
    for (const prompt of prompts) {
      assert.equal(count(prompt, reportBase), 1);
      assert.equal(count(prompt, scriptRule()), bashMode ? 1 : 0);
      assert.equal(count(prompt, extensionAddition), forced ? 1 : 0);
    }
  });
}

test("session_start travelr launcher respects SERVR_TRAVELR_NO_JOB", async (t) => {
  const f = await fixture(t);
  const binDir = join(f.dir, "bin");
  const logFile = join(f.dir, "servr-calls.log");
  await mkdir(binDir, { recursive: true });
  const fakeServr = join(binDir, "servr");
  await writeFile(fakeServr, "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$TRAVELR_TEST_SERVR_LOG\"\n", "utf8");
  await chmod(fakeServr, 0o755);

  const prevPath = process.env.PATH;
  const prevNoJob = process.env.SERVR_TRAVELR_NO_JOB;
  const prevLog = process.env.TRAVELR_TEST_SERVR_LOG;
  process.env.PATH = prevPath ? `${binDir}${delimiter}${prevPath}` : binDir;
  process.env.TRAVELR_TEST_SERVR_LOG = logFile;
  t.after(() => {
    if (prevPath === undefined) delete process.env.PATH;
    else process.env.PATH = prevPath;
    if (prevNoJob === undefined) delete process.env.SERVR_TRAVELR_NO_JOB;
    else process.env.SERVR_TRAVELR_NO_JOB = prevNoJob;
    if (prevLog === undefined) delete process.env.TRAVELR_TEST_SERVR_LOG;
    else process.env.TRAVELR_TEST_SERVR_LOG = prevLog;
  });

  const startCtx = {
    ...f.ctx,
    cwd: f.dir,
    sessionManager: {
      getBranch: () => [],
      getSessionId: () => "sess-1",
      getSessionFile: () => undefined,
    },
  };

  // With SERVR_TRAVELR_NO_JOB=1, startup spawns nothing.
  process.env.SERVR_TRAVELR_NO_JOB = "1";
  await f.handlers.get("session_start")!({ reason: "startup" }, startCtx);
  await new Promise((resolve) => setTimeout(resolve, 150));
  await assert.rejects(readFile(logFile, "utf8"), { code: "ENOENT" });

  // Without SERVR_TRAVELR_NO_JOB, startup spawns the stand-in with `travelr job --harness pi`.
  delete process.env.SERVR_TRAVELR_NO_JOB;
  await f.handlers.get("session_start")!({ reason: "startup" }, startCtx);
  let logged = "";
  const deadline = Date.now() + 5000;
  while (Date.now() < deadline) {
    try {
      logged = await readFile(logFile, "utf8");
      if (logged.trim()) break;
    } catch {
      // Wait for the detached child to write the log.
    }
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
  const lines = logged.trim().split("\n").filter(Boolean);
  assert.equal(lines.length, 1, logged);
  assert.equal(lines[0], `travelr job --harness pi --cwd ${f.dir} --session sess-1`);
});
