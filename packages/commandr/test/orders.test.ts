import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, dirname, join } from "node:path";
import { test, type TestContext } from "node:test";

const entry = join(import.meta.dirname, "../commandr.mjs");
// Runs the command in a new terminal; the piped input is what a person types there. On macOS the read of an ended terminal
// gives no bytes, where Linux gives an error. After such a read, `pty.spawn` of Python 3.9 (/usr/bin/python3 of macOS)
// waits without end. The error makes each version return.
const TERMINAL = `import os, pty, sys
def read(fd):
    data = os.read(fd, 1024)
    if not data:
        raise OSError("the terminal has ended")
    return data
sys.exit(os.waitstatus_to_exitcode(pty.spawn(sys.argv[1:], read)))`;

function scratch(t: TestContext) {
	const home = mkdtempSync(join(tmpdir(), "commandr-orders-"));
	t.after(() => rmSync(home, { recursive: true, force: true }));
	mkdirSync(join(home, "bin"));
	core(home, []); // each test needs a stand-in: the real core would tell the live coordinators of this machine
	ssh(home); // the real ssh would reach a machine of the owner
	const file = ordersOf(home);
	const env = { HOME: home, TERM: "xterm", PATH: [join(home, "bin"), dirname(process.execPath), "/usr/local/bin", "/usr/bin", "/bin"].join(delimiter) };
	const plain = (...args: string[]) => spawnSync(process.execPath, [entry, "order", ...args], { env, encoding: "utf8", input: "yes\n" });
	const typed = (answer: string, ...args: string[]) => spawnSync("python3", ["-c", TERMINAL, process.execPath, entry, "order", ...args],
		{ env, encoding: "utf8", input: `${answer}\n`, timeout: 30000 });
	const rows = () => rowsOf(home);
	return { home, file, plain, typed, rows };
}

const ordersOf = (home: string) => join(home, ".config/herdr-skill/orders.jsonl");
const rowsOf = (home: string) => readFileSync(ordersOf(home), "utf8").trim().split("\n").map(line => JSON.parse(line));

/** The ID of the order with this text. */
const idOf = (home: string, text: string): string => rowsOf(home).find(row => row.text === text).id;
/** The output of a `list` that succeeded. */
function listed(home: string, ...flags: string[]) {
	const { status, stdout, stderr } = spawnSync(process.execPath, [entry, "order", "list", ...flags], { env: { HOME: home }, encoding: "utf8" });
	assert.equal(status, 0, stderr);
	return stdout;
}
/** The IDs of the orders that `list` shows as open. */
const openIn = (home: string) => listed(home).match(/^\d{8}-[0-9a-f]{6}\b/gm) ?? [];
/** The state of each order that `list --history` shows, by its ID. */
const historyIn = (home: string) => Object.fromEntries(
	[...listed(home, "--history").matchAll(/^(\d{8}-[0-9a-f]{6})  .*?  (open|ended|replaced by \S+)(?=  |$)/gm)].map(([, id, state]) => [id, state]));
const machinesFile = (home: string, ...machines: string[]) => {
	mkdirSync(dirname(ordersOf(home)), { recursive: true });
	writeFileSync(join(home, ".config/herdr-skill/machines.json"), JSON.stringify({ machines }));
};

/** A stand-in for ssh: it runs the command in the home folder of the host below `hosts`, and writes its arguments to `ssh-args`. */
function ssh(home: string) {
	writeFileSync(join(home, "bin/ssh"), `#!${process.execPath}
const args = process.argv.slice(2);
require("node:fs").appendFileSync(${JSON.stringify(join(home, "ssh-args"))}, JSON.stringify(args) + "\\n");
const [host, command] = args.slice(args.indexOf("--") + 1);
const HOME = ${JSON.stringify(join(home, "hosts"))} + "/" + host;
if (!require("node:fs").existsSync(HOME)) process.exit(255);
console.log("a login text");
process.exit(require("node:child_process").spawnSync("/bin/sh", ["-c", command], { env: { HOME, PATH: "/usr/bin:/bin" }, stdio: "inherit" }).status);
`, { mode: 0o700 });
}

