// Commandr core, dry-run form: intake of the Herdr app question records, the own store, the queue and the
// status. It sends nothing. The one send function (`send`) knows only the mode `dry-run`.
import { createHash } from "node:crypto";
import { spawnSync } from "node:child_process";
import {
	chmodSync, closeSync, constants, existsSync, fchmodSync, fstatSync, linkSync, lstatSync, mkdirSync, openSync,
	readdirSync, readFileSync, renameSync, statSync, unlinkSync, writeFileSync,
} from "node:fs";
import { hostname } from "node:os";
import { basename, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { classify, CODE_LINES } from "./classify.mjs";
import { appendText, FORMAT, FormatStop, isNewer, newerLine, newerRecord, newerText } from "./jsonl.mjs";
import { checkedRoot, pathDamage, placeDamage, stateRoot } from "./place.mjs";
import { defaultDir, MAX_BYTES, readFolder } from "./reader.mjs";
import { GROUP } from "./rules.mjs";

// The format of a question file and of `staged.json`. Version 2: the key of a question holds the record id. Each other
// store file has its own newest format (`FORMAT`).
export const VERSION = 2;
const READER = fileURLToPath(new URL("./reader.mjs", import.meta.url));
// A machine name and a pane address become arguments of `hc`: they must not start with `-`. A machine name goes into
// each key, so it has the length bound of a pane address.
export const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
// The rule of the two writers (`TERMINAL_ID_RE` of permission-request.py, `TERM_RE` of pi-requests.js).
const TERMINAL_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const ID_RE = /^q_[0-9a-f]{16}$/;
const RECOMMENDED_RE = /\(recommended\)\s*$/i;
// The bounds of a stored question: a text field (a record file of the reader has at most `MAX_BYTES`) and the options.
const MAX_FIELD = MAX_BYTES;
const MAX_OPTIONS = 16;
// The largest store file that a read accepts.
const MAX_STORE_BYTES = 4 * MAX_BYTES;

// The text of a value of an injected function or of a thrown error, at most `n` characters. It never throws.
function textOf(v, n = 160) {
	try {
		const m = v?.message ?? v;
		return (typeof m === "string" ? m : String(m)).slice(0, n);
	} catch {
		return "a value with no text form";
	}
}

// The text of a regular file of at most `max` bytes, and the stat of the open file. The open does not block on a FIFO,
// and the type and the size come from the open file. Each other path throws (`ENOENT` for no file).
function readRegular(path, max) {
	const fd = openSync(path, constants.O_RDONLY | constants.O_NONBLOCK);
	try {
		const st = fstatSync(fd, { bigint: true });
		if (!st.isFile()) throw new Error("not a regular file");
		if (Number(st.size) > max) throw new Error("file too large");
		return { text: readFileSync(fd, "utf8"), st };
	} finally {
		closeSync(fd);
	}
}

export { stateRoot };

// ---- settings ----------------------------------------------------------------------------

/** The name of this machine: `COMMANDR_MACHINE`, else the first part of the host name. A bad name throws. */
export function localMachine(env = process.env) {
	const v = String(env.COMMANDR_MACHINE ?? "").trim() || hostname().split(".")[0];
	if (!NAME_RE.test(v)) throw new Error(`bad name of this machine: ${JSON.stringify(v.slice(0, 40))} (COMMANDR_MACHINE or the host name)`);
	return v;
}

/**
 * The other machines (the `hc` names for `--on`): `COMMANDR_MACHINES` (a comma list), else `machines` of
 * `settings.json` in the state root, else none. It never throws: a broken setting gives the good names and
 * an error text (`error`, else null).
 */
export function otherMachines(env = process.env, root = stateRoot(env)) {
	const list = String(env.COMMANDR_MACHINES ?? "").trim();
	let names;
	if (list) names = list.split(",").map((s) => s.trim()).filter(Boolean);
	else {
		// The guarded read of a store file: a FIFO or another file type is a setting error, and it blocks no command.
		try {
			names = JSON.parse(readRegular(join(root, "settings.json"), MAX_STORE_BYTES).text)?.machines ?? [];
		} catch (err) {
			if (err?.code !== "ENOENT") return { names: [], error: `settings.json: ${textOf(err, 120)}` };
			names = [];
		}
		if (!Array.isArray(names)) return { names: [], error: "settings.json: machines must be a list" };
	}
	const bad = names.filter((n) => typeof n !== "string" || !NAME_RE.test(n));
	const good = names.filter((n) => typeof n === "string" && NAME_RE.test(n));
	// A bad entry that is no text shows by its type only, so the error text never serializes a nested value.
	const show = (n) => (typeof n === "string" ? JSON.stringify(n.slice(0, 40)) : `(${n === null ? "null" : Array.isArray(n) ? "a list" : typeof n})`);
	return { names: [...new Set(good)], error: bad.length ? `bad machine name: ${bad.slice(0, 5).map(show).join(", ")}`.slice(0, 160) : null };
}

// The space of the dry run. No space record exists yet: with `joined` each space counts as joined in the mode `goal`,
// with no grant and no private remote; with `off` the pass stores no answer.
export const DRY_SPACES = Object.freeze(["joined", "off"]);
const JOINED_SPACE = Object.freeze({ mode: "goal", text: "", grants: Object.freeze([]), privateRemotes: Object.freeze([]) });

/**
 * The settings of the classify step: `COMMANDR_DRY_SPACES` (`joined`, the default, or `off`) and `COMMANDR_CODE_LINE`
 * (a value of `CODE_LINES`, default `veto`). An empty value is the default. Each other value throws: it is an error of
 * the command, not a silent default. `spaces` is the value of `COMMANDR_DRY_SPACES`, and `space` the space that it gives.
 */
export function classifySettings(env = process.env) {
	const pick = (name, list, fallback) => {
		const v = String(env[name] ?? "").trim() || fallback;
		if (!list.includes(v)) throw new Error(`${name} must be one of ${list.join(", ")}, not ${JSON.stringify(v).slice(0, 40)}`);
		return v;
	};
	const spaces = pick("COMMANDR_DRY_SPACES", DRY_SPACES, "joined");
	return { spaces, space: spaces === "joined" ? JOINED_SPACE : null, codeLine: pick("COMMANDR_CODE_LINE", CODE_LINES, "veto") };
}

/**
 * Each setting of a command, read with no throw: `pass`, `queue` and `status` show the same errors (`error`, else null).
 * `stop` is true when the pass cannot run: a bad name of this machine (it goes into each key) or a bad classify setting.
 * A bad name of another machine stops no pass. `machines` is the list that a pass reads, this machine first.
 */
export function settingState(env, root) {
	const errors = [];
	const get = (f) => {
		try {
			return f();
		} catch (err) {
			errors.push(textOf(err));
			return null;
		}
	};
	const local = get(() => localMachine(env)), dry = get(() => classifySettings(env));
	const other = otherMachines(env, root);
	if (other.error) errors.push(other.error);
	const machines = local === null ? [] : [local, ...other.names.filter((m) => m !== local)];
	return { local, dry, other, machines, error: errors.join("; ") || null, stop: local === null || dry === null };
}

// ---- the runner --------------------------------------------------------------------------

/**
 * The default runner: one program call with no shell. Returns `{ status, stdout, stderr, error }`.
 * The core uses it only for read-only calls: `hc exec --on <m> ... node` (the reader), `hc ls` and `hc get`.
 * The program gets the environment of this process without `GLIDE_API_KEY`: only the child of the judge needs the key.
 */
export function defaultRunner(argv, { input, timeoutMs = 60_000 } = {}) {
	const { GLIDE_API_KEY: _key, ...env } = process.env;
	const r = spawnSync(argv[0], argv.slice(1), { input, env, encoding: "utf8", timeout: timeoutMs, maxBuffer: 64 * 1024 * 1024 });
	return { status: r.status, stdout: r.stdout ?? "", stderr: r.stderr ?? "", error: r.error ? String(r.error.code || r.error.message) : null };
}

// A runner that throws counts as a failed call.
function safeRun(runner, argv, opts) {
	try {
		return runner(argv, opts);
	} catch (err) {
		return { status: null, stdout: "", stderr: "", error: textOf(err) || "runner error" };
	}
}

/** The text that runs the reader on another machine from standard input. `now` is the time of the clock there. */
export function remoteScript() {
	return `${readFileSync(READER, "utf8")}\nprocess.stdout.write(JSON.stringify({ ...readFolder(defaultDir()), now: Date.now() }) + "\\n");\n`;
}

// The output of a reader, checked. Only `ok: true` with a list of entries is a seen machine; each other
// output is a failed machine with an error text. An item that is not an object with a string `name` is
// dropped and counted in `badItems`.
function checkRead(out) {
	if (!out || typeof out !== "object" || out.ok !== true) {
		const error = typeof out?.error === "string" && out.error.trim() ? out.error.trim() : "reader output without ok: true";
		return { ok: false, error: error.slice(0, 160), entries: [], badItems: 0 };
	}
	if (!Array.isArray(out.entries)) return { ok: false, error: "reader output without an entries list", entries: [], badItems: 0 };
	const entries = out.entries.filter((e) => e !== null && typeof e === "object" && typeof e.name === "string");
	return { ok: true, error: null, entries, badItems: out.entries.length - entries.length };
}

// The most that the clock of another machine may differ, as for `order-space`.
const CLOCK_MS = 5_000;
// What a pass says of the clock of a machine, beside null for a good one. Both are in CAUSES of `watch/readers.py`.
const CLOCKS = Object.freeze(["the clocks differ", "no time"]);

// Reads the request folder of one machine. This machine: in this process. Another machine: one runner call. `at` is the
// time there, because the times in its records come from its clock, and `clock` says why the times there are not sure.
function readMachine(machine, local, runner, env, now) {
	const before = now();
	if (machine === local) return { ...checkRead(readFolder(defaultDir(env))), at: before, clock: null };
	const r = safeRun(runner, ["hc", "exec", "--on", machine, "--timeout", "60", "-i", "--", "node", "--input-type=module", "-"],
		{ input: remoteScript(), timeoutMs: 90_000 });
	let out;
	try {
		if (!r || r.error || r.status !== 0) {
			return { ok: false, error: textOf(r?.error || `exit ${textOf(r?.status, 20)}: ${textOf(r?.stderr ?? "").trim()}`), entries: [], badItems: 0 };
		}
		out = JSON.parse(String(r.stdout ?? "").trim().split("\n").pop());
	} catch (err) {
		return { ok: false, error: `bad reader output: ${textOf(err, 120)}`, entries: [], badItems: 0 };
	}
	const there = Number.isFinite(out?.now) ? out.now : null;
	const clock = there === null ? "no time" : there < before - CLOCK_MS || there > now() + CLOCK_MS ? "the clocks differ" : null;
	return { ...checkRead(out), at: there ?? before, clock };
}

// The panes that the host `hc` knows, by address (a remote pane is `<machine>/<address>`).
// One `hc ls`, then one `hc get` per new address. A failed call gives no pane: the space stays null.
function paneLookup(runner) {
	const cache = new Map();
	return (address) => {
		if (cache.has(address)) return cache.get(address);
		let pane = null;
		const r = safeRun(runner, ["hc", "get", "--json", address], { timeoutMs: 10_000 });
		try {
			if (r && !r.error && r.status === 0) {
				const g = JSON.parse(r.stdout);
				const labels = g?.labels ?? {};
				const where = isText(labels.where) ? labels.where : null;
				pane = {
					space: isText(labels["herdr.space"]) ? labels["herdr.space"] : null,
					spaceName: where ? where.split(" / ")[0] : null,
					live: g?.state === undefined || g?.state === null || g?.state === "live",
				};
			}
		} catch { /* no pane */ }
		cache.set(address, pane);
		return pane;
	};
}

// ---- records to questions ------------------------------------------------------------------

const str = (v) => (typeof v === "string" ? v : null);
const isText = (v) => typeof v === "string" && v.length <= MAX_FIELD;
const plainObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

// A text field of a record: a string, or null or no field for none (the writers write null for no header and no
// description). Each other type makes the record bad: code does not turn a wrong type into a fact.
function recordText(v, what) {
	if (v === undefined || v === null) return "";
	if (typeof v !== "string") throw new Error(`${what} is not a string`);
	return v;
}

/**
 * The questions of one Herdr record text, or throws for a broken record. A record of kind `question`
 * (a dialog of Claude Code or Pi) gives one question per question of the dialog. A record of kind
 * `permission` (a card) gives one question. The types of the record come first: a field of a wrong type makes the
 * record bad, so `multi_select: "true"` never becomes `false`.
 */
export function questionsOf(text, machine, nowMs) {
	if (typeof text !== "string" || text.length > MAX_BYTES) throw new Error("not a record text, or too large");
	const rec = JSON.parse(text);
	if (!plainObject(rec) || rec.v !== 1 || rec.type !== "request.open") throw new Error("not a request record");
	const id = str(rec.id), session = str(rec.session), terminal = str(rec.terminal), created = str(rec.created_at);
	if (!id || !session || !terminal || !created || !Number.isFinite(Date.parse(created))) throw new Error("missing identity fields");
	if (!TERMINAL_RE.test(terminal)) throw new Error("bad terminal");
	const expires = Date.parse(str(rec.expires_at) ?? "");
	if (rec.status === "pending" && !Number.isFinite(expires)) throw new Error("pending record without a valid expires_at");
	const state = rec.status === "closed" ? "closed"
		: rec.status === "pending" ? (expires > nowMs ? "open" : "lost")
		: null;
	if (!state) throw new Error("unknown status");
	const base = { machine, pane: terminal, session, harness: recordText(rec.agent, "agent") || "claude", askedAt: created, state, record: id };
	if (rec.kind === "question") {
		const call = str(rec.tool_call_id);
		if (!call || !Array.isArray(rec.questions) || rec.questions.length === 0) throw new Error("bad question list");
		return rec.questions.map((q, index) => {
			if (!plainObject(q) || !Array.isArray(q.options) || q.options.length > MAX_OPTIONS) throw new Error("bad question");
			if (typeof q.question !== "string") throw new Error("question is not a string");
			// The writers spell the flag `multi_select`. Each spelling that the record holds must be a boolean, and two
			// spellings must agree: a conflict makes the record bad, so code never picks one of them.
			const flags = ["multi_select", "multiSelect"].filter((k) => Object.hasOwn(q, k)).map((k) => q[k]);
			if (!flags.length || flags.some((f) => typeof f !== "boolean" || f !== flags[0])) throw new Error("multi_select is not one boolean");
			const multi = flags[0];
			const options = q.options.map((o) => {
				if (!plainObject(o) || typeof o.label !== "string") throw new Error("bad option");
				return { label: o.label, description: recordText(o.description, "description") };
			});
			const rec1 = options.find((o) => RECOMMENDED_RE.test(o.label));
			return {
				...base, source: "dialog", call, index,
				header: recordText(q.header, "header"), question: q.question, options,
				recommended: rec1 ? rec1.label : null, multiSelect: multi,
			};
		});
	}
	if (rec.kind === "permission") {
		return [{
			...base, source: "card", call: id, index: 0,
			header: recordText(rec.tool, "tool"), question: recordText(rec.arg, "arg"), options: [], recommended: null, multiSelect: false,
		}];
	}
	throw new Error("unknown kind");
}

/** The stable id of a question from its key (machine, session, call id, index, record id). */
export function questionId(key) {
	return `q_${createHash("sha256").update(JSON.stringify(key)).digest("hex").slice(0, 16)}`;
}

// ---- the store -----------------------------------------------------------------------------

const QFILE_RE = /^q_[0-9a-f]{16}\.json$/;
// A copy that the pass made of a bad store file: `<name>.bad`, then `<name>.bad.2`, `<name>.bad.3` and so on.
const QBAD_RE = /^q_[0-9a-f]{16}\.json\.bad(?:\.\d+)?$/;
const MACHINES_BAD_RE = /^(?:machines|staged)\.json\.bad(?:\.\d+)?$/;
const STATES = Object.freeze(["open", "closed", "lost"]);
const ANSWERS = Object.freeze(["take", "hold", "owner"]);
const BY = Object.freeze(["code", "votes", "doubt"]);

const textOrNull = (v) => v === null || isText(v);
const isCount = (v) => Number.isSafeInteger(v) && v >= 0;
const keep = (v, ok) => (ok(v) ? v : null);

// A stored `wouldAnswer` on its known fields, or null: a value of another form counts as no answer.
function storedWould(w) {
	if (!plainObject(w) || !ANSWERS.includes(w.answer) || !textOrNull(w.class) || ![1, 2, 3, null].includes(w.group)
		|| !BY.includes(w.by) || !textOrNull(w.label) || !CODE_LINES.includes(w.codeLine) || !isText(w.at)) return null;
	return { answer: w.answer, class: w.class, group: w.group, by: w.by, label: w.label, codeLine: w.codeLine, at: w.at };
}

// A stored question on its known fields with the right types and bounded sizes, or null (a bad store file). Each read
// of a question file uses it, so the pass, `queue` and `status` read no unknown field and no wrong type, and a rewrite
// holds no unknown field. The id must be the hash of the key, and the key must name the machine, the session, the call
// id and the record of the question. `unread` is true while the last read of its record failed; each value other than
// `false`, also no field, counts as true, so a question gets doubt until a good read of its record.
function storedQuestion(o, name) {
	if (!plainObject(o) || o.v !== VERSION || typeof o.id !== "string" || !ID_RE.test(o.id) || `${o.id}.json` !== name) return null;
	const k = o.key;
	if (!Array.isArray(k) || k.length !== 5 || !k.every((x, i) => (i === 3 ? isCount(x) : isText(x))) || questionId(k) !== o.id
		|| o.machine !== k[0] || o.session !== k[1] || o.call !== k[2] || o.record !== k[4]) return null;
	if (!textOrNull(o.space) || !textOrNull(o.spaceName) || !isText(o.pane) || !isText(o.harness)
		|| (o.source !== "dialog" && o.source !== "card") || !isText(o.header) || !isText(o.question)
		|| !Array.isArray(o.options) || o.options.length > MAX_OPTIONS
		|| !o.options.every((x) => plainObject(x) && isText(x.label) && isText(x.description))
		|| !textOrNull(o.recommended) || typeof o.multiSelect !== "boolean" || !isText(o.askedAt) || !Number.isFinite(Date.parse(o.askedAt))
		|| !STATES.includes(o.state) || !isText(o.firstSeen) || !isText(o.lastSeen)) return null;
	return {
		v: o.v, id: o.id, key: [...k], machine: o.machine, space: o.space, spaceName: o.spaceName, pane: o.pane,
		harness: o.harness, session: o.session, source: o.source, call: o.call, header: o.header,
		question: o.question, options: o.options.map((x) => ({ label: x.label, description: x.description })),
		recommended: o.recommended, multiSelect: o.multiSelect, askedAt: o.askedAt, state: o.state,
		wouldAnswer: storedWould(o.wouldAnswer), unread: o.unread !== false, record: o.record, firstSeen: o.firstSeen, lastSeen: o.lastSeen,
	};
}

// The text of a question file when its own reader takes it back whole (the size bound, `storedQuestion`, the answer),
// else null. What the pass writes, its own reader must accept.
function questionText(q) {
	try {
		const text = `${JSON.stringify(q, null, 1)}\n`;
		const back = Buffer.byteLength(text) <= MAX_STORE_BYTES ? storedQuestion(JSON.parse(text), `${q.id}.json`) : null;
		return back && (back.wouldAnswer !== null || q.wouldAnswer === null) ? text : null;
	} catch {
		return null;
	}
}

// The stored machines on their known fields. An entry whose name is no machine name, or that is no object, is left out;
// a field of a wrong type is null.
function storedMachines(o) {
	if (!plainObject(o)) return null;
	const out = {};
	for (const [m, s] of Object.entries(o)) {
		if (!NAME_RE.test(m) || !plainObject(s)) continue;
		out[m] = { lastSeen: keep(s.lastSeen, isText), lastTry: keep(s.lastTry, isText), error: keep(s.error, isText),
			files: keep(s.files, isCount), bad: keep(s.bad, isCount) };
	}
	return out;
}

// `staged.json` on its known fields, or null: the writes of one change, each a question file with the journal lines of
// its change (`Store.commit`).
function storedStaged(o) {
	if (!plainObject(o) || o.v !== VERSION || !Array.isArray(o.writes) || !o.writes.length) return null;
	const writes = [];
	for (const w of o.writes) {
		const q = plainObject(w) && plainObject(w.q) ? storedQuestion(w.q, `${w.q.id}.json`) : null;
		if (!q || !Array.isArray(w.lines) || !w.lines.every((l) => typeof l === "string" && !/[\r\n]/.test(l) && journalEntry(l))) return null;
		writes.push({ q, lines: [...w.lines] });
	}
	return { writes };
}

// The stop text for a newer format in the text of `staged.json`, else null: first its own format, then each question and
// each journal line in it, because `Store.replay` writes them into the store. A broken text has no such part.
function newerStaged(text, name) {
	const v = newerRecord(text, VERSION);
	if (v !== null) return newerText(name, v, VERSION);
	let writes;
	try { writes = JSON.parse(text)?.writes; } catch { /* `replay` moves it away */ }
	for (const w of Array.isArray(writes) ? writes : []) {
		if (isNewer(w?.q, VERSION)) return newerText(`a question in ${name}`, w.q.v, VERSION);
		for (const l of Array.isArray(w?.lines) ? w.lines : []) {
			const n = typeof l === "string" ? newerLine(l, FORMAT) : null;
			if (n !== null) return newerText(`a journal line in ${name}`, n);
		}
	}
	return null;
}

// A journal line text that is an object with an `event` text.
function journalEntry(text) {
	try {
		const o = JSON.parse(text);
		return plainObject(o) && typeof o.event === "string";
	} catch {
		return false;
	}
}

// A `pass` line of the journal on its known fields.
function storedPass(l) {
	const machines = Array.isArray(l.machines) ? l.machines.filter(plainObject)
		.map((m) => ({ machine: keep(m.machine, isText), ok: m.ok === true, files: keep(m.files, isCount), bad: keep(m.bad, isCount),
			// A pass of an older commandr did not look at the clocks. Its first row is the machine that it ran on, with one clock.
			clock: m.clock === null || (m.clock === undefined && m === l.machines[0]) ? null : CLOCKS.includes(m.clock) ? m.clock : "no time" })) : [];
	return { at: keep(l.at, isText), bad: keep(l.bad, isCount) ?? 0, badStore: keep(l.badStore, isCount) ?? 0, machines,
		settingError: keep(l.settingError, isText) };
}

/**
 * The own store. A store file that cannot be read or parsed, or that fails its check, stops no command: it is skipped
 * and listed in `badFiles`. With `repair: true` (only the pass, under the lock) the file is renamed to a new copy
 * (`<name>.bad`, else `<name>.bad.2`, `<name>.bad.3`, ...) and journaled, so no later write and no later repair goes over
 * it. A store path of a wrong type, a link, and a store path that this user cannot read and write, is damage (`damage`):
 * `queue` and `status` show it, and the pass writes nothing. `input` is the input folder of this machine (`defaultDir`):
 * the state root must lie apart from it (`placeDamage`).
 */
export class Store {
	constructor(root, { repair = false, input = defaultDir() } = {}) {
		// One spelling for each check and each use (`stateRoot`), also for a caller that gives its own root.
		this.root = resolve(root);
		this.input = input;
		this.qdir = join(this.root, "questions");
		this.journalFile = join(this.root, "journal.jsonl");
		this.stagedFile = join(this.root, "staged.json");
		this.machinesFile = join(this.root, "machines.json");
		this.lockFile = join(this.root, "pass.lock");
		this.dryRunLock = join(this.root, "dryrun.lock");
		this.repair = repair;
		this.badFiles = [];
		this.damage = [];
		this.listed = false; // true after `all` listed the questions
	}

	rel(path) {
		return path === this.root ? "the state root" : path.slice(this.root.length + 1);
	}

	// One damage text, one time.
	harm(text) {
		if (!this.damage.includes(text)) this.damage.push(text);
	}

	// The damage of one store path (`pathDamage`), added to `damage`; true when there is damage.
	checkPath(path, folder, append = false) {
		const text = pathDamage(path, this.rel(path), folder, append);
		if (text !== null) this.harm(text);
		return text !== null;
	}

	// The damage of the store paths that a pass writes: the root (a folder), and in it `questions` (a folder),
	// `journal.jsonl`, `staged.json`, `pass.lock` and its takeover file (regular files). No path is a link, and
	// `journal.jsonl` has one name. It changes nothing.
	pathDamage() {
		if (!this.checkPath(this.root, true)) {
			this.checkPath(this.qdir, true);
			this.checkPath(this.journalFile, false, true);
			this.checkPath(this.stagedFile, false);
			this.checkPath(this.lockFile, false);
			this.checkPath(`${this.lockFile}.takeover`, false);
		}
		return this.damage;
	}

	// The damage of the place of the root (`placeDamage`), added to `damage`; true when there is damage.
	placeDamage() {
		const text = placeDamage(this.root, this.input);
		if (text !== null) this.harm(text);
		return text !== null;
	}

	// The texts of a lock that stops each pass until a person removes a file (`takeLock`): a lock with no pid, and a lock
	// of an ended process beside a takeover file with no pid or of an ended process. A free lock and a lock of a live
	// process need no person.
	stuckLock(lock) {
		const pid = pidIn(lock);
		if (pid === null) this.harm(noPid(lock));
		if (!pid || alive(pid)) return;
		const guard = `${lock}.takeover`, taker = pidIn(guard);
		if (taker === null) this.harm(noPid(guard));
		else if (taker && !alive(taker)) this.harm(deadTakeover(guard, taker));
	}

	// The damage of a store that a newer commandr wrote: a file, a journal line or a part of `staged.json` with a larger `v`
	// than this program knows for its kind. A read here has no size bound: a file that cannot be read whole, and a
	// `questions` folder that cannot be listed, have no known format, and they are damage too. This program would move such
	// a file away as a bad one, or write below it. True when there is damage. It changes nothing.
	newerDamage() {
		let names = [];
		try {
			names = readdirSync(this.qdir).filter((n) => QFILE_RE.test(n)).map((n) => join(this.qdir, n));
		} catch (err) {
			if (err?.code !== "ENOENT") {
				this.harm(`questions cannot be listed (${textOf(err?.code || err, 40)}), so the format of its files is not known`);
				return true;
			}
		}
		const by = (find, known) => (text, name) => {
			const v = find(text, known);
			return v === null ? null : newerText(name, v, known);
		};
		for (const [path, find] of [[this.stagedFile, newerStaged], [this.machinesFile, by(newerRecord, FORMAT)],
			[this.journalFile, by(newerLine, FORMAT)], ...names.map((path) => [path, by(newerRecord, VERSION)])]) {
			let newer;
			try {
				newer = find(readRegular(path, Infinity).text, this.rel(path));
			} catch (err) {
				if (err?.code === "ENOENT") continue;
				this.harm(`${this.rel(path)} cannot be read (${textOf(err?.code || err, 40)}), so its format is not known: move it away`);
				return true;
			}
			if (newer === null) continue;
			this.harm(newer);
			return true; // one file is enough: a newer store can hold thousands
		}
		return false;
	}

	// The damage that stops each write before it starts: the store paths (`pathDamage`), the place of the root
	// (`placeDamage`) and a newer format (`newerDamage`). The pass and `send` check it. It changes nothing.
	writeDamage() {
		if (!this.pathDamage().length && !this.placeDamage()) this.newerDamage();
		return this.damage;
	}

	// `writeDamage`, and a lock of a pass that needs a person (`stuckLock`): the check of a doctor, and of the dry run before
	// its first write. The pass itself stops on such a lock in `takeLock`, with the same text as an error. It changes
	// nothing.
	layoutDamage() {
		if (!this.writeDamage().length) this.stuckLock(this.lockFile);
		return this.damage;
	}

	// `writeDamage`, and each lock that needs a person: a lock or a takeover file with no pid, and a stale lock beside a
	// takeover file whose pass has ended. `queue` and `status` show it. It changes nothing.
	lockDamage() {
		if (this.writeDamage().length) return this.damage;
		for (const lock of [this.lockFile, this.dryRunLock]) {
			const guard = `${lock}.takeover`, pid = pidIn(lock), taker = pidIn(guard);
			if (pid === null) this.harm(noPid(lock));
			if (taker === null) this.harm(noPid(guard));
			if (pid && taker && !alive(pid) && !alive(taker)) this.harm(deadTakeover(guard, taker));
		}
		return this.damage;
	}

	// A read of a store path failed: the damage that `pathDamage` names, else the error itself. An absent path is no
	// damage.
	readFailed(what, err) {
		if (err?.code === "ENOENT") return;
		if (!this.pathDamage().length) this.harm(`${what} (${textOf(err?.code || err, 40)})`);
	}

	// Makes the folders that are absent, mode 0700. The mode of a folder that existed before stays.
	init() {
		for (const d of [this.root, this.qdir]) {
			if (existsSync(d)) continue;
			mkdirSync(d, { recursive: true, mode: 0o700 });
			chmodSync(d, 0o700);
		}
		return this;
	}

	// A bad store file: listed; with `repair`, renamed to a new `.bad` copy and journaled.
	badFile(path, error) {
		const name = this.rel(path);
		if (!this.badFiles.includes(name)) this.badFiles.push(name);
		if (!this.repair) return;
		let moved = null;
		try {
			let to = `${path}.bad`;
			for (let n = 2; existsSync(to); n++) to = `${path}.bad.${n}`;
			renameSync(path, to);
			moved = this.rel(to);
		} catch { /* left in place; it is skipped */ }
		this.journal({ event: "bad-store-file", file: name, movedTo: moved, error: textOf(error, 120) });
	}

	// The value that `check` gives for the parsed file (null for a bad value), or null when the file is absent or bad.
	// `known` is the newest format of this kind of file, and `max` the size bound in bytes.
	readJson(path, check, known, max = MAX_STORE_BYTES) {
		let text;
		try {
			text = readRegular(path, max).text;
		} catch (err) {
			if (err?.code === "ENOENT") return null;
			// A folder of the path is no folder: damage of the store, not a bad file.
			if (err?.code === "ENOTDIR") this.readFailed(`${this.rel(path)} cannot be read`, err);
			else this.badFile(path, err?.code || err);
			return null;
		}
		let o;
		try {
			o = JSON.parse(text);
			const value = isNewer(o, known) ? null : check(o);
			if (value !== null) return value;
		} catch (err) {
			this.badFile(path, err);
			return null;
		}
		if (!isNewer(o, known)) {
			this.badFile(path, "not a store record");
			return null;
		}
		// A newer commandr wrote it after the check of this command (`newerDamage`): a pass stops, and moves nothing.
		this.harm(newerText(this.rel(path), o.v, known));
		if (this.repair) throw new FormatStop(this.damage.at(-1));
		return null;
	}

	// Writes a whole file through a new temporary file and a rename, mode 0600. A temporary file of this pid is of this
	// process or of an ended process with the same pid; it goes away first, and a link there is removed, not followed. The
	// rename replaces a link at `path` and does not follow it.
	writeFile(path, text) {
		const tmp = `${path}.tmp.${process.pid}`;
		try { unlinkSync(tmp); } catch { /* none */ }
		const fd = openSync(tmp, "wx", 0o600);
		try {
			fchmodSync(fd, 0o600);
			writeFileSync(fd, text);
		} finally {
			closeSync(fd);
		}
		renameSync(tmp, path);
	}

	journal(entry) {
		this.journalText(JSON.stringify({ at: new Date().toISOString(), ...entry }));
	}

	// Appends one journal line (`appendText`: it checks the open file, sets its mode, and ends a half line first).
	journalText(line) {
		appendText(this.journalFile, line);
	}

	/**
	 * Writes the question files of one change with the journal lines of the change. With no journal line, each file is
	 * written at once. Else the writes go first into `staged.json` (a temporary file and a rename), then each line into the
	 * journal, then each question file, and then `staged.json` goes away. So a journal line never stands without its
	 * question: a pass that ends in between leaves `staged.json`, and the next pass or dry run finishes it (`replay`),
	 * also when the record has gone. `writes` is a list of {q, events}.
	 */
	commit(writes) {
		const at = new Date().toISOString();
		const staged = writes.map(({ q, events }) => ({ q, lines: events.map((e) => JSON.stringify({ at, ...e })) }));
		if (!staged.some((w) => w.lines.length)) {
			for (const w of staged) this.put(w.q);
			return;
		}
		this.writeFile(this.stagedFile, `${JSON.stringify({ v: VERSION, writes: staged })}\n`);
		this.finish(staged, new Set());
	}

	// The writes of `staged.json`: each line that `have` does not hold goes into the journal, then each question file.
	finish(writes, have) {
		for (const w of writes) {
			for (const l of w.lines) if (!have.has(l)) this.journalText(l);
			this.put(w.q);
		}
		unlinkSync(this.stagedFile);
	}

	/**
	 * Finishes the writes of `staged.json` that a pass left (`commit`): each of its lines that the journal does not hold
	 * yet, and each of its question files. Only a holder of `pass.lock` calls it. A line holds the time of its change, so
	 * a line that the journal holds is that line. Gives the count of the question files.
	 */
	replay() {
		const s = this.readJson(this.stagedFile, storedStaged, VERSION, Infinity);
		if (!s) return 0;
		let text = "";
		try {
			text = readRegular(this.journalFile, Infinity).text;
		} catch (err) {
			if (err?.code !== "ENOENT") throw err;
		}
		this.finish(s.writes, new Set(text.split("\n")));
		return s.writes.length;
	}

	/**
	 * The journal lines, and whether each pass that began has ended (`ended`). A pass writes the line `pass-start` before its
	 * first change and `pass` after its last one, so the last line is whole and is `pass`; only `send` adds lines beside a pass.
	 * An older commandr wrote no `pass-start`: a lock, `staged.json` or another last line shows its cut pass.
	 */
	marks() {
		let text = "";
		try {
			text = readRegular(this.journalFile, Infinity).text;
		} catch (err) {
			this.readFailed("journal.jsonl cannot be read", err);
		}
		const lines = text.split("\n"), whole = lines.pop() === "", parsed = lines.filter(Boolean).map((l) => {
			try { return JSON.parse(l); } catch { return null; }
		});
		const last = parsed.findLast((l) => l?.event !== "would");
		const left = [this.lockFile, this.stagedFile].some((path) => {
			try { return lstatSync(path, { throwIfNoEntry: false }) !== undefined; } catch { return false; } // damage (`checkPath`)
		});
		return { text, lines: parsed.filter(plainObject), ended: whole && !left && (last === undefined || last?.event === "pass") };
	}

	// The ids of the questions in `staged.json` (a change that a pass has not finished). It changes nothing.
	stagedIds() {
		return new Set((this.readJson(this.stagedFile, storedStaged, VERSION, Infinity)?.writes ?? []).map((w) => w.q.id));
	}

	// The journal lines that are objects. A journal that cannot be read is damage and gives no line.
	journalLines() {
		return this.marks().lines;
	}

	get(id) {
		return this.readJson(join(this.qdir, `${id}.json`), (o) => storedQuestion(o, `${id}.json`), VERSION);
	}

	// Writes a question file, or gives false: a question that its own reader would not take back is not written. The pass
	// checks each value before (`questionText`), so a refusal here is a case that the pass missed; it journals it.
	put(q) {
		const text = questionText(q);
		if (text === null) {
			this.journal({ event: "store-write-refused", id: textOf(q?.id, 40) });
			return false;
		}
		this.writeFile(join(this.qdir, `${q.id}.json`), text);
		return true;
	}

	// Each good stored question. A `questions` path that cannot be listed is damage and gives no question. A pass stops
	// there: it works on this list, and it would report a success for questions that it did not see.
	all() {
		let names;
		try {
			names = readdirSync(this.qdir);
		} catch (err) {
			if (this.repair) throw new Error(`questions cannot be listed (${textOf(err?.code || err, 40)}): the pass stopped`);
			this.readFailed("questions cannot be listed", err);
			return [];
		}
		this.listed = true;
		return names.filter((n) => QFILE_RE.test(n)).map((n) => this.readJson(join(this.qdir, n), (o) => storedQuestion(o, n), VERSION)).filter(Boolean);
	}

	// The journal line of the last pass that ended, or null. A pass writes it last.
	lastPass(lines = this.journalLines()) {
		const last = lines.findLast((l) => l.event === "pass");
		return last ? storedPass(last) : null;
	}

	// Why the questions are not known after a call of `all`, or null when they are.
	unknown(last = this.lastPass()) {
		if (!last) return `No pass has ended in ${this.root}: the open questions are not known.`;
		return this.listed ? null : "The questions cannot be listed: the open questions are not known.";
	}

	// The count of the `.bad` copies that the passes made, in `questions` and of `machines.json`.
	movedBadFiles() {
		const count = (dir, re) => {
			try {
				return readdirSync(dir).filter((n) => re.test(n)).length;
			} catch {
				return 0;
			}
		};
		return count(this.qdir, QBAD_RE) + count(this.root, MACHINES_BAD_RE);
	}

	machines() {
		return this.readJson(this.machinesFile, storedMachines, FORMAT) ?? {};
	}

	// A list larger than the size bound of its reader is not written: the last file stays.
	saveMachines(m) {
		const text = `${JSON.stringify(m, null, 1)}\n`;
		if (Buffer.byteLength(text) <= MAX_STORE_BYTES) this.writeFile(this.machinesFile, text);
	}

	// One pass at a time (`takeLock`). The pass removes only its own lock: the lock of another pass stays. A newer commandr
	// can have written the store since the check of this command, so the format check comes again under the lock.
	withLock(fn) {
		const release = holdLock(this.lockFile);
		try {
			if (this.newerDamage()) throw new FormatStop(this.damage.at(-1));
			return fn();
		} finally {
			release();
		}
	}
}

// Makes `path` with the pid of this process in it, as an open file, or gives null when `path` exists. The pid goes into a
// temporary file first, and one link gives it the name `path` (a link fails when the name exists). So the file never
// exists with no pid.
function makeOwn(path) {
	const tmp = `${path}.new.${process.pid}`;
	// A temporary file of this pid is of this process, or of an ended process with the same pid.
	try { unlinkSync(tmp); } catch { /* none */ }
	const fd = openSync(tmp, "wx", 0o600);
	try {
		writeFileSync(fd, String(process.pid));
		linkSync(tmp, path);
		return fd;
	} catch (err) {
		closeSync(fd);
		if (err?.code === "EEXIST") return null;
		throw err;
	} finally {
		try { unlinkSync(tmp); } catch { /* gone */ }
	}
}

// Removes `path` only when it is still the file of `fd` (a file of another pass stays), then closes `fd`. No other pass
// removes this file while this process runs (`takeLock`), so the file does not change between the check and the removal.
function dropOwn(path, fd) {
	try {
		const mine = fstatSync(fd, { bigint: true }), now = statSync(path, { bigint: true });
		if (now.ino === mine.ino && now.dev === mine.dev) unlinkSync(path);
	} catch { /* gone */ }
	closeSync(fd);
}

// The stat of a lock or a takeover file and its pid. `pid` is null for a file with no pid, and for a text that is no pid
// of the system: a pid is a positive integer of at most 2^31 - 1 (`pid_t`). A pass of this core never makes such a file
// (`makeOwn`).
function readLock(lock) {
	const fd = openSync(lock, constants.O_RDONLY | constants.O_NONBLOCK);
	try {
		const st = fstatSync(fd, { bigint: true });
		const text = st.isFile() && st.size <= 64n ? readFileSync(fd, "utf8").trim() : "";
		const pid = /^[1-9][0-9]{0,9}$/.test(text) ? Number(text) : 0;
		return { st, pid: pid >= 1 && pid <= 0x7fffffff ? pid : null };
	} finally {
		closeSync(fd);
	}
}

// True unless the process of `pid` is known to be gone.
function alive(pid) {
	try {
		process.kill(pid, 0);
		return true;
	} catch (err) {
		return err?.code !== "ESRCH";
	}
}

// The pid in a lock or a takeover file: null for a file with no pid, undefined for a file that cannot be read or is gone.
function pidIn(path) {
	try {
		return readLock(path).pid;
	} catch {
		return undefined;
	}
}

// The stop text for a lock of a live process, and the texts for a file that only a person can remove. Each names the full
// path. `pass.lock` is the lock of a pass, `dryrun.lock` the lock of a dry run.
const holderOf = (path) => (basename(path).startsWith("dryrun.") ? "dry run" : "pass");
const heldBy = (path, pid) => `another ${holderOf(path)} holds the lock (pid ${pid}). If pid ${pid} is no ${holderOf(path)}, remove ${path}`;
const noPid = (path) => `${path} holds no pid, so no ${holderOf(path)} can prove that its holder ended: remove it by hand when no ${holderOf(path)} runs`;
const deadTakeover = (path, pid) => `${path} holds pid ${pid}, which has ended, and the lock beside it is stale too: no ${holderOf(path)} removes `
	+ `it, because nothing can remove it with proof that it is still that file. Remove it by hand while it holds pid ${pid}`;

// The stop text for a takeover file of another pass, or null when it went away (one more try). A pass that does not hold
// the lock never removes it, at any age: Node has no removal of a path only while it is still one known file, so between a
// check and a removal a new takeover file of a live pass could take its place. A takeover file beside a stale lock whose
// pass has ended (a crash in its takeover), or with no pid, stays until a person removes it.
function takeoverHeld(path, lock) {
	let pid;
	try {
		pid = readLock(path).pid;
	} catch (err) {
		if (err?.code === "ENOENT") return null;
		throw err;
	}
	if (pid === null) return noPid(path);
	if (alive(pid)) return `another ${holderOf(path)} is taking the lock over (pid ${pid}). If pid ${pid} is no ${holderOf(path)}, remove ${path}`;
	// With a live lock, the pass that holds it or the next pass removes the file (`dropDeadTakeover`).
	const holder = pidIn(lock);
	return holder && alive(holder) ? heldBy(lock, holder) : deadTakeover(path, pid);
}

// Removes the takeover file of a pass that has ended. Only the pass that holds the lock calls it: then the lock is of a
// live process, so no other pass removes a takeover file, and a new one cannot take the place of the old one between the
// check and the removal. A takeover file with no pid stays: nothing proves that its pass ended.
function dropDeadTakeover(path) {
	const pid = pidIn(path);
	if (!pid || alive(pid)) return;
	try { unlinkSync(path); } catch { /* left in place */ }
}

/** The store of the settings for a command that writes files of its own there, after the checks of `checkedRoot`. */
export const ownStore = (names = []) => new Store(checkedRoot(names));

/**
 * The lock of one pass, as an open file. A free lock needs one link (`makeOwn`) and no second file; then the pass removes
 * the takeover file of an ended pass, so that a later stale lock can be taken over. A lock whose process
 * is alive holds at each age. A pass takes a lock over only when its pid is of a process that has ended (proof, not age),
 * and only while it holds the takeover file. No other pass removes that takeover file while its pass runs, and no pass
 * can make a lock while the stale lock exists. So, under the takeover file, the lock does not change between its check
 * and its removal. A lock with no pid is not taken over at any age: no pass can prove that its holder ended.
 */
function takeLock(lock) {
	for (let tries = 0; tries < 3; tries++) {
		const own = makeOwn(lock);
		if (own !== null) {
			dropDeadTakeover(`${lock}.takeover`);
			return own;
		}
		const fd = makeOwn(`${lock}.takeover`);
		if (fd === null) {
			const held = takeoverHeld(`${lock}.takeover`, lock);
			if (held === null) continue;
			throw new Error(held);
		}
		try {
			const { st, pid } = readLock(lock);
			if (pid === null) throw new Error(noPid(lock));
			if (alive(pid)) throw new Error(heldBy(lock, pid));
			// A second guard: the lock is still the file that this pass read.
			const now = statSync(lock, { bigint: true });
			if (now.ino !== st.ino || now.dev !== st.dev) continue;
			unlinkSync(lock);
			const mine = makeOwn(lock);
			if (mine !== null) return mine;
		} catch (err) {
			if (err?.code !== "ENOENT") throw err;
		} finally {
			dropOwn(`${lock}.takeover`, fd);
		}
	}
	throw new Error("another pass holds the lock");
}

/** The pid in the lock file `path` when its process is alive, else null (no file, no pid, or an ended process). */
export function lockHolder(path) {
	const pid = pidIn(path);
	return pid && alive(pid) ? pid : null;
}

/** Takes the lock file `path` (`takeLock`) and gives the function that releases it. It throws when the lock is not free. */
export function holdLock(path) {
	const fd = takeLock(path);
	return () => dropOwn(path, fd);
}

// ---- what Commandr would do ------------------------------------------------------------------

// The fields that make a new value. `at` is the time of the last change.
const WOULD_FIELDS = ["answer", "class", "group", "by", "label", "codeLine"];
// The fields of a question that come from its record and that `classify` reads. A pass writes them again when the
// record changed them.
const TEXT_FIELDS = ["source", "header", "question", "options", "recommended", "multiSelect"];

// The `classified` line of a new answer. `row` names the text revision of the question: its id and a hash of the texts
// that `classify` read. A take or a hold also holds these texts. So the report keeps each decision with the text that it
// was made on, also after the text or the answer of the question changes.
function decisionLine(q, w) {
	const text = Object.fromEntries(TEXT_FIELDS.map((k) => [k, q[k]]));
	const row = `${q.id}.${createHash("sha256").update(JSON.stringify(text)).digest("hex").slice(0, 8)}`;
	return {
		event: "classified", id: q.id, row, answer: w?.answer ?? null, class: w?.class ?? null, group: w?.group ?? null, by: w?.by ?? null,
		label: w?.label ?? null, codeLine: w?.codeLine ?? null, ...(w && w.answer !== "owner" ? { text } : {}),
	};
}

const deepFreeze = (v) => {
	if (v !== null && typeof v === "object") {
		for (const x of Object.values(v)) deepFreeze(x);
		Object.freeze(v);
	}
	return v;
};
// A promise, also a promise in a list, is no vote. Its rejection is caught here, so that it ends no process.
const isThen = (v) => v !== null && (typeof v === "object" || typeof v === "function") && typeof v.then === "function";
function settle(v) {
	try {
		if (isThen(v)) Promise.resolve(v).catch(() => {});
	} catch { /* no vote */ }
}

// The votes of the injected function. It gets a frozen copy of the question, so it can change neither the stored question
// nor the label. A promise gives no votes (`owner` by doubt).
function askVotes(getVotes, question, space) {
	if (!getVotes) return undefined;
	const vs = getVotes(deepFreeze(structuredClone(question)), space);
	settle(vs);
	if (Array.isArray(vs)) for (let i = 0; i < vs.length; i++) settle(vs[i]);
	return isThen(vs) ? undefined : vs;
}

const DOUBT = Object.freeze({ answer: "owner", class: null, group: null, by: "doubt" });

// What Commandr would do for one stored question, or null when the spaces are off. `classify` never throws: an error,
// a question that fails its shape check and no votes each give `owner`. `classify` reads `votes` only when code does
// not decide, so a question with key text or a veto reaches no vote function. A question whose record was not read
// good since it was bad (`unread`) gets `owner` by doubt and no `classify` call: its stored text may be old.
function wouldAnswer(question, { space, codeLine }, getVotes, at) {
	if (!space) return null;
	const label = question.recommended;
	const r = question.unread ? DOUBT
		: classify(question, space, { codeLine, get votes() { return askVotes(getVotes, question, space); } });
	return { answer: r.answer, class: r.class, group: r.group, by: r.by, label: r.answer === "owner" ? null : label, codeLine, at };
}

const sameAnswer = (a, b) => a === b
	|| (a !== null && typeof a === "object" && b !== null && typeof b === "object" && WOULD_FIELDS.every((k) => a[k] === b[k]));

// The largest answer of doubt: the longest code line and the longest time text of a `Date`. Each question file keeps room
// for it, so the classify step and the doubt of a bad record can always store an answer.
const ROOM = Object.freeze({ ...DOUBT, label: null, codeLine: CODE_LINES.reduce((a, b) => (b.length > a.length ? b : a)),
	at: new Date(8.64e15).toISOString() });
// A question file that its own reader takes back, also with the answer of doubt in place of its answer.
const fits = (q) => questionText(q) !== null && questionText({ ...q, wouldAnswer: ROOM }) !== null;
// The first of `would`, `owner` by doubt and no answer that the question file of `q` takes back.
const fitted = (q, would) => [would, would && { ...would, ...DOUBT, label: null }]
	.find((w) => questionText({ ...q, wouldAnswer: w }) !== null) ?? null;

/**
 * The answer that `queue` and `status` show. A question with doubt (`unread`) never shows a take or a hold: the pass
 * writes its doubt and its answer in one write, and this rule also covers a file of an older core.
 */
export function shownAnswer(q) {
	const w = q.wouldAnswer;
	return q.unread && w && w.answer !== "owner" ? { ...w, ...DOUBT, label: null } : w;
}

// ---- the pass ------------------------------------------------------------------------------

/**
 * One read of all machines. Each new question is copied to the store at once. A broken record is counted
 * and stops nothing. A machine that does not answer is marked and stops nothing. An open question whose
 * record went away becomes `lost`, and stays in the store. Then each open question gets `wouldAnswer` again.
 * `getVotes(question, space)` (optional; the dry run gives the GLiDE judge) gives the votes of a question: a list of two
 * votes, or one scored vote. With no function there are no votes. It must return the votes, not a promise: a promise
 * gives `owner`.
 * A damaged store (`Store.writeDamage`) stops the pass before it reads or writes: the result names the damage in
 * `storeDamage`. A setting that stops the pass (`settingState`) stops it the same way, with no throw: the result names it
 * in `settingError`. A pass that stopped has an empty `machines` list.
 * The changes of one record, and each other change, go through `Store.commit`: the journal line of a change comes before
 * the write of its question file, and a kill between the two loses neither (`Store.replay` at the start of the next pass).
 * `root` is the store root (default `stateRoot(env)`); the dry run gives its own root, so both use one exact path.
 */
export function pass({ env = process.env, runner = defaultRunner, now = () => Date.now(), getVotes, root = stateRoot(env) } = {}) {
	const store = new Store(root, { repair: true, input: defaultDir(env) });
	const damage = store.writeDamage();
	const set = damage.length ? null : settingState(env, store.root);
	if (!set || set.stop) {
		return { at: new Date(now()).toISOString(), machines: [], added: 0, changed: 0, lost: 0, classified: 0, bad: 0, badStore: 0,
			settingError: set?.error ?? null, storeDamage: damage };
	}
	store.init();
	const { local, dry, other, machines } = set;
	return store.withLock(() => {
		store.journal({ event: "pass-start" }); // before the first change (`Store.marks`)
		store.replay();
		const nowMs = now();
		const at = new Date(nowMs).toISOString();
		const seen = store.machines();
		const pane = paneLookup(runner);
		const result = { at, machines: [], added: 0, changed: 0, lost: 0, classified: 0, bad: 0, badStore: 0, settingError: other.error, storeDamage: [] };
		if (other.error) store.journal({ event: "setting-error", error: other.error });
		// Writes the answer of an open question and its `unread` in one write of its file, when one of them changed, and
		// journals one `classified` line when the answer changed. The same answer keeps its `at`, also when `unread`
		// changes. A value that the file would not take back gives `owner` by doubt (each file keeps room for it, `ROOM`),
		// else no answer.
		const answer = (q, unread) => {
			const would = fitted({ ...q, unread }, wouldAnswer({ ...q, unread }, dry, getVotes, at));
			const same = sameAnswer(q.wouldAnswer, would);
			if (same && q.unread === unread) return;
			if (!same) result.classified += 1;
			store.commit([{ q: { ...q, unread, wouldAnswer: same ? q.wouldAnswer : would }, events: same ? [] : [decisionLine(q, would)] }]);
		};
		for (const machine of machines) {
			const read = readMachine(machine, local, runner, env, now);
			const m = { machine, ok: read.ok, files: read.entries.length + read.badItems, bad: read.badItems, error: read.ok ? null : read.error, clock: read.clock ?? null };
			if (!read.ok) {
				seen[machine] = { ...seen[machine], lastTry: at, error: read.error };
				store.journal({ event: "machine-failed", machine, error: read.error });
				result.machines.push(m);
				continue;
			}
			if (read.badItems) store.journal({ event: "bad-record", machine, file: null, error: `${read.badItems} reader items without a name` });
			const present = new Set();
			// The record names of the files that were listed but bad in this pass: their questions keep their state.
			const badRecords = new Set();
			// A record that is bad: it is counted, and its stored questions keep their state.
			const badRecord = (entry, err) => {
				m.bad += 1;
				badRecords.add(entry.name.replace(/\.json$/, ""));
				store.journal({ event: "bad-record", machine, file: textOf(entry.name, 80), error: textOf(err, 120) });
			};
			for (const entry of read.entries) {
				let qs;
				try {
					if (entry.error) throw new Error(String(entry.error));
					qs = questionsOf(entry.text, machine, read.at);
				} catch (err) {
					badRecord(entry, err);
					continue;
				}
				// The writes of one record: the pass checks each question of a record before it writes one.
				const writes = [];
				for (const q of qs) {
					// The record id is part of the key: a new record of one call (Pi gives a call id to new questions) is a
					// new question. The writers keep the record id through the heartbeat and the close.
					const key = [machine, q.session, q.call, q.index, q.record];
					const id = questionId(key);
					const old = store.get(id);
					if (!old) {
						const address = machine === local ? q.pane : `${machine}/${q.pane}`;
						const p = q.state === "open" ? pane(address) : null;
						const obj = {
							v: VERSION, id, key, machine, space: p?.space ?? null, spaceName: p?.spaceName ?? null, pane: q.pane,
							harness: q.harness, session: q.session, source: q.source, call: q.call, header: q.header,
							question: q.question, options: q.options, recommended: q.recommended, multiSelect: q.multiSelect,
							askedAt: q.askedAt, state: q.state, wouldAnswer: null, unread: false,
							record: q.record, firstSeen: at, lastSeen: at,
						};
						writes.push({ obj, events: [{ event: "new", id, machine, state: q.state }] });
					} else {
						// A good read of its record ends the doubt of a record that was bad.
						const next = { ...old, lastSeen: at, unread: false }, events = [];
						// The space of an open question that no `hc get` gave yet: try again.
						if (q.state === "open" && !old.space) {
							const p = pane(machine === local ? q.pane : `${machine}/${q.pane}`);
							if (p?.space) Object.assign(next, { space: p.space, spaceName: p.spaceName });
						}
						// A closed question stays closed. `lost` turns back to `open` when the record shows again.
						if (old.state !== "closed" && old.state !== q.state) {
							next.state = q.state;
							events.push({ event: "state", id, from: old.state, to: q.state });
						}
						// A record that changed its text: the stored text follows it, and the old answer goes in the same write.
						// The classify step below computes the answer of an open question again. The first-seen data stays.
						if (old.state !== "closed" && TEXT_FIELDS.some((k) => JSON.stringify(old[k]) !== JSON.stringify(q[k]))) {
							for (const k of TEXT_FIELDS) next[k] = q[k];
							next.wouldAnswer = null;
							events.push({ event: "text", id });
						}
						writes.push({ obj: next, events });
					}
				}
				// Each question file keeps room for the answer of doubt (`fits`). The pane data is optional: a question that
				// does not fit with it is written with no space. A record with a question that does not fit without it is
				// bad: no question of it is written.
				for (const x of writes) {
					if (fits(x.obj) || (x.obj.space === null && x.obj.spaceName === null)) continue;
					const bare = { ...x.obj, space: null, spaceName: null };
					if (fits(bare)) x.obj = bare;
				}
				if (writes.some((x) => !fits(x.obj))) {
					badRecord(entry, "a question does not fit the store check");
					continue;
				}
				for (const { obj, events } of writes) {
					present.add(obj.id);
					for (const e of events) {
						if (e.event === "new") result.added += 1;
						else result.changed += 1;
					}
				}
				store.commit(writes.map(({ obj, events }) => ({ q: obj, events })));
			}
			// The record of an open question went away (the writer removes files after one hour). A record that was
			// listed but bad has not gone, and an item with no name may be any record: such a question keeps its state,
			// and it is unread (Commandr would not answer it) until a good read of its record, also over a pass whose
			// machine read fails and over a restart. Its answer of doubt goes into the same write: no file holds
			// `unread: true` beside a take or a hold, also when the pass stops before the classify step.
			for (const q of store.all()) {
				if (q.machine !== machine || q.state !== "open" || present.has(q.id)) continue;
				if (read.badItems || badRecords.has(q.record)) {
					answer(q, true);
					continue;
				}
				store.commit([{ q: { ...q, state: "lost" }, events: [{ event: "state", id: q.id, from: "open", to: "lost", cause: "record gone" }] }]);
				result.lost += 1;
			}
			seen[machine] = { lastSeen: at, lastTry: at, error: null, files: m.files, bad: m.bad };
			result.bad += m.bad;
			result.machines.push(m);
		}
		// Each open question, also of a machine not seen in this pass, again: the rules can change between two passes.
		// This step writes the file and the journal only when the value changes. A question that is not open keeps its value.
		for (const q of store.all()) {
			if (q.state === "open") answer(q, q.unread);
		}
		store.saveMachines(seen);
		result.badStore = store.badFiles.length;
		store.journal({ event: "pass", machines: result.machines.map((x) => ({ machine: x.machine, ok: x.ok, files: x.files, bad: x.bad, clock: x.clock })),
			added: result.added, changed: result.changed, lost: result.lost, classified: result.classified, bad: result.bad,
			badStore: result.badStore, settingError: result.settingError });
		return result;
	});
}

// ---- send (dry run only) ---------------------------------------------------------------------

export const SEND_MODES = Object.freeze(["dry-run"]);

/**
 * The one send function. In the mode `dry-run` it appends one "would" line to the journal and calls
 * nothing. Each other mode throws: this build has no live send.
 */
export function send(question, answer, { mode, env = process.env } = {}) {
	if (mode !== "dry-run") throw new Error(`send: mode ${JSON.stringify(mode)} is not available; only dry-run`);
	const store = new Store(stateRoot(env), { input: defaultDir(env) });
	const damage = store.writeDamage();
	if (damage.length) throw new Error(`store damage: ${damage.join("; ")}`);
	store.init();
	const entry = { event: "would", mode, id: question?.id ?? null, machine: question?.machine ?? null, pane: question?.pane ?? null, answer };
	store.journal(entry);
	return { sent: false, ...entry };
}

// ---- queue and status ----------------------------------------------------------------------

function age(fromIso, nowMs) {
	const s = Math.max(0, Math.round((nowMs - Date.parse(fromIso)) / 1000));
	if (s < 120) return `${s}s`;
	if (s < 7200) return `${Math.round(s / 60)}m`;
	if (s < 172800) return `${Math.round(s / 3600)}h`;
	return `${Math.round(s / 86400)}d`;
}

/**
 * `s` as text that a terminal shows and does not act on: each character of `\p{Cc}` (C0, DEL and C1), of `\p{Cf}`, U+2028
 * and U+2029 becomes U+FFFD. Each text of a record, a label, a session file or a reply goes through it before a command
 * prints it as plain text.
 */
export const plain = (s) => String(s ?? "").replace(/[\p{Cc}\p{Cf}\u2028\u2029]/gu, "\uFFFD");

// One line of text: each run of white space becomes one space, and each other control or format character U+FFFD.
const oneLine = (s) => plain(String(s ?? "").replace(/\s+/g, " ").trim());

const clip = (s, n) => {
	const one = oneLine(s);
	return one.length <= n ? one : `${one.slice(0, n - 1)}…`;
};

// The queue text of each answer. The store check (`storedWould`) turns a stored value of another form into no answer.
const WOULD_TEXT = Object.freeze({ take: "would take", hold: "held", owner: "for you" });

/**
 * The owner queue as text: the open questions by machine and space, and a line per machine not seen. When no pass ended,
 * the text says that the questions are not known. Each line with
 * a stored answer gives the class and `would take <label>`, `held` or `for you` before the option. Each damage of the
 * store comes first, as a line `store damage: <text>`, then the setting errors, as one line `setting error: <text>`.
 */
export function queue({ env = process.env, now = () => Date.now() } = {}) {
	const store = new Store(stateRoot(env), { input: defaultDir(env) });
	const nowMs = now();
	const lines = [];
	const seen = store.machines();
	const open = store.all().filter((q) => q.state === "open").sort((a, b) => a.askedAt.localeCompare(b.askedAt));
	const groups = new Map();
	for (const q of open) {
		const k = `${q.machine}\u0000${q.spaceName ?? ""}\u0000${q.space ?? ""}`;
		if (!groups.has(k)) groups.set(k, []);
		groups.get(k).push(q);
	}
	for (const [k, qs] of [...groups].sort(([a], [b]) => a.localeCompare(b))) {
		const [machine, name, space] = k.split("\u0000");
		lines.push(`${oneLine(machine)} / ${oneLine(name) || "(no space name)"} [${oneLine(space) || "space not known"}]`);
		lines.push(`  ${"id".padEnd(18)} ${"class".padEnd(14)} ${"age".padEnd(5)} ${"header".padEnd(24)} ${"commandr".padEnd(10)} recommended`);
		for (const q of qs) {
			const header = q.source === "card" ? `card: ${q.header}` : q.header;
			const w = shownAnswer(q);
			const cls = w ? w.class ?? "-" : "";
			lines.push(`  ${q.id.padEnd(18)} ${clip(cls, 14).padEnd(14)} ${age(q.askedAt, nowMs).padEnd(5)} ${clip(header, 24).padEnd(24)} `
				+ `${(w ? WOULD_TEXT[w.answer] : "").padEnd(10)} ${clip(w?.label ?? q.recommended ?? "-", 50)}`);
		}
	}
	const unknown = store.unknown();
	if (unknown || !open.length) lines.push(unknown ?? "No open question.");
	for (const [machine, s] of Object.entries(seen).sort()) {
		if (s.error) lines.push(`${machine}: not seen since ${s.lastSeen ?? "never"} (${clip(s.error, 80)})`);
	}
	// The same doubt as in `openQuestions`. Without a finished pass, the line above says it for all.
	const { ended, lines: journal } = store.marks(), last = store.lastPass(journal), set = settingState(env, store.root);
	if (last && !ended) lines.push("Warning: a pass runs or was cut, so these questions can be from two moments.");
	const found = doubts(last, set, open);
	if (last) for (const [machine, cause] of [...found.doubt].sort()) {
		if (!seen[machine]?.error) lines.push(`Warning: questions of ${machine} can be missing here, or be over: ${cause}.`);
	}
	if (last?.settingError) lines.push("Warning: the last pass had a setting error, so it can have left out a machine.");
	const damage = store.lockDamage().map((d) => `store damage: ${d}`);
	// Each line of the text, also a damage or a setting text, holds no control character (`plain`).
	return `${[...damage, ...(set.error ? [`setting error: ${set.error}`] : []), ...lines].join("\n").split("\n").map(plain).join("\n")}\n`;
}

/**
 * The open questions with no text of a person, for `queue --json` and the export. `unknown` says why there is no list (else
 * null): `questions` is null then. `doubt` has the cause for each machine, the store and the settings that can hide a
 * question: with an empty one the list is complete, as of `last_pass`. A cause is one of CAUSES of `watch/readers.py`. As
 * there, this machine is `local`, and a pane of another machine has its name before it.
 * The list is that of one finished pass. While a pass runs or was cut, or when one ran during the reading, it tries again
 * for about a second, and then the list is unknown.
 */
export function openQuestions({ env = process.env } = {}) {
	for (let tries = 1; tries <= 6; tries++) {
		const found = oneReading(env);
		if (found) return found;
		Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 200);
	}
	const cause = "no finished pass";
	return { v: 1, last_pass: null, unknown: cause, doubt: { "the store": cause }, questions: null };
}

