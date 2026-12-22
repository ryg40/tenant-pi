// The report of the gate trial. It reads the shadow record lines of a period and counts, for each cutoff, the
// lines with a gate probability, the lines that the gate would have searched and the fallbacks. It links a line
// to its session file through the session id and the time of the line, and counts whether the session called
// `memory_find` for that prompt. It reads only, writes nothing and prints counts only: no prompt, no session id.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { claudeEdition, home, stateDir } from "./switch.mjs";

export const CUTOFFS = Object.freeze([0.3, 0.5]);
const DAY_FILE = /^shadow-(\d{4}-\d{2}-\d{2})\.jsonl$/;
const FIND = "memory_find";
/** A user prompt more than 10 s from the arrival time of its record line is no match. */
const LINK_WINDOW_MS = 10_000;

function parseLines(text) {
	const out = [];
	for (const raw of text.split("\n")) {
		try {
			const value = JSON.parse(raw);
			if (value && typeof value === "object") out.push(value);
		} catch { /* an empty or broken line */ }
	}
	return out;
}

/** The record lines of the day files from `from` to `to` (UTC dates `YYYY-MM-DD`, both included; "" is open). */
export function readRecords(dir, { from = "", to = "" } = {}) {
	let names = [];
	try { names = readdirSync(dir); } catch { return { files: 0, lines: [] }; }
	const days = names.map((name) => DAY_FILE.exec(name)).filter((m) => m && (!from || m[1] >= from) && (!to || m[1] <= to));
	const lines = days.sort((a, b) => (a[1] < b[1] ? -1 : 1)).flatMap((m) => parseLines(readFileSync(join(dir, m[0]), "utf8")));
	return { files: days.length, lines };
}

/** The session files under each root, two folder levels deep, by session id: `<id>.jsonl` (Claude Code) or `<time>_<id>.jsonl` (Pi). */
export function indexSessions(roots) {
	const byId = new Map();
	const walk = (dir, depth) => {
		let entries = [];
		try { entries = readdirSync(dir, { withFileTypes: true }); } catch { return; }
		for (const entry of entries) {
			const path = join(dir, entry.name);
			if (entry.isDirectory() && depth > 0) walk(path, depth - 1);
			else if (entry.isFile() && entry.name.endsWith(".jsonl")) byId.set(entry.name.slice(0, -6).split("_").pop(), path);
		}
	};
	for (const root of roots) walk(root, 1);
	return byId;
}

/** A tool call of `memory_find`: by its name (Pi, the MCP tool of Claude Code), or inside a codemode script. */
function isFindCall(block) {
	if ((block?.type !== "toolCall" && block?.type !== "tool_use") || typeof block.name !== "string") return false;
	if (block.name.endsWith(FIND)) return true;
	return block.name.endsWith("codemode") && JSON.stringify(block.arguments ?? block.input ?? "").includes(FIND);
}

/** The user prompt times and the `memory_find` call times of one session file of Pi or Claude Code. */
export function sessionEvents(path) {
	let entries;
	try { entries = parseLines(readFileSync(path, "utf8")); } catch { return null; }
	const prompts = [];
	const calls = [];
	for (const entry of entries) {
		const at = Date.parse(entry.timestamp);
		const message = entry.message;
		if (!Number.isFinite(at) || !message || typeof message !== "object" || entry.isSidechain || entry.isMeta) continue;
		// Pi: `type` "message" with a role. Claude Code: `type` "user" or "assistant"; a tool result is a "user" line too.
		const role = entry.type === "message" ? message.role : entry.type;
		const blocks = Array.isArray(message.content) ? message.content : [];
		if (role === "user" && !blocks.some((block) => block?.type === "tool_result")) prompts.push(at);
		else if (role === "assistant" && blocks.some(isFindCall)) calls.push(at);
	}
	return { prompts: prompts.sort((a, b) => a - b), calls };
}

/**
 * Whether the session called `memory_find` between the prompt of the line and the next prompt; null when no prompt matches.
 * The prompt of the line is the user prompt nearest to its arrival time, `at` (the end of the run) less `totalMs`, before
 * or after it: Pi writes the user entry after its `before_agent_start` handlers end, Claude Code before the hook ends.
 */
export function calledFind(record, events) {
	const arrival = Date.parse(record.at) - (Number.isFinite(record.totalMs) ? record.totalMs : 0);
	if (!events || !Number.isFinite(arrival)) return null;
	const distance = (index) => Math.abs(events.prompts[index] - arrival);
	const index = events.prompts.reduce((best, _time, i) => (best < 0 || distance(i) < distance(best) ? i : best), -1);
	if (index < 0 || distance(index) > LINK_WINDOW_MS) return null;
	const start = events.prompts[index];
	const end = events.prompts[index + 1] ?? Infinity;
	return events.calls.some((time) => time >= start && time < end);
}

