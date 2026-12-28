// Tests of the OpenViking hook adapters for agy that need no OpenViking plugin and no network.
// Run: node --test 'tests/*.test.mjs'
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdir, mkdtemp, readFile, readdir, rm, utimes, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import {
	loadHookConfig,
	COMMIT_MISS_LIMIT, REQUIRED_PLUGIN_MODULES, filteredState, loadPlugin, parseTranscript, pluginModuleDir,
	pluginRoot, stepsToTurns, sweepIdleCommits, withStateLock, writeState,
} from "../hooks/openviking-lib.mjs";
import { applyInputFilters, compileInputFilters } from "../../openviking-pi/shared/input-filters.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const hooks = join(here, "..", "hooks");
const fixture = join(here, "fixtures", "agy-transcript.jsonl");

function runHook(name, stdin, env = {}) {
	return new Promise((resolve) => {
		const child = execFile("node", [join(hooks, name)], { env: { ...process.env, ...env }, timeout: 30000 },
			(error, stdout, stderr) => resolve({ code: error ? error.code ?? 1 : 0, stdout, stderr }));
		child.stdin.end(stdin);
	});
}

test("transcript conversion keeps the user text and the final assistant text of each turn, in order", async () => {
	const turns = stepsToTurns(parseTranscript(await readFile(fixture, "utf8")));
	assert.deepEqual(
		turns.map(({ user, assistant }) => ({ user, assistant })),
		[
			{
				user: '<hc from="pane-1 coordinator">First prompt: please check the hook.</hc>',
				assistant: "The hook works: it blocked the command.",
			},
			{
				user: "Second prompt: what is in my memory about Herdr?",
				assistant: "Herdr worker panes default to Claude Opus with medium thinking.",
			},
			{ user: "Third prompt, still running.", assistant: null },
		],
	);
});

// A complete plugin of the installer: the MCP proxy and the hook modules (write_plugin_dir in tests/test_kit_agy.py).
async function writeFakePlugin(root, relDir, { tag = "fake", omit = [], proxy = true } = {}) {
	if (proxy) {
		await mkdir(join(root, "servers"), { recursive: true });
		await writeFile(join(root, "servers", "mcp-proxy.mjs"), "// fake proxy\n");
	}
	const dir = join(root, relDir);
	await mkdir(dir, { recursive: true });
	const modules = {
		"agent-hook-runtime.mjs": `export const layoutTag = ${JSON.stringify(tag)}; export function loadAgentHookConfig() { return {}; }\n`,
		"session-model.mjs": `export function deriveHarnessSessionId(prefix, id) { return prefix + id; }\nexport function isBypassed() { return false; }\n`,
		"capture-utils.mjs": `export function isCaptureEnabled() { return true; }\nexport function shapeCaptureParts(parts) { return { parts }; }\n`,
		"input-filters.mjs": `export function compileInputFilters() { return { rules: [] }; }\nexport function applyInputFilters(text) { return { dropped: false, text }; }\n`,
		"pending-queue.mjs": `export async function replayPending() { return { replayed: 0, failed: 0 }; }\n`,
	};
	for (const name of [...REQUIRED_PLUGIN_MODULES, "pending-queue.mjs"]) {
		if (omit.includes(name)) continue;
		await writeFile(join(dir, name), modules[name]);
	}
}

async function writeMarketplace(home, marketDir, pluginRelPath, { sourceType = "directory" } = {}) {
	const pluginsDir = join(home, ".claude", "plugins");
	await mkdir(pluginsDir, { recursive: true });
	const source = sourceType === "directory"
		? { source: "directory", path: marketDir }
		: { source: sourceType, repo: "example/openviking" };
	await writeFile(join(pluginsDir, "known_marketplaces.json"), JSON.stringify({
		openviking: { source, installLocation: marketDir },
	}, null, 2));
	await mkdir(join(marketDir, ".claude-plugin"), { recursive: true });
	await writeFile(join(marketDir, ".claude-plugin", "marketplace.json"), JSON.stringify({
		name: "openviking",
		plugins: [{ name: "openviking-memory", source: pluginRelPath }],
	}, null, 2));
}

