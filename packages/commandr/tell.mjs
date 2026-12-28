// Texts to and from the one session that directs the coordinators: `commandr tell` gives a request to it, and
// `commandr order-space` gives its order to the coordinator of a space. Neither carries a word of the owner.
// Each send has a record in requests.json before it starts, and the record says "not sure" until a result is there. So a
// send that was cut off is never taken for a text that did not arrive, and no command sends an ID a second time. One send
// runs at a time (`requests.json.send`), from its first look at the pane until its result is in the record.
import { randomBytes } from "node:crypto";
import { closeSync, constants, fstatSync, fsyncSync, mkdirSync, openSync, readdirSync, readFileSync, unlinkSync } from "node:fs";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { holdLock, NAME_RE, ownStore, stateRoot } from "./commandr-core/core.mjs";
import { newerText } from "./commandr-core/jsonl.mjs";
import { APPS, deliver, hc, isAddress, machineOf, panesOf, run } from "./orders.mjs";

export const TELL_USAGE = `Usage: commandr tell --source window|bot|terminal [--looked <ID>] "<text>"
                                       Give a request to the present Commandr, and print its ID.
       commandr tell answer <ID> "<text>"   Keep the answer of Commandr to a request. It sends nothing.
       commandr tell list [--json]          Show the requests and the space orders: sent, not sent, not sure, answered.
--source says where the text comes from. It is no proof, and no source makes the text a word of the owner.
A send that is "not sure" can have arrived. Look at the terminal that the output names. The same text is refused until you
give --looked <ID>, which says that it did not arrive there. The text then goes out with a new ID.`;
export const SPACE_USAGE = `Usage: commandr order-space <space key> --goal "<text>" --until <time> --known <time> [--looked <ID>]
Commandr gives one order to the coordinator of one space. It chooses the work there and its order in time, and approves
nothing. This is not \`commandr order\`, which holds the standing orders of the owner.
--until   the time until which the order counts
--known   the time up to which Commandr has read this space. A text that came in there later stops the order.
--looked  you looked at the terminal of an earlier send that was "not sure", and it did not arrive there
A time has its date and its zone, for example 2026-01-31T23:30Z. \`commandr fleet\` shows the space keys.`;

const KIND = "commandr-requests";
const V = 1;
const KEEP_MS = 30 * 86_400_000;
const BOOK_MS = 14 * 86_400_000 - 3_600_000; // the duty book drops a closed text after 14 days
const TEXT_MAX = 4000;
const CLOCK_S = 5; // the most that the clock of another machine may differ
const LOCK_MS = 10_000;
const LEFT_MS = 300_000; // `hc` of a command that was killed can still paste. All steps of a send together are shorter.
const LOCAL = "local"; // this machine in the settings, as in those of `watch`. In the code it is null.
const SOURCES = ["window", "bot", "terminal"];
const ID = /^(?:request|space-order)-\d{8}-[0-9a-f]{8}$/;
const DUTY = "skills/herdr/scripts/duty.py"; // below the kit here, and below ~/.agents on another machine (install.sh)
const EXIT = { sent: 0, "not sent": 1, "not sure": 3 };

class Refused extends Error {}
export class NotSet extends Refused {}

const isObject = value => value !== null && typeof value === "object" && !Array.isArray(value);
const isTime = value => typeof value === "string" && !Number.isNaN(Date.parse(value)) && iso(Date.parse(value)) === value;
const isName = value => typeof value === "string" && NAME_RE.test(value);
const iso = ms => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");

/** A text on one line that can hold no tag of a harness, of hc or of the Herdr app, and no control or hidden character. */
export function plainText(text) {
	const line = text.toWellFormed().replace(/[\p{C}\p{Z}\s]+/gu, " ").trim()
		.replace(/[<＜﹤]/gu, "‹").replace(/[>＞﹥]/gu, "›").replace(/[[［]/gu, "(").replace(/[\]］]/gu, ")");
	if (!line) throw new Refused("the text is empty");
	if (line.length > TEXT_MAX) throw new Refused(`the text has ${line.length} characters, and ${TEXT_MAX} is the most: put it into a file and send the path`);
	return line;
}

