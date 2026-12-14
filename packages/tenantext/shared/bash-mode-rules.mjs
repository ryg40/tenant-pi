// The rules of bash-mode, shared by the Claude Code hook (bash-mode.mjs), the Pi extension
// (extensions/command-rules/bash-mode.ts) and the agy hook of the full edition, when present.
// While bash-mode is on for a session, the built-in file, search and web tools are off, the shell
// tool stays, and the read tool reads only image files. Skills, subagents and MCP tools stay.
// The script rule tells the agent when a reusable Python script is the right form and where it lives.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { extname, isAbsolute, join } from "node:path";

export const IMAGE_EXTENSIONS = [".png", ".jpg", ".jpeg", ".gif", ".webp"];

// For each harness: the read tool, the key of its path argument, and the built-in tools that go.
export const HARNESS_TOOLS = {
	claude: {
		read: "Read",
		pathKey: "file_path",
		removed: ["Edit", "MultiEdit", "Write", "NotebookEdit", "Glob", "Grep", "LS", "WebFetch", "WebSearch"],
	},
	pi: { read: "read", pathKey: "path", removed: ["edit", "write", "grep", "find", "ls"] },
	// write_file, edit_file and search_web are declared in an agy session (2026-12-08); grep_search, list_dir and
	// read_url_content are tool names in the agy binary that such a session did not declare.
	agy: {
		read: "read_file",
		pathKey: "Path",
		removed: ["write_file", "edit_file", "search_web", "grep_search", "list_dir", "read_url_content"],
	},
};

export function isImagePath(path) {
	return typeof path === "string" && IMAGE_EXTENSIONS.includes(extname(path).toLowerCase());
}

/** The reason to refuse a tool call while bash-mode is on, or undefined when the call may run. */
export function refusal(harness, toolName, input) {
	const tools = HARNESS_TOOLS[harness];
	if (!tools) return undefined;
	if (tools.removed.includes(toolName)) {
		return `bash-mode is on: ${toolName} is off in this session. Use the shell tool.`;
	}
	if (toolName === tools.read && !isImagePath(input?.[tools.pathKey])) {
		return `bash-mode is on: ${toolName} reads only image files (png, jpg, jpeg, gif, webp). Read other files with the shell tool.`;
	}
	return undefined;
}

/** The state folder of agy: AGY_BASH_MODE_DIR, else <XDG_STATE_HOME or ~/.local/state>/agy-bash-mode. */
export function agyStateDir(env = process.env, home = homedir()) {
	if (env.AGY_BASH_MODE_DIR) return env.AGY_BASH_MODE_DIR;
	const state = env.XDG_STATE_HOME && isAbsolute(env.XDG_STATE_HOME) ? env.XDG_STATE_HOME : join(home, ".local", "state");
	return join(state, "agy-bash-mode");
}

/**
 * The folder of the reusable scripts of the user: <XDG_DATA_HOME>/tenant-pi/scripts, by default
 * ~/.local/share/tenant-pi/scripts. A relative XDG_DATA_HOME is not used. The analysis of the skill
 * bash-to-skills (scripts/analyze.py) applies the same rule.
 */
export function scriptsDir(env = process.env, home = homedir()) {
	const data = env.XDG_DATA_HOME;
	return join(typeof data === "string" && isAbsolute(data) ? data : join(home, ".local", "share"), "tenant-pi", "scripts");
}

/** The script rule: the text that tells the agent how to work while bash-mode is on. */
export function scriptRule(dir = scriptsDir()) {
	return [
		"Script rule of bash-mode:",
		"- Run one command or a short pipe directly, for example `git status` or `rg`.",
		"- Make a one-time file edit inline, with no saved file.",
		`- For work with a loop, a condition or parsing that can occur again, use a Python script in \`${dir}\`.`,
		`- First list the scripts: \`head -n 3 "${dir}"/*.py\`. Run or extend a script that fits before you write a new one.`,
		"- A new script has the name `<verb>_<object>.py`, a first docstring line that says what it does, and its values as `argparse` arguments. Keep project paths and secret values out of the code: pass them as arguments or read them from the environment.",
		"- The skill `bash-to-skills` counts the use of these scripts and names the ones to make a skill or a tool.",
	].join("\n");
}

export function validSessionId(id) {
	return typeof id === "string" && /^[A-Za-z0-9_-]{1,128}$/.test(id);
}

/** The state file of one session, or undefined for an id that is not valid. */
export function statePath(dir, id) {
	return validSessionId(id) ? join(dir, `${id}.json`) : undefined;
}

export function isOn(dir, id) {
	const path = statePath(dir, id);
	if (!path) return false;
	try {
		return JSON.parse(readFileSync(path, "utf8"))?.on === true;
	} catch {
		return false;
	}
}

export function setOn(dir, id, on, now = new Date()) {
	const path = statePath(dir, id);
	if (!path) throw new Error(`not a valid session id: ${JSON.stringify(id)}`);
	mkdirSync(dir, { recursive: true });
	writeFileSync(path, `${JSON.stringify({ on, at: now.toISOString() })}\n`, "utf8");
	return path;
}

export function statusText(harness, on, id) {
	const tools = HARNESS_TOOLS[harness];
	return [
		"| Item | Value |",
		"| --- | --- |",
		`| bash-mode | ${on ? "on" : "off"} |`,
		`| session | \`${id}\` |`,
		`| removed while on | ${tools.removed.join(", ")} |`,
		`| ${tools.read} while on | images only (${IMAGE_EXTENSIONS.map((ext) => ext.slice(1)).join(", ")}) |`,
		"| stays | the shell tool, skills, subagents, MCP tools |",
	].join("\n");
}
