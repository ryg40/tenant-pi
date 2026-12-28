#!/usr/bin/env node
// Stop hook for Antigravity CLI (agy): the carried goal of a coordinator (packages/tenantext/extensions/goal/carry.ts).
// A coordinator handoff gives the goal of the owner to the new coordinator. At each turn end of that coordinator this
// hook gives the goal back to the model with the text of the Pi extension, until a GOAL-MET line, and applies a typed
// `/carried-goal status|pause|resume|clear` line of the owner (the skill carried-goal). At the context limit of the owner
// it orders the handoff first (packages/tenantext/extensions/goal/limit.ts). It does nothing outside a
// coordinator terminal of the Herdr app and in an `agy -p` run, which inherits that terminal. Every fault prints {"decision":"stop"}: the turn ends.
import { readFileSync, realpathSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { printRun } from "./print-run.mjs";

const STOP = { decision: "stop" };
const MAX_INPUT = 4 * 1024 * 1024;

async function readInput() {
	const chunks = [];
	let size = 0;
	for await (const chunk of process.stdin) {
		size += chunk.length;
		if (size > MAX_INPUT) throw new Error("hook input too large");
		chunks.push(chunk);
	}
	return JSON.parse(Buffer.concat(chunks).toString() || "{}");
}

async function decide(input) {
	if (!process.env.HC_TERMINAL_ID || printRun()) return STOP;
	const here = dirname(realpathSync(fileURLToPath(import.meta.url)));
	const carry = await import(pathToFileURL(join(here, "..", "..", "tenantext", "extensions", "goal", "carry.ts")).href);
	const me = await carry.whereAmI(String(input.conversationId ?? "")); // first: a task pane reads no transcript
	if (!me) return STOP;
	const path = carry.agyTranscript(input);
	if (!path) return STOP; // No transcript: the holds cannot be counted, so none starts.
	const text = readFileSync(path, "utf8");
	const typed = carry.agyWord(text, path);
	// A typed word counts once: the record changes after it, so a later turn end of the same turn skips it.
	if (typed && carry.unapplied(me, typed.at)) {
		carry.command(me, typed.word);
		if (typed.word !== "resume") return STOP;
	}
	// An interrupt of the owner (Esc), an error, a token budget or an invocation limit of agy ends the turn.
	if (/CANCEL|ERROR|MAX_|HALTED/.test(String(input.terminationReason ?? ""))) return STOP;
	const goal = async () => {
		const found = await carry.held(me);
		if (!found) return STOP;
		const out = await carry.decide(me, carry.agyTurn(text, path, input, found.goal), found);
		return out.hold ? { decision: "continue", reason: out.hold } : STOP;
	};
	const limit = await import(pathToFileURL(join(here, "..", "..", "tenantext", "extensions", "goal", "limit.ts")).href);
	// A subagent has its own conversation in the terminal of the coordinator: no order for it.
	const due = async () => (input.rootConversationId ?? input.conversationId) === input.conversationId
		? limit.handoffOrder(String(input.conversationId ?? ""), () => carry.agyTokens(text)) : undefined;
	return limit.limitFirst(String(input.finalModelOutput ?? ""), goal, due, reason => ({ decision: "continue", reason }));
}

let output = STOP;
try {
	output = await decide(await readInput());
} catch (error) {
	// The message of JSON.parse holds text of its input: only the class then.
	process.stderr.write(`[agy-kit] goal-carry: ${error instanceof SyntaxError ? error.name : error?.message}\n`);
	output = STOP;
}
process.stdout.write(`${JSON.stringify(output)}\n`);
