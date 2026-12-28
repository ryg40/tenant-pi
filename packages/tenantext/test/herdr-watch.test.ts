import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, renameSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import herdrWatch, {
	CUSTOM_TYPE, EXIT_MEANING, LEDGER_TYPE, LABEL_LIMIT, NO_NEW_REPLY_STATUS, NO_TRANSCRIPT_LINE, NO_TRANSCRIPT_STATUS, PANE_LIMIT, REPLY_LIMIT, SPAWN_KILL_GRACE_MS, UNREADABLE_LINE, UNREADABLE_STATUS,
	findAskScript, findSkillScript, firstReplyLine, formatElapsed, lastJsonLine, noNewReply, oneLine, statusOf,
} from "../extensions/herdr-watch/index.ts";

const contract = JSON.parse(readFileSync(join(import.meta.dirname, "../skills/herdr/contract.json"), "utf8"));

// The command line of the grandchild of the fake ask.py holds this text, so a cleanup kills only that process.
const GRANDCHILD_MARK = "herdr-watch-test-grandchild";

// A fake ask.py. The prompt file is a JSON spec of the run; the script records its arguments beside it.
// "grandchild": start a child in the same process group, like the herdr client of ask.py, and write its pid to that file.
// "gate": wait until that file exists, at most 30 seconds.
const FAKE_ASK = `import json, os, subprocess, sys, time
args = sys.argv[1:]
# A wait-only run has no prompt file: its spec is wait-spec.json beside this script.
prompt = args[args.index("--file") + 1] if "--file" in args else os.path.join(os.path.dirname(os.path.abspath(__file__)), "wait-spec.json")
with open(prompt + ".argv.json", "w") as f:
    json.dump(args, f)
spec = json.load(open(prompt, encoding="utf-8"))
if "grandchild" in spec:
    sub = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)  # ${GRANDCHILD_MARK}"])
    with open(spec["grandchild"] + ".tmp", "w") as f:
        f.write(str(sub.pid))
    os.rename(spec["grandchild"] + ".tmp", spec["grandchild"])
if "gate" in spec:
    end = time.time() + 30
    while not os.path.exists(spec["gate"]) and time.time() < end:
        time.sleep(0.02)
time.sleep(spec.get("sleep", 0.05))
sys.stdout.buffer.write(("x" * spec["size"] if "size" in spec else spec.get("reply", "")).encode("utf-8"))
sys.stderr.buffer.write(spec.get("stderr", "").encode("utf-8"))
sys.exit(spec.get("exit", 0))
`;

// A fake spawn.py. It records each call beside itself and reads its behaviour from spawn-spec.json there.
const FAKE_SPAWN = `import json, os, signal, sys, time
here = os.path.dirname(os.path.abspath(__file__))
spec_file = os.path.join(here, "spawn-spec.json")
spec = json.load(open(spec_file)) if os.path.exists(spec_file) else {}
if spec.get("ignore_term"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
args = sys.argv[1:]
with open(os.path.join(here, "spawn-calls.jsonl"), "a") as f:
    f.write(json.dumps({"argv": args, "cwd": os.getcwd()}) + "\\n")
own = args[:args.index("--")] if "--" in args else args
def opt(name):
    return own[own.index(name) + 1] if name in own else None
time.sleep(spec.get("sleep", 0))
thinking = opt("--thinking")
if thinking is not None and thinking not in ("off", "minimal", "low", "medium", "high", "xhigh", "max"):
    print("error: --thinking must be one of: off, minimal, low, medium, high, xhigh, max", file=sys.stderr)
    sys.exit(2)
model, role = opt("--model"), opt("--role")
if not model:
    print("error: no model for the role " + role + " and the harness " + opt("--harness") + ". Name one with --model <name>, or add it to models.json. No pane was started.", file=sys.stderr)
    sys.exit(2)
print("model: " + model + " (from request)", file=sys.stderr)
facts = {"name": "proj-" + role + "-1", "pane_id": "w7:p3", "model": model, "model_source": "request",
         "thinking": thinking, "placement": "new tab '" + role + "'"}
if spec.get("agy_skip"):
    facts["agy_skip"] = True
if spec.get("exit") == 1:
    print("error: agent start failed and the new pane was closed: no agent", file=sys.stderr)
    sys.exit(1)
if spec.get("exit") == 5:
    print("error: the role models in force give the worker another model. No pane was started.", file=sys.stderr)
    sys.exit(5)
if spec.get("exit") == 4:
    print(json.dumps(dict(facts, status="blocked")))
    print("The agent stopped at a startup question (for example folder trust).", file=sys.stderr)
    sys.exit(4)
print("a line that is not JSON")
print(json.dumps(dict(facts, status="idle")))
`;

interface Sent { message: { customType: string; content: string; display: boolean; details: any }; options: unknown }

/** True while the process runs. A zombie that waits for its parent counts as ended (Linux; elsewhere it counts as running). */
function alive(pid: number): boolean {
	try { process.kill(pid, 0); } catch { return false; }
	try {
		const stat = readFileSync(`/proc/${pid}/stat`, "utf8");
		return stat[stat.lastIndexOf(")") + 2] !== "Z";
	} catch { return true; }
}

/** The pid of the grandchild of the fake ask.py, from its pid file. The cleanup kills it when it still runs. */
async function grandchildOf(t: test.TestContext, file: string): Promise<number> {
	await until(() => existsSync(file), "the grandchild starts");
	const pid = Number(readFileSync(file, "utf8"));
	assert.ok(Number.isInteger(pid) && pid > 1, `grandchild pid ${pid}`);
	t.after(() => {
		try {
			if (alive(pid) && readFileSync(`/proc/${pid}/cmdline`, "utf8").includes(GRANDCHILD_MARK)) process.kill(pid, "SIGKILL");
		} catch { /* ended */ }
	});
	return pid;
}

async function until(check: () => boolean | Promise<boolean>, what: string, ms = 60_000) {
	const end = Date.now() + ms;
	while (!await check()) {
		if (Date.now() > end) assert.fail(`timed out: ${what}`);
		await new Promise(done => setTimeout(done, 20));
	}
}

function fixture(t: test.TestContext) {
	const root = realpathSync(mkdtempSync(join(tmpdir(), "herdr-watch-test-")));
	const skill = join(root, "skill"), tmp = join(root, "tmp");
	mkdirSync(join(skill, "scripts"), { recursive: true });
	mkdirSync(tmp);
	writeFileSync(join(skill, "scripts/ask.py"), FAKE_ASK);
	writeFileSync(join(skill, "scripts/spawn.py"), FAKE_SPAWN);
	const saved = { TMPDIR: process.env.TMPDIR };
	process.env.TMPDIR = tmp;
	const tools = new Map<string, any>(), commands = new Map<string, any>(), renderers = new Map<string, any>();
	const handlers = new Map<string, Array<(event: unknown, ctx: unknown) => unknown>>();
	const messages: Sent[] = [], notices: string[] = [];
	const pi = {
		on(event: string, handler: (event: unknown, ctx: unknown) => unknown) {
			handlers.set(event, [...handlers.get(event) ?? [], handler]);
			return () => {};
		},
		registerTool(tool: { name: string }) { tools.set(tool.name, tool); },
		registerCommand(name: string, command: unknown) { commands.set(name, command); },
		registerMessageRenderer(type: string, renderer: unknown) { renderers.set(type, renderer); },
		sendMessage(message: Sent["message"], options: unknown) { messages.push({ message, options }); },
	} as unknown as ExtensionAPI;
	const ctx = { cwd: root, hasUI: true, ui: { notify: (text: string) => { notices.push(text); } } };
	const exitListeners = process.listenerCount("exit");
	// The fake scripts are the kit copy: without marker files it is a core kit, which uses its own copy alone.
	const kit = { kitScripts: join(skill, "scripts") };
	herdrWatch(pi, kit);
	const emit = async (event: string) => { for (const handler of handlers.get(event) ?? []) await handler({ type: event, reason: "quit" }, ctx); };
	/** A new instance of the extension on the same session, as after a restart of Pi. */
	const restart = async () => {
		await emit("session_shutdown");
		handlers.clear();
		tools.clear();
		herdrWatch(pi, kit);
		await emit("session_start");
	};
	t.after(async () => {
		await emit("session_shutdown");
		for (const [key, value] of Object.entries(saved)) {
			if (value === undefined) delete process.env[key];
			else process.env[key] = value;
		}
		rmSync(root, { recursive: true, force: true });
	});
	const run = (name: string, params: object, signal?: AbortSignal) => tools.get(name).execute("call-1", params, signal, undefined, ctx);
	const start = (pane: string, spec: object, extra: object = {}) => run("herdr_watch_start", { pane, prompt: JSON.stringify(spec), ...extra });
	const status = async (id?: string) => (await run("herdr_watch_status", id === undefined ? {} : { id })).content[0].text as string;
	const calls = join(skill, "scripts/spawn-calls.jsonl");
	const spawnCalls = () => existsSync(calls) ? readFileSync(calls, "utf8").split("\n").filter(Boolean).map(line => JSON.parse(line)) : [];
	const spawnSpec = (spec: object) => writeFileSync(join(skill, "scripts/spawn-spec.json"), JSON.stringify(spec));
	return { root, skill, tmp, pi, tools, commands, renderers, handlers, messages, notices, ctx, exitListeners, emit, restart, run, start, status, spawnCalls, spawnSpec };
}

