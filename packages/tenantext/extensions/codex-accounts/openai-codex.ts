import { readStoredCredential } from "@earendil-works/pi-coding-agent";
import type { OAuthCredentials } from "@earendil-works/pi-ai/oauth";
import { builtinProviders } from "@earendil-works/pi-ai/providers/all";
import type { Provider } from "@earendil-works/pi-ai";
import { PRIMARY_CODEX_PROVIDER } from "./settings.ts";

const foundCodexProvider = builtinProviders().find(({ id }) => id === PRIMARY_CODEX_PROVIDER);
const foundCodexOAuth = foundCodexProvider?.auth.oauth;

if (!foundCodexProvider || !foundCodexOAuth) {
	throw new Error("The installed pi-ai OpenAI Codex provider does not expose OAuth");
}

export const canonicalCodexProvider = foundCodexProvider;
export const canonicalCodexOAuth = foundCodexOAuth;
export type StoredOAuthCredential = OAuthCredentials & { type?: string; accountId?: string };

export function storedCodexCredential(provider: string): StoredOAuthCredential | undefined {
	const credential = readStoredCredential(provider) as StoredOAuthCredential | undefined;
	return credential?.type === "oauth" ? credential : undefined;
}

// Older Astra versions that the kit hides: only gpt-6.3-astra stays (owner, 2026-12-11).
// The full catalog still holds them, so the clone template below and the gateway fallback keep working.
export const RETIRED_CODEX_MODELS: ReadonlySet<string> = new Set(["gpt-6-astra", "gpt-6.2-astra"]);

function current<T extends { id: string }>(models: readonly T[]): T[] {
	return models.filter((model) => !RETIRED_CODEX_MODELS.has(model.id));
}

/**
 * The built-in Codex provider without the retired models. Every other member is the original, bound to it,
 * so OAuth login, refresh, the model refresh and the streams stay those of Pi.
 */
export function withoutRetiredCodexModels(provider: Provider): Provider {
	const bound = Object.fromEntries(Object.entries(provider).map(([key, value]) =>
		[key, typeof value === "function" ? value.bind(provider) : value])) as unknown as Provider;
	return {
		...bound,
		getModels: () => current(provider.getModels()),
		...(provider.getAllModels ? { getAllModels: () => current(provider.getAllModels!()) } : {}),
		...(provider.filterModels ? { filterModels: (models, credential) => current(provider.filterModels!(models, credential)) } : {}),
		...(provider.filterAllModels ? { filterAllModels: (models, credential) => current(provider.filterAllModels!(models, credential)) } : {}),
	} as Provider;
}

export function codexModelsForAccount(label: string) {
	const canonical = canonicalCodexProvider.getModels();
	const astra = canonical.find((model) => model.id === "gpt-6-astra");
	if (!astra) throw new Error("The installed Pi Codex catalog does not expose GPT-6 Astra");
	const added = ["luna", "sol"]
		.filter((variant) => !canonical.some((model) => model.id === `gpt-6-${variant}`))
		.map((variant) => ({ ...structuredClone(astra), id: `gpt-6-${variant}`, name: `GPT-6 ${variant.charAt(0).toUpperCase()}${variant.slice(1)}`,
			cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 } }));
	return current([...canonical, ...added]).map((model) => {
		const { provider: _provider, ...config } = model;
		return { ...config, name: `${model.name} (${label})` };
	});
}
