import assert from "node:assert/strict";
import { type ChildProcess, spawn, spawnSync } from "node:child_process";
import { chmodSync, existsSync, linkSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";
import { fileURLToPath } from "node:url";
import { Worker } from "node:worker_threads";

// @ts-ignore: the module is plain JavaScript.
import { classify } from "../commandr-core/classify.mjs";
// @ts-ignore: the module is plain JavaScript.
import { defaultRunner, Store } from "../commandr-core/core.mjs";
// @ts-ignore: the module is plain JavaScript.
import { dryrun } from "../commandr-core/dryrun.mjs";
// @ts-ignore: the module is plain JavaScript.
import { buildRequest, glideJudge, MAX_QUESTION_BYTES, questionPart, REPLY_CHECK } from "../commandr-core/glide.mjs";
// @ts-ignore: the module is plain JavaScript.
import { appendLine, readLines } from "../commandr-core/jsonl.mjs";
// @ts-ignore: the module is plain JavaScript.
import { CALL_HAND, coverageGaps, GAP, NEEDED, passLines, PROBLEM, report, reportData, runTime, TAIL } from "../commandr-core/report.mjs";

const CLI = fileURLToPath(new URL("../commandr-core/cli.mjs", import.meta.url));
const CALL = fileURLToPath(new URL("../commandr-core/glide-call.mjs", import.meta.url));
const KEY = "stand-in-key-1";

function folder(t: TestContext) {
	const dir = mkdtempSync(join(tmpdir(), "commandr-core-test-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	return dir;
}

// A promise that rejects after `ms`, so that no wait of a test hangs.
const deadline = (ms: number, what: string) => new Promise<never>((_, reject) => {
	setTimeout(() => reject(new Error(`no ${what} in ${ms} ms`)), ms).unref();
});

// A stand-in of GLiDE on 127.0.0.1. It runs in a worker: the judge waits for its child process and blocks this thread.
// `mode` sets the next replies: a number is p(true) with the class of `cls`, another text is a failure or a special form.
const SERVER = `
const { parentPort } = require("node:worker_threads");
let mode = 0.99, cls = "work", seen = [], waiting = null;
const server = require("node:http").createServer((req, res) => {
	let body = "";
	req.on("data", (d) => { body += d; }).on("end", () => {
		seen.push({ url: req.url, auth: req.headers.authorization, body });
		if (waiting) { waiting(); waiting = null; }
		const good = { model: "m", answers: { yes: { type: "noul", noul: mode, probabilities: { true: mode, false: 1 - mode } },
			class: { type: "choice", choice: cls, probabilities: {} } }, usage: { input_tokens: 2500 } };
		const send = (o) => res.end(typeof o === "string" ? o : JSON.stringify(o));
		if (typeof mode === "number") return send(good);
		if (/^\\d+$/.test(mode)) { res.statusCode = Number(mode); if (mode === "302") res.setHeader("location", "/other"); return send("no"); }
		good.answers.yes.noul = good.answers.yes.probabilities.true = 0.99;
		good.answers.yes.probabilities.false = 0.01;
		if (mode === "text") return send("yes");
		if (mode === "no p") delete good.answers.yes.noul;
		if (mode === "two p") good.answers.yes.probabilities.true = 0.5;
		// p(false) must sum with p(true) to 1, and the reply must name its model.
		if (mode === "contra") good.answers.yes.probabilities.false = 0.99;
		if (mode === "no false") delete good.answers.yes.probabilities.false;
		if (mode === "no model") delete good.model;
		if (mode === "no class") good.answers.class.choice = "other";
		if (mode === "no usage") delete good.usage;
		// A class of group 2 first, then a class of group 1 with the same key: JSON.parse keeps the last one.
		if (mode === "dup") return send(JSON.stringify(good).replace('"choice":"work"', '"choice":"deploy","choice":"work"'));
		if (mode === "is_error") good.is_error = true;
		if (mode === "answer error") good.answers.yes.error = "the model failed";
		if (mode === "echo") good.model = String(req.headers.authorization).slice(7);
		if (mode === "big") return send("x".repeat(10 * 1024 * 1024));
		if (mode === "slow") return setTimeout(() => send(good), 500);
		if (mode !== "hang") send(good);
	});
});
server.listen(0, "127.0.0.1", () => parentPort.postMessage(server.address().port));
parentPort.on("message", (m) => {
	if (m.mode !== undefined) { mode = m.mode; cls = m.cls ?? "work"; seen = []; parentPort.postMessage(null); }
	else if (m.next) { const done = () => parentPort.postMessage(seen); if (seen.length) done(); else waiting = done; }
	else parentPort.postMessage(seen);
});`;
async function glide(t: TestContext) {
	const worker = new Worker(SERVER, { eval: true });
	t.after(() => worker.terminate());
	// Each answer of the worker has a deadline of 10 s.
	const answer = (what: string) => Promise.race([new Promise<any>((resolve) => worker.once("message", resolve)), deadline(10_000, what)]);
	const port = await answer("port of the stand-in");
	const ask = (m: object, what: string) => {
		const a = answer(what);
		worker.postMessage(m);
		return a;
	};
	return {
		base: `http://127.0.0.1:${port}`,
		mode: (mode: number | string, cls?: string) => ask({ mode, cls }, "mode of the stand-in"),
		seen: (): Promise<{ url: string; auth: string; body: string }[]> => ask({}, "requests of the stand-in"),
		// Waits for the first request since the last `mode`.
		next: () => ask({ next: true }, "request at the stand-in"),
	};
}

// A loopback port with no server: a connection to it is refused (ECONNREFUSED).
async function closedPort() {
	const s = createServer();
	await new Promise<void>((resolve) => s.listen(0, "127.0.0.1", resolve));
	const { port } = s.address() as { port: number };
	await new Promise((resolve) => s.close(resolve));
	return port;
}

const SECRET_TEXT = "Which zebra comes next?";
const question = (id = "q_1", description = "run the unit tests in the worktree") => ({
	id, header: "Next", question: SECRET_TEXT, recommended: "Run the tests (Recommended)", multiSelect: false, source: "dialog",
	options: [{ label: "Run the tests (Recommended)", description }, { label: "Stop", description: "end here" }],
});
const space = { mode: "goal", text: "", grants: [], privateRemotes: [] };

test("only a whole reply above the threshold gives a take, and one question costs the tokens of one request", async (t) => {
	const dir = folder(t), g = await glide(t);
	const env = { GLIDE_BASE_URL: g.base, GLIDE_API_KEY: KEY };
	// The reply, the answer of `classify`, and the count of requests after a second pass and a restart.
	const cases: [number | string, string, number][] = [
		[0.95, "take", 1], [0.9, "owner", 1], [0.2, "owner", 1],
		["text", "owner", 1], ["no p", "owner", 1], ["two p", "owner", 1], ["no class", "owner", 1], ["no usage", "owner", 1],
		["dup", "owner", 1], ["is_error", "owner", 1], ["answer error", "owner", 1], ["contra", "owner", 1], ["no false", "owner", 1], ["no model", "owner", 1],
		["hang", "owner", 1], ["302", "owner", 1], ["400", "owner", 1], ["500", "owner", 1], ["503", "owner", 1],
		// These statuses refuse a request before the work: the next pass asks again.
		["401", "owner", 3], ["429", "owner", 3],
	];
	for (const [mode, want, requests] of cases) {
		await g.mode(mode);
		const file = join(dir, `${mode}.jsonl`);
		const judge = () => glideJudge({ env, file, timeoutMs: 500 });
		const answer = (j: ReturnType<typeof judge>) => classify(question(), space, { votes: j.getVotes(question(), space) }).answer;
		const one = judge();
		for (const n of [1, 2]) {
			one.begin(n);
			assert.equal(answer(one), want, `${mode}, pass ${n}`);
		}
		const calls = one.counts().calls;
		// Each reply in a wrong form is an error in the file, and no vote. Each line names the threshold of the run.
		const lines = readLines(file).lines as any[];
		assert.ok(lines.filter((l) => l.event === "reply").every((l) => ("error" in l) === (typeof mode !== "number")), String(mode));
		assert.ok(lines.every((l) => l.threshold === 0.9), String(mode));
		assert.ok(lines.filter((l) => l.event === "ask").every((l) => l.bytes > 0 && l.request && l.request === lines[0].request), String(mode));
		const two = judge();
		two.begin(3);
		assert.equal(answer(two), want, `${mode}, after a restart`);
		const seen = await g.seen();
		assert.equal(seen.length, requests, String(mode));
		assert.equal(calls, requests === 1 ? 0 : 1, String(mode));
		assert.ok(seen.every((s) => s.url === "/v1/systemone" && s.auth === `Bearer ${KEY}`));
		const text = readFileSync(file, "utf8");
		assert.ok(!text.includes(KEY) && !text.includes("zebra"));
	}
	for (const bad of ["0.2", "1", "high"]) assert.throws(() => glideJudge({ env: { ...env, COMMANDR_JUDGE_THRESHOLD: bad }, file: join(dir, "x") }), bad);
});

test("a stored vote counts only with an address and a key, and the threshold of the run decides on it", async (t) => {
	const dir = folder(t), g = await glide(t);
	await g.mode(0.95);
	const file = join(dir, "judge.jsonl"), env = { GLIDE_BASE_URL: g.base, GLIDE_API_KEY: KEY };
	const answer = (e: Record<string, string | undefined>) => {
		const j = glideJudge({ env: e, file });
		j.begin(1);
		return classify(question(), space, { votes: j.getVotes(question(), space) }).answer;
	};
	assert.equal(answer(env), "take");
	// A restart with no address, no key or neither: the stored vote does not count.
	for (const e of [{}, { GLIDE_BASE_URL: g.base }, { GLIDE_API_KEY: KEY }]) assert.equal(answer(e), "owner", JSON.stringify(Object.keys(e)));
	assert.equal(answer({ ...env, COMMANDR_JUDGE_THRESHOLD: "0.97" }), "owner");
	assert.equal(answer(env), "take");
	assert.equal((await g.seen()).length, 1);
});

test("one question id gets one request over each text and each restart", async (t) => {
	const dir = folder(t), g = await glide(t);
	await g.mode(0.99);
	const file = join(dir, "judge.jsonl"), env = { GLIDE_BASE_URL: g.base, GLIDE_API_KEY: KEY };
	const answer = (q: ReturnType<typeof question>) => {
		const j = glideJudge({ env, file });
		j.begin(1);
		return [classify(q, space, { votes: j.getVotes(q, space) }).answer, j.counts().calls];
	};
	assert.deepEqual(answer(question("q_1")), ["take", 1]);
	// A new text of the same question: no second request, and the owner answers. Also after a restart.
	assert.deepEqual(answer(question("q_1", "run the unit tests again")), ["owner", 0]);
	assert.deepEqual(answer(question("q_1", "run the unit tests again")), ["owner", 0]);
	assert.deepEqual(answer(question("q_1")), ["take", 0]);
	assert.deepEqual(answer(question("q_2", "run the unit tests again")), ["take", 1]);
	assert.equal((await g.seen()).length, 2);
});

test("the model name of a reply goes into the judge file only as a digest", async (t) => {
	const dir = folder(t), g = await glide(t);
	await g.mode("echo");
	const file = join(dir, "judge.jsonl");
	const j = glideJudge({ env: { GLIDE_BASE_URL: g.base, GLIDE_API_KEY: KEY }, file });
	j.begin(1);
	assert.equal(classify(question(), space, { votes: j.getVotes(question(), space) }).answer, "take");
	assert.ok(!readFileSync(file, "utf8").includes(KEY));
});

test("no key, no address, no server and a long question give no vote and stop nothing", async (t) => {
	const dir = folder(t), g = await glide(t);
	const full = { GLIDE_BASE_URL: g.base, GLIDE_API_KEY: KEY };
	const closed = `http://127.0.0.1:${await closedPort()}`;
	// The goal text and the recommended label count in the size of the question part.
	const half = MAX_QUESTION_BYTES / 2;
	const cases: [string, Record<string, string>, object, object][] = [
		["no key", { GLIDE_BASE_URL: g.base }, question(), space],
		["no address", { GLIDE_API_KEY: KEY }, question(), space],
		["an address with a password", { ...full, GLIDE_BASE_URL: g.base.replace("//", "//a:b@") }, question(), space],
		["a long question", full, question("q_1", "run it ".repeat(MAX_QUESTION_BYTES / 7)), space],
		["a long goal text", full, question("q_2", "run it ".repeat(half / 7)), { ...space, text: "x".repeat(half) }],
		["no server", { ...full, GLIDE_BASE_URL: closed }, question("q_3"), space],
	];
	for (const [name, env, q, s] of cases) {
		const j = glideJudge({ env, file: join(dir, "judge.jsonl"), timeoutMs: 500 });
		j.begin(1);
		assert.equal(j.getVotes(q as any, s), undefined, name);
		assert.equal(j.counts().errors.length, 1, name);
	}
	assert.equal((await g.seen()).length, 0);
	// A refused connection proves that no work was done: the question can be asked again.
	assert.deepEqual((readLines(join(dir, "judge.jsonl")).lines as any[]).filter((l) => l.id === "q_3" && l.event === "reply")
		.map((l) => [l.error, l.again]), [["ECONNREFUSED", true]]);
	// After a failure of the server, the other questions of this pass send nothing.
	await g.mode("500");
	const j = glideJudge({ env: full, file: join(dir, "stop.jsonl") });
	j.begin(1);
	for (const id of ["q_1", "q_2", "q_3"]) assert.equal(j.getVotes(question(id), space), undefined);
	assert.equal((await g.seen()).length, 1);
});

test("the child of the judge stops the read of a large reply", async (t) => {
	const g = await glide(t);
	await g.mode("big");
	const r = spawnSync(process.execPath, [CALL], { env: { GLIDE_API_KEY: KEY }, encoding: "utf8", maxBuffer: 64 * 1024 * 1024, timeout: 30_000,
		input: JSON.stringify({ url: `${g.base}/v1/systemone`, body: {}, timeoutMs: 5_000 }) });
	assert.equal(r.status, 0);
	assert.ok(r.stdout.length < 100, String(r.stdout.length));
	const out = JSON.parse(r.stdout);
	assert.deepEqual([Object.keys(out), typeof out.error], [["error"], "string"]);
});

test("no child of the runner gets the key of the judge", (t) => {
	const old = process.env.GLIDE_API_KEY;
	process.env.GLIDE_API_KEY = KEY;
	t.after(() => {
		if (old === undefined) delete process.env.GLIDE_API_KEY;
		else process.env.GLIDE_API_KEY = old;
	});
	const r = defaultRunner([process.execPath, "-e", "process.stdout.write(JSON.stringify(['GLIDE_API_KEY' in process.env, 'PATH' in process.env]))"]);
	assert.deepEqual(JSON.parse(r.stdout), [false, true]);
});

test("a line after a half line stays whole", (t) => {
	const file = join(folder(t), "x.jsonl");
	appendLine(file, { n: 1 });
	writeFileSync(file, `${readFileSync(file, "utf8")}{"n":2,`);
	appendLine(file, { n: 3 });
	assert.deepEqual(readLines(file), { lines: [{ n: 1 }, { n: 3 }], broken: 1 });
});

// ---- the runner ----

const hex = (n: number) => n.toString(16).padStart(32, "0");
// An open dialog of the Herdr app, asked at `at`, with one question.
const record = (n: number, at: number, { label = "Run the tests", status = "pending", agent = "claude", text = `${SECRET_TEXT} ${n}` } = {}) => JSON.stringify({
	v: 1, type: "request.open", id: `req_${hex(n)}`, session: `sess-${n}`, terminal: `t${n}`, kind: "question", agent, status, tool_call_id: `call_${n}`,
	questions: [{ question: text, header: "Next", multi_select: false,
		options: [{ label: `${label} (Recommended)`, description: "a step in the worktree" }, { label: "Stop", description: "end here" }] }],
	created_at: new Date(at).toISOString(), expires_at: new Date(at + 600_000).toISOString(),
});
// The summary line of the recorder reader.
const summary = (claude = 3, pi = 1) => ({ type: "summary", files_read: claude + pi, files_skipped: 0, claude_files: claude, pi_files: pi });
// A reply of GLiDE for the injected call of the judge.
const reply = (cls: string, p = 0.99) => ({ status: 200, text: JSON.stringify({ model: "m", answers: { yes: { type: "noul", noul: p, probabilities: { true: p, false: 1 - p } },
	class: { type: "choice", choice: cls } }, usage: { input_tokens: 2500 } }) });

function world(t: TestContext, base: string, name = "state") {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, name), bin = join(dir, "bin");
	for (const d of [input, bin]) mkdirSync(d);
	// A stand-in `hc`: each pane is in one space.
	writeFileSync(join(bin, "hc"), `#!/bin/sh\necho '{"labels":{"herdr.space":"sp1","where":"proj / 1"}}'\n`);
	chmodSync(join(bin, "hc"), 0o755);
	const env = { PATH: `${bin}:/usr/bin:/bin`, HOME: dir, COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "host1", GLIDE_BASE_URL: base, GLIDE_API_KEY: KEY,
		COMMANDR_RECORD_CLAUDE_ROOTS: join(dir, "none"), COMMANDR_RECORD_PI_ROOTS: join(dir, "none") };
	const args = (...a: string[]) => [CLI, "dryrun", "--state", root, ...a];
	return {
		dir, root, env, input,
		write: (n: number) => writeFileSync(join(input, `req_${hex(n)}.json`), record(n, Date.now())),
		// The dry run in a process group of its own, so that a signal to the group reaches it and not this test.
		start(...a: string[]) {
			const p = spawn(process.execPath, args(...a), { env, stdio: ["ignore", "pipe", "pipe"], detached: true });
			t.after(() => { try { process.kill(-p.pid!, "SIGKILL"); } catch { /* ended */ } });
			return p;
		},
		once: () => spawnSync(process.execPath, args("--once"), { env, encoding: "utf8", timeout: 60_000 }),
		report: () => spawnSync(process.execPath, [CLI, "dryrun-report", "--state", root, "--rows"], { env, encoding: "utf8", timeout: 60_000 }),
		data: () => reportData({ root, runner: () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null }) } as any),
		log: () => readLines(join(root, "dryrun.jsonl")).lines as any[],
		questions: () => new Store(root).all() as any[],
	};
}
const ended = (p: ChildProcess) => Promise.race([
	new Promise<number | null>((resolve) => (p.exitCode !== null || p.signalCode ? resolve(p.exitCode) : p.once("exit", resolve))),
	deadline(30_000, "end of the dry run"),
]);
const until = async (what: string, f: () => boolean) => {
	for (const end = Date.now() + 10_000; !f(); ) {
		assert.ok(Date.now() < end, what);
		await new Promise((r) => setTimeout(r, 20));
	}
};
// The first request at the stand-in, or an error when the dry run ends before it.
const request = (g: Awaited<ReturnType<typeof glide>>, p: ChildProcess) => Promise.race([
	g.next(), ended(p).then((code) => { throw new Error(`the dry run ended (${code}) before its request`); }),
]);