/** A home folder of another machine with a stand-in for herdr-core, and with commandr unless `program` is another file. */
function host(home: string, name: string, program = entry) {
	const remote = join(home, "hosts", name);
	mkdirSync(join(remote, "bin"), { recursive: true });
	mkdirSync(join(remote, ".local"));
	symlinkSync(join(remote, "bin"), join(remote, ".local/bin"));
	symlinkSync(process.execPath, join(remote, "bin/node"));
	symlinkSync(program, join(remote, "bin/commandr"));
	return { remote, sent: core(remote, [{ address: "r1", where: "alpha / 1", state: "idle", input: "" }]) };
}

/** A stand-in for herdr-core: it knows `panes`, and `later` from the moment at which the order is written, and writes the address of each send to `sent`, its message to `sent-text`. */
function core(home: string, panes: { address: string; where: string; state: string; input: string; panel?: string[]; started?: boolean | string; created?: number; space?: string; cwd?: string }[], later = panes) {
	const sent = join(home, "sent");
	writeFileSync(sent, "");
	writeFileSync(join(home, "bin/herdr-core"), `#!${process.execPath}
const panes = require("node:fs").existsSync(${JSON.stringify(ordersOf(home))}) ? ${JSON.stringify(later)} : ${JSON.stringify(panes)};
const [command, ...args] = process.argv.slice(2);
const pane = panes.find(row => args.includes(row.address));
const rule = "─".repeat(40);
const reply = {
	ls: () => ({ terminals: (args.some(word => /^skill\\.role=(?!coordinator$)/.test(word)) ? [] : panes).map(row => ({ address: row.address, where: row.where, state: "live", agent: "claude-code", cwd: row.cwd })) }),
	get: () => ({ state: "live", created_ms: pane.created ?? 1, labels: { "skill.role": "coordinator", ...pane.space && { "herdr.space": pane.space } }, status: { app: "claude-code", state: pane.state } }),
	read: () => ({ complete: true, text: ["history", ...(pane.panel ?? []), rule, "❯ " + pane.input, rule, "footer"].join("\\n") }),
	send: () => { require("node:fs").appendFileSync(${JSON.stringify(sent)}, pane.address + "\\n"); require("node:fs").appendFileSync(${JSON.stringify(`${sent}-text`)}, args.at(-1) + "\\n"); return { started: pane.started ?? true }; },
}[command]();
console.log(JSON.stringify(reply));
`, { mode: 0o700 });
	return () => readFileSync(sent, "utf8").trim().split("\n");
}

test("an order needs a terminal, a named scope and the answer yes", (t) => {
	const { file, plain, typed, rows } = scratch(t);
	assert.equal(plain("add", "--all", "use plain words").status, 2);
	assert.equal(typed("no", "add", "--all", "use plain words").status, 1);
	assert.equal(typed("yes", "add", "use plain words").status, 2);
	assert.equal(existsSync(file), false);
	const given = typed("yes", "add", "--project", "alpha", "use plain words");
	assert.equal(given.status, 0, given.stdout + given.stderr);
	assert.deepEqual(rows().map(row => [row.text, row.scope, row.state]), [["use plain words", ["alpha"], "open"]]);
	const { id } = rows()[0];
	assert.equal(plain("end", id).status, 2);
	assert.equal(plain("replace", id, "other words").status, 2);
	assert.equal(rows().length, 1);
});

