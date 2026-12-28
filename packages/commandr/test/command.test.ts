import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, rmSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";

const entry = join(import.meta.dirname, "../commandr.mjs");

function scratch(t: TestContext) {
	const home = mkdtempSync(join(tmpdir(), "commandr-home-"));
	t.after(() => rmSync(home, { recursive: true, force: true }));
	return home;
}

function run(home: string, command: string, script = entry, settings = {}) {
	// Only doctor can run child programs. Its Node syntax checks inherit the read-only permissions.
	const env = { HOME: home, COMMANDR_MACHINE: "local", PATH: `${home}:/usr/local/bin:/usr/bin:/bin`, NODE_OPTIONS: "--permission --allow-fs-read=*", ...settings };
	const args = command === "doctor" ? ["--allow-child-process"] : [];
	if (command === "pass") {
		const state = join(home, ".local/state/commandr");
		// The folder does not yet exist, so Node needs both its name and a pattern for its contents.
		args.push(`--allow-fs-write=${state}`, `--allow-fs-write=${state}/*`);
		// The permission model turns `fchmod` off, also for a file that the process can write. A stand-in keeps the write limits.
		const noChmod = join(home, "no-fchmod.cjs");
		writeFileSync(noChmod, 'require("node:fs").fchmodSync = () => {}; require("node:module").syncBuiltinESMExports();');
		args.push("--require", noChmod);
	}
	return spawnSync(process.execPath, [...args, script, command], {
		cwd: home, env, encoding: "utf8",
	});
}

test("only pass writes, and only inside the Commandr state folder", (t) => {
	const home = scratch(t);
	const input = join(home, ".local/state/herdr-app/chat-requests");
	mkdirSync(input, { recursive: true });
	// A closed card exercises intake without a pane lookup.
	const id = `req_${"a".repeat(32)}`;
	writeFileSync(join(input, `${id}.json`), JSON.stringify({
		v: 1, type: "request.open", id, kind: "permission", session: "session", terminal: "term",
		status: "closed", created_at: new Date().toISOString(), tool: "read", arg: "notes",
	}));
	for (const command of ["doctor", "pass", "queue", "status", "doctor"]) {
		const result = run(home, command);
		assert.equal(result.status, 0, result.stderr);
		if (command === "status") assert.ok(JSON.parse(result.stdout).lastPass);
	}
});

test("a Node 22 launcher uses the selected Node 24 or refuses to run", (t) => {
	const home = scratch(t);
	const old = join(home, "node");
	writeFileSync(join(home, "old.cjs"), 'Object.defineProperty(process.versions, "node", { value: "22.0.0" });');
	writeFileSync(old, `#!/bin/sh
if [ "$1" = --version ]; then echo v22.0.0; exit 0; fi
exec "$REAL_NODE" --require "$HOME/old.cjs" "$@"
`, { mode: 0o700 });
	const status = (node: string) => spawnSync(entry, ["status"], {
		cwd: home, encoding: "utf8", timeout: 10000,
		env: { HOME: home, PATH: home, REAL_NODE: process.execPath, COMMANDR_NODE: node, COMMANDR_MACHINE: "local" },
	});
	const result = status(process.execPath);
	assert.equal(result.status, 0, result.stderr);
	assert.equal(JSON.parse(result.stdout).lastPass, null);
	assert.equal(status(old).status, 1);
});

test("doctor rejects a damaged core, an unrecoverable lock and invalid settings", (t) => {
	const home = scratch(t);
	const script = join(home, "commandr.mjs");
	cpSync(entry, script);
	for (const part of ["orders.mjs", "tell.mjs", "record", "watch", "heavy", "copy", "export"]) cpSync(join(import.meta.dirname, "..", part), join(home, part), { recursive: true });
	const core = join(home, "commandr-core");
	cpSync(join(import.meta.dirname, "../commandr-core"), core, { recursive: true });
	const check = (settings = {}) => run(home, "doctor", script, settings).status;
	assert.equal(check(), 0);
	// `script` is a file, so it cannot be the input folder or hold the store.
	for (const settings of [{ COMMANDR_DRY_SPACES: "bad" }, { COMMANDR_MACHINE: "bad name" },
		{ COMMANDR_REQUESTS_ROOT: script }, { COMMANDR_STATE_ROOT: join(script, "store") }]) {
		assert.equal(check(settings), 1, JSON.stringify(settings));
	}
	const state = join(home, ".local/state/commandr");
	mkdirSync(state, { recursive: true });
	const lock = join(state, "pass.lock");
	writeFileSync(lock, "");
	assert.equal(check(), 1);
	unlinkSync(lock);
	const settings = join(state, "settings.json");
	for (const bad of [{ machines: "not a list" }, { watch: { size: "x" } }, { heavy: { limit: 0 } }, { copy: {} }, { tell: {} }]) {
		writeFileSync(settings, JSON.stringify(bad));
		assert.equal(check(), 1, JSON.stringify(bad));
	}
	unlinkSync(settings);
	assert.equal(check({ PATH: home }), 1); // no python3
	const cli = join(core, "cli.mjs");
	writeFileSync(cli, "const =");
	assert.equal(check(), 1);
	cpSync(join(import.meta.dirname, "../commandr-core/cli.mjs"), cli);
	unlinkSync(join(core, "policy.md"));
	assert.equal(check(), 1);
});
