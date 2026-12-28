import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import { claimAtStart } from "../extensions/herdr-watch/start.ts";

const KIT = join(import.meta.dirname, "..", "skills/herdr/scripts");
const CLAUDE_HOOK = join(import.meta.dirname, "..", "claude-code/scripts/coordinator-start.mjs");
const AGY_HOOK = join(import.meta.dirname, "..", "..", "agy/hooks/coordinator-start.mjs");
const PYTHON = execFileSync("python3", ["-c", "import sys; print(sys.executable)"], { encoding: "utf8" }).trim();
const AGY_INPUT = { conversationId: "c1", rootConversationId: "c1" };

/** The real init.py with a stand-in for herdr-core and herdr-app: this process is the first-tab terminal tA of the space sp1. */
function machine(t: test.TestContext, core = true) {
	const root = mkdtempSync(join(tmpdir(), "coordinator-start-")), bin = join(root, "bin"), log = join(root, "calls.log"), state = join(root, "state");
	const runs = join(root, "runs.log"), release = join(root, "release");
	const preload = join(root, "preload.cjs");
	mkdirSync(bin);
	// A hook logs each launch of python3 in its own process, at the spawn: after the hook, a launch that did not run yet shows too.
	writeFileSync(preload, `const child = require("node:child_process"), { spawn } = child;
child.spawn = (command, ...rest) => {
	if (command === "python3") require("node:fs").appendFileSync(${JSON.stringify(runs)}, "start\\n");
	return spawn(command, ...rest);
};
require("node:module").syncBuiltinESMExports();\n`);
	const logged = (word: string) => existsSync(runs) ? readFileSync(runs, "utf8").split("\n").filter(line => line === word).length : 0;
	/** Wait until each run of init.py that a hook launched has ended, `least` runs or more. A run can outlive its hook. */
	const ended = async (least = 0) => {
		for (const end = Date.now() + 30_000; ; await new Promise(done => setTimeout(done, 20))) {
			if (logged("end") >= Math.max(least, logged("start"))) return;
			assert.ok(Date.now() < end, "a run of init.py did not end");
		}
	};
	t.after(async () => {
		writeFileSync(release, "");
		try { await ended(); } finally { rmSync(root, { recursive: true, force: true }); }
	});
	const terminal = JSON.stringify({ address: "tA", state: "live", created_ms: 5, pid: process.pid, labels: { "herdr.space": "sp1", "herdr.tab": "tb1", where: "proj / 1" } });
	const script = (name: string, body: string) => writeFileSync(join(bin, name), `#!/bin/sh\n${body}\n`, { mode: 0o700 });
	script("herdr-core", core ? `case "$1" in\nget) echo '${terminal}';;\nls) echo '{"terminals":[{"address":"tA","state":"live"}]}';;\n*) echo "core $*" >> '${log}'; echo '{}';;\nesac` : "exit 1");
	script("herdr-app", `case "$1" in\nls) echo '{"spaces":[{"id":"sp1","tabs":[{"id":"tb1","name":"1","terminals":[{"terminal":"tA"}]}]}]}';;\n*) echo "app $*" >> '${log}'; echo '{}';;\nesac`);
	script("python3", `'${PYTHON}' "$@"\ncode=$?\necho end >> '${runs}'\nexit $code`);
	// Only the stand-ins: a run that outlives its test finds no real program.
	const env = { PATH: bin, HOME: root, HERDR_SKILL_STATE_DIR: state, HC_TERMINAL_ID: "tA", NODE_OPTIONS: `--require "${preload}"` };
	return {
		env, bin, release, ended,
		launches: () => logged("start"),
		/** The changes that the script asked for. */
		calls: () => existsSync(log) ? readFileSync(log, "utf8").trim().split("\n") : [],
		role: () => existsSync(join(state, "panes/tA.json")) ? JSON.parse(readFileSync(join(state, "panes/tA.json"), "utf8")).role : undefined,
		hook: (file: string, input: object, extra: object = {}) => {
			const run = spawnSync(process.execPath, [file], { input: JSON.stringify(input), encoding: "utf8", timeout: 60_000, env: { ...env, ...extra } });
			return [run.status, run.stdout, run.stderr];
		},
	};
}

type Machine = ReturnType<typeof machine>;

async function claimed(m: Machine) {
	await m.ended(1);
	// The stand-in never shows the label, so the tab gets its name from the record alone.
	assert.deepEqual([m.role(), m.calls()], ["coordinator", ["core label tA skill.role=coordinator", "app do tab.rename --id tb1 --name coordinator"]]);
}

/** Nothing changed, after exactly `launches` runs of init.py. */
async function idle(m: Machine, launches = 0) {
	assert.equal(m.launches(), launches);
	await m.ended(launches);
	assert.deepEqual([m.role(), m.calls()], [undefined, []]);
}

function withEnv(t: test.TestContext, env: Record<string, string>) {
	const saved = Object.fromEntries(Object.keys(env).map(key => [key, process.env[key]]));
	Object.assign(process.env, env);
	t.after(() => { for (const [key, value] of Object.entries(saved)) if (value === undefined) delete process.env[key]; else process.env[key] = value; });
}

