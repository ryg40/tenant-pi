#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import { accessSync, constants, lstatSync, readdirSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { delimiter, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const NODE24 = /^24\.(\d+)\.(\d+)$/;
const USAGE = `Usage: commandr <command>
  doctor   Check the local installation and folders without writing.
  pass     Read the questions once and update the dry-run store.
  queue    List open questions from the store.
  status   Show the last pass and counts as JSON.`;

// Commands of the source repository. Their modules stay out of the kit (SOURCE.md).
const REFUSED = ["dryrun", "dryrun-report", "report", "headstart"];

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

function restart() {
	// Limit both the version probes and the restart to one hop, even if a launcher points back here.
	const tried = process.env._COMMANDR_REEXEC;
	process.env._COMMANDR_REEXEC = "1";
	const node = !tried && findNode24();
	if (!node) return fail("need Node 24; set COMMANDR_NODE to the Node 24 executable");
	const result = spawnSync(node, process.argv.slice(1), { stdio: "inherit" });
	if (result.error) return fail(`cannot start Node 24 (${result.error.code}); check COMMANDR_NODE`);
	process.exitCode = result.status ?? 1;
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
	for (const file of ["cli.mjs", "core.mjs", "jsonl.mjs", "reader.mjs", "classify.mjs", "rules.mjs", "judge.mjs", "policy.md"]) {
		const url = new URL(`./commandr-core/${file}`, import.meta.url);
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
}

const command = process.argv[2];
try {
	// The rules use regular expression modifiers that Node 22 cannot parse.
	if (!NODE24.test(process.versions.node)) {
		restart();
	} else if (command === "doctor") {
		await doctor();
	} else if (["pass", "queue", "status"].includes(command)) {
		delete process.env._COMMANDR_REEXEC;
		await import("./commandr-core/cli.mjs");
	} else if (REFUSED.includes(command)) {
		fail(`the kit does not include the command ${command}; use doctor, pass, queue or status`);
		process.exitCode = 2;
	} else {
		console.log(USAGE);
		if (command !== undefined && command !== "help" && command !== "--help") process.exitCode = 2;
	}
} catch (error) {
	fail(error.message);
}