test("each OpenViking hook fails open and logs to stderr when the plugin folder is gone or incomplete", async () => {
	const home = await mkdtemp(join(tmpdir(), "agy-ov-test-"));
	const input = JSON.stringify({
		conversationId: "conversation-1", cwd: home, lastUserInput: "a prompt", invocationNum: 0,
		transcriptPath: join(home, "transcript.jsonl"),
	});
	try {
		// Broken 0.4.5 cache missing agent-hook-runtime.mjs and input-filters.mjs.
		const brokenCache = join(home, ".claude", "plugins", "cache", "openviking", "openviking-memory", "0.4.5");
		await writeFakePlugin(brokenCache, join("scripts", "shared"), {
			omit: ["agent-hook-runtime.mjs", "input-filters.mjs"],
		});
		for (const extraEnv of [{ AGY_OV_PLUGIN_ROOT: join(home, "no-plugin") }, { AGY_OV_PLUGIN_ROOT: "" }]) {
			for (const name of ["openviking-capture.mjs", "openviking-session-start.mjs", "openviking-prompt-recall.mjs"]) {
				const { code, stdout, stderr } = await runHook(name, input, {
					HOME: home, AGY_OV_STATE_DIR: join(home, "state"), ...extraEnv,
				});
				assert.equal(code, 0, `${name}: ${stderr}`);
				assert.match(stderr, /\[agy-openviking\]/, `${name}: expected stderr diagnostic`);
				const output = JSON.parse(stdout);
				assert.ok(output && typeof output === "object" && !Array.isArray(output), name);
			}
		}
	} finally {
		await rm(home, { recursive: true, force: true });
	}
});

test("loadPlugin loads both 1.x (lib/) and legacy 0.x (scripts/shared/) plugin layouts", async () => {
	const home = await mkdtemp(join(tmpdir(), "agy-ov-layouts-"));
	try {
		const v1 = join(home, "plugin-1x");
		const v0 = join(home, "plugin-0x");
		const mixed = join(home, "plugin-mixed");
		await writeFakePlugin(v1, "lib", { tag: "v1-lib" });
		await writeFakePlugin(v0, join("scripts", "shared"), { tag: "v0-shared" });
		// Incomplete lib/ with complete scripts/shared/ falls back to scripts/shared/.
		await writeFakePlugin(mixed, "lib", { tag: "bad-lib", omit: ["input-filters.mjs"] });
		await writeFakePlugin(mixed, join("scripts", "shared"), { tag: "good-shared" });

		const loadedV1 = await loadPlugin({ env: { AGY_OV_PLUGIN_ROOT: v1 }, home });
		assert.equal(loadedV1.root, v1);
		assert.equal(loadedV1.moduleDir, join(v1, "lib"));
		assert.equal(loadedV1.layoutTag, "v1-lib");
		assert.equal(typeof loadedV1.replayPending, "function");

		const loadedV0 = await loadPlugin({ env: { AGY_OV_PLUGIN_ROOT: v0 }, home });
		assert.equal(loadedV0.root, v0);
		assert.equal(loadedV0.moduleDir, join(v0, "scripts", "shared"));
		assert.equal(loadedV0.layoutTag, "v0-shared");
		assert.equal(typeof loadedV0.compileInputFilters, "function");

		const loadedMixed = await loadPlugin({ env: { AGY_OV_PLUGIN_ROOT: mixed }, home });
		assert.equal(loadedMixed.moduleDir, join(mixed, "scripts", "shared"));
		assert.equal(loadedMixed.layoutTag, "good-shared");
	} finally {
		await rm(home, { recursive: true, force: true });
	}
});

