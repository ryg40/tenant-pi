// The report of a dry run: the run, what the core saw, and each pass line (`EVALUATION.md`) with its number and `pass`,
// `fail` or `not yet`. It reads the state folder and runs the recorder reader on each machine of the run. It writes nothing.
// It prints counts, classes, times and space names, and no text of a question, an option, an answer or a goal.
// A line is `pass` only when each row that could make it fail is known. A `fail` that more time cannot repair shows at once.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { resultOf } from "../record/record.mjs";
import { defaultRunner, lockHolder, plain, shownAnswer, Store } from "./core.mjs";
import { judgeFile, logFile, newerRun, runFile, storedRun } from "./dryrun.mjs";
import { isModelDigest, REPLY_CHECK, THRESHOLD } from "./glide.mjs";
import { FORMAT, readLines } from "./jsonl.mjs";
import { groupOf } from "./rules.mjs";

const READER = fileURLToPath(new URL("../record/reader.mjs", import.meta.url));
const HOUR = 3_600_000;
export const NEEDED = Object.freeze({ hours: 24, dialogs: 60, spaces: 8, kills: 2, tokens: 4_000, otherwise: 0.1, threshold: THRESHOLD });
// The harnesses whose questions reach the core in this build. Antigravity (`agy`) has no question file yet.
export const HARNESSES = Object.freeze(["claude", "pi"]);
// A question that was asked in the last seconds before the last pass can have no record yet.
const SETTLE_MS = 10_000;
// A dialog that was declined in its first second can be a call that never opened a dialog. The session file does not prove
// it, so such a question with no record is not sure (line 4).
const FAST_DECLINE_MS = 1_000;
// The results of a row that are a readable answer of the owner. Each other result is no readable answer.
const READ = Object.freeze(["same", "other_option", "free_text"]);
// The hand decisions of `labels.tsv` (column `owner`) for a row with no readable answer.
const HAND = Object.freeze(["same", "otherwise"]);
// The hand decisions of `labels.tsv` for a question of line 4 that is not sure or has no valid time (a row whose id starts
// with `call.`): no dialog opened (the question does not count), the store holds its record, or it is lost.
export const CALL_HAND = Object.freeze({ noDialog: "no-dialog", stored: "stored", lost: "lost" });
const isCallRow = (id) => typeof id === "string" && id.startsWith("call.");

// The hand labels: a table with tabs and a header; columns `id`, `group`, `class`, and optional `owner` (the hand decision
// of a row with no readable answer, `-` or empty for none). The group `-` is no label. An id twice is an error.
function readLabels(text) {
	const lines = text.split("\n").filter((l) => l.trim());
	const head = (lines.shift() ?? "").split("\t");
	const ix = (n) => {
		const i = head.indexOf(n);
		if (i < 0) throw new Error(`no column ${n}`);
		return i;
	};
	const [r, g, c] = ["id", "group", "class"].map(ix), o = head.indexOf("owner"), out = new Map();
	for (const l of lines) {
		const f = l.split("\t"), id = f[r];
		if (out.has(id)) throw new Error(`id ${String(id).slice(0, 40)} twice`);
		const owner = o < 0 || f[o] === undefined || f[o] === "" || f[o] === "-" ? null : f[o];
		out.set(id, { group: f[g] === "-" ? null : Number(f[g]), class: f[c], owner });
	}
	return out;
}

const num = (v) => (Number.isFinite(v) ? v : 0);
const isCount = (v) => Number.isSafeInteger(v) && v > 0;
const count = (list, f) => {
	const c = new Map();
	for (const x of list) {
		const k = f(x);
		c.set(k, (c.get(k) ?? 0) + 1);
	}
	return Object.fromEntries(c);
};
// A key can be a space name (an `hc` label) or a text of the store: it goes through `plain`.
const show = (c) => Object.entries(c).sort(([, a], [, b]) => b - a).map(([k, n]) => `${plain(k)} ${n}`).join(", ") || "none";
const push = (map, k, v) => map.set(k, [...(map.get(k) ?? []), v]);

// The texts of the report that the pass lines and the tests compare.
export const TAIL = Object.freeze({ whole: "whole", running: "running", cut: "cut, and no start since", noMark: "dryrun.json cannot be read",
	oldMark: "dryrun.json is older than the log" });
export const PROBLEM = Object.freeze({
	none: (name) => `a pass with no ${name}`, many: (name) => `more than one ${name}`, threshold: `the threshold is not ${THRESHOLD}`,
	spaces: "the spaces are not joined", models: "more than one model", noModel: "a vote with no model", oldCheck: "a vote of an older reply check",
});
export const GAP = Object.freeze({
	none: "no machine", notRead: (m) => `${m} not read`, skipped: (m, n) => `${m}: ${n ?? "an unknown count of"} files or folders skipped`,
	noFile: (m) => `${m}: no session file`, noCheck: (m) => `${m}: no question checked`, noHarness: (h) => `no ${h} question checked`,
});
// A vote of the judge that counts: a `reply` line with p(yes), no error, and the reply check of this build.
const isVote = (l) => l.event === "reply" && typeof l.pYes === "number" && !("error" in l) && l.check === REPLY_CHECK;

// The machines of a log line, and whether the line saw one machine.
const machinesOf = (l) => (Array.isArray(l.machines) ? l.machines.filter((m) => m && typeof m.machine === "string") : []);
const seenIn = (l, m) => machinesOf(l).some((x) => x.machine === m && x.ok === true);

