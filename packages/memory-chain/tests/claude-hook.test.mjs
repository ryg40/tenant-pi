// The Claude Code hook of the shadow chain: shadow on and shadow off give the model no output, `off` works with a
// broken vendored helper, and an input over the cap starts no run. The core edition has no Claude Code parts and
// leaves this file out (scripts/editions/core.txt).
import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { cpSync, existsSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { recordLines, sandbox, shadowBox as box, waitFor } from "./helpers.mjs";

const PACKAGE = fileURLToPath(new URL("..", import.meta.url));
const SHARED = fileURLToPath(new URL("../../openviking-pi/shared", import.meta.url));
const HOOK = join(PACKAGE, "scripts", "shadow-hook.mjs");
const PROMPT = "how does the alpha build work";
// The limit of a wait for the shadow record and its request (see entries.test.mjs).
const EVENT_MS = 20_000;

/** Run the hook script with `input` on standard input. */
function runHook(script, env, input) {
	return new Promise((resolve, reject) => {
		// An async child: the fake server runs in this process and must answer while the hook runs.
		const proc = spawn(process.execPath, [script], { env, stdio: ["pipe", "pipe", "pipe"] });
		let stdout = "";
		let stderr = "";
		proc.stdout.on("data", (chunk) => { stdout += chunk; });
		proc.stderr.on("data", (chunk) => { stderr += chunk; });
		proc.on("error", reject);
		proc.on("close", (status) => resolve({ status, stdout, stderr }));
		proc.stdin.end(input);
	});
}

for (const mode of ["shadow", "off"]) {
	test(`Claude Code hook, mode ${mode}: no output for the model and exit 0`, async (t) => {
		const { env, project, state, server } = await box(t, mode);
		const input = JSON.stringify({ hook_event_name: "UserPromptSubmit", prompt: PROMPT, cwd: project, session_id: "s1" });
		const child = await runHook(HOOK, env, input);
		assert.equal(child.status, 0);
		assert.equal(child.stdout, "");
		if (mode === "shadow") {
			// The detached child of the hook writes the record after the hook exits.
			assert.ok(await waitFor(() => recordLines(state) === 1, EVENT_MS), "one run for the prompt");
			assert.ok(await waitFor(() => server.requests.length === 1, EVENT_MS), "one OpenViking request");
		} else {
			assert.equal(existsSync(state), false);
			assert.equal(server.requests.length, 0);
		}
	});
}

test("off: a missing vendored helper leaves the hook silent", async (t) => {
	const root = realpathSync(mkdtempSync(join(tmpdir(), "memory-chain-copy-")));
	t.after(() => rmSync(root, { recursive: true, force: true }));
	const copy = join(root, "packages", "memory-chain");
	cpSync(PACKAGE, copy, { recursive: true, filter: (path) => !path.includes("node_modules") });
	cpSync(SHARED, join(root, "packages", "openviking-pi", "shared"), { recursive: true });
	rmSync(join(root, "packages", "openviking-pi", "shared", "workspace-peer.mjs"));
	const { env, project } = sandbox(t, { mode: "off" });
	const child = await runHook(join(copy, "scripts", "shadow-hook.mjs"), env, JSON.stringify({ prompt: PROMPT, cwd: project }));
	assert.equal(child.status, 0);
	assert.equal(child.stdout, "");
	assert.equal(child.stderr, "");
});

test("shadow: a hook input over 256 KiB starts no run and writes one line with a reason and no input", async (t) => {
	const { env, project, state, server } = await box(t, "shadow");
	const input = JSON.stringify({ prompt: `CAPMARK ${"x".repeat(300 * 1024)}`, cwd: project, session_id: "s1" });
	const child = await runHook(HOOK, env, input);
	assert.equal(child.status, 0);
	assert.equal(child.stdout, "");
	assert.ok(await waitFor(() => recordLines(state) === 1), "one record line");
	assert.equal(server.requests.length, 0);
	const raw = readdirSync(state).map((name) => readFileSync(join(state, name), "utf8")).join("");
	assert.ok(!raw.includes("CAPMARK"));
	const line = JSON.parse(raw.trim());
	assert.equal(typeof line.reason, "string");
	assert.ok(line.reason);
});