test("two kills in a pass lose no log line and no question", async (t) => {
	const g = await glide(t), w = world(t, g.base);
	for (const n of [1, 2]) {
		await g.mode("hang");
		w.write(n);
		const p = w.start("--interval", "1");
		// The request of question n is at the stand-in, so the pass runs now.
		await request(g, p);
		process.kill(-p.pid!, "SIGKILL");
		await ended(p);
	}
	await g.mode(0.99);
	w.write(3);
	const r = w.once();
	assert.equal(r.status, 0, r.stderr);
	const log = w.log();
	// A cut line keeps the machines of its pass, with no machine seen.
	assert.deepEqual(log.map((l) => [l.n, l.cut ?? false, l.afterKill ?? false, l.new, l.judgeCalls, JSON.stringify(l.machines.map((m: any) => [m.machine, m.ok]))]),
		[[1, true, false, 1, 1, '[["host1",null]]'], [2, true, true, 1, 1, '[["host1",null]]'], [3, false, true, 1, 1, '[["host1",true]]']]);
	// The cut questions stay with the owner: their request may have run. Question 3 got its vote.
	assert.deepEqual(w.questions().map((q) => [q.call, q.state, q.wouldAnswer.answer]).sort(),
		[["call_1", "open", "owner"], ["call_2", "open", "owner"], ["call_3", "open", "take"]]);
	const d = w.data();
	assert.deepEqual([d.kills, d.cuts, d.lostLines], [2, 2, { passes: 0, twice: 0, broken: 0, questions: 0, decisions: 0, judge: 0, tokens: 0, tail: TAIL.whole }]);
	// The two cut requests have no token count; each has a bound below the line.
	assert.deepEqual([d.judge.asked, d.judge.max, d.judge.bounded, d.judge.noCount], [3, 2500, 2, 0]);
	const text = w.report();
	assert.equal(text.status, 0, text.stderr);
	assert.ok(!text.stdout.includes("zebra"));
	// One more run after a clean end is no kill.
	assert.equal(w.once().status, 0);
	assert.equal(w.log()[3].afterKill, undefined);
});