test("pluginRoot follows priority: AGY_OV_PLUGIN_ROOT, marketplace directory source, then newest complete cache", async () => {
	const home = await mkdtemp(join(tmpdir(), "agy-ov-priority-"));
	try {
		const cacheBase = join(home, ".claude", "plugins", "cache", "openviking", "openviking-memory");
		const cache045 = join(cacheBase, "0.4.5");
		const cache090 = join(cacheBase, "0.9.0");
		const cache102 = join(cacheBase, "1.0.2");
		const cache1010 = join(cacheBase, "1.0.10");
		const marketDir = join(home, "openviking-examples");
		const marketPlugin = join(marketDir, "agent-hook-plugin");
		const overrideDir = join(home, "override-plugin");

		await writeFakePlugin(cache045, join("scripts", "shared"), {
			omit: ["agent-hook-runtime.mjs", "input-filters.mjs"],
		});
		await writeFakePlugin(cache090, join("scripts", "shared"), { tag: "cache-090" });
		await writeFakePlugin(cache102, "lib", { tag: "cache-102" });
		await writeFakePlugin(cache1010, "lib", { omit: ["input-filters.mjs"] });
		await writeFakePlugin(marketPlugin, "lib", { tag: "market-104" });
		await writeFakePlugin(overrideDir, "lib", { tag: "override" });
		await writeMarketplace(home, marketDir, "./agent-hook-plugin");

		// 1. AGY_OV_PLUGIN_ROOT wins when set and complete.
		assert.equal(await pluginRoot({ env: { AGY_OV_PLUGIN_ROOT: overrideDir }, home }), overrideDir);

		// 2. Without override, the in-place directory marketplace wins over cache.
		assert.equal(await pluginRoot({ env: {}, home }), marketPlugin);

		// 2b. Non-directory marketplace source is ignored in favor of newest complete cache (skipping incomplete 1.0.10).
		await writeMarketplace(home, marketDir, "./agent-hook-plugin", { sourceType: "github" });
		assert.equal(await pluginRoot({ env: {}, home }), cache102);

		// 2c. Directory marketplace whose plugin lacks a required module is skipped in favor of newest complete cache.
		await writeMarketplace(home, marketDir, "./agent-hook-plugin", { sourceType: "directory" });
		await rm(join(marketPlugin, "lib", "agent-hook-runtime.mjs"));
		assert.equal(await pluginRoot({ env: {}, home }), cache102);

		// 3. Removing 1.0.2 falls back to complete legacy 0.9.0 (scripts/shared/), skipping incomplete 1.0.10 and 0.4.5.
		await rm(cache102, { recursive: true, force: true });
		assert.equal(await pluginRoot({ env: {}, home }), cache090);

		// Non-cache installPath in installed_plugins.json is honored before cache when marketplace is incomplete.
		const installedInPlace = join(home, "installed-in-place");
		await writeFakePlugin(installedInPlace, "lib", { tag: "installed-in-place" });
		await writeFile(join(home, ".claude", "plugins", "installed_plugins.json"), JSON.stringify({
			version: 2,
			plugins: {
				"openviking-memory@openviking": [{ scope: "user", installPath: installedInPlace, version: "1.0.4" }],
			},
		}, null, 2));
		assert.equal(await pluginRoot({ env: {}, home }), installedInPlace);
	} finally {
		await rm(home, { recursive: true, force: true });
	}
});