test("a replaced or ended order is not open, stays as history, and a broken line hides no order", (t) => {
	const { home, file, plain, typed, rows } = scratch(t);
	typed("yes", "add", "--all", "first order");
	typed("yes", "replace", idOf(home, "first order"), "second order");
	const second = idOf(home, "second order");
	assert.deepEqual(rows().find(row => row.id === second).scope, "all");
	typed("yes", "add", "--all", "third order");
	assert.equal(typed("yes", "end", second).status, 0);
	assert.equal(typed("yes", "end", second).status, 2);
	// A torn write: no end of the line.
	const torn = readFileSync(file, "utf8").split("\n").length;
	appendFileSync(file, '{"id":"torn","text":"half an or');
	assert.equal(typed("yes", "add", "--project", "beta", "fourth order").status, 0);
	const open = plain("list");
	assert.equal(open.status, 0);
	for (const [text, shown] of [["first", false], ["second", false], ["third", true], ["fourth", true]] as const) {
		assert.equal(open.stdout.includes(`${text} order`), shown, text);
	}
	assert.ok(open.stdout.split("\n").some(row => row.includes(file) && new RegExp(`\\b${torn}\\b`).test(row.replace(file, ""))), open.stdout);
	const history = listed(home, "--history");
	for (const text of ["first", "second", "third", "fourth"]) assert.ok(history.includes(`${text} order`), text);
});

test("only a coordinator of the scope with an empty input and no question gets the message", (t) => {
	const { home, typed } = scratch(t);
	const sent = core(home, [
		{ address: "t1", where: "alpha / 1", state: "working", input: "" },
		{ address: "t2", where: "alpha / 2", state: "blocked", input: "" },
		{ address: "t3", where: "alpha / 3", state: "idle", input: "half a sentence" },
		{ address: "t4", where: "beta / 1", state: "idle", input: "" },
		{ address: "other/t5", where: "alpha / 1", state: "idle", input: "" },
		{ address: "t6", where: "alpha / 4", state: "done", input: "", panel: [
			"─".repeat(40), "  A question of the program?", "", "  ❯ 1. Yes", "    2. Not now", "", "  enter to confirm · esc to cancel"] },
	]);
	const given = typed("yes", "add", "--project", "alpha", "use plain words");
	assert.equal(given.status, 0, given.stdout + given.stderr);
	assert.deepEqual(sent(), ["t1"]);
	for (const address of ["t2", "t3", "other/t5", "t6"]) assert.match(given.stdout, new RegExp(`Not told: alpha \\(${address}\\)`));
});

test("a project is also the folder name of the main checkout, from a folder in it and from a linked worktree", (t) => {
	const { home, typed } = scratch(t);
	const main = join(home, "alpha"), linked = join(home, "topic"), other = join(home, "beta");
	for (const dir of [join(main, ".git/worktrees/topic"), join(main, "docs"), linked, join(other, ".git")]) mkdirSync(dir, { recursive: true });
	writeFileSync(join(linked, ".git"), `gitdir: ${join(main, ".git/worktrees/topic")}\n`);
	const sent = core(home, [join(main, "docs"), linked, other, home].map((cwd, i) => ({ address: `t${i + 1}`, where: "space / 1", state: "idle", input: "", cwd })));
	const given = typed("yes", "add", "--project", "alpha", "use plain words");
	assert.equal(given.status, 0, given.stdout + given.stderr);
	assert.deepEqual(sent().sort(), ["t1", "t2"]);
});

test("after the yes, only the coordinators that are still the same terminals in the same space get the message", (t) => {
	const { home, typed } = scratch(t);
	const pane = (address: string, change = {}) => ({ address, where: "alpha / 1", state: "idle", input: "", created: 1, space: "s1", ...change });
	const sent = core(home, ["t1", "t2", "t3", "t4"].map(address => pane(address)),
		[pane("t1"), pane("t2", { created: 2 }), pane("t3", { space: "s2" }), pane("t5")]);
	const given = typed("yes", "add", "--project", "alpha", "use plain words");
	assert.equal(given.status, 0, given.stdout + given.stderr);
	assert.deepEqual(sent(), ["t1"]);
	for (const address of ["t2", "t3", "t4", "t5"]) assert.match(given.stdout, new RegExp(`Not told: alpha \\(${address}\\)`));
});

test("a message that starts no turn is not reported as told and goes out one time", (t) => {
	const { home, typed } = scratch(t);
	for (const started of [false, "unreadable"]) {
		const sent = core(home, [{ address: "t1", where: "alpha / 1", state: "done", input: "", started }]);
		const given = typed("yes", "add", "--all", `use plain words, ${started}`);
		assert.deepEqual(sent(), ["t1"]);
		assert.match(given.stdout, /Unknown: alpha \(t1\)/);
	}
});

