#!/usr/bin/env node
import { spawn, spawnSync } from "node:child_process";
import { accessSync, constants, lstatSync, readdirSync, statSync } from "node:fs";
import { constants as osConstants, homedir } from "node:os";
import { delimiter, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const NODE24 = /^24\.(\d+)\.(\d+)$/;
const USAGE = `Usage: commandr <command>
  doctor   Check the local installation and folders without writing.
  pass     Read the questions once and update the dry-run store.
  queue    List open questions from the store. With --json: machine, space, pane, class and time, with no text.
  status   Show the last pass and counts as JSON.
  export   Write what the commands know into files for other programs, one time.
  done     Add the record of a deliverable: what is better for the user, in your words.
  digest   Add one line of what Commandr changed.
  order    List the standing orders of the owner; the owner gives, replaces and ends them.
  tell     Give a request to the present Commandr, keep its answer, or list the requests. It carries no word of the owner.
  order-space
           Give one order of Commandr, not of the owner, to the coordinator of one space. It has an end and approves nothing.
  heavy    Run one heavy program at a time with a time limit, or show who runs.
  watch    Wait for the next event in the spaces of the Herdr app, print it and end. It only reads.
  fleet    Show the sizes of the sessions and the quota of each account, or wait for one. It only reads.
  copy     Keep dated copies of folders of another machine, show the newest one, or restore one.

Measure what Commandr would do (EVALUATION.md). None of these answers a question:
  dryrun [--state <dir>] [--interval <s>] [--once]
           Run passes with the judge in the foreground until you stop it. It calls the model that you set.
  dryrun-report [--state <dir>] [--rows]
           Show what the dry run found, beside your real answers in the session files. It calls no model.
  headstart
           Ask the model that you set which open questions have a part that an agent could start now.
  record pass | loop | compare
           Record open dialogs and your answers from the session files, and compare them with fixed rules. It calls no model.`;

// The files that `doctor` checks: the core, then the evaluation, which loads only for its own commands.
const FILES = [
	...["cli.mjs", "core.mjs", "jsonl.mjs", "place.mjs", "reader.mjs", "classify.mjs", "rules.mjs", "judge.mjs", "policy.md",
		"dryrun.mjs", "glide.mjs", "glide-call.mjs", "report.mjs", "headstart.mjs"].map((name) => `commandr-core/${name}`),
	"record/record.mjs", "record/reader.mjs", "orders.mjs", "tell.mjs",
	"watch/readers.py", "watch/watch.py", "watch/fleet.py", "heavy/heavy.py", "copy/daily_copy.py", "export/export.py", "export/records.py",
];
// It loads each Python part, which starts none of them, and reads its settings. Each line is `<part> ok|not set|<cause>`.
const PARTS = `import importlib, os, sys
sys.path[:0] = [os.path.join(sys.argv[1], name) for name in ("watch", "heavy", "copy", "export")]
for part, name in (("watch", "readers"), ("watch", "watch"), ("fleet", "fleet"), ("heavy", "heavy"), ("copy", "daily_copy"), ("export", "export")):
    try:
        found = importlib.import_module(name)
        if name in ("readers", "heavy", "daily_copy"):
            found.settings()
            print(part, "ok")
    except Exception as error:
        text = "not set" if type(error).__name__ == "NotSet" else " ".join(str(error).split())
        print(part, text or type(error).__name__)
`;

function fail(message) {
	console.error(`commandr: ${message.replace(/\p{Cc}+/gu, " ")}`);
	process.exitCode = 1;
}

function executable(path) {
	try {
		accessSync(path, constants.X_OK);
		return statSync(path).isFile();
	} catch {
		return false;
	}
}

function node24(path) {
	if (!path || !executable(path)) return null;
	const result = spawnSync(path, ["--version"], { encoding: "utf8", timeout: 5000, stdio: ["ignore", "pipe", "ignore"] });
	return result.status === 0 && result.stdout.startsWith("v") ? NODE24.exec(result.stdout.trim().slice(1)) : null;
}

// Match Walkr and servr without depending on either package: an explicit path alone, then PATH,
// then the newest Node 24 across the version managers and Homebrew. This process is already ruled out.
function findNode24() {
	const { COMMANDR_NODE, NVM_DIR, PATH } = process.env;
	if (COMMANDR_NODE) return node24(resolve(COMMANDR_NODE)) ? resolve(COMMANDR_NODE) : null;
	const first = (PATH || "").split(delimiter).filter(Boolean).map(dir => resolve(dir, "node")).find(executable);
	if (node24(first)) return first;
	const home = homedir();
	const roots = [NVM_DIR && join(NVM_DIR, "versions/node"), join(home, ".nvm/versions/node"),
		join(home, ".local/share/fnm/node-versions"), join(home, ".volta/tools/image/node"), join(home, ".asdf/installs/nodejs")];
	const paths = new Set();
	for (const root of roots) {
		if (!root) continue;
		let names;
		try { names = readdirSync(root); } catch { continue; }
		for (const name of names) {
			if (/^v?24\./.test(name)) paths.add(join(root, name, "bin/node"));
			if (name.startsWith("v24.")) paths.add(join(root, name, "installation/bin/node"));
		}
	}
	paths.add("/opt/homebrew/opt/node@24/bin/node");
	paths.add("/usr/local/opt/node@24/bin/node");
	const found = [];
	for (const path of paths) {
		const version = node24(path);
		if (version) found.push({ path, minor: Number(version[1]), patch: Number(version[2]) });
	}
	return found.sort((a, b) => b.minor - a.minor || b.patch - a.patch)[0]?.path;
}

async function restart() {
	// Limit both the version probes and the restart to one hop, even if a launcher points back here.
	const tried = process.env._COMMANDR_REEXEC;
	process.env._COMMANDR_REEXEC = "1";
	const node = !tried && findNode24();
	if (!node) return fail("need Node 24; set COMMANDR_NODE to the Node 24 executable");
	// A dry run and a recorder loop run until a signal. The signal must reach them, or they go on with no owner.
	const child = spawn(node, process.argv.slice(1), { stdio: "inherit" });
	for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(signal, () => child.kill(signal));
	await new Promise((done) => {
		child.once("error", (error) => {
			fail(`cannot start Node 24 (${error.code}); check COMMANDR_NODE`);
			done();
		});
		child.once("exit", (code, signal) => {
			process.exitCode = code ?? 128 + (osConstants.signals[signal] ?? 0);
			done();
		});
	});
}

// A missing input means no questions. A pass can create a missing store, but not through a broken link.
function folder(label, path, writable) {
	try {
		let dir = resolve(path);
		while (!lstatSync(dir, { throwIfNoEntry: false })) {
			if (!writable) {
				console.log(`${label}: ${path} missing (no questions)`);
				return;
			}
			dir = dirname(dir);
		}
		if (!statSync(dir).isDirectory()) throw new Error(`${dir} is not a directory`);
		const missing = dir !== resolve(path);
		accessSync(dir, constants.X_OK | (missing ? 0 : constants.R_OK) | (writable ? constants.W_OK : 0));
		console.log(`${label}: ${path} ${missing ? "missing (pass can create it)" : "ok"}`);
	} catch (error) {
		fail(`${label}: ${error.message}`);
	}
}

async function doctor() {
	// Check each file before loading the core. A missing import must not hide the other missing files.
	for (const file of FILES) {
		const url = new URL(file, import.meta.url);
		try {
			const info = statSync(url);
			if (!info.isFile() || !info.size) throw new Error("expected a nonempty file");
			accessSync(url, constants.R_OK);
			// Importing the CLI would dispatch a command. Check syntax without running it.
			if (file.endsWith(".mjs")) {
				const check = spawnSync(process.execPath, ["--check", fileURLToPath(url)], { stdio: "ignore" });
				if (check.error) throw check.error;
				if (check.status !== 0) throw new Error("Node syntax check failed");
			}
		} catch (error) {
			fail(`${file}: ${error.code === "ENOENT" ? "missing" : error.code || error.message}`);
		}
	}
	if (process.exitCode) return;
	const core = await import("./commandr-core/core.mjs");
	for (const name of ["pass", "queue", "status"]) {
		if (typeof core[name] !== "function") return fail(`core.mjs: missing ${name}`);
	}
	const { classifySettings, localMachine, otherMachines, stateRoot, Store } = core;
	const { defaultDir } = await import("./commandr-core/reader.mjs");
	console.log(`Node ${process.versions.node} and core files: ok`);
	const store = new Store(stateRoot());
	const damage = store.layoutDamage();
	for (const problem of damage) fail(`state: ${problem}`);
	if (!damage.length) folder("state", store.root, true);
	folder("questions", defaultDir(), false);
	const { error } = otherMachines();
	if (error) fail(`setting error: ${error}`);
	localMachine();
	classifySettings();
	// The settings of the evaluation. No request goes out: `doctor` does not say if a model answers.
	const { glideSettings } = await import("./commandr-core/glide.mjs");
	const judge = glideSettings();
	console.log(`judge of dryrun: ${judge.problem ? `none (${judge.problem}); each question that needs it is for you` : `${judge.origin} (not contacted)`}`);
	console.log(`model of headstart: ${process.env.COMMANDR_HEADSTART_URL?.trim() ? "set (not contacted)" : "none; headstart is off"}`);
	if (!damage.length) folder("record store", (await import("./record/record.mjs")).storeRoot(), true);
	await parts();
}

// Python and the settings of the parts: `watch`, `heavy`, `copy` and `tell`. No part starts.
async function parts() {
	const say = (part, text) => /^(?:ok|not set)$/.test(text) ? console.log(`settings of ${part}: ${text}`) : fail(`${part}: ${text}`);
	await giveStore();
	const found = spawnSync("/usr/bin/env", ["python3", "-B", "-c", PARTS, dirname(fileURLToPath(import.meta.url))], { encoding: "utf8", timeout: 20_000 });
	if (found.status !== 0) fail("python3 is missing on PATH or cannot start; heavy, watch, fleet, copy, export, done, digest and order-space need it");
	else for (const line of found.stdout.trim().split("\n")) say(line.split(" ", 1)[0], line.slice(line.indexOf(" ") + 1));
	const { settings, NotSet } = await import("./tell.mjs");
	try {
		settings();
		say("tell", "ok");
	} catch (error) {
		say("tell", error instanceof NotSet ? "not set" : error.message);
	}
}

// Python has the file lock that Node lacks. It takes the place of this process, so a signal reaches it directly.
const PYTHON = { heavy: "./heavy/heavy.py", watch: "./watch/watch.py", fleet: "./watch/fleet.py", copy: "./copy/daily_copy.py",
	export: "./export/export.py", done: "./export/records.py", digest: "./export/records.py" };

// The root of the store, or why it is refused, for `store` in watch/readers.py. A program that starts without it refuses.
// `place.mjs` also loads in a Node that cannot load the core.
async function giveStore() {
	const { checkedRoot, stateRoot } = await import("./commandr-core/place.mjs");
	delete process.env._COMMANDR_STORE;
	delete process.env._COMMANDR_REFUSED;
	try {
		process.env._COMMANDR_STORE = stateRoot();
		checkedRoot();
	} catch (error) {
		process.env._COMMANDR_REFUSED = error.message;
	}
}

async function python(command) {
	delete process.env._COMMANDR_REEXEC;
	await giveStore();
	const script = fileURLToPath(new URL(PYTHON[command], import.meta.url));
	const which = PYTHON[command].endsWith("records.py") ? [command] : []; // it writes for two commands
	process.execve("/usr/bin/env", ["env", "python3", "-B", script, ...which, ...process.argv.slice(3)], process.env);
}

const [command, ...args] = process.argv.slice(2);
const script = Object.hasOwn(PYTHON, command ?? "");
// `order`, `order-space`, `tell`, `record` and the Python commands read their own arguments, and `cli.mjs` refuses an unknown one of a core command.
// After `--`, the arguments of `heavy` belong to the command that it starts.
const help = !script && !["order", "order-space", "record", "tell"].includes(command) && (args.includes("--help") || args.includes("-h"));
try {
	// The rules use regular expression modifiers that Node 22 cannot parse.
	if (script && process.execve) {
		await python(command);
	} else if (!NODE24.test(process.versions.node)) {
		await restart();
	} else if (help) {
		console.log(USAGE);
	} else if (command === "doctor") {
		if (args.length) {
			fail(`doctor takes no argument, and nothing ran: ${args[0]}`);
			process.exitCode = 2;
		} else await doctor();
	} else if (["pass", "queue", "status", "dryrun", "dryrun-report", "headstart"].includes(command)) {
		delete process.env._COMMANDR_REEXEC;
		await import("./commandr-core/cli.mjs");
	} else if (command === "order") {
		const { order } = await import("./orders.mjs");
		process.exitCode = await order(args);
	} else if (command === "tell" || command === "order-space") {
		const { tell } = await import("./tell.mjs");
		process.exitCode = await tell(command, args);
	} else if (command === "record") {
		const { main } = await import("./record/record.mjs");
		await main(args);
	} else {
		console.log(USAGE);
		if (command !== undefined && command !== "help" && command !== "--help") process.exitCode = 2;
	}
} catch (error) {
	fail(error.message);
}