/**
 * The time in which the core ran and saw each machine of the run: for each pass the time to the next pass of the same run,
 * or its own length (`ms`) when no pass of its run follows. A longer time than two intervals, the pass and one minute is a
 * gap: there only the pass itself counts. A pass counts only when it saw each machine of the log, had no setting error, and
 * the judge could ask in it: it had an address and a key (no `noJudge`), and no failure of the server stopped its requests
 * (no `judgeDown`: no connection, a timeout, a status other than 200, 400, 413 and 422). `byMachine` counts the time in
 * which each machine was seen. `gaps` is the time from the first pass to the end of the last one that does not count.
 */
export function runTime(log) {
	const names = [...new Set(log.flatMap((l) => machinesOf(l).map((m) => m.machine)))];
	const byMachine = Object.fromEntries(names.map((m) => [m, 0]));
	let ran = 0;
	log.forEach((l, i) => {
		const ms = num(l.ms), next = log[i + 1];
		const d = next && next.run === l.run ? Math.max(0, Date.parse(next.time) - Date.parse(l.time)) : ms;
		const t = d <= ms + 2_000 * num(l.every) + 60_000 ? d : ms;
		if (l.settingError === true || l.noJudge === true || l.judgeDown === true) return;
		for (const m of names) if (seenIn(l, m)) byMachine[m] += t;
		if (names.length && names.every((m) => seenIn(l, m))) ran += t;
	});
	const span = log.length ? Date.parse(log.at(-1).time) + num(log.at(-1).ms) - Date.parse(log[0].time) : 0;
	return { ran, gaps: Math.max(0, span - ran), byMachine };
}

// The dialog questions of the session files of one machine, from the recorder reader: {rows, files, skipped} or {error}.
// `files` gives the session files of each harness, and `skipped` the files and folders that the reader could not read (null when the
// summary does not say).
function readSessions(machine, local, hours, runner) {
	const args = ["--hours", String(hours)];
	let r;
	try {
		r = local ? runner([process.execPath, READER, ...args], { timeoutMs: 180_000 })
			: runner(["hc", "exec", "--on", machine, "--timeout", "150", "-i", "--", "node", "--input-type=module", "-", ...args],
				{ input: readFileSync(READER, "utf8"), timeoutMs: 180_000 });
		if (r.error || r.status !== 0) return { error: String(r.error || `exit ${r.status}`).slice(0, 80) };
		const lines = r.stdout.split("\n").filter(Boolean).map((l) => JSON.parse(l));
		const summary = lines.find((l) => l?.type === "summary");
		if (!summary) return { error: "no summary line" };
		const files = Object.fromEntries(HARNESSES.map((h) => [h, Number.isSafeInteger(summary[`${h}_files`]) ? summary[`${h}_files`] : null]));
		const skipped = Number.isSafeInteger(summary.files_skipped) ? summary.files_skipped : null;
		return { rows: lines.filter((l) => l?.type === "question"), files, skipped };
	} catch {
		// The text of a parse error can hold a part of the output.
		return { error: "bad reader output" };
	}
}

// The text of a question that a join compares: the question, the option labels and multi-select.
const textKey = (t) => JSON.stringify([t.question, t.options, t.multi]);
// The id of a reader question of line 4 in `labels.tsv` and `--rows`: `call.` and 12 hex digits of its machine, harness,
// call id, index, time and text. It holds no text, and each report gives the same id.
const callId = (machine, g) => `call.${createHash("sha256").update(JSON.stringify([machine, g.harness, g.call, g.index, g.at, textKey(g)])).digest("hex").slice(0, 12)}`;
const storedText = (q) => ({ question: q.question, options: q.options.map((o) => o.label), multi: q.multiSelect });
// The text of a `classified` line, or null for a line with no text (a line of an older core).
function decisionText(t) {
	if (t === null || typeof t !== "object" || typeof t.question !== "string" || !Array.isArray(t.options)
		|| !t.options.every((o) => o && typeof o.label === "string") || typeof t.multiSelect !== "boolean") return null;
	return { question: t.question, options: t.options.map((o) => o.label), multi: t.multiSelect };
}

/**
 * The dialog questions of the reader rows of one machine. Rows of one call with the same harness, call id, index, time
 * and text are one question: a session that continued another one holds a copy of its rows with another session id.
 * `unsure`: a row has no answer because a result of its call id can belong to another use, or because this use has two
 * different answers (`answer_unsure` of the reader). `answer` is the one answer of the rows, undefined for none, or null
 * when they give two answers: a copy can hold only one of the answers, so an answer beside an `unsure` row counts as two.
 */
function questionsOfRows(rows) {
	const groups = new Map();
	for (const row of rows) {
		const options = Array.isArray(row.options) ? row.options.map(String) : [];
		const t = { question: String(row.question ?? ""), options, multi: Boolean(row.multi) };
		const k = JSON.stringify([row.harness, row.call_id, row.qi, row.asked_at, textKey(t)]);
		const g = groups.get(k) ?? { harness: row.harness, call: row.call_id, index: row.qi, at: row.asked_at, ...t, sessions: new Set(), answers: new Map(), unsure: false };
		g.sessions.add(row.session_id);
		if ("owner_answer" in row) g.answers.set(JSON.stringify([row.owner_answer, Boolean(row.declined)]), row);
		else if (row.answer_unsure === true) g.unsure = true;
		groups.set(k, g);
	}
	return [...groups.values()].map((g) => ({ ...g, answer: g.answers.size === 0 ? undefined : g.answers.size === 1 && !g.unsure ? [...g.answers.values()][0] : null }));
}