/**
 * The default session folders: the Pi agent folder and each Pi profile, and in the full edition (`claude`) the Claude
 * Code projects first.
 */
export function defaultSessionRoots(env = process.env, { claude = claudeEdition() } = {}) {
	const roots = [...(claude ? [join(home(env), ".claude", "projects")] : []), join(home(env), ".pi", "agent", "sessions")];
	if (env.PI_CODING_AGENT_DIR) roots.push(join(env.PI_CODING_AGENT_DIR, "sessions"));
	try {
		for (const name of readdirSync(join(home(env), ".pi", "profiles"))) roots.push(join(home(env), ".pi", "profiles", name, "sessions"));
	} catch { /* no profiles */ }
	return roots;
}

const reasonText = (value) => String(value).replace(/[^a-z0-9 ]/gi, "").slice(0, 40) || "unknown";

/**
 * The report text (Markdown). `dir` is the record folder (`stateDir` by default); `roots` the session folders.
 * @param {{env?: Record<string, string|undefined>, dir?: string, from?: string, to?: string, roots?: string[]}} [options]
 */
export function gateReport({ env = process.env, dir = stateDir(env), from = "", to = "", roots = defaultSessionRoots(env) } = {}) {
	const { files, lines } = readRecords(dir, { from, to });
	const gated = lines.filter((line) => line.gate && typeof line.gate === "object");
	const withP = gated.filter((line) => typeof line.gate.p === "number");
	const reasons = new Map();
	for (const line of gated) if (typeof line.gate.p !== "number") reasons.set(reasonText(line.gate.fallback), (reasons.get(reasonText(line.gate.fallback)) ?? 0) + 1);
	const fallbacks = gated.length - withP.length;
	const sessions = indexSessions(roots);
	const cache = new Map();
	const link = (line) => {
		const path = typeof line.session === "string" ? sessions.get(line.session) : undefined;
		if (!path) return null;
		if (!cache.has(path)) cache.set(path, sessionEvents(path));
		return calledFind(line, cache.get(path));
	};
	const called = withP.map((line) => ({ p: line.gate.p, called: link(line) }));
	const out = [
		`# Gate trial report`, "",
		`- Record files: ${files} (${from || "first"} to ${to || "last"}). Lines: ${lines.length}; with a gate answer: ${gated.length}.`,
		`- With a probability: ${withP.length}. Fallback: ${fallbacks}${reasons.size ? ` (${[...reasons].map(([reason, count]) => `${reason}: ${count}`).join(", ")})` : ""}.`,
		`- Linked to a session file: ${called.filter((item) => item.called !== null).length} of ${withP.length} lines with a probability.`, "",
		"| Cutoff | With probability | Gate would search | Fallback | Search, memory_find called | Search, not called | No search, called | No search, not called | Not linked |",
		"| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
	];
	for (const cutoff of CUTOFFS) {
		const count = (search, wasCalled) => called.filter((item) => (item.p >= cutoff) === search && item.called === wasCalled).length;
		const search = called.filter((item) => item.p >= cutoff).length;
		const notLinked = called.filter((item) => item.called === null).length;
		out.push(`| ${cutoff.toFixed(2)} | ${withP.length} | ${search} | ${fallbacks} | ${count(true, true)} | ${count(true, false)} | ${count(false, true)} | ${count(false, false)} | ${notLinked} |`);
	}
	return `${out.join("\n")}\n`;
}

const USAGE = "Usage: gate-report.mjs [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--sessions <folder>]...\n";
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** The command: parse `argv`, print the report. Returns the exit code: 0, or 2 for a bad argument. */
export function main(argv, { env = process.env, stdout = process.stdout, stderr = process.stderr } = {}) {
	const options = { env, from: "", to: "" };
	const roots = [];
	for (let index = 0; index < argv.length; index += 1) {
		const [flag, value] = [argv[index], argv[index + 1]];
		if ((flag === "--from" || flag === "--to") && DATE.test(value ?? "")) options[flag.slice(2)] = value;
		else if (flag === "--sessions" && value) roots.push(value);
		else {
			stderr.write(USAGE);
			return 2;
		}
		index += 1;
	}
	if (roots.length) options.roots = roots;
	stdout.write(gateReport(options));
	return 0;
}
