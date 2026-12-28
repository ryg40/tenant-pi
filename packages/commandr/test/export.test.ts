// `commandr export run`, `done` and `digest add` as programs, in a scratch home with a stand-in for `hc`.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import { appendFileSync, chmodSync, existsSync, linkSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, renameSync, rmSync, symlinkSync, unlinkSync, writeFileSync } from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";

import { openQuestions } from "../commandr-core/core.mjs";

const entry = join(import.meta.dirname, "../commandr.mjs");
const MARK = "PRIVATEMARK";
const FILES = ["deliverables.jsonl", "digest.jsonl", "health.json", "queue.json", "quotas.json", "spaces.json"];

function world(t: TestContext) {
	const home = mkdtempSync(join(tmpdir(), "commandr-export-"));
	const input = join(home, "in"), state = join(home, "state"), out = join(state, "export");
	t.after(() => {
		if (existsSync(join(state, "questions"))) chmodSync(join(state, "questions"), 0o700);
		rmSync(home, { recursive: true, force: true });
	});
	mkdirSync(input);
	mkdirSync(state, { mode: 0o700 });
	symlinkSync(process.execPath, join(home, "node")); // `commandr` starts with the `node` of PATH, and /usr/bin can lack one
	// `far` answers while there is no file `down`. With a file `hold`, the list and the reader of the questions on `far` say
	// `began` and wait until it is gone. `far.json` is the record of the requests there.
	writeFileSync(join(home, "hc"), `#!/bin/sh
hold() { while [ -e "$HOME/hold" ]; do touch "$HOME/began"; sleep 0.05; done; }
[ "$1" = ls ] && hold
far=connected; more=',{"address":"far/t2","agent":"pi","state":"live"}'
[ -e "$HOME/down" ] && far=unreachable && more=
case "$1 $2" in
ls*) echo '{"machines":[{"name":"far","state":"'$far'","why":"${MARK}"}],"terminals":[{"address":"t1","agent":"pi","state":"live","name":"${MARK}"}'"$more"']}';;
get*far*) echo '{"state":"live","status":{"state":"working","msg":"${MARK}"},"labels":{"herdr.space":"sp2","skill.role":"coordinator"}}';;
get*) echo '{"state":"live","status_ms":1700000000000,"status":{"state":"blocked","msg":"${MARK}"},"labels":{"herdr.space":"sp1","skill.role":"coordinator","where":"one / 1"}}';;
exec*) case "$*" in
	*requests.json*) cat "$HOME/far.json";;
	*"-- node "*) hold; echo '{"ok":true,"entries":[]}';;
	*) echo '{"sessions":[],"unknown":null}';;
	esac;;
esac
`, { mode: 0o700 });
	symlinkSync("hc", join(home, "herdr-core")); // `tell` asks for this name first, and /usr/bin can have the real one
	writeFileSync(join(state, "settings.json"), JSON.stringify({ watch: { machines: ["far"], quotaFolder: join(home, "quota") } }));
	const id = `req_${"a".repeat(32)}`;
	writeFileSync(join(input, `${id}.json`), JSON.stringify({
		v: 1, type: "request.open", id, session: "s1", terminal: "t1", kind: "question", agent: "claude", status: "pending", tool_call_id: "call_1",
		questions: [{ question: `${MARK}?`, header: MARK, multi_select: false, options: [{ label: MARK, description: MARK }, { label: "Stop", description: "" }] }],
		created_at: new Date(Date.now() - 120_000).toISOString(), expires_at: new Date(Date.now() + 600_000).toISOString(),
	}));
	const env = { HOME: home, PATH: `${home}:/usr/bin:/bin`, COMMANDR_STATE_ROOT: state, COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "host1", COMMANDR_NODE: process.execPath };
	const run = (...args: string[]) => spawnSync(process.execPath, [entry, ...args], { env, encoding: "utf8", timeout: 60_000 });
	// Start a command that stops at the file `hold`, and wait until it is there.
	const begin = async (...args: string[]) => {
		writeFileSync(join(home, "hold"), "");
		rmSync(join(home, "began"), { force: true });
		const child = spawn(process.execPath, [entry, ...args], { env, stdio: "ignore", detached: true });
		const code = new Promise<number | null>((done) => child.once("exit", done));
		for (const end = Date.now() + 20_000; !existsSync(join(home, "began"));) {
			assert.ok(Date.now() < end, "the command did not begin");
			await new Promise((done) => setTimeout(done, 20));
		}
		return { child, code, go: () => { rmSync(join(home, "hold")); return code; } };
	};
	return {
		home, state, out, env, run, begin,
		file: (name: string) => join(home, name),
		text: () => FILES.map((name) => readFileSync(join(out, name), "utf8")),
		read: (name: string) => JSON.parse(readFileSync(join(out, name), "utf8")),
		lines: (name: string) => readFileSync(join(out, name), "utf8").trim().split("\n").map((line) => JSON.parse(line)),
		ok: (...args: string[]) => { const done = run(...args); assert.equal(done.status, 0, done.stderr); },
	};
}