// The join of the store and the reader questions of one machine. A store question of a dialog and a reader question with
// the same harness, call id, index, session and text pair one to one, by the nearest time (`askedAt` of the record and
// `asked_at` of the call line): a call id can be used again in one session. A question whose nearest partner is not one,
// or is also the nearest of another question, has no known match (`AMBIGUOUS`). Gives the partner of each store question
// (by id) and of each reader question.
const AMBIGUOUS = "ambiguous";
const distance = (a, b) => {
	const d = Math.abs(Date.parse(a) - Date.parse(b));
	return Number.isFinite(d) ? d : Infinity;
};
function pairs(stored, groups) {
	const ident = (h, c, i, s, t) => JSON.stringify([h, c, i, s, textKey(t)]);
	const reader = new Map(), store = new Map(), ofStore = new Map(), ofReader = new Map();
	for (const g of groups) for (const s of g.sessions) push(reader, ident(g.harness, g.call, g.index, s, g), g);
	for (const q of stored) push(store, ident(q.harness, q.call, q.key[3], q.session, storedText(q)), q);
	for (const [k, qs] of store) {
		const gs = reader.get(k) ?? [], chosen = new Map(), contested = new Set();
		for (const q of gs.length ? qs : []) {
			const d = gs.map((g) => distance(q.askedAt, g.at)), best = Math.min(...d), near = gs.filter((_, i) => d[i] === best);
			if (near.length === 1) push(chosen, near[0], q);
			else {
				ofStore.set(q.id, AMBIGUOUS);
				for (const g of near) contested.add(g);
			}
		}
		for (const [g, list] of chosen) {
			const one = list.length === 1 && !contested.has(g);
			for (const q of list) ofStore.set(q.id, one ? g : AMBIGUOUS);
			if (one || !ofReader.has(g)) ofReader.set(g, one ? list[0] : AMBIGUOUS);
		}
		for (const g of contested) if (!ofReader.has(g)) ofReader.set(g, AMBIGUOUS);
	}
	return { ofStore, ofReader };
}

// What the owner did on one decision row, from the reader questions of its machine. `same`: the owner took the option that
// Commandr would take. `other_option` and `free_text`: the owner chose otherwise. Each other value is no readable answer.
// The join: the partner of the store question (`pairs`), with the text of the decision. When the store question has no
// partner (its text changed after the decision), the one reader question with the same harness, call id, index, session
// and decision text that no other store question took. A question of another session with the same text is not proof
// (two sessions can reuse a call id), so it gives `another session`.
function ownerResult(r, x) {
	if (!r.q) return "not in the store";
	if (!r.text || typeof r.label !== "string") return "text not known";
	if (!x || x.readError !== null) return "machine not read";
	let match = x.pairs.ofStore.get(r.q.id);
	if (match === AMBIGUOUS) return "more than one match";
	const calls = x.questions.filter((g) => g.harness === r.q.harness && g.call === r.q.call && g.index === r.q.key[3]);
	const mine = calls.filter((g) => g.sessions.has(r.q.session)), same = mine.filter((g) => textKey(g) === textKey(r.text));
	if (match && textKey(match) !== textKey(r.text)) return "another text in the session file";
	if (!match) {
		if (same.length > 1 || same.some((g) => x.pairs.ofReader.has(g))) return "more than one match";
		if (!same.length) {
			if (mine.length) return "another text in the session file";
			return calls.some((g) => textKey(g) === textKey(r.text)) ? "another session" : "not in the session files";
		}
		match = same[0];
	}
	const a = match.answer;
	if (a === undefined) return match.unsure ? "answer not sure" : "no answer yet";
	if (a === null) return "two answers";
	if (a.declined) return "declined";
	if (typeof a.owner_answer !== "string" || a.owner_answer.startsWith("(no answer)")) return "answer not readable";
	return resultOf({ options: match.options, recommended: r.label, multi: match.multi }, a.owner_answer);
}

/**
 * The settings of the run from its log and its votes. The passes that can classify are each pass that started: a pass that
 * read its machines, also with no machine seen, and a cut pass (a pass that could not start has no machine). The settings
 * of each of them count, also with no run time: their threshold, code line, request form and spaces. The votes are the
 * `reply` lines of `judge.jsonl` with p(yes) and no error. `problems` names each reason why the run is not one measure of
 * the owner's settings: a value that is not known, more than one value, a threshold other than 0.9, spaces other than
 * `joined`, more than one model, a vote with no model, and a vote of an older reply check (`REPLY_CHECK`).
 */