/** Milliseconds of a text with the full date and a zone. */
function timeOf(name, text) {
	const parts = /^(\d{4}-\d\d-\d\d)T\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d)$/.exec(text ?? "");
	const day = parts && new Date(`${parts[1]}T00:00Z`);
	// Date.parse takes 31 February for a day in March.
	if (!parts || Number.isNaN(Date.parse(text)) || day.toISOString().slice(0, 10) !== parts[1]) {
		throw new Refused(`${name} needs a time with its date and zone, for example 2026-01-31T23:30Z`);
	}
	return Date.parse(text);
}

function parse(args, options) {
	const found = {}, rest = [];
	for (let i = 0; i < args.length; i++) {
		if (args[i] === "--") { rest.push(...args.slice(i + 1)); break; }
		if (!args[i].startsWith("--")) rest.push(args[i]);
		else if (options.includes(args[i]) && args[i + 1] !== undefined && !(args[i] in found)) found[args[i]] = args[++i];
		else throw new Refused(`cannot use ${args[i]}`);
	}
	return { found, rest };
}

// Settings and records

/** The value of a JSON file, or undefined when there is no file. */
function jsonFile(path) {
	let file;
	try {
		file = openSync(path, constants.O_RDONLY | constants.O_NONBLOCK);
		if (!fstatSync(file).isFile()) throw new Error("it is not a regular file");
		return JSON.parse(readFileSync(file, "utf8"));
	} catch (error) {
		if (error.code === "ENOENT") return undefined;
		throw new Error(`${path} cannot be read (${error.code ?? (error instanceof SyntaxError ? "it is not valid JSON" : error.message)})`);
	} finally { if (file !== undefined) closeSync(file); }
}

/** The space of Commandr and its machine. There is no default: a wrong place would get the texts of others. */
export function settings() {
	const path = join(stateRoot(), "settings.json");
	const given = jsonFile(path)?.tell;
	const example = `{"tell": {"space": "<space key>", "machine": "${LOCAL}"}}`;
	if (given === undefined) throw new NotSet(`${path} has no \`tell\`, so the space of Commandr is not known and nothing is sent. It needs ${example}; \`commandr fleet\` shows the keys`);
	const names = given !== null && typeof given === "object" ? Object.keys(given).sort().join() : "";
	if (names !== "machine,space" || ![given.space, given.machine].every(isName)) {
		throw new Refused(`${path}: cannot use \`tell\`, and nothing is sent. It takes exactly \`space\` and \`machine\`, for example ${example}`);
	}
	return { space: given.space, machine: given.machine === LOCAL ? null : given.machine };
}

const recordsPath = () => join(stateRoot(), "requests.json");

/** True for a row as `send` or `answer` writes it. A row with a part missing could hide a send that is "not sure". */
function isRow(row) {
	if (!isObject(row) || !ID.test(row.id) || row.kind !== (row.id.startsWith("request-") ? "tell" : "order-space")) return false;
	if (![row.at, row.state_at].every(isTime) || !(row.ended === null || isTime(row.ended))) return false;
	const answered = isObject(row.answer) && isTime(row.answer.at) && typeof row.answer.text === "string";
	if (answered ? row.state !== "answered" || row.kind !== "tell" : row.answer !== null || typeof row.state !== "string" || !Object.hasOwn(EXIT, row.state)) return false;
	if (["not sent", "not sure"].includes(row.state) ? typeof row.cause !== "string" : row.cause !== null) return false;
	// The answer to a request of another machine has nothing else.
	if (answered && [row.text, row.space, row.source, row.terminal].every(value => value === null)) return true;
	return typeof row.text === "string" && row.text !== "" && isName(row.space)
		&& (row.terminal === null ? row.state === "not sent" || answered : isAddress(row.terminal))
		&& (row.kind === "tell" ? SOURCES.includes(row.source) : row.source === null && isTime(row.until) && isTime(row.known));
}