// A fake watch.py of the task ledger. It logs each call beside itself and keeps its tasks in ledger.json there, in the
// shape that the extension reads (tasks.<key>: state, send, sent_turn, watcher.pid, files.stdout, outcome.id).
// --register fails for a pane whose name starts with "fail-"; a wait-only registration on a pane with a task re-arms
// that task and names the files of the row, as the watcher of the last attempt left them. --task runs one attempt
// from its JSON spec (gate, reply, exit; wait-spec.json for a wait-only attempt) with an output file of its own,
// writes the send receipt for a sent prompt (not with "refused" in the spec), the reply and the outcome file, and
// exits with the code of the spec (a wait-only attempt exits 2 before its claim while fail-wait exists). --handoff observes or takes over the inherited attempt. --collect --peek
// lists the tasks (or a pane with no task record on first use); --collect gives the ready replies; --ack
// collects them; --stop records the stop, then ends the watcher of the task, as the real one does.
const FAKE_WATCH = `import json, os, signal, sys, time
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
with open(os.path.join(here, "watch-calls.jsonl"), "a") as f:
    f.write(json.dumps(args) + "\\n")
def opt(name):
    return args[args.index(name) + 1] if name in args else None
ledger = os.path.join(here, "ledger.json")
def load():
    return json.load(open(ledger)) if os.path.exists(ledger) else {"tasks": {}}
def update(change):
    data = load()
    change(data["tasks"])
    json.dump(data, open(ledger + ".tmp", "w"))
    os.replace(ledger + ".tmp", ledger)
tasks = load()["tasks"]
role = None if os.path.exists(os.path.join(here, "no-role")) else "coordinator"
page = {"role": role, "space": "sp0test", "ledger": ledger}
if not os.path.exists(os.path.join(here, "legacy")):
    page["follow_protocol"] = 1
if "--register" in args:
    pane = opt("--pane")
    if pane.startswith("fail-"):
        print("error: the ledger stayed locked", file=sys.stderr)
        sys.exit(2)
    old = [k for k, t in tasks.items() if t.get("pane") == pane]
    if old and tasks[old[-1]].get("inherited"):
        print(json.dumps({"key": old[-1], "watched": True, "state": tasks[old[-1]]["state"], "space": "sp0test"}))
        sys.exit(${contract.watch.exit.watched.code})
    if "--wait-only" in args and old:
        row = tasks[old[-1]]
        print(json.dumps({"key": old[-1], "rearm": True, "space": "sp0test", "result": row["result"], "files": row["files"], "ledger": ledger}))
        sys.exit(0)
    key = "%016x" % (len(tasks) + 1)
    folder = os.path.join(here, "tasks", key)
    os.makedirs(folder)
    files = {name: os.path.join(folder, name + ".txt") for name in ("stdout", "stderr")}
    files.update(outcome=os.path.join(folder, "outcome.json"), prompt=opt("--prompt-file"))
    update(lambda t: t.update({key: {"pane": pane, "result": opt("--result"), "files": files, "state": "sent", "attempt": 0}}))
    print(json.dumps({"key": key, "space": "sp0test", "result": opt("--result"), "files": files, "ledger": ledger}))
elif opt("--task"):
    key, wait = opt("--task"), "--wait-only" in args
    if wait and os.path.exists(os.path.join(here, "fail-wait")):
        sys.exit(2)
    if not wait:
        open(os.path.join(here, "sent"), "w").close()
    if "--handoff" in args:
        gate = tasks[key].get("takeOver")
        if gate:
            update(lambda t: t[key].update(watcher={"pid": os.getpid()}))
        # A second child violates the claim.
        try:
            with open(os.path.join(here, "follow-" + key), "x") as f:
                f.write(str(os.getpid()))
        except FileExistsError:
            open(os.path.join(here, "duplicate"), "w").close()
            sys.exit(2)
        end = time.time() + 30
        while load()["tasks"][key]["state"] == "sent" and time.time() < end:
            if gate and os.path.exists(gate):
                update(lambda t: t[key].update(state="ready", outcome={"id": "new"}, watcher=None))
                open(os.path.join(here, "published"), "w").close()
                break
            time.sleep(0.02)
        sys.exit(0)
    attempt = tasks[key]["attempt"] + 1
    files = dict(tasks[key]["files"], stdout=os.path.join(here, "tasks", key, "stdout-%d.txt" % attempt))
    update(lambda t: t[key].update(watcher={"pid": os.getpid()}, attempt=attempt, files=files, state="sent"))
    spec = json.load(open(os.path.join(here, "wait-spec.json") if wait else files["prompt"]))
    if not wait and not spec.get("refused"):
        update(lambda t: t[key].update(send="sent", sent_turn=1))
    end = time.time() + 30
    while spec.get("gate") and not os.path.exists(spec["gate"]) and time.time() < end:
        time.sleep(0.02)
    open(files["stderr"], "w").close()
    with open(files["stdout"], "w") as f:
        f.write(spec.get("reply", ""))
    outcome = "o%s-%d" % (key, attempt)
    published = {"id": outcome, "watcher": {"pid": os.getpid()}, "exit": spec.get("exit", 0), "stdout": files["stdout"]}
    with open(files["outcome"], "w") as f:
        json.dump(published, f)
    update(lambda t: t[key].update(state="ready" if spec.get("exit", 0) == 0 else "blocked", outcome=published, watcher=None))
    sys.exit(spec.get("exit", 0))
elif "--stop" in args:
    if os.path.exists(os.path.join(here, "refuse-stop")):
        sys.exit(2)
    key = opt("--stop")
    pid = (tasks.get(key, {}).get("watcher") or {}).get("pid")
    update(lambda t: t[key].update(state="stopped", watcher=None))
    if pid:
        os.kill(pid, signal.SIGTERM)
    print("stopped")
elif "--ack" in args:
    keys = [item.split(":")[0] for item in opt("--ack").split(",")]
    acked = [k for k in keys if tasks.get(k, {}).get("state") == "ready"]
    update(lambda t: [t[k].update(state="collected") for k in acked])
    print(json.dumps({"acked": acked, "refused": []}))
elif "--peek" in args:
    groups = {"requested": [], "done": [], "running": [], "blocked": []}
    if not tasks:
        groups["blocked"].append({"key": None, "authority": True})
    for key, task in tasks.items():
        if task["state"] == "stopped":
            continue
        outcome = task.get("outcome") or {}
        group = {"ready": "done", "collected": "done", "sent": "running"}.get(task["state"], "blocked")
        groups[group].append(dict(key=key, pane=task["pane"], state=task["state"], outcome=outcome.get("id"),
                                  exit=outcome.get("exit"), authority=task.get("authority", True),
                                  attempt=task.get("attempt"), interrupted=task.get("interrupted", False),
                                  handoff=role is not None and task.get("inherited", False) and task["state"] == "sent" and not task.get("interrupted")))
    print(json.dumps(dict(page, groups=groups, text="ledger")))
elif "--collect" in args:
    ready = [{"key": k, "outcome": t["outcome"]["id"]} for k, t in tasks.items() if t.get("state") == "ready"]
    delivered = (opt("--delivered") or "").split(",")
    proofs = [tasks[r["key"]].get("proof", "") for r in ready if r["key"] + ":" + r["outcome"] not in delivered]
    print(json.dumps(dict(page, groups={}, text=" ".join(proofs), collected=ready, remaining=0)))
`;

// The answer step of the auto-approval: a run writes answers.log beside it, so a test sees that it ran. The card is
// gone after the answer: the next wait-only attempt gets a reply.
const FAKE_ANSWER = `import json, os
here = os.path.dirname(os.path.abspath(__file__))
open(os.path.join(here, "answers.log"), "a").write("answered\\n")
json.dump({"reply": "the work after the card"}, open(os.path.join(here, "wait-spec.json"), "w"))
`;

/** The fixture with the task ledger on: a terminal of the Herdr app, watch.py and auto_approve.py beside ask.py. */
function ledgerFixture(t: test.TestContext) {
	const f = fixture(t);
	writeFileSync(join(f.skill, "scripts/watch.py"), FAKE_WATCH);
	writeFileSync(join(f.skill, "scripts/auto_approve.py"), FAKE_ANSWER);
	const saved = process.env.HC_TERMINAL_ID;
	process.env.HC_TERMINAL_ID = "tA";
	t.after(() => { if (saved === undefined) delete process.env.HC_TERMINAL_ID; else process.env.HC_TERMINAL_ID = saved; });
	const calls = join(f.skill, "scripts/watch-calls.jsonl");
	const watchCalls = (): string[][] => existsSync(calls) ? readFileSync(calls, "utf8").split("\n").filter(Boolean).map(line => JSON.parse(line)) : [];
	/** The message_end handlers for a sent message as Pi gives it (role "custom"): the replacement that they return, if any. */
	const messageEnd = async (message: Sent["message"]) => {
		let result: unknown;
		for (const handler of f.handlers.get("message_end") ?? []) result = await handler({ type: "message_end", message: { role: "custom", ...message } }, f.ctx) ?? result;
		return result as { message: Sent["message"] } | undefined;
	};
	return { ...f, watchCalls, messageEnd, answers: join(f.skill, "scripts/answers.log") };
}

test("the Pi row names a live wait, then clears and removes only the dead process record", async t => {
	const f = fixture(t);
	const { HC_TERMINAL_ID, HERDR_PANE_ID, HERDR_SKILL_STATE_DIR } = process.env;
	const saved = { HC_TERMINAL_ID, HERDR_PANE_ID, HERDR_SKILL_STATE_DIR };
	t.after(() => {
		for (const [key, value] of Object.entries(saved)) {
			if (value === undefined) delete process.env[key];
			else process.env[key] = value;
		}
	});
	Object.assign(process.env, { HC_TERMINAL_ID: "tA", HERDR_PANE_ID: "p:1", HERDR_SKILL_STATE_DIR: f.root });
	const folder = join(f.root, "watches", "tA+p_1");
	mkdirSync(folder, { recursive: true });
	const waiter = spawn(process.execPath, ["-e", "setTimeout(() => {}, 60000)"], { stdio: "ignore" });
	t.after(() => waiter.kill());
	await once(waiter, "spawn");
	const record = (pid: number) => JSON.stringify({ pid, name: "proj/worker1", started: Date.now() / 1000 });
	writeFileSync(join(folder, "note"), record(1));
	writeFileSync(join(folder, "2.json"), "{");
	writeFileSync(join(folder, "3.json"), record(4));
	writeFileSync(join(folder, "4.json"), JSON.stringify({ pid: 4 }));
	writeFileSync(join(f.root, "target"), record(5));
	symlinkSync(join(f.root, "target"), join(folder, "5.json"));
	mkdirSync(join(folder, "6.json"));
	const keep = readdirSync(folder).sort();
	assert.ok(waiter.pid);
	const file = join(folder, `${waiter.pid}.json`);
	writeFileSync(file, record(waiter.pid));

	let lines: string[] = [];
	Object.assign(f.ctx, { mode: "tui" });
	Object.assign(f.ctx.ui, { setWidget(_key: string, factory: unknown) {
		lines = typeof factory === "function" ? factory({}, { fg: (_color: string, text: string) => text }).render(100) : [];
	} });
	t.mock.timers.enable({ apis: ["setInterval"] });
	await f.emit("session_start");
	await until(() => lines.length > 0, "the row appears");
	assert.equal(lines.length, 1);
	assert.match(lines[0], /^watch: proj\/worker1 \d+s$/);
	assert.ok(existsSync(file));
	const exit = once(waiter, "exit");
	waiter.kill();
	await exit;
	t.mock.timers.tick(60_000);
	await until(() => lines.length === 0, "the wait disappears");
	assert.deepEqual(readdirSync(folder).sort(), keep);
});

test("recovery without a task starts no turn or watcher, and a wait answers a card only with the proof of its send", async t => {
	const f = ledgerFixture(t);
	await f.emit("session_start");
	await until(() => f.messages.length > 0, "the ledger notice");
	assert.ok(f.messages.every(({ options }) => (options as { deliverAs?: string }).deliverAs === "nextTurn"));
	assert.deepEqual(f.watchCalls().filter(args => args.includes("--task") || args.includes("--register")), []);
	const ended = async (watch: Promise<{ details: { id: string } }>) => {
		const { id } = (await watch).details;
		await until(() => f.messages.some(({ message }) => message.details?.id === id), "the notification of the watch");
	};
	// Earlier sends of this session: through the ordinary path (the registration fails), and a ledger task whose send
	// was refused (no receipt). Neither is proof for a later wait.
	await ended(f.start("fail-pane", { reply: "the earlier task" }));
	await ended(f.start("pane-r", { refused: true, exit: 3, reply: "the target works on another turn" }));
	// The pane shows a permission card, auto-approval on: the ordinary path, a ledger task of no send, the refused send.
	writeFileSync(join(f.skill, "scripts/wait-spec.json"), JSON.stringify({ reply: `${contract.ask.blocked_line_prefix} the pane waits on a permission card\n`, exit: 4 }));
	for (const pane of ["fail-pane", "pane-w", "pane-r"]) await ended(f.run("herdr_watch_start", { pane, wait_only: true }));
	assert.equal(existsSync(f.answers), false);
	// Control: a task that this session sent times out; its wait reads the output of its own attempt, finds the card
	// there and runs the answer step, with or without a result file.
	for (const [pane, result_file] of [["pane-s", undefined], ["pane-file", join(f.root, "RESULT.md")]] as const) {
		writeFileSync(join(f.skill, "scripts/wait-spec.json"), JSON.stringify({ reply: "the pane still works", exit: 124 }));
		await ended(f.start(pane, { reply: "TIMED OUT: the pane still works", exit: 124 }, { result_file }));
		writeFileSync(join(f.skill, "scripts/wait-spec.json"), JSON.stringify({ reply: `${contract.ask.blocked_line_prefix} the pane waits on a permission card\n`, exit: 4 }));
		await ended(f.run("herdr_watch_start", { pane, wait_only: true }));
		assert.equal(existsSync(f.answers), true);
		rmSync(f.answers);
	}
});

function successor(t: test.TestContext, withFinal = false) {
	const f = ledgerFixture(t);
	const scripts = join(f.skill, "scripts"), ledger = join(scripts, "ledger.json");
	const key = "00000000000000aa", pane = "tW", outcome = "old-watcher-outcome", proof = "proof-" + f.root;
	const task = { pane, inherited: true, state: "sent", watcher: { pid: process.pid }, attempt: 1 };
	const publish = (state: string, extra = {}, observer?: string) => {
		const result = { ...task, state, watcher: null, outcome: { id: outcome, exit: 0 }, proof };
		const tasks = {
			[key]: { ...(state === "sent" ? task : result), ...extra },
			...(observer ? { [observer]: { ...task, pane: "tO" } } : {}),
			...(withFinal ? {
				"00000000000000bb": { ...result, pane: "tB", state: "collected" },
				"00000000000000cc": { ...(state === "ready" ? result : task), pane: "tC", authority: false },
			} : {}),
		};
		writeFileSync(ledger + ".next", JSON.stringify({ tasks }));
		renameSync(ledger + ".next", ledger);
	};
	publish("sent");
	const following = (id = key) => {
		const child = join(scripts, "follow-" + id);
		const pid = existsSync(child) ? Number(readFileSync(child, "utf8")) : 0;
		return pid > 1 && alive(pid);
	};
	const follower = () => until(following, "the follow starts");
	const wakes = () => f.messages.filter(({ options }) => (options as { triggerTurn?: boolean }).triggerTurn);
	const watches = async () => (await f.run("herdr_watch_status", {})).details.watches;
	const check = () => f.run("herdr_watch_start", { pane, wait_only: true });
	return { ...f, scripts, key, pane, outcome, proof, publish, follower, following, wakes, watches, check };
}