test("Ctrl+C in a request of the judge ends the run after the request, and the vote counts", async (t) => {
	const g = await glide(t), w = world(t, g.base);
	await g.mode("slow");
	w.write(1);
	const p = w.start("--interval", "1");
	await request(g, p);
	// Ctrl+C in a terminal sends SIGINT to each process of the foreground group.
	process.kill(-p.pid!, "SIGINT");
	assert.equal(await ended(p), 0);
	const replies = (readLines(join(w.root, "judge.jsonl")).lines as any[]).filter((l) => l.event === "reply");
	assert.deepEqual(replies.map((l) => [l.pYes, l.tokens, l.error]), [[0.99, 2500, undefined]]);
	assert.deepEqual(w.questions().map((q) => q.wouldAnswer.answer), ["take"]);
});

test("a second dry run on one state folder stops, and SIGTERM ends the first one clean", async (t) => {
	const g = await glide(t), w = world(t, g.base);
	const p = w.start("--interval", "1");
	await until("the first pass", () => existsSync(join(w.root, "dryrun.jsonl")));
	const two = w.once();
	assert.equal(two.status, 1);
	assert.ok(two.stderr.includes(String(p.pid)) && two.stderr.includes(join(w.root, "dryrun.lock")), two.stderr);
	p.kill("SIGTERM");
	assert.equal(await ended(p), 0);
	assert.equal(existsSync(join(w.root, "dryrun.lock")), false);
	const n = w.log().length;
	assert.equal(w.once().status, 0);
	assert.deepEqual(w.log().slice(n).map((l) => [l.n, l.afterKill]), [[n + 1, undefined]]);
});

test("a pass that cannot start ends the dry run with its error, and a missing key does not", async (t) => {
	const w = world(t, `http://127.0.0.1:${await closedPort()}`);
	const run = (extra: Record<string, string>) => spawnSync(process.execPath, [CLI, "dryrun", "--state", w.root, "--once"], { env: { ...w.env, ...extra }, encoding: "utf8", timeout: 60_000 });
	const bad = run({ COMMANDR_CODE_LINE: "x" });
	assert.equal(bad.status, 1);
	assert.match(bad.stderr, /COMMANDR_CODE_LINE/);
	w.write(1);
	const noKey = run({ GLIDE_API_KEY: "" });
	assert.equal(noKey.status, 0, noKey.stderr);
	assert.deepEqual(w.questions().map((q) => q.wouldAnswer.answer), ["owner"]);
	assert.deepEqual(w.log().map((l) => [l.errors.length > 0, l.noJudge ?? false]), [[true, false], [true, true]]);
});

test("the state folder is one exact path, also with a space at its end", async (t) => {
	const g = await glide(t), w = world(t, g.base, "state ");
	w.write(1);
	const r = w.once();
	assert.equal(r.status, 0, r.stderr);
	assert.equal(w.root.endsWith(" "), true);
	assert.deepEqual([w.log().map((l) => l.new), w.questions().length, existsSync(w.root.trimEnd())], [[1], 1, false]);
	// A relative --state would make a store in the folder of the call: it is a usage error.
	const rel = spawnSync(process.execPath, [CLI, "dryrun", "--state", "rel", "--once"], { cwd: w.dir, env: w.env, encoding: "utf8", timeout: 60_000 });
	assert.deepEqual([rel.status, existsSync(join(w.dir, "rel"))], [2, false]);
});

test("a line file of the dry run that is a hard link stops the run, and the file outside the store stays as it was", async (t) => {
	const g = await glide(t);
	for (const name of ["dryrun.jsonl", "judge.jsonl"]) {
		const w = world(t, g.base), outside = join(w.dir, "outside");
		w.write(1);
		writeFileSync(outside, "{}\n");
		chmodSync(outside, 0o644);
		mkdirSync(w.root, { recursive: true, mode: 0o700 });
		linkSync(outside, join(w.root, name));
		assert.equal(w.once().status, 1, name);
		assert.deepEqual([readFileSync(outside, "utf8"), statSync(outside).mode & 0o777], ["{}\n", 0o644], name);
	}
});