function checked(data, name) {
	if (data?.kind === KIND && data.v > V) throw new Error(newerText(name, data.v, V));
	if (data?.kind !== KIND || data.v !== V || !isTime(data.written_at) || !Array.isArray(data.requests)) throw new Error(`${name} is no record of requests`);
	if (!data.requests.every(isRow) || new Set(data.requests.map(row => row.id)).size !== data.requests.length) throw new Error(`${name} has a damaged row`);
	return data.requests;
}

/** The store of the package, after its checks: the folder and these files are no links, and lie apart from the questions. */
const place = () => ownStore(["", ".lock", ".lock.takeover", ".send", ".send.takeover"].map(end => `requests.json${end}`));

/** The rows of the record and the time of its last write, null when there is no record yet. */
function load() {
	place();
	const data = jsonFile(recordsPath());
	return data === undefined ? { rows: [], written: null } : { rows: checked(data, recordsPath()), written: data.written_at };
}

/** Remove the temporary copies of a write that failed or was killed. Only a holder of the lock calls it. */
function dropCopies(root) {
	for (const name of readdirSync(root)) {
		if (/^requests\.json\.tmp\.\d+$/.test(name)) try { unlinkSync(join(root, name)); } catch { /* it stays */ }
	}
}

/** Change the records while no other command does. When `change` or the write fails, the file stays as it was. */
async function update(change) {
	const path = recordsPath(), lock = `${path}.lock`, store = place();
	mkdirSync(store.root, { recursive: true, mode: 0o700 });
	for (const end = Date.now() + LOCK_MS; ; await delay(50)) {
		let release;
		try { release = holdLock(lock); }
		catch (error) {
			if (error.code) throw error;
			if (Date.now() > end) throw new Error(`${path} is in use, and this change is not written: another command holds ${lock} or ${lock}.takeover, or a crash left them`);
			continue;
		}
		try {
			const now = Date.now();
			const rows = load().rows.filter(row => now - Date.parse(row.at) < KEEP_MS);
			change(rows);
			const data = { kind: KIND, v: V, written_at: iso(now), requests: rows };
			checked(data, "the new record"); // else the next command could not read it
			store.writeFile(path, `${JSON.stringify(data, null, 1)}\n`);
			const file = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW);
			try { fsyncSync(file); } finally { closeSync(file); }
			return;
		} finally {
			dropCopies(store.root);
			release();
		}
	}
}

// Sends

/** Only one send at a time: a second one could look at the pane, or answer for the first, while its text is on the way. */
function holdSend() {
	const lock = `${recordsPath()}.send`;
	mkdirSync(place().root, { recursive: true, mode: 0o700 });
	try { return holdLock(lock); }
	catch (error) {
		if (error.code) throw error;
		throw new Error(`a send runs, so nothing is sent. Try again later. Another command holds ${lock} or ${lock}.takeover, or a crash left them`);
	}
}

/** The one live coordinator of a space at this moment, on `machine` (null: this one, undefined: any). */
async function coordinatorOf(space, machine) {
	const { cause, live, connected, down } = await panesOf(space, "coordinator", machine);
	if (cause) return { cause };
	const found = live.filter(row => machine === undefined || machineOf(row.address) === machine);
	if (!found.length) return { cause: `no live coordinator of the space ${space} was found${machine === undefined && down.length ? `; not connected: ${down.join(", ")}` : ""}` };
	if (found.length > 1) return { cause: `the space ${space} has ${found.length} live coordinators, for example during a handoff` };
	const [{ address, agent }] = found, at = machineOf(address);
	if (!APPS.includes(agent)) return { cause: `no agent that this command knows runs in the coordinator pane ${address}` };
	return at && !connected(at) ? { cause: `hc has no connection to the machine ${at}` } : { address, machine: at };
}

