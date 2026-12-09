// The Claude Code panel of the kit: the watch row against watchLine() of the agy status line, and its key bindings.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { cpSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";

import { type WatchIo, watchFolder, watchRow } from "../claude-code/hooks/watch-row.ts";

const root = join(import.meta.dirname, "..", "..", "..");
const agyScript = join(root, "packages/agy/scripts/statusline-ops-footer.mjs");
const installScript = join(import.meta.dirname, "..", "claude-code", "install-statusline.mjs");

function scratch(t: TestContext): string {
	const dir = mkdtempSync(join(tmpdir(), "claude-panel-test-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	return dir;
}

// The calls of the panel, served by node:fs; a process check as the status lines do it (EPERM: alive).
const nodeIo: WatchIo = {
	list: async folder => readdirSync(folder).map(name => ({ name, isFile: lstatSync(join(folder, name)).isFile() })),
	read: async path => readFileSync(path, "utf8"),
	alive: async pid => {
		try {
			process.kill(pid, 0);
			return true;
		} catch (error) {
			return (error as NodeJS.ErrnoException).code === "EPERM";
		}
	},
	remove: async path => unlinkSync(path),
};

// The agy status line is in the full edition only: a clone without the agy package (the core edition) skips the case.
test("the watch row gives the text of watchLine() of the agy status line and handles the records the same way", { skip: !existsSync(agyScript) && "no packages/agy in this edition" }, async (t) => {
	const dir = scratch(t);
	const sleeper = spawn(process.execPath, ["-e", "setTimeout(() => {}, 60000)"], { stdio: "ignore" });
	t.after(() => sleeper.kill());
	const dead = spawnSync(process.execPath, ["-e", ""]).pid;
	const now = Date.now();
	const record = (pid: number, fields: Record<string, unknown>) => JSON.stringify({ watcher: "t9", target: "t10", pid, timeout: 600, ...fields });
	const sets: Record<string, Record<string, string>> = {
		one: {
			[`${process.pid}.json`]: record(process.pid, { name: "proj/worker1", started: now / 1000 - 90 }),
			[`${dead}.json`]: record(dead, { name: "proj/gone", started: now / 1000 - 30 }),
			"7.json": JSON.stringify({ other: true }),
			"8.json": "{ broken",
			[`${process.ppid}.json`]: record(process.pid, { name: "proj/wrong-pid", started: now / 1000 - 30 }),
		},
		three: {
			[`${process.pid}.json`]: record(process.pid, { target: "t11", name: 7, started: now / 1000 - 4000, timeout: 7200 }),
			[`${process.ppid}.json`]: record(process.ppid, { name: "proj/\u0007reviewer\u009b1", started: now / 1000 - 5 }),
			"1.json": record(1, { name: "proj/old", started: now / 1000 - 5000, timeout: 60 }),
		},
		four: Object.fromEntries([process.pid, process.ppid, 1, sleeper.pid ?? 0].map((pid, n) =>
			[`${pid}.json`, record(pid, { name: `proj/w${n}`, started: now / 1000 - 60 * (n + 1), timeout: 3600 })])),
	};
	for (const [name, files] of Object.entries(sets)) {
		// One copy of the folder for each side, so a removal on one side cannot hide a record from the other.
		const state = { panel: join(dir, name, "panel"), agy: join(dir, name, "agy") };
		const folder = (side: string) => watchFolder({ HC_TERMINAL_ID: "t9", HERDR_SKILL_STATE_DIR: side }) ?? "";
		mkdirSync(folder(state.panel), { recursive: true });
		mkdirSync(join(folder(state.panel), "9.json"));
		for (const [file, text] of Object.entries(files)) writeFileSync(join(folder(state.panel), file), text);
		cpSync(state.panel, state.agy, { recursive: true });

		const panel = await watchRow(folder(state.panel), now, nodeIo);
		const out = spawnSync(process.execPath, ["--no-warnings", "--input-type=module", "-e",
			`const { watchLine } = await import(${JSON.stringify(agyScript)}); process.stdout.write(JSON.stringify(watchLine(process.env, ${now}) ?? null));`],
		{ env: { PATH: process.env.PATH, HOME: dir, HC_TERMINAL_ID: "t9", HERDR_SKILL_STATE_DIR: state.agy }, encoding: "utf8" });
		assert.equal(out.status, 0, out.stderr);
		assert.equal(panel ?? null, JSON.parse(out.stdout), name);
		assert.deepEqual(readdirSync(folder(state.panel)).sort(), readdirSync(folder(state.agy)).sort(), name);
	}
});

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
