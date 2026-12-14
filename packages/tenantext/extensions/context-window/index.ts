import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

export const ENV = "TENANTEXT_CONTEXT_WINDOW";

export default function contextWindow(pi: ExtensionAPI): void {
  const target = process.env.TENANTEXT_LIMITS_MODEL;
  if (!target) return;
  const value = process.env[ENV]?.trim();
  if (!value || !/^\d+$/.test(value)) return;
  const limit = Number(value);
  if (!Number.isSafeInteger(limit) || limit <= 0) return;

  const apply = async (_event: unknown, ctx: ExtensionContext) => {
    const model = ctx.model;
    if (!model || `${model.provider}/${model.id}` !== target || !(limit < model.contextWindow)) return;

    // Keep the registry model intact. Pi reapplies the default thinking level on setModel.
    const thinking = pi.getThinkingLevel();
    if (await pi.setModel({ ...model, contextWindow: limit })) pi.setThinkingLevel(thinking);
  };
  pi.on("session_start", apply);
  pi.on("model_select", apply);
  // Selecting the same ID restores the registry window without a model_select event.
  pi.on("before_agent_start", apply);
}