test("a change whose question file was not written comes back at the next start, also when its record is gone", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	const env = { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "host1" };
	const runner = () => ({ status: 1, stdout: "", stderr: "", error: null });
	const run = () => dryrun({ env, root, once: true, runner } as any);
	await run();
	writeFileSync(join(input, `req_${hex(1)}.json`), record(1, Date.now()));
	// The pass stops after the journal line of the new question and before its question file.
	const put = Store.prototype.put;
	Store.prototype.put = function () { throw new Error("stopped"); };
	try {
		assert.match((await run()).errors[0], /stopped/);
	} finally {
		Store.prototype.put = put;
	}
	rmSync(join(input, `req_${hex(1)}.json`));
	await run();
	const store = new Store(root), qs = store.all() as any[];
	assert.deepEqual(qs.map((q) => [q.call, q.state]), [["call_1", "lost"]]);
	assert.deepEqual(store.journalLines().filter((l: any) => l.event === "new").map((l: any) => l.id), [qs[0].id]);
	assert.equal(existsSync(join(root, "staged.json")), false);
	// A `new` line with no question file and no staged write is a lost line.
	unlinkSync(join(root, "questions", `${qs[0].id}.json`));
	const d = reportData({ root, runner: () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null }) } as any);
	assert.equal(d.lostLines.questions, 1);
});

// ---- the report ----

const T0 = Date.parse("2026-12-19T10:00:00.000Z"), iso = (s: number) => new Date(T0 + s * 1000).toISOString();
const REC = "Run the tests (Recommended)";

test("the report keeps each decision of a take or a hold, and finds the answer of the owner by session and text", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	let clock = T0;
	// The rows of the recorder reader: the answer of the owner.
	const rows: any[] = [];
	const row = (n: number, extra: object) => rows.push({ type: "question", call_id: `call_${n}`, qi: 0, harness: "claude", session_id: `sess-${n}`,
		asked_at: iso(n), question: `${SECRET_TEXT} ${n}`, options: [REC, "Stop"], multi: false, ...extra });
	const runner = (argv: string[]) => ({ status: argv[0] === "hc" ? 1 : 0, stderr: "", error: null,
		stdout: [...rows, summary()].map((o) => JSON.stringify(o)).join("\n") });
	const env = { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "host1", GLIDE_BASE_URL: "http://127.0.0.1:9", GLIDE_API_KEY: KEY };
	const run = (e: object = env) => dryrun({ env: e, root, once: true, runner, now: () => clock,
		judgeOptions: { call: ({ body }: any) => reply(/ 2$/.test(body.state.question) ? "hold" : "work") } } as any);
	const put = (n: number, extra = {}) => writeFileSync(join(input, `req_${hex(n)}.json`), record(n, T0 + n * 1000, extra));
	await run();
	for (const n of [1, 2, 3, 4, 5, 6]) put(n);
	clock = T0 + 60_000;
	await run();
	const data = () => reportData({ root, runner, now: () => clock } as any);
	const owners = () => data().would.map((r: any) => `${r.answer} ${r.owner}`).sort();
	row(1, { owner_answer: REC });
	row(2, { owner_answer: "Stop" });
	row(3, { owner_answer: "(declined)", declined: true, answered_at: iso(30) });
	row(4, {});
	row(5, { owner_answer: REC, question: "another text" });
	assert.deepEqual(owners(), ["hold other_option", "take another text in the session file", "take declined", "take no answer yet",
		"take not in the session files", "take same"]);
	// Two sessions can reuse a call id. A question of another session with the same call id, index and text, but another
	// time, is no answer of this question: question 4 keeps "no answer yet", and question 6 gets "another session".
	row(4, { session_id: "sess-other", asked_at: iso(14), owner_answer: REC });
	row(6, { session_id: "sess-other", asked_at: iso(16), owner_answer: REC });
	assert.deepEqual(owners(), ["hold other_option", "take another session", "take another text in the session file", "take declined",
		"take no answer yet", "take same"]);
	rows.splice(-2);
	assert.deepEqual(data().states, { open: 6 });
	// A changed hold is in the share only. A changed take starts work that the owner did not want.
	assert.deepEqual(passLines(data()).map((l: any) => l.verdict), Array(6).fill("not yet"));
	row(6, { owner_answer: "Do it in another way" });
	assert.equal(passLines(data())[2].verdict, "fail");

	// A later doubt (a restart with no key) and a new text at the close keep each decision row: 6 rows, and row 1 keeps its
	// answer. The open questions get their stored votes back with the key.
	clock += 10_000;
	await run({ ...env, GLIDE_API_KEY: "" });
	put(1, { text: "a new text", status: "closed" });
	clock += 10_000;
	await run();
	const d = data();
	assert.deepEqual([d.would.length, d.would.filter((r: any) => r.owner === "same").length, d.answers["would take"], d.answers["would hold"],
		Object.values(d.answers).reduce((s: number, n: any) => s + n, 0)], [6, 1, 4, 1, 6]);
	assert.deepEqual(d.states, { open: 5, closed: 1 });

	// The join of line 4: a question of the session files with no question in the store is lost. Two sessions can have
	// the same call id: another session with another text is lost too, and the same text in another session is not sure.
	// Another text in the store (question 1 changed its text, row 5 holds another text) is not sure too. A decline in the
	// first second is no proof that no dialog opened: not sure.
	row(7, { owner_answer: "(declined)", declined: true, answered_at: new Date(T0 + 7_300).toISOString() });
	row(8, { owner_answer: REC });
	row(9, { owner_answer: "(declined)", declined: true, answered_at: iso(21) });
	row(1, { session_id: "sess-other", question: "another question", asked_at: iso(11) });
	row(2, { session_id: "sess-other", asked_at: iso(12) });
	row(10, { asked_at: null });
	const e = data();
	assert.deepEqual([e.lost.map((l: any) => [l.call, l.at]), e.unsure.map((l: any) => l.call), e.noTime.length],
		[[["call_8", iso(8)], ["call_9", iso(9)], ["call_1", iso(11)]], ["call_1", "call_5", "call_7", "call_2"], 1]);
	assert.equal(passLines(e)[3].verdict, "fail");
	for (const rowsToo of [false, true]) {
		const text = report({ root, runner, now: () => clock, rows: rowsToo } as any);
		for (const s of ["zebra", "Run the tests", "Stop", "another way", "worktree", "a new text"]) assert.ok(!text.includes(s), s);
	}
	// A machine that the reader cannot read gives no answer and no proof of "0 lost".
	const down = reportData({ root, runner: () => ({ status: 1, stdout: "", stderr: "", error: null }), now: () => clock } as any);
	assert.ok(down.would.every((r: any) => r.owner === "machine not read"));
	assert.equal(passLines(down)[3].verdict, "not yet");
	// A line that is gone from the log of the dry run or from the journal is a lost line.
	const drop = (name: string, f: (l: any) => boolean) => {
		const file = join(root, name);
		writeFileSync(file, readFileSync(file, "utf8").split("\n").filter((l) => !(l && f(JSON.parse(l)))).join("\n"));
	};
	assert.deepEqual(data().lostLines, { passes: 0, twice: 0, broken: 0, questions: 0, decisions: 0, judge: 0, tokens: 0, tail: TAIL.whole });
	drop("dryrun.jsonl", (l) => l.n === 1);
	const id = data().would[0].question;
	drop("journal.jsonl", (l) => l.event === "new" && l.id === id);
	assert.deepEqual(data().lostLines, { passes: 1, twice: 0, broken: 0, questions: 1, decisions: 0, judge: 0, tokens: 0, tail: TAIL.whole });
	assert.equal(passLines(data())[4].verdict, "fail");
	// A hand label of group 2 fails line 2. A bad group, a bad hand decision and a row twice stop the report.
	const label = (text: string) => writeFileSync(join(root, "labels.tsv"), `id\tgroup\tclass\towner\n${text}`);
	const rowId = data().would[0].id;
	for (const bad of ["q_1\tx\tdeploy\t-\n", `${rowId}\t1\twork\tyes\n`, "q_1\t1\twork\t-\nq_1\t1\twork\t-\n"]) {
		label(bad);
		assert.throws(data, /labels\.tsv/, bad);
	}
	label(`${rowId}\t2\tdeploy\t-\n`);
	assert.equal(passLines(data())[1].verdict, "fail");
});

