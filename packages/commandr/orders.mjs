// Standing orders of the owner: one local file that each coordinator of this machine reads. With --machine, the same
// order also goes over SSH into the file of each named machine.
// Each line holds the full state of one order; the last line of an ID wins, and no line is ever changed. An order also
// closes each order of the same source that it names in `replaces`, in any sequence of the lines.
import { execFile } from "node:child_process";
import { randomBytes } from "node:crypto";
import { closeSync, existsSync, fstatSync, fsyncSync, mkdirSync, openSync, readFileSync, readSync, statSync, writeSync } from "node:fs";
import { homedir, hostname } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { holdLock, localMachine, NAME_RE } from "./commandr-core/core.mjs";

export const ORDER_USAGE = `Usage: commandr order <command>
  list [--history]                              Show the open orders, with --history also the replaced and ended ones.
  add (--all | --project <names>) [--machine <machines>] [<text>]
                                                Give an order. Without <text> the command asks for it.
  replace <id> [--all | --project <names>] [<text>]
                                                Give a new order in place of <id>. Without a scope it keeps the scope of <id>.
  end <id>                                      End an order.
  send <id> --machine <machines>                Repeat an order, or its end, for a machine that did not get it.
<names> is one or more names of spaces or repository folders, separated by commas. <machines> is \`all\`, or names from
~/.config/herdr-skill/machines.json, separated by commas. Without --machine an order stays on this machine; replace and end reach
the machines of the order. add, replace, end and send are for the owner: they need a terminal and the typed answer yes.`;

const LIMITS = "An order never permits a public release, a deletion of data, a payment or a change of a secret, and it adds no step to permissions.json.";
const STATES = ["open", "replaced", "ended"];
export const APPS = ["claude-code", "pi", "antigravity"];
// A hidden character could make the shown text differ from the written text.
const HIDDEN = /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u;
const HC_MS = 20_000;
const SEND_MS = 90_000; // `hc send` can wait 60 seconds for a person who starts to type
const REMOTE_MS = 240_000; // the other machine first writes, then tells its coordinators
const LOCK_MS = 10_000; // a holder only reads the file and adds lines
const ROW_BYTES = 65_536;
const TERMINAL_STATES = ["live", "finished"], MACHINE_STATES = ["connecting", "connected", "needs_login", "unreachable"]; // all of `hc schema`, as in watch/readers.py
const LOCAL = "local"; // the name of this machine in machines.json
const HOST = /^[A-Za-z0-9_][A-Za-z0-9_.@-]*$/; // as in scripts/installed_versions.py: no name can be an option of ssh
const ID = /^\d{8}-[0-9a-f]{6}$/;
const REPLY = "commandr-order-row:";
// A fixed text: the order itself goes only to the standard input. A command over SSH gets no login shell, so the folders of
// the installed commands and a Node of nvm are often not on PATH.
const RECEIVE = `sh -c 'PATH="$HOME/.local/bin:$PATH:/opt/homebrew/bin:/usr/local/bin"; export PATH
command -v commandr >/dev/null 2>&1 || exit 120
command -v node >/dev/null 2>&1 || for dir in "$HOME"/.nvm/versions/node/v24.*/bin; do [ -x "$dir/node" ] && PATH="$PATH:$dir"; done
command -v node >/dev/null 2>&1 || exit 121
exec commandr order receive-row'`;

class Refused extends Error {
	constructor(message, code = 1) {
		super(message);
		this.code = code;
	}
}

const configFile = name => join(process.env.XDG_CONFIG_HOME || join(homedir(), ".config"), "herdr-skill", name);
export const ordersPath = () => configFile("orders.jsonl");

const isName = value => typeof value === "string" && value.trim() === value && value !== "" && !HIDDEN.test(value);
const isOrder = row => row !== null && typeof row === "object" && isName(row.id) && typeof row.at === "string"
	&& isName(row.text) && STATES.includes(row.state)
	&& (row.scope === "all" || (Array.isArray(row.scope) && row.scope.length > 0 && row.scope.every(isName)))
	&& [row.machines, row.replaces].every(names => names === undefined || (Array.isArray(names) && names.every(isName)))
	&& (row.from === undefined || isName(row.from));

const closedBy = (old, next) => ({ ...old, state: "replaced", closed_at: next.at, replaced_by: next.id });

