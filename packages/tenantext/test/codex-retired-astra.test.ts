import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import type { Provider } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";
import { canonicalCodexProvider, codexModelsForAccount, RETIRED_CODEX_MODELS, withoutRetiredCodexModels } from "../extensions/codex-accounts/openai-codex.ts";

const ids = (models: readonly { id: string }[]) => models.map((model) => model.id);

function fixtureProvider(): Provider {
	const template = canonicalCodexProvider.getModels()[0];
	const models = ["gpt-6-astra", "gpt-6.2-astra", "gpt-6.3-astra", "gpt-6.2-sol"].map((id) => ({ ...template, id }));
	return {
		...canonicalCodexProvider,
		getModels: () => models,
		getAllModels: () => models,
		filterModels: (list) => list,
		filterAllModels: (list) => list,
	};
}

test("the filtered provider hides only the retired models and keeps OAuth and every other member", () => {
	const base = fixtureProvider();
	const before = ids(base.getModels());
	const filtered = withoutRetiredCodexModels(base);
	assert.deepEqual(ids(filtered.getModels()), ["gpt-6.3-astra", "gpt-6.2-sol"]);
	assert.deepEqual(ids(filtered.getAllModels!()), ["gpt-6.3-astra", "gpt-6.2-sol"]);
	assert.deepEqual(ids(filtered.filterModels!(base.getModels(), undefined)), ["gpt-6.3-astra", "gpt-6.2-sol"]);
	assert.deepEqual(ids(filtered.filterAllModels!(base.getModels(), undefined)), ["gpt-6.3-astra", "gpt-6.2-sol"]);
	assert.equal(filtered.id, "openai-codex");
	assert.equal(filtered.auth.oauth, base.auth.oauth);
	assert.equal(filtered.baseUrl, base.baseUrl);
	for (const key of ["refreshModels", "stream", "streamSimple"] as const) assert.equal(typeof filtered[key], typeof base[key]);
	// The original provider list is not mutated: the gateway fallback and clone template still see it.
	assert.deepEqual(ids(base.getModels()), before);
});

test("optional model filters stay undefined when the wrapped provider omits them", () => {
	const stub: Provider = { ...fixtureProvider(), filterModels: undefined, filterAllModels: undefined, getAllModels: undefined };
	const plain = withoutRetiredCodexModels(stub);
	assert.equal(plain.filterModels, undefined);
	assert.equal(plain.filterAllModels, undefined);
	assert.equal(plain.getAllModels, undefined);
});

test("an account provider lists no retired Astra version", () => {
	const listed = ids(codexModelsForAccount("Second"));
	assert.equal(listed.some((id) => RETIRED_CODEX_MODELS.has(id)), false);
	assert.ok(listed.includes("gpt-6.3-astra"));
	assert.ok(listed.includes("gpt-6-luna") && listed.includes("gpt-6-sol"));
});

test("the native replacement hides the retired models from ModelRuntime and keeps OAuth", async (t) => {
	const agentDir = await mkdtemp(join(tmpdir(), "tenantext-retired-astra-"));
	const previous = process.env.PI_CODING_AGENT_DIR;
	process.env.PI_CODING_AGENT_DIR = agentDir;
	t.after(async () => {
		if (previous === undefined) delete process.env.PI_CODING_AGENT_DIR;
		else process.env.PI_CODING_AGENT_DIR = previous;
		await rm(agentDir, { recursive: true, force: true });
	});
	const runtime = await ModelRuntime.create({ modelsPath: null, allowModelNetwork: false });
	runtime.registerNativeProvider(fixtureProvider());
	assert.ok(ids(runtime.getModels("openai-codex")).includes("gpt-6.2-astra"), "the fixture provider starts with the old Astra");
	runtime.registerNativeProvider(withoutRetiredCodexModels(canonicalCodexProvider));
	const listed = ids(runtime.getModels("openai-codex"));
	assert.equal(listed.some((id) => RETIRED_CODEX_MODELS.has(id)), false);
	assert.ok(listed.includes("gpt-6.3-astra") && listed.includes("gpt-6.2-sol"));
	assert.ok(runtime.getProvider("openai-codex")?.auth.oauth, "OAuth login stays");
});