test("pluginRoot and loadPlugin reject loudly when no folder holds all required modules or override is incomplete", async () => {
	const home = await mkdtemp(join(tmpdir(), "agy-ov-fail-"));
	try {
		// Empty home.
		await assert.rejects(() => pluginRoot({ env: {}, home }), /no complete OpenViking plugin found/);

		// Only an incomplete 0.4.5 cache folder.
		const cache045 = join(home, ".claude", "plugins", "cache", "openviking", "openviking-memory", "0.4.5");
		await writeFakePlugin(cache045, join("scripts", "shared"), {
			omit: ["agent-hook-runtime.mjs", "input-filters.mjs"],
		});
		assert.equal(await pluginModuleDir(cache045), null);
		await assert.rejects(() => pluginRoot({ env: {}, home }), /0\.4\.5/);
		await assert.rejects(() => loadPlugin({ env: {}, home }), /no complete OpenViking plugin found/);

		// A newer folder without the MCP proxy is skipped, as the installer skips it. No pending queue is no defect.
		const cacheBase = dirname(cache045);
		const noQueue = join(cacheBase, "1.0.0");
		await writeFakePlugin(noQueue, "lib", { tag: "no-queue", omit: ["pending-queue.mjs"] });
		await writeFakePlugin(join(cacheBase, "1.1.0"), "lib", { proxy: false });
		const loaded = await loadPlugin({ env: {}, home });
		assert.deepEqual([loaded.root, loaded.layoutTag, loaded.replayPending], [noQueue, "no-queue", undefined]);
		await assert.rejects(() => pluginRoot({ env: { AGY_OV_PLUGIN_ROOT: join(cacheBase, "1.1.0") }, home }), /mcp-proxy\.mjs/);

		// Valid cache exists, but explicit AGY_OV_PLUGIN_ROOT is incomplete: must fail loudly without fallback.
		const cache104 = join(home, ".claude", "plugins", "cache", "openviking", "openviking-memory", "1.0.4");
		await writeFakePlugin(cache104, "lib");
		const brokenOverride = join(home, "broken-override");
		await writeFakePlugin(brokenOverride, "lib", { omit: ["input-filters.mjs"] });
		await assert.rejects(
			() => pluginRoot({ env: { AGY_OV_PLUGIN_ROOT: brokenOverride }, home }),
			/AGY_OV_PLUGIN_ROOT.*input-filters\.mjs/,
		);
	} finally {
		await rm(home, { recursive: true, force: true });
	}
});

test("the commit sweep commits each sent batch once, never the current, a locked or an empty conversation, and deletes only old settled state", async () => {
	const home = await mkdtemp(join(tmpdir(), "agy-ov-sweep-"));
	const env = { AGY_OV_STATE_DIR: join(home, "state"), OPENVIKING_PENDING_DIR: join(home, "pending"), AGY_OV_DRY_RUN: undefined };
	const saved = Object.fromEntries(Object.keys(env).map((key) => [key, process.env[key]]));
	const setEnv = (values) => {
		for (const [key, value] of Object.entries(values)) {
			if (value === undefined) delete process.env[key];
			else process.env[key] = value;
		}
	};
	const calls = [];
	const plugin = {
		deriveHarnessSessionId: (prefix, id) => `${prefix}${id}`,
		makeAgentFetchJSON: () => ({ fetchJSON: async () => ({}) }),
		replayPending: async () => ({}),
		commitAgentSession: async (_fetchJSON, sessionId) => {
			calls.push(sessionId);
			if (sessionId === "agy-missing") return { ok: false, status: 404 };
			// A retryable failure that could not be queued: the batch stays due.
			if (sessionId === "agy-stuck") return { ok: false, pendingEnqueueFailed: true };
			return { ok: true };
		},
	};
	const sent = { lastUserStep: 3, sentStep: 3 };
	const committed = { ...sent, committedStep: 3 };
	const transcript = (name) => join(home, "transcripts", `${name}.jsonl`);
	// Each state file, by conversation id.
	const files = {
		due: sent,
		current: sent,
		missing: sent,
		locked: sent,
		"sent-nothing": filteredState({}, 5),
		"filtered-after-send": filteredState(sent, 5),
		"filtered-after-commit": filteredState(committed, 5),
		young: { ...committed, transcriptPath: transcript("young") },
		old: { ...committed, transcriptPath: transcript("old") },
		// No recorded transcript: the activity of the conversation is unknown.
		"old-no-transcript": committed,
		// A write of its session is still in the pending queue.
		"old-queued": { ...committed, transcriptPath: transcript("old-queued") },
		stuck: { ...sent, transcriptPath: transcript("stuck") },
	};
	// The time since the last activity of each state file and its transcript: one hour (idle for the sweep), or 15 days.
	const hour = 60 * 60 * 1000;
	const ages = Object.fromEntries(["old", "old-no-transcript", "old-queued", "stuck"].map((name) => [name, 15 * 24 * hour]));
	const idle = async () => {
		for (const [name, state] of Object.entries(files)) {
			const when = new Date(Date.now() - (ages[name] ?? hour));
			for (const path of [join(env.AGY_OV_STATE_DIR, `${name}.json`), state.transcriptPath]) {
				if (!path) continue;
				await utimes(path, when, when).catch((error) => {
					if (error?.code !== "ENOENT") throw error;
				});
			}
		}
	};
	const sweep = () => sweepIdleCommits(plugin, {}, "current", { cwd: home, deadline: Date.now() + 10_000 });
	const count = (name) => calls.filter((id) => id === `agy-${name}`).length;
	try {
		setEnv(env);
		await mkdir(join(home, "transcripts"));
		for (const [name, state] of Object.entries(files)) {
			await writeState(name, state);
			if (state.transcriptPath) await writeFile(state.transcriptPath, "");
		}
		await mkdir(env.OPENVIKING_PENDING_DIR);
		await writeFile(join(env.OPENVIKING_PENDING_DIR, "old-queued.json"), JSON.stringify({ type: "message", sessionId: "agy-old-queued" }));
		// The first sweep runs while a capture of "locked" holds its lock.
		await idle();
		await withStateLock("locked", sweep);
		assert.equal(count("locked"), 0, "a sweep commits no conversation whose lock is taken");
		// A 404 answer writes the state file again, so each later sweep first makes the files idle again.
		for (let run = 0; run < COMMIT_MISS_LIMIT; run++) {
			await idle();
			await sweep();
		}
		const commits = {
			due: 1,
			current: 0,
			missing: COMMIT_MISS_LIMIT,
			locked: 1,
			"sent-nothing": 0,
			"filtered-after-send": 1,
			"filtered-after-commit": 0,
			young: 0,
			old: 0,
		};
		assert.deepEqual(Object.fromEntries(Object.keys(commits).map((name) => [name, count(name)])), commits);
		const left = new Set(await readdir(env.AGY_OV_STATE_DIR));
		assert.equal(left.has("old.json"), false, "the old state file with nothing to commit is deleted");
		for (const name of ["due", "current", "missing", "locked", "filtered-after-send", "stuck", "young", "old-no-transcript", "old-queued"]) {
			assert.equal(left.has(`${name}.json`), true, `the state file of ${name} stays`);
		}
	} finally {
		setEnv(saved);
		await rm(home, { recursive: true, force: true });
	}
});