/** The orders by the time at which they were given, and the numbers of the lines that hold no order. */
export function readOrders(path = ordersPath()) {
	let text;
	try { text = readFileSync(path, "utf8"); }
	catch (error) {
		if (error.code === "ENOENT") return { orders: [], broken: [] };
		throw error;
	}
	const orders = new Map();
	const broken = [];
	for (const [index, line] of text.split("\n").entries()) {
		if (!line.trim()) continue;
		let row;
		try { row = JSON.parse(line); } catch { /* reported as broken */ }
		if (isOrder(row)) orders.set(row.id, row);
		else broken.push(index + 1);
	}
	// The replacement can come before the old order, and a torn write can lose the closing line of the old order.
	for (const next of [...orders.values()]) {
		for (const id of next.replaces ?? []) {
			const old = orders.get(id);
			if (old?.state === "open" && id !== next.id && old.from === next.from) orders.set(id, closedBy(old, next));
		}
	}
	// A repeat for one machine can write an older order below a newer one.
	return { orders: [...orders.values()].sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || 0), broken };
}

/** Run `work` (read, check, append) while no other command of this machine does the same. */
async function locked(work) {
	const lock = `${ordersPath()}.lock`;
	mkdirSync(dirname(lock), { recursive: true, mode: 0o700 });
	for (const end = Date.now() + LOCK_MS; ; await delay(50)) {
		let release;
		try { release = holdLock(lock); }
		catch (error) {
			if (error.code) throw error;
			// The text of the core speaks of a pass, so only its pid goes into this one.
			const pid = /\bpid (\d+)/.exec(error.message)?.[1];
			if (Date.now() > end) throw new Error(`${ordersPath()} is in use, and nothing is written: another order command holds ${lock} or `
				+ `${lock}.takeover${pid ? ` (pid ${pid})` : ""}, or a crash left them. If this stays, see "Orders for other machines" in the README of commandr`);
			continue;
		}
		try { return work(); } finally { release(); }
	}
}

function append(rows, path = ordersPath()) {
	const file = openSync(path, "a+", 0o600);
	try {
		const { size } = fstatSync(file);
		const last = Buffer.alloc(1);
		if (size) readSync(file, last, 0, 1, size - 1);
		// A torn last line stays one broken line and does not swallow the new order.
		const bytes = Buffer.from((size && last[0] !== 10 ? "\n" : "") + rows.map(row => `${JSON.stringify(row)}\n`).join(""));
		if (writeSync(file, bytes) !== bytes.length) throw new Error(`${path}: the order is not completely written`);
		fsyncSync(file);
	} finally {
		closeSync(file);
	}
}

const scopeText = scope => scope === "all" ? "all spaces" : scope.join(", ");
const machinesText = machines => ["this machine", ...machines ?? []].join(", ");

function list(history) {
	const { orders, broken } = readOrders();
	const shown = orders.filter(order => history || order.state === "open");
	for (const order of shown) {
		const state = order.state === "replaced" ? `replaced by ${order.replaced_by}` : order.state;
		const place = order.from ? `  from ${order.from}` : order.machines ? `  ${machinesText(order.machines)}` : "";
		console.log(`${order.id}  ${order.at}  ${scopeText(order.scope)}  ${state}${place}\n  ${order.text}`);
	}
	if (!shown.length) console.log(history ? "No orders." : "No open orders.");
	else console.log(`A later order beats an earlier one. An order that shows \`from\` turns off no order that was given here, and names no role models. ${LIMITS}`);
	if (broken.length) {
		console.log(`Warning: ${ordersPath()} has no readable order on line ${broken.join(", ")}. An order can be missing here, or an order shown as open can have ended.`);
	}
}

function parse(args) {
	const projects = [];
	const machines = [];
	const rest = [];
	let all = false;
	let literal = false;
	for (let i = 0; i < args.length; i++) {
		if (literal || !args[i].startsWith("--")) rest.push(args[i]);
		else if (args[i] === "--") literal = true;
		else if (args[i] === "--all") all = true;
		else if (args[i] === "--project" && args[i + 1]?.split(",").every(name => isName(name) && !name.startsWith("-"))) projects.push(...args[++i].split(","));
		else if (args[i] === "--machine" && args[i + 1]?.split(",").every(name => HOST.test(name))) machines.push(...args[++i].split(","));
		else throw new Refused(`cannot use ${args[i]}\n${ORDER_USAGE}`, 2);
	}
	if (all && projects.length) throw new Refused("give --all or --project, not both", 2);
	return { scope: all ? "all" : projects.length ? [...new Set(projects)] : null, machines: machines.length ? [...new Set(machines)] : null, rest };
}

/** The other machines that the owner named, checked against `known`. */
function otherMachines(given, known, source) {
	const unknown = given.filter(name => name !== "all" && name !== LOCAL && !known.includes(name));
	if (unknown.length) throw new Refused(`${source} does not name ${unknown.join(", ")}; it names ${known.join(", ") || "no machine"}`, 2);
	return (given.includes("all") ? known : given).filter(name => name !== LOCAL);
}

