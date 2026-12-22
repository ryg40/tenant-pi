// classify(question, space, {votes}) -> {class, group, by, answer, reason}
// Order: facts from code, vetoes from code, two judge votes (or one scored vote), doubt to the owner.
// Commandr only ever takes the recommended option; it never takes another one.
// This build has no grant: a group 2 veto and two yes votes with a group 2 class each give the owner.
import { bareLabel, facts, groupOf, vetoes } from "./rules.mjs";
import { isScored, readScored, readVote, votes as judgeVotes } from "./judge.mjs";

const result = (cls, by, answer, reason) => ({ class: cls, group: groupOf(cls), by, answer, reason });

// The code line (setting `codeLine`). `veto` (default): code stops what a veto names and the votes decide the rest.
// `local`, for a measure only: the votes decide only when no veto matches and the recommended label starts with a
// local verb. Each other option goes to the owner.
export const CODE_LINES = Object.freeze(["veto", "local"]);
export const LOCAL_VERBS = Object.freeze(new Set("start run review read write commit merge wait hold keep rename add fix check collect continue retry compare list show draft plan test split rebase branch".split(" ")));
function codeLineOf(opts) {
	const line = opts?.codeLine ?? "veto";
	if (!CODE_LINES.includes(line)) throw new Error(`codeLine must be one of ${CODE_LINES.join(", ")}`);
	return line;
}

// Code alone: a final result, or null when the question needs the two votes.
// Each veto gives the owner; a group 3 veto names the class before a group 2 veto.
export function precheck(question, space, opts) {
	const line = codeLineOf(opts);
	const f = facts(question, space);
	if (f.problems.length) {
		const p = f.problems[0];
		return { final: result(p.class, p.doubt ? "doubt" : "code", "owner", p.why) };
	}
	const v = vetoes(question, space);
	const veto = v.find((x) => x.group === 3) ?? v[0];
	if (veto) return { final: result(veto.class, "code", "owner", `veto: ${veto.why}`) };
	if (line === "local") {
		const first = (bareLabel(f.recommended.label).toLowerCase().match(/[a-z]+/) ?? [""])[0];
		if (!LOCAL_VERBS.has(first)) return { final: result("not-local", "code", "owner", `first word "${first}" is no local verb`) };
	}
	return { final: null };
}

// The result of a sure yes with the class `cls`: only a group 1 class gives Commandr the answer.
function yesResult(cls, what) {
	const group = groupOf(cls);
	if (group === 1) return result(cls, "votes", cls === "hold" ? "hold" : "take", `${what}, group 1`);
	return result(cls, "votes", "owner", group === 2 ? `group 2 class ${cls}: this build has no grant` : `group 3 class ${cls}`);
}

// Two votes: each must pass `readVote`, else the owner answers (doubt). Only two yes votes with the same group 1 class
// give Commandr the answer.
function voteResult(vs) {
	if (!Array.isArray(vs) || vs.length !== 2) return result(null, "doubt", "owner", "not two votes");
	const read = [vs[0], vs[1]].map(readVote);
	const bad = read.find((r) => r.problem);
	if (bad) return result(null, "doubt", "owner", `vote: ${bad.problem}`);
	const [a, b] = read;
	if (!a.yes && !b.yes) return result(a.class === b.class ? a.class : null, "votes", "owner", "two no votes");
	if (!a.yes || !b.yes) return result(null, "doubt", "owner", "one no vote");
	if (a.class !== b.class) return result(null, "doubt", "owner", `two classes: ${a.class}, ${b.class}`);
	return yesResult(a.class, "two yes votes");
}

// One scored vote in place of the two votes. Yes only when the probability of yes is above the threshold, and a no vote
// only when the probability of no reaches it. Between the two, the judge is not sure: the owner answers (doubt).
function scoredResult(v) {
	const r = readScored(v);
	if (r.problem) return result(null, "doubt", "owner", `vote: ${r.problem}`);
	if (r.pYes > r.threshold) return yesResult(r.class, "a yes vote above the threshold");
	if (1 - r.pYes >= r.threshold) return result(r.class, "votes", "owner", "a no vote");
	return result(null, "doubt", "owner", "the vote is between yes and no");
}

// Neither function throws or rejects: an error inside gives the owner (doubt). The text of a thrown value never throws:
// a value with no text form (`Object.create(null)`) gives a fixed text.
function errorText(e) {
	try {
		const m = e?.message ?? e;
		return (typeof m === "string" ? m : String(m)).slice(0, 200);
	} catch {
		return "a thrown value with no text form";
	}
}
const failed = (e) => result(null, "doubt", "owner", `error: ${errorText(e)}`);

// `opts.votes` is read only after `precheck` gives no final result, so a question that code decides reaches no vote
// function (the core passes a getter). `votes` is a list of two votes, or one scored vote.
export function classify(question, space, opts) {
	try {
		const pre = precheck(question, space, opts);
		if (pre.final) return pre.final;
		const vs = opts?.votes;
		return isScored(vs) ? scoredResult(vs) : voteResult(vs);
	} catch (e) {
		return failed(e);
	}
}

// The full path: code first, then two votes only when code does not decide.
export async function decide(question, space, opts) {
	try {
		const pre = precheck(question, space, opts);
		if (pre.final) return pre.final;
		const vs = await judgeVotes(question, space, { ask: opts?.ask, timeoutMs: opts?.timeoutMs });
		return voteResult(vs);
	} catch (e) {
		return failed(e);
	}
}