/** Send one new text and keep its record. `messageOf` gets the ID, `ready` runs before the last look, `over` after it. */
async function send(order) {
	const release = holdSend();
	try { return await sendAlone(order); } finally { release(); }
}

async function sendAlone({ kind, text, space, machine, looked, more, messageOf, ready, over, still }) {
	const { address, cause, machine: at } = await coordinatorOf(space, machine);
	const now = Date.now();
	const row = { id: `${kind === "tell" ? "request" : "space-order"}-${iso(now).slice(0, 10).replaceAll("-", "")}-${randomBytes(4).toString("hex")}`,
		kind, at: iso(now), text, space, ...more, terminal: address ?? null, state: address ? "not sure" : "not sent",
		cause: cause ?? "the command ended before the result of the send was known", state_at: iso(now), ended: address ? null : iso(now), answer: null };
	await update(rows => {
		const same = one => one.state === "not sure" && one.kind === kind && one.space === space && one.text === text;
		if (looked) {
			const old = rows.find(one => one.id === looked);
			if (!old || !same(old)) throw new Refused(`${looked} is no send of this text to this space that is "not sure"`);
			const left = Date.parse(old.at) + LEFT_MS;
			if (!old.ended && now < left) throw new Refused(`the command of ${looked} was cut off, and its text can still arrive. Look at ${old.terminal} again after ${iso(left)}`);
			Object.assign(old, { state: "not sent", cause: "someone looked at the terminal, and it did not arrive", state_at: iso(now) });
		}
		const twin = rows.find(same);
		if (twin) throw new Refused(`nothing is sent: the same text can have arrived as ${twin.id}. Look at ${twin.terminal}. If it is not there, repeat this command with --looked ${twin.id}`);
		if (rows.some(one => one.id === row.id)) throw new Error(`the ID ${row.id} exists already, so nothing is sent. Repeat the command`);
		rows.push(row);
	});
	if (!address) return report(row);
	// hc marks a message only between two agent panes, and without its mark a text looks as if a person typed it. So the mark
	// is always this one, and hc does not learn the pane of the sender, or there would be two.
	const { HC_TERMINAL_ID: _, ...env } = process.env;
	const result = await deliver(address, `<hc from="commandr ${kind}">${messageOf(row.id, at)}</hc>`, { env, space, still, over, ready: async pane => {
		const stop = await ready?.(pane, address, at), now = await coordinatorOf(space, machine); // it also finds a second coordinator
		return stop ?? (now.address === address ? null : now.cause ?? `the coordinator of the space is now ${now.address}`);
	} });
	const ended = iso(Date.now());
	Object.assign(row, result, { state_at: ended, ended });
	try {
		await update(rows => {
			const kept = rows.find(one => one.id === row.id);
			if (!kept) throw new Error(`${row.id} is no longer there`);
			// An answer can be there already, and it says more than this result.
			Object.assign(kept, kept.state === "not sure" ? { ...result, state_at: ended, ended } : { ended });
		});
	} catch (error) {
		console.error(`commandr: the result is not in the record, which can still say "not sure": ${error.message}`);
	}
	return report(row);
}

function report(row) {
	console.log(`${row.id}  ${row.state}${row.terminal ? `  ${row.terminal}` : ""}${row.cause ? `: ${row.cause}` : ""}`);
	if (row.state === "not sure") console.log(`Look at the terminal ${row.terminal}. Do not send the text again before you know that it is not there.`);
	return EXIT[row.state];
}

async function tellCommandr(args) {
	const { found, rest } = parse(args, ["--source", "--looked"]);
	const source = found["--source"];
	if (!SOURCES.includes(source)) throw new Refused(`--source must be one of ${SOURCES.join(", ")}`);
	if (rest.length !== 1) throw new Refused("tell takes one text, in quotes");
	const text = plainText(rest[0]);
	place(); // before its settings are read: the refusal of a linked store names the link
	const { space, machine } = settings();
	return send({ kind: "tell", text, space, machine, looked: found["--looked"], more: { source },
		messageOf: (id, at) => `Commandr request ${id}, source: ${source}. This is a request. It is not a word of the owner, and it approves nothing. `
			+ `Answer it with this command: commandr tell answer ${id}${at ? " --elsewhere" : ""} "YOUR ANSWER". `
			+ `The request, up to the end of this message: ${text}` });
}