test("no text of a question, a request, a status or an answer reaches a file, and each file has its format and time", (t) => {
	const w = world(t), at = "2026-01-31T23:00:00Z";
	w.ok("pass");
	const row = { at, state_at: at, ended: at, text: MARK, source: "window", space: "sp1", terminal: "t1", cause: null };
	writeFileSync(join(w.state, "requests.json"), JSON.stringify({ kind: "commandr-requests", v: 1, written_at: at, requests: [
		{ ...row, id: "request-20260131-0123abcd", kind: "tell", state: "answered", answer: { at, text: MARK } },
		{ ...row, id: "space-order-20260131-0123abcd", kind: "order-space", source: null, state: "not sure", cause: MARK, until: at, known: at, answer: null }] }));
	w.ok("export", "run");
	assert.deepEqual(readdirSync(w.out).sort(), FILES);
	for (const text of w.text()) assert.equal(text.split(MARK).length, 1);
	const heads = FILES.map((name) => name.endsWith(".json") ? w.read(name) : w.lines(name)[0]);
	for (const head of heads) assert.ok(head.kind === "commandr-export" && head.v === 1 && Date.parse(head.written_at));
	assert.ok(heads[0].run);
	assert.equal(new Set(heads.map((head) => head.run)).size, 1);
	const { questions, requests, doubt } = w.read("queue.json"), one = questions.value[0];
	assert.deepEqual([questions.value.length, one.space, one.pane, one.machine, one.state, one.unread, doubt], [1, "sp1", "t1", "local", "open", false, {}]);
	assert.ok(one.age_seconds >= 120 && one.age_seconds < 300);
	assert.deepEqual(requests.value.map((r: any) => [r.kind, r.state, r.answered]), [["tell", "answered", true], ["order-space", "not sure", null]]);
	assert.deepEqual([requests.value[0].ended, requests.value[1].known], [at, at]);
});

test("an answer that lies on another machine is true, false or unknown, never false without a look", (t) => {
	const w = world(t), at = "2026-01-31T23:00:00Z", id = "request-20260131-0123abcd";
	const row = { id, kind: "tell", at, state_at: at, ended: at, text: MARK, source: "window", space: "sp2", terminal: "far/t2", cause: null, state: "sent", answer: null };
	const record = (...requests: object[]) => JSON.stringify({ kind: "commandr-requests", v: 1, written_at: at, requests });
	writeFileSync(join(w.state, "requests.json"), record(row));
	const there = { ...row, text: null, space: null, source: null, terminal: null, ended: null, state: "answered", answer: { at, text: MARK } };
	for (const [text, answered] of [[record(there), true], [record(), false], [null, null], ["{torn", null], [record({ ...there, state: MARK }), null]] as const) {
		if (text === null) rmSync(w.file("far.json"));
		else writeFileSync(w.file("far.json"), text);
		w.ok("export", "run");
		const [one] = w.read("queue.json").requests.value;
		assert.deepEqual([one.answered, Boolean(one.answer_unknown)], [answered, answered === null], String(text));
	}
});

