// Which store each command uses, and that no command writes into a store of a newer format.
import assert from "node:assert/strict";
import { execFile, spawn, spawnSync } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmdirSync, rmSync, statSync, utimesSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";

const entry = join(import.meta.dirname, "../commandr.mjs");

function world(t: TestContext) {
	const home = mkdtempSync(join(tmpdir(), "commandr-stores-"));
	t.after(() => rmSync(home, { recursive: true, force: true }));
	const input = join(home, "in"), state = join(home, ".local/state/commandr"), project = join(home, ".claude/projects/-proj");
	for (const d of [input, project]) mkdirSync(d, { recursive: true });
	// A stand-in `hc`: one live pane, with the session `s1`.
	writeFileSync(join(home, "hc"), `#!/bin/sh
case "$1" in
ls) echo '{"terminals":[{"address":"t1","agent":"claude-code","state":"live"}]}';;
get) echo '{"labels":{"herdr.space":"sp1","where":"proj / 1"},"records":{"desktop-chat":{"title":"s1"}}}';;
esac
`, { mode: 0o700 });
	const env: Record<string, string> = { HOME: home, PATH: `${home}:/usr/bin:/bin`, COMMANDR_MACHINE: "host1", COMMANDR_REQUESTS_ROOT: input };
	const id = `req_${"a".repeat(32)}`;
	writeFileSync(join(input, `${id}.json`), JSON.stringify({
		v: 1, type: "request.open", id, session: "s1", terminal: "t1", kind: "question", agent: "claude", status: "pending", tool_call_id: "call_1",
		questions: [{ question: "Which step comes next?", header: "Next", multi_select: false,
			options: [{ label: "Run the tests (Recommended)", description: "a step in the worktree" }, { label: "Stop", description: "" }] }],
		created_at: new Date().toISOString(), expires_at: new Date(Date.now() + 600_000).toISOString(),
	}));
	writeFileSync(join(project, "s1.jsonl"), `${JSON.stringify({ type: "assistant", timestamp: new Date().toISOString(), message: { role: "assistant", content: [
		{ type: "tool_use", id: "call_1", name: "AskUserQuestion", input: { questions: [{ question: "Which step comes next?", header: "Next", multiSelect: false,
			options: [{ label: "Run the tests (Recommended)" }, { label: "Stop" }] }] } }] } })}\n`);
	return {
		home, state, env,
		run: (args: string[], extra: Record<string, string> = {}) => spawnSync(process.execPath, [entry, ...args], { env: { ...env, ...extra }, encoding: "utf8", timeout: 60_000 }),
	};
}

/** The text of a file, or null for a folder or no file. */
function textOf(file: string) {
	try { return readFileSync(file, "utf8"); }
	catch (error) {
		if (["EISDIR", "ENOENT"].includes((error as NodeJS.ErrnoException).code ?? "")) return null;
		throw error;
	}
}

// Each path below `dir` with its bytes and its time of change.
const tree = (dir: string) => (readdirSync(dir, { recursive: true }) as string[]).sort()
	.map((name) => [name, statSync(join(dir, name)).mtimeMs, textOf(join(dir, name))]);

