import assert from "node:assert/strict";
import test from "node:test";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import extension, { ENV } from "../extensions/context-window/index.ts";

test("only the target model gets the lower window, also after a switch back", async () => {
  const previous = process.env[ENV];
  const target = process.env.TENANTEXT_LIMITS_MODEL;
  try {
    process.env.TENANTEXT_LIMITS_MODEL = "first/astra";
    for (const setting of [undefined, "350000", "500000", "600000"]) {
      if (setting === undefined) delete process.env[ENV]; else process.env[ENV] = setting;
      const configured = { provider: "first", id: "astra", contextWindow: 500_000 };
      const ctx = { model: configured, getContextUsage: () => ({ contextWindow: ctx.model.contextWindow }) };
      let thinking = "high";
      const handlers = new Map<string, (event: object, context: typeof ctx) => Promise<void>>();
      extension({
        on: handlers.set.bind(handlers),
        setModel: async (model: typeof configured) => { ctx.model = model; thinking = "low"; return true; },
        getThinkingLevel: () => thinking,
        setThinkingLevel: (level: string) => { thinking = level; },
      } as unknown as ExtensionAPI);
      const expected = setting === "350000" ? 350_000 : 500_000;
      await handlers.get("session_start")?.({}, ctx);
      assert.equal(ctx.getContextUsage().contextWindow, expected);
      assert.equal(thinking, "high");
      if (expected === 500_000) assert.equal(ctx.model, configured);
      for (const other of [{ ...configured, provider: "second" }, { ...configured, id: "other" }]) {
        ctx.model = other;
        await handlers.get("model_select")?.({}, ctx);
        await handlers.get("session_start")?.({ reason: "reload" }, ctx);
        assert.equal(ctx.model, other);
        ctx.model = configured;
        await handlers.get("model_select")?.({}, ctx);
        assert.equal(ctx.getContextUsage().contextWindow, expected);
        assert.equal(thinking, "high");
      }
      assert.equal(configured.contextWindow, 500_000);
    }
  } finally {
    if (previous === undefined) delete process.env[ENV]; else process.env[ENV] = previous;
    if (target === undefined) delete process.env.TENANTEXT_LIMITS_MODEL; else process.env.TENANTEXT_LIMITS_MODEL = target;
  }
});