test("an inherited outcome wakes the successor once, also when the timer sees it", async t => {
	const f = successor(t);
	t.mock.timers.enable({ apis: ["setInterval"] });
	await f.emit("session_start");
	await f.follower();
	f.publish("ready");
	await until(() => f.wakes().some(({ message }) => message.details.outcome === f.outcome), "the follow wakes Pi");
	const [wake] = f.wakes();
	assert.equal(wake.message.details.task, f.key);
	await f.messageEnd(wake.message);
	t.mock.timers.tick(60_000);
	await f.check(); // Registration waits for a fresh peek, including any in progress.
	assert.deepEqual(f.wakes(), [wake]);
	const page = await f.run("herdr_collect", {});
	assert.ok(page.details.collected.includes(f.key));
	assert.ok(page.content[0].text.includes(f.proof), "a wake alone cannot suppress the proof");
});

test("after a reload, a session with no role wakes once for its own task and never for a task of another terminal", async t => {
	const f = successor(t, true);
	writeFileSync(join(f.scripts, "no-role"), "");
	t.mock.timers.enable({ apis: ["setInterval"] });
	await f.emit("session_start");
	await until(async () => (await f.watches()).length > 0, "the session follows its own task");
	f.publish("ready"); // Both tasks end.
	t.mock.timers.tick(10_000);
	await until(() => f.wakes().length > 0, "the timer wakes Pi");
	await f.messageEnd(f.wakes()[0].message);
	t.mock.timers.tick(60_000);
	await f.check();
	assert.deepEqual(f.wakes().map(({ message }) => message.details.task), [f.key]);
	assert.ok(!f.following(), "only a handoff starts a child");
	// The open task of the other terminal alone gives no more checks.
	f.publish("collected");
	await assert.rejects(f.check()); // It waits for a fresh peek.
	const peeks = () => f.watchCalls().filter(args => args.includes("--peek")).length;
	const during = async (act: () => void) => {
		const before = peeks();
		act();
		await assert.rejects(f.check()); // It waits for a peek in progress, then for its own.
		return peeks() - before;
	};
	const alone = await during(() => {});
	assert.equal(await during(() => t.mock.timers.tick(60_000)), alone, "the timer adds no peek");
});

test("a repeated collect keeps one follow and a collected or stopped task stays silent", async t => {
	const f = successor(t, true);
	await f.emit("session_start");
	await f.follower();
	await f.run("herdr_collect", {});
	await f.check();
	assert.deepEqual((await f.watches()).map((w: { task: string }) => w.task), [f.key]);
	assert.ok(!existsSync(join(f.scripts, "duplicate")));
	f.publish("stopped");
	await until(() => !f.following(), "the follow ends");
	await f.run("herdr_collect", {});
	await until(async () => (await f.watches()).every((w: { state: string }) => w.state !== "running"), "the stop takes effect");
	assert.deepEqual(f.wakes(), []);
});

test("herdr_watch_start attaches to the inherited wait without sending a prompt", async t => {
	const f = successor(t);
	const attached = await f.run("herdr_watch_start", { pane: f.pane, prompt: "must not reach the pane" });
	assert.equal(attached.details.task, f.key);
	assert.ok(attached.details.attached);
	await f.follower();
	assert.ok(!existsSync(join(f.scripts, "sent")));
	assert.ok(!existsSync(f.answers));
	assert.deepEqual(f.wakes(), []);
});

for (const role of ["coordinator", "no"]) test(`a queued wake that Pi clears before message_end is sent again when idle (${role} role)`, async t => {
	const f = successor(t);
	if (role === "no") writeFileSync(join(f.scripts, "no-role"), "");
	t.mock.timers.enable({ apis: ["setInterval"] }); // Only agent_settled can send it again.
	let idle = true;
	Object.assign(f.ctx, { isIdle: () => idle });
	f.publish("ready");
	await f.emit("session_start");
	await until(() => f.wakes().length > 0, "the wake enters the queue");
	idle = false;
	await f.check();
	assert.equal(f.wakes().length, 1, "no second copy while queued");
	const [queued] = f.wakes();
	f.messages.splice(f.messages.indexOf(queued), 1); // Escape: no message_end.
	idle = true;
	await f.emit("agent_settled");
	await until(() => f.wakes().length > 0, "the cleared wake returns");
	const [retry] = f.wakes();
	assert.equal(retry.message.details.outcome, f.outcome);
	await f.messageEnd(retry.message);
	await f.check();
	assert.deepEqual(f.wakes(), [retry]);
});

test("a queued wake that an abort by RPC keeps gets no second copy at the end of the turn (no role)", async t => {
	const f = successor(t);
	writeFileSync(join(f.scripts, "no-role"), "");
	t.mock.timers.enable({ apis: ["setInterval"] });
	Object.assign(f.ctx, { mode: "rpc", isIdle: () => true });
	f.publish("ready");
	await f.emit("session_start");
	await until(() => f.wakes().length > 0, "the wake enters the queue");
	const during = async (act: () => unknown) => {
		const before = f.wakes().length;
		await act();
		await f.check(); // It waits for a peek in progress. Its own peek can offer the wake again, as the timer can.
		return f.wakes().length - before;
	};
	const alone = await during(() => {});
	// No message_end: Pi still holds the wake.
	assert.equal(await during(() => f.emit("agent_settled")), alone, "the end of the turn sent a copy");
});

for (const refused of [false, true]) test(`a wake during an abort goes out once, after the abort (no role, ${refused ? "refused check" : "end of the turn"})`, async t => {
	const f = successor(t);
	writeFileSync(join(f.scripts, "no-role"), "");
	t.mock.timers.enable({ apis: ["setInterval"] });
	await f.emit("session_start");
	await until(async () => (await f.watches()).length > 0, "the session follows its own task");
	const abort = new AbortController();
	Object.assign(f.ctx, { isIdle: () => false, signal: abort.signal });
	abort.abort();
	f.publish("ready");
	t.mock.timers.tick(60_000);
	await until(async () => (await f.watches()).every((w: { state: string }) => w.state !== "running"), "the check sees the outcome");
	assert.deepEqual(f.wakes(), [], "the run that ends gets no wake");
	if (refused) writeFileSync(join(f.scripts, "watch.py"), 'raise SystemExit("error: this process does not descend from the terminal")\n');
	Object.assign(f.ctx, { isIdle: () => true, signal: undefined });
	await f.emit("agent_settled");
	await until(() => {
		if (refused) t.mock.timers.tick(60_000); // Only the timer can send it now.
		return f.wakes().length > 0;
	}, "the wake goes out");
	const [wake] = f.wakes();
	assert.equal(wake.message.details.outcome, f.outcome);
	if (refused) t.mock.timers.tick(60_000);
	else {
		await f.messageEnd(wake.message);
		await f.check();
	}
	assert.deepEqual(f.wakes(), [wake]);
});

for (const [role, busy, moved] of [["coordinator", true, false], ["coordinator", true, true], ["no", false, false]] as const) {
	const title = moved ? "a coordinator that hands off after a refused check gets no wake and no more timer checks"
		: `a refused check ${busy ? "at the end of a busy turn" : "while the task runs"} loses no wake (${role} role)`;
	test(title, async t => {
		const f = successor(t), noRole = () => writeFileSync(join(f.scripts, "no-role"), "");
		if (role === "no") noRole();
		t.mock.timers.enable({ apis: ["setInterval"] });
		await f.emit("session_start");
		await until(async () => (await f.watches()).length > 0, "the session follows the task");
		if (busy) {
			Object.assign(f.ctx, { isIdle: () => false });
			f.publish("ready");
			t.mock.timers.tick(60_000);
			await until(async () => (await f.watches()).every((w: { state: string }) => w.state !== "running"), "the check sees the outcome");
			await f.check(); // No older check is left that can take the refusal.
			assert.deepEqual(f.wakes(), [], "a busy coordinator holds the wake");
		}
		const script = join(f.scripts, "watch.py"), refused = join(f.scripts, "refused"), once = busy && !moved;
		writeFileSync(script, `import os, sys\nif "--peek" in sys.argv${once ? ` and not os.path.exists(${JSON.stringify(refused)})` : ""}:
    open(${JSON.stringify(refused)}, "w").close()\n    sys.exit("error: this process does not descend from the terminal")\n${FAKE_WATCH}`);
		Object.assign(f.ctx, { isIdle: () => true });
		await f.emit("agent_settled");
		if (once) await until(() => existsSync(refused), "the only refused check");
		else {
			await assert.rejects(f.check()); // It waits for a peek in progress, then for its own.
			if (moved) noRole();
			f.publish("ready", moved ? { authority: false } : {});
			t.mock.timers.tick(60_000);
			await assert.rejects(f.check());
			assert.deepEqual(f.wakes(), [], "a refused check sends nothing");
			writeFileSync(script, FAKE_WATCH);
		}
		if (!moved) {
			await until(() => {
				if (f.wakes().length > 0) return true;
				t.mock.timers.tick(60_000); // Only the timer can send it now.
				return false;
			}, "the wake goes out");
			const [wake] = f.wakes();
			assert.equal(wake.message.details.outcome, f.outcome);
			await f.messageEnd(wake.message);
			t.mock.timers.tick(60_000);
			await f.check();
			assert.deepEqual(f.wakes(), [wake]);
			return;
		}
		const peeks = async (act: () => void) => {
			const count = () => f.watchCalls().filter(args => args.includes("--peek")).length, before = count();
			act();
			await assert.rejects(f.check());
			return count() - before;
		};
		await peeks(() => t.mock.timers.tick(60_000)); // The first answered checks show the handoff.
		const alone = await peeks(() => {});
		assert.equal(await peeks(() => t.mock.timers.tick(60_000)), alone, "the timer adds no peek");
		assert.deepEqual(f.wakes(), []);
	});
}

test("a check that started before a collect does not take back its open task: one refused check later the wake still goes out", async t => {
	const f = successor(t), at = (name: string) => join(f.scripts, name);
	// The first peek waits, then shows the task as that of another session. The second is refused. The collect shows the task as open here.
	writeFileSync(at("watch.py"), FAKE_WATCH.replace('elif "--peek" in args:', `elif "--peek" in args:
    if not os.path.exists(os.path.join(here, "older")):
        open(os.path.join(here, "older"), "w").close()
        end = time.time() + 30
        while not os.path.exists(os.path.join(here, "release")) and time.time() < end:
            time.sleep(0.02)
        for task in tasks.values():
            task["authority"] = False
    elif not os.path.exists(os.path.join(here, "refused")):
        open(os.path.join(here, "refused"), "w").close()
        sys.exit("error: this process does not descend from the terminal")`)
		.replace("page, groups={}, text", 'page, groups={"running": [dict(key=k, authority=True, state=x["state"]) for k, x in tasks.items()]}, text'));
	t.mock.timers.enable({ apis: ["setInterval"] });
	await f.emit("session_start");
	await until(() => existsSync(at("older")), "the older check is open");
	const { details } = await f.run("herdr_collect", {});
	assert.equal(details.groups.running[0].key, f.key);
	writeFileSync(at("release"), "");
	await until(() => existsSync(at("refused")), "the check after the collect is refused");
	f.publish("ready");
	await until(() => {
		if (f.wakes().length > 0) return true;
		t.mock.timers.tick(60_000); // Only the timer can send it now.
		return false;
	}, "the wake goes out");
	assert.deepEqual(f.wakes().map(({ message }) => message.details.outcome), [f.outcome]);
});

test("shutdown stops an observer but a follower that claimed the row still publishes", async t => {
	const f = successor(t);
	const gate = join(f.root, "finish"), observer = "00000000000000dd";
	f.publish("sent", { takeOver: gate }, observer);
	await f.emit("session_start");
	await f.follower();
	await until(() => f.following(observer), "the observer starts");
	await f.emit("session_shutdown");
	writeFileSync(gate, "");
	await until(() => existsSync(join(f.scripts, "published")), "the new owner publishes after shutdown");
	await until(() => !f.following(observer), "shutdown stops the observer");
});

test("a second interruption of the same task wakes Pi again", async t => {
	const f = successor(t);
	// An older watcher can leave a prior timeout on the sent row.
	const lose = (attempt: number) => f.publish("sent", { attempt, interrupted: true, outcome: { id: f.outcome, exit: 124 } });
	t.mock.timers.enable({ apis: ["setInterval"] });
	lose(2);
	await f.emit("session_start");
	await until(() => f.wakes().length > 0, "the first interruption");
	const [first] = f.wakes();
	await f.messageEnd(first.message);
	lose(3);
	t.mock.timers.tick(60_000);
	await until(() => f.wakes().length > 1, "the timer finds the next interrupted attempt");
	assert.equal(f.wakes().length, 2);
	assert.notEqual(f.wakes()[1].message.details.outcome, first.message.details.outcome);
});