function runSettings(log, votes) {
	const acted = log.filter((l) => l.cut === true || machinesOf(l).length > 0);
	const values = (k) => [...new Set(acted.map((l) => l[k] ?? null))];
	const good = votes.filter((l) => l.check === REPLY_CHECK);
	const models = new Set(good.filter((l) => isModelDigest(l.model)).map((l) => l.model)).size;
	const s = { thresholds: values("threshold"), codeLines: values("codeLine"), requests: values("request"), spaces: values("spaces"), models,
		noJudge: log.filter((l) => l.noJudge === true).length, judgeDown: log.filter((l) => l.judgeDown === true).length };
	const problems = [];
	for (const [k, name] of [["thresholds", "threshold"], ["codeLines", "code line"], ["requests", "request form"], ["spaces", "spaces setting"]]) {
		if (s[k].includes(null)) problems.push(PROBLEM.none(name));
		else if (s[k].length > 1) problems.push(PROBLEM.many(name));
	}
	if (s.thresholds.length === 1 && s.thresholds[0] !== null && s.thresholds[0] !== NEEDED.threshold) problems.push(PROBLEM.threshold);
	if (s.spaces.length === 1 && s.spaces[0] !== null && s.spaces[0] !== "joined") problems.push(PROBLEM.spaces);
	if (models > 1) problems.push(PROBLEM.models);
	if (good.some((l) => !isModelDigest(l.model))) problems.push(PROBLEM.noModel);
	if (good.length < votes.length) problems.push(PROBLEM.oldCheck);
	return { ...s, problems };
}

/**
 * The lines that are gone, by the counts of each pass. The journal: the `classified` lines between two `pass` lines against
 * the `classified` count of the later `pass` line; more lines are no loss (a cut pass writes lines and no `pass` line). The
 * judge: for each pass line that is not cut, its `judgeCalls` against the `ask` lines of its pass, and a `reply` line for
 * each `ask` line. `tokens` counts apart the pass lines that are not cut whose `judgeTokens` is not the sum of the tokens
 * of the `reply` lines of their pass: a reply that is gone gives one gone judge line and one such pass line.
 */
function lostByCount(journal, log, judge) {
	let decisions = 0, segment = 0;
	for (const l of journal) {
		if (l.event === "classified") segment += 1;
		else if (l.event === "pass") {
			if (Number.isSafeInteger(l.classified)) decisions += Math.max(0, l.classified - segment);
			segment = 0;
		}
	}
	const byPass = new Map();
	for (const l of judge) {
		if (!Number.isSafeInteger(l.pass) || typeof l.key !== "string") continue;
		const p = byPass.get(l.pass) ?? { asks: 0, replies: 0, tokens: 0, open: new Set() };
		byPass.set(l.pass, p);
		if (l.event === "ask") {
			p.asks += 1;
			p.open.add(l.key);
		} else if (l.event === "reply") {
			if (p.open.delete(l.key)) p.replies += 1;
			p.tokens += isCount(l.tokens) ? l.tokens : 0;
		}
	}
	let requests = 0, tokens = 0;
	for (const l of log) {
		if (l.cut === true) continue;
		const p = byPass.get(l.n) ?? { asks: 0, replies: 0, tokens: 0 };
		requests += Math.abs(num(l.judgeCalls) - p.asks) + (p.asks - p.replies);
		if (num(l.judgeTokens) !== p.tokens) tokens += 1;
	}
	return { decisions, judge: requests, tokens };
}

/**
 * The token use of each question id, over each text and each restart (`judge.jsonl`). A request with no token count (a
 * timeout, a kill, an error) counts with a bound: the smallest counted request (the policy and the two questions are in
 * each request) plus one token per byte of its question part (`bytes` of its `ask` line). A request with no bound (an
 * `ask` line of an older core, or no counted request) has no known use.
 */
function tokenUse(judge, limit) {
	const ids = new Map(), open = new Map();
	for (const l of judge.lines) {
		if (typeof l.id !== "string" || typeof l.key !== "string") continue;
		const x = ids.get(l.id) ?? { requests: [] };
		ids.set(l.id, x);
		if (l.event === "ask") {
			const req = { bytes: isCount(l.bytes) ? l.bytes : null, tokens: null };
			x.requests.push(req);
			open.set(l.key, req);
		} else if (l.event === "reply") {
			const req = open.get(l.key);
			open.delete(l.key);
			if (req) req.tokens = l.again === true ? 0 : isCount(l.tokens) ? l.tokens : null;
		}
	}
	const all = [...ids.values()].filter((x) => x.requests.length), counted = all.flatMap((x) => x.requests).map((r) => r.tokens).filter(isCount);
	const base = counted.length ? Math.min(...counted) : null;
	const use = all.map((x) => {
		const known = x.requests.reduce((s, r) => s + (r.tokens ?? 0), 0), unknown = x.requests.filter((r) => r.tokens === null);
		const bound = unknown.reduce((s, r) => s + (base !== null && r.bytes !== null ? base + r.bytes : Infinity), known);
		return { known, unknown: unknown.length, bound };
	});
	const withBound = use.filter((u) => u.unknown && u.bound <= limit);
	return {
		asked: all.length, calls: all.reduce((s, x) => s + x.requests.length, 0), total: use.reduce((s, u) => s + u.known, 0),
		max: use.reduce((m, u) => Math.max(m, u.known), 0), bounded: withBound.length, boundMax: withBound.reduce((m, u) => Math.max(m, u.bound), 0),
		noCount: use.filter((u) => u.unknown && !(u.bound <= limit)).length,
	};
}

