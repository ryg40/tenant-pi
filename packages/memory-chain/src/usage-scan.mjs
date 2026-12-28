// The readers of the usage ledger: each turns one source file into counts. They return numbers, dates and opaque ids
// only: no prompt, no memory text and no address. See `usage-report.mjs` for the ledger itself.
//
// A call is `[id, time, uncachedInput, cacheWrite, cacheRead, visibleOutput, reasoning, output, unsplitInput]`. A field
// that the source does not report is `null`, never 0. `output` is the whole output of the call; `unsplitInput` is the
// input of a call whose source does not say how much came from the cache. A recall is `[id, time, notice, entries, resources]`.
import { createReadStream, readdirSync, readFileSync, statSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { createInterface } from "node:readline";
import { parentPort, workerData } from "node:worker_threads";

/** A message that a harness or a kit script sends, not a person: the text starts with one of these tags. */
const NOTICE = /^\s*<(?:herdr-)?task-notification\b/;
/** One recalled entry of the block that the OpenViking recall writes. */
const ENTRY = /<memory uri="([^"]*)" type="([^"]*)"/g;
const RESOURCE = /^viking:\/\/(?:user\/[^/]+\/)?resources(?:\/|$)/;

const number = (value) => (typeof value === "number" && Number.isFinite(value) ? value : null);
const minus = (total, part) => (total === null || part === null ? null : Math.max(0, total - part));

function parse(line) {
	try { return JSON.parse(line); } catch { return null; }
}

/** The text of a message content: a string, a block or a list of blocks. */
export function textOf(value) {
	if (typeof value === "string") return value;
	if (Array.isArray(value)) return value.map(textOf).join("\n");
	return value && typeof value === "object" ? textOf(value.content ?? value.text ?? "") : "";
}

export const isNotice = (text) => NOTICE.test(text);

/** The entries of a recall block, and how many of them are resources (by type or by address). */
export function countEntries(block) {
	let entries = 0, resources = 0;
	for (const match of block.matchAll(ENTRY)) {
		entries += 1;
		if (match[2] === "resources" || RESOURCE.test(match[1])) resources += 1;
	}
	return { entries, resources };
}

function recall(id, time, notice, block) {
	const { entries, resources } = countEntries(block);
	return [id, time, notice, entries, resources];
}

async function eachLine(path, visit) {
	const lines = createInterface({ input: createReadStream(path, { encoding: "utf8", highWaterMark: 1 << 20 }), crlfDelay: Infinity });
	for await (const line of lines) visit(line);
}

/**
 * A Claude Code transcript. One answer has several lines with the same message id; the last one has the final output.
 * A recall block names its prompt through `parentUuid`: a user line, or a `queued_command` for a prompt that came
 * during a turn. Other attachments can stand between the two.
 */
export async function scanClaude(path) {
	const calls = new Map(), recalls = [], nodes = new Map();
	await eachLine(path, (line) => {
		if (line.includes('"type":"assistant"') && line.includes('"usage"')) {
			const entry = parse(line), message = entry?.message, usage = message?.usage;
			if (entry?.type !== "assistant" || !usage || !message.id || message.model === "<synthetic>") return;
			const output = number(usage.output_tokens), reasoning = number(usage.output_tokens_details?.thinking_tokens);
			const before = calls.get(message.id);
			if (before && (before[7] ?? 0) > (output ?? 0)) return;
			calls.set(message.id, [message.id, before?.[1] ?? entry.timestamp, number(usage.input_tokens), number(usage.cache_creation_input_tokens),
				number(usage.cache_read_input_tokens), minus(output, reasoning), reasoning, output]);
			return;
		}
		if (!line.includes('"type":"user"') && !line.includes('"type":"attachment"')) return;
		const entry = parse(line);
		if (!entry?.uuid) return;
		const attachment = entry.type === "attachment" ? entry.attachment : undefined;
		const node = { parent: entry.parentUuid };
		if (entry.type === "user") node.notice = isNotice(textOf(entry.message?.content));
		else if (attachment?.type === "queued_command") node.notice = isNotice(textOf(attachment.prompt));
		nodes.set(entry.uuid, node);
		if (attachment?.type !== "hook_additional_context" || attachment.hookEvent !== "UserPromptSubmit") return;
		const block = textOf(attachment.content);
		if (!block.includes("<openviking-context")) return;
		let prompt = nodes.get(entry.parentUuid);
		for (let hops = 0; prompt && prompt.notice === undefined && hops < 100; hops += 1) prompt = nodes.get(prompt.parent);
		recalls.push(recall(entry.uuid, entry.timestamp, prompt?.notice === true, block));
	});
	return { calls: [...calls.values()], recalls };
}

/**
 * A Pi session. Pi writes the recall block into its recall ledger (`<ledgerDir>/<session id>.json`), not into the
 * session; the key of a ledger entry starts with the id of the user message.
 */
export async function scanPi(path, { ledgerDir = "" } = {}) {
	const calls = [], prompts = new Map();
	let session = "";
	await eachLine(path, (line) => {
		if (!line.includes('"usage"') && !line.includes('"role":"user"') && !line.includes('"type":"session"')) return;
		const entry = parse(line), message = entry?.message;
		if (entry?.type === "session") session = String(entry.id ?? "");
		if (message?.role === "user") prompts.set(entry.id, { time: entry.timestamp, notice: isNotice(textOf(message.content)) });
		const usage = message?.role === "assistant" ? message.usage : undefined;
		if (!usage) return;
		const output = number(usage.output), reasoning = number(usage.reasoning);
		if (!output && !usage.input && !usage.cacheRead && !usage.cacheWrite) return;
		// Pi writes 0 for a cache write that the provider does not report. The OpenAI interfaces report none.
		const cacheWrite = !usage.cacheWrite && String(message.api ?? "").startsWith("openai") ? null : number(usage.cacheWrite);
		calls.push([message.responseId || `${entry.id}:${entry.timestamp}`, entry.timestamp, number(usage.input), cacheWrite,
			number(usage.cacheRead), minus(output, reasoning), reasoning, output]);
	});
	const recalls = [];
	let failed = false;
	if (ledgerDir && /^[\w.-]+$/.test(session)) {
		let ledger;
		try { ledger = JSON.parse(readFileSync(join(ledgerDir, `${session}.json`), "utf8")); } catch (error) {
			failed = error?.code !== "ENOENT"; // no file: no recall in this session
		}
		for (const { key, block } of Array.isArray(ledger?.entries) ? ledger.entries : []) {
			const prompt = prompts.get(String(key).split(":")[0]);
			if (prompt && typeof block === "string") recalls.push(recall(`${session}:${key}`, prompt.time, prompt.notice, block));
		}
	}
	return { calls, recalls, failed };
}

/** An `agy` transcript (`transcript_full.jsonl`). It gives one output number and does not say how much is reasoning. */
export async function scanAgy(path) {
	const conversation = basename(dirname(dirname(dirname(path))));
	const calls = [], recalls = [];
	let notice = false;
	await eachLine(path, (line) => {
		const entry = parse(line);
		if (!entry) return;
		const id = `${conversation}:${entry.step_index}`;
		if (entry.type === "USER_INPUT") notice = isNotice(textOf(entry.content).replace(/^\s*<USER_REQUEST>/, ""));
		else if (entry.type === "PLANNER_RESPONSE") {
			calls.push([id, entry.created_at, number(entry.input_tokens), null, number(entry.cache_read_tokens), null, null, number(entry.output_tokens)]);
		} else if (entry.type === "SYSTEM_MESSAGE") {
			const block = /<openviking-context>[\s\S]*?<\/openviking-context>/.exec(textOf(entry.content))?.[0];
			if (block) recalls.push(recall(id, entry.created_at, notice, block));
		}
	});
	return { calls, recalls };
}

/**
 * The `.meta.json` of one OpenViking session. It holds the sum of the whole session and no value for each day, so the
 * sum counts on the day of the last commit. The id is the session, so one session counts one time. A file that is not JSON,
 * and tokens without a date, throw: the ledger counts such a file as not read.
 */
export function scanOpenViking(path) {
	const meta = JSON.parse(readFileSync(path, "utf8")), usage = meta?.llm_token_usage;
	if (!usage?.total_tokens) return { calls: [], recalls: [] };
	const time = meta.last_commit_at || meta.updated_at;
	if (Number.isNaN(Date.parse(time))) throw new Error("no date");
	const input = number(usage.prompt_tokens), output = number(usage.completion_tokens);
	// A server that did not get the details from the provider writes 0 for both of them.
	const details = Boolean(usage.cached_tokens || usage.reasoning_tokens);
	const cached = details ? number(usage.cached_tokens) : null, reasoning = details ? number(usage.reasoning_tokens) : null;
	return { calls: [[path, time, minus(input, cached), null, cached, minus(output, reasoning), reasoning, output, cached === null ? input : null]], recalls: [] };
}

const SCANNERS = { "claude-code": scanClaude, pi: scanPi, agy: scanAgy, openviking: scanOpenViking };

/**
 * The files below `root` whose name passes `match`, changed at or after `since` (ms). `unread` gets the error of each folder
 * or file that cannot be read; one that was removed during the walk is no error.
 */
export function filesBelow(root, match, since, depth = 8, unread = () => {}) {
	const out = [];
	const missed = (error, path) => { if (path === root || error?.code !== "ENOENT") unread(error); };
	const walk = (dir, left) => {
		let entries;
		try { entries = readdirSync(dir, { withFileTypes: true }); } catch (error) { missed(error, dir); return; }
		for (const entry of entries) {
			const path = join(dir, entry.name);
			if (entry.isDirectory()) { if (left > 0) walk(path, left - 1); continue; }
			if (!entry.isFile() || !match(entry.name)) continue;
			try {
				const { mtimeMs, size } = statSync(path);
				if (mtimeMs >= since) out.push({ path, size });
			} catch (error) { missed(error, path); }
		}
	};
	walk(root, depth);
	return out;
}

// The worker thread: it takes one file at a time and sends the counts back.
if (workerData?.usageScan) {
	parentPort.on("message", async ({ system, path, options }) => {
		try {
			parentPort.postMessage({ system, ...await SCANNERS[system](path, options) });
		} catch {
			parentPort.postMessage({ system, calls: [], recalls: [], failed: true });
		}
	});
}