test("a store of a newer format stops each command that writes to it, and stays as it was", (t) => {
	const w = world(t), dry = join(w.state, "dryrun"), record = join(w.state, "record");
	// A server that nobody asks: the store stops the command before the request.
	const model = { COMMANDR_HEADSTART_URL: "http://127.0.0.1:9/" };
	for (const args of [["pass"], ["dryrun", "--once"], ["record", "pass"]]) assert.equal(w.run(args).status, 0, args.join(" "));
	writeFileSync(join(w.state, "headstart.jsonl"), "");
	const question = join("questions", readdirSync(join(w.state, "questions"))[0]);
	// The next format of each kind: a question and `staged.json` have the format 2, and each other file the format 1.
	const next = (name: string) => (name === question || name === "staged.json" ? 3 : 2);
	// A line file gets one more line, and another file gets the new number beside what it holds.
	const newer = (had: string, name: string) => (name.endsWith(".jsonl") ? `${had}{"v":${next(name)},"id":"x","n":9}\n`
		: JSON.stringify({ ...JSON.parse(had || "{}"), v: next(name) }));
	const large = (size: number) => (had: string, name: string) => `${name.endsWith(".jsonl") ? had : ""}${JSON.stringify({ v: next(name), more: "x".repeat(size) })}\n`;
	const cases: [string[], string, string, typeof newer][] = [
		[["pass"], w.state, question, newer], [["pass"], w.state, "staged.json", newer], [["pass"], w.state, "machines.json", newer], [["pass"], w.state, "journal.jsonl", newer],
		[["headstart"], w.state, question, newer], [["headstart"], w.state, "headstart.jsonl", newer],
		[["dryrun", "--once"], dry, question, newer], [["dryrun", "--once"], dry, "dryrun.json", newer], [["dryrun", "--once"], dry, "dryrun.jsonl", newer],
		[["dryrun", "--once"], dry, "judge.jsonl", newer], [["dryrun-report"], dry, "dryrun.jsonl", newer], [["dryrun-report"], dry, question, newer],
		[["record", "pass"], record, "record.jsonl", newer], [["record", "pass"], record, "passes.jsonl", newer], [["record", "loop", "--every", "10"], record, "record.jsonl", newer],
		// A newer format that a short look does not see: a large file, a large line, and a line before a torn line.
		[["pass"], w.state, question, large(262_144)], [["pass"], w.state, "journal.jsonl", large(1_048_576)],
		[["pass"], w.state, "journal.jsonl", (had, name) => `${newer(had, name)}{"at":`],
		[["record", "pass"], record, "passes.jsonl", (had) => `${had}{"v":2,"ti`],
		// The same key, written with an escape.
		[["pass"], w.state, "journal.jsonl", (had) => `${had}{"\\u0076":2}\n`],
	];
	for (const [args, root, name, change] of cases) {
		const file = join(root, name), had = textOf(file);
		writeFileSync(file, change(had ?? "", name));
		const before = tree(w.state), result = w.run(args, model);
		assert.equal(result.status, 1, `${args.join(" ")}, ${name}: ${result.stdout}${result.stderr}`);
		assert.deepEqual(tree(w.state), before, `${args.join(" ")}, ${name}`);
		if (had === null) rmSync(file);
		else writeFileSync(file, had);
	}
	// A question that cannot be read: its format is not known.
	const unread = join(w.state, "questions", `q_${"0".repeat(16)}.json`);
	mkdirSync(unread);
	const before = tree(w.state);
	assert.equal(w.run(["pass"]).status, 1);
	assert.deepEqual(tree(w.state), before);
	rmdirSync(unread);
	// A torn last line below known lines is no newer format: the next append ends it, and no earlier line changes.
	const journal = join(w.state, "journal.jsonl"), torn = `${readFileSync(journal, "utf8")}{"at":`;
	writeFileSync(journal, torn);
	assert.equal(w.run(["pass"]).status, 0);
	assert.equal(readFileSync(journal, "utf8").startsWith(`${torn}\n`), true);
	// The same stores with their own format: each command goes on.
	for (const args of [["pass"], ["dryrun", "--once"], ["record", "pass"]]) assert.equal(w.run(args).status, 0, args.join(" "));
});

