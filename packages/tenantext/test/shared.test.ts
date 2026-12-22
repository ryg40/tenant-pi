// The shared folder is the source of the modules and command texts that Pi, the Claude Code plugin and agy use.
// The plugin keeps byte-equal copies of the files that its cached hooks and commands read, because the plugin cache of
// Claude Code holds only the claude-code/ folder. A tree without the plugin skips those comparisons.
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";
import { RULES_BLOCK, RULES_VERSION } from "../src/rules.ts";

const pkg = join(import.meta.dirname, "..");
const shared = join(pkg, "shared");
const plugin = join(pkg, "claude-code");
const COMMANDS = ["spawn_agent.md", "handoff_coordinator.md", "free-review.md"];

test("the Pi command aliases in shared/commands equal the commands of the herdr skill", () => {
	for (const command of COMMANDS) {
		assert.deepEqual(readFileSync(join(shared, "commands", command)),
			readFileSync(join(pkg, "skills", "herdr", "commands", command)), command);
	}
});

test("the Claude Code plugin carries byte-equal copies of the shared files", (t) => {
	if (!existsSync(plugin)) return t.skip("no claude-code/ in this tree");
	for (const command of COMMANDS) {
		assert.deepEqual(readFileSync(join(plugin, "commands", command)), readFileSync(join(shared, "commands", command)), command);
	}
	for (const module of ["claude-accounts.mjs", "quota-meters.mjs", "codex-cache.mjs", "command-rules.mjs", "bash-mode-rules.mjs"]) {
		assert.deepEqual(readFileSync(join(plugin, "scripts", module)), readFileSync(join(shared, module)), module);
	}
	for (const module of ["watch-row.ts", "goal-row.ts"]) {
		assert.deepEqual(readFileSync(join(plugin, "hooks", module)), readFileSync(join(shared, module)), module);
	}
});

test("the Claude Code plugin carries the rule block of src/rules.ts", async (t) => {
	if (!existsSync(plugin)) return t.skip("no claude-code/ in this tree");
	const copy = (await import(pathToFileURL(join(plugin, "scripts", "rules.mjs")).href)) as { RULES_BLOCK: string; RULES_VERSION: number };
	assert.equal(copy.RULES_BLOCK, RULES_BLOCK);
	assert.equal(copy.RULES_VERSION, RULES_VERSION);
});