test("a list is that of one finished pass", async (t) => {
	const w = world(t), input = w.file("in"), record = join(input, readdirSync(input)[0]), journal = join(w.state, "journal.jsonl");
	const settings = join(w.state, "settings.json");
	writeFileSync(settings, JSON.stringify({ ...JSON.parse(readFileSync(settings, "utf8")), machines: ["far"] }));
	const count = () => { const q = JSON.parse(w.run("queue", "--json").stdout); return q.questions ? q.questions.length : [q.unknown, Object.keys(q.doubt)]; };
	const none = ["no finished pass", ["the store"]];
	w.ok("pass");
	assert.equal(count(), 1);
	// This machine is read, and its question is gone; the other one is still asked.
	const question = readFileSync(record, "utf8");
	unlinkSync(record);
	const running = await w.begin("pass");
	assert.deepEqual(count(), none);
	assert.equal(await running.go(), 0);
	assert.equal(count(), 0);
	const cut = await w.begin("pass");
	cut.child.kill("SIGKILL");
	await cut.code;
	assert.deepEqual(count(), none);
	rmSync(join(w.state, "pass.lock")); // Without its lock, the line of its begin shows the cut.
	assert.deepEqual(count(), none);
	rmSync(w.file("hold"));
	w.ok("pass");
	assert.equal(count(), 0);
	// An older commandr wrote no line at the begin. Its store can be read, and other marks show its cut pass.
	const old = readFileSync(journal, "utf8").split("\n").filter((line) => !line.includes("pass-start")).join("\n");
	for (const [text, lock, expected] of [[old, false, 0], [old, true, none], [`${old}{"at`, false, none], [`${old}{"at":"2026-01-31T23:00:00Z","event":"state"}\n`, false, none]] as const) {
		writeFileSync(journal, text);
		if (lock) writeFileSync(join(w.state, "pass.lock"), "2147483647");
		assert.deepEqual(count(), expected, text.slice(old.length));
		rmSync(join(w.state, "pass.lock"), { force: true });
	}
	// A whole pass between the first and the last look at the files: the setting is read there. Its question is a new one,
	// so the names that were listed before do not have it.
	writeFileSync(journal, old);
	let passes = 0;
	const fresh = `req_${"b".repeat(32)}`;
	const list = fs.readdirSync;
	t.mock.method(fs, "readdirSync", (...args: any[]) => {
		const names = (list as any)(...args);
		if (args[0] === join(w.state, "questions") && !passes++) { writeFileSync(join(input, `${fresh}.json`), question.replaceAll(JSON.parse(question).id, fresh)); w.ok("pass"); }
		return names;
	});
	syncBuiltinESMExports();
	const found = openQuestions({ env: w.env }).questions;
	t.mock.restoreAll();
	syncBuiltinESMExports();
	const kept = readdirSync(join(w.state, "questions")).map((name) => JSON.parse(readFileSync(join(w.state, "questions", name), "utf8")));
	assert.deepEqual(found?.map((q: any) => q.id), kept.filter((q) => q.state === "open").map((q) => q.id));
	assert.equal(found?.length, 1);
});

