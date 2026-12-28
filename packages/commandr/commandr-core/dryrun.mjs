// The dry run: it calls `pass` with the GLiDE judge again and again in the foreground. It sends no answer.
// Files in the state folder: `dryrun.jsonl` (one line per pass), `dryrun.json` (the pass that runs now), `dryrun.lock`
// (one dry run per state folder), `judge.jsonl` (the judge, glide.mjs).
import { join, resolve } from "node:path";

import { defaultRunner, holdLock, pass, settingState, shownAnswer, Store } from "./core.mjs";
import { glideJudge } from "./glide.mjs";
import { appendLine, FORMAT, FormatStop, newerLine, newerRecord, newerText, readLines, readText } from "./jsonl.mjs";
import { defaultDir } from "./reader.mjs";

// A question that closes between two passes gets no answer of the classifier, and people answer some questions within
// seconds. So the passes are short apart.
export const INTERVAL_S = 10;
export const logFile = (root) => join(root, "dryrun.jsonl");
export const judgeFile = (root) => join(root, "judge.jsonl");
export const runFile = (root) => join(root, "dryrun.json");
const isCount = (v) => Number.isSafeInteger(v) && v > 0;

// `dryrun.json`: the number and the time of the pass that runs now or ran last, the settings of its run, and
// `stopped: true` after a clean end.
export const storedRun = (o) => (o && isCount(o.n) && typeof o.time === "string" && typeof o.run === "string" ? o : null);

/**
 * The stop text when a newer commandr wrote a file of the dry run (`isNewer`), else null. The dry run and its report check
 * it first: an old program would count the lines that it does not know as lost.
 */
export function newerRun(root) {
	for (const [file, find] of [[runFile(root), newerRecord], [logFile(root), newerLine], [judgeFile(root), newerLine]]) {
		const v = find(readText(file), FORMAT);
		if (v !== null) return newerText(file.slice(root.length + 1), v);
	}
	return null;
}

// The counts of the store after a pass. Each stored question counts one time by its state and one time by its answer.
// `noAnswer` is a question with no current answer: no pass saw it open, or its text changed in a pass that did not
// classify it (it was not open then).
const ANSWER = Object.freeze({ take: "wouldTake", hold: "wouldHold", owner: "owner" });
function totals(root, time) {
	const c = { new: 0, open: 0, closed: 0, lost: 0, wouldTake: 0, wouldHold: 0, owner: 0, noAnswer: 0 };
	const store = new Store(root), questions = store.all();
	// Questions that cannot be read are not zero questions: no line gets these counts.
	if (store.damage.length) throw new Error(`store damage: ${store.damage.join("; ")}`);
	for (const q of questions) {
		if (q.firstSeen === time) c.new += 1;
		c[q.state] += 1;
		c[ANSWER[shownAnswer(q)?.answer] ?? "noAnswer"] += 1;
	}
	return c;
}

// The settings of a run that each line names: the threshold and the request form of the judge, the code line and the
// spaces (`COMMANDR_DRY_SPACES`).
const settingsOf = (o) => ({ threshold: o.threshold ?? null, codeLine: o.codeLine ?? null, request: o.request ?? null, spaces: o.spaces ?? null });

// The line of a pass that a kill cut. The store and `judge.jsonl` hold all that this pass did, so its counts come from
// there. `ms` and `files` are not known, and no machine counts as seen (`ok: null`). The machines and the settings come
// from `dryrun.json`.
function cutLine(root, run) {
	const judge = readLines(judgeFile(root)).lines.filter((l) => l.pass === run.n);
	const machines = (Array.isArray(run.machines) ? run.machines : []).filter((m) => typeof m === "string")
		.map((machine) => ({ machine, ok: null, files: null, bad: null }));
	return {
		n: run.n, run: run.run, time: run.time, ms: null, every: run.every ?? null, files: null, ...totals(root, run.time),
		judgeCalls: judge.filter((l) => l.event === "ask").length,
		judgeTokens: judge.reduce((s, l) => s + (isCount(l.tokens) ? l.tokens : 0), 0), ...settingsOf(run),
		machines, errors: ["cut: the dry run ended in this pass"], cut: true, ...(run.afterKill ? { afterKill: true } : {}),
	};
}

/**
 * Runs passes until a signal (SIGINT, SIGTERM, SIGHUP) or, with `once`, one pass. Gives the last line.
 * Before each pass the number and the time of the pass go into `dryrun.json`; after it, one line with this number goes
 * into `dryrun.jsonl`. So a kill at any moment loses no line: the next start finds the number with no line and writes the
 * line of the cut pass first. The first line after an end that was not clean has `afterKill: true`.
 * A pass that throws gives a line with the error, and the run goes on. A pass that could not start (a setting, a damaged
 * store) ends the run with an error. `root` is used as one exact absolute path for each file of the run and of the pass.
 */
