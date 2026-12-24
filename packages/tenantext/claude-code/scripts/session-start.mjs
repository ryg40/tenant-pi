#!/usr/bin/env node
// SessionStart and SubagentStart hook. Gives the rule block as additional context at each
// start of a session (also after resume, /clear, compaction and a fork) and of a subagent.
// It prints the block first and writes the log of the main session after that, so a failed
// write cannot remove the rules. Never calls a model. Exits 0 on every path so a failure
// here cannot block a session.
import { RULES_BLOCK, RULES_VERSION, estimateTokensFromText } from "./rules.mjs";
import { lastInjectionPath, loadSettings, writeJson } from "./settings.mjs";

async function readInput() {
	try {
		const chunks = [];
		for await (const chunk of process.stdin) chunks.push(chunk);
		return JSON.parse(Buffer.concat(chunks).toString()) ?? {};
	} catch {
		return {};
	}
}

const input = await readInput();
// Claude Code drops the context when this name is not the event that ran the hook.
const hookEventName = input.hook_event_name === "SubagentStart" ? "SubagentStart" : "SessionStart";
const { rules } = loadSettings();

process.stdout.write(
	`${JSON.stringify(rules ? { hookSpecificOutput: { hookEventName, additionalContext: RULES_BLOCK } } : {})}\n`,
);

// The log is the state of the main session, so a subagent writes none.
if (hookEventName === "SessionStart") {
	try {
		writeJson(lastInjectionPath(), {
			at: new Date().toISOString(),
			source: input.source ?? "startup",
			injected: rules,
			sessionId: input.session_id ?? null,
			...(rules ? { rulesVersion: RULES_VERSION, tokens: estimateTokensFromText(RULES_BLOCK) } : {}),
		});
	} catch {
		// Only /plain status reads the log.
	}
}