test("the recorder keeps a store that is in use, by its new and its old setting, and a dry run leaves the store of the pass alone", (t) => {
	const w = world(t), old = join(w.home, "old-store");
	mkdirSync(old, { mode: 0o700 });
	// A row as the first version wrote it, with a field that this version does not know.
	const row = { id: "host1:gone-row", asked_at: "2026-01-02T03:04:05.000Z", machine: "host1", question: "Before?", options: ["Yes (Recommended)", "No"],
		recommended: "Yes (Recommended)", class: "choice", starts_action: "none", would_answer: "Yes (Recommended)", owner_answer: "No", result: "other_option",
		first_seen: "2026-01-02T03:04:05.000Z", note: "kept" };
	writeFileSync(join(old, "record.jsonl"), `${JSON.stringify(row)}\n`);
	const rows = () => readFileSync(join(old, "record.jsonl"), "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
	for (const name of ["COMMANDR_RECORD_ROOT", "PICOMMANDR_RECORD_ROOT"]) {
		const result = w.run(["record", "pass"], { [name]: old });
		assert.equal(result.status, 0, result.stderr);
		assert.deepEqual([rows().length, rows()[0]], [2, row], name);
	}
	assert.equal(existsSync(w.state), false);
	// A relative path would make a new store in each folder of a call.
	assert.equal(w.run(["record", "pass"], { COMMANDR_RECORD_ROOT: "store" }).status, 1);

	assert.equal(w.run(["pass"]).status, 0);
	const before = tree(w.state);
	assert.equal(w.run(["dryrun", "--once"]).status, 0);
	const after = tree(w.state).filter(([name]) => !String(name).startsWith("dryrun"));
	assert.deepEqual(after, before);
	assert.equal(existsSync(join(w.state, "dryrun/dryrun.jsonl")), true);
});

test("a signal to a launcher of an older Node ends the loop that it started", async (t) => {
	const w = world(t), pidFile = join(w.home, "pid");
	writeFileSync(join(w.home, "old.cjs"), 'Object.defineProperty(process.versions, "node", { value: "22.0.0" });');
	// The Node 24 of the restart: it writes its process number, then runs the command.
	const node = join(w.home, "node24");
	writeFileSync(node, `#!/bin/sh\nif [ "$1" = --version ]; then echo v24.0.0; exit 0; fi\necho $$ > "${pidFile}"\nexec "${process.execPath}" "$@"\n`, { mode: 0o700 });
	const launcher = spawn(process.execPath, ["--require", join(w.home, "old.cjs"), entry, "record", "loop", "--every", "3600"], {
		env: { HOME: w.home, PATH: `${w.home}:/usr/bin:/bin`, COMMANDR_MACHINE: "host1", COMMANDR_NODE: node }, stdio: "ignore" });
	const exit = new Promise((done) => launcher.once("exit", (code) => done(code)));
	const until = async (what: string, ready: () => boolean) => {
		for (const end = Date.now() + 20_000; !ready(); await new Promise((r) => setTimeout(r, 50))) assert.ok(Date.now() < end, what);
	};
	const passes = join(w.state, "record/passes.jsonl");
	await until("the first pass", () => existsSync(pidFile) && existsSync(passes) && !existsSync(join(w.state, "record/record.lock")));
	const pid = Number(readFileSync(pidFile, "utf8"));
	t.after(() => { try { process.kill(pid, "SIGKILL"); } catch { /* ended */ } });
	launcher.kill("SIGTERM");
	assert.equal(await exit, 143);
	assert.throws(() => process.kill(pid, 0));
});

// Writes a module that a command loads first (`NODE_OPTIONS`), and gives the setting for it.
function preload(w: ReturnType<typeof world>, text: string) {
	const file = join(w.home, "first.cjs");
	writeFileSync(file, text);
	return { NODE_OPTIONS: `--require ${JSON.stringify(file)}` };
}

// At the first wait of a loop, whatever its length: a newer commandr replaces the text of `file`, and `seen` gets a copy of
// the store. Then `then` runs. A second wait means that the loop went on: the process ends with 9.
const atFirstWait = (w: ReturnType<typeof world>, root: string, file: string, change: string, then: string) => preload(w, `
const fs = require("node:fs"), { setTimeout: wait } = globalThis;
let waits = 0;
globalThis.setTimeout = (fn, ms, ...rest) => {
	if (waits++) process.exit(9);
	const file = ${JSON.stringify(file)}, had = fs.readFileSync(file, "utf8");
	fs.writeFileSync(file, ${change});
	fs.cpSync(${JSON.stringify(root)}, ${JSON.stringify(join(w.home, "seen"))}, { recursive: true });
	${then}
	return wait(fn, ms, ...rest);
};`);
// The files with their bytes. The lock of the run goes away at its end.
const bytes = (dir: string) => tree(dir).filter(([name]) => name !== "dryrun.lock").map(([name, , text]) => [name, text]);

test("a newer format that comes between two passes ends a dry run before its next write", (t) => {
	const w = world(t), root = join(w.state, "dryrun");
	assert.equal(w.run(["dryrun", "--once"]).status, 0);
	const question = join(root, "questions", readdirSync(join(root, "questions"))[0]);
	const result = w.run(["dryrun"], atFirstWait(w, root, question, "JSON.stringify({ ...JSON.parse(had), v: 3 })", "ms = 0;"));
	assert.equal(result.status, 1, result.stderr);
	assert.deepEqual(bytes(root), bytes(join(w.home, "seen")));
});

test("a newer format that comes between two passes ends a recorder loop before its next write", (t) => {
	const w = world(t), root = join(w.state, "record");
	const result = w.run(["record", "loop", "--every", "10"], atFirstWait(w, root, join(root, "record.jsonl"), "had + '{\"v\":2}\\n'", "ms = 0;"));
	assert.equal(result.status, 1, result.stderr);
	assert.deepEqual(bytes(root), bytes(join(w.home, "seen")));
});

test("a stop signal in the wait does not write over a mark of a newer format", (t) => {
	const w = world(t), root = join(w.state, "dryrun");
	const result = w.run(["dryrun", "--interval", "3600"], atFirstWait(w, root, join(root, "dryrun.json"), "'{\"v\":2}'", 'process.kill(process.pid, "SIGINT");'));
	assert.equal(result.status, 1, result.stderr);
	assert.deepEqual(bytes(root), bytes(join(w.home, "seen")));
});

test("a newer format that comes during a pass stays as it was", (t) => {
	for (const [args, name] of [[["dryrun", "--once"], "dryrun/dryrun.jsonl"], [["record", "pass"], "record/record.jsonl"]] as const) {
		const w = world(t), file = join(w.state, name), hc = join(w.home, "hc"), text = '{"v":2}\n';
		// Each pass asks `hc` for the pane after its first check of the format.
		const [interpreter, ...body] = readFileSync(hc, "utf8").split("\n");
		writeFileSync(hc, [interpreter, `printf '{"v":2}\\n' > "${file}"`, ...body].join("\n"), { mode: 0o700 });
		assert.equal(w.run([...args]).status, 1, name);
		assert.equal(readFileSync(file, "utf8"), text, name);
	}
});

test("a questions folder that cannot be listed stops a pass before its first write", (t) => {
	const w = world(t);
	for (const args of [["pass"], ["dryrun", "--once"]]) assert.equal(w.run(args).status, 0, args.join(" "));
	const failing = preload(w, `const fs = require("node:fs"), { basename } = require("node:path"), list = fs.readdirSync;
fs.readdirSync = (path, ...rest) => {
	if (basename(String(path)) === "questions") throw Object.assign(new Error("stand-in"), { code: "EIO" });
	return list(path, ...rest);
};
require("node:module").syncBuiltinESMExports();`);
	const before = tree(w.state);
	for (const args of [["pass"], ["dryrun", "--once"]]) {
		assert.equal(w.run(args, failing).status, 1, args.join(" "));
		assert.deepEqual(tree(w.state), before, args.join(" "));
	}
});

test("a newer part of a staged change is neither written into the store nor moved away", (t) => {
	const w = world(t), dry = join(w.state, "dryrun");
	for (const args of [["pass"], ["dryrun", "--once"]]) assert.equal(w.run(args).status, 0, args.join(" "));
	const name = readdirSync(join(w.state, "questions"))[0];
	for (const [args, root] of [[["pass"], w.state], [["dryrun", "--once"], dry]] as const) {
		const q = JSON.parse(readFileSync(join(root, "questions", name), "utf8")), line = JSON.stringify({ event: "x" });
		for (const write of [{ q: { ...q, v: 3 }, lines: [line] }, { q, lines: [line, JSON.stringify({ event: "x", v: 2 })] }]) {
			writeFileSync(join(root, "staged.json"), JSON.stringify({ v: 2, writes: [{ q, lines: [line] }, write] }));
			const before = tree(w.state);
			assert.equal(w.run([...args]).status, 1, args.join(" "));
			assert.deepEqual(tree(w.state), before, args.join(" "));
		}
	}
});

test("a bad option value of the recorder reaches neither the store nor another program", (t) => {
	const w = world(t), called = join(w.home, "called");
	writeFileSync(join(w.home, "hc"), `#!/bin/sh\necho "$@" >> "${called}"\nexit 1\n`, { mode: 0o700 });
	for (const args of [["pass", "--on="], ["pass", "--on=--unknown"], ["pass", "--on", "local", "--on", "a b"], ["pass", "--machine-id="],
		["pass", "--machine-id=a/b"], ["loop", "--every", "10", "--on="], ["loop", "--every", "3000000"], ["compare", "--since="], ["compare", "--since", "no-time"]]) {
		assert.equal(w.run(["record", ...args]).status, 2, args.join(" "));
	}
	assert.deepEqual([existsSync(called), existsSync(w.state)], [false, false]);
	// A good name does reach the stand-in.
	assert.equal(w.run(["record", "pass", "--on", "host2"]).status, 0);
	assert.equal(existsSync(called), true);
});

test("a recorder takes a lock over only when the process of the lock has ended", (t) => {
	const w = world(t), record = join(w.state, "record"), lock = join(record, "record.lock");
	assert.equal(w.run(["record", "pass"]).status, 0);
	const old = new Date(Date.now() - 3_600_000), ended = spawnSync("true").pid;
	// The process of this test is alive. A lock with no process number proves nothing.
	for (const text of [String(process.pid), ""]) {
		writeFileSync(lock, text);
		utimesSync(lock, old, old);
		const before = tree(record), result = w.run(["record", "pass"]);
		assert.equal(result.status, 1, text);
		assert.equal(result.stderr.includes(lock), true, text);
		assert.deepEqual(tree(record), before, text);
	}
	writeFileSync(lock, String(ended));
	assert.equal(w.run(["record", "pass"]).status, 0);
	assert.equal(existsSync(lock), false);
});

test("help or an unknown argument runs no command and sends nothing", async (t) => {
	const w = world(t);
	let requests = 0;
	const server = createServer((req, res) => {
		requests += 1;
		req.resume();
		res.end(JSON.stringify({ answers: { q1: { noul: 0.1 } } }));
	});
	await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
	t.after(() => server.close());
	const url = `http://127.0.0.1:${(server.address() as any).port}`;
	const env = { ...w.env, COMMANDR_HEADSTART_URL: url, GLIDE_BASE_URL: url, GLIDE_API_KEY: "stand-in" };
	const run = (args: string[]) => new Promise<number | string | null | undefined>((done) => {
		execFile(process.execPath, [entry, ...args], { env, timeout: 20_000 }, (err) => done(err ? err.code : 0));
	});
	assert.equal(await run(["pass"]), 0);
	const before = tree(w.home);
	for (const command of [["pass"], ["queue"], ["status"], ["doctor"], ["headstart"], ["dryrun", "--once"], ["dryrun-report"],
		["record", "pass"], ["record", "loop", "--every", "10"], ["record", "compare"]]) {
		assert.deepEqual(await Promise.all([["--help"], ["--unknown"], ["extra"]].map((more) => run([...command, ...more]))), [0, 2, 2], command.join(" "));
	}
	assert.deepEqual(tree(w.home), before);
	assert.equal(requests, 0);
	// The same store and address with no such argument: the request goes out.
	assert.equal(await run(["headstart"]), 0);
	assert.equal(requests, 1);
});

test("a missing record is no record with zero rows, and an output shows no path of a model address", (t) => {
	const w = world(t), result = w.run(["record", "compare"]);
	assert.deepEqual([result.status, result.stdout], [1, ""]);
	assert.equal(existsSync(w.state), false);
	const model = { GLIDE_BASE_URL: "http://127.0.0.1:9/private-marker", GLIDE_API_KEY: "stand-in" };
	for (const args of [["doctor"], ["dryrun", "--once"]]) {
		const { status, stdout, stderr } = w.run(args, model);
		assert.equal(status, 0, stderr);
		assert.equal((stdout + stderr).includes("private-marker"), false, args[0]);
	}
});

// A stand-in for `fs.readdirSync` that fails on a folder of this name. With `after`, only once that folder was listed.
const unlisted = (w: ReturnType<typeof world>, name: string, after = "") => preload(w, `const fs = require("node:fs"), { basename } = require("node:path"), list = fs.readdirSync;
let on = ${!after};
fs.readdirSync = (path, ...rest) => {
	if (basename(String(path)) === ${JSON.stringify(after)}) on = true;
	if (on && basename(String(path)) === ${JSON.stringify(name)}) throw Object.assign(new Error("stand-in"), { code: "EIO" });
	return list(path, ...rest);
};
require("node:module").syncBuiltinESMExports();`);
const lastPass = (w: ReturnType<typeof world>) => JSON.parse(readFileSync(join(w.state, "record/passes.jsonl"), "utf8").trimEnd().split("\n").at(-1)!);

test("a session folder that cannot be listed is no folder without questions", (t) => {
	const w = world(t);
	assert.equal(w.run(["record", "pass"], unlisted(w, "-proj")).status, 0);
	assert.equal(lastPass(w).files_skipped, 1);
	assert.equal(w.run(["record", "pass"]).status, 0);
	assert.equal(lastPass(w).files_skipped, 0);
});

test("the line of a recorder pass gives no total of zero for reads that failed", (t) => {
	const w = world(t), hc = join(w.home, "hc"), good = readFileSync(hc, "utf8");
	const parts = (args: string[], extra = {}) => {
		const { status, stdout, stderr } = w.run(["record", "pass", ...args], extra);
		assert.equal(status, 0, stderr);
		assert.match(stdout, / files .* \| /);
		return stdout.split(" | ");
	};
	const totals = (args: string[]) => parts(args)[0];
	writeFileSync(hc, "#!/bin/sh\nexit 1\n");
	assert.doesNotMatch(totals(["--on", "far"]), /\d$|(files|open|live|new) \d/);
	assert.doesNotMatch(totals(["--on", "local"]), /live \d/);
	// The list of panes works, and the look at the one pane fails: its open question is not seen, and the pass says so.
	writeFileSync(hc, good.replace(/^get\).*$/m, "get) exit 1;;"));
	for (const part of parts([])) assert.match(part, /live 0\+/);
	assert.equal(lastPass(w).blind_panes, 1);
	// One Pi folder that cannot be listed counts one time, and each count is a lower limit, also that of the machine.
	writeFileSync(hc, good);
	mkdirSync(join(w.home, ".pi/agent/sessions/-dark"), { recursive: true });
	for (const part of parts([], unlisted(w, "-dark"))) assert.match(part, /files \d+\+ open \d+\+ live \d+\+/);
	assert.equal(lastPass(w).files_skipped, 1);
	for (const part of parts([])) assert.doesNotMatch(part, /\+/);
});

