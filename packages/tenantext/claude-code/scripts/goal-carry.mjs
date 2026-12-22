#!/usr/bin/env node
// The carried goal of a coordinator in Claude Code: the hooks of extensions/goal/carry.ts of the kit.
//   node goal-carry.mjs stop     Stop hook: gives the goal of the space back to the model, or lets the turn end
//   node goal-carry.mjs prompt   UserPromptSubmit hook: the typed line /carried-goal status|pause|resume|clear,
//                                and a typed /goal <args> (the goal of the session replaces the carried one)
// The plugin copy has no extensions folder, so the module comes from the kit clone: beside this file in the kit, else
// through the link of the herdr skill (a coordinator of the Herdr app has it). Each fault prints {}: the turn ends, or
// the prompt goes on.
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const MODULE = join("extensions", "goal", "carry.ts");
const MAX_INPUT = 4 * 1024 * 1024;
const KIT_COMMAND = /^\/(?:tenantext:)?carried-goal(?:\s|$)|^\/goal\s+\S/;

function kitModule() {
	const local = join(import.meta.dirname, "..", "..", MODULE);
	if (existsSync(local)) return local;
	for (const base of [process.env.CLAUDE_CONFIG_DIR, join(homedir(), ".claude")]) {
		if (!base) continue;
		try {
			const skill = realpathSync(join(base, "skills", "herdr"));
			if (!skill.endsWith("/packages/tenantext/skills/herdr")) continue;
			const file = join(skill, "..", "..", MODULE);
			if (existsSync(file)) return file;
		} catch {
			// No link in this folder.
		}
	}
	return undefined;
}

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

async function stop(input, carry) {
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
		const file = kitModule();
		if (file) {
			const carry = await import(pathToFileURL(file).href);
			output = mode === "stop" ? await stop(input, carry) : await prompt(input, carry);
		}
	}
} catch {
	output = {};
}
process.stdout.write(`${JSON.stringify(output)}\n`);