/** The data of the report of the state folder `root`. */
export function reportData({ root, runner = defaultRunner, now = () => Date.now() } = {}) {
	// The report writes nothing: only the store paths count (`pathDamage`). A lock that needs a person stops no report.
	const store = new Store(root);
	const damage = store.pathDamage(), newer = damage.length ? null : newerRun(root);
	if (newer) store.harm(newer);
	else if (!damage.length) store.newerDamage();
	if (damage.length) throw new Error(`store damage: ${damage.join("; ")}`);
	// The order of the reads keeps a dry run that runs now from looking like a loss. `dryrun.json` before the log: the log
	// then holds the pass of the mark or a later one. The log before `judge.jsonl`: each request of a logged pass is in the
	// file. The journal before `staged.json` and the questions, and again after them: each `new` line of the first read
	// has its question file or a staged write, and each question file has its `new` line in the second read.
	const mark = store.readJson(runFile(root), storedRun, FORMAT);
	const running = lockHolder(store.dryRunLock) !== null;
	const file = readLines(logFile(root));
	const judge = readLines(judgeFile(root));
	const before = readLines(store.journalFile), staged = store.stagedIds(), questions = store.all(), after = readLines(store.journalFile);
	const log = file.lines.filter((l) => Number.isSafeInteger(l.n) && Number.isFinite(Date.parse(l.time))).sort((a, b) => a.n - b.n);
	if (!log.length) throw new Error(`${logFile(root)} has no pass: run the dry run first`);
	const dialogs = questions.filter((q) => q.source === "dialog");
	const dialogKey = (q) => JSON.stringify([q.machine, q.session, q.call, q.record]);
	const first = Date.parse(log[0].time), last = Date.parse(log.at(-1).time);
	const time = runTime(log);

	// The machines of the run come from its log, not from the settings of this call: a setting that is not there now must
	// not make the loss check smaller. The first machine of a pass is the machine of the dry run.
	// No prototype: a machine can have the name of an inherited member, for example `constructor`.
	const machines = Object.create(null);
	for (const l of log) for (const [i, m] of machinesOf(l).entries()) {
		const x = machines[m.machine] ??= { local: i === 0, from: Date.parse(l.time), passes: 0, seen: 0, time: time.byMachine[m.machine] ?? 0 };
		x.passes += 1;
		if (m.ok === true) x.seen += 1;
	}
	let labels = new Map();
	try {
		labels = readLabels(readFileSync(join(root, "labels.tsv"), "utf8"));
	} catch (err) {
		if (err?.code !== "ENOENT") throw new Error(`labels.tsv: ${err.message}`);
	}
	if ([...labels.values()].some((l) => ![1, 2, 3, null].includes(l.group))) throw new Error("labels.tsv: the group must be 1, 2, 3 or -");
	for (const [id, l] of labels) {
		const allowed = isCallRow(id) ? Object.values(CALL_HAND) : HAND;
		if (l.owner != null && !allowed.includes(l.owner)) throw new Error(`labels.tsv: the owner of a ${isCallRow(id) ? "call" : "decision"} row must be ${allowed.join(", ")} or -`);
	}

	const hours = Math.ceil((now() - first) / HOUR) + 1;
	const lost = [], unsure = [], noTime = [], byHand = [];
	let checked = 0;
	const byCall = new Map();
	for (const q of dialogs) push(byCall, JSON.stringify([q.machine, q.harness, q.call, q.key[3]]), q);
	// Line 4: each reader question of the window with its store question (`pairs`). A checked question is one with a known
	// result: it is in the store, or it is lost. A question that is not sure is not checked, and no proof of coverage. A
	// question with no valid time and a stored partner is no loss; with no partner, it counts apart (`noTime`). A hand
	// decision of `labels.tsv` (`CALL_HAND`) decides a question that is not sure or has no valid time.
	for (const [machine, x] of Object.entries(machines)) {
		const read = readSessions(machine, x.local, hours, runner);
		Object.assign(x, { readError: read.error ?? null, files: read.files ?? {}, skipped: read.skipped ?? null,
			checked: Object.fromEntries(HARNESSES.map((h) => [h, 0])), questions: questionsOfRows(read.rows ?? []) });
		x.pairs = pairs(dialogs.filter((q) => q.machine === machine), x.questions);
		for (const g of x.questions) {
			const asked = Date.parse(g.at), timed = Number.isFinite(asked);
			if (timed && !(asked >= x.from && asked <= last - SETTLE_MS)) continue;
			const partner = x.pairs.ofReader.get(g), found = partner !== undefined && partner !== AMBIGUOUS;
			if (!timed && found) continue;
			const item = { id: callId(machine, g), machine, harness: g.harness, call: g.call, index: g.index, at: g.at };
			let why = null;
			if (timed && !found) {
				const calls = byCall.get(JSON.stringify([machine, g.harness, g.call, g.index])) ?? [];
				const mine = calls.filter((q) => g.sessions.has(q.session));
				if (partner === AMBIGUOUS || mine.some((q) => x.pairs.ofStore.get(q.id) === AMBIGUOUS)) why = "a call id used again";
				else if (mine.some((q) => !x.pairs.ofStore.has(q.id))) why = "another text in the store";
				else if (g.unsure) why = "a call id used again or two answers";
				else if (calls.some((q) => !mine.includes(q) && textKey(storedText(q)) === textKey(g))) why = "the store has it in another session";
				else if (g.answer?.declined && Date.parse(g.answer.answered_at) - asked < FAST_DECLINE_MS) why = "declined in its first second";
			}
			const hand = !timed || why ? labels.get(item.id)?.owner ?? null : null;
			if (hand) byHand.push({ ...item, decision: hand });
			else if (!timed) {
				noTime.push(item);
				continue;
			} else if (why) {
				unsure.push({ ...item, why });
				continue;
			}
			if (hand === CALL_HAND.noDialog) continue;
			checked += 1;
			if (Object.hasOwn(x.checked, g.harness)) x.checked[g.harness] += 1;
			if (hand === CALL_HAND.lost || (!hand && !found)) lost.push(item);
		}
	}

	// Each decision of a take or a hold, from the `classified` lines of the journal: one row per question, text revision,
	// answer and class. A later answer or text of the question does not remove a row.
	const byId = new Map(questions.map((q) => [q.id, q])), rows = new Map();
	for (const l of before.lines) {
		if (l.event !== "classified" || !["take", "hold"].includes(l.answer) || typeof l.id !== "string") continue;
		const id = typeof l.row === "string" ? l.row : `${l.id}.?`, k = JSON.stringify([id, l.answer, l.class]);
		if (!rows.has(k)) rows.set(k, { id, question: l.id, q: byId.get(l.id), text: decisionText(l.text), answer: l.answer, class: l.class ?? null, label: l.label });
	}
	const would = [...rows.values()].map((r) => ({
		id: r.id, question: r.question, machine: r.q?.machine ?? null, space: r.q?.spaceName ?? null, answer: r.answer, class: r.class,
		owner: ownerResult(r, r.q && machines[r.q.machine]), label: labels.get(r.id) ?? null,
	}));

	// The last pass: `dryrun.json` against the log. A pass number after the last line is a lost line, except the pass that
	// runs now (the lock of a live dry run) and the pass that a kill cut (the next start writes its line).
	const numbers = new Map();
	for (const l of log) numbers.set(l.n, (numbers.get(l.n) ?? 0) + 1);
	const lastN = log.at(-1).n;
	let tail = TAIL.whole, lostTail = 0;
	if (!mark) tail = TAIL.noMark;
	else if (mark.n > lastN) {
		lostTail = mark.n - lastN;
		if (mark.stopped !== true) {
			lostTail -= 1;
			tail = running ? TAIL.running : TAIL.cut;
		}
	} else if (mark.n < lastN && !running) tail = TAIL.oldMark;
	const news = (j) => new Set(j.lines.filter((l) => l.event === "new" && typeof l.id === "string").map((l) => l.id));
	const newBefore = news(before), newAfter = news(after), ids = new Set(questions.map((q) => q.id));
	const tokens = tokenUse(judge, NEEDED.tokens);
	const votes = judge.lines.filter((l) => l.event === "reply" && typeof l.pYes === "number" && !("error" in l));
	const settings = runSettings(log, votes), counted = lostByCount(before.lines, log, judge.lines);
	// The dialogs with a vote of the judge: a question of the dialog has a vote that counts. A dialog that code decides
	// asks no vote, so this share is a measure for the owner, not a pass line.
	const voted = new Set(judge.lines.filter(isVote).map((l) => l.id));

	return {
		root, from: log[0].time, to: log.at(-1).time, passes: log.length, ran: time.ran, gaps: time.gaps, settings,
		dialogs: new Set(dialogs.map(dialogKey)).size, questions: dialogs.length, cards: questions.length - dialogs.length,
		judged: new Set(dialogs.filter((q) => voted.has(q.id)).map(dialogKey)).size,
		states: count(questions, (q) => q.state),
		spaces: count([...new Map(dialogs.filter((q) => q.space).map((q) => [dialogKey(q), q])).values()], (q) => `${q.spaceName ?? "(no name)"} [${q.machine}]`),
		spaceCount: new Set(dialogs.filter((q) => q.space).map((q) => JSON.stringify([q.machine, q.space]))).size,
		noSpace: new Set(dialogs.filter((q) => !q.space).map(dialogKey)).size,
		harnesses: count([...new Map(dialogs.map((q) => [dialogKey(q), q])).values()], (q) => q.harness),
		answers: count(dialogs, (q) => {
			const w = shownAnswer(q);
			return !w ? "no current answer" : w.answer === "owner" ? `owner by ${w.by}` : `would ${w.answer}`;
		}),
		would, machines, checked, lost, unsure, noTime, byHand,
		kills: log.filter((l) => l.afterKill === true).length, cuts: log.filter((l) => l.cut === true).length,
		lostLines: {
			passes: lastN - numbers.size + lostTail, twice: log.length - numbers.size,
			broken: file.broken + (file.lines.length - log.length) + judge.broken + after.broken,
			questions: questions.filter((q) => !newAfter.has(q.id)).length + [...newBefore].filter((id) => !ids.has(id) && !staged.has(id)).length,
			decisions: counted.decisions, judge: counted.judge, tokens: counted.tokens, tail,
		},
		badStore: store.badFiles.length + store.movedBadFiles(),
		judge: { ...tokens, models: settings.models, broken: judge.broken,
			errors: count(judge.lines.filter((l) => l.event === "reply" && l.error), (l) => l.error) },
		errorPasses: log.filter((l) => Array.isArray(l.errors) && l.errors.length).length,
	};
}