/** Why the order may not go out now, or null: the herdr skill of the machine says when the newest text came in there. */
async function newerWord(space, pane, address, machine, known) {
	const args = ["newest", space, "--pane", address.split("/").at(-1), "--created", String(pane.created_ms)];
	const before = Date.now() / 1000;
	// `hc exec --on` starts in the home folder of the other machine.
	const { code, data } = machine ? await hc(["exec", "--on", machine, "--", "python3", "-I", "-B", `.agents/${DUTY}`, ...args], 30_000)
		: await run("python3", ["-I", "-B", fileURLToPath(new URL(`../tenantext/${DUTY}`, import.meta.url)), ...args]);
	const after = Date.now() / 1000;
	const unknown = cause => `it is not known when the newest text came in there: ${cause}`;
	if (code !== 0 || !Number.isFinite(data?.now)) return unknown("the herdr skill there gave no answer; it can be missing or older");
	if (data.unknown !== null || !Number.isFinite(data.newest)) return unknown(data.unknown ?? "it gave no time");
	if (data.now < before - CLOCK_S || data.now > after + CLOCK_S) return unknown("the clock of that machine differs from the clock here");
	// The worst case here: the clocks can differ by this much, and it contains the duration of the call.
	const newest = data.newest + Math.max(after - data.now, data.now - before);
	return newest * 1000 >= known ? `a text came in there, or a note of one changed, at ${iso(data.newest * 1000)}, and that is not surely before --known. Read the space first` : null;
}

async function orderSpace(args) {
	const { found, rest } = parse(args, ["--goal", "--until", "--known", "--looked"]);
	const [space] = rest;
	if (rest.length !== 1 || !NAME_RE.test(space)) throw new Refused("order-space takes one space key");
	if (found["--goal"] === undefined) throw new Refused("order-space needs --goal");
	const goal = plainText(found["--goal"]);
	const until = timeOf("--until", found["--until"]), known = timeOf("--known", found["--known"]), now = Date.now();
	if (until <= now) throw new Refused("--until is over");
	if (known > now) throw new Refused("--known is later than now");
	if (now - known > BOOK_MS) throw new Refused("--known is too old: a duty book keeps a closed text for 14 days only");
	return send({ kind: "order-space", text: goal, space, looked: found["--looked"], still: true,
		more: { source: null, until: iso(until), known: iso(known) },
		ready: (pane, address, machine) => newerWord(space, pane, address, machine, known),
		over: () => Date.now() >= until ? "the time of --until is over" : null,
		messageOf: id => `Commandr space order ${id}, given ${iso(now)}, counts until ${iso(until)}. It is an order of Commandr, not a word of the owner and no standing order. `
			+ "It approves nothing: no push, deploy, restart, deletion, cost, secret or public step. "
			+ "Only a word of the owner that is still in force and conflicts with this order stops it, also an open standing order or a word from before a handoff. Between two words of the owner, the later one wins. "
			+ "Check this now, and again when you start the work. "
			+ "If you refuse the order, answer one time, with the cause. If you accept it, answer now, and a second time when the work is done. "
			+ `Use this command for each answer: commandr tell --source terminal "${id}: YOUR ANSWER". `
			+ "At the end time, start nothing new for this order: finish the running step, then give the second answer. "
			+ "Before a handoff, write this order with its ID and its end time into the handoff file while it is open. "
			+ `The goal, up to the end of this message: ${goal}` });
}

