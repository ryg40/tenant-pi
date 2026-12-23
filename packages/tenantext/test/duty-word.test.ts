import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import test from "node:test";

const SCRIPTS = join(import.meta.dirname, "..", "claude-code", "scripts");
const AGY_HOOK = join(import.meta.dirname, "..", "..", "agy", "hooks", "duty-word.mjs");

/** The real hooks and the real duty.py with a fake `herdr-core`: this process is the coordinator terminal tA of the space sp1. */
test("a held ledger lock and a missing script let the prompt go on, and the text is a note or a missed note", async t => {
	const root = mkdtempSync(join(tmpdir(), "duty-word-test-")), state = join(root, "state"), folder = join(state, "spaces", "core-sp1");
	const holder = spawn("python3", ["-c", "import fcntl,os,sys;f=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600);fcntl.flock(f,2);print(1,flush=True);sys.stdin.read()",
		join(folder, "tasks.lock")], { stdio: ["pipe", "pipe", "inherit"], cwd: (mkdirSync(folder, { recursive: true, mode: 0o700 }), root) });
	t.after(() => { holder.kill(); rmSync(root, { recursive: true, force: true }); });
	for (const dir of [join(root, "bin"), join(state, "panes")]) mkdirSync(dir, { recursive: true });
	const terminal = { address: "tA", state: "live", created_ms: 5, pid: process.pid, labels: { "herdr.space": "sp1", "herdr.tab": "tb1", "skill.role": "coordinator" } };
	writeFileSync(join(root, "bin/herdr-core"), `#!/bin/sh\ncat <<'E'\n${JSON.stringify(terminal)}\nE\n`, { mode: 0o700 });
	writeFileSync(join(state, "panes/tA.json"), JSON.stringify({ backend: "herdr-core", role: "coordinator", workspace_id: "sp1", created_ms: 5 }));
	const run = (hook: string, input: object) => spawnSync("node", [hook], { input: JSON.stringify(input), encoding: "utf8", timeout: 60_000,
		env: { PATH: `${join(root, "bin")}:${process.env.PATH}`, HOME: root, HERDR_SKILL_STATE_DIR: state, HC_TERMINAL_ID: "tA" } });
	/** The notes, and one entry for each missed note: a slow computer can start the script after the limit of the hook. */
	const texts = () => {
		const file = join(folder, "tasks.json"), missed = join(folder, "missed-words");
		return [...existsSync(file) ? Object.values(JSON.parse(readFileSync(file, "utf8")).duties as Record<string, { text: string }>).map(row => row.text) : [],
			...existsSync(missed) ? readdirSync(missed).filter(name => name.endsWith(".json")).map(() => "missed") : []];
	};
	await once(holder.stdout, "data");
	const typed = { hook_event_name: "UserPromptSubmit", prompt: "no push" }, alone = join(root, "alone");
	for (const file of ["duty-word.mjs", "duty-word-run.mjs"]) cpSync(join(SCRIPTS, file), join(alone, file));
	const missing = run(join(alone, "duty-word.mjs"), typed);
	assert.deepEqual([missing.status, missing.stdout], [0, ""]);
	assert.ok(missing.stderr.trim());
	const calls: [string, object, string][] = [[join(SCRIPTS, "duty-word.mjs"), typed, ""]];
	if (existsSync(AGY_HOOK)) calls.push([AGY_HOOK, { conversationId: "c1", invocationNum: 0, initialNumSteps: 1, lastUserInput: "no push" }, "{}\n"]);
	for (const [hook, input, stdout] of calls) {
		const held = run(hook, input); // it returns while the lock is held
		assert.deepEqual([held.status, held.stdout], [0, stdout], held.stderr);
	}
	assert.ok(!texts().includes("no push"));
	holder.stdin.end();
	for (const end = Date.now() + 60_000; texts().length < calls.length && Date.now() < end;) await sleep(50);
	assert.equal(texts().length, calls.length);
	assert.ok(texts().every(text => text === "no push" || text === "missed"));
});