const HOOKS: [string, string, object, string][] = [["Claude Code", CLAUDE_HOOK, { source: "startup" }, ""], ["agy", AGY_HOOK, AGY_INPUT, "{}\n"]];
for (const [harness, file, input, stdout] of HOOKS) {
	test(`${harness}: the start hook makes the first tab the coordinator, in silence`, { skip: !existsSync(file) }, async t => {
		const m = machine(t);
		assert.deepEqual(m.hook(file, input), [0, stdout, ""]);
		await claimed(m);
	});

	test(`${harness}: the start hook does nothing outside the app and without herdr-core`, { skip: !existsSync(file) }, async t => {
		const outside = machine(t), broken = machine(t, false);
		assert.deepEqual(outside.hook(file, input, { HC_TERMINAL_ID: "" }), [0, stdout, ""]);
		assert.deepEqual(broken.hook(file, input), [0, stdout, ""]);
		await idle(outside);
		await idle(broken, 1);
	});

	test(`${harness}: a slow herdr-core does not hold the start, and the claim still comes`, { skip: !existsSync(file) }, async t => {
		const m = machine(t), core = join(m.bin, "herdr-core");
		writeFileSync(core, readFileSync(core, "utf8").replace("get) ", `get) while [ ! -e '${m.release}' ]; do /bin/sleep 0.05; done; `), { mode: 0o700 });
		assert.deepEqual(m.hook(file, input), [0, stdout, ""]);
		assert.deepEqual(m.calls(), []);
		// A hook that waits for the script comes back only after the time limit of the script: then no claim comes.
		writeFileSync(m.release, "");
		await claimed(m);
	});
}

test("Claude Code: the plugin runs the hook at a start, and a headless run claims nothing", { skip: !existsSync(CLAUDE_HOOK) }, async t => {
	const { hooks } = JSON.parse(readFileSync(join(import.meta.dirname, "..", "claude-code/hooks/hooks.json"), "utf8"));
	const entry = hooks.SessionStart.find((row: { hooks: { command: string }[] }) => row.hooks.some(hook => /coordinator-start\.mjs/.test(hook.command)));
	assert.equal(entry.matcher, "startup|resume|clear");
	const m = machine(t);
	assert.deepEqual(m.hook(CLAUDE_HOOK, {}, { CLAUDE_CODE_ENTRYPOINT: "sdk-cli" }), [0, "", ""]);
	await idle(m);
});

test("Claude Code: the plugin copy in the plugin cache finds init.py through the link of the herdr skill", { skip: !existsSync(CLAUDE_HOOK) }, async t => {
	const m = machine(t), cache = join(m.env.HOME, ".claude/plugins/cache/tenantext/tenantext/1.0.0"), skills = join(m.env.HOME, ".claude/skills");
	cpSync(join(CLAUDE_HOOK, "../.."), cache, { recursive: true, filter: path => !/[/\\](skills|node_modules)$/.test(path) });
	const hook = join(cache, "scripts/coordinator-start.mjs");
	mkdirSync(skills);
	// The clone is older than the plugin: its init.py would claim without the first-tab rule.
	const old = join(m.env.HOME, "old/packages/tenantext/skills/herdr");
	mkdirSync(join(old, "scripts"), { recursive: true });
	writeFileSync(join(old, "scripts/init.py"), "");
	symlinkSync(old, join(skills, "herdr"));
	assert.deepEqual(m.hook(hook, { source: "startup" }), [0, "", ""]);
	await idle(m);
	rmSync(join(skills, "herdr"));
	symlinkSync(join(KIT, ".."), join(skills, "herdr"));
	assert.deepEqual(m.hook(hook, { source: "startup" }), [0, "", ""]);
	await claimed(m);
});

test("agy: a subagent and a print run claim nothing", { skip: !existsSync(AGY_HOOK) }, async t => {
	const m = machine(t);
	assert.deepEqual(m.hook(AGY_HOOK, { conversationId: "c2", rootConversationId: "c1" }), [0, "{}\n", ""]);
	// The parent of the hook is a program with the argument `-p`, as in a print run of agy.
	const parent = join(m.bin, "print-run.sh");
	writeFileSync(parent, '"$1" "$2"\nexit $?\n');
	const print = spawnSync("/bin/sh", [parent, process.execPath, AGY_HOOK, "-p"], { input: JSON.stringify(AGY_INPUT), encoding: "utf8", env: m.env });
	assert.deepEqual([print.status, print.stdout], [0, "{}\n"]);
	await idle(m);
});

test("Pi: only a session in the terminal interface of the app claims", async t => {
	const m = machine(t);
	withEnv(t, m.env);
	for (const mode of ["print", "json", "rpc"]) assert.equal(claimAtStart({ mode } as ExtensionContext, KIT), undefined);
	await claimAtStart({ mode: "tui" } as ExtensionContext, KIT);
	await claimed(m);
	process.env.HC_TERMINAL_ID = "";
	assert.equal(claimAtStart({ mode: "tui" } as ExtensionContext, KIT), undefined);
});