test("an order reaches each named machine one time, and a missed machine can catch up", (t) => {
	const { home, typed, rows } = scratch(t);
	machinesFile(home, "local", "up", "late");
	const { remote: up, sent } = host(home, "up");
	const text = "say \"it's\" $(touch no) `now`";
	assert.equal(typed("yes", "add", "--all", "--machine", "other", text).status, 2);
	assert.equal(typed("no", "add", "--all", "--machine", "all", text).status, 1);
	assert.equal(existsSync(join(home, "ssh-args")), false);

	const given = typed("yes", "add", "--all", "--machine", "all", text);
	assert.equal(given.status, 1, given.stdout + given.stderr);
	const first = { id: idOf(home, text) };
	assert.deepEqual(rowsOf(up).map(row => [row.id, row.text, row.state]), [[first.id, text, "open"]]);
	assert.deepEqual(sent(), ["r1"]);
	assert.ok(given.stdout.split("\n").some(row => row.includes(first.id) && /\blate\b/.test(row)), given.stdout);
	assert.equal(readFileSync(join(home, "ssh-args"), "utf8").includes("touch"), false, "the text is no part of a command");

	assert.equal(typed("yes", "send", first.id, "--machine", "up").status, 0);
	assert.equal(rowsOf(up).length, 1);
	const { remote: late } = host(home, "late");
	assert.equal(typed("yes", "send", first.id, "--machine", "late").status, 0);
	rmSync(join(late, ".local/bin"));

	// `late` misses this replacement and then gets only the end of the second order.
	assert.equal(typed("yes", "replace", first.id, "second order").status, 1);
	const second = idOf(home, "second order");
	assert.deepEqual(openIn(up), [second]);
	symlinkSync(join(late, "bin"), join(late, ".local/bin"));
	assert.equal(typed("yes", "end", second).status, 0);
	for (const remote of [up, late]) {
		assert.deepEqual(openIn(remote), []);
		assert.deepEqual(historyIn(remote), { [first.id]: `replaced by ${second}`, [second]: "ended" });
	}

	// The owner removes `up` from the list: it gets no later row.
	typed("yes", "add", "--all", "--machine", "all", "third order");
	const third = idOf(home, "third order");
	machinesFile(home, "local", "late");
	const ended = typed("yes", "end", third);
	assert.equal(ended.status, 0, ended.stdout);
	assert.match(ended.stdout, /\bup\b/);
	assert.deepEqual([openIn(up), openIn(late)], [[third], []]);
	assert.equal(historyIn(late)[third], "ended");
	assert.equal(typed("yes", "send", third, "--machine", "up").status, 2);
});

test("a machine with an older commandr is no success", (t) => {
	const { home, typed } = scratch(t);
	machinesFile(home, "old");
	const old = join(home, "old-commandr");
	writeFileSync(old, "#!/bin/sh\necho 'Usage: commandr order <command>'\n", { mode: 0o700 });
	host(home, "old", old);
	assert.equal(typed("yes", "add", "--all", "--machine", "old", "use plain words").status, 1);
});

const ROW = { id: "20260102-abcdef", at: "2026-01-02T03:04:05.678Z", text: "use plain words", scope: "all", state: "open", from: "desk" };
const line = (changes = {}) => `${JSON.stringify({ ...ROW, ...changes })}\n`;
const NEXT = { id: "20260103-abcdef", at: "2026-01-03T03:04:05.678Z", text: "use short words", replaces: [ROW.id] };

/** The receiving side in the home folder of `scratch`. */
function receiver(t: TestContext) {
	const made = scratch(t);
	const run = (input: string) => spawnSync(process.execPath, [entry, "order", "receive-row"],
		{ env: { HOME: made.home, PATH: join(made.home, "bin") }, encoding: "utf8", input });
	const open = () => openIn(made.home);
	return { ...made, run, receive: (input: string) => run(input).status, open };
}