test("a damaged source is unknown as a whole, and none of its text comes out", (t) => {
	const w = world(t), at = "2026-01-31T23:00:00Z", later = "2099-01-31T23:00:00Z";
	const watch = join(w.state, "watch.json"), health = join(w.out, "health.json"), requests = join(w.state, "requests.json");
	const pane = { address: "far/t9", machine: "far", agent: "pi", space: "sp9", name: "nine", role: null, status: null, asked_at: null, read_at: at, unknown: null };
	const state = { v: 1, kind: "commandr-watch", looked_at: at, machines: [], panes: { "far/t9": pane }, spaces: {}, questions: {}, held: {}, steps: {}, sizes: {}, quotas: {}, news: [] };
	writeFileSync(w.file("down"), "");
	const look = (file: string, value: unknown) => { writeFileSync(file, JSON.stringify(value)); w.ok("export", "run"); return w.read("spaces.json"); };
	assert.ok(look(watch, state).spaces.sp9);
	assert.equal(w.read("health.json").watch.value, at);
	const sample = { left: 5, resets_at: null, read_at: at };
	for (const bad of [{ v: 1, kind: "commandr-watch" }, { ...state, looked_at: later }, { ...state, panes: { "far/t9": { ...pane, extra: MARK } } },
		{ ...state, panes: { "far/t9": null } }, { ...state, news: {} }, { ...state, panes: { "far/t9": { ...pane, read_at: null, unknown: "failed" } } },
		{ ...state, quotas: { a: [{ ...sample, resets_at: later }, { left: 6, resets_at: later, read_at: "2026-01-31T23:30:00Z" }] } }, { ...state, panes: { "far/t9": { ...pane, read_at: later } } }, { ...state, sizes: { t1: { value: MARK, read_at: at, unknown: null } } },
		{ ...state, quotas: { a: [{ ...sample, left: MARK }] } }, { ...state, quotas: { a: [sample, { ...sample, read_at: "2026-01-30T23:00:00Z" }] } }]) {
		const found = look(watch, bad), text = JSON.stringify(bad);
		assert.ok(!found.spaces.sp9 && found.doubt["the watch"], text);
		assert.equal(w.read("health.json").watch.value, null, text);
		assert.equal(w.text().join().split(MARK).length, 1, text);
	}
	// The last export: `since` begins again, and nothing of it is copied.
	unlinkSync(watch);
	w.ok("export", "run");
	const own = w.read("health.json"), far = own.machines.far;
	for (const bad of [{ ...own, written_at: MARK }, { ...own, written_at: later }, { ...own, machines: { far: { ...far, since: later } } },
		{ ...own, written_at: new Date(Date.now() + 120_000).toISOString() }, { ...own, machines: { far: { ...far, read_at: undefined } } },
		{ ...own, machines: { far: { ...far, last_answer: own.written_at } } }, { ...own, machines: { far: { ...far, last_answer: MARK } } }, { ...own, machines: { far: { ...far, answers: MARK } } }, { ...own, machines: null }]) {
		look(health, bad);
		const now = w.read("health.json"), text = JSON.stringify(bad);
		assert.ok(now.export.previous.unknown && Date.parse(now.machines.far.since) <= Date.now() && now.machines.far.last_answer === null, text);
		assert.equal(w.text().join().split(MARK).length, 1, text);
	}
	// The requests: `tell` refuses the record.
	for (const bad of [{}, null, [{ id: "request-20260131-0123abcd", kind: "tell", state: "answered", at, state_at: at, answer: null }]]) {
		look(requests, { kind: "commandr-requests", v: 1, written_at: at, requests: bad });
		assert.equal(w.read("queue.json").requests.unknown, "failed", JSON.stringify(bad));
	}
	// A word of a provider, and an alias.
	mkdirSync(w.file("quota"));
	writeFileSync(w.file("quota/usage.json"), JSON.stringify({ at: new Date().toISOString(), limits: [{ kind: "x", percent: 10, scope: { model: { display_name: MARK } } }] }));
	writeFileSync(join(w.state, "settings.json"), JSON.stringify({ watch: { machines: ["far"], quotaFolder: w.file("quota"), names: { claude: MARK } } }));
	w.ok("export", "run");
	const [quota] = w.read("quotas.json").quotas;
	assert.deepEqual([quota.account, quota.window, quota.left.value], ["claude", "7d model", 90]);
	assert.equal(w.text().join().split(MARK).length, 1);
});