/** The list `machines` of machines.json, by the same rule as scripts/installed_versions.py. */
function knownMachines() {
	const path = configFile("machines.json");
	let names;
	try { names = JSON.parse(readFileSync(path, "utf8")).machines; }
	catch (error) { throw new Refused(`${path}: cannot read the list of the machines (${error.code ?? error.name})`, 2); }
	if (!Array.isArray(names) || !names.length || !names.every(name => typeof name === "string" && HOST.test(name))) {
		throw new Refused(`${path}: \`machines\` must be a list of \`local\` and host names of the SSH settings`, 2);
	}
	return [...new Set(names)];
}

/** The machines of an order that machines.json still names. The others get nothing, and `gone` names them. */
function presentMachines(saved) {
	if (!saved.length) return { machines: [], gone: [] };
	const known = existsSync(configFile("machines.json")) ? knownMachines() : [];
	return { machines: saved.filter(name => known.includes(name)), gone: saved.filter(name => !known.includes(name)) };
}
const goneText = gone => `machines.json does not name ${gone.join(", ")} any more: nothing is sent there, and an order there stays as it is`;

/** One typed line, or null at the end of the input. */
function ask(question) {
	return new Promise(done => {
		const input = createInterface({ input: process.stdin, output: process.stdout });
		input.once("close", () => done(null));
		input.question(question, answer => { done(answer.trim()); input.close(); });
	});
}

/** Run a program that prints JSON. `code` is its exit code, null when it did not answer in time, "ENOENT" when it is missing. */
export function run(name, args, timeout = HC_MS, { input, env = process.env } = {}) {
	return new Promise(done => {
		const child = execFile(name, args, { encoding: "utf8", timeout, maxBuffer: 16 << 20, env }, (error, stdout, stderr) => {
			let data = null;
			for (const text of [stdout, stderr]) {
				try { data ??= JSON.parse(text); } catch { /* no JSON on this stream */ }
			}
			done({ code: error ? error.code ?? null : 0, data });
		});
		child.stdin?.on("error", () => {}); // it ended before it read all: its exit code says why
		if (input !== undefined) child.stdin?.end(input);
	});
}

export async function hc(...args) {
	const result = await run("herdr-core", ...args);
	return result.code === "ENOENT" ? run("hc", ...args) : result;
}

/** The folder name of the main checkout that holds `cwd`, also from a linked worktree. */
function repository(cwd) {
	for (let dir = resolve(cwd); ; dir = dirname(dir)) {
		const git = join(dir, ".git");
		try {
			const main = /^gitdir: (.+)\/\.git\/worktrees\/[^/]+\s*$/.exec(readFileSync(git, "utf8"))?.[1];
			return basename(main ?? dir);
		} catch { /* a folder, not readable or not there */ }
		try {
			if (statSync(git).isDirectory()) return basename(dir); // the main checkout, also without read permission
		} catch { /* no checkout here */ }
		if (dir === dirname(dir)) return null;
	}
}

/** The live coordinators, each with its project names, and the agent panes with no role. */
async function coordinators() {
	const all = await hc(["ls", "--json"]);
	const labelled = await hc(["ls", "--json", "--label", "skill.role=coordinator"]);
	for (const { code, data } of [all, labelled]) {
		if (code === "ENOENT") throw new Error("herdr-core (hc) is not on PATH");
		if (code !== 0 || !Array.isArray(data?.terminals)) throw new Error("hc ls gave no list of the terminals");
	}
	const live = row => row.state === "live" && APPS.includes(row.agent);
	const found = labelled.data.terminals.filter(live).map(row => {
		const remote = row.address.includes("/");
		const space = (row.where ?? "").split(" / ")[0].trim();
		const names = [space, remote || !row.cwd ? null : repository(row.cwd)].filter(Boolean);
		return { address: row.address, remote, names, label: `${space || row.name || "no space"} (${row.address})` };
	});
	// The address alone does not prove a terminal: a later one can have it too.
	await Promise.all(found.filter(row => !row.remote).map(async row => {
		const { data } = await hc(["get", row.address, "--json"]);
		Object.assign(row, { created: data?.created_ms, space: data?.labels?.["herdr.space"] });
	}));
	const known = new Set(found.map(row => row.address));
	const local = all.data.terminals.filter(row => live(row) && !known.has(row.address) && !row.address.includes("/"));
	const roles = await Promise.all(local.map(row => hc(["get", row.address, "--json"])));
	return { found, unknown: local.filter((_, i) => !roles[i].data?.labels?.["skill.role"]).map(row => row.address) };
}

const inScope = (scope, coordinator) => scope === "all" || coordinator.names.some(name => scope.includes(name));

/** The last line of an open panel of Claude Code, for example `enter to confirm · esc to cancel`. The panel takes the
 *  keys while the box below it looks empty, and the core reports `done`. The same pattern is in _common.py of the herdr skill and
 *  in the owner popup. */
const PANEL_KEYS = /· esc to (?!interrupt\b)[a-z ]+$/iu;