test("the hooks use the recall values of the kit: a notice is dropped, an <hc> wrapper goes, and a set variable or a value of the user wins", () => {
	const plugin = (cfg) => ({ loadAgentHookConfig: () => Object.freeze({ recallQueryFilters: [], recallExcludeUris: [], profileTokenBudget: 10000, ...cfg }) });
	const cfg = loadHookConfig(plugin(), "/", {});
	assert.equal(cfg.profileTokenBudget, 2000);
	assert.equal(cfg.recallExcludeUris.length, 3);
	const { rules, errors } = compileInputFilters(cfg.recallQueryFilters);
	assert.deepEqual(errors, []);
	const query = (text) => { const { dropped, text: left } = applyInputFilters(text, rules, { role: "user" }); return dropped ? null : left; };
	assert.equal(query("<task-notification>\n<status>done"), null);
	assert.equal(query("  <herdr-task-notification id='1'>x</herdr-task-notification>"), null);
	assert.equal(query('<hc from="t1">Read the task file.</hc>'), "Read the task file.");
	const quote = "Why this?\n<task-notification>\n<status>done</status>\n</task-notification>\nExplain it.";
	assert.equal(query(quote), quote);
	assert.deepEqual(loadHookConfig(plugin(), "/", { OPENVIKING_RECALL_QUERY_FILTERS: "" }).recallQueryFilters, []);
	assert.deepEqual(loadHookConfig(plugin({ recallExcludeUris: ["x"] }), "/", {}).recallExcludeUris, ["x"]);
	for (const env of [{}, { OPENVIKING_PROFILE_TOKEN_BUDGET: "700" }]) assert.equal(loadHookConfig(plugin({ profileTokenBudget: 700 }), "/", env).profileTokenBudget, 700);
});
