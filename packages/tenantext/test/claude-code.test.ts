import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

const root = join(import.meta.dirname, "..", "claude-code", "scripts");

function files(directory: string): string[] {
	return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
		assert.equal(entry.isSymbolicLink(), false, `Plugin resources must be files: ${entry.name}`);
		return entry.isDirectory()
			? files(join(directory, entry.name)).map((path) => `${entry.name}/${path}`)
			: [entry.name];
	}).sort();
}

test("the Claude Code plugin ships the Herdr runtime and command without drift", (t) => {
	const source = join(root, "..", "..", "skills", "herdr");
	// The test builds the plugin copy that it reads, so a clean clone needs no build step first.
	const built = mkdtempSync(join(tmpdir(), "tenantext-plugin-skills-"));
	t.after(() => rmSync(built, { recursive: true, force: true }));
	execFileSync("python3", [join(root, "..", "build-skills.py"), built]);
	const copy = join(built, "herdr");
	const expected = [
		"SKILL.md", "SPAWN.md", "LAYOUT.md", "contract.json", "roles.json", "resources.json",
		"resources.local.example.json", "models.example.json", "model-table.example.json", "free-review.example.json", "commands/handoff_coordinator.md",
		"commands/spawn_agent.md", "commands/free-review.md",
		"roles/contract.md", "roles/coordinator.md", "roles/researcher.md", "roles/reviewer.md",
		"roles/scout.md", "roles/worker.md", "scripts/_common.py", "scripts/ask.py", "scripts/close.py",
		"scripts/credsync-launch.sh", "scripts/delegate.py", "scripts/duty.py", "scripts/free_review.py", "scripts/goal_carry.py", "scripts/handoff.py", "scripts/handoff_attempt.py", "scripts/handoff_text.py", "scripts/harness_agy.py", "scripts/harness_claude.py", "scripts/init.py", "scripts/last-reply.py", "scripts/mcp-bearer-helper.sh", "scripts/model_table.py",
		"scripts/owner_words.py", "scripts/panes.py", "scripts/resources.py", "scripts/role_models_text.py", "scripts/role_set.py", "scripts/spawn.py",
		"scripts/watch.py",
	];
	// Private model notes are absent from portable snapshots in both directories.
	if (existsSync(join(source, "MODEL-NOTES.md"))) expected.push("MODEL-NOTES.md");
	// The agy auto-approver and skip switch are absent from a tree without agy (the core edition).
	if (existsSync(join(source, "scripts/auto_approve.py"))) expected.push("scripts/auto_approve.py");
	if (existsSync(join(source, "scripts/agy_skip.py"))) expected.push("scripts/agy_skip.py");
	// Each guide of the skill (a Markdown file beside SKILL.md) is runtime text; the core edition has fewer guides.
	expected.push(...files(source).filter((path) => !path.includes("/") && path.endsWith(".md") && !expected.includes(path)));
	// Optional MCP files join the runtime if the kit adds them.
	if (existsSync(join(source, "mcp"))) expected.push(...files(join(source, "mcp")).map((path) => `mcp/${path}`));
	expected.sort();
	const runtime = files(source).filter((path) => path !== "install.sh" && !path.startsWith("tests/")
		&& !path.split("/").includes("__pycache__"));
	assert.deepEqual(runtime, expected, "Update the runtime list when the kit skill changes");
	assert.deepEqual(files(copy), expected, "The plugin must contain exactly the runtime files");
	for (const path of expected) {
		assert.deepEqual(readFileSync(join(copy, path)), readFileSync(join(source, path)), path);
	}
});

function run(script: string, args: string[], stdin: string, dir: string, extraEnv: Record<string, string> = {}): string {
	return execFileSync("node", [join(root, script), ...args], {
		input: stdin,
		env: { ...process.env, TENANTEXT_CLAUDE_DIR: dir, ...extraEnv },
		encoding: "utf8",
	});
}

test("session-start hook injects the rules by default and records the run", () => {
	const dir = mkdtempSync(join(tmpdir(), "tenantext-cc-"));
	const out = JSON.parse(run("session-start.mjs", [], '{"session_id":"s1","source":"startup"}', dir));
	assert.equal(out.hookSpecificOutput.hookEventName, "SessionStart");
	assert.ok(out.hookSpecificOutput.additionalContext.startsWith("## Output language"));
	const last = JSON.parse(readFileSync(join(dir, "last-injection.json"), "utf8"));
	assert.equal(last.injected, true);
	assert.equal(last.sessionId, "s1");
});

test("session-start hook skips when rules are off, and survives bad stdin", () => {
	const dir = mkdtempSync(join(tmpdir(), "tenantext-cc-"));
	run("ste.mjs", ["off"], "", dir);
	assert.equal(run("session-start.mjs", [], "not json", dir).trim(), "{}");
	const last = JSON.parse(readFileSync(join(dir, "last-injection.json"), "utf8"));
	assert.equal(last.injected, false);
	assert.equal(last.source, "startup");
});

test("ste status reports the toggle and the last run", () => {
	const dir = mkdtempSync(join(tmpdir(), "tenantext-cc-"));
	run("session-start.mjs", [], '{"source":"compact"}', dir);
	const out = run("ste.mjs", ["status"], "", dir);
	assert.ok(out.includes("| rules default | on |"));
	assert.ok(out.includes("source compact, injected"));
	assert.ok(run("ste.mjs", ["rules"], "", dir).includes("No greetings"));
	assert.ok(run("ste.mjs", ["help"], "", dir).includes("/ste on"));
});

test("bash-mode hook: on refuses the removed tools and a text Read for its session only, off allows all", () => {
	const dir = mkdtempSync(join(tmpdir(), "tenantext-cc-"));
	const decide = (session: string, tool: string, input: object = {}) =>
		JSON.parse(run("bash-mode.mjs", ["hook"], JSON.stringify({ session_id: session, tool_name: tool, tool_input: input }), dir))
			.hookSpecificOutput?.permissionDecision ?? "allow";
	run("bash-mode.mjs", ["on"], "", dir, { CLAUDE_CODE_SESSION_ID: "s1" });
	for (const tool of ["Edit", "Write", "NotebookEdit", "Glob", "Grep", "WebFetch", "WebSearch"]) assert.equal(decide("s1", tool), "deny", tool);
	assert.equal(decide("s1", "Read", { file_path: "/repo/notes.md" }), "deny");
	for (const [tool, input] of [["Bash", { command: "cat notes.md" }], ["Read", { file_path: "/tmp/shot.png" }], ["Skill", { skill: "herdr" }], ["mcp__okknow__search", {}]] as const) {
		assert.equal(decide("s1", tool, input), "allow", tool);
	}
	assert.equal(decide("s2", "Edit"), "allow");
	assert.equal(decide("s2", "Read", { file_path: "/repo/notes.md" }), "allow");
	run("bash-mode.mjs", ["off"], "", dir, { CLAUDE_CODE_SESSION_ID: "s1" });
	assert.equal(decide("s1", "Edit"), "allow");
	assert.equal(decide("s1", "Read", { file_path: "/repo/notes.md" }), "allow");
});