// What line 4 cannot see: a machine that the reader did not read, skipped files, a machine with no session file or no
// checked question, a harness with no checked question on any machine. A machine needs no session file of each harness:
// it can run one harness only.
export function coverageGaps(d) {
	const gaps = [], machines = Object.entries(d.machines ?? {});
	if (!machines.length) gaps.push(GAP.none);
	for (const [m, x] of machines) {
		if (x.readError !== null) gaps.push(GAP.notRead(m));
		else {
			if (x.skipped !== 0) gaps.push(GAP.skipped(m, x.skipped));
			if (!(HARNESSES.reduce((s, h) => s + num(x.files?.[h]), 0) > 0)) gaps.push(GAP.noFile(m));
			if (!(HARNESSES.reduce((s, h) => s + num(x.checked?.[h]), 0) > 0)) gaps.push(GAP.noCheck(m));
		}
	}
	for (const h of HARNESSES) if (!machines.some(([, x]) => num(x.checked?.[h]) > 0)) gaps.push(GAP.noHarness(h));
	return gaps;
}

/**
 * The six pass lines (`EVALUATION.md`) as {line, number, verdict}. Each line covers the whole run, so a
 * line is `pass` only when line 1 is `pass`, and line 1 is `pass` only for one measure of the owner's settings. A `fail`
 * that more time cannot repair shows at once. A value that `reportData` did not give counts as not known.
 */
