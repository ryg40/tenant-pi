#!/usr/bin/env node
// The carried goal of a coordinator in Claude Code: the hooks of extensions/goal/carry.ts of the kit.
//   node goal-carry.mjs stop     Stop hook: at the context limit (extensions/goal/limit.ts) orders the handoff, else
//                                gives the goal of the space back to the model, or lets the turn end
//   node goal-carry.mjs prompt   UserPromptSubmit hook: the typed line /carried-goal status|pause|resume|clear,
//                                and a typed /goal <args> (the goal of the session replaces the carried one)
// Each fault prints {}: the turn ends, or the prompt goes on.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { contextSize, goalModule } from "./context-limit.mjs";

const MAX_INPUT = 4 * 1024 * 1024;
const KIT_COMMAND = /^\/(?:tenantext:)?carried-goal(?:\s|$)|^\/goal\s+\S/;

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

async function goalStop(input, carry) {
	// With no prompt_id the holds of this turn cannot be counted, so none starts.
	if (!input.prompt_id || !carry.anyOpen()) return {};
	const me = await carry.whereAmI(String(input.session_id ?? ""));
	const found = me && await carry.held(me);
	if (!found) return {};
	const turn = carry.claudeTurn(readFileSync(String(input.transcript_path), "utf8"), input, found.goal);
	const out = await carry.decide(me, turn, found);
	if (out.hold) return { decision: "block", reason: out.hold };
	return out.notice ? { systemMessage: out.notice } : {};
}

/** The order to hand off at the context limit. None for a subagent, a named task agent or an SDK run, which inherit the
 *  terminal of the coordinator, and none while a dialog is open or handoff.py runs. */
async function handoff(input, limit) {
	if (input.agent_id || (input.agent_type !== undefined && input.agent_type !== "coordinator")
		|| /^sdk-/.test(String(process.env.CLAUDE_CODE_ENTRYPOINT ?? ""))) return undefined;
	let context; // Read only for a coordinator with a limit.
	const size = () => (context ??= contextSize(String(input.transcript_path))).tokens;
	const runs = (input.background_tasks ?? []).some(task => task?.status === "running" && /\bhandoff\.py\b/.test(String(task.command)));
	return limit.handoffOrder(String(input.session_id ?? ""), size, () => context.asking || runs);
}

async function stop(input, carry) {
	const file = goalModule("limit.ts");
	if (!file) return goalStop(input, carry); // A kit clone from before the limit check.
	const limit = await import(pathToFileURL(file).href);
	return limit.limitFirst(String(input.last_assistant_message ?? ""), () => goalStop(input, carry), () => handoff(input, limit),
		reason => ({ decision: "block", reason }));
}

async function prompt(input, carry) {
	const word = carry.typedLine(String(input.prompt ?? ""));
	if (!word) return {};
	const me = await carry.whereAmI(String(input.session_id ?? ""));
	if (word === "own") {
		// The owner typed a /goal of this session: it replaces the carried goal. The prompt goes on to Claude Code.
		const found = me && await carry.held(me);
		const out = found ? await carry.decide(me, { own: true }, found) : {};
		return out.notice ? { systemMessage: out.notice } : {};
	}
	if (!me) return { decision: "block", reason: "No carried goal here: this terminal is no coordinator of a Herdr space, or its handoff runs." };
	const line = carry.command(me, word);
	// A resumed goal goes on in this turn: the prompt runs, and the Stop hook gives the goal at its end.
	if (word === "resume" && line === "Goal active.") return {};
	return { decision: "block", reason: line };
}

let output = {};
try {
	const mode = process.argv[2];
	const input = await readInput();
	const typed = mode === "prompt" && KIT_COMMAND.test(String(input.prompt ?? "").trim());
	if (process.env.HC_TERMINAL_ID && (mode === "stop" || typed)) {
		const file = goalModule("carry.ts");
		if (file) {
			const carry = await import(pathToFileURL(file).href);
			output = mode === "stop" ? await stop(input, carry) : await prompt(input, carry);
		}
	}
} catch {
	output = {};
}
process.stdout.write(`${JSON.stringify(output)}\n`);