test("a pass line does not join a torn last line", (t) => {
	const w = world(t), file = join(w.state, "record/passes.jsonl");
	assert.equal(w.run(["record", "pass"]).status, 0);
	appendFileSync(file, '{"time":"2026-01-01T0');
	assert.equal(w.run(["record", "pass"]).status, 0);
	assert.ok(lastPass(w).time);
});

test("status and queue count nothing when no pass ended or the questions cannot be listed", (t) => {
	const w = world(t), empty = /^No open question/m;
	const counts = (extra = {}) => {
		const { unknown, questions, openByAnswer, badRecords, badStoreFiles, wouldSends } = JSON.parse(w.run(["status"], extra).stdout);
		assert.equal(Boolean(unknown), questions === null);
		return [questions, openByAnswer, badRecords, badStoreFiles, wouldSends];
	};
	assert.deepEqual(counts(), Array(5).fill(null));
	// A first pass that stopped leaves a journal and no line of its end.
	mkdirSync(join(w.state, "questions"), { recursive: true });
	writeFileSync(join(w.state, "journal.jsonl"), `${JSON.stringify({ at: new Date().toISOString(), event: "machine-failed" })}\n`);
	assert.deepEqual(counts(), Array(5).fill(null));
	assert.doesNotMatch(w.run(["queue"]).stdout, empty);
	assert.equal(w.run(["pass"]).status, 0);
	assert.equal(counts()[0].open, 1);
	assert.deepEqual(counts(unlisted(w, "questions")), Array(5).fill(null));
});

test("a pass that can no longer list the questions reports no success", (t) => {
	const w = world(t);
	assert.equal(w.run(["pass"]).status, 0);
	const passes = () => readFileSync(join(w.state, "journal.jsonl"), "utf8").split('"event":"pass"').length;
	const before = passes();
	// The format checks list the questions too, before the pass reads its input folder.
	assert.equal(w.run(["pass"], unlisted(w, "questions", "in")).status, 1);
	assert.equal(passes(), before);
});
