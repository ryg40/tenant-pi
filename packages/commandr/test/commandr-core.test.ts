import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import {
	chmodSync, linkSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, renameSync, rmSync, statSync, symlinkSync, unlinkSync, utimesSync,
	writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test, type TestContext } from "node:test";
import { fileURLToPath } from "node:url";

import { openQuestions, pass, queue, send, stateRoot, status, Store } from "../commandr-core/core.mjs";

// Invented records in the shape of the Herdr app writer (permission-request.py, pi-requests.js).
const T0 = Date.parse("2026-12-19T10:00:00.000Z");
const hex = (n: number) => n.toString(16).padStart(32, "0");
function dialog(n: number, { status = "pending", agent = "claude" } = {}) {
	return {
		v: 1, type: "request.open", id: `req_${hex(n)}`, session: `sess-${n}`, terminal: `t${n}`, kind: "question", agent,
		tool: "AskUserQuestion", status, prompt_id: `p-${n}`, tool_call_id: `call_${n}`,
		questions: [
			{ question: "Pick a colour?", header: "Colour", multi_select: false,
				options: [{ label: "Red (Recommended)", description: "a" }, { label: "Blue", description: "b" }] },
			{ question: "Pick a size?", header: "Size", multi_select: false,
				options: [{ label: "Small", description: "a" }, { label: "Large", description: "b" }] },
		],
		created_at: new Date(T0).toISOString(), expires_at: new Date(T0 + 600_000).toISOString(),
	};
}

type Call = { argv: string[]; opts: unknown };

function world(t: TestContext) {
	const dir = mkdtempSync(join(tmpdir(), "commandr-core-test-"));
	t.after(() => {
		chmodSync(join(dir, "in"), 0o700);
		rmSync(dir, { recursive: true, force: true });
	});
	const input = join(dir, "in"), state = join(dir, "state");
	mkdirSync(input, { mode: 0o700 });
	const env: Record<string, string> = { COMMANDR_REQUESTS_ROOT: input, COMMANDR_STATE_ROOT: state, COMMANDR_MACHINE: "host1", HOME: dir };
	const calls: Call[] = [];
	// Stand-in runner: `hc get` gives a space; each other call fails, unless `remote` answers it.
	let remote: ((argv: string[]) => { status: number; stdout: string; stderr: string; error: string | null }) | null = null;
	const runner = (argv: string[], opts: unknown) => {
		calls.push({ argv, opts });
		if (argv[0] === "hc" && argv[1] === "get") {
			return { status: 0, stdout: JSON.stringify({ state: "live", labels: { "herdr.space": "sp1", where: "proj / 1" } }), stderr: "", error: null };
		}
		if (remote) return remote(argv);
		return { status: 1, stdout: "", stderr: "no route", error: null };
	};
	return {
		input, state, env, calls,
		setRemote: (f: typeof remote) => { remote = f; },
		write: (name: string, text: string) => writeFileSync(join(input, name), text, { mode: 0o600 }),
		pass: (opts: { getVotes?: unknown; now?: () => number } = {}) => pass({ env, runner, now: () => T0 + 60_000, ...opts } as any),
		questions: () => new Store(state).all(),
	};
}

test("a broken or half-written record stops no pass and is counted", (t) => {
	const w = world(t);
	w.write(`req_${hex(1)}.json`, JSON.stringify(dialog(1)));
	w.write(`req_${hex(2)}.json`, JSON.stringify(dialog(2)).slice(0, 80));
	w.write(`req_${hex(3)}.json`, "{\"v\":1,\"type\":\"request.open\"}");
	const r = w.pass();
	assert.equal(r.bad, 2);
	const qs = w.questions();
	assert.equal(qs.filter((q: any) => q.state === "open").length, 2);
	assert.equal(status({ env: w.env }).lastPass?.bad, 2);
	const q = qs.find((x: any) => x.header === "Colour");
	assert.equal(q.recommended, "Red (Recommended)");
	assert.equal(q.space, "sp1");
});

test("a question whose input file went away stays in the store", (t) => {
	const w = world(t);
	const name = `req_${hex(4)}.json`;
	w.write(name, JSON.stringify(dialog(4, { agent: "pi" })));
	w.pass();
	unlinkSync(join(w.input, name));
	w.pass();
	const qs = w.questions();
	assert.equal(qs.length, 2);
	for (const q of qs) {
		assert.equal(q.state, "lost");
		assert.equal(q.harness, "pi");
		assert.equal(q.question.startsWith("Pick a"), true);
	}
	assert.equal((statSync(w.state).mode & 0o777), 0o700);
	assert.equal((statSync(join(w.state, "journal.jsonl")).mode & 0o777), 0o600);
});