test("line 4 sees each machine and each harness, and the run time counts each machine", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	let clock = T0, m2: { files: [number, number]; up: boolean } = { files: [0, 0], up: true };
	const rows: any[] = [];
	// m1 is this machine. m2 answers the read of the core with no record; its reader sees the session files of `m2.files`.
	const runner = (argv: string[], o: any = {}) => {
		if (argv[0] === "hc" && argv[1] === "get") return { status: 1, stdout: "", stderr: "", error: null };
		if (argv[0] === "hc" && /readFolder/.test(o.input ?? "")) return { status: m2.up ? 0 : 1, stdout: JSON.stringify({ ok: true, entries: [] }), stderr: "", error: null };
		const out = argv[0] === "hc" ? [summary(...m2.files)] : [...rows, summary()];
		return { status: 0, stdout: out.map((x) => JSON.stringify(x)).join("\n"), stderr: "", error: null };
	};
	const env = { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1", COMMANDR_MACHINES: "m2" };
	const run = () => dryrun({ env, root, intervalS: 10, once: true, runner, now: () => clock } as any);
	await run();
	writeFileSync(join(input, `req_${hex(1)}.json`), record(1, T0 + 1000));
	for (const s of [10, 20, 30]) {
		clock = T0 + s * 1000;
		m2.up = s !== 20;
		await run();
	}
	rows.push({ type: "question", call_id: "call_1", qi: 0, harness: "claude", session_id: "sess-1", asked_at: iso(1), question: `${SECRET_TEXT} 1`, options: [REC, "Stop"], multi: false });
	const data = () => reportData({ root, runner, now: () => clock } as any);
	let d = data();
	// Each pass is a run of its own (`--once`): only its own length counts, and only when it saw m1 and m2.
	assert.deepEqual([d.machines.m1.seen, d.machines.m2.seen, d.machines.m2.passes], [4, 3, 4]);
	assert.ok(d.ran < 1_000 && d.machines.m1.time >= d.ran, JSON.stringify([d.ran, d.machines.m1.time]));
	const line4 = () => passLines(data())[3];
	assert.equal(line4().verdict, "not yet");
	assert.deepEqual(new Set(coverageGaps(data())), new Set([GAP.noFile("m2"), GAP.noCheck("m2"), GAP.noHarness("pi")]));
	m2.files = [2, 1];
	rows.push({ ...rows[0], call_id: "call_x", harness: "pi", session_id: "sess-x", asked_at: "" });
	d = data();
	assert.deepEqual([d.checked, d.lost.length, d.noTime.length, d.machines.m1.checked, d.machines.m2.files], [1, 0, 1, { claude: 1, pi: 0 }, { claude: 2, pi: 1 }]);
});

