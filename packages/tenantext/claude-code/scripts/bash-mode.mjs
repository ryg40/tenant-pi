#!/usr/bin/env node
// Backs the /bash-mode command and its PreToolUse hook.
//   node bash-mode.mjs [status|on|off|help]   the command; prints Markdown to relay verbatim
//   node bash-mode.mjs hook                   the PreToolUse hook; reads the hook input on stdin
//   node bash-mode.mjs session-start          the SessionStart hook; reads the hook input on stdin
// The state is one file for each session: <stateDir()>/bash-mode/<session id>.json. The command takes the
// session id from CLAUDE_CODE_SESSION_ID; the hooks take session_id of their input.
// The PreToolUse hook prints {} on every path except a refusal, and the SessionStart hook prints {} unless
// bash-mode is on for the session, so a failure here cannot block a session.
// While bash-mode is on, the command prints the script rule after the status, and the SessionStart hook gives the
// rule again, because a compaction can drop the first copy. A new session id starts with bash-mode off.
import { join } from "node:path";

/** Runs one hook: `decide` gets the rules, the state folder and the hook input, and returns the output. */
async function runHook(decide) {
	let output;
	try {
		const chunks = [];
		for await (const chunk of process.stdin) chunks.push(chunk);
		const input = JSON.parse(Buffer.concat(chunks).toString() || "{}");
		const [rules, { stateDir }] = await Promise.all([
			import("./bash-mode-rules.mjs"),
			import("./settings.mjs"),
		]);
		if (rules.isOn(join(stateDir(), "bash-mode"), input.session_id)) output = decide(rules, input);
	} catch {
		output = undefined;
	}
	process.stdout.write(`${JSON.stringify(output ?? {})}\n`);
}

const hook = () => runHook(({ refusal }, input) => {
	const reason = refusal("claude", String(input.tool_name ?? ""), input.tool_input);
	return reason
		? { hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: reason } }
		: undefined;
});

const sessionStart = () => runHook(({ HARNESS_TOOLS, scriptRule }) => ({
	hookSpecificOutput: {
		hookEventName: "SessionStart",
		additionalContext: [
			`bash-mode is on in this session: ${HARNESS_TOOLS.claude.removed.join(", ")} are off and Read reads only image files. Use the shell tool.`,
			scriptRule(),
		].join("\n\n"),
	},
}));

const HELP = [
	"| Command | Effect |",
	"| --- | --- |",
	"| /bash-mode | Status of this session |",
	"| /bash-mode on | Built-in file, search and web tools off; Read reads images only; prints the script rule |",
	"| /bash-mode off | All tools back |",
	"",
	"The switch applies to this session only. A new session, and the session after /clear, start with bash-mode off.",
].join("\n");

async function command(args) {
	const word = args[0] ?? "status";
	const id = process.env.CLAUDE_CODE_SESSION_ID;
	if (!["status", "on", "off"].includes(word)) return HELP;
	const [{ isOn, setOn, scriptRule, statusText, validSessionId }, { stateDir }] = await Promise.all([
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
	const on = isOn(dir, id);
	return on ? `${statusText("claude", on, id)}\n\n${scriptRule()}` : statusText("claude", on, id);
}

const args = process.argv.slice(2);
if (args[0] === "hook") await hook();
else if (args[0] === "session-start") await sessionStart();
else console.log(await command(args));
