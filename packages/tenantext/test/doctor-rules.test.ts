import assert from "node:assert/strict";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test, { type TestContext } from "node:test";
import { rulesChecks } from "../extensions/doctor/rules.ts";
import type { Harness } from "../src/edition.ts";
import { RULES_BLOCK } from "../src/rules.ts";

const pkg = join(import.meta.dirname, "..");
const plugin = join(pkg, "claude-code");

function fixture(t: TestContext) {
	const home = mkdtempSync(join(tmpdir(), "tenantext-doctor-rules-"));
	t.after(() => rmSync(home, { recursive: true, force: true }));
	const write = (path: string, value: unknown) => {
		const file = join(home, path);
		mkdirSync(dirname(file), { recursive: true });
		writeFileSync(file, typeof value === "string" ? value : JSON.stringify(value));
	};
	const status = (harness: Harness) => {
		const rows = rulesChecks({ dir: join(home, "agent"), cwd: join(home, "project"), env: { HOME: home }, harnesses: ["pi", harness] });
		return rows.find(row => row.id === `rules-${harness}`)!.status;
	};
	return { home, write, status };
}

test("doctor: the Pi row warns when the block does not arrive, and off is no fault", t => {
	const f = fixture(t);
	const suite = join(f.home, "tenantext");
	f.write("tenantext/package.json", { name: "tenantext", pi: { extensions: ["./extensions/tenantext/index.ts"] } });
	f.write("tenantext/extensions/tenantext/index.ts", "");
	f.write("tenantext/src/rules.ts", RULES_BLOCK);
	f.write("agent/settings.json", { packages: [suite] });
	assert.equal(f.status("pi"), "ok");
	f.write("agent/settings.json", { packages: [{ source: suite, extensions: ["-extensions/tenantext/index.ts"] }] });
	assert.equal(f.status("pi"), "warn", "the filter leaves the extension out");
	f.write("agent/settings.json", { packages: [suite] });
	f.write("tenantext/src/rules.ts", "an older block");
	assert.equal(f.status("pi"), "warn", "an old checkout");
	f.write("agent/tenantext/settings.json", { rules: false });
	assert.equal(f.status("pi"), "info");
});

test("doctor: the Claude Code row checks the user copy and the project copy of the plugin", t => {
	if (!existsSync(plugin)) return t.skip("the Claude Code plugin is not in this tree");
	const f = fixture(t);
	const copies = ["user", "project"].map(scope => join(f.home, "cache", scope));
	for (const copy of copies) cpSync(plugin, copy, { recursive: true });
	mkdirSync(join(f.home, "project"));
	assert.equal(f.status("claude"), "info", "no plugin");
	const id = "tenantext@tenantext";
	f.write(".claude/plugins/installed_plugins.json", { version: 2, plugins: { [id]: [
		{ scope: "user", installPath: copies[0] }, { scope: "project", projectPath: join(f.home, "project"), installPath: copies[1] },
	] } });
	f.write(".claude/settings.json", { enabledPlugins: { [id]: true } });
	assert.equal(f.status("claude"), "ok");

	rmSync(join(copies[1], "scripts/session-start.mjs"));
	assert.equal(f.status("claude"), "warn", "the project copy has no rule script");
	cpSync(join(plugin, "scripts/session-start.mjs"), join(copies[1], "scripts/session-start.mjs"));
	const hooks = readFileSync(join(plugin, "hooks/hooks.json"), "utf8");
	f.write("cache/project/hooks/hooks.json", hooks.replace('"SessionStart"', '"SessionEnd"'));
	assert.equal(f.status("claude"), "warn", "the project copy runs the rule script at the wrong event");
	f.write("cache/project/hooks/hooks.json", hooks);
	f.write("cache/project/scripts/rules.mjs", "an older block");
	assert.equal(f.status("claude"), "warn", "an old project copy");
	f.write("project/.claude/settings.json", { enabledPlugins: { [id]: false } });
	assert.equal(f.status("claude"), "info", "the project switched the plugin off");
	f.write("project/.claude/settings.json", {});
	f.write(".claude/tenantext/settings.json", { rules: false });
	assert.equal(f.status("claude"), "info");
});

test("doctor: the Claude Code row reads the switches of the current project for a user copy", t => {
	if (!existsSync(plugin)) return t.skip("the Claude Code plugin is not in this tree");
	const f = fixture(t);
	const id = "tenantext@tenantext";
	f.write(".claude/plugins/installed_plugins.json", { version: 2, plugins: { [id]: [{ scope: "user", installPath: plugin }] } });
	f.write(".claude/settings.json", { enabledPlugins: { [id]: true } });
	assert.equal(f.status("claude"), "ok");
	f.write("project/.claude/settings.local.json", { enabledPlugins: { [id]: false } });
	assert.equal(f.status("claude"), "info");
});

test("doctor: the agy row accepts only the kit text with always_on, and a manual rule file is off", t => {
	if (!existsSync(join(pkg, "..", "agy"))) return t.skip("the agy component is not in this tree");
	const f = fixture(t);
	f.write(".gemini", "a file in place of the folder");
	assert.equal(f.status("agy"), "warn", "an error of the check does not end the doctor");
	rmSync(join(f.home, ".gemini"));
	assert.equal(f.status("agy"), "info", "no agy module");
	f.write(".gemini/config/rules/tenant-kit.md", "");
	assert.equal(f.status("agy"), "warn", "the rule file is gone");
	const style = (trigger: string, text: string) => f.write(".gemini/config/rules/style.md", `---\ntrigger: ${trigger}\n---\n${text}\n`);
	style("always_on", RULES_BLOCK);
	assert.equal(f.status("agy"), "ok");
	style("model_decision", RULES_BLOCK);
	assert.equal(f.status("agy"), "warn");
	style("always_on", "an older block");
	assert.equal(f.status("agy"), "warn");
	for (const manual of ["manual", '"manual"', "manual # my choice"]) {
		style(manual, "");
		assert.equal(f.status("agy"), "info", manual);
	}
});

test("doctor: the core edition shows only the Pi row", t => {
	const f = fixture(t);
	assert.deepEqual(rulesChecks({ dir: f.home, cwd: f.home, env: { HOME: f.home }, harnesses: ["pi"] }).map(row => row.id), ["rules-pi"]);
});
