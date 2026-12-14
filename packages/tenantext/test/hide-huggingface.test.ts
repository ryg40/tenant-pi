import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import type { Provider } from "@earendil-works/pi-ai";
import {
  ModelRuntime,
  type ExtensionAPI,
  type ExtensionContext,
  type SessionStartEvent,
} from "@earendil-works/pi-coding-agent";
import extension, { type DefaultModelSettings } from "../extensions/hide-huggingface/index.ts";

type SessionStartHandler = (event: SessionStartEvent, ctx: ExtensionContext) => void | Promise<void>;

function loadExtension(settings: DefaultModelSettings = {}) {
  const registered: Provider[] = [];
  const startHandlers: SessionStartHandler[] = [];
  const pi = {
    registerProvider(providerOrName: Provider | string) {
      assert.equal(typeof providerOrName, "object", "must register a native Provider object");
      registered.push(providerOrName as Provider);
    },
    on(event: string, handler: SessionStartHandler) {
      if (event === "session_start") {
        startHandlers.push(handler);
      }
      return () => {};
    },
    getSettings() {
      return settings;
    },
  } as unknown as ExtensionAPI;

  extension(pi);
  return { registered, startHandlers };
}

async function dispatchSessionStart(
  handlers: SessionStartHandler[],
  event: SessionStartEvent,
  ctx: ExtensionContext,
): Promise<void> {
  for (const handler of handlers) {
    await handler(event, ctx);
  }
}

test("hides huggingface from runtime login list, model lists, and selection while keeping other providers", async (t) => {
  const agentDir = await mkdtemp(join(tmpdir(), "tenantext-hide-hf-"));
  const savedAgentDir = process.env.PI_CODING_AGENT_DIR;
  const savedHf = process.env.HF_TOKEN;
  const savedOpenAi = process.env.OPENAI_API_KEY;
  process.env.PI_CODING_AGENT_DIR = agentDir;
  process.env.HF_TOKEN = "hf-test-marker";
  process.env.OPENAI_API_KEY = "openai-test-marker";
  t.after(async () => {
    if (savedAgentDir === undefined) delete process.env.PI_CODING_AGENT_DIR;
    else process.env.PI_CODING_AGENT_DIR = savedAgentDir;
    if (savedHf === undefined) delete process.env.HF_TOKEN;
    else process.env.HF_TOKEN = savedHf;
    if (savedOpenAi === undefined) delete process.env.OPENAI_API_KEY;
    else process.env.OPENAI_API_KEY = savedOpenAi;
    await rm(agentDir, { recursive: true, force: true });
  });

  const runtime = await ModelRuntime.create({ allowModelNetwork: false });
  const loginIdsBefore = runtime
    .getProviders()
    .filter((p) => Boolean(p.auth.apiKey || p.auth.oauth))
    .map((p) => p.id);
  assert.ok(loginIdsBefore.includes("huggingface"), "built-in huggingface starts in the login list");
  const initialHfModels = runtime.getModels("huggingface");
  assert.ok(initialHfModels.length > 0, "built-in huggingface starts with models");

  const { registered } = loadExtension();
  assert.ok(registered.length > 0, "extension must register at least one native provider");
  for (const provider of registered) {
    runtime.registerNativeProvider(provider);
  }

  const loginIdsAfter = runtime
    .getProviders()
    .filter((p) => Boolean(p.auth.apiKey || p.auth.oauth))
    .map((p) => p.id);
  assert.equal(loginIdsAfter.includes("huggingface"), false);
  assert.equal(loginIdsAfter.includes("openai"), true);

  assert.deepEqual(runtime.getModels("huggingface"), []);
  assert.equal(runtime.getModel("huggingface", initialHfModels[0].id), undefined);
  const available = await runtime.getAvailable();
  assert.equal(available.some((m) => m.provider === "huggingface"), false);
  assert.equal(available.some((m) => m.provider === "openai"), true);
});

