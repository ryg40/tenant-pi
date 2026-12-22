// The check hooks of agent-mail with a stub agent_mail.py in a scratch home: no tracker call.
// One line when mail waits, no line when nothing waits, and no line and no failure when the check fails.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const HOOK = join(here, "..", "claude-code", "scripts", "check-hook.mjs");
// The core edition has no Claude Code plugin: its hook tests skip there.
const NO_HOOK = !existsSync(HOOK) && "no claude-code/ in this tree";
const EXTENSION = join(here, "..", "extensions", "agent-mail", "index.ts");
const LINE = "agent-mail: 1 unread (#7)";

// The stub prints the line for STUB_MODE=mail, nothing for none, and fails for fail. It adds its arguments to
// calls.jsonl, one line for each run.
const STUB = `#!/usr/bin/env python3
import json, os, sys
with open(os.path.join(os.environ["HOME"], "calls.jsonl"), "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
mode = os.environ.get("STUB_MODE", "none")
if mode == "mail":
    print(${JSON.stringify(LINE)})
elif mode == "fail":
    print("agent-mail: tracker network error", file=sys.stderr)
    sys.exit(1)
`;

function scratchHome() {
	const home = mkdtempSync(join(tmpdir(), "agent-mail-hooks-"));
	after(() => rmSync(home, { recursive: true, force: true }));
	const folder = join(home, ".local", "share", "tenant-pi", "agent-mail");
	mkdirSync(folder, { recursive: true });
	writeFileSync(join(folder, "agent_mail.py"), STUB);
	chmodSync(join(folder, "agent_mail.py"), 0o755);
	return home;
}

function calls(home) {
	try {
		return readFileSync(join(home, "calls.jsonl"), "utf8").split("\n").filter(Boolean).map((line) => JSON.parse(line));
	} catch {
		return [];
	}
}

function runHook(home, mode) {
	return spawnSync(process.execPath, [HOOK], { env: hookEnv(home, mode), input: "{}", encoding: "utf8" });
}

function hookEnv(home, mode) {
	// The failure stamp goes to the scratch home also when the Pi test keeps the variables of the host.
	return { PATH: process.env.PATH, HOME: home, STUB_MODE: mode, AGENT_MAIL_ROLE: "worker",
		AGENT_MAIL_CACHE_DIR: join(home, ".cache", "agent-mail") };
}

test("Claude Code hook: one line when mail waits, none when nothing waits or the check fails", { skip: NO_HOOK }, () => {
	const home = scratchHome();
	for (const [mode, expected] of [["mail", LINE + "\n"], ["none", ""], ["fail", ""]]) {
		const done = runHook(home, mode);
		assert.equal(done.status, 0, mode);
		assert.equal(done.stdout, expected, mode);
		if (mode === "mail") {
			const args = calls(home).at(-1);
			assert.equal(args[args.indexOf("--role") + 1], "worker");
			assert.ok(args.includes("--trusted-only"));
		}
	}
});

test("Claude Code hook: a check after a failure within 5 minutes does not run the command", { skip: NO_HOOK }, () => {
	const home = scratchHome();
	for (let run = 0; run < 2; run += 1) {
		const done = runHook(home, "fail");
		assert.equal(done.status, 0);
		assert.equal(done.stdout, "");
	}
	assert.equal(calls(home).length, 1);
});

test("Pi extension: one message when mail waits, none when nothing waits or the check fails", async () => {
	const handlers = {};
	const { default: agentMail } = await import(EXTENSION);
	agentMail({ on: (name, handler) => { handlers[name] = handler; } });
	const home = scratchHome();
	const saved = { ...process.env };
	try {
		for (const [mode, expected] of [["mail", LINE], ["none", undefined], ["fail", undefined]]) {
			Object.assign(process.env, hookEnv(home, mode));
			const result = await handlers.before_agent_start({ type: "before_agent_start" }, { cwd: home });
			assert.equal(result?.message?.content, expected, mode);
		}
	} finally {
		for (const key of Object.keys(process.env)) if (!(key in saved)) delete process.env[key];
		Object.assign(process.env, saved);
	}
});