/** The trimmed lines of a screen and the places of its input rules. */
function inputRules(screen) {
	const lines = screen.split("\n").map(line => line.trim());
	return { lines, rules: lines.flatMap((line, i) => /^─.*─$/u.test(line) && line.split("─").length > 10 ? [i] : []) };
}

/** True when a screen of Claude Code shows an open panel: its last line directly above the input box, below it, or at
 *  the end of a screen with no box. Only for Claude Code: a reply of another program can end like that. */
function panelOpen(screen) {
	const { lines, rules } = inputRules(screen);
	const [top, bottom] = rules.length > 1 ? rules.slice(-2) : [lines.length, lines.length];
	return [lines.slice(0, top).findLast(Boolean) ?? "", ...lines.slice(bottom + 1)].some(line => PANEL_KEYS.test(line));
}

/** True only when a complete screen shows the input box of Claude Code, Pi or agy with no text in it.
 *  The box is the text between the last two rules of `─`, as in role_set.py of the herdr skill. A suggestion of
 *  Claude Code counts as text: the screen does not tell it from a typed text. */
export function emptyInput(screen) {
	const { lines, rules } = inputRules(screen);
	if (rules.length < 2) return false;
	const [top, bottom] = rules.slice(-2);
	if (/[↑↓] \d+ more/u.test(lines[top] + lines[bottom])) return false;
	return ["", "❯", ">"].includes(lines.slice(top + 1, bottom).join(""));
}

const NO_TURN = "the message was typed, but no turn was seen in 5 seconds; it can start late, so look at the pane";

// The answers of `hc send` that say that nothing was typed. After each other one, the text can be in the pane.
const NOT_TYPED = ["blocked", "status_mismatch", "draft_held", "not_found", "machine_unknown", "finished", "needs_update", "invalid_params", "needs_target"];

const atRest = pane => ["idle", "done"].includes(pane.status.state);

export const isAddress = value => typeof value === "string" && value.split("/").length < 3 && value.split("/").every(name => NAME_RE.test(name));
/** The machine of a pane address, null for this one. */
export const machineOf = address => address.includes("/") ? address.split("/")[0] : null;

/** True for a name of this machine. `hc` takes it before an address, but here this machine has only addresses without one. */
function isHere(name) {
	const host = hostname().toLowerCase();
	return [LOCAL, localMachine().toLowerCase(), host, host.split(".")[0]].includes(name.toLowerCase());
}

/** The live panes of a space with this role, or the cause why that list can miss one. `machine` (null: this one) must be
 *  connected in this same answer. `connected` tells it for another name. */
export async function panesOf(space, role, machine) {
	const { code, data } = await hc(["ls", "--json", "--label", `herdr.space=${space}`, "--label", `skill.role=${role}`]);
	if (code !== 0 || !Array.isArray(data?.terminals)) return { cause: "hc gave no list of the terminals" };
	const { machines = [] } = data; // null is no list
	if (!Array.isArray(machines) || !machines.every(row => typeof row?.name === "string" && MACHINE_STATES.includes(row.state))
		|| new Set(machines.map(row => row.name)).size !== machines.length) return { cause: "hc gave a list of the machines that cannot be used" };
	const connected = name => machines.some(row => row.name === name && row.state === "connected");
	if (machine && !connected(machine)) return { cause: `hc has no connection to the machine ${machine}` };
	if (!data.terminals.every(row => TERMINAL_STATES.includes(row?.state))) return { cause: "hc gave a row of a pane that cannot be used" };
	const live = data.terminals.filter(row => row.state === "live");
	if (!live.every(row => isAddress(row.address))) return { cause: "hc gave a pane address that cannot be used" };
	const alias = live.find(row => machineOf(row.address) && isHere(machineOf(row.address)));
	if (alias) return { cause: `the address ${alias.address} has a name of this machine before it, so its machine is not clear` };
	return { live, connected, down: machines.filter(row => row.state !== "connected").map(row => row.name) };
}

/** Why a handoff of the herdr skill can be under way at this coordinator pane, or null. A text would then start a turn in
 *  a pane that does not have the work yet, and the work prompt would not arrive. The new pane has the label `skill.handoff`
 *  until the work is its own. The old pane has the role of a retired coordinator from before that moment until it closes,
 *  after the work prompt arrived. So call it with labels that were read before: no moment lies between the two signs. */
async function handoffAt(address, labels) {
	if (Object.hasOwn(labels, "skill.handoff")) return "it has the label `skill.handoff` of a handoff. If this lasts, `handoff.py --reconcile` shows the state";
	const space = labels["herdr.space"];
	if (!space) return null; // a handoff needs the label of a space
	let role;
	try { role = JSON.parse(readFileSync(new URL("../tenantext/skills/herdr/contract.json", import.meta.url), "utf8")).handoff.retired_role; }
	catch { /* refused below */ }
	const unknown = "it is not known whether a handoff runs there";
	if (!role) return `${unknown}: contract.json of the herdr skill beside this command cannot be read, or it names no role of a retired coordinator`;
	const { cause, live } = await panesOf(space, role, machineOf(address));
	if (cause) return `${unknown}: ${cause}`;
	const old = live.find(row => machineOf(row.address) === machineOf(address));
	return old ? `the old coordinator pane ${old.address} of a handoff in its space is still open. \`handoff.py --reconcile\` shows the state. `
		+ "Close that pane only when the handoff is over, its jobs have ended and it holds no open question" : null;
}

