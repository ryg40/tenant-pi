import assert from "node:assert/strict";
import test from "node:test";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { registerBashMode } from "../extensions/command-rules/bash-mode.ts";

type Handler = (event: unknown, ctx?: unknown) => Promise<unknown>;

function fakePi(active: string[]) {
	const handlers: Record<string, Handler[]> = {};
	const commands: Record<string, { handler: (args: string, ctx: unknown) => Promise<void> }> = {};
	let entries: unknown[] = [];
	const pi = {
		on: (name: string, fn: Handler) => { (handlers[name] ??= []).push(fn); },
		registerCommand: (name: string, spec: { handler: (args: string, ctx: unknown) => Promise<void> }) => { commands[name] = spec; },
		getActiveTools: () => [...active],
		setActiveTools: (names: string[]) => { active = [...names]; },
		appendEntry: (customType: string, data: unknown) => { entries.push({ type: "custom", customType, data }); },
	};
	registerBashMode(pi as unknown as ExtensionAPI);
	const ctx = { hasUI: true, ui: { notify: () => {} }, sessionManager: { getBranch: () => entries } };
	return {
		active: () => active,
		run: (args: string) => commands["bash-mode"].handler(args, ctx),
		call: (toolName: string, input: unknown) => handlers.tool_call[0]({ toolName, input }),
		startSession: () => handlers.session_start[0]({}, ctx),
		moveTree: (branch: unknown[]) => { entries = branch; return handlers.session_tree[0]({}, ctx); },
	};
}

const START = ["read", "bash", "edit", "write", "grep", "find", "ls", "herdr_spawn", "mcp"];

test("bash-mode on leaves bash, read and the other tools active, and refuses a read of a non-image file", async () => {
	const pi = fakePi(START);
	await pi.run("on");
	assert.deepEqual(pi.active(), ["read", "bash", "herdr_spawn", "mcp"]);
	assert.equal((await pi.call("read", { path: "notes.txt" }) as { block: boolean }).block, true);
	assert.equal((await pi.call("edit", { path: "notes.txt" }) as { block: boolean }).block, true);
	for (const [tool, input] of [["read", { path: "shot.PNG" }], ["read", { path: "a/b.webp" }], ["bash", { command: "cat notes.txt" }], ["mcp", {}], ["herdr_spawn", {}]] as const) {
		assert.equal(await pi.call(tool, input), undefined, tool);
	}
});

test("bash-mode off restores the earlier active set, and a new session start keeps the switch of the session", async () => {
	const pi = fakePi(START);
	await pi.run("on");
	await pi.run("on");
	await pi.run("off");
	assert.deepEqual(pi.active(), START);
	assert.equal(await pi.call("read", { path: "notes.txt" }), undefined);

	await pi.run("on");
	await pi.startSession();
	assert.deepEqual(pi.active(), ["read", "bash", "herdr_spawn", "mcp"]);
	await pi.run("off");
	assert.deepEqual(pi.active(), START);
});

test("session_tree move from on to a branch with no bash-mode entry restores the active set and turns bash-mode off", async () => {
	const pi = fakePi(START);
	await pi.run("on");
	assert.deepEqual(pi.active(), ["read", "bash", "herdr_spawn", "mcp"]);
	await pi.moveTree([]);
	assert.deepEqual(pi.active(), START);
	assert.equal(await pi.call("read", { path: "notes.txt" }), undefined);
	assert.equal(await pi.call("edit", { path: "notes.txt" }), undefined);
});