export async function dryrun({ env = process.env, root, intervalS = INTERVAL_S, once = false, out = () => {}, runner = defaultRunner,
	now = () => Date.now(), judgeOptions = {} } = {}) {
	root = resolve(root);
	const store = new Store(root, { input: defaultDir(env) });
	// The damage of the store (`layoutDamage`), and of the files and the lock of the dry run: no link and no other type, one
	// name for each file that gets appends, and no lock that needs a person. Each stops the run before its first write.
	const damage = store.layoutDamage();
	if (!damage.length) {
		for (const file of [logFile(root), judgeFile(root)]) store.checkPath(file, false, true);
		for (const file of [runFile(root), store.dryRunLock, `${store.dryRunLock}.takeover`]) store.checkPath(file, false);
		if (!damage.length) store.stuckLock(store.dryRunLock);
		const newer = damage.length ? null : newerRun(root);
		if (newer) store.harm(newer);
	}
	if (damage.length) throw new Error(`store damage: ${damage.join("; ")}`);
	store.init();
	const release = holdLock(store.dryRunLock);
	// A newer commandr can write into this folder between two passes, in a pass or in the wait. So the check comes again
	// before the first write of each pass, before its line and before the mark of a clean end. It ends the run.
	const checkFormat = () => {
		const s = new Store(root), newer = newerRun(root) ?? (s.newerDamage() ? s.damage[0] : null);
		if (newer) throw new FormatStop(`store damage: ${newer}`);
	};
	let stop = false, wake = () => {};
	const onSignal = () => {
		stop = true;
		wake();
	};
	const signals = ["SIGINT", "SIGTERM", "SIGHUP"];
	for (const s of signals) process.on(s, onSignal);
	try {
		checkFormat();
		const judge = glideJudge({ env, file: judgeFile(root), ...judgeOptions });
		const before = store.readJson(runFile(root), storedRun, FORMAT);
		if (store.badFiles.length) throw new Error(`${runFile(root)} cannot be read: move it away`);
		const log = readLines(logFile(root)).lines.filter((l) => isCount(l.n));
		let n = log.reduce((m, l) => Math.max(m, l.n), 0);
		if (before && before.n > n) {
			// The writes that the cut pass left in `staged.json` go to the store first, so the cut line counts them. A pass
			// that holds the lock now stops this; then the next pass finishes them (`Store.replay`).
			try {
				const repair = new Store(root, { repair: true });
				repair.withLock(() => repair.replay());
			} catch (err) {
				if (err instanceof FormatStop) throw err;
				/* the next pass finishes them */
			}
			appendLine(logFile(root), cutLine(root, before));
			out(`pass ${before.n} was cut by the end of the last dry run: its line is written now`);
			n = before.n;
		}
		let afterKill = Boolean(before && before.stopped !== true);
		const run = new Date(now()).toISOString();
		out(`dry run in ${root}, ${once ? "one pass" : `a pass each ${intervalS} s`}; it answers no question.`);
		out(judge.problem ? `It calls no model (${judge.problem}): each question that needs a judge is for the owner.`
			: `It calls a model: for each question that the rules do not decide, it sends the header, the text and the options to ${judge.origin}`);
		for (;;) {
			checkFormat();
			n += 1;
			const start = now(), time = new Date(start).toISOString(), t0 = performance.now();
			// The machines that this pass reads and the settings of the run, before the pass: a cut line names them too.
			const set = settingState(env, root);
			const settings = { threshold: judge.threshold, codeLine: set.dry?.codeLine ?? null, request: judge.request, spaces: set.dry?.spaces ?? null };
			const mark = { n, run, time, every: once ? null : intervalS, machines: set.machines, ...settings, ...(afterKill ? { afterKill } : {}) };
			const save = (extra) => store.writeFile(runFile(root), `${JSON.stringify({ ...mark, ...extra })}\n`);
			save();
			judge.begin(n, settings.codeLine);
			const errors = [];
			let r = null;
			try {
				r = pass({ env, root, runner, now: () => start, getVotes: judge.getVotes });
			} catch (err) {
				if (err instanceof FormatStop) throw err;
				errors.push(`pass: ${String(err?.message ?? err).slice(0, 300)}`);
			}
			checkFormat();
			// A pass that threw read no machine of its list.
			const machines = r ? r.machines.map((m) => ({ machine: m.machine, ok: m.ok, files: m.files, bad: m.bad }))
				: set.machines.map((machine) => ({ machine, ok: false, files: null, bad: null }));
			for (const m of r?.machines ?? []) if (!m.ok) errors.push(`machine ${m.machine}: ${m.error}`);
			for (const d of r?.storeDamage ?? []) errors.push(`store damage: ${d}`);
			if (r?.settingError) errors.push(`setting: ${r.settingError}`);
			const j = judge.counts();
			errors.push(...j.errors.map((e) => `judge: ${e}`));
			// `settingError`: a setting of another machine was bad, so the list may lack a machine. `noJudge`: no address or no key.
			// `judgeDown`: a failure of the server stopped the requests of this pass.
			const line = {
				n, run, time, ms: Math.round(performance.now() - t0), every: mark.every, files: machines.reduce((s, m) => s + (m.files ?? 0), 0),
				...totals(root, time), judgeCalls: j.calls, judgeTokens: j.tokens, ...settings, machines, errors,
				...(r?.settingError ? { settingError: true } : {}), ...(judge.problem ? { noJudge: true } : {}), ...(j.down ? { judgeDown: true } : {}),
				...(afterKill ? { afterKill } : {}),
			};
			appendLine(logFile(root), line);
			afterKill = false;
			out(`${time} pass ${n}: ${line.files} files, ${line.new} new, ${line.open} open, ${line.closed} closed, ${line.lost} lost; `
				+ `would take ${line.wouldTake}, would hold ${line.wouldHold}, owner ${line.owner}, no answer ${line.noAnswer}; `
				+ `judge ${j.calls} calls, ${j.tokens} tokens; ${errors.length} errors`);
			const failed = r && !r.machines.length;
			// A signal that came in the pass waits for the event loop, so it ends this sleep at once.
			if (!once && !failed) await new Promise((resolve) => {
				const timer = setTimeout(resolve, Math.max(1_000, intervalS * 1_000 - (performance.now() - t0)));
				wake = () => {
					clearTimeout(timer);
					resolve();
				};
			});
			if (failed || once || stop) {
				delete mark.afterKill;
				checkFormat();
				save({ stopped: true });
				if (failed) throw new Error(`the pass could not start: ${errors.join("; ")}`);
				return line;
			}
		}
	} finally {
		for (const s of signals) process.off(s, onSignal);
		release();
	}
}