async function answer(args) {
	const elsewhere = args.includes("--elsewhere");
	const { rest: [id, given, ...more] } = parse(args.filter(arg => arg !== "--elsewhere"), []);
	if (!ID.test(id ?? "") || !id.startsWith("request-") || given === undefined || more.length) throw new Refused("tell answer takes the ID of a request and one text, in quotes");
	const text = plainText(given), at = iso(Date.now());
	await update(rows => {
		let row = rows.find(one => one.id === id);
		if (!row && !elsewhere) throw new Refused(`no request ${id} on this machine. When it came from another machine, add --elsewhere`);
		if (row?.answer) throw new Refused(`${id} has an answer already`);
		if (!row) rows.push(row = { id, kind: "tell", at, text: null, space: null, source: null, terminal: null, ended: null });
		Object.assign(row, { state: "answered", cause: null, state_at: at, answer: { at, text } });
	});
	console.log(`${id}  answered`);
	return 0;
}

/** The requests of this machine. An answer is on the machine to which the request went. */
async function list(json) {
	const { rows, written } = load(), notes = [], dark = {};
	const waiting = rows.filter(row => row.kind === "tell" && !row.answer && row.state !== "not sent" && machineOf(row.terminal));
	await Promise.all([...new Set(waiting.map(row => machineOf(row.terminal)))].map(async machine => {
		// A fixed text: it finds a store that the core of that machine knows by its environment.
		const { code, data } = await hc(["exec", "--on", machine, "--", "sh", "-c", 'cat "${COMMANDR_STATE_ROOT:-$HOME/.local/state/commandr}/requests.json"']);
		try {
			if (code !== 0) throw new Error("no record of requests could be read there");
			const there = new Map(checked(data, "the record there").map(row => [row.id, row.answer]));
			for (const row of waiting) {
				const answer = machineOf(row.terminal) === machine && there.get(row.id);
				if (answer) Object.assign(row, { state: "answered", cause: null, state_at: answer.at, answer });
			}
		} catch (error) {
			dark[machine] = code === null ? "no answer in time" : code !== 0 ? "failed" : "wrong form"; // as in CAUSES of watch/readers.py
			notes.push(`answers on ${machine} are not known: ${error.message}`);
		}
	}));
	notes.sort();
	// `answer_unknown` says why nobody knows here whether there is an answer. That to a space order comes as a request.
	const why = row => row.kind !== "tell" ? "not supported" : waiting.includes(row) && !row.answer ? dark[machineOf(row.terminal)] ?? null : null;
	if (json) console.log(JSON.stringify({ v: V, written_at: written, requests: rows.map(row => ({ ...row, answer_unknown: why(row) })), notes }));
	else {
		for (const row of rows) {
			console.log(`${row.id}  ${row.at}  ${row.kind === "tell" ? `source ${row.source ?? "unknown"}` : `space ${row.space}, until ${row.until}`}  ${row.state}`
				+ `${row.terminal ? `  ${row.terminal}` : ""}${row.cause ? `: ${row.cause}` : ""}\n  ${row.text ?? "(the text is on the machine that sent it)"}`
				+ (row.answer ? `\n  Answer ${row.answer.at}: ${row.answer.text}` : ""));
		}
		if (!rows.length) console.log("No requests.");
		for (const note of notes) console.log(`Unknown: ${note}`);
	}
	return 0;
}

/** Run `commandr tell` or `commandr order-space` and return the exit code. */
export async function tell(command, args) {
	const usage = command === "tell" ? TELL_USAGE : SPACE_USAGE;
	try {
		if (["help", "--help", "-h"].includes(args[0]) && args.length === 1) {
			console.log(usage);
			return 0;
		}
		if (command === "order-space") return await orderSpace(args);
		if (args[0] === "answer") return await answer(args.slice(1));
		if (args[0] === "list" && (args.length === 1 || (args.length === 2 && args[1] === "--json"))) return await list(args.length === 2);
		return await tellCommandr(args);
	} catch (error) {
		console.error(`commandr: ${error.message}`);
		if (error instanceof Refused) console.error(`See \`commandr ${command} --help\`.`);
		return error instanceof Refused ? 2 : 1;
	}
}