test("a linked store, or one in the folder of the questions, is refused before anything is made", (t) => {
	const w = world(t), link = w.file("link"), target = w.file("target"), inside = join(w.file("in"), "store");
	mkdirSync(target);
	symlinkSync(target, link);
	const start = (root: string, args: string[], more = {}) => spawnSync(process.execPath, [entry, ...args], { env: { ...w.env, COMMANDR_STATE_ROOT: root, ...more }, encoding: "utf8", timeout: 20_000 });
	const on = (...given: Parameters<typeof start>) => start(...given).status;
	for (const args of [["watch", "--max", "1"], ["fleet"], ["heavy", "status"], ["copy", "status"], ["record", "pass"], ["dryrun", "--once"]]) {
		const done = start(link, args);
		assert.ok([1, 2].includes(done.status!) && (done.stdout + done.stderr).includes("the state root is a link"), `${args[0]}: ${done.stdout}${done.stderr}`); // another cause can also give 1
	}
	for (const root of [link, `${link}/`, inside]) {
		for (const args of [["export", "run"], ["digest", "add", "x"], ["done", "--name", "x", "--result", "x", "--kind", "fixed", "--state", "moving", "--space", "sp1"]]) {
			const done = spawnSync(process.execPath, [entry, ...args], { env: { ...w.env, COMMANDR_STATE_ROOT: root }, encoding: "utf8" });
			assert.equal(done.status, 2, `${root} ${args[0]} ${done.stderr}`);
		}
	}
	assert.deepEqual([readdirSync(target), existsSync(inside)], [[], false]);
	// A place that the user names does not depend on the store.
	assert.equal(on(link, ["watch", "--max", "1", "--state", w.file("own.json")]), 0); // the question is an event
	assert.equal(on(link, ["record", "pass"], { COMMANDR_RECORD_ROOT: w.file("own") }), 0);
	assert.deepEqual(readdirSync(target), []);
	// `x/..` is one folder for each command, also when `x` is a link into another one.
	for (const name of ["deep", "state"]) mkdirSync(join(target, name));
	symlinkSync(join(target, "deep"), w.file("x"));
	writeFileSync(join(target, "state/settings.json"), JSON.stringify({ heavy: { limit: "bad" } }));
	assert.equal(on(`${w.file("x")}/../state`, ["heavy", "run", "--limit", "2", "test", "--", "true"]), 0);
	// Without the check of the core the programs do not run.
	const alone = spawnSync("python3", ["-B", join(import.meta.dirname, "../export/records.py"), "digest", "add", "x"], { env: w.env });
	assert.deepEqual([alone.status, existsSync(join(w.state, "digest.jsonl"))], [2, false]);
});

test("what cannot be read or is not there is unknown, never none", (t) => {
	const w = world(t);
	// No pass, no request, no record, no watch, no quota.
	w.ok("export", "run");
	const first = w.read("queue.json"), health = w.read("health.json");
	for (const reading of [first.questions, first.requests, health.pass, health.watch, health.copy]) {
		assert.ok(reading.value === null && reading.unknown, JSON.stringify(reading));
	}
	assert.equal(health.copy.unknown, "not configured");
	assert.ok(w.lines("digest.jsonl")[0].unknown);
	assert.ok(w.read("quotas.json").quotas.every((row: any) => row.left.value === null));
	mkdirSync(w.file("quota"));
	w.ok("export", "run");
	assert.ok(w.read("quotas.json").unknown);
	// A pass that saw no question is "none".
	const input = w.file("in"), record = join(input, readdirSync(input)[0]);
	renameSync(record, w.file("kept"));
	w.ok("pass");
	w.ok("export", "run");
	assert.deepEqual([w.read("queue.json").questions.value, w.read("queue.json").doubt], [[], {}]);
	// A record that the pass could not read can hold a question.
	writeFileSync(record, "{torn");
	w.ok("pass");
	w.ok("export", "run");
	assert.ok(w.read("queue.json").doubt.local);
	// An old pass says nothing of now, and its list stays visible with its time.
	renameSync(w.file("kept"), record);
	w.ok("pass");
	const journal = join(w.state, "journal.jsonl"), hour = 3_700_000;
	writeFileSync(journal, readFileSync(journal, "utf8").replace(/"at":"([^"]+)"/g, (_, at) => `"at":"${new Date(Date.parse(at) - hour).toISOString()}"`));
	w.ok("export", "run");
	const old = w.read("queue.json").questions;
	assert.deepEqual([old.value, old.unknown, old.last.value.length], [null, "old", 1]);
	w.ok("pass");
	chmodSync(join(w.state, "questions"), 0);
	w.ok("export", "run");
	if (process.getuid?.() !== 0) assert.deepEqual([w.read("queue.json").questions.value, w.read("queue.json").questions.unknown], [null, "cannot be read"]);
});