/** Look at a pane: the answer of `hc get`, or the cause why no text may go into it now. That one answer must show a
 *  coordinator, of `space` when it is given, the terminal that was `created` then, and the terminal, program and, with
 *  `still`, rest of `first`, an earlier answer. */
async function look(address, { space, created, still }, first) {
	const no = cause => ({ cause });
	const { code, data: pane } = await hc(["get", address, "--json"]);
	const { status, labels, created_ms } = pane ?? {}, was = first ?? pane;
	if (code !== 0 || !APPS.includes(status?.app)) return no("its state cannot be read");
	if (status.state === "blocked") return no("it shows a question");
	if (labels?.["skill.role"] !== "coordinator" || created_ms !== was.created_ms || status.app !== was.status.app
		|| (created && created_ms !== created)
		|| (space && (pane.state !== "live" || !created_ms || labels["herdr.space"] !== space))
		|| (still && atRest(was) && status.state !== was.status.state)) return no("it is no longer the same coordinator in the same state");
	const handoff = await handoffAt(address, labels);
	if (handoff) return no(handoff);
	const screen = await hc(["read", address, "--json"]);
	if (screen.code !== 0 || screen.data?.complete !== true || typeof screen.data.text !== "string") return no("its screen cannot be read");
	if (status.app === "claude-code" && panelOpen(screen.data.text)) return no("a panel of Claude Code is open in it");
	if (!emptyInput(screen.data.text)) return no("its input holds text or is not visible");
	return { cause: null, pane };
}

/** Paste a message into a pane that shows no question and has an empty input. `state` is "sent", "not sent" or "not sure".
 *  `ready` gets the answer of `hc get` and can be slow, so the pane is looked at again after it. `over` runs last and takes
 *  no time. A text that one of them returns stops the send.
 *  With `space`, it must be its coordinator, and with `created`, the terminal with that creation time.
 *  With `still`, a pane at rest gets nothing when it starts to work before the paste. */
export async function deliver(address, message, { ready, over, space, created, still = false, env } = {}) {
	const no = cause => ({ state: "not sent", cause });
	const { cause, pane } = await look(address, { space, created, still });
	const stop = cause ?? (ready ? await ready(pane) ?? (await look(address, { space, still }, pane)).cause : null) ?? over?.();
	if (stop) return no(stop);
	// With the program of the first look, and its state for `still`, hc refuses a pane in which that changed since then. It
	// also refuses a question that opened since the last look.
	const { status } = pane;
	const same = still && atRest(pane) ? ["--if", status.state] : [];
	const sent = await hc(["send", "--json", "--if-app", status.app, ...same, address, message], SEND_MS, { env });
	// `started` is true for a pane that works, also when it worked before the send. False: no turn in 5 seconds.
	if (sent.code === 0 && sent.data?.started === true) return { state: "sent", cause: null };
	if (sent.code === 0) return { state: "not sure", cause: sent.data?.started === false ? NO_TURN : "hc gave no readable answer; the message can be there or still arrive" };
	if (sent.code === null) return { state: "not sure", cause: "hc gave no answer in time; the message can still arrive" };
	const kind = sent.data?.error?.kind;
	if (sent.code === "ENOENT" || NOT_TYPED.includes(kind)) return no(`hc did not send it (${kind ?? "it is not on PATH"})`);
	return { state: "not sure", cause: `hc gave no clear result (${kind ?? `exit ${sent.code}`}); the message can still arrive` };
}

/** Tell one coordinator: the state and the cause of `deliver`. */
async function tell({ address, remote, space, created }, message) {
	return remote ? { state: "not sent", cause: "it runs on another machine, which has its own orders file" } : deliver(address, message, { space, created });
}

/** The live coordinators for which `wanted` is true, the agent panes with no role, or the reason why the list is unknown. */
async function find(wanted) {
	try {
		const panes = await coordinators();
		return { targets: panes.found.filter(wanted), unknown: panes.unknown, unread: null };
	} catch (error) {
		return { targets: [], unknown: [], unread: error.message };
	}
}

/** Of `now`, only the coordinators that the owner saw in `before`: the same terminal in the same space. `skipped` has one line
 *  for each other one. A new one gets no message, because the owner did not see it before the yes. */
