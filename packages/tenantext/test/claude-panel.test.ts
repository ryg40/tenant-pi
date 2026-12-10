// The Claude Code panel of the kit: its key bindings.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";

const installScript = join(import.meta.dirname, "..", "claude-code", "install-statusline.mjs");

function scratch(t: TestContext): string {
	const dir = mkdtempSync(join(tmpdir(), "claude-panel-test-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	return dir;
}

test("the key bindings of the panel keep a foreign binding of the same key, and remove takes out only the kit's own", (t) => {
	const dir = scratch(t);
	const claudeDir = join(dir, "claude");
	mkdirSync(claudeDir);
	const path = join(claudeDir, "keybindings.json");
	const kit = "app:toggleDiffPreSession";
	const mine = {
		bindings: [
			{ context: "Chat", bindings: { "meta+e": "chat:externalEditor" } },
			{ context: "Global", bindings: { "ctrl+k": "chat:clearInput" } },
		],
	};
	writeFileSync(path, JSON.stringify(mine, null, 2));
	const run = (action: string, status = 0) => {
		const result = spawnSync(process.execPath, ["--no-warnings", installScript, action, "--claude-dir", claudeDir],
			{ env: { PATH: process.env.PATH, HOME: dir }, encoding: "utf8" });
		assert.equal(result.status, status, result.stderr);
	};
	// The effective bindings, `<context> <key> <action>` sorted: the blocks that hold them do not count.
	const effective = () => (JSON.parse(readFileSync(path, "utf8")).bindings as { context: string; bindings: Record<string, string> }[])
		.flatMap(block => Object.entries(block.bindings).map(([key, action]) => `${block.context} ${key} ${action}`)).sort();

	run("apply");
	assert.deepEqual(effective(), ["Chat meta+e chat:externalEditor", "Global ctrl+k chat:clearInput", `Global ctrl+x e ${kit}`]);
	run("remove");
	assert.deepEqual(JSON.parse(readFileSync(path, "utf8")), mine);

	// A user binding of the same key and action next to the kit's survives remove.
	run("apply");
	const added = JSON.parse(readFileSync(path, "utf8"));
	added.bindings.push({ context: "Global", bindings: { "ctrl+x e": kit } });
	writeFileSync(path, JSON.stringify(added, null, 2));
	run("remove");
	assert.deepEqual(effective(), ["Chat meta+e chat:externalEditor", "Global ctrl+k chat:clearInput", `Global ctrl+x e ${kit}`, `Global ctrl+x e ${kit}`]);

	// A record that names a user key deletes nothing.
	writeFileSync(path, JSON.stringify(mine, null, 2));
	writeFileSync(join(claudeDir, "tenantext", "tenant-kit-keybindings.json"),
		JSON.stringify({ version: 1, bindings: [{ context: "Global", key: "ctrl+k", action: "chat:clearInput" }] }));
	run("apply", 1);
	assert.deepEqual(JSON.parse(readFileSync(path, "utf8")), mine);
});