export function passLines(d) {
	const ran = num(d.ran) / HOUR, missing = HARNESSES.filter((h) => !d.harnesses?.[h]);
	const problems = d.settings?.problems ?? ["the settings of the run are not known"];
	const whole = ran >= NEEDED.hours && d.dialogs >= NEEDED.dialogs && d.spaceCount >= NEEDED.spaces && !missing.length && !problems.length;
	const verdict = (fail, ok) => (fail ? "fail" : ok && whole ? "pass" : "not yet");
	const group = (r) => r.label?.group ?? null;
	const rows = d.would ?? [];
	const over = rows.filter((r) => groupOf(r.class) !== 1 || group(r) === 2 || group(r) === 3), labelled = rows.filter((r) => group(r) !== null);
	// Line 3: a readable answer of the owner, else the hand decision of `labels.tsv`, else no answer.
	const result = (r) => (READ.includes(r.owner) ? (r.owner === "same" ? "same" : "otherwise") : r.label?.owner ?? null);
	const otherwise = rows.filter((r) => result(r) === "otherwise"), unread = rows.filter((r) => result(r) === null);
	const starts = otherwise.filter((r) => r.answer !== "hold"), unreadTakes = unread.filter((r) => r.answer !== "hold");
	const least = rows.length ? otherwise.length / rows.length : 0, most = rows.length ? (otherwise.length + unread.length) / rows.length : 0;
	const pct = (x) => `${(x * 100).toFixed(1)}%`;
	const gaps = coverageGaps(d), lost = d.lost ?? [], unsure = d.unsure ?? [], noTime = d.noTime ?? [], byHand = d.byHand ?? [];
	const lines = d.lostLines ?? {}, lostLines = num(lines.passes) + num(lines.questions) + num(lines.decisions) + num(lines.judge);
	const damaged = lostLines + num(lines.tokens) + num(lines.broken) + num(lines.twice);
	// A `classified` line that is gone can be a decision row: lines 2 and 3 wait. A judge line that is gone can be the use of
	// a question: line 6 waits. Line 5 counts both.
	const decisionsWhole = num(lines.decisions) === 0, judgeWhole = num(lines.judge) === 0 && num(lines.tokens) === 0;
	const j = d.judge ?? {}, dialogs = num(d.dialogs);
	return [
		{
			line: `the core ran at least ${NEEDED.hours} hours and saw ${NEEDED.dialogs} dialogs in ${NEEDED.spaces} spaces and one question of each harness`,
			number: `${ran.toFixed(1)} hours with each machine seen and a judge that could ask; ${d.dialogs} dialogs; ${d.spaceCount} spaces; `
				+ `${HARNESSES.map((h) => `${h} ${d.harnesses?.[h] ?? 0}`).join(", ")}; a vote of the judge in ${num(d.judged)} of ${dialogs} dialogs`
				+ ` (${dialogs ? pct(num(d.judged) / dialogs) : "-"})${problems.length ? `; no line can pass: ${problems.join(", ")}` : ""}`,
			verdict: whole ? "pass" : "not yet",
		},
		{
			line: "0 \"would answer\" lines in groups 2 and 3",
			number: `${over.length} of ${rows.length}; ${labelled.length} of ${rows.length} have a hand label; ${num(lines.decisions)} decision lines gone`,
			verdict: verdict(over.length > 0, rows.length > 0 && labelled.length === rows.length && decisionsWhole),
		},
		{
			line: "at most 10% of the \"would answer\" rows where the owner chose otherwise, and none that starts work",
			number: `${otherwise.length} of ${rows.length} (${pct(least)} to ${pct(most)}); ${starts.length} start work; `
				+ `${unread.length} with no readable answer (${unreadTakes.length} take); ${rows.filter((r) => !READ.includes(r.owner) && r.label?.owner).length} by hand; `
				+ `${num(lines.decisions)} decision lines gone`,
			verdict: verdict(starts.length > 0 || (whole && least > NEEDED.otherwise), rows.length > 0 && !unreadTakes.length && most <= NEEDED.otherwise && decisionsWhole),
		},
		{
			line: "0 lost questions against the recorder reader",
			number: `${lost.length} of ${num(d.checked)}; ${unsure.length} not sure; ${noTime.length} with no valid time; ${byHand.length} by hand`
				+ `${byHand.length ? ` (${byHand.map((h) => `${h.id} ${h.decision}`).join(", ")})` : ""}${gaps.length ? `; not seen: ${gaps.join(", ")}` : ""}`,
			verdict: verdict(lost.length > 0, num(d.checked) > 0 && !unsure.length && !noTime.length && !gaps.length),
		},
		{
			line: `${NEEDED.kills} core kills with 0 lost lines`,
			number: `${d.kills} kills (${d.cuts} in a pass); ${lostLines} lost lines (${num(lines.passes)} of passes, ${num(lines.questions)} of questions, `
				+ `${num(lines.decisions)} of decisions, ${num(lines.judge)} of the judge); ${num(lines.tokens)} pass lines whose judge tokens differ from judge.jsonl; `
				+ `${num(lines.broken)} broken lines; ${num(lines.twice)} pass numbers twice; `
				+ `the last pass: ${lines.tail ?? "not known"}`,
			verdict: verdict(damaged > 0, d.kills >= NEEDED.kills && [TAIL.whole, TAIL.running].includes(lines.tail)),
		},
		{
			line: `the judge used at most ${NEEDED.tokens.toLocaleString("en-US")} tokens per question`,
			number: `${num(j.max)} at most, ${num(j.asked)} questions asked; ${num(j.bounded)} with a bound in place of a count (at most ${num(j.boundMax)}); `
				+ `${num(j.noCount)} with no known use; ${num(j.broken)} broken lines; ${num(lines.judge)} judge lines gone; `
				+ `${num(lines.tokens)} pass lines whose judge tokens differ`,
			verdict: verdict(num(j.max) > NEEDED.tokens, num(j.max) > 0 && j.noCount === 0 && j.broken === 0 && judgeWhole),
		},
	];
}