// Use the real registration, claim and peek with the Python suite's fake terminals. Only the child fails to start.
async function beforeClaim(t: test.TestContext) {
	const f = ledgerFixture(t), pane = "tW", fail = join(f.root, "fail-start"), hold = join(f.root, "hold-peek");
	const world = join(f.root, "world");
	mkdirSync(world);
	const env = execFileSync("python3", ["-B", "-c", `
import json, os, sys
from unittest.mock import patch
from test_task_ledger import Ledger
ledger = Ledger()
with patch("tempfile.TemporaryDirectory") as tmp:
    tmp.return_value.name = sys.argv[1]
    ledger.setUp()
ledger.edit(lambda terms, _: terms["tA"].update(pid=os.getppid()))
ledger.task_pane("tW", "worker", exit_code=124)
print(json.dumps(dict(ledger.env, HC_TERMINAL_ID="tA")))
`, world], { cwd: join(import.meta.dirname, "../skills/herdr/tests"), encoding: "utf8" });
	writeFileSync(join(f.skill, "scripts/watch.py"), `import os, sys, time
if sys.argv[1] == "--task" and os.path.exists(${JSON.stringify(fail)}):
    sys.exit(2)
if "--peek" in sys.argv and os.path.exists(${JSON.stringify(hold)}):
    open(${JSON.stringify(hold + "-open")}, "w").close()
    while os.path.exists(${JSON.stringify(hold)}):
        time.sleep(0.02)
    sys.exit("error: the terminal is not live")
os.environ.clear()
os.environ.update(${env.trim()})
sys.path.insert(0, ${JSON.stringify(join(world, "skill/scripts"))})
import watch
watch.START_GRACE = 0
watch.ledger_main(sys.argv[1:])
`);
	t.mock.timers.enable({ apis: ["setInterval"] });
	await f.emit("session_start");
	const wakes = () => f.messages.filter(({ options }) => (options as { triggerTurn?: boolean }).triggerTurn);
	const check = async (id: string) => {
		await until(async () => (await f.run("herdr_watch_status", { id })).details.watches[0].state === "done", "the child exits");
		for (const { message } of wakes()) await f.messageEnd(message);
		t.mock.timers.tick(60_000);
		// A refusal waits for a fresh peek, including any timer check in progress.
		await assert.rejects(f.run("herdr_watch_start", { pane: "missing", wait_only: true }));
	};
	return { ...f, pane, world, hold, wakes, check, failStart: () => writeFileSync(fail, ""), allowStart: () => rmSync(fail) };
}

test("a wait_only exit before claim wakes Pi once more after a confirmed timeout", async t => {
	const f = await beforeClaim(t);
	const first = await f.start(f.pane, {});
	await f.check(first.details.id);
	assert.deepEqual(f.wakes().map(w => w.message.details.exitCode), [124]);
	f.failStart();
	const next = await f.run("herdr_watch_start", { pane: f.pane, wait_only: true });
	await f.check(next.details.id);
	assert.deepEqual(f.wakes().map(w => w.message.details.id), [first.details.id, next.details.id]);
});

for (const gone of [false, true]) test(`a result after the timeout wakes Pi once, with the pane ${gone ? "gone" : "open"}`, async t => {
	const f = await beforeClaim(t), result = join(f.root, "RESULT.md");
	const { details } = await f.start(f.pane, {}, { result_file: result, timeout_seconds: 1 });
	await f.check(details.id);
	assert.deepEqual(f.wakes().map(w => w.message.details.exitCode), [124]);
	if (gone) {
		const hc = join(f.world, "hc.json"), state = JSON.parse(readFileSync(hc, "utf8"));
		delete state.terminals[f.pane];
		writeFileSync(hc, JSON.stringify(state));
	}
	for (const text of ["Verdict: complete", "Verdict: complete, changed"]) {
		writeFileSync(result, text);
		await f.check(details.id);
		assert.deepEqual(f.wakes().map(w => [w.message.details.task, w.message.details.exitCode]), [[details.task, 124], [details.task, 0]]);
	}
	assert.deepEqual((await f.run("herdr_collect", {})).details.collected, [details.task]);
	await f.check(details.id);
	assert.equal(f.wakes().length, 2);
});

for (const refused of [false, true]) test(`a session with a task role and no task at its start gets the late result of its own task from the timer${refused ? ", also when its first peek is refused after the registration" : ""}`, async t => {
	const f = await beforeClaim(t), result = join(f.root, "RESULT.md");
	const hc = join(f.world, "hc.json"), state = JSON.parse(readFileSync(hc, "utf8"));
	state.terminals.tA.labels["skill.role"] = "worker";
	writeFileSync(hc, JSON.stringify(state));
	rmSync(join(f.world, "state/panes/tA.json"));
	if (refused) writeFileSync(f.hold, "");
	await f.restart();
	if (refused) await until(() => existsSync(f.hold + "-open"), "the first peek is open");
	else await assert.rejects(f.run("herdr_watch_start", { pane: "missing", wait_only: true })); // The peek of the start ended.
	const { details } = await f.start(f.pane, {}, { result_file: result, timeout_seconds: 1 });
	await until(() => f.wakes().length > 0, "the timeout wakes Pi");
	await f.messageEnd(f.wakes()[0].message);
	writeFileSync(result, "Verdict: complete");
	if (refused) rmSync(f.hold);
	// The timer skips its check while the refused peek is still open.
	await until(() => { t.mock.timers.tick(10_000); return f.wakes().length > 1; }, "the timer wakes Pi");
	assert.deepEqual(f.wakes().map(w => [w.message.details.task, w.message.details.exitCode]), [[details.task, 124], [details.task, 0]]);
});

test("a first child that exits before claim wakes Pi only once", async t => {
	const f = await beforeClaim(t);
	f.failStart();
	const first = await f.start(f.pane, {});
	await f.check(first.details.id);
	assert.deepEqual(f.wakes().map(w => w.message.details.id), [first.details.id]);
});

test("both interrupted waits wake a busy coordinator after it becomes idle", async t => {
	const f = await beforeClaim(t);
	const first = await f.start(f.pane, {});
	await f.check(first.details.id);
	let idle = false;
	Object.assign(f.ctx, { isIdle: () => idle });
	f.failStart();
	const retries: string[] = [];
	for (let i = 0; i < 2; i++) {
		const { details } = await f.run("herdr_watch_start", { pane: f.pane, wait_only: true });
		retries.push(details.id);
		await f.check(details.id);
	}
	const ids = () => f.wakes().map(w => w.message.details.id);
	assert.deepEqual(ids(), [first.details.id]);
	idle = true;
	await f.emit("agent_settled");
	await until(() => ids().includes(retries[1]), "the last interruption arrives");
	await f.check(retries[1]);
	assert.deepEqual(ids(), [first.details.id, ...retries]);
});

test("a direct wait after a failed registered retry wakes Pi for its own interruption", async t => {
	const f = await beforeClaim(t);
	const first = await f.start(f.pane, {});
	await f.check(first.details.id);
	f.failStart();
	const retry = await f.run("herdr_watch_start", { pane: f.pane, wait_only: true });
	await f.check(retry.details.id);
	f.allowStart();
	const seen = f.wakes().map(w => w.message.details.outcome);
	// The recovery command of the ledger page claims the task, then ends before it publishes an outcome.
	const script = join(f.skill, "scripts/watch.py"), key = first.details.task;
	const { space, ledger } = JSON.parse(execFileSync("python3", [script, "--collect", "--peek", "--json"], { encoding: "utf8" }));
	writeFileSync(join(f.world, "asks", `${f.pane}.json`), JSON.stringify({ reply: "proof", gate: join(f.world, "gate") }));
	const direct = spawn("python3", [script, "--task", key, "--space", space, "--wait-only"], { detached: true, stdio: "ignore" });
	await until(() => JSON.parse(readFileSync(ledger, "utf8")).tasks[key].claim_pid === direct.pid, "the direct wait claims the task");
	const exit = once(direct, "exit");
	process.kill(-direct.pid!, "SIGKILL");
	await exit;
	t.mock.timers.tick(60_000);
	await assert.rejects(f.run("herdr_watch_start", { pane: "missing", wait_only: true }));
	await until(() => f.wakes().length > seen.length, "the interruption of the direct wait wakes Pi");
	assert.ok(!seen.includes(f.wakes().at(-1)!.message.details.outcome));
});

test("a restart does not report again an approval card that the session answered", async t => {
	const f = ledgerFixture(t);
	const branch: unknown[] = [];
	Object.assign(f.ctx, { sessionManager: { getBranch: () => branch } });
	Object.assign(f.pi, { appendEntry: (customType: string, data: unknown) => { branch.push({ type: "custom", customType, data }); } });
	const turns = (from = 0) => f.messages.slice(from).filter(({ options }) => (options as { triggerTurn?: boolean }).triggerTurn);
	await f.emit("session_start");
	writeFileSync(join(f.skill, "scripts/fail-wait"), ""); // The wait after the answer ends before its claim.
	await f.start("pane-c", { reply: `${contract.ask.blocked_line_prefix} the pane waits on a permission card\n`, exit: 4 });
	await until(() => turns().length > 0, "the failed wait after the answer wakes Pi");
	assert.ok(existsSync(f.answers));
	for (const { message } of turns()) {
		await f.messageEnd(message);
		branch.push({ type: "custom_message", customType: CUSTOM_TYPE, details: message.details }, { type: "message", message: { role: "assistant", stopReason: "stop" } });
	}
	const before = f.messages.length;
	await f.restart();
	await until(() => f.messages.slice(before).some(({ message }) => message.customType === LEDGER_TYPE), "the startup peek of the new instance");
	assert.deepEqual(turns(before), []);
});

test("one successful retry with an old script wakes Pi once despite a previous claim", async t => {
	const f = ledgerFixture(t), pane = "tW";
	const first = (await f.start(pane, { exit: 124 })).details;
	const wakes = () => f.messages.filter(({ options }) => (options as { triggerTurn?: boolean }).triggerTurn);
	await until(() => wakes().length > 0, "the timeout arrives");
	await f.messageEnd(wakes()[0].message);
	// Start with a newer publisher's row. The old script advances the attempt but preserves unknown fields.
	const ledger = join(f.skill, "scripts/ledger.json"), data = JSON.parse(readFileSync(ledger, "utf8"));
	Object.assign(data.tasks[first.task], { claim_pid: first.pid, claim_attempt: 1 });
	writeFileSync(ledger, JSON.stringify(data));
	writeFileSync(join(f.skill, "scripts/wait-spec.json"), JSON.stringify({ reply: "done" }));
	const retry = (await f.run("herdr_watch_start", { pane, wait_only: true })).details;
	await until(() => wakes().length > 1, "the reply arrives");
	await f.messageEnd(wakes()[1].message);
	await f.emit("session_start"); // The next compatible peek sees the same publication.
	await until(() => f.messages.some(m => m.message.customType !== CUSTOM_TYPE), "the ledger notice arrives");
	assert.deepEqual(wakes().slice(1).map(w => [w.message.details.id, w.message.details.exitCode]), [[retry.id, 0]]);
});

test("a failed ledger stop does not silence a new wait_only attempt on the same task", async t => {
	const f = ledgerFixture(t);
	const scripts = join(f.skill, "scripts"), pane = "tW";
	await f.emit("session_start");
	await until(() => f.messages.length > 0, "the startup peek");
	const first = (await f.start(pane, { gate: join(f.root, "hold") })).details;
	const task = () => JSON.parse(readFileSync(join(scripts, "ledger.json"), "utf8")).tasks[first.task];
	await until(() => task().send === "sent", "the first attempt starts");
	writeFileSync(join(scripts, "refuse-stop"), "");
	assert.equal((await f.run("herdr_watch_stop", { id: first.task })).isError, true);
	await until(() => !alive(first.pid), "the local watch stops");
	writeFileSync(join(scripts, "wait-spec.json"), JSON.stringify({ reply: "done" }));
	const next = (await f.run("herdr_watch_start", { pane, wait_only: true })).details;
	assert.equal(next.task, first.task);
	await until(async () => (await f.run("herdr_watch_status", { id: next.id })).details.watches[0].state === "done", "the new attempt ends");
	const wakes = f.messages.filter(({ options }) => (options as { triggerTurn?: boolean }).triggerTurn);
	assert.deepEqual(wakes.map(({ message: { details } }) => [details.id, details.outcome, details.exitCode]), [[next.id, task().outcome.id, 0]]);
});