test("the receiving side takes one complete row and never opens an ended order again", (t) => {
	const { home, file, receive, open } = receiver(t);
	for (const input of ["", line().trimEnd(), line() + line({ id: "20260102-abcde0" }), line({ extra: 1 }), line({ state: "replaced" }), line({ text: "a\u202eb" })]) {
		assert.notEqual(receive(input), 0, input);
	}
	assert.equal(existsSync(file), false);
	assert.equal(receive(line()), 0);
	for (const other of [{ text: "other words" }, { scope: ["alpha"] }, { replaces: [NEXT.id] }]) assert.notEqual(receive(line(other)), 0);
	assert.equal(receive(line({ state: "ended", closed_at: ROW.at })), 0);
	assert.notEqual(receive(line()), 0);
	assert.equal(rowsOf(home).length, 2);
	assert.deepEqual(open(), []);
	assert.deepEqual(historyIn(home), { [ROW.id]: "ended" });
});

test("the message of a replacement names only an order that it closed, and reaches the scope of an ended one", (t) => {
	for (const [ended, named] of [[false, [NEXT.id, ROW.id]], [true, [NEXT.id]]] as const) {
		const { home, receive } = receiver(t);
		assert.equal(receive(line({ scope: ["alpha"] })), 0);
		if (ended) assert.equal(receive(line({ scope: ["alpha"], state: "ended", closed_at: ROW.at })), 0);
		const sent = core(home, [{ address: "t1", where: "alpha / 1", state: "idle", input: "" }]);
		assert.equal(receive(line({ ...NEXT, scope: ["beta"] })), 0);
		assert.deepEqual(sent(), ["t1"]);
		assert.deepEqual(readFileSync(join(home, "sent-text"), "utf8").match(/\d{8}-[0-9a-f]{6}/g), named);
	}
});

test("a row of another machine closes no order that was given here or that came from a third machine", (t) => {
	const { home, typed, run, receive, open } = receiver(t);
	typed("yes", "add", "--all", "freeze: no release");
	const own = rowsOf(home).find(order => order.text === "freeze: no release");
	assert.equal(receive(line({ from: "third" })), 0);
	for (const order of [own, { ...ROW, from: "third" }]) {
		assert.notEqual(receive(line({ ...order, from: "desk", state: "ended", closed_at: NEXT.at })), 0);
	}
	core(home, [{ address: "t1", where: "alpha / 1", state: "idle", input: "" }]);
	const got = run(line({ ...NEXT, replaces: [own.id, ROW.id] }));
	assert.equal(got.status, 0);
	for (const id of [own.id, ROW.id]) assert.ok(got.stdout.includes(id), got.stdout);
	assert.deepEqual(readFileSync(join(home, "sent-text"), "utf8").match(/\d{8}-[0-9a-f]{6}/g), [NEXT.id]);
	assert.deepEqual(open().sort(), [own.id, ROW.id, NEXT.id].sort());
});

test("a replaced order stays closed when its row comes late or its closing line is lost", (t) => {
	const { file, receive, open } = receiver(t);
	assert.equal(receive(line(NEXT)), 0);
	receive(line());
	assert.deepEqual(open(), [NEXT.id]);
	writeFileSync(file, line() + line(NEXT) + '{"id":"');
	assert.deepEqual(open(), [NEXT.id]);
});

test("rows that arrive at the same time are written one time, and none is lost", async (t) => {
	const { home, open } = receiver(t);
	const env = { HOME: home, PATH: join(home, "bin") };
	const ids = Array.from({ length: 4 }, (_, i) => `20260104-abcde${i}`);
	const codes = await Promise.all([...ids, ...ids].map(id => new Promise(done => {
		const child = spawn(process.execPath, [entry, "order", "receive-row"], { env, stdio: ["pipe", "ignore", "ignore"] });
		child.on("close", done);
		child.stdin.end(line({ id }));
	})));
	assert.deepEqual(codes, codes.map(() => 0));
	assert.deepEqual(rowsOf(home).map(row => row.id).sort(), ids);
	assert.deepEqual(open().sort(), ids);
});
