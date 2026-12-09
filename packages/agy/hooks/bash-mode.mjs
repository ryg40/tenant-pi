#!/usr/bin/env node
// PreToolUse hook for Antigravity CLI (agy): bash-mode. While /bash-mode is on for the conversation (or for its root
// conversation, so a subagent follows its session), it denies the built-in file, search and web tools and a read_file
// of a file that is not an image. Every other path prints "allow": agy then applies its normal permission policy.
// A fault here never blocks a session.
//
// Input: {"conversationId": "...", "rootConversationId": "...", "toolCall": {"name": "...", "args": {...}}}.
// The state is one file for each conversation in agyStateDir() of the shared rules; the skill bash-mode writes it.
import { realpathSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(realpathSync(fileURLToPath(import.meta.url)));
const rulesFile = join(here, "..", "..", "tenantext", "claude-code", "scripts", "bash-mode-rules.mjs");

let output = { decision: "allow" };
try {
	const chunks = [];
	for await (const chunk of process.stdin) chunks.push(chunk);
	const input = JSON.parse(Buffer.concat(chunks).toString() || "{}");
	const { agyStateDir, isOn, refusal } = await import(pathToFileURL(rulesFile).href);
	const dir = agyStateDir();
	if (isOn(dir, input?.conversationId) || isOn(dir, input?.rootConversationId)) {
		const reason = refusal("agy", String(input?.toolCall?.name ?? ""), input?.toolCall?.args);
		if (reason) output = { decision: "deny", reason };
	}
} catch (error) {
	process.stderr.write(`[agy-kit] bash-mode: ${error?.message || error}\n`);
	output = { decision: "allow" };
}
process.stdout.write(`${JSON.stringify(output)}\n`);