test("herdr_collect omits the automatic marker when watch.py reports no follow protocol", async t => {
	const f = ledgerFixture(t);
	const marker = "Inherited waits: automatic";
	const page = () => f.run("herdr_collect", {});
	assert.equal((await page()).content[0].text.split("\n")[0], marker);
	writeFileSync(join(f.skill, "scripts/legacy"), "");
	const legacy = await page();
	assert.ok(!legacy.isError);
	assert.equal(legacy.details.automatic, false);
	assert.ok(!legacy.content[0].text.split("\n").includes(marker));
});

test("a ledger watch notifies the live session; a stop or a collected reply gives no second reply; the watcher outlives the session", async t => {
	const f = ledgerFixture(t);
	const first = await f.start("pane-a", { reply: "reply-of-pane-a" });
	const ofFirst = () => f.messages.find(({ message }) => message.details?.id === first.details.id);
	await until(() => ofFirst() !== undefined, "the notification");
	const { message: queued, options } = ofFirst()!;
	assert.equal((options as { triggerTurn?: boolean }).triggerTurn, true);
	assert.equal(typeof queued.details.task, "string");
	assert.equal(queued.details.task, first.details.task);
	assert.match(queued.content, /reply-of-pane-a/);
	// herdr_collect takes the reply while the notification waits in the queue: when it enters the context, it does not repeat the reply.
	await f.run("herdr_collect", {});
	assert.doesNotMatch((await f.messageEnd(queued))!.message.content, /reply-of-pane-a/);
	// A stop by the ledger key or by the watch id: the end of the watcher that it causes gives no notification.
	const timedOut = (await f.start("pane-e", { reply: "TIMED OUT: the pane still works", exit: 124 })).details;
	await until(() => f.messages.some(({ message }) => message.details?.id === timedOut.id), "the timeout notification");
	const notices = f.messages.length;
	const claimed = (key: string, pid: number) => JSON.parse(readFileSync(join(f.skill, "scripts/ledger.json"), "utf8")).tasks[key]?.watcher?.pid === pid;
	for (const pane of ["pane-c", "pane-d"]) {
		const watch = (await f.start(pane, { gate: join(f.root, `gate-${pane}`), reply: "late" })).details;
		t.after(() => { if (alive(watch.pid)) process.kill(watch.pid, "SIGKILL"); });
		await until(() => claimed(watch.task, watch.pid), "the watcher starts");
		await f.run("herdr_watch_stop", { id: pane === "pane-c" ? watch.task : watch.id });
		await until(() => !alive(watch.pid), "the stopped watcher ends");
	}
	// After a re-arm, the key stops the running attempt, not the attempt that ended before.
	writeFileSync(join(f.skill, "scripts/wait-spec.json"), JSON.stringify({ gate: join(f.root, "gate-pane-e"), reply: "late" }));
	const again = (await f.run("herdr_watch_start", { pane: "pane-e", wait_only: true })).details;
	t.after(() => { if (alive(again.pid)) process.kill(again.pid, "SIGKILL"); });
	await until(() => claimed(timedOut.task, again.pid), "the watcher of the re-arm starts");
	await f.run("herdr_watch_stop", { id: timedOut.task });
	await until(() => !alive(again.pid), "the stopped re-arm ends");
	// Another session (a successor) stops a task of this session: the end of its watcher gives no notification here.
	const other = (await f.start("pane-f", { gate: join(f.root, "gate-pane-f"), reply: "late" })).details;
	t.after(() => { if (alive(other.pid)) process.kill(other.pid, "SIGKILL"); });
	await until(() => claimed(other.task, other.pid), "the watcher starts");
	execFileSync("python3", [join(f.skill, "scripts/watch.py"), "--stop", other.task]);
	await until(() => !alive(other.pid), "the watcher that the other session stopped ends");
	const gate = join(f.root, "gate-restart");
	const { pid } = (await f.start("pane-b", { gate, reply: "done" })).details;
	t.after(() => { if (alive(pid)) process.kill(pid, "SIGKILL"); });
	await f.emit("session_shutdown");
	assert.ok(alive(pid), "the watcher runs after the shutdown");
	writeFileSync(gate, "");
	await until(() => !alive(pid), "the watcher ends");
	await new Promise(done => setTimeout(done, 100));
	assert.equal(f.messages.length, notices);
});

test("the next step goes into the registration of the task, and a refused duty starts no pane and sends nothing", async t => {
	const f = ledgerFixture(t);
	const duty = join(f.skill, "scripts/duty.py");
	writeFileSync(duty, "import sys\nsys.exit(0)\n");
	const step = { then: "merge it", duty: "round-1" };
	await f.start("pane-a", { reply: "done" }, step);
	const [register] = f.watchCalls().filter(args => args.includes("--register"));
	assert.equal(register[register.indexOf("--then") + 1], step.then);
	assert.equal(register[register.indexOf("--duty") + 1], step.duty);
	writeFileSync(duty, "import sys\nsys.exit(2)\n");
	await assert.rejects(f.start("pane-b", { reply: "done" }, step));
	await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, { reply: "done" }, step)));
	assert.equal(f.watchCalls().filter(args => args.includes("--register")).length, 1);
	assert.deepEqual(f.spawnCalls(), []);
});

test("the review values go into the registration, and a bad form or another role starts no pane and sends nothing", async t => {
	const f = ledgerFixture(t);
	const review = { reviews: "main..topic/x", round: 2 };
	await f.run("herdr_spawn", spawnTask(f.root, { reply: "done" }, { ...review, role: "reviewer" }));
	await f.start("pane-b", { reply: "done" }, review);
	const registers = () => f.watchCalls().filter(args => args.includes("--register"));
	assert.equal(registers().length, 2);
	for (const args of registers()) {
		assert.equal(args[args.indexOf("--reviews") + 1], review.reviews);
		assert.equal(args[args.indexOf("--round") + 1], "2");
	}
	const spawns = f.spawnCalls().length;
	for (const bad of [{ reviews: "two words" }, { reviews: "/a/path" }, { reviews: "a..b..c" }, { reviews: "" }, { round: 0 }, { round: 100 }, { round: 1.5 }]) {
		await assert.rejects(f.start("pane-c", { reply: "done" }, bad));
		await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, { reply: "done" }, { ...bad, role: "reviewer" })));
	}
	await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, { reply: "done" }, { ...review, role: "worker" })));
	assert.equal(registers().length, 2);
	assert.equal(f.spawnCalls().length, spawns);
});

test("the start of a session runs the coordinator claim before the first ledger check, and holds nothing", async t => {
	const f = ledgerFixture(t), log = join(f.root, "claim.json");
	// The claim waits for a word of the test, so a start that waits for the claim comes back only after the limit.
	writeFileSync(join(f.skill, "scripts/init.py"), `import json, os, sys, time
end = time.time() + 15  # a test that fails before it writes the word leaves no process
while not os.path.exists(${JSON.stringify(join(f.root, "go"))}) and time.time() < end: time.sleep(0.02)
json.dump(sys.argv[1:], open(${JSON.stringify(log)}, "w"))
`);
	// Each ledger check first asks whether the session is idle: this notes whether the claim had ended by then.
	const checks: boolean[] = [];
	Object.assign(f.ctx, { mode: "tui", isIdle: () => { checks.push(existsSync(log)); return true; } });
	const limit = setTimeout(() => writeFileSync(join(f.root, "go"), "late"), 10_000);
	await f.emit("session_start");
	clearTimeout(limit);
	assert.ok(!existsSync(join(f.root, "go")), "the start waited for the claim");
	writeFileSync(join(f.root, "go"), "");
	await until(() => f.watchCalls().length > 0, "the ledger check");
	assert.ok(checks.every(Boolean), "a ledger check came before the end of the claim");
	assert.deepEqual(JSON.parse(readFileSync(log, "utf8")), ["--session-start", String(process.pid)]);
});

test("only a typed text and a dialog answer go to the duty book, and no handler waits or changes the input", async t => {
	const f = ledgerFixture(t), duty = join(f.skill, "scripts/duty.py"), log = join(f.root, "words.log");
	/** Pi changes or holds an input only for a promise or a result with another action. */
	const input = (event: object, ctx: object = { ...f.ctx, mode: "tui" }) => {
		for (const handler of f.handlers.get("input") ?? []) {
			const result = handler({ type: "input", source: "interactive", ...event }, ctx) as { action?: string } | undefined;
			assert.ok(!(result instanceof Promise));
			assert.equal(result?.action ?? "continue", "continue");
		}
	};
	const dialog = (details: object) => { for (const handler of f.handlers.get("tool_execution_end") ?? []) void handler({ toolName: "ask_user_question", result: { details } }, { ...f.ctx, mode: "tui" }); };
	input({ text: "no script" });
	writeFileSync(duty, `import sys\ntext = sys.stdin.read()\nopen(${JSON.stringify(log)}, "a").write(text + "\\n")\nif "last" in text: sys.exit("lost")\n`);
	for (const source of ["extension", "rpc"]) input({ text: "not typed", source });
	input({ text: "not typed" }, { ...f.ctx, mode: "print" });
	input({ text: "no push" });
	dialog({ cancelled: true, answers: [{ question: "Release?", answer: "Yes" }], globalNote: "a draft" });
	dialog({ cancelled: false, answers: [{ question: "Limits?", selected: ["No push"], answer: "Check twice" }] });
	input({ text: "last" });
	await until(() => f.notices.some(line => line.includes("lost")), "the warning");
	await until(() => readFileSync(log, "utf8").split("\n").length > 3, "the words");
	const words = readFileSync(log, "utf8").trim().split("\n").sort().map(line => JSON.parse(line));
	assert.deepEqual(words.map(word => word.text ?? word.answers), [[{ question: "Limits?", selected: ["No push"], answer: "Check twice" }], "last", "no push"]);
});

test("the factory registers the tools, the command, the renderer and the handlers, and starts nothing", t => {
	const f = fixture(t);
	for (const name of ["herdr_spawn", "herdr_watch_start", "herdr_watch_status", "herdr_watch_stop", "herdr_collect"]) assert.ok(f.tools.has(name), name);
	assert.ok([...f.tools.values()].every(tool => tool.executionMode === "sequential"));
	assert.deepEqual([...f.commands.keys()], ["herdr-watch"]);
	assert.ok(f.renderers.has(CUSTOM_TYPE));
	for (const event of ["session_shutdown", "session_start"]) assert.ok(f.handlers.has(event), event);
	assert.equal(process.listenerCount("exit"), f.exitListeners);
	assert.deepEqual(readdirSync(f.tmp), []);
});

test("start returns at once, and exit 0 delivers the reply as a follow-up that triggers a turn", async t => {
	const f = fixture(t);
	const reply = "pane=pane-a agent=pi\n--- reply ---\nhello from the pane\n";
	// The fake ask.py waits for the gate file, so the order of the events proves that start does not wait for it.
	const gate = join(f.root, "gate-w1");
	const result = await f.start("pane-a", { gate, reply }, { label: "first" });
	assert.equal(f.messages.length, 0);
	const { id, pane, pid, files } = result.details;
	assert.deepEqual([id, pane, typeof pid], ["w1", "pane-a", "number"]);
	assert.match(result.content[0].text, /Started watch w1 \(first\) on pane pane-a \(pid \d+, timeout 1500s\)/);
	assert.match(result.content[0].text, /Do not wait or poll/);
	assert.match(await f.status(), /^w1  running  pane=pane-a  label=first  elapsed=\d+s  pid=\d+$/);
	assert.ok(alive(pid), "ask.py waits for the gate");
	assert.equal(f.messages.length, 0);
	writeFileSync(gate, "");
	await until(() => f.messages.length === 1, "the notification");
	const [{ message, options }] = f.messages;
	assert.deepEqual(options, { triggerTurn: true, deliverAs: "followUp" });
	assert.equal(message.customType, CUSTOM_TYPE);
	assert.equal(message.display, true);
	assert.equal(message.content, [
		"<herdr-task-notification>",
		"task: w1 (first)",
		"pane: pane-a",
		"status: reply",
		"exit: 0",
		`output file: ${files.stdout}`,
		`reply (first ${reply.length} characters):`,
		"pane=pane-a agent=pi\n--- reply ---\nhello from the pane",
		"</herdr-task-notification>",
	].join("\n"));
	assert.deepEqual({ ...message.details, elapsedMs: 0 }, {
		id: "w1", pane: "pane-a", label: "first", status: "reply", exitCode: 0, signal: null, elapsedMs: 0,
		outputFile: files.stdout, stderrFile: files.stderr, truncated: false,
	});
	assert.deepEqual(JSON.parse(readFileSync(`${files.prompt}.argv.json`, "utf8")),
		["pane-a", "--file", files.prompt, "--timeout", "1500", "--max-chars", "1000000"]);
	assert.deepEqual(f.notices, ["herdr-watch w1 (first): pane pane-a finished: reply (exit 0)"]);
});