test("agy: a text that comes again with a notice is one note, and in doubt each input is a note", { skip: !existsSync(AGY_HOOK) }, t => {
	const root = mkdtempSync(join(tmpdir(), "duty-word-agy-")), state = join(root, "state"), transcript = join(root, "transcript.jsonl");
	t.after(() => rmSync(root, { recursive: true, force: true }));
	for (const dir of [join(root, "bin"), join(state, "panes")]) mkdirSync(dir, { recursive: true });
	const terminal = { address: "tA", state: "live", created_ms: 5, pid: process.pid, labels: { "herdr.space": "sp1", "herdr.tab": "tb1", "skill.role": "coordinator" } };
	writeFileSync(join(root, "bin/herdr-core"), `#!/bin/sh\ncat <<'E'\n${JSON.stringify(terminal)}\nE\n`, { mode: 0o700 });
	writeFileSync(join(state, "panes/tA.json"), JSON.stringify({ backend: "herdr-core", role: "coordinator", workspace_id: "sp1", created_ms: 5 }));
	/** The number of notes after a turn that starts at the step count `steps`. */
	const notes = (steps: number, transcriptPath = transcript) => {
		const input = { conversationId: "c1", invocationNum: 0, initialNumSteps: steps, lastUserInput: "no push", transcriptPath };
		const done = spawnSync("python3", ["-B", join(import.meta.dirname, "..", "skills/herdr/scripts/duty.py"), "word", "--hook", "agy", "--parent", String(process.pid)],
			{ input: JSON.stringify(input), encoding: "utf8", timeout: 60_000, env: { PATH: `${join(root, "bin")}:${process.env.PATH}`, HOME: root, HERDR_SKILL_STATE_DIR: state, HC_TERMINAL_ID: "tA" } });
		assert.equal(done.status, 0, done.stderr);
		return Object.keys(JSON.parse(readFileSync(join(state, "spaces/core-sp1/tasks.json"), "utf8")).duties).length;
	};
	const TYPED = ["USER_EXPLICIT", "USER_INPUT"], NOTICE = ["SYSTEM", "SYSTEM_MESSAGE"], MODEL = ["MODEL", "PLANNER_RESPONSE"], HOOK = ["SYSTEM_SDK", "USER_INPUT"];
	const write = (...rows: string[][]) => writeFileSync(transcript, rows.map(([source, type], step_index) => `${JSON.stringify({ step_index, source, type })}\n`).join(""));
	write(TYPED, NOTICE, MODEL);
	assert.equal(notes(1), 1);
	write(TYPED, NOTICE, MODEL, NOTICE);
	assert.equal(notes(3), 1); // the end of a background command
	write(TYPED, NOTICE, MODEL, NOTICE, HOOK, MODEL);
	assert.equal(notes(6), 1); // a hook of agy added an input of its own
	assert.equal(notes(7), 2); // the row of a new input is not there yet
	write(TYPED, NOTICE, MODEL, NOTICE, HOOK, MODEL, MODEL, TYPED, NOTICE, MODEL, TYPED);
	assert.equal(notes(8), 3); // the same text typed again, and the next input is there already
	assert.equal(notes(11), 4);
	assert.equal(notes(20, join(root, "none")), 5);
	write(MODEL, MODEL);
	assert.equal(notes(2), 6); // no typed text in the part that is read
	write(MODEL, MODEL, MODEL);
	assert.equal(notes(3), 7);
	// The part that is read starts inside a text of brackets, and a whole row has deep nesting.
	writeFileSync(transcript, `{"step_index":1,"content":"${"[".repeat(8 * 1024 * 1024)}"}\n{"step_index":2,"content":${"[".repeat(100_000)}${"]".repeat(100_000)}}\n`
		+ '{"step_index":3,"source":"USER_EXPLICIT","type":"USER_INPUT"}\n');
	assert.equal(notes(4), 8);
	write(TYPED, NOTICE, MODEL, MODEL, ["USER_EXPLICIT", ""]);
	assert.equal(notes(5), 9); // the same text typed again, and the row of its step is damaged
});