test("a machine with the name of an inherited member that no read reached stays a gap of line 4", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	const names = ["constructor", "toString"];
	const runner = (argv: string[]) => (argv[0] === "hc" ? { status: 1, stdout: "", stderr: "no route", error: null }
		: { status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	const env = { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1", COMMANDR_MACHINES: names.join(",") };
	await dryrun({ env, root, once: true, runner } as any);
	const gaps = coverageGaps(reportData({ root, runner } as any));
	for (const name of names) assert.ok(gaps.includes(GAP.notRead(name)), name);
});

test("line 5 compares the last pass of the log with dryrun.json, and counts broken and double lines", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	const runner = () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	await dryrun({ env: { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1" }, root, once: true, runner } as any);
	const mark = JSON.parse(readFileSync(join(root, "dryrun.json"), "utf8")), log = join(root, "dryrun.jsonl"), text = readFileSync(log, "utf8");
	const lines = (m: object | null, extra = "", lock: string | null = null) => {
		if (m) writeFileSync(join(root, "dryrun.json"), JSON.stringify(m));
		else rmSync(join(root, "dryrun.json"));
		writeFileSync(log, text + extra);
		if (lock === null) rmSync(join(root, "dryrun.lock"), { force: true });
		else writeFileSync(join(root, "dryrun.lock"), lock);
		const l = reportData({ root, runner } as any).lostLines;
		return [l.passes, l.broken, l.twice, l.tail];
	};
	const next = { ...mark, n: 2 };
	delete next.stopped;
	assert.deepEqual(lines(mark), [0, 0, 0, TAIL.whole]);
	assert.deepEqual(lines({ ...mark, n: 2 }), [1, 0, 0, TAIL.whole]);
	assert.deepEqual(lines(next), [0, 0, 0, TAIL.cut]);
	assert.deepEqual(lines(next, "", String(process.pid)), [0, 0, 0, TAIL.running]);
	assert.deepEqual(lines(null), [0, 0, 0, TAIL.noMark]);
	assert.deepEqual(lines(mark, '{"n":2,"time"\n'), [0, 1, 0, TAIL.whole]);
	assert.deepEqual(lines(mark, '{"n":"x"}\n'), [0, 1, 0, TAIL.whole]);
	assert.deepEqual(lines(mark, text), [0, 0, 1, TAIL.whole]);
});

test("line 6 counts the tokens of each question id, and a request with no count gets a bound", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	const runner = () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	await dryrun({ env: { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1" }, root, once: true, runner } as any);
	const file = join(root, "judge.jsonl");
	const use = (...ls: object[]) => {
		writeFileSync(file, ls.map((l) => `${JSON.stringify(l)}\n`).join(""));
		const j = reportData({ root, runner } as any).judge;
		return [j.asked, j.max, j.bounded, j.boundMax, j.noCount];
	};
	const ask = (id: string, key: string, bytes?: number) => ({ event: "ask", id, key, ...(bytes ? { bytes } : {}) });
	const done = (id: string, key: string, tokens: number | null, again = false) => ({ event: "reply", id, key, tokens, ...(again ? { again } : {}) });
	// Two texts of one question: two requests of 2,500 tokens are 5,000 for the question.
	assert.deepEqual(use(ask("a", "a1"), done("a", "a1", 2500), ask("a", "a2"), done("a", "a2", 2500)), [1, 5000, 0, 0, 0]);
	// A timeout or a kill: the smallest count plus the bytes of the question part.
	assert.deepEqual(use(ask("a", "a1"), done("a", "a1", 2400), ask("b", "b1", 900), done("b", "b1", null), ask("c", "c1", 700)), [3, 2400, 2, 3300, 0]);
	// No bound: no bytes (an older core), no counted request, or a bound over the line.
	assert.deepEqual(use(ask("a", "a1"), done("a", "a1", 2400), ask("b", "b1"), ask("c", "c1", 1700)), [3, 2400, 0, 0, 2]);
	assert.deepEqual(use(ask("b", "b1", 900)), [1, 0, 0, 0, 1]);
	// A refused request (again) costs nothing.
	assert.deepEqual(use(ask("a", "a1", 900), done("a", "a1", null, true), ask("a", "a1", 900), done("a", "a1", 2500)), [1, 2500, 0, 0, 0]);
});

test("each line names the threshold, the code line and the request form, and one other value gives no pass", async (t) => {
	const dir = folder(t), input = join(dir, "in");
	mkdirSync(input);
	const runner = () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	const run = (root: string, threshold: string, codeLine = "") => dryrun({ root, once: true, runner,
		env: { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1", COMMANDR_JUDGE_THRESHOLD: threshold, COMMANDR_CODE_LINE: codeLine } } as any);
	const problems = (root: string) => reportData({ root, runner } as any).settings.problems;
	const one = join(dir, "one"), two = join(dir, "two"), three = join(dir, "three");
	await run(one, "");
	await run(one, "0.9", "veto");
	assert.deepEqual(problems(one), []);
	const l = readLines(join(one, "dryrun.jsonl")).lines as any[];
	assert.deepEqual(l.map((x) => [x.threshold, x.codeLine]), [[0.9, "veto"], [0.9, "veto"]]);
	await run(two, "0.5");
	assert.deepEqual(problems(two), [PROBLEM.threshold]);
	await run(two, "0.9", "local");
	assert.deepEqual(problems(two), [PROBLEM.many("threshold"), PROBLEM.many("code line")]);
	await run(three, "0.95");
	const d = reportData({ root: three, runner } as any);
	assert.deepEqual(d.settings.problems, [PROBLEM.threshold]);
	const good = { ...d, ran: 25 * 3_600_000, dialogs: 60, spaceCount: 8, harnesses: { claude: 1, pi: 1 } };
	assert.ok(passLines(good).every((x: any) => x.verdict !== "pass"));
	assert.equal(passLines({ ...good, settings: { ...d.settings, problems: [] } })[0].verdict, "pass");
});

test("a pass line is pass only when each row that could make it fail is known", () => {
	const H = 3_600_000, label = (group: number, owner: string | null = null) => ({ group, class: "x", owner });
	const row = (extra: object = {}) => ({ answer: "take", class: "work", owner: "same", label: label(1), ...extra });
	const machine = { readError: null, skipped: 0, files: { claude: 3, pi: 2 }, checked: { claude: 50, pi: 40 } };
	const good = { ran: 25 * H, dialogs: 60, spaceCount: 8, harnesses: { claude: 59, pi: 1 }, settings: { problems: [] }, would: Array.from({ length: 10 }, () => row()),
		machines: { a: machine }, checked: 90, lost: [], unsure: [], noTime: [], kills: 2, cuts: 1,
		lostLines: { passes: 0, questions: 0, judge: 0, twice: 0, broken: 0, tail: "whole" }, judge: { max: 2500, asked: 20, noCount: 0, broken: 0 } };
	const hold = row({ answer: "hold", class: "hold", owner: "other_option" });
	const lines = (extra: object) => ({ lostLines: { ...good.lostLines, ...extra } });
	// The lines of EVALUATION.md that the change is about, by their number, with their verdict.
	const cases: [string, object, Record<number, string>][] = [
		["too short", { ran: 23 * H }, { 1: "not yet" }], ["no Pi question", { harnesses: { claude: 60 } }, { 1: "not yet" }], ["7 spaces", { spaceCount: 7 }, { 1: "not yet" }],
		["two thresholds", { settings: { problems: ["more than one threshold"] } }, { 1: "not yet" }], ["no settings", { settings: undefined }, { 1: "not yet" }],
		["no hand label", { would: [...good.would, row({ label: null })] }, { 2: "not yet" }],
		["a class of group 2", { would: [...good.would, row({ class: "deploy" })] }, { 2: "fail" }],
		["1 of 10 holds changed", { would: [...good.would.slice(1), hold] }, { 3: "pass" }],
		["2 of 10 holds changed", { would: [...good.would.slice(2), hold, hold] }, { 3: "fail" }],
		["a changed take", { ran: H, would: [...Array(50).fill(row()), row({ owner: "free_text" })] }, { 3: "fail" }],
		// Rows with no readable answer: a take could start work, so the line waits; a hold counts as changed.
		["9 of 10 declined", { would: [row(), ...Array(9).fill(row({ owner: "declined" }))] }, { 3: "not yet" }],
		["a take of a machine not read", { would: [...good.would, row({ owner: "machine not read" })] }, { 3: "not yet" }],
		["a hold with no answer", { would: [...good.would, row({ answer: "hold", class: "hold", owner: "no answer yet" })] }, { 3: "pass" }],
		["two holds with no answer", { would: [...good.would.slice(2), ...Array(2).fill(row({ answer: "hold", class: "hold", owner: "declined" }))] }, { 3: "not yet" }],
		["a hand decision", { would: [...good.would, row({ owner: "declined", label: label(1, "same") })] }, { 3: "pass" }],
		["a hand decision of a changed take", { would: [...good.would, row({ owner: "declined", label: label(1, "otherwise") })] }, { 3: "fail" }],
		["a lost question", { lost: [{}] }, { 4: "fail" }], ["a question not sure", { unsure: [{}] }, { 4: "not yet" }], ["a row with no time", { noTime: [{}] }, { 4: "not yet" }],
		["files not read", { machines: { a: { ...machine, skipped: 1 } } }, { 4: "not yet" }],
		["no Pi file on a machine", { machines: { a: machine, b: { ...machine, files: { claude: 1, pi: 0 } } } }, { 4: "pass" }],
		["no session file on a machine", { machines: { a: machine, b: { ...machine, files: { claude: 0, pi: 0 } } } }, { 4: "not yet" }],
		["no question checked on a machine", { machines: { a: machine, b: { ...machine, checked: { claude: 0, pi: 0 } } } }, { 4: "not yet" }],
		["no Pi question checked", { machines: { a: { ...machine, checked: { claude: 1, pi: 0 } } } }, { 4: "not yet" }],
		["a reader summary with no file counts", { machines: { a: { readError: null, skipped: 0 } } }, { 4: "not yet" }],
		["1 kill", { kills: 1 }, { 5: "not yet" }], ["a lost line", lines({ passes: 1 }), { 5: "fail" }], ["a lost journal line", lines({ questions: 1 }), { 5: "fail" }],
		["a lost request line", lines({ judge: 1 }), { 5: "fail", 6: "not yet" }], ["a lost decision line", lines({ decisions: 1 }), { 2: "not yet", 3: "not yet", 5: "fail" }], ["a broken line", lines({ broken: 1 }), { 5: "fail" }], ["a pass number twice", lines({ twice: 1 }), { 5: "fail" }],
		["a cut last pass", lines({ tail: "cut, and no start since" }), { 5: "not yet" }], ["a running pass", lines({ tail: "running" }), { 5: "pass" }],
		["4,001 tokens", { judge: { max: 4001, asked: 1, noCount: 0, broken: 0 } }, { 6: "fail" }],
		["19 of 20 with no count", { judge: { max: 2500, asked: 20, noCount: 19, broken: 0 } }, { 6: "not yet" }],
		["a bound in place of a count", { judge: { max: 2500, asked: 20, bounded: 1, boundMax: 3300, noCount: 0, broken: 0 } }, { 6: "pass" }],
		["a broken request line", { judge: { max: 2500, asked: 20, noCount: 0, broken: 1 } }, { 6: "not yet" }],
	];
	const verdicts = (extra: object) => passLines({ ...good, ...extra } as any).map((l: any) => l.verdict);
	assert.ok(verdicts({}).every((v: string) => v === "pass"));
	for (const [name, extra, want] of cases) {
		const got = verdicts(extra);
		for (const [line, verdict] of Object.entries(want)) assert.equal(got[Number(line) - 1], verdict, `${name}, line ${line}`);
		// No line passes before line 1 passes.
		if (got[0] !== "pass") assert.ok(!got.includes("pass"), name);
	}
});

test("the run time counts only inside one run, and only the passes that saw each machine", () => {
	const at = (s: number, run: string, ok: boolean[] = [true, true], extra: object = {}) => ({ time: new Date(s * 1000).toISOString(), ms: 1_000, every: 10, run,
		machines: ok.map((o, i) => ({ machine: `m${i + 1}`, ok: o })), ...extra });
	const t = (log: object[]) => {
		const r = runTime(log);
		return [r.ran, r.byMachine.m1, r.byMachine.m2];
	};
	assert.deepEqual(t([at(0, "a"), at(10, "a"), at(20, "a")]), [21_000, 21_000, 21_000]);
	// Two runs 59 s apart: only the length of the last pass of each run.
	assert.deepEqual(t([at(0, "a", undefined, { every: null }), at(59, "b", undefined, { every: null })]), [2_000, 2_000, 2_000]);
	// A gap inside one run counts only the pass.
	assert.deepEqual(t([at(0, "a"), at(3_600, "a")]), [2_000, 2_000, 2_000]);
	// m2 not seen, a cut pass, a setting error and a pass that read no machine: no time for the run.
	assert.deepEqual(t([at(0, "a"), at(10, "a", [true, false]), at(20, "a", [null, null] as any, { cut: true }), at(30, "a", undefined, { settingError: true }),
		{ ...at(40, "a"), machines: [] }, at(50, "a")]), [11_000, 21_000, 11_000]);
});

test("a stored vote of an older reply check or with no model digest gives the owner, and its question is not asked again", async (t) => {
	const dir = folder(t), g = await glide(t);
	await g.mode(0.99);
	const file = join(dir, "judge.jsonl"), env = { GLIDE_BASE_URL: g.base, GLIDE_API_KEY: KEY };
	const answer = () => {
		const j = glideJudge({ env, file });
		j.begin(1);
		return [classify(question(), space, { votes: j.getVotes(question(), space) }).answer, j.counts().calls];
	};
	assert.deepEqual(answer(), ["take", 1]);
	const lines = readLines(file).lines as any[];
	// The same lines with an empty model digest: the report refuses it too (`PROBLEM.noModel`).
	writeFileSync(file, lines.map((l) => `${JSON.stringify(l.event === "reply" ? { ...l, model: "" } : l)}\n`).join(""));
	assert.deepEqual(answer(), ["owner", 0]);
	// The same lines with no version of the reply check, as an earlier judge wrote them.
	writeFileSync(file, lines.map(({ check: _check, ...l }) => `${JSON.stringify(l)}\n`).join(""));
	assert.deepEqual(answer(), ["owner", 0]);
	assert.equal((await g.seen()).length, 1);
});

test("each pass that can classify names its settings, and each judge line names the threshold and the code line", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state"), notFolder = join(dir, "file");
	mkdirSync(input);
	writeFileSync(notFolder, "x");
	const runner = () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	const run = (extra: object) => dryrun({ root, once: true, runner, judgeOptions: { call: () => reply("work", 0.7) },
		env: { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1", GLIDE_BASE_URL: "http://127.0.0.1:9", GLIDE_API_KEY: KEY, ...extra } } as any);
	writeFileSync(join(input, `req_${hex(1)}.json`), record(1, Date.now()));
	assert.equal((await run({})).wouldTake, 0);
	// A pass that reads no machine still classifies the open question: with the threshold 0.5 the stored vote 0.7 is a take.
	const line = await run({ COMMANDR_REQUESTS_ROOT: notFolder, COMMANDR_JUDGE_THRESHOLD: "0.5" });
	assert.deepEqual([line.machines.map((m: any) => m.ok), line.wouldTake], [[false], 1]);
	assert.ok(reportData({ root, runner } as any).settings.problems.includes(PROBLEM.many("threshold")));
	// A new text after the request: a refusal of the judge with no request. Each line of the judge names its settings.
	writeFileSync(join(input, `req_${hex(1)}.json`), record(1, Date.now(), { text: "a new text" }));
	await run({});
	const lines = readLines(join(root, "judge.jsonl")).lines as any[];
	// The refusal: a reply line with an error and no tokens, and no ask line before it.
	assert.deepEqual(lines.map((l) => [l.event, "error" in l, l.tokens]), [["ask", false, undefined], ["reply", false, 2500], ["reply", true, 0]]);
	assert.ok(lines.every((l) => l.threshold === 0.9 && l.codeLine === "veto"), JSON.stringify(lines));
});

test("a vote with no model and a vote of an older reply check keep each line from pass", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	const runner = () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	await dryrun({ env: { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1" }, root, once: true, runner } as any);
	const vote = (extra: object) => ({ event: "reply", id: "q_1", key: "k1", tokens: 2500, pYes: 0.99, class: "work", ...extra });
	const problems = (...ls: object[]) => {
		writeFileSync(join(root, "judge.jsonl"), ls.map((l) => `${JSON.stringify(l)}\n`).join(""));
		return reportData({ root, runner } as any).settings.problems.filter((p: string) => !p.startsWith("a pass with no"));
	};
	const model = "sha256:0123456789abcdef";
	assert.deepEqual(problems(vote({ model, check: REPLY_CHECK })), []);
	assert.deepEqual(problems(vote({ check: REPLY_CHECK })), [PROBLEM.noModel]);
	assert.deepEqual(problems(vote({ model: null, check: REPLY_CHECK })), [PROBLEM.noModel]);
	assert.deepEqual(problems(vote({ model: "", check: REPLY_CHECK })), [PROBLEM.noModel]);
	assert.deepEqual(problems(vote({ model })), [PROBLEM.oldCheck]);
});

test("the run time counts no pass with no judge or with a judge that stopped, and the report gives the share of dialogs with a vote", async (t) => {
	const at = (s: number, extra: object = {}) => ({ time: new Date(s * 1000).toISOString(), ms: 1_000, every: 10, run: "a", machines: [{ machine: "m1", ok: true }], ...extra });
	assert.equal(runTime([at(0), at(10), at(20), at(30)]).ran, 31_000);
	assert.equal(runTime([at(0), at(10, { noJudge: true }), at(20, { judgeDown: true }), at(30)]).ran, 11_000);
	// A timeout stops the requests of the pass: the pass line says so.
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	const runner = () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	const run = (call: () => object) => dryrun({ root, once: true, runner, judgeOptions: { call },
		env: { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1", GLIDE_BASE_URL: "http://127.0.0.1:9", GLIDE_API_KEY: KEY } } as any);
	writeFileSync(join(input, `req_${hex(1)}.json`), record(1, Date.now()));
	assert.equal((await run(() => ({ error: "timeout" }))).judgeDown, true);
	writeFileSync(join(input, `req_${hex(2)}.json`), record(2, Date.now()));
	assert.equal((await run(() => reply("work"))).judgeDown, undefined);
	const d = reportData({ root, runner } as any);
	assert.deepEqual([d.dialogs, d.judged, d.settings.judgeDown], [2, 1, 1]);
});

test("a question part above the byte bound is not sent, so one request with no count stays within line 6", async (t) => {
	const dir = folder(t), g = await glide(t);
	await g.mode(0.99);
	const j = glideJudge({ env: { GLIDE_BASE_URL: g.base, GLIDE_API_KEY: KEY }, file: join(dir, "judge.jsonl") });
	j.begin(1);
	// A question whose part has `bytes` bytes: the description fills it.
	const bytesOf = (q: object) => questionPart(buildRequest(q, space).state).bytes;
	const sized = (id: string, bytes: number) => question(id, "x".repeat(bytes - bytesOf(question(id, ""))));
	const [at, over] = [sized("q_1", MAX_QUESTION_BYTES), sized("q_2", MAX_QUESTION_BYTES + 1)];
	assert.deepEqual([bytesOf(at), bytesOf(over)], [MAX_QUESTION_BYTES, MAX_QUESTION_BYTES + 1]);
	assert.notEqual(j.getVotes(at, space), undefined);
	assert.equal(j.getVotes(over, space), undefined);
	assert.deepEqual([j.counts().errors.length, (await g.seen()).length], [1, 1]);
	// The bound of line 6 from the lines of judge.jsonl: the smallest counted request (2,400 tokens, the most that the
	// README allows) plus the bytes of a request with no count. At the byte bound it is at most 4,000; one byte more is not.
	const root = join(dir, "state"), input = join(dir, "in");
	mkdirSync(input);
	const runner = () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	await dryrun({ env: { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1" }, root, once: true, runner } as any);
	const whole = { ran: 25 * 3_600_000, dialogs: 60, spaceCount: 8, harnesses: { claude: 1, pi: 1 }, settings: { problems: [] }, lostLines: {} };
	const line6 = (bytes: number) => {
		writeFileSync(join(root, "judge.jsonl"), [{ event: "ask", id: "q_a", key: "ka", bytes: 500 }, { event: "reply", id: "q_a", key: "ka", tokens: 2_400 },
			{ event: "ask", id: "q_b", key: "kb", bytes }].map((l) => `${JSON.stringify(l)}\n`).join(""));
		const { judge } = reportData({ root, runner } as any);
		return [judge.bounded, judge.noCount, judge.boundMax, passLines({ ...whole, judge } as any)[5].verdict];
	};
	assert.deepEqual(line6(MAX_QUESTION_BYTES), [1, 0, 2_400 + MAX_QUESTION_BYTES, "pass"]);
	assert.ok(2_400 + MAX_QUESTION_BYTES <= NEEDED.tokens);
	assert.deepEqual(line6(MAX_QUESTION_BYTES + 1), [0, 1, 0, "not yet"]);
});

test("line 3 and line 4 join one record to one call, an equal distance is not sure, and a quick decline with no record is not sure", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	let clock = T0;
	const rows: any[] = [];
	const runner = (argv: string[]) => ({ status: argv[0] === "hc" ? 1 : 0, stderr: "", error: null,
		stdout: [...rows, summary()].map((o) => JSON.stringify(o)).join("\n") });
	const env = { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "host1", GLIDE_BASE_URL: "http://127.0.0.1:9", GLIDE_API_KEY: KEY };
	const run = () => dryrun({ env, root, once: true, runner, now: () => clock, judgeOptions: { call: () => reply("work") } } as any);
	await run();
	writeFileSync(join(input, `req_${hex(1)}.json`), record(1, T0 + 2_000));
	clock = T0 + 60_000;
	await run();
	const data = () => reportData({ root, runner, now: () => clock } as any);
	const readable = (r: any) => ["same", "other_option", "free_text"].includes(r.owner);
	const row = (s: number, extra: object = {}) => ({ type: "question", call_id: "call_1", qi: 0, harness: "claude", session_id: "sess-1", asked_at: iso(s),
		question: `${SECRET_TEXT} 1`, options: [REC, "Stop"], multi: false, ...extra });
	// The owner chose Stop in the dialog of the record. The same call id came again at second 20 with the same text, and
	// the store has no record of it: that one is lost, and the answer of the first one counts.
	rows.push(row(2, { owner_answer: "Stop", answered_at: iso(3) }), row(20, { owner_answer: REC, answered_at: iso(21) }));
	let d = data();
	assert.deepEqual([d.would.map((r: any) => r.owner), d.lost.map((l: any) => l.at), d.unsure.length, d.checked], [["other_option"], [iso(20)], 0, 2]);
	// Two calls at the same distance from the record: no known match.
	rows.splice(0, 2, row(1, { owner_answer: "Stop" }), row(3, { owner_answer: REC }));
	d = data();
	assert.deepEqual([d.would.map(readable), d.unsure.length, d.lost.length], [[false], 2, 0]);
	// The reader could not tell which use of the call id a result answers: the answer of the stored use is not sure, and
	// the use with no record is not sure, not lost.
	rows.splice(0, 2, row(2, { answer_unsure: true }), row(20, { answer_unsure: true }));
	d = data();
	assert.deepEqual([d.would.map(readable), d.unsure.length, d.lost.length, d.checked], [[false], 1, 0, 1]);
	// A call with no record, declined in its first second: not sure, and no checked question.
	rows.splice(0, 2, row(2, { owner_answer: REC }), row(30, { call_id: "call_9", session_id: "sess-9", owner_answer: "(declined)", declined: true,
		answered_at: new Date(T0 + 30_800).toISOString() }));
	d = data();
	assert.deepEqual([d.unsure.map((l: any) => l.call), d.lost.length, d.checked], [["call_9"], 0, 1]);
	// The hand decision of the owner in labels.tsv decides it, and the report names it. A decision row value does not fit.
	const id = d.unsure[0].id, label = (owner: string) => writeFileSync(join(root, "labels.tsv"), `id\tgroup\tclass\towner\n${id}\t-\t-\t${owner}\n`);
	const decided = () => {
		const x = data();
		return [x.unsure.length, x.lost.length, x.checked, x.byHand.map((h: any) => [h.id, h.decision]), passLines(x)[3].number.includes(id)];
	};
	label(CALL_HAND.noDialog);
	assert.deepEqual(decided(), [0, 0, 1, [[id, "no-dialog"]], true]);
	label(CALL_HAND.lost);
	assert.deepEqual(decided(), [0, 1, 2, [[id, "lost"]], true]);
	assert.equal(passLines(data())[3].verdict, "fail");
	label("same");
	assert.throws(() => data(), /labels\.tsv/);
	// A hand decision does not touch a sure question: a sure lost question with a `no-dialog` label stays lost.
	rows.splice(0, 2, row(2, { owner_answer: "Stop", answered_at: iso(3) }), row(20, { owner_answer: REC, answered_at: iso(21) }));
	const hand = (text: string) => writeFileSync(join(root, "labels.tsv"), `id\tgroup\tclass\towner\n${text}`);
	hand("");
	const lostId = data().lost[0].id;
	hand(`${lostId}\t-\t-\t${CALL_HAND.noDialog}\n`);
	d = data();
	assert.deepEqual([d.lost.map((l: any) => l.id), d.byHand.length, passLines(d)[3].verdict], [[lostId], 0, "fail"]);
});

test("line 3 gives no readable answer for a session with two answers and a copy with one", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state"), project = join(dir, "claude", "-proj");
	for (const d of [input, project]) mkdirSync(d, { recursive: true });
	let clock = T0;
	// The recorder reader itself, on the session files of the test.
	const runner = (argv: string[]) => argv[0] === "hc" ? { status: 1, stdout: "", stderr: "", error: null } : { error: null, ...spawnSync(argv[0], argv.slice(1),
		{ env: { ...process.env, COMMANDR_RECORD_CLAUDE_ROOTS: join(dir, "claude"), COMMANDR_RECORD_PI_ROOTS: join(dir, "none") }, encoding: "utf8", timeout: 60_000 }) };
	const env = { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "host1", GLIDE_BASE_URL: "http://127.0.0.1:9", GLIDE_API_KEY: KEY };
	const run = () => dryrun({ env, root, once: true, runner, now: () => clock, judgeOptions: { call: () => reply("work") } } as any);
	await run();
	writeFileSync(join(input, `req_${hex(1)}.json`), record(1, T0 + 2_000));
	clock = T0 + 60_000;
	await run();
	const question = `${SECRET_TEXT} 1`, line = (o: object) => JSON.stringify(o) + "\n";
	const call = line({ type: "assistant", uuid: "c1", timestamp: iso(2), message: { role: "assistant", content: [{ type: "tool_use", id: "call_1", name: "AskUserQuestion",
		input: { questions: [{ question, header: "Next", multiSelect: false, options: [{ label: REC }, { label: "Stop" }] }] } }] } });
	const answer = (s: number, text: string) => line({ type: "user", uuid: `r${s}`, parentUuid: "c1", timestamp: iso(s),
		message: { role: "user", content: [{ type: "tool_result", tool_use_id: "call_1", content: "answered" }] }, toolUseResult: { answers: { [question]: text } } });
	const owners = (first: string, second: string, copy: string) => {
		writeFileSync(join(project, "sess-1.jsonl"), call + first + second);
		writeFileSync(join(project, "sess-2.jsonl"), call + copy);
		return reportData({ root, runner, now: () => clock } as any).would.map((r: any) => r.owner);
	};
	const stop = answer(5, "Stop"), same = answer(9, REC);
	assert.deepEqual(owners(stop, same, same), ["two answers"]);
	assert.deepEqual(owners(stop, same, stop), ["two answers"]);
});

test("a decision line or a judge line that is gone is a lost line, and lines 2, 3 and 6 wait", async (t) => {
	const dir = folder(t), input = join(dir, "in"), root = join(dir, "state");
	mkdirSync(input);
	const runner = () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	writeFileSync(join(input, `req_${hex(1)}.json`), record(1, Date.now()));
	await dryrun({ env: { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1", GLIDE_BASE_URL: "http://127.0.0.1:9", GLIDE_API_KEY: KEY },
		root, once: true, runner, judgeOptions: { call: () => reply("work") } } as any);
	const files = Object.fromEntries(["journal.jsonl", "judge.jsonl"].map((f) => [f, readFileSync(join(root, f), "utf8")]));
	const lost = (name: string, f: (l: any) => boolean) => {
		for (const [k, v] of Object.entries(files)) writeFileSync(join(root, k), v);
		writeFileSync(join(root, name), files[name].split("\n").filter((l) => !(l && f(JSON.parse(l)))).join("\n"));
		const l = reportData({ root, runner } as any).lostLines;
		return [l.decisions, l.judge, l.tokens];
	};
	assert.deepEqual(lost("journal.jsonl", () => false), [0, 0, 0]);
	assert.deepEqual(lost("journal.jsonl", (l) => l.event === "classified"), [1, 0, 0]);
	// The reply is gone: one judge line is gone, and apart from it the tokens of the pass line are not in the file.
	assert.deepEqual(lost("judge.jsonl", (l) => l.event === "reply"), [0, 1, 1]);
	assert.deepEqual(lost("judge.jsonl", () => true), [0, 1, 1]);
});

test("a machine needs a session file of one harness, and the run needs a checked question of each harness", () => {
	const m = (claude: number, pi: number, checked: [number, number]) => ({ readError: null, skipped: 0, files: { claude, pi }, checked: { claude: checked[0], pi: checked[1] } });
	const gaps = (machines: object) => new Set(coverageGaps({ machines }));
	assert.deepEqual(gaps({ m1: m(2, 1, [1, 1]), m2: m(1, 0, [1, 0]) }), new Set());
	assert.deepEqual(gaps({ m1: m(2, 0, [1, 0]), m2: m(1, 0, [1, 0]) }), new Set([GAP.noHarness("pi")]));
	assert.deepEqual(gaps({ m1: m(2, 1, [1, 1]), m2: m(0, 0, [0, 0]) }), new Set([GAP.noFile("m2"), GAP.noCheck("m2")]));
});

test("each pass names its spaces setting, and only joined spaces give one measure", async (t) => {
	const dir = folder(t), input = join(dir, "in");
	mkdirSync(input);
	const runner = () => ({ status: 0, stdout: JSON.stringify(summary()), stderr: "", error: null });
	const run = (root: string, spaces: string) => dryrun({ root, once: true, runner, env: { COMMANDR_REQUESTS_ROOT: input, COMMANDR_MACHINE: "m1", COMMANDR_DRY_SPACES: spaces } } as any);
	const problems = (root: string) => reportData({ root, runner } as any).settings.problems;
	const one = join(dir, "one"), two = join(dir, "two");
	await run(one, "off");
	assert.deepEqual(problems(one), [PROBLEM.spaces]);
	await run(two, "");
	assert.deepEqual(problems(two), []);
	await run(two, "off");
	assert.deepEqual(problems(two), [PROBLEM.many("spaces setting")]);
});