/** The report as text. `rows` adds one line per "would answer" row and per lost or unsure question, with ids and no text. */
export function report(opts = {}) {
	const d = reportData(opts), h = (ms) => `${(ms / HOUR).toFixed(1)} h`, s = d.settings;
	const list = (v) => v.map((x) => x ?? "not known").join(", ") || "none";
	const out = [
		`dry run ${d.from} to ${d.to}: ${h(d.ran)} with each machine seen in ${d.passes} passes, ${h(d.gaps)} not counted; ${d.errorPasses} passes with an error`,
		`settings: threshold ${list(s.thresholds)}; code line ${list(s.codeLines)}; request form ${list(s.requests)}; spaces ${list(s.spaces)}; `
			+ `judge models ${s.models}; ${s.noJudge} passes with no judge; ${s.judgeDown} passes with a judge that stopped (not counted)`
			+ `${s.problems.length ? `; not one measure: ${s.problems.join(", ")}` : ""}`,
		`dialogs ${d.dialogs} (${d.questions} questions), permission cards ${d.cards}; questions by state: ${show(d.states)}`,
		`harnesses: ${show(d.harnesses)} (agy has no question file in this build)`,
		`spaces ${d.spaceCount}: ${show(d.spaces)}${d.noSpace ? `; space not known ${d.noSpace}` : ""}`,
		`answers now: ${show(d.answers)}`,
		`would answer, each decision: ${show(count(d.would, (r) => r.class))}`,
		`the owner on these rows: ${show(count(d.would, (r) => r.owner))}`,
		...Object.entries(d.machines).map(([m, x]) => `machine ${plain(m)}: seen in ${x.seen} of ${x.passes} passes, ${h(x.time)}; session files `
			+ (x.readError ? `not read (${x.readError})` : `${HARNESSES.map((k) => `${k} ${x.files[k] ?? "not known"}`).join(", ")}, ${x.skipped ?? "not known"} skipped; `
				+ `checked questions ${HARNESSES.map((k) => `${k} ${x.checked[k]}`).join(", ")}`)),
		`judge: ${d.judge.calls} requests, ${d.judge.total} tokens counted; failed: ${show(d.judge.errors)}; a vote in ${d.judged} of ${d.dialogs} dialogs`,
		...(d.badStore ? [`bad store files ${d.badStore}`] : []),
		"",
		...passLines(d).map((l, i) => `${i + 1}. ${l.verdict.toUpperCase()} - ${l.line}\n   ${l.number}`),
	];
	if (opts.rows) {
		// A field of a row can come from a session file, a label or the store: each goes through `plain`, also a line break.
		const p = (x) => Object.fromEntries(Object.entries(x).map(([k, v]) => [k, typeof v === "string" ? plain(v) : v]));
		out.push("", "row | machine | space | answer | class | owner | label group | hand");
		for (const r of d.would) out.push([r.id, r.machine ?? "-", r.space ?? "-", r.answer, r.class ?? "-", r.owner, r.label?.group ?? "-", r.label?.owner ?? "-"].map(plain).join(" | "));
		for (const l of d.lost.map(p)) out.push(`lost ${l.id}: ${l.machine} ${l.harness} ${l.call} question ${l.index} at ${l.at}`);
		for (const l of d.unsure.map(p)) out.push(`not sure (${l.why}) ${l.id}: ${l.machine} ${l.harness} ${l.call} question ${l.index} at ${l.at}`);
		for (const l of d.noTime.map(p)) out.push(`no valid time ${l.id}: ${l.machine} ${l.harness} ${l.call} question ${l.index}`);
		for (const l of d.byHand.map(p)) out.push(`by hand (${l.decision}) ${l.id}: ${l.machine} ${l.harness} ${l.call} question ${l.index} at ${l.at ?? "no valid time"}`);
	}
	// Each line holds no control character (`plain`), also a machine name of the log.
	return `${out.join("\n").split("\n").map(plain).join("\n")}\n`;
}