test("exit 4 and exit 124 give their status words, and stderr is part of the notification", async t => {
	const f = fixture(t);
	await f.start("pane-b", { exit: 4, reply: "BLOCKED: the target stopped on a question.\n", stderr: "a warning\n" });
	await f.start("pane-c", { exit: 124, reply: "TIMED OUT: the prompt was delivered.\n" }, { timeout_seconds: 7 });
	await until(() => f.messages.length === 2, "two notifications");
	const byId = Object.fromEntries(f.messages.map(sent => [sent.message.details.id, sent.message]));
	assert.match(byId.w1.content, /\nstatus: blocked on a question, read the screen\nexit: 4\n/);
	assert.match(byId.w1.content, /\nstderr \(last 9 characters, file .*stderr\.txt\):\na warning\n<\/herdr-task-notification>$/);
	assert.match(byId.w2.content, /\nstatus: timeout, the pane still works\nexit: 124\n/);
	assert.doesNotMatch(byId.w2.content, /stderr/);
	assert.deepEqual([byId.w1.details.exitCode, byId.w2.details.exitCode], [4, 124]);
	assert.equal(f.notices.filter(text => text.includes("w2") && text.includes("timeout, the pane still works (exit 124)")).length, 1);
	const files = (await f.run("herdr_watch_status", { id: "w2" })).content[0].text;
	assert.match(files, /prompt file: .*w2\/prompt\.md/);
	assert.deepEqual(JSON.parse(readFileSync(join(f.tmp, readdirSync(f.tmp)[0], "w2/prompt.md.argv.json"), "utf8")).slice(3, 5), ["--timeout", "7"]);
});

test("exit 1, 2, 3, 5 and 6 give their status words", async t => {
	const f = fixture(t);
	const exits = [1, 2, 3, 5, 6];
	for (const exit of exits) await f.start(`pane-${exit}`, { exit, reply: `exit ${exit}\n`, ...(exit === 1 ? { stderr: "error: not inside a Herdr pane\n" } : {}) });
	await until(() => f.messages.length === exits.length, "five notifications");
	const byExit = Object.fromEntries(f.messages.map(sent => [sent.message.details.exitCode, sent.message]));
	for (const exit of exits) {
		assert.match(byExit[exit].content, new RegExp(`\\nstatus: ${EXIT_MEANING[exit]}\\nexit: ${exit}\\n`), `exit ${exit}`);
		assert.equal(byExit[exit].details.status, EXIT_MEANING[exit]);
	}
	// The exit codes of ask.py and their meanings come from the contract file of the herdr skill.
	const meaning = (code: number) => Object.values(contract.ask.exit as Record<string, { code: number; meaning: string }>).find(e => e.code === code)?.meaning;
	assert.deepEqual(exits.map(exit => EXIT_MEANING[exit]), exits.map(meaning));
	assert.deepEqual(Object.keys(EXIT_MEANING).map(Number), [0, 1, 2, 3, 4, 5, 6, 124]);
	assert.match(byExit[1].content, /\nstderr \(last \d+ characters, file .*stderr\.txt\):\nerror: not inside a Herdr pane\n/);
	assert.equal(f.notices.filter(text => text.includes("(exit 1)")).length, 1);
});

test("exit 0 with NO NEW REPLY gets its own status word; the same text inside a reply does not", async t => {
	const f = fixture(t);
	const none = "pane=pane-n agent=pi status=idle cwd=/work elapsed=3s\nNO NEW REPLY in the transcript. The screen tail follows.\n--- screen tail ---\n> the idle prompt\n";
	const quoted = "pane=pane-q agent=pi\n--- reply ---\nNO NEW REPLY in the transcript is a line of ask.py.\n";
	await f.start("pane-n", { reply: none });
	await until(() => f.messages.length === 1, "the first notification");
	await f.start("pane-q", { reply: quoted });
	await until(() => f.messages.length === 2, "the second notification");
	const [first, second] = f.messages.map(sent => sent.message);
	assert.match(first.content, /\nstatus: no new reply, read the screen\nexit: 0\n/);
	assert.match(first.content, /\n--- screen tail ---\n> the idle prompt\n<\/herdr-task-notification>$/);
	assert.deepEqual([first.details.status, first.details.exitCode], [NO_NEW_REPLY_STATUS, 0]);
	assert.match(second.content, /\nstatus: reply\nexit: 0\n/);
	assert.match((await f.status()).split("\n")[0], /^w1  done  pane=pane-n  elapsed=\d+s  exit=0 \(no new reply, read the screen\)$/);
	assert.match(f.notices[0], /finished: no new reply, read the screen \(exit 0\)$/);
	const colors: string[] = [];
	const theme = { fg: (color: string, value: string) => { colors.push(color); return value; }, bg: (_color: string, value: string) => value };
	for (const message of [first, second]) f.renderers.get(CUSTOM_TYPE)(message, { expanded: false, outputPad: 0 }, theme);
	assert.deepEqual(colors.filter(color => color !== "dim"), ["warning", "success"]);
	assert.equal(noNewReply("NO NEW REPLY in the transcript. The screen tail follows."), true);
	assert.equal(noNewReply("status line\n--- screen tail ---\nNO NEW REPLY in the transcript"), false);
	assert.deepEqual([statusOf(0, null, none), statusOf(0, null, quoted), statusOf(0), statusOf(5, null, none)],
		[NO_NEW_REPLY_STATUS, "reply", "reply", contract.ask.exit.no_turn.meaning]);
});

test("exit 0 without a transcript path from Herdr gets its own status word", () => {
	const output = `pane=pane-t agent=pi status=done cwd=/work elapsed=3s\n${NO_TRANSCRIPT_LINE} (is the Herdr integration for the harness installed, or does the pane run without HERDR_SOCKET_PATH?). The screen tail follows.\n--- screen tail ---\n> done\n`;
	assert.deepEqual([statusOf(0, null, output), statusOf(5, null, output)], [NO_TRANSCRIPT_STATUS, contract.ask.exit.no_turn.meaning]);
	const unreadable = `pane=pane-t agent=pi status=done cwd=/work elapsed=3s\n${UNREADABLE_LINE}: /work/session.jsonl\n--- screen tail ---\n> done\n`;
	assert.equal(statusOf(0, null, unreadable), UNREADABLE_STATUS);
});

test("the label and the pane are one line in the notification, without control characters, and have a length limit", async t => {
	const f = fixture(t);
	const label = "fix\nstatus: reply\u001b[31m\u202e " + "L".repeat(200);
	const pane = "pane-z\r\nstatus: reply\u0007" + "P".repeat(100);
	const { details } = await f.start(pane, { reply: "ok\n" }, { label });
	await until(() => f.messages.length === 1, "the notification");
	const { content, details: sent } = f.messages[0].message;
	const shownLabel = oneLine(label, LABEL_LIMIT), shownPane = oneLine(pane, PANE_LIMIT);
	assert.equal(shownLabel, `fix status: reply [31m ${"L".repeat(LABEL_LIMIT - 23)}`);
	assert.equal(shownPane, `pane-z status: reply ${"P".repeat(PANE_LIMIT - 21)}`);
	const lines = content.split("\n");
	assert.deepEqual(lines.slice(0, 5), ["<herdr-task-notification>", `task: w1 (${shownLabel})`, `pane: ${shownPane}`, "status: reply", "exit: 0"]);
	assert.equal(content.match(/^status: /gm)?.length, 1);
	assert.deepEqual([sent.label, sent.pane], [shownLabel, shownPane]);
	assert.doesNotMatch(f.notices[0], /[\p{Cc}\u202e]/u);
	assert.ok(f.notices[0].includes(`herdr-watch w1 (${shownLabel}): pane ${shownPane} finished: reply (exit 0)`));
	assert.equal(JSON.parse(readFileSync(`${details.files.prompt}.argv.json`, "utf8"))[0], pane, "ask.py gets the pane as given");
	assert.deepEqual([oneLine("a\tb\n\nc\u0000d\u2028e", 80), oneLine(`${"x".repeat(79)}\u{1F600}`, 80), oneLine(" \u0007 ", 80)],
		["a b c d e", "x".repeat(79), ""]);
});

test("a reply longer than the limit is cut, and the notification names the file with the rest", async t => {
	const f = fixture(t);
	const { details } = await f.start("pane-d", { size: REPLY_LIMIT + 500 });
	await until(() => f.messages.length === 1, "the notification");
	const { content, details: sent } = f.messages[0].message;
	assert.ok(content.includes(`reply (first ${REPLY_LIMIT} characters):\n${"x".repeat(REPLY_LIMIT)}\n`));
	assert.ok(content.includes(`\n[truncated: 500 more characters are in ${details.files.stdout}]\n`));
	assert.equal(sent.truncated, true);
	assert.equal(readFileSync(details.files.stdout, "utf8").length, REPLY_LIMIT + 500);
});

test("the cut at the limit does not split a surrogate pair", async t => {
	const f = fixture(t);
	const { details } = await f.start("pane-u", { reply: `${"x".repeat(REPLY_LIMIT - 1)}\u{1F600}tail` });
	await until(() => f.messages.length === 1, "the notification");
	const { content, details: sent } = f.messages[0].message;
	assert.ok(content.includes(`reply (first ${REPLY_LIMIT - 1} characters):\n${"x".repeat(REPLY_LIMIT - 1)}\n[truncated: 6 more characters are in ${details.files.stdout}]\n`));
	assert.doesNotMatch(content, /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/, "no lone surrogate");
	assert.equal(sent.truncated, true);
});

test("wait_only sends no prompt: ask.py gets --wait-only and no --file, and the reply arrives as usual", async t => {
	const f = fixture(t);
	writeFileSync(join(f.skill, "scripts/wait-spec.json"), JSON.stringify({ reply: "pane=pane-w\n--- reply ---\nthe last reply\n" }));
	const result = await f.run("herdr_watch_start", { pane: "pane-w", wait_only: true, timeout_seconds: 9 });
	assert.match(result.content[0].text, /^Started watch w1 on pane pane-w /);
	assert.match(result.content[0].text, /\nprompt file: none, wait only\n/);
	await until(() => f.messages.length === 1, "the notification");
	assert.match(f.messages[0].message.content, /\nstatus: reply\nexit: 0\n/);
	const argv = JSON.parse(readFileSync(join(f.skill, "scripts/wait-spec.json.argv.json"), "utf8"));
	assert.deepEqual(argv.slice(0, 4), ["pane-w", "--wait-only", "--timeout", "9"]);
	assert.ok(!argv.includes("--file"));
	await assert.rejects(f.run("herdr_watch_start", { pane: "pane-w", wait_only: true, prompt: "x" }), /wait_only takes no prompt/);
});

test("prompt_file is read relative to the working directory and copied into the task directory", async t => {
	const f = fixture(t);
	const spec = JSON.stringify({ reply: "from the file" });
	writeFileSync(join(f.root, "task.json"), spec);
	const { details } = await f.run("herdr_watch_start", { pane: "pane-e", prompt_file: "task.json" });
	assert.equal(readFileSync(details.files.prompt, "utf8"), spec);
	await until(() => f.messages.length === 1, "the notification");
	assert.match(f.messages[0].message.content, /\nfrom the file\n/);
	await assert.rejects(f.run("herdr_watch_start", { pane: "pane-e", prompt_file: "missing.json" }), /Cannot read prompt_file .*missing\.json/);
});

test("a missing ask.py and bad parameters give an error result", async t => {
	const f = fixture(t);
	await assert.rejects(f.run("herdr_watch_start", { pane: "p", prompt: "a", prompt_file: "b" }), /exactly one of prompt and prompt_file/);
	await assert.rejects(f.run("herdr_watch_start", { pane: "p" }), /exactly one of prompt and prompt_file/);
	await assert.rejects(f.run("herdr_watch_start", { pane: "p", prompt: "  " }), /The prompt is empty/);
	await assert.rejects(f.run("herdr_watch_start", { pane: "--file", prompt: "a" }), /pane must be a pane id/);
	rmSync(join(f.skill, "scripts/ask.py"));
	await assert.rejects(f.start("p", {}), (error: Error) => error.message.includes(join(f.skill, "scripts/ask.py")));
	assert.deepEqual(readdirSync(f.tmp), []);
});

const fullMarkers = (scripts: string) => { for (const marker of ["harness_claude.py", "harness_agy.py"]) writeFileSync(join(scripts, marker), ""); };

