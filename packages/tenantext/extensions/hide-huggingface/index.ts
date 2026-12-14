import type { Model, Provider } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export const PROVIDER_ID = "huggingface";

export interface DefaultModelSettings {
  defaultProvider?: string;
  defaultModel?: string;
}

// Native provider replacement with no auth methods and no models.
// Replaces the built-in Hugging Face provider so it does not appear in
// /login, /model, /scoped-models, or `pi --list-models`.
export const HIDDEN_HUGGINGFACE_PROVIDER: Provider = {
  id: PROVIDER_ID,
  name: "Hugging Face",
  auth: {},
  getModels: () => [],
  getAllModels: () => [],
  stream: () => {
    throw new Error("Hugging Face provider is disabled.");
  },
  streamSimple: () => {
    throw new Error("Hugging Face provider is disabled.");
  },
};

export function isHuggingFaceDefault(settings: DefaultModelSettings | undefined): boolean {
  const provider = settings?.defaultProvider?.trim().toLowerCase();
  if (provider) {
    return provider === PROVIDER_ID;
  }
  const model = settings?.defaultModel?.trim().toLowerCase();
  return Boolean(model?.startsWith(`${PROVIDER_ID}/`));
}

export function formatDisabledDefaultNotice(
  settings: DefaultModelSettings | undefined,
  selectedModel: Pick<Model<any>, "provider" | "id"> | undefined,
): string | undefined {
  if (!isHuggingFaceDefault(settings)) {
    return undefined;
  }
  if (selectedModel?.provider === PROVIDER_ID) {
    return undefined;
  }
  if (selectedModel && !(selectedModel.provider === "unknown" && selectedModel.id === "unknown")) {
    return `Hugging Face is disabled in this kit; using ${selectedModel.provider}/${selectedModel.id} instead of the saved default.`;
  }
  return "Hugging Face is disabled in this kit; no fallback model was selected.";
}

export default function hideHuggingFace(pi: ExtensionAPI): void {
  pi.registerProvider(HIDDEN_HUGGINGFACE_PROVIDER);

  let notified = false;
  pi.on("session_start", (event, ctx) => {
    if (notified || event.reason !== "startup") {
      return;
    }
    const notice = formatDisabledDefaultNotice(pi.getSettings(), ctx.model);
    if (!notice) {
      return;
    }
    notified = true;
    if (ctx.hasUI) {
      ctx.ui.notify(notice, "warning");
    } else {
      console.error(notice);
    }
  });
}