/**
 * What can hide an open question, or show one that is over: the cause for each machine, and for the settings. The machines
 * are those of the settings, of the last pass (another process can have other settings) and of the open questions.
 */
function doubts(last, set, open) {
	const doubt = new Map(), read = new Map((last?.machines ?? []).map((x) => [x.machine, x]));
	for (const m of new Set([...set.machines, ...read.keys(), ...open.map((q) => q.machine)])) {
		const x = read.get(m);
		const cause = !x ? "no reading" : !x.ok ? "failed" : x.bad !== 0 ? "cannot be read" : x.clock;
		if (cause && NAME_RE.test(m ?? "")) doubt.set(m, cause);
	}
	return { doubt, settings: set.error !== null || Boolean(last?.settingError) };
}

// What `openQuestions` gives, or null when the files are not those of one finished pass.
function oneReading(env) {
	const store = new Store(stateRoot(env), { input: defaultDir(env) }), before = store.marks();
	if (!before.ended) return null;
	const open = store.all().filter((q) => q.state === "open"), last = store.lastPass(before.lines), set = settingState(env, store.root);
	const damaged = store.writeDamage().length > 0 || store.badFiles.length > 0;
	const name = (m) => (m === set.local ? "local" : m);
	const found = doubts(last, set, open);
	const doubt = Object.fromEntries([...found.doubt].map(([m, cause]) => [name(m), cause]));
	const after = store.marks();
	if (!after.ended || after.text !== before.text) return null;
	// A machine name has no space in it.
	if (damaged) doubt["the store"] = "cannot be read";
	if (found.settings) doubt["the settings"] = "wrong form";
	const asked = (q) => ({
		id: q.id, state: q.state, space: NAME_RE.test(q.space ?? "") ? q.space : null, machine: NAME_RE.test(q.machine) ? name(q.machine) : null,
		pane: TERMINAL_RE.test(q.pane) && NAME_RE.test(q.machine) ? `${q.machine === set.local ? "" : `${q.machine}/`}${q.pane}` : null,
		class: Object.hasOwn(GROUP, shownAnswer(q)?.class ?? "") ? shownAnswer(q).class : null,
		asked_at: new Date(q.askedAt).toISOString(), unread: q.unread,
	});
	const at = Date.parse(last?.at ?? ""), unknown = !last ? (damaged ? "cannot be read" : "no reading") : !store.listed ? "cannot be read" : !at ? "no time" : null;
	return { v: 1, last_pass: at ? new Date(at).toISOString() : null, unknown, doubt,
		questions: unknown ? null : open.map(asked).sort((a, b) => a.asked_at.localeCompare(b.asked_at)) };
}