test("findAskScript of a full kit takes HERDR_SKILL_DIR alone, else the installed skill, else the kit copy; a link into the kit drops out", t => {
	const root = realpathSync(mkdtempSync(join(tmpdir(), "herdr-watch-find-")));
	t.after(() => rmSync(root, { recursive: true, force: true }));
	const home = join(root, "home"), kit = join(root, "kit"), own = join(root, "own");
	const installed = join(home, ".agents/skills/herdr/scripts/ask.py");
	mkdirSync(kit, { recursive: true });
	fullMarkers(kit);
	assert.deepEqual(findAskScript({}, home, kit), { path: undefined, searched: [installed, join(kit, "ask.py")] });
	writeFileSync(join(kit, "ask.py"), "");
	assert.equal(findAskScript({}, home, kit).path, join(kit, "ask.py"));
	mkdirSync(join(home, ".agents/skills/herdr/scripts"), { recursive: true });
	writeFileSync(installed, "");
	assert.equal(findAskScript({}, home, kit).path, installed);
	assert.deepEqual(findAskScript({ HERDR_SKILL_DIR: own }, home, kit), { path: undefined, searched: [join(own, "scripts/ask.py")] });
	mkdirSync(join(own, "scripts"), { recursive: true });
	writeFileSync(join(own, "scripts/ask.py"), "");
	assert.equal(findAskScript({ HERDR_SKILL_DIR: own }, home, kit).path, join(own, "scripts/ask.py"));
	assert.deepEqual(findSkillScript("spawn.py", {}, home, kit).searched, [join(home, ".agents/skills/herdr/scripts/spawn.py"), join(kit, "spawn.py")]);
	assert.deepEqual(findSkillScript("spawn.py", { HERDR_SKILL_DIR: own }, home, kit), { path: undefined, searched: [join(own, "scripts/spawn.py")] });
	// A link from install.sh into the kit copy: the kit copy is the one place to look.
	const linked = join(root, "linked-home"), skill = join(root, "kit-skill");
	mkdirSync(join(skill, "scripts"), { recursive: true });
	fullMarkers(join(skill, "scripts"));
	writeFileSync(join(skill, "scripts/ask.py"), "");
	mkdirSync(join(linked, ".agents/skills"), { recursive: true });
	symlinkSync(skill, join(linked, ".agents/skills/herdr"));
	assert.deepEqual(findAskScript({}, linked, join(skill, "scripts")), { path: join(skill, "scripts/ask.py"), searched: [join(skill, "scripts/ask.py")] });
});

test("findSkillScript of a core kit takes its own copy alone, also with HERDR_SKILL_DIR; the full kit keeps its order", t => {
	// Defect: a skill folder of a full install, or of an older kit (no marker files, as the core), gave its spawn.py to the core kit; that script can start claude or agy.
	const root = realpathSync(mkdtempSync(join(tmpdir(), "herdr-watch-markers-")));
	t.after(() => rmSync(root, { recursive: true, force: true }));
	const home = join(root, "home"), core = join(root, "core"), full = join(root, "full/scripts"), legacy = join(root, "legacy/scripts");
	for (const dir of [core, full, legacy]) {
		mkdirSync(dir, { recursive: true });
		writeFileSync(join(dir, "spawn.py"), "");
	}
	fullMarkers(full);
	// The layout of an older kit: ~/.agents/skills/herdr links to its skill folder, which has no marker files.
	mkdirSync(join(home, ".agents/skills"), { recursive: true });
	symlinkSync(join(root, "legacy"), join(home, ".agents/skills/herdr"));
	for (const env of [{}, { HERDR_SKILL_DIR: join(root, "legacy") }, { HERDR_SKILL_DIR: join(root, "full") }]) {
		assert.equal(findSkillScript("spawn.py", env, home, core).path, join(core, "spawn.py"), JSON.stringify(env));
	}
	assert.equal(findSkillScript("spawn.py", {}, home, full).path, join(home, ".agents/skills/herdr/scripts/spawn.py"));
	assert.equal(findSkillScript("spawn.py", { HERDR_SKILL_DIR: join(root, "legacy") }, home, full).path, join(legacy, "spawn.py"));
});

const spawnTask = (root: string, reply: object, extra: object = {}) =>
	({ harness: "pi", role: "worker", model: "prov/model-a", thinking: "high", cwd: root, prompt: JSON.stringify(reply), ...extra });

test("herdr_spawn starts the pane with spawn.py, watches it, and returns the spawn facts and the task id", async t => {
	const f = fixture(t);
	const reply = "pane=w7:p3 agent=pi\n--- reply ---\nDone: the change\n";
	const before = Date.now();
	const result = await f.run("herdr_spawn", spawnTask(f.root, { sleep: 0.5, reply }, { label: "fix" }));
	assert.ok(Date.now() - before < 5000);
	assert.equal(result.isError, undefined);
	assert.equal(f.messages.length, 0);
	const close = `python3 ${join(f.skill, "scripts/close.py")} w7:p3`;
	const lines = result.content[0].text.split("\n");
	assert.equal(lines[0], "Started pane w7:p3 (proj-worker-1): harness pi, role worker, model prov/model-a (request), thinking high, placement new tab 'worker'.");
	assert.match(lines[1], /^Started watch w1 \(fix\) on pane w7:p3 \(pid \d+, timeout 1500s\)\.$/);
	assert.ok(lines.includes("Do not wait or poll: continue with other work."));
	assert.ok(lines.includes(`After you verify the result, close the pane: ${close}`));
	const { spawn, id, pane, name, pid, files } = result.details;
	assert.deepEqual([id, pane, name, typeof pid], ["w1", "w7:p3", "proj-worker-1", "number"]);
	assert.deepEqual(spawn, { name: "proj-worker-1", pane_id: "w7:p3", model: "prov/model-a", model_source: "request", thinking: "high", placement: "new tab 'worker'", status: "idle" });
	assert.deepEqual(f.spawnCalls(), [{ argv: ["--harness", "pi", "--role", "worker", "--model", "prov/model-a", "--thinking", "high", "--cwd", f.root], cwd: f.root }]);
	assert.match(await f.status(), /^w1  running  pane=w7:p3  name=proj-worker-1  label=fix  elapsed=\d+s  pid=\d+$/);
	await until(() => f.messages.length === 1, "the notification");
	assert.deepEqual(JSON.parse(readFileSync(`${files.prompt}.argv.json`, "utf8")), ["w7:p3", "--file", files.prompt, "--timeout", "1500", "--max-chars", "1000000"]);
	const { message } = f.messages[0];
	assert.equal(message.content, [
		"<herdr-task-notification>",
		"task: w1 (fix)",
		"pane: w7:p3 (proj-worker-1)",
		"status: reply",
		"exit: 0",
		`output file: ${files.stdout}`,
		`reply (first ${reply.length} characters):`,
		"pane=w7:p3 agent=pi\n--- reply ---\nDone: the change",
		`close: ${close}`,
		"</herdr-task-notification>",
	].join("\n"));
	assert.equal(message.details.name, "proj-worker-1");
	assert.deepEqual(f.notices, ["herdr-watch w1 (fix): pane w7:p3 (proj-worker-1) finished: reply (exit 0)"]);
	const theme = { fg: (_color: string, value: string) => value, bg: (_color: string, value: string) => value };
	const rendered = (f.renderers.get(CUSTOM_TYPE)(message, { expanded: false, outputPad: 0 }, theme).render(120) as string[]).map(line => line.trimEnd()).filter(Boolean);
	assert.match(rendered[0], /^herdr-watch w1 \(fix\) · pane w7:p3 \(proj-worker-1\) · reply · exit 0 · \d+s$/);
	assert.equal(rendered[1], "Done: the change");
});

test("the unattended description keeps shell decisions in auto mode", () => {
	const text = readFileSync(new URL("../extensions/herdr-watch/index.ts", import.meta.url), "utf8");
	const description = "claude write roles only: allow edits in advance; the auto mode still decides each shell command. "
		+ "Only when the user asks for an unattended worker. Default false.";
	const line = text.split("\n").find(line => line.trimStart().startsWith("unattended: Type."));
	assert.ok(line?.includes(`description: "${description}"`));
	assert.ok(!text.includes("all shell commands"));
});

test("herdr_spawn passes account, unattended, strict and extra_args to spawn.py, and the native arguments after --", async t => {
	const f = fixture(t);
	const result = await f.run("herdr_spawn", spawnTask(f.root, { reply: "ok" }, {
		harness: "claude", account: "2", model: "opus", thinking: undefined, unattended: true, strict: true, extra_args: ["--allowedTools", "Bash(git log:*)"],
	}));
	assert.match(result.content[0].text, /^Started pane w7:p3 \(proj-worker-1\): harness claude, role worker, model opus \(request\), thinking harness default, placement new tab 'worker'\.\n/);
	assert.deepEqual(f.spawnCalls().map(call => call.argv), [
		["--harness", "claude", "--role", "worker", "--account", "2", "--model", "opus", "--cwd", f.root, "--strict", "--unattended", "--", "--allowedTools", "Bash(git log:*)"],
	]);
	await until(() => f.messages.length === 1, "the notification");
	await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, {}, { extra_args: ["--unattended"] })), /--unattended is an option of spawn\.py, not a native argument\. Set unattended to true\./);
	assert.equal(f.spawnCalls().length, 1);
});

test("herdr_spawn reports agy_skip when spawn.py sets it", async t => {
	const f = fixture(t);
	writeFileSync(join(f.skill, "scripts/spawn-spec.json"), JSON.stringify({ agy_skip: true }));
	const result = await f.run("herdr_spawn", spawnTask(f.root, { reply: "ok" }, { harness: "agy", model: "gemini-4-neon-xhigh", thinking: undefined }));
	assert.equal(result.isError, undefined);
	assert.equal(result.details.spawn.agy_skip, true);
	assert.ok(result.content[0].text.includes("agy_skip: on (--dangerously-skip-permissions, session-only trustedWorkspaces)."));
	await until(() => f.messages.length === 1, "the notification");
});

test("herdr_spawn with no model passes the exit 2 of spawn.py through and starts no watch", async t => {
	const f = fixture(t);
	const result = await f.run("herdr_spawn", spawnTask(f.root, { reply: "ok" }, { model: undefined }));
	assert.equal(result.isError, true);
	assert.match(result.content[0].text, /^spawn\.py failed: exit 2 \(an input is not valid, nothing was started\)\. No watch was started\.\n/);
	assert.match(result.content[0].text, /\nerror: no model for the role worker and the harness pi\. Name one with --model <name>, or add it to models\.json\. No pane was started\.\n/);
	assert.ok(!f.spawnCalls()[0].argv.includes("--model"));
	assert.equal(f.messages.length, 0);
});

test("a failed start gives an error result with the exit code and the output tails, and starts no watch", async t => {
	const f = fixture(t);
	const bad = await f.run("herdr_spawn", spawnTask(f.root, { reply: "never" }, { thinking: "huge" }));
	assert.equal(bad.isError, true);
	const text = bad.content[0].text;
	assert.match(text, /^spawn\.py failed: exit 2 \(an input is not valid, nothing was started\)\. No watch was started\.\n/);
	assert.match(text, /\nstderr \(last \d+ characters\):\nerror: --thinking must be one of: off, minimal, low, medium, high, xhigh, max\n/);
	assert.match(text, /\nstdout \(last 0 characters\):\n\(empty\)$/);
	assert.doesNotMatch(text, /close:/);
	assert.deepEqual(bad.details, { spawn: null, exitCode: 2, signal: null, timedOut: false, aborted: false });

	f.spawnSpec({ exit: 1 });
	const failed = await f.run("herdr_spawn", spawnTask(f.root, { reply: "never" }));
	assert.equal(failed.isError, true);
	assert.equal(failed.content[0].text.split("\n")[0], `spawn.py failed: exit 1 (${contract.spawn.exit.failed.meaning}). No watch was started.`);
	assert.match(failed.content[0].text, /\nmodel: prov\/model-a \(from request\)\nerror: agent start failed and the new pane was closed: no agent\n/);

	f.spawnSpec({ exit: 4 });
	const blocked = await f.run("herdr_spawn", spawnTask(f.root, { reply: "never" }));
	const lines = blocked.content[0].text.split("\n");
	assert.equal(blocked.isError, true);
	assert.equal(lines[0], "spawn.py failed: exit 4 (the agent stopped at a startup question, the pane stays open). No watch was started.");
	assert.match(lines[1], /^The question is the screen text at the end of the stderr text below\. Show it to the user and wait for the decision\. When that text is empty, read the question with `last-reply.py w7:p3`/);
	assert.equal(lines[2], "pane: w7:p3 (proj-worker-1)");
	assert.match(lines[3], /^stderr \(last \d+ characters\):$/);
	assert.doesNotMatch(blocked.content[0].text, /close:/);
	assert.match(blocked.content[0].text, /\nstdout \(last \d+ characters\):\n\{"name": "proj-worker-1", "pane_id": "w7:p3".*"status": "blocked"\}$/);
	assert.equal(blocked.details.spawn.pane_id, "w7:p3");

	assert.equal(f.spawnCalls().length, 3);

	// Exit 5: the inputs differ from the role models in force.
	f.spawnSpec({ exit: 5 });
	const differs = await f.run("herdr_spawn", spawnTask(f.root, { reply: "never" }));
	assert.equal(differs.isError, true);
	assert.equal(differs.details.exitCode, 5);
	assert.equal(await f.status(), "No herdr watches in this session.");
	assert.deepEqual(readdirSync(f.tmp), []);
	await new Promise(done => setTimeout(done, 200));
	assert.equal(f.messages.length, 0);
});