test("notifies once at startup when saved settings default to huggingface", async (t) => {
  // Interactive UI with defaultProvider: "huggingface"
  const uiNotices: Array<{ message: string; type?: string }> = [];
  const uiRun = loadExtension({ defaultProvider: "huggingface", defaultModel: "deepseek-ai/DeepSeek-V3" });

  const uiCtx = {
    hasUI: true,
    model: { provider: "openai", id: "gpt-6.2-sol" },
    ui: {
      notify(message: string, type?: string) {
        uiNotices.push({ message, type });
      },
    },
  } as unknown as ExtensionContext;

  await dispatchSessionStart(uiRun.startHandlers, { type: "session_start", reason: "startup" }, uiCtx);
  await dispatchSessionStart(uiRun.startHandlers, { type: "session_start", reason: "startup" }, uiCtx);

  assert.equal(uiNotices.length, 1);
  assert.equal(uiNotices[0].type, "warning");
  assert.match(uiNotices[0].message, /Hugging Face/i);
  assert.match(uiNotices[0].message, /disabled/i);
  assert.ok(uiNotices[0].message.includes("openai/gpt-6.2-sol"));

  // Non-startup session reasons on fresh extension instances produce no notice
  for (const reason of ["reload", "resume"] as const) {
    const nonStartupNotices: string[] = [];
    const run = loadExtension({ defaultProvider: "huggingface", defaultModel: "deepseek-ai/DeepSeek-V3" });
    const ctx = {
      hasUI: true,
      model: { provider: "openai", id: "gpt-6.2-sol" },
      ui: { notify(message: string) { nonStartupNotices.push(message); } },
    } as unknown as ExtensionContext;
    await dispatchSessionStart(run.startHandlers, { type: "session_start", reason }, ctx);
    assert.equal(nonStartupNotices.length, 0);
  }

  // Print mode (no UI) with defaultModel: "huggingface/..."
  const stderrLines: string[] = [];
  const origError = console.error;
  console.error = (...args: unknown[]) => {
    stderrLines.push(args.map(String).join(" "));
  };
  t.after(() => {
    console.error = origError;
  });

  const printRun = loadExtension({ defaultModel: "huggingface/deepseek-ai/DeepSeek-V3" });
  const printCtx = {
    hasUI: false,
    model: { provider: "openai", id: "gpt-6.2-sol" },
    ui: { notify() { assert.fail("should not call ui.notify when hasUI is false"); } },
  } as unknown as ExtensionContext;

  await dispatchSessionStart(printRun.startHandlers, { type: "session_start", reason: "startup" }, printCtx);
  assert.equal(stderrLines.length, 1);
  assert.match(stderrLines[0], /Hugging Face/i);
  assert.ok(stderrLines[0].includes("openai/gpt-6.2-sol"));

  // No fallback model selected (Pi placeholder unknown/unknown)
  const noModelRun = loadExtension({ defaultProvider: "huggingface" });
  const noModelCtx = {
    hasUI: false,
    model: { provider: "unknown", id: "unknown" },
    ui: { notify() { assert.fail("should not call ui.notify when hasUI is false"); } },
  } as unknown as ExtensionContext;
  await dispatchSessionStart(noModelRun.startHandlers, { type: "session_start", reason: "startup" }, noModelCtx);
  assert.equal(stderrLines.length, 2);
  assert.match(stderrLines[1], /no fallback model/i);

  // Non-Hugging Face default produces no notice
  const quietNotices: string[] = [];
  const quietRun = loadExtension({ defaultProvider: "openai", defaultModel: "gpt-6.2-sol" });
  const quietCtx = {
    hasUI: true,
    model: { provider: "openai", id: "gpt-6.2-sol" },
    ui: { notify(message: string) { quietNotices.push(message); } },
  } as unknown as ExtensionContext;
  await dispatchSessionStart(quietRun.startHandlers, { type: "session_start", reason: "startup" }, quietCtx);
  assert.equal(quietNotices.length, 0);

  // Explicit non-Hugging Face provider overrides a huggingface/ model prefix
  const gatewayNotices: string[] = [];
  const gatewayRun = loadExtension({ defaultProvider: "gateway", defaultModel: "huggingface/demo" });
  const gatewayCtx = {
    hasUI: true,
    model: { provider: "gateway", id: "huggingface/demo" },
    ui: { notify(message: string) { gatewayNotices.push(message); } },
  } as unknown as ExtensionContext;
  await dispatchSessionStart(gatewayRun.startHandlers, { type: "session_start", reason: "startup" }, gatewayCtx);
  assert.equal(gatewayNotices.length, 0);
});