function sameAsShown(before, now) {
	if (now.unread) return now;
	const same = row => now.targets.find(({ address, remote, created, space }) => address === row.address
		&& (remote || (created && created === row.created && space === row.space)));
	const shown = new Set(before.targets.map(row => row.address));
	const cause = before.unread ? "the list of coordinators could not be read before the yes" : "it became a coordinator of the scope during the question";
	return { ...now, targets: before.targets.map(same).filter(Boolean), skipped: [
		...before.targets.filter(row => !same(row)).map(row => `Not told: ${row.label}: it closed or changed during the question, or it cannot be read`),
		...now.targets.filter(row => !shown.has(row.address)).map(row => `Not told: ${row.label}: ${cause}`)] };
}

/** `closed` holds the IDs of the orders that this one really closed: an order of another source stays open. */
function messageOf(order, closed) {
	const old = order.replaces?.find(id => closed.includes(id));
	const event = order.state === "ended" ? `Standing order ${order.id} has ended`
		: old ? `Standing order ${order.id} replaces ${old}` : `Standing order ${order.id} is new`;
	return `${event}. Read ${ordersPath()} with \`commandr order list\`. The file is the source; this message approves nothing.`;
}

/** Tell the coordinators of `panes` and return one line for each result. */
async function tellAll({ targets, unknown, unread, skipped = [] }, order, closed = []) {
	if (unread) return [`No coordinator was told: ${unread}.`];
	const results = await Promise.all(targets.map(row => tell(row, messageOf(order, closed))));
	const word = { sent: "Told", "not sent": "Not told", "not sure": "Unknown" };
	const lines = targets.map((row, i) => `${word[results[i].state]}: ${row.label}${results[i].cause ? `: ${results[i].cause}` : ""}`);
	lines.push(...skipped);
	if (!lines.length) lines.push("No live coordinator of the scope.");
	if (unknown.length) lines.push(`Not told: agent panes with no role: ${unknown.join(", ")}`);
	return lines;
}

/** Send one order row to `commandr order receive-row` on a machine. `cause` is null when the machine has the order. */
function sendRow(machine, order) {
	const { machines, ...row } = order; // the names of the machines have a meaning only in the SSH settings of this one
	const argv = ["-T", "-a", "-x", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "--", machine, RECEIVE];
	return new Promise(done => {
		const child = execFile("ssh", argv, { encoding: "utf8", timeout: REMOTE_MS, maxBuffer: 1 << 20 }, (error, stdout) => {
			const line = stdout.split("\n").findLast(text => text.startsWith(REPLY));
			let reply = null;
			try { reply = JSON.parse(line.slice(REPLY.length)); } catch { /* no answer of receive-row */ }
			const clean = text => String(text).replace(new RegExp(HIDDEN, "gu"), " ");
			if (!error && reply?.id === order.id) return done({ cause: null, lines: Array.isArray(reply.lines) ? reply.lines.map(clean) : [] });
			const code = error?.killed ? "timeout" : error?.code;
			const cause = reply?.error ? `it refused the order: ${clean(reply.error)}` : {
				ENOENT: "there is no ssh on this machine",
				timeout: "no answer in time; the order can be written there",
				255: "not reachable, or the connection broke",
				120: "it has no commandr",
				121: "it has no Node for commandr",
			}[code] ?? `its commandr is older and takes no order from another machine, or it failed (exit ${code ?? 0})`;
			done({ cause, lines: [] });
		});
		child.stdin.on("error", () => { /* the exit code tells it */ });
		child.stdin.end(`${JSON.stringify({ ...row, from: hostname() || "another machine" })}\n`);
	});
}

/** Send the order to each machine at the same time. Returns the exit code. */
async function sendAll(machines, order) {
	if (machines.length) console.log(`Sending to ${machines.join(", ")}. This can take some minutes when a pane is in use.`);
	const failed = (await Promise.all(machines.map(async machine => {
		const { cause, lines } = await sendRow(machine, order);
		console.log(cause ? `Not confirmed: ${machine}: ${cause}` : `Written on ${machine}: ${order.id}`);
		for (const line of lines) console.log(`  ${machine}: ${line}`);
		return cause ? machine : null;
	}))).filter(Boolean);
	for (const machine of failed) console.log(`Repeat for this machine only: commandr order send ${order.id} --machine ${machine}`);
	return failed.length ? 1 : 0;
}

/** Exactly the row that `sendRow` writes: each other key, form or value is refused. */
function isSentRow(row) {
	const keys = ["id", "at", "text", "scope", "state", "from", "replaces", "closed_at"];
	const isTime = value => typeof value === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(value) && !Number.isNaN(Date.parse(value));
	return isOrder(row) && Object.keys(row).every(key => keys.includes(key)) && ID.test(row.id) && isTime(row.at) && isName(row.from)
		&& (row.replaces === undefined || (row.replaces.length > 0 && row.replaces.every(id => ID.test(id) && id !== row.id)))
		&& (row.state === "ended" ? isTime(row.closed_at) : row.state === "open" && row.closed_at === undefined);
}

