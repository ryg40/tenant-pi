import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const PLUGIN = join(import.meta.dirname, "..", "claude-code");
const { hooks } = JSON.parse(readFileSync(join(PLUGIN, "hooks/hooks.json"), "utf8"));

// A pseudo terminal with a Node process in the place of Claude Code. It runs the hook commands as Claude Code does: in a
// shell, one event after the other on standard input. What reaches the terminal comes back on standard output.
const TERMINAL = `import os, pty, sys
pid, fd = pty.fork()
if pid == 0:
    os.execvp(sys.argv[1], sys.argv[1:])
while True:
    try:
        data = os.read(fd, 4096)
    except OSError:
        break
    if not data:
        break
    os.write(1, data)
os.waitpid(pid, 0)`;
const CLAUDE = `const fs = require("node:fs"), path = require("node:path");
for (const [command, input] of JSON.parse(process.argv[1])) {
	const run = require("node:child_process").spawnSync("/bin/sh", ["-c", command], { input });
	process.stdout.write("<exit " + run.status + " output [" + run.stdout + run.stderr + "]>");
	// For the next event, this one (LATER: its time in the order file) started a minute later than it did: the next one is then the late run of an older event.
	for (const folder of fs.readdirSync(process.env.XDG_RUNTIME_DIR)) for (const name of fs.readdirSync(path.join(process.env.XDG_RUNTIME_DIR, folder))) {
		const file = path.join(process.env.XDG_RUNTIME_DIR, folder, name), note = JSON.parse(fs.readFileSync(file, "utf8")), time = process.env.LATER;
		if (time in note) fs.writeFileSync(file, JSON.stringify({ ...note, [time]: note[time] + 60 }));
	}
}`;
const QUIET = "<exit 0 output []>";

/** What the hook writes to one terminal for these events, and the names in its scratch XDG_RUNTIME_DIR. */
function terminal(t: test.TestContext, events: [event: string, session: string][], extra: NodeJS.ProcessEnv = {}) {
	const runtime = mkdtempSync(join(tmpdir(), "session-record-"));
	t.after(() => rmSync(runtime, { recursive: true, force: true }));
	const steps = events.map(([event, session]) => [
		hooks[event].flatMap((row: { hooks: { command: string }[] }) => row.hooks.map((hook) => hook.command)).find((line: string) => /session-record\.py/.test(line)),
		JSON.stringify({ hook_event_name: event, session_id: session, transcript_path: `/sessions/${session}.jsonl` }),
	]);
	const env = { ...process.env, XDG_RUNTIME_DIR: runtime, CLAUDE_PLUGIN_ROOT: PLUGIN, CLAUDE_CODE_ENTRYPOINT: "cli", HC_TERMINAL_ID: "t1", ...extra };
	const run = spawnSync("python3", ["-c", TERMINAL, process.execPath, "-e", CLAUDE, JSON.stringify(steps)], { env, encoding: "utf8", timeout: 30_000 });
	assert.equal(run.status, 0, run.stderr);
	return { shown: run.stdout, files: readdirSync(runtime) };
}

const b64 = (text: string) => Buffer.from(text).toString("base64");
const named = (session: string) =>
	`\x1b]7501;id=desktop-chat:state=idle:app=claude-code:title=${b64(session)}:msg=${b64(`/sessions/${session}.jsonl`)}\x1b\\${QUIET}`;

test("a start names the session on the terminal of Claude Code, and the end clears it", (t) => {
	const { shown } = terminal(t, [["SessionStart", "s1"], ["SessionEnd", "s1"]]);
	assert.equal(shown, `${named("s1")}\x1b]7501;id=desktop-chat:state=clear\x1b\\${QUIET}`);
});

test("a late run of an older event writes nothing over the newer record", (t) => {
	const { shown } = terminal(t, [["SessionStart", "s2"], ["SessionEnd", "s1"], ["SessionStart", "s1"]], { LATER: "t" });
	assert.equal(shown, named("s2") + QUIET + QUIET);
	// The end of s1 also when its run starts after the start of s2.
	assert.equal(terminal(t, [["SessionStart", "s2"], ["SessionEnd", "s1"]]).shown, named("s2") + QUIET);
	// s1 was killed, and the end of s2 takes its turn before the slow start of s2: s2 has ended too.
	const killed = terminal(t, [["SessionStart", "s1"], ["SessionEnd", "s2"], ["SessionStart", "s2"]], { LATER: "ended_t" });
	assert.equal(killed.shown, `${named("s1")}${QUIET}\x1b]7501;id=desktop-chat:state=clear\x1b\\${QUIET}`);
});

test("outside a terminal of herdr-core nothing is written", (t) => {
	assert.deepEqual(terminal(t, [["SessionStart", "s1"]], { HC_TERMINAL_ID: "" }), { shown: QUIET, files: [] });
});