test("the core never writes into the input folder, and a dry-run send calls no program", (t) => {
	const w = world(t);
	w.write(`req_${hex(5)}.json`, JSON.stringify(dialog(5)));
	w.write(`req_${hex(6)}.json`, JSON.stringify(dialog(6, { status: "closed" })));
	w.write(`req_${hex(7)}.json`, "{broken");
	const snap = () => readdirSync(w.input).sort().map((n) => {
		const st = statSync(join(w.input, n));
		return [n, st.mtimeMs, st.mode, readFileSync(join(w.input, n), "utf8")];
	});
	const before = snap();
	chmodSync(w.input, 0o500);
	w.pass();
	w.pass();
	chmodSync(w.input, 0o700);
	assert.deepEqual(snap(), before);
	assert.ok(w.calls.every((c) => c.argv[0] === "hc" && (c.argv[1] === "get" || c.argv[1] === "exec")));

	const q = w.questions().find((x: any) => x.state === "open");
	const callsBefore = w.calls.length;
	const r = send(q, q.recommended, { mode: "dry-run", env: w.env });
	assert.equal(r.sent, false);
	assert.equal(w.calls.length, callsBefore);
	assert.deepEqual(snap(), before);
	const would = readFileSync(join(w.state, "journal.jsonl"), "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l))
		.filter((l) => l.event === "would");
	assert.equal(would.length, 1);
	assert.throws(() => send(q, q.recommended, { mode: "live", env: w.env }));
	assert.throws(() => send(q, q.recommended, { env: w.env } as any));
	// A relative state root would make a store in each folder that a command runs in.
	assert.throws(() => stateRoot({ COMMANDR_STATE_ROOT: "." }));
});

test("a linked store path or a state root in the input folder stops the pass, and the input folder gets no file", (t) => {
	const w = world(t);
	w.write(`req_${hex(29)}.json`, JSON.stringify(dialog(29)));
	const before = readdirSync(w.input).sort(), dir = dirname(w.input);
	const cases: [string, () => string][] = [
		["the root is a link to the input folder", () => { symlinkSync(w.input, join(dir, "root-link")); return join(dir, "root-link"); }],
		["questions is a link to the input folder", () => { mkdirSync(join(dir, "q")); symlinkSync(w.input, join(dir, "q", "questions")); return join(dir, "q"); }],
		["journal.jsonl is a link that points nowhere", () => { mkdirSync(join(dir, "j")); symlinkSync(join(w.input, "note"), join(dir, "j", "journal.jsonl")); return join(dir, "j"); }],
		["the root is in the input folder", () => join(w.input, "state")],
	];
	for (const [name, make] of cases) {
		const r = w.pass({ env: { ...w.env, COMMANDR_STATE_ROOT: make() } } as any);
		assert.equal(r.storeDamage.length > 0, true, name);
		assert.deepEqual(readdirSync(w.input).sort(), before, name);
	}
});

test("a journal that is a hard link stops the pass, and the file outside the store stays as it was", (t) => {
	const w = world(t);
	w.write(`req_${hex(30)}.json`, JSON.stringify(dialog(30)));
	const outside = join(dirname(w.input), "outside");
	writeFileSync(outside, "a line of another program\n");
	chmodSync(outside, 0o644);
	mkdirSync(w.state, { mode: 0o700 });
	linkSync(outside, join(w.state, "journal.jsonl"));
	const r = w.pass();
	assert.deepEqual([readFileSync(outside, "utf8"), statSync(outside).mode & 0o777], ["a line of another program\n", 0o644]);
	assert.deepEqual([r.storeDamage.length, r.machines.length, readdirSync(w.state)], [1, 0, ["journal.jsonl"]]);
	assert.equal(status({ env: w.env }).storeDamage.length, 1);
});

test("a state root that is a link to a folder apart from the input stops the pass in each spelling", (t) => {
	const w = world(t);
	const dir = dirname(w.input), target = join(dir, "elsewhere"), alias = join(dir, "alias");
	mkdirSync(target, { mode: 0o700 });
	symlinkSync(target, alias);
	// The input folder is apart from the target, so only the link check can stop these roots.
	for (const root of [alias, `${alias}/`, `${alias}/.`, `${target}/../alias/`]) {
		assert.equal(stateRoot({ COMMANDR_STATE_ROOT: root }), alias, root);
		const r = w.pass({ env: { ...w.env, COMMANDR_STATE_ROOT: root } } as any);
		assert.notDeepEqual(r.storeDamage, [], root);
		assert.deepEqual(readdirSync(target), [], root);
		// A caller with its own root gets the same check.
		assert.notDeepEqual(new Store(root, { input: w.input } as any).layoutDamage(), [], root);
	}
	// A link of a folder above the root stays valid.
	assert.deepEqual(w.pass({ env: { ...w.env, COMMANDR_STATE_ROOT: `${join(alias, "store")}/` } } as any).storeDamage, []);
	assert.deepEqual(readdirSync(join(target, "store")).includes("journal.jsonl"), true);
	// A damage text names the whole store path, also for a root with a final slash.
	const real = join(dir, "real");
	mkdirSync(real, { mode: 0o700 });
	symlinkSync(join(dir, "nowhere"), join(real, "journal.jsonl"));
	assert.ok(w.pass({ env: { ...w.env, COMMANDR_STATE_ROOT: `${real}/` } } as any).storeDamage.some((d: string) => d.includes("journal.jsonl")));
});

test("the read of the input folder and the check of its place use one spelling of it", (t) => {
	const w = world(t);
	const dir = dirname(w.input);
	mkdirSync(join(w.state, "deep"), { recursive: true });
	mkdirSync(join(w.state, "in"));
	symlinkSync(join(w.state, "deep"), join(dir, "l"));
	// `<dir>/l/../in` is the input folder `<dir>/in` in one spelling; through the link it would be a folder in the state root.
	writeFileSync(join(w.state, "in", `req_${hex(40)}.json`), JSON.stringify(dialog(40)));
	w.write(`req_${hex(41)}.json`, JSON.stringify(dialog(41)));
	assert.deepEqual(w.pass({ env: { ...w.env, COMMANDR_REQUESTS_ROOT: `${join(dir, "l")}/../in` } } as any).storeDamage, []);
	assert.deepEqual([...new Set(w.questions().map((q: any) => q.session))], ["sess-41"]);
});

test("a control character of a record or of an hc label does not reach the output of queue", (t) => {
	const w = world(t);
	const rec = dialog(30);
	rec.questions[0].header = "Col\u001b]0;title\u0007our\u009b31m";
	w.write(`req_${hex(30)}.json`, JSON.stringify(rec));
	const labels = { "herdr.space": "sp\u001b]52;c;eA==\u0007", where: "pro\u001b]0;title\u0007j / 1" };
	const runner = (argv: string[]) => (argv[1] === "get"
		? { status: 0, stdout: JSON.stringify({ labels }), stderr: "", error: null } : { status: 1, stdout: "", stderr: "", error: null });
	pass({ env: w.env, runner, now: () => T0 + 60_000 } as any);
	const out = queue({ env: w.env, now: () => T0 + 60_000 });
	assert.equal(w.questions().every((q: any) => q.state === "open" && out.includes(q.id)), true);
	assert.equal(/[\p{Cc}\p{Cf}\u2028\u2029]/u.test(out.replace(/\n/g, "")), false);
});

test("cli status escapes each control and format character of a value, and the value stays the same", (t) => {
	const w = world(t);
	w.pass();
	const error = "bad \u001b]0;x\u0007 \u007f \u009b31m \u202eevil \u2028 \u{e0041}";
	writeFileSync(join(w.state, "machines.json"), JSON.stringify({ two: { lastTry: new Date(T0).toISOString(), error } }), { mode: 0o600 });
	const cli = fileURLToPath(new URL("../commandr-core/cli.mjs", import.meta.url));
	const r = spawnSync(process.execPath, [cli, "status"], { env: { PATH: process.env.PATH ?? "", ...w.env }, encoding: "utf8", timeout: 60_000 });
	assert.equal(r.status, 0, r.stderr);
	assert.equal(/[\p{Cc}\p{Cf}\u2028\u2029]/u.test(r.stdout.replace(/\n/g, "")), false);
	assert.equal(JSON.parse(r.stdout).machines.two.error, error);
});

test("a machine whose runner fails stops no pass", (t) => {
	const w = world(t);
	w.env.COMMANDR_MACHINES = "down1,up1";
	w.write(`req_${hex(8)}.json`, JSON.stringify(dialog(8)));
	w.setRemote((argv) => {
		if (argv.includes("down1")) throw new Error("runner broke");
		const entries = [{ name: `req_${hex(9)}.json`, text: JSON.stringify(dialog(9)) }];
		return { status: 0, stdout: `${JSON.stringify({ ok: true, entries })}\n`, stderr: "", error: null };
	});
	const r = w.pass();
	const byName = Object.fromEntries(r.machines.map((m: any) => [m.machine, m]));
	assert.equal(byName.host1.ok, true);
	assert.equal(byName.down1.ok, false);
	assert.equal(byName.up1.ok, true);
	const machines = new Set(w.questions().map((q: any) => q.machine));
	assert.deepEqual([...machines].sort(), ["host1", "up1"]);
	assert.equal(status({ env: w.env }).machines.down1.error !== null, true);
});

test("bad remote output stops no pass, and a result without ok: true is a failed machine", (t) => {
	const w = world(t);
	w.env.COMMANDR_MACHINES = "item1,nook1,up1";
	w.setRemote((argv) => {
		const out = argv.includes("item1") ? { ok: true, entries: [null, 5] }
			: argv.includes("nook1") ? { entries: [] }
			: { ok: true, entries: [{ name: `req_${hex(9)}.json`, text: JSON.stringify(dialog(9)) }] };
		return { status: 0, stdout: `${JSON.stringify(out)}\n`, stderr: "", error: null };
	});
	const r = w.pass();
	const byName = Object.fromEntries(r.machines.map((m: any) => [m.machine, m]));
	assert.equal(byName.item1.bad, 2);
	assert.equal(byName.nook1.ok, false);
	assert.ok(byName.nook1.error);
	assert.ok(w.questions().some((q: any) => q.machine === "up1"));
	assert.ok(status({ env: w.env }).machines.nook1.error);
});

test("a machine that was not read, and one with another clock, are shown as a doubt in each form of the queue", (t) => {
	const w = world(t), there = T0 + 60_000;
	let clock: number | undefined = there - 60_000; // a minute behind, and its question ends in 20 seconds there
	const card = dialog(12, { expires_at: new Date(there - 40_000).toISOString() });
	w.setRemote((argv) => argv.includes("off1") ? { status: 1, stdout: "", stderr: "", error: null }
		: { status: 0, stdout: JSON.stringify({ ok: true, now: clock, entries: [{ name: `req_${hex(12)}.json`, text: JSON.stringify(card) }] }), stderr: "", error: null });
	const look = (env = w.env) => { const { doubt, questions } = openQuestions({ env }); return [doubt, questions?.length, /^Warning: .*up1/m.test(queue({ env }))]; };
	w.env.COMMANDR_MACHINES = "up1";
	w.pass();
	assert.deepEqual(look(), [{ up1: "the clocks differ" }, 2, true]);
	clock = undefined;
	w.pass({ now: () => there - 60_000 });
	assert.deepEqual(look(), [{ up1: "no time" }, 2, true]);
	clock = there - 60_000;
	w.pass({ now: () => there - 60_000 });
	assert.deepEqual(look(), [{}, 2, false]);
	// Another process, with settings that name no other machine.
	const { COMMANDR_MACHINES: _, ...bare } = w.env;
	w.env.COMMANDR_MACHINES = "off1";
	w.pass();
	assert.deepEqual(look(bare), [{ off1: "failed", up1: "no reading" }, 2, true]);
});

test("a record that turns unreadable or unparsable keeps its stored open question open", (t) => {
	const w = world(t);
	const a = `req_${hex(10)}.json`, b = `req_${hex(11)}.json`;
	w.write(a, JSON.stringify(dialog(10)));
	w.write(b, JSON.stringify(dialog(11)));
	w.pass();
	w.write(a, "{trunc");
	unlinkSync(join(w.input, b));
	symlinkSync(join(w.input, a), join(w.input, b));
	const r = w.pass();
	assert.equal(r.lost, 0);
	assert.ok(w.questions().every((q: any) => q.state === "open"));
});

test("a corrupt store file stops no pass, and a new valid record is still copied", (t) => {
	const w = world(t);
	w.write(`req_${hex(12)}.json`, JSON.stringify(dialog(12)));
	w.pass();
	const qdir = join(w.state, "questions");
	writeFileSync(join(qdir, readdirSync(qdir)[0]), "{trunc");
	w.write(`req_${hex(13)}.json`, JSON.stringify(dialog(13)));
	w.pass();
	assert.ok(w.questions().some((q: any) => q.session === "sess-13"));
	queue({ env: w.env });
	assert.ok(status({ env: w.env }).badStoreFiles >= 1);
});

test("the pass stores what Commandr would do, and the queue shows it", (t) => {
	const w = world(t);
	const rec = dialog(14);
	const ask = (label: string, description: string) => ({ question: "What comes next?", header: "Next", multi_select: false,
		options: [{ label, description }, { label: "Stop", description: "end here" }] });
	rec.questions = [ask("Run the tests (Recommended)", "run the unit tests in the worktree"),
		ask("Deploy the site (Recommended)", "deploy the build to the live host"), rec.questions[1]];
	w.write(`req_${hex(14)}.json`, JSON.stringify(rec));
	const asked: string[] = [];
	const getVotes = (q: any) => {
		asked.push(q.id);
		return [{ yes: true, class: "work" }, { yes: true, class: "work" }];
	};
	w.pass({ getVotes });
	const byRec = (r: string | null) => w.questions().find((q: any) => q.recommended === r);
	const [local, deploy, none] = ["Run the tests (Recommended)", "Deploy the site (Recommended)", null].map(byRec);
	assert.deepEqual([local.wouldAnswer.answer, local.wouldAnswer.by, local.wouldAnswer.label], ["take", "votes", "Run the tests (Recommended)"]);
	assert.equal(deploy.wouldAnswer.answer, "owner");
	assert.equal(deploy.wouldAnswer.by, "code");
	assert.equal(none.wouldAnswer.answer, "owner");
	// Only the question that code does not decide reaches the vote function.
	assert.deepEqual(asked, [local.id]);
	const text = queue({ env: w.env, now: () => T0 + 60_000 }).split("\n");
	assert.match(text.find((l) => l.includes(local.id)) ?? "", /would take Run the tests/);
	assert.match(text.find((l) => l.includes(deploy.id)) ?? "", /for you/);
	assert.deepEqual(status({ env: w.env }).openByAnswer, { take: 1, hold: 0, owner: 2, none: 0 });

	// The next pass computes it again: with no vote function, the same local option goes to the owner.
	w.pass();
	assert.equal(byRec(local.recommended).wouldAnswer.answer, "owner");
	assert.equal(byRec(local.recommended).wouldAnswer.by, "doubt");
});

test("queue takes a machines.json value that is no object", (t) => {
	const w = world(t);
	w.pass();
	writeFileSync(join(w.state, "machines.json"), JSON.stringify({ m1: null }));
	assert.doesNotThrow(() => queue({ env: w.env }));
});

// One open question with a local recommended option and two yes votes.
const work = () => [{ yes: true, class: "work" }, { yes: true, class: "work" }];
function localDialog(n: number) {
	const rec = dialog(n);
	rec.questions = [rec.questions[0]];
	rec.questions[0].options[0] = { label: "Run the tests (Recommended)", description: "run the unit tests in the worktree" };
	return rec;
}

test("a changed text of an open question changes its stored answer", (t) => {
	const w = world(t);
	const rec = localDialog(15);
	w.write(`req_${hex(15)}.json`, JSON.stringify(rec));
	w.pass({ getVotes: work });
	assert.equal(w.questions()[0].wouldAnswer.answer, "take");
	rec.questions[0].options[0].description = "deploy the build to the live host";
	w.write(`req_${hex(15)}.json`, JSON.stringify(rec));
	w.pass({ getVotes: work });
	assert.equal(w.questions()[0].wouldAnswer.answer, "owner");
});

test("a new record with the call id of an old record gives a new open question", (t) => {
	const w = world(t);
	w.write(`req_${hex(16)}.json`, JSON.stringify(dialog(16)));
	w.pass();
	const next = { ...dialog(17), session: "sess-16", terminal: "t16", tool_call_id: "call_16" };
	w.write(`req_${hex(16)}.json`, JSON.stringify(dialog(16, { status: "closed" })));
	w.write(`req_${hex(17)}.json`, JSON.stringify(next));
	w.pass();
	const open = w.questions().filter((q: any) => q.state === "open");
	assert.deepEqual(open.map((q: any) => q.record), [next.id, next.id]);
});

test("a vote function can change neither the stored question nor the label, and a rejected promise gives owner", async (t) => {
	const w = world(t);
	w.write(`req_${hex(18)}.json`, JSON.stringify(localDialog(18)));
	w.pass({ getVotes: (q: any) => {
		try { q.recommended = "Stop"; } catch { /* a frozen copy */ }
		return work();
	} });
	const q = w.questions()[0];
	assert.deepEqual([q.recommended, q.wouldAnswer.answer, q.wouldAnswer.label], ["Run the tests (Recommended)", "take", "Run the tests (Recommended)"]);
	w.pass({ getVotes: async () => { throw new Error("offline"); } });
	await new Promise((r) => setImmediate(r));
	assert.equal(w.questions()[0].wouldAnswer.answer, "owner");
	// From a take, two no votes with a class that no reader of the store takes: the question stays, with owner.
	w.pass({ getVotes: work });
	assert.equal(w.questions()[0].wouldAnswer.answer, "take");
	const long = { yes: false, class: "x".repeat(70_000) };
	w.pass({ getVotes: () => [long, { ...long }] });
	assert.deepEqual(w.questions().map((x: any) => x.wouldAnswer?.answer), ["owner"]);
});

test("a question with a wrong type gives no take", (t) => {
	const w = world(t);
	const bad = localDialog(19);
	bad.questions[0].multi_select = "true" as any;
	w.write(`req_${hex(19)}.json`, JSON.stringify(bad));
	// Both spellings of the flag with two values: a bad record too.
	const both = localDialog(21);
	(both.questions[0] as any).multiSelect = true;
	w.write(`req_${hex(21)}.json`, JSON.stringify(both));
	// A known question whose record turns bad: its stored take does not stay, and the question stays open.
	const known = `req_${hex(20)}`;
	w.write(`${known}.json`, JSON.stringify(localDialog(20)));
	const stored = () => w.questions().map((q: any) => [q.record, q.state, q.wouldAnswer?.answer, q.wouldAnswer?.by]);
	w.pass({ getVotes: work });
	assert.deepEqual(stored(), [[known, "open", "take", "votes"]]);
	const later = localDialog(20);
	(later.questions[0].options[0] as any).description = ["Deploy the site"];
	w.write(`${known}.json`, JSON.stringify(later));
	w.pass({ getVotes: work });
	assert.deepEqual(stored(), [[known, "open", "owner", "doubt"]]);
	// The doubt lasts until a good read of the record: a pass whose read of the folder fails gives no take.
	w.env.COMMANDR_REQUESTS_ROOT = join(w.input, `${known}.json`);
	w.pass({ getVotes: work });
	assert.deepEqual(stored(), [[known, "open", "owner", "doubt"]]);
	w.env.COMMANDR_REQUESTS_ROOT = w.input;
	w.write(`${known}.json`, JSON.stringify(localDialog(20)));
	w.pass({ getVotes: work });
	assert.deepEqual(stored(), [[known, "open", "take", "votes"]]);
});

test("a question with doubt never shows a take or a hold in queue and status", (t) => {
	const w = world(t);
	const name = `req_${hex(23)}.json`;
	w.write(name, JSON.stringify(localDialog(23)));
	w.pass({ getVotes: work });
	const qdir = join(w.state, "questions"), file = join(qdir, readdirSync(qdir)[0]);
	const withTake = JSON.parse(readFileSync(file, "utf8"));
	const shown = () => {
		const q = w.questions()[0];
		const line = queue({ env: w.env }).split("\n").find((l) => l.includes(q.id)) ?? "";
		const by = status({ env: w.env }).openByAnswer;
		return [q.unread, q.wouldAnswer?.answer, by.take + by.hold, /would take|held/.test(line)];
	};
	assert.deepEqual(shown(), [false, "take", 1, true]);
	// The record turns bad. The read of a second machine comes after the read of this machine and before the classify
	// step: the store then is the store of a pass that stops before the classify step.
	const bad = localDialog(23);
	bad.questions[0].multi_select = "true" as any;
	w.write(name, JSON.stringify(bad));
	w.env.COMMANDR_MACHINES = "m2";
	let during: unknown[] = [];
	w.setRemote(() => {
		during = shown();
		return { status: 1, stdout: "", stderr: "down", error: null };
	});
	w.pass({ getVotes: work });
	assert.deepEqual(during, [true, "owner", 0, false]);
	// A file that holds `unread: true` beside a take or a hold (a file of an older core) shows neither.
	for (const answer of ["take", "hold"]) {
		writeFileSync(file, JSON.stringify({ ...withTake, unread: true, wouldAnswer: { ...withTake.wouldAnswer, answer } }));
		assert.deepEqual(shown(), [true, answer, 0, false], answer);
	}
});

test("no pass takes a lock over on age alone, or removes the takeover file of another pass", (t) => {
	const w = world(t);
	w.pass();
	const lock = join(w.state, "pass.lock"), guard = `${lock}.takeover`;
	const ended = String(spawnSync(process.execPath, ["-e", ""], { timeout: 30_000 }).pid);
	const live = String(process.pid);
	const files = () => [lock, guard].map((p) => { try { return readFileSync(p, "utf8"); } catch { return null; } });
	// The text of the lock and of the takeover file (null: no file), each from 1970, and whether the pass runs.
	const cases: [string, string | null, string | null, boolean][] = [
		["a lock with no pid", "", null, false],
		["a takeover file of a live pass", ended, live, false],
		["a takeover file of an ended pass", ended, ended, false],
		["a lock of an ended pass", ended, null, true],
	];
	for (const [name, lockText, guardText, runs] of cases) {
		for (const [p, text] of [[lock, lockText], [guard, guardText]] as const) {
			rmSync(p, { force: true });
			if (text === null) continue;
			writeFileSync(p, text);
			utimesSync(p, new Date(0), new Date(0));
		}
		if (runs) w.pass();
		else assert.throws(() => w.pass(), name);
		assert.deepEqual(files(), runs ? [null, null] : [lockText, guardText], name);
	}
});

test("a pass that stops between its two writes of a new question loses no journal line", (t) => {
	const w = world(t);
	w.pass();
	w.write(`req_${hex(26)}.json`, JSON.stringify(localDialog(26)));
	// From the read of the pane on, the journal is a folder, so the pass stops at the first line of the question.
	const file = join(w.state, "journal.jsonl");
	const runner = () => {
		renameSync(file, `${file}.away`);
		mkdirSync(file);
		return { status: 1, stdout: "", stderr: "", error: null };
	};
	assert.throws(() => pass({ env: w.env, runner, now: () => T0 + 60_000 } as any));
	rmSync(file, { recursive: true });
	renameSync(`${file}.away`, file);
	w.pass();
	const lines = readFileSync(file, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
	assert.deepEqual(w.questions().map((q: any) => lines.some((l: any) => l.event === "new" && l.id === q.id)), [true]);
});

test("a change of the doubt flag alone keeps the time of the stored answer", (t) => {
	const w = world(t);
	const name = `req_${hex(25)}.json`;
	const stored = () => w.questions().map((q: any) => [q.unread, q.wouldAnswer.answer, q.wouldAnswer.by, q.wouldAnswer.at]);
	const at = (s: number) => ({ now: () => T0 + s * 1000 });
	const iso = (s: number) => new Date(T0 + s * 1000).toISOString();
	w.write(name, JSON.stringify(localDialog(25)));
	w.pass(at(60));
	assert.deepEqual(stored(), [[false, "owner", "doubt", iso(60)]]);
	w.write(name, "{broken");
	w.pass(at(70));
	assert.deepEqual(stored(), [[true, "owner", "doubt", iso(60)]]);
	w.write(name, JSON.stringify(localDialog(25)));
	w.pass({ ...at(80), getVotes: work });
	assert.deepEqual(stored(), [[false, "take", "votes", iso(80)]]);
});

// A lock, its takeover file, and the pids of an ended and of a live process.
function locks(t: TestContext) {
	const w = world(t);
	w.pass();
	const lock = join(w.state, "pass.lock"), guard = `${lock}.takeover`;
	const set = (lockText: string | null, guardText: string | null) => {
		for (const [p, text] of [[lock, lockText], [guard, guardText]] as const) {
			rmSync(p, { force: true });
			if (text !== null) writeFileSync(p, text);
		}
	};
	const has = (p: string) => readdirSync(w.state).includes(p.slice(w.state.length + 1));
	return { w, lock, guard, set, has, ended: String(spawnSync(process.execPath, ["-e", ""], { timeout: 30_000 }).pid), live: String(process.pid) };
}

test("the takeover file of an ended pass stops no pass while the lock is free", (t) => {
	const { w, guard, set, has, ended, live } = locks(t);
	for (const text of [ended, live, ""]) {
		set(null, text);
		assert.doesNotThrow(() => w.pass(), JSON.stringify(text));
		// Only the file of an ended pass goes away.
		assert.equal(has(guard), text !== ended, JSON.stringify(text));
	}
});

test("a pass that holds the lock removes a dead takeover file, so a later crash stops no pass", (t) => {
	const { w, lock, guard, set, has, ended } = locks(t);
	set(null, ended);
	w.pass();
	writeFileSync(lock, ended);
	assert.doesNotThrow(() => w.pass());
	assert.deepEqual([has(lock), has(guard)], [false, false]);
});

test("queue and status show each lock that needs a person, with its path", (t) => {
	const { w, lock, guard, set, ended, live } = locks(t);
	// The lock, its takeover file, and the paths that a person must remove.
	const cases: [string | null, string | null, string[]][] = [
		["", null, [lock]], [null, "", [guard]], ["", "", [lock, guard]], [ended, ended, [guard]],
		[ended, null, []], [null, ended, []], [live, null, []], [live, ended, []], [ended, live, []], [null, null, []],
	];
	// True when the text names the whole path: no path character stands before or after it (a mark at the end of a
	// sentence is no path character), so the lock is not found in the name of its takeover file. A path can hold a space.
	const names = (x: string, p: string) => {
		for (let i = x.indexOf(p); i >= 0; i = x.indexOf(p, i + 1)) {
			if (/^(|[\s(])$/.test(x.slice(Math.max(0, i - 1), i)) && /^[.,:;)]?(\s|$)/.test(x.slice(i + p.length))) return true;
		}
		return false;
	};
	// The paths that the texts name, as a sorted list: each text names one path.
	const named = (texts: string[]) => texts.map((x) => {
		const found = [lock, guard, join(w.state, "dryrun.lock")].filter((p) => names(x, p));
		assert.equal(found.length, 1, x);
		return found[0];
	}).sort();
	for (const [lockText, guardText, paths] of cases) {
		set(lockText, guardText);
		const name = JSON.stringify([lockText, guardText]);
		assert.deepEqual(named(status({ env: w.env }).storeDamage), [...paths].sort(), name);
		const lines = queue({ env: w.env }).split("\n").filter((l: string) => l.startsWith("store damage: "));
		assert.deepEqual(named(lines), [...paths].sort(), name);
		// The check of a doctor and of the dry run (`layoutDamage`) names each lock that stops each pass.
		assert.deepEqual(named(new Store(w.state, { input: w.input } as any).layoutDamage()), [...(lockText === null ? [] : lockText === "" ? [lock] : paths)].sort(), name);
	}
	// The lock of a dry run is in the same list.
	set(null, null);
	writeFileSync(join(w.state, "dryrun.lock"), "");
	assert.deepEqual(named(status({ env: w.env }).storeDamage), [join(w.state, "dryrun.lock")]);
	rmSync(join(w.state, "dryrun.lock"));
	// A lock of a live process: the stop text names the lock and not the takeover file.
	set(live, ended);
	assert.throws(() => w.pass(), (err: Error) => names(err.message, lock) && !names(err.message, guard));
});

test("a question at the size bound of the store gets an answer", (t) => {
	const w = world(t);
	w.write(`req_${hex(24)}.json`, JSON.stringify(localDialog(24)));
	let labels: Record<string, string> | null = null;
	const runner = (argv: string[]) => (argv[1] === "get" && labels
		? { status: 0, stdout: JSON.stringify({ labels }), stderr: "", error: null }
		: { status: 1, stdout: "", stderr: "", error: null });
	const at = () => T0 + 60_000;
	// The first pass stores the question with no space and no answer.
	pass({ env: { ...w.env, COMMANDR_DRY_SPACES: "off" }, runner, now: at } as any);
	const qdir = join(w.state, "questions"), file = join(qdir, readdirSync(qdir)[0]);
	// Pane labels that fill the file to exactly 262,144 bytes with no answer: each null becomes a text of 3-byte characters.
	const fill = 262_144 - statSync(file).size + 4 - 180_000;
	labels = { where: "\u754c".repeat(60_000), "herdr.space": "\u754c".repeat(Math.floor(fill / 3)) + "X".repeat(fill % 3) };
	pass({ env: w.env, runner, now: at } as any);
	assert.deepEqual(w.questions().map((q: any) => q.wouldAnswer?.answer), ["owner"]);
	assert.equal(status({ env: w.env }).openByAnswer.none, 0);
});

test("a second corruption of a question file keeps the first saved copy", (t) => {
	const w = world(t);
	w.write(`req_${hex(21)}.json`, JSON.stringify(dialog(21)));
	w.pass();
	const qdir = join(w.state, "questions");
	const file = join(qdir, readdirSync(qdir)[0]);
	for (const text of ["{first", "{second"]) {
		writeFileSync(file, text);
		w.pass();
	}
	assert.ok(readdirSync(qdir).some((n) => readFileSync(join(qdir, n), "utf8") === "{first"));
});

test("a damaged state folder stops no command", (t) => {
	// The second value: the damage is of the layout, so the pass refuses. A mode 000 file is damage only when a read of it
	// fails (root reads it), so that row tries a real read.
	const unreadable = (path: string) => {
		try {
			readFileSync(path);
			return false;
		} catch {
			return true;
		}
	};
	type World = ReturnType<typeof world>;
	const cases: [string, boolean | ((w: World) => boolean), (w: World) => void][] = [
		["journal is a folder", true, (w) => { unlinkSync(join(w.state, "journal.jsonl")); mkdirSync(join(w.state, "journal.jsonl")); }],
		["journal cannot be read", (w) => unreadable(join(w.state, "journal.jsonl")), (w) => chmodSync(join(w.state, "journal.jsonl"), 0o000)],
		["questions is a file", true, (w) => { rmSync(join(w.state, "questions"), { recursive: true }); writeFileSync(join(w.state, "questions"), "x"); }],
		["stored fields of wrong types", false, (w) => {
			const qdir = join(w.state, "questions");
			for (const n of readdirSync(qdir)) {
				const q = JSON.parse(readFileSync(join(qdir, n), "utf8"));
				writeFileSync(join(qdir, n), JSON.stringify({ ...q, id: [q.id], header: { toString: 1 }, wouldAnswer: { answer: { toString: 1 } } }));
			}
		}],
	];
	for (const [name, layout, harm] of cases) {
		const w = world(t);
		w.write(`req_${hex(22)}.json`, JSON.stringify(dialog(22)));
		w.pass();
		harm(w);
		let r: any;
		assert.doesNotThrow(() => { r = w.pass(); }, name);
		assert.equal(r.storeDamage.length > 0, typeof layout === "function" ? layout(w) : layout, name);
		assert.doesNotThrow(() => queue({ env: w.env }), name);
		assert.doesNotThrow(() => JSON.stringify(status({ env: w.env })), name);
	}
});

test("a broken staged write stops no pass and stays as a .bad copy", (t) => {
	const w = world(t);
	w.pass();
	writeFileSync(join(w.state, "staged.json"), "{\"v\":2,\"writes\":[{\"q\":{}}]}\n");
	w.write(`req_${hex(27)}.json`, JSON.stringify(localDialog(27)));
	w.pass();
	assert.deepEqual([readdirSync(w.state).filter((n) => n.startsWith("staged.json")), w.questions().length, status({ env: w.env }).badStoreFiles],
		[["staged.json.bad"], 1, 1]);
});
