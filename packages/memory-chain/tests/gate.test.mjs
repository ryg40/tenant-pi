// The gate of the shadow trial: a decider failure changes no prompt and adds no wait above the gate limit;
// a task session asks no gate.
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { registerMemoryChain } from "../runtime.mjs";
import { runShadow } from "../src/shadow.mjs";
import { closedPort, fakeDecider, fakeOpenViking, sandbox } from "./helpers.mjs";

const PROMPT = "what did we decide about the restart";
const SESSION = "s-gate-1";
// The gate limit of the README: two health attempts of 150 ms and the question of 400 ms.
const LIMIT_MS = 700;

function promptHandler(options) {
	const handlers = {};
	registerMemoryChain({ on: (name, handler) => { handlers[name] = handler; } }, options);
	return handlers.before_agent_start;
}

test("a decider that is down or slow gives a record line with no probability, no prompt change and no wait above the limit; a task session asks no gate", async (t) => {
	const ctx = { sessionManager: { getSessionId: () => SESSION } };
	const probe = sandbox(t);
	// A busy host can pause one call. Time the fastest return with a runner that never finishes.
	let fastest = Infinity;
	for (let i = 0; i < 3; i++) {
		const handle = promptHandler({ env: { ...probe.env, DECISION_API_KEY: "k" }, cwd: () => probe.project, run: () => new Promise(() => {}) });
		const started = performance.now();
		const returned = handle({ messageType: "user", prompt: PROMPT }, ctx);
		fastest = Math.min(fastest, performance.now() - started);
		assert.equal(returned, undefined);
	}
	assert.ok(fastest < 300, "the handler returns well before the 400 ms gate question limit");

	const server = await fakeOpenViking(t, () => ({ status: 200, json: { status: "ok", result: { entries: [] } } }));
	// The slow fake answers after its delay: only the gate limit makes this a fallback.
	const slow = await fakeDecider(t, { delayMs: 3000, reply: () => ({ status: 200, json: { answers: { gate: { type: "noul", noul: 0.9 } } } }) });
	for (const [baseUrl, task] of [[await closedPort(), false], [slow.base, false], [slow.base, true]]) {
		const box = sandbox(t, { base: server.base });
		const env = { ...box.env, DECISION_API_KEY: "k", ...(task ? { OPENVIKING_RECALL_COMPRESS: "off" } : {}) };
		const asked = slow.count();
		let run;
		const handler = promptHandler({
			env, cwd: () => box.project,
			run: (input) => { run = runShadow({ ...input, decider: { baseUrl } }); return run; },
		});
		const event = { messageType: "user", prompt: PROMPT };
		const started = performance.now();
		const returned = handler(event, ctx);
		assert.equal(returned, undefined);
		assert.deepEqual(event, { messageType: "user", prompt: PROMPT });
		while (!run) await new Promise((resolve) => setImmediate(resolve));
		await run;
		assert.ok(performance.now() - started < LIMIT_MS + 500, "the run ends near the gate limit");
		if (task) {
			// No gate question, also not after the run: a detached call would arrive within the gate limit.
			await new Promise((resolve) => setTimeout(resolve, LIMIT_MS));
			assert.equal(slow.count(), asked, "a task session sends no request to the decider");
			assert.deepEqual(existsSync(box.state) ? readdirSync(box.state) : [], [], "a task session writes no line");
			continue;
		}
		const [file] = readdirSync(box.state);
		const record = JSON.parse(readFileSync(join(box.state, file), "utf8").trim());
		assert.equal(record.session, SESSION);
		assert.equal("p" in record.gate, false);
		assert.ok(typeof record.gate.fallback === "string" && record.gate.fallback);
		assert.ok(record.gate.ms <= LIMIT_MS + 300, "the gate call ends at its limit");
	}
	assert.ok(slow.requests.length > 0, "the slow decider got the gate question");
});