test("a machine that does not answer is not shown as empty, and the time since then stands", (t) => {
	const w = world(t);
	w.ok("export", "run");
	assert.deepEqual(Object.keys(w.read("spaces.json").spaces).sort(), ["sp1", "sp2"]);
	const answered = w.read("health.json").machines.far;
	assert.equal(answered.answers, true);
	writeFileSync(w.file("down"), "");
	w.ok("export", "run");
	const spaces = w.read("spaces.json"), down = w.read("health.json").machines.far;
	assert.ok(spaces.doubt.far && spaces.spaces.sp1.doubt.far && spaces.machines.far.unknown);
	assert.deepEqual([down.answers, down.last_answer], [false, answered.last_answer]);
	// The next run keeps the time, and a long gap begins again.
	const file = join(w.out, "health.json"), since = `${new Date(Date.now() - 300_000).toISOString().slice(0, 19)}Z`;
	const set = (written: number) => writeFileSync(file, JSON.stringify({ ...w.read("health.json"), written_at: new Date(Date.now() - written).toISOString(),
		machines: { far: { ...down, read_at: since, since, last_answer: since } } }));
	set(1000);
	w.ok("export", "run");
	assert.equal(w.read("health.json").machines.far.since, since);
	set(3_600_000);
	w.ok("export", "run");
	assert.notEqual(w.read("health.json").machines.far.since, since);
	// When `hc` itself fails, nobody knows whether the machine answers.
	unlinkSync(w.file("hc"));
	w.ok("export", "run");
	assert.deepEqual([w.read("health.json").machines.far.answers, w.read("health.json").machines.far.since], [null, null]);
	assert.ok(w.read("spaces.json").doubt.local);
});

test("a run that is cut or cannot write leaves whole files", async (t) => {
	const w = world(t);
	w.ok("export", "run");
	const before = w.text();
	// One file does not fit, and no other one is replaced.
	const digest = join(w.state, "digest.jsonl");
	w.ok("digest", "add", "x".repeat(400));
	writeFileSync(digest, readFileSync(digest, "utf8").repeat(100));
	const limited = w.file("limited.sh");
	writeFileSync(limited, 'ulimit -f 40\nexec "$@"\n');
	const full = spawnSync("/bin/sh", [limited, process.execPath, entry, "export", "run"], { env: w.env, encoding: "utf8" });
	assert.equal(full.status, 1, full.stderr);
	assert.deepEqual(w.text(), before);
	assert.deepEqual(readdirSync(w.out).sort(), FILES);
	const running = await w.begin("export", "run");
	// Meanwhile a second run stops at once, and the first one still reads.
	assert.equal(w.run("export", "run").status, 2);
	assert.ok(existsSync(w.file("hold")));
	running.child.kill("SIGTERM");
	assert.equal(await running.code, 1);
	assert.deepEqual(w.text(), before);
	// The last file is changed during the run: it stays, and no other one is replaced.
	const late = await w.begin("export", "run"), health = join(w.out, "health.json");
	writeFileSync(health, "notes of someone");
	assert.equal(await late.go(), 2);
	assert.deepEqual(FILES.map((name, i) => readFileSync(join(w.out, name), "utf8") === before[i]), FILES.map((name) => name !== "health.json"));
	assert.equal(readFileSync(health, "utf8"), "notes of someone");
	assert.deepEqual(readdirSync(w.out).sort(), FILES);
});