test("a herdr_spawn notification has no close line after a timeout (124) or a blocked status (4)", async t => {
	const f = fixture(t);
	const exits = [124, 4, 3, 5, 6];
	for (const exit of exits) await f.run("herdr_spawn", spawnTask(f.root, { exit, reply: `exit ${exit}\n` }));
	await until(() => f.messages.length === exits.length, "five notifications");
	const byExit = Object.fromEntries(f.messages.map(sent => [sent.message.details.exitCode, sent.message.content as string]));
	assert.deepEqual(Object.keys(byExit).map(Number).sort((a, b) => a - b), [3, 4, 5, 6, 124]);
	const close = `\nclose: python3 ${join(f.skill, "scripts/close.py")} w7:p3\n</herdr-task-notification>`;
	for (const exit of [124, 4]) {
		assert.match(byExit[exit], /\npane: w7:p3 \(proj-worker-1\)\n/, `exit ${exit}`);
		assert.doesNotMatch(byExit[exit], /\nclose: /, `exit ${exit}`);
	}
	for (const exit of [3, 5, 6]) assert.ok(byExit[exit].endsWith(close), `exit ${exit}`);
});

test("herdr_spawn refuses the coordinator role and bad inputs before any process starts", async t => {
	const f = fixture(t);
	await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, {}, { role: "coordinator" })));
	await assert.rejects(f.run("herdr_spawn", spawnTask("relative/dir", {})), /cwd must be an absolute path/);
	await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, {}, { prompt_file: "task.md" })), /exactly one of prompt and prompt_file/);
	await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, {}, { timeout_seconds: 0 })), /timeout_seconds must be a whole number/);
	for (const script of ["spawn.py", "ask.py"]) rmSync(join(f.skill, "scripts", script));
	// The missing launcher and its missing companion each give their own path.
	await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, {})), (error: Error) => error.message.includes(join(f.skill, "scripts/spawn.py")));
	writeFileSync(join(f.skill, "scripts/spawn.py"), FAKE_SPAWN);
	await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, {})), (error: Error) => error.message.includes(join(f.skill, "scripts/ask.py")));
	assert.deepEqual(f.spawnCalls(), []);
	assert.deepEqual(readdirSync(f.tmp), []);
});

test("an abort while spawn.py runs stops it, and no watch starts", async t => {
	const f = fixture(t);
	f.spawnSpec({ sleep: 30 });
	const control = new AbortController();
	const before = Date.now();
	const pending = f.run("herdr_spawn", spawnTask(f.root, { reply: "never" }), control.signal);
	await until(() => f.spawnCalls().length === 1, "spawn.py runs");
	control.abort();
	const result = await pending;
	assert.ok(Date.now() - before < 10000);
	assert.equal(result.isError, true);
	assert.match(result.content[0].text, /^The tool call was stopped while spawn\.py ran\. No watch was started\.\nA new pane can be open without a task/);
	assert.equal(result.details.aborted, true);
	assert.equal(await f.status(), "No herdr watches in this session.");
	await assert.rejects(f.run("herdr_spawn", spawnTask(f.root, {}), control.signal), /stopped before spawn\.py started/);
	assert.equal(f.spawnCalls().length, 1);
});

test("a spawn.py that ignores SIGTERM gets SIGKILL after the grace time", async t => {
	const f = fixture(t);
	f.spawnSpec({ sleep: 30, ignore_term: true });
	const control = new AbortController();
	const pending = f.run("herdr_spawn", spawnTask(f.root, { reply: "never" }), control.signal);
	await until(() => f.spawnCalls().length === 1, "spawn.py runs");
	const before = Date.now();
	control.abort();
	const result = await pending;
	const waited = Date.now() - before;
	assert.ok(waited >= SPAWN_KILL_GRACE_MS - 100 && waited < SPAWN_KILL_GRACE_MS + 5000, `waited ${waited} ms`);
	assert.equal(result.isError, true);
	assert.deepEqual([result.details.aborted, result.details.exitCode, result.details.signal], [true, null, "SIGKILL"]);
	assert.equal(await f.status(), "No herdr watches in this session.");
});

test("lastJsonLine takes the last line that is a JSON object", () => {
	assert.deepEqual(lastJsonLine('{"a": 1}\nnoise\n{"b": 2}\n\n'), { b: 2 });
	assert.deepEqual(lastJsonLine('{"a": 1}\n[1, 2]\n{broken\n'), { a: 1 });
	assert.equal(lastJsonLine("no json"), undefined);
});

test("status lists running and done watches, and one watch with the tail of its output", async t => {
	const f = fixture(t);
	await f.start("pane-f", { sleep: 30 }, { label: "slow" });
	await f.start("pane-g", { reply: "the tail text\n" });
	await until(() => f.messages.length === 1, "the notification of w2");
	const lines = (await f.status()).split("\n");
	assert.equal(lines.length, 2);
	assert.match(lines[0], /^w1  running  pane=pane-f  label=slow  elapsed=\d+s  pid=\d+$/);
	assert.match(lines[1], /^w2  done  pane=pane-g  elapsed=\d+s  exit=0 \(reply\)$/);
	const one = await f.status("w2");
	assert.match(one, /^w2  done  pane=pane-g/);
	assert.match(one, /\noutput file: .*w2\/stdout\.txt\n/);
	assert.match(one, /\noutput tail \(last 2000 characters\):\nthe tail text$/);
	assert.match(await f.status("w1"), /no output yet/);
	const listed = (await f.run("herdr_watch_status", {})).details.watches;
	assert.deepEqual(listed.map((item: { id: string; state: string }) => [item.id, item.state]), [["w1", "running"], ["w2", "done"]]);
	await assert.rejects(f.status("w9"), /No watch with id w9/);
});

test("stop ends a running child, says that the pane keeps running, and sends no notification", async t => {
	const f = fixture(t);
	const { details } = await f.start("pane-h", { sleep: 30 });
	const stopped = await f.run("herdr_watch_stop", { id: "w1" });
	assert.match(stopped.content[0].text, /^Stopped watch w1\. No notification follows for it\. The pane pane-h keeps running/);
	await until(async () => /exit=signal SIGTERM \(killed by signal SIGTERM\)$/.test(await f.status()), "the child ends");
	assert.match(await f.status(), /^w1  stopped  pane=pane-h  elapsed=\d+s  exit=signal SIGTERM \(killed by signal SIGTERM\)$/);
	assert.throws(() => process.kill(details.pid, 0), /ESRCH/);
	assert.match((await f.run("herdr_watch_stop", { id: "w1" })).content[0].text, /is stopped already/);
	await assert.rejects(f.run("herdr_watch_stop", { id: "w5" }), /No watch with id w5/);
	await new Promise(done => setTimeout(done, 200));
	assert.equal(f.messages.length, 0);
});

test("stop ends the process group: ask.py and the grandchild that it waits on", async t => {
	const f = fixture(t);
	const file = join(f.root, "grandchild.pid");
	const { details } = await f.start("pane-k", { grandchild: file, sleep: 30 });
	const grandchild = await grandchildOf(t, file);
	assert.ok(alive(grandchild));
	await f.run("herdr_watch_stop", { id: "w1" });
	await until(() => !alive(details.pid) && !alive(grandchild), "ask.py and the grandchild end");
	await until(async () => /exit=signal SIGTERM/.test(await f.status()), "the watch ends");
	await new Promise(done => setTimeout(done, 200));
	assert.equal(f.messages.length, 0);
});

test("an external signal ends ask.py alone: the notification names the signal, and SIGTERM to its group ends the grandchild", async t => {
	const f = fixture(t);
	const file = join(f.root, "grandchild.pid");
	const { details } = await f.start("pane-s", { grandchild: file, sleep: 30 }, { label: "external" });
	const grandchild = await grandchildOf(t, file);
	process.kill(details.pid, "SIGKILL");
	await until(() => f.messages.length === 1, "the notification");
	const { content, details: sent } = f.messages[0].message;
	assert.match(content, /\nstatus: killed by signal SIGKILL\nexit: signal SIGKILL\n/);
	assert.deepEqual([sent.exitCode, sent.signal, sent.status], [null, "SIGKILL", "killed by signal SIGKILL"]);
	await until(() => !alive(grandchild), "the grandchild ends");
	assert.match(await f.status(), /^w1  done  pane=pane-s  label=external  elapsed=\d+s  exit=signal SIGKILL \(killed by signal SIGKILL\)$/);
});

test("the exit hook of the Node process stops each running watch with its grandchild", async t => {
	const f = fixture(t);
	const before = process.listeners("exit");
	const file = join(f.root, "grandchild.pid");
	const { details } = await f.start("pane-x", { grandchild: file, sleep: 30 });
	await f.start("pane-y", { sleep: 30 });
	const hooks = process.listeners("exit").filter(listener => !before.includes(listener));
	assert.equal(hooks.length, 1, "one hook for all watches");
	const grandchild = await grandchildOf(t, file);
	hooks[0](0);
	await until(() => !alive(details.pid) && !alive(grandchild), "ask.py and the grandchild end");
	// The hook only stops the processes; in this test the session goes on, so the ends arrive as notifications.
	await until(() => f.messages.length === 2, "two notifications");
	for (const sent of f.messages) assert.match(sent.message.content, /\nstatus: killed by signal SIGTERM\nexit: signal SIGTERM\n/);
});

test("session_shutdown stops the children, removes the exit hook, and runs twice without harm", async t => {
	const f = fixture(t);
	const { details } = await f.start("pane-i", { sleep: 30 });
	assert.equal(process.listenerCount("exit"), f.exitListeners + 1);
	await f.emit("session_shutdown");
	await f.emit("session_shutdown");
	assert.equal(process.listenerCount("exit"), f.exitListeners);
	await until(async () => /exit=signal SIGTERM/.test(await f.status()), "the child ends");
	assert.match(await f.status(), /^w1  stopped  /);
	assert.throws(() => process.kill(details.pid, 0), /ESRCH/);
	await assert.rejects(f.start("pane-i", {}), /The session shuts down/);
	await new Promise(done => setTimeout(done, 200));
	assert.equal(f.messages.length, 0);
});

test("the renderer shows one headline and the first reply line, and the whole notification when expanded", async t => {
	const f = fixture(t);
	await f.start("pane-j", { reply: "pane=pane-j agent=pi\n--- reply ---\nDone: three files\nsecond line\n" }, { label: "docs" });
	await until(() => f.messages.length === 1, "the notification");
	const message = f.messages[0].message;
	const theme = { fg: (_color: string, value: string) => value, bg: (_color: string, value: string) => value };
	const render = (expanded: boolean) => (f.renderers.get(CUSTOM_TYPE)(message, { expanded, outputPad: 0 }, theme).render(100) as string[])
		.map(line => line.trimEnd()).filter(Boolean);
	const collapsed = render(false);
	assert.equal(collapsed.length, 2);
	assert.match(collapsed[0], /^herdr-watch w1 \(docs\) · pane pane-j · reply · exit 0 · \d+s$/);
	assert.equal(collapsed[1], "Done: three files");
	const expanded = render(true).join("\n");
	assert.match(expanded, /<herdr-task-notification>/);
	assert.match(expanded, /second line/);
	assert.equal(firstReplyLine("no notification"), "");
});

test("/herdr-watch prints the list, and formatElapsed reads like a clock", async t => {
	const f = fixture(t);
	await f.commands.get("herdr-watch").handler("", f.ctx);
	await f.commands.get("herdr-watch").handler("w3", f.ctx);
	assert.deepEqual(f.notices, ["No herdr watches in this session.", "No watch with id w3.\nNo herdr watches in this session."]);
	assert.deepEqual([formatElapsed(0), formatElapsed(59_400), formatElapsed(133_000), formatElapsed(3_725_000)], ["0s", "59s", "2m 13s", "1h 2m"]);
});
