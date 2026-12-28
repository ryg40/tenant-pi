// The context size of a Claude Code session, and the files of the kit package that the plugin copy does not hold.
import { closeSync, existsSync, fstatSync, openSync, readSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const TAIL = 8 * 1024 * 1024;

// `path` in packages/tenantext. The plugin copy has no extensions folder, and often no skills, so the file comes from the
// kit clone: beside this file in the kit, else through the link of the herdr skill (a coordinator of the Herdr app has it).
export function kitFile(path) {
	const local = join(import.meta.dirname, "..", "..", path);
	if (existsSync(local)) return local;
	for (const base of [process.env.CLAUDE_CONFIG_DIR, join(homedir(), ".claude")]) {
		if (!base) continue;
		try {
			const skill = realpathSync(join(base, "skills", "herdr"));
			if (!skill.endsWith("/packages/tenantext/skills/herdr")) continue;
			const file = join(skill, "..", "..", path);
			if (existsSync(file)) return file;
		} catch {
			// No link in this folder.
		}
	}
	return undefined;
}

export const goalModule = name => kitFile(join("extensions", "goal", name));

/**
 * The context of the session in tokens: the input side of its last model reply, from the last 8 MiB of the transcript.
 * `asking` is true while a question dialog has no answer. No size after a compaction before the next reply, and none
 * from the rows of a subagent or of an API error.
 */
export function contextSize(path) {
	const fd = openSync(path, "r");
	let text;
	try {
		const size = fstatSync(fd).size;
		const tail = Buffer.alloc(Math.min(size, TAIL));
		readSync(fd, tail, 0, tail.length, size - tail.length);
		text = tail.toString("utf8");
	} finally {
		closeSync(fd);
	}
	let tokens, question;
	for (const line of text.split("\n")) {
		if (!line.includes('"usage"') && !line.includes('"compact_boundary"')) continue;
		let row;
		try { row = JSON.parse(line); } catch { continue; } // A cut first line, or a line in flight.
		if (!row || row.isSidechain || row.isApiErrorMessage) continue;
		if (row.type === "system" && row.subtype === "compact_boundary") tokens = undefined;
		if (row.type !== "assistant" || !row.message?.usage) continue;
		const { input_tokens = 0, cache_read_input_tokens = 0, cache_creation_input_tokens = 0 } = row.message.usage;
		tokens = input_tokens + cache_read_input_tokens + cache_creation_input_tokens || tokens;
		const parts = Array.isArray(row.message.content) ? row.message.content : [];
		question = parts.find(part => part?.type === "tool_use" && part.name === "AskUserQuestion")?.id ?? question;
	}
	return { tokens, asking: question !== undefined && !text.includes(`"tool_use_id":"${question}"`) };
}

/** True while the order to hand off comes at this turn end or its handoff runs (handoffPending of extensions/goal/limit.ts). */
export async function handoffPending(input) {
	const file = process.env.HC_TERMINAL_ID && goalModule("limit.ts");
	if (!file) return false;
	const limit = await import(pathToFileURL(file).href);
	return limit.handoffPending(String(input.session_id ?? ""), () => contextSize(input.transcript_path).tokens);
}