test("a foreign file, a link, a newer format and an open folder stay, and the run writes nothing", (t) => {
	const w = world(t);
	w.ok("export", "run");
	const path = join(w.out, "queue.json"), own = readFileSync(path, "utf8"), others = () => w.text().filter((_, i) => FILES[i] !== "queue.json");
	const before = others();
	for (const content of ["notes of someone", "", '{"v": 1}', JSON.stringify({ ...JSON.parse(own), v: 2 })]) {
		writeFileSync(path, content);
		assert.equal(w.run("export", "run").status, 2, content);
		assert.deepEqual([readFileSync(path, "utf8"), others()], [content, before]);
	}
	const target = w.file("target.json");
	writeFileSync(target, own);
	unlinkSync(path);
	symlinkSync(target, path);
	assert.equal(w.run("export", "run").status, 2);
	assert.deepEqual([readFileSync(target, "utf8"), others()], [own, before]);
	unlinkSync(path);
	linkSync(target, path); // a second name
	assert.equal(w.run("export", "run").status, 2);
	assert.deepEqual([readFileSync(target, "utf8"), others()], [own, before]);
	unlinkSync(path);
	chmodSync(w.out, 0o755);
	assert.equal(w.run("export", "run").status, 2);
	assert.ok(!existsSync(path));
});

test("a record keeps the words of its writer, a refused one is not written, and a damaged one is marked", (t) => {
	const w = world(t), good = ["done", "--name", "shorter wait", "--result", "You wait less.", "--kind", "faster", "--state", "live", "--space", "sp1"];
	w.ok(...good, "--proof", "commit 1");
	for (const args of [good, ["digest", "add", "two\nlines"], [...good, "--proof", "x", "--after", "3 s"], [...good.slice(0, -2), "--proof", "x"],
		["done", "--name", "one two three four five six seven", ...good.slice(3), "--proof", "x"]]) assert.equal(w.run(...args).status, 2, args.join(" "));
	const file = join(w.state, "deliverables.jsonl");
	appendFileSync(file, `{"v":1,"name":"${MARK}"}\n{"torn`);
	w.ok(...good, "--proof", "commit 2");
	w.ok("export", "run");
	const [head, ...rows] = w.lines("deliverables.jsonl");
	assert.deepEqual([head.unknown, head.damaged, rows.map((row) => row.proof ?? row.line)], [null, 2, ["commit 1", 2, 3, "commit 2"]]);
	assert.deepEqual([rows[0].result_for_user, rows[0].space_key], ["You wait less.", "sp1"]);
	assert.equal(readFileSync(join(w.out, "deliverables.jsonl"), "utf8").split(MARK).length, 1);
	// Settings that another command cannot use stop no record.
	writeFileSync(join(w.state, "settings.json"), JSON.stringify({ watch: { size: "x" } }));
	w.ok(...good, "--proof", "commit 3");
	w.ok("digest", "add", "a change");
	unlinkSync(join(w.state, "settings.json"));
	// A file of something else, a newer one and a link get no line.
	const digest = join(w.state, "digest.jsonl");
	for (const content of ["notes of someone\n", '{"v":2,"at":"x"}\n', '{"v":1,"at":"2026-01-31T23:00:00Z","text":"one"}\n{"v":2}\n']) {
		writeFileSync(digest, content);
		assert.equal(w.run("digest", "add", "a change").status, 2);
		assert.equal(readFileSync(digest, "utf8"), content);
	}
	// The last line that fits is written, and the next one is not: each record that was accepted can be read.
	unlinkSync(digest);
	w.ok("digest", "add", "a change");
	const line = readFileSync(digest, "utf8"), pad = `${" ".repeat((16 << 20) - 2 * line.length - 1)}\n`;
	writeFileSync(digest, line + pad);
	w.ok("digest", "add", "a change");
	assert.equal(w.run("digest", "add", "a change").status, 1);
	w.ok("export", "run");
	assert.deepEqual([w.lines("digest.jsonl")[0].unknown, w.lines("digest.jsonl").length], [null, 3]);
	unlinkSync(digest);
	symlinkSync(w.file("elsewhere"), digest);
	assert.equal(w.run("digest", "add", "a change").status, 1);
	assert.ok(!existsSync(w.file("elsewhere")));
});
