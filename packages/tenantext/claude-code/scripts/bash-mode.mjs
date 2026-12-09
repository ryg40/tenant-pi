#!/usr/bin/env node
// Backs the /bash-mode command and its PreToolUse hook.
//   node bash-mode.mjs [status|on|off|help]   the command; prints Markdown to relay verbatim
//   node bash-mode.mjs hook                   the PreToolUse hook; reads the hook input on stdin
// The state is one file for each session: <stateDir()>/bash-mode/<session id>.json. The command takes the
// session id from CLAUDE_CODE_SESSION_ID; the hook takes session_id of its input.
// The hook prints {} on every path except a refusal, so a failure here cannot block a session.
import { join } from "node:path";

async function hook() {
	let reason;
	try {
		const chunks = [];
		for await (const chunk of process.stdin) chunks.push(chunk);
		const input = JSON.parse(Buffer.concat(chunks).toString() || "{}");
		const [{ isOn, refusal }, { stateDir }] = await Promise.all([
			import("./bash-mode-rules.mjs"),
			import("./settings.mjs"),
		]);
		if (isOn(join(stateDir(), "bash-mode"), input.session_id)) {
			reason = refusal("claude", String(input.tool_name ?? ""), input.tool_input);
		}
	} catch {
		reason = undefined;
	}
	const output = reason
		? { hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: reason } }
		: {};
	process.stdout.write(`${JSON.stringify(output)}\n`);
}

const HELP = [
	"| Command | Effect |",
	"| --- | --- |",
	"| /bash-mode | Status of this session |",
	"| /bash-mode on | Built-in file, search and web tools off; Read reads images only |",
	"| /bash-mode off | All tools back |",
	"",
	"The switch applies to this session only. A new session, and the session after /clear, start with bash-mode off.",
].join("\n");

async function command(args) {
	const word = args[0] ?? "status";
	const id = process.env.CLAUDE_CODE_SESSION_ID;
	if (!["status", "on", "off"].includes(word)) return HELP;
	const [{ isOn, setOn, statusText, validSessionId }, { stateDir }] = await Promise.all([
		import("./bash-mode-rules.mjs"),
		import("./settings.mjs"),
	]);
	const dir = join(stateDir(), "bash-mode");
	if (!validSessionId(id)) return "bash-mode: no session id (CLAUDE_CODE_SESSION_ID is not set). Nothing changed.";
	if (word !== "status") {
		try {
			setOn(dir, id, word === "on");
		} catch (error) {
			return `bash-mode: the state file was not written (${error?.message || error}). Nothing changed.`;
		}
	}
	return statusText("claude", isOn(dir, id), id);
}

const args = process.argv.slice(2);
if (args[0] === "hook") await hook();
else console.log(await command(args));