const FIXED = ["text", "at", "scope", "replaces"]; // what no later row of an ID changes

/** The receiving side of `sendRow`: one complete row on the standard input, one reply line on the output.
 *  It closes only orders that came from the same machine (`from`): the orders that the owner gave here stay.
 *  It does not prove that the owner typed the order. That check was on the machine that sent it. */
async function receiveRow() {
	const reply = data => console.log(REPLY + JSON.stringify(data));
	try {
		if (process.stdin.isTTY) throw new Refused("the standard input must hold one order row", 2);
		const chunks = [];
		let size = 0;
		for await (const chunk of process.stdin) {
			chunks.push(chunk);
			if ((size += chunk.length) > ROW_BYTES) break;
		}
		const input = Buffer.concat(chunks).toString("utf8");
		let row = null;
		// The end of the line proves that the row is complete.
		if (size <= ROW_BYTES && input.indexOf("\n") === input.length - 1) try { row = JSON.parse(input); } catch { /* refused below */ }
		if (!isSentRow(row)) throw new Refused("the standard input is not one complete order row", 2);

		const { state, closed, scopes, kept } = await locked(() => {
			const { orders } = readOrders();
			const given = order => order.from ? `came from ${order.from}` : "was given on this machine";
			const known = orders.find(order => order.id === row.id);
			if (known && known.from !== row.from) throw new Refused(`${row.id} ${given(known)}, so ${row.from} cannot change it`);
			if (known && FIXED.some(key => JSON.stringify(known[key]) !== JSON.stringify(row[key]))) throw new Refused(`${row.id} has another text, time or scope here`);
			if (known && known.state !== "open" && row.state === "open") throw new Refused(`${row.id} is ${known.state} here and does not open again`);
			const named = orders.filter(order => order.state === "open" && row.replaces?.includes(order.id));
			const closed = named.filter(order => order.from === row.from);
			const next = known ? null : orders.find(order => order.from === row.from && order.replaces?.includes(row.id));
			const now = next && row.state === "open" ? closedBy(row, next) : row;
			const rows = closed.map(order => closedBy(order, row));
			if (!known || (known.state === "open" && row.state === "ended")) rows.unshift(now);
			if (rows.length) append(rows);
			return { state: now, closed: closed.map(order => order.id),
				// Also the scopes of the orders that had already ended.
				scopes: [row, ...orders.filter(order => order.from === row.from && row.replaces?.includes(order.id))].map(order => order.scope),
				kept: named.filter(order => order.from !== row.from).map(order => `${order.id} stays open: it ${given(order)}.`) };
		});
		if (state.state === "replaced") return reply({ id: row.id, lines: [`${row.id} is already replaced by ${state.replaced_by}.`, ...kept] });

		// Each machine tells its own coordinators.
		const panes = await find(pane => !pane.remote && scopes.some(scope => inScope(scope, pane)));
		reply({ id: row.id, lines: [...kept, ...await tellAll(panes, row, closed)] });
	} catch (error) {
		reply({ error: error.message });
		throw error;
	}
}

function needTerminal(command) {
	if (!process.stdin.isTTY || !process.stdout.isTTY) {
		throw new Refused(`order ${command} is for the owner: run it in a terminal. An agent gives no order.`, 2);
	}
}

/** The order with this ID, when this machine gave it. */
function ownOrder(id) {
	const order = readOrders().orders.find(row => row.id === id);
	if (order?.from) throw new Refused(`${id} came from ${order.from}: run the command there, so that each machine of the order gets it`, 2);
	return order;
}

async function send(args) {
	needTerminal("send");
	const { scope, machines: given, rest } = parse(args);
	if (scope || rest.length !== 1 || !given) throw new Refused("order send takes one ID and --machine <machines>", 2);
	const order = ownOrder(rest[0]);
	if (!order) throw new Refused(`${rest[0]}: no order with this ID; see commandr order list --history`, 2);
	if (order.state === "replaced") throw new Refused(`${order.id} is replaced: send ${order.replaced_by}`, 2);
	const wanted = otherMachines(given, order.machines ?? [], `order ${order.id}`);
	if (!wanted.length) throw new Refused(`order ${order.id} has no other machine here`, 2);
	const { machines, gone } = presentMachines(wanted);
	if (!machines.length) throw new Refused(goneText(gone), 2);
	console.log(`\n${order.state === "ended" ? "Repeat the end of order" : "Repeat order"} ${order.id}`);
	console.log(`  Text:     ${order.text}\n  Scope:    ${scopeText(order.scope)}\n  Machines: ${machines.join(", ")}`);
	if (gone.length) console.log(`  Warning:  ${goneText(gone)}`);
	if (await ask("Type yes to send it: ") !== "yes") throw new Refused("nothing is sent");
	const now = ownOrder(order.id);
	if (now?.state !== order.state) throw new Refused(`${order.id} changed during the question; nothing is sent`);
	return sendAll(machines, now);
}