/**
 * Counts by state, the open questions by stored answer, the last pass, the bad records and the damage of the store.
 * `unknown` says why there is no count (else null); each count is null then, not zero.
 */
export function status({ env = process.env } = {}) {
	const store = new Store(stateRoot(env), { input: defaultDir(env) });
	const counts = { open: 0, closed: 0, lost: 0 };
	const openByAnswer = { take: 0, hold: 0, owner: 0, none: 0 };
	for (const q of store.all()) {
		counts[q.state] += 1;
		if (q.state === "open") openByAnswer[shownAnswer(q)?.answer ?? "none"] += 1;
	}
	const lines = store.journalLines();
	const lastPass = store.lastPass(lines), machines = store.machines(), unknown = store.unknown(lastPass);
	const known = (value) => (unknown ? null : value);
	return {
		root: store.root,
		unknown,
		questions: known(counts),
		openByAnswer: known(openByAnswer),
		lastPass,
		// The setting errors of now (a status needs no pass to show them).
		settingError: settingState(env, store.root).error,
		badRecords: known(lines.filter((l) => l.event === "bad-record").length),
		badStoreFiles: known(store.badFiles.length + store.movedBadFiles()),
		machines,
		wouldSends: known(lines.filter((l) => l.event === "would").length),
		storeDamage: store.lockDamage(),
	};
}
