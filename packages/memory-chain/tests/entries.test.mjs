// Behavior 1: shadow on and shadow off deliver the same prompt in the Pi entry (the Claude Code hook has its own test file).
// Also: `off` works with a broken vendored helper, and sessions that are not primary prompts get no run.
import test from "node:test";
import assert from "node:assert/strict";
import { cpSync, existsSync, mkdtempSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerMemoryChain } from "../runtime.mjs";
import { runShadow } from "../src/shadow.mjs";
import { recordLines, sandbox, shadowBox as box, waitFor } from "./helpers.mjs";

const PACKAGE = fileURLToPath(new URL("..", import.meta.url));
const SHARED = fileURLToPath(new URL("../../openviking-pi/shared", import.meta.url));
const PROMPT = "how does the alpha build work";
// The limit of a wait for the shadow record and its request. A wait ends at once when the event
// happens; the long limit only lets a busy host start the run late.
const EVENT_MS = 20_000;

for (const mode of ["shadow", "off"]) {
	test(`Pi entry, mode ${mode}: the prompt and the system prompt stay as they are`, async (t) => {
		const { env, project, state, server } = await box(t, mode);
		const handlers = {};
		const tools = [];
		registerMemoryChain({ on: (name, handler) => { handlers[name] = handler; }, registerTool: (tool) => tools.push(tool.name) },
			{ env, cwd: () => project });
		assert.equal(typeof handlers.before_agent_start, "function");
		assert.equal(tools.includes("memory_find"), true);
		assert.equal(tools.includes("memory_rank"), false);
		const event = { messageType: "user", prompt: PROMPT, systemPrompt: "SYSTEM", images: [] };
		const before = structuredClone(event);
		assert.equal(handlers.before_agent_start(event, {}), undefined);
		assert.deepEqual(event, before);
		if (mode === "shadow") {
			assert.ok(await waitFor(() => recordLines(state) === 1, EVENT_MS), "one run for the prompt");
			assert.ok(await waitFor(() => server.requests.length === 1, EVENT_MS), "one OpenViking request");
		} else {
			await new Promise((resolve) => setTimeout(resolve, 200));
			assert.equal(existsSync(state), false);
			assert.equal(server.requests.length, 0);
		}
	});
}

test("off: a missing vendored helper leaves the Pi extension loaded", async (t) => {
	const root = realpathSync(mkdtempSync(join(tmpdir(), "memory-chain-copy-")));
	t.after(() => rmSync(root, { recursive: true, force: true }));
	const copy = join(root, "packages", "memory-chain");
	cpSync(PACKAGE, copy, { recursive: true, filter: (path) => !path.includes("node_modules") });
	cpSync(SHARED, join(root, "packages", "openviking-pi", "shared"), { recursive: true });
	rmSync(join(root, "packages", "openviking-pi", "shared", "workspace-peer.mjs"));
	const { env, project } = sandbox(t, { mode: "off" });
	const runtime = await import(pathToFileURL(join(copy, "runtime.mjs")).href);
	const handlers = {};
	runtime.registerMemoryChain({ on: (name, handler) => { handlers[name] = handler; } }, { env, cwd: () => project });
	assert.equal(handlers.before_agent_start({ messageType: "user", prompt: PROMPT }, {}), undefined);
});

test("a task session, a bypassed session and a Pi message that is not from the user get no run", async (t) => {
	const cases = [
		{ name: "task session marker", env: { OPENVIKING_RECALL_COMPRESS: "off" } },
		{ name: "bypassSession", env: { OPENVIKING_BYPASS_SESSION: "true" } },
		{ name: "Pi message not from the user", pi: { messageType: "custom", prompt: PROMPT } },
	];
	for (const item of cases) {
		const { env, project, state, server } = await box(t, "shadow");
		if (item.pi) {
			let runs = 0;
			const handlers = {};
			registerMemoryChain({ on: (name, handler) => { handlers[name] = handler; } },
				{ env, cwd: () => project, run: (input) => { runs += 1; return runShadow(input); } });
			handlers.before_agent_start(item.pi, {});
			await new Promise((resolve) => setImmediate(resolve));
			assert.equal(runs, 0, item.name);
		} else {
			const { ran } = await runShadow({ harness: "pi", prompt: PROMPT, cwd: project, env: { ...env, ...item.env } });
			assert.equal(ran, false, item.name);
		}
		assert.equal(server.requests.length, 0, item.name);
		assert.equal(recordLines(state), 0, item.name);
	}
});