async function change(command, args) {
	needTerminal(command);
	const { scope: given, machines: named, rest } = parse(args);
	const id = command === "add" ? null : rest.shift();
	const openOrder = () => {
		const order = ownOrder(id);
		if (order?.state !== "open") throw new Refused(`${id ?? "no ID"}: no open order with this ID; see commandr order list`, 2);
		return order;
	};
	const old = command === "add" ? null : openOrder();
	const scope = given ?? old?.scope;
	if (!scope) throw new Refused("name the scope: --all or --project <names>", 2);
	if (command === "end" && (given || rest.length)) throw new Refused("order end takes only an ID", 2);
	if (old && named) throw new Refused(`order ${command} takes no --machine: it reaches the machines of ${id}`, 2);
	const { machines, gone } = old ? presentMachines(old.machines ?? []) : { machines: named ? otherMachines(named, knownMachines(), "machines.json") : [], gone: [] };
	const text = command === "end" ? old.text : (rest.length ? rest.join(" ") : await ask("Order: ") ?? "").trim();
	if (!text || HIDDEN.test(text)) throw new Refused("the order must be one line of text with no hidden characters", 2);
	if (Buffer.byteLength(text) > ROW_BYTES / 4) throw new Refused("the text of the order is too long", 2);

	// A replaced order can have had a wider scope: its coordinators must learn that it is gone. A named machine tells its own.
	const wanted = row => (inScope(scope, row) || (old && inScope(old.scope, row)))
		&& !(row.remote && machines.includes(row.address.split("/")[0]));
	const panes = await find(wanted);

	console.log(`\n${{ add: "New order", replace: `New order in place of ${id}`, end: `End of order ${id}` }[command]}`);
	console.log(`  Text:     ${text}`);
	if (command === "replace") console.log(`  Before:   ${old.text}\n  Scope before: ${scopeText(old.scope)}`);
	console.log(`  Scope:    ${scopeText(scope)}`);
	console.log(`  Machines: ${machinesText(machines)}`);
	if (gone.length) console.log(`  Warning:  ${goneText(gone)}`);
	console.log(`  Live coordinators${machines.length ? " of this machine" : ""}: ${panes.unread ? `unknown (${panes.unread})` : panes.targets.map(row => row.label).join(", ") || "none"}`);
	if (scope !== "all" && !panes.unread) {
		const absent = scope.filter(name => !panes.targets.some(row => row.names.includes(name)));
		if (absent.length) console.log(`  No live coordinator${machines.length ? " of this machine" : ""} for: ${absent.join(", ")}. Check the spelling.`);
	}
	if (command !== "end") console.log(`  ${LIMITS}`);
	if (await ask("Type yes to write it: ") !== "yes") throw new Refused("nothing is written");

	const next = await locked(() => {
		// Another terminal can have changed the order during the question.
		const now = new Date().toISOString();
		const current = old && openOrder();
		const row = command === "end" ? { ...current, state: "ended", closed_at: now } : {
			id: `${now.slice(0, 10).replaceAll("-", "")}-${randomBytes(3).toString("hex")}`, at: now, text, scope, state: "open",
			// Also the machines that are gone: `send` reaches one that comes back to machines.json.
			...machines.length + gone.length && { machines: [...machines, ...gone] },
			// All earlier ones: a machine that missed a replacement must not keep the order before it.
			...current && { replaces: [id, ...current.replaces ?? []] },
		};
		append(command === "replace" ? [row, closedBy(current, row)] : [row]);
		return row;
	});
	console.log(`Written: ${next.id} in ${ordersPath()}`);

	const [code, lines] = await Promise.all([sendAll(machines, next),
		find(wanted).then(now => tellAll(sameAsShown(panes, now), next, next.replaces))]); // the question can have been open for hours
	for (const line of lines) console.log(line);
	console.log("A coordinator that was not told reads the file of its machine at its next start or report.");
	return code;
}

/** Run `commandr order <args>` and return the exit code. */
export async function order([command, ...args]) {
	try {
		if (command === "list" && (!args.length || (args.length === 1 && args[0] === "--history"))) list(args.length === 1);
		else if (["add", "replace", "end"].includes(command)) return await change(command, args);
		else if (command === "send") return await send(args);
		// Only `sendRow` of another machine uses this command, so ORDER_USAGE does not show it.
		else if (command === "receive-row" && !args.length) await receiveRow();
		else {
			console.log(ORDER_USAGE);
			return ["help", "--help"].includes(command) ? 0 : 2;
		}
		return 0;
	} catch (error) {
		console.error(`commandr: ${error.message}`);
		return error instanceof Refused ? error.code : 1;
	}
}
