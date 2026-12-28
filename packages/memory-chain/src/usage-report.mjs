// The usage ledger: one row for each memory system or harness and each UTC day, with five separate token numbers. A
// number that a source does not report is "unknown", never 0. It reads only; `--out` writes the rows to one file
// (mode 0600). See the README, part "The usage ledger".
import { execFile } from "node:child_process";
import { chmodSync, readdirSync, realpathSync, renameSync, writeFileSync } from "node:fs";
import { availableParallelism } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";
import { Worker } from "node:worker_threads";
import { claudeEdition, home } from "./switch.mjs";
import { filesBelow } from "./usage-scan.mjs";

export const FIELDS = Object.freeze(["uncachedInput", "cacheWrite", "cacheRead", "visibleOutput", "reasoning"]);
/** Tokens that a source reports without the split into the fields above. No token stands in two columns. */
export const UNSPLIT = Object.freeze(["unsplitInput", "unsplitOutput"]);
const UNKNOWN = "unknown";
const DAY_MS = 86_400_000;
const dayOf = (time) => new Date(time).toISOString().slice(0, 10);

/** The UTC days from `from` to `to`, both included. */
export function daysBetween(from, to) {
	const days = [];
	for (let time = Date.parse(from); time <= Date.parse(to); time += DAY_MS) days.push(dayOf(time));
	return days;
}

/** Sums that keep "not reported" apart from 0: `known` counts the calls that report the field. */
class Totals {
	calls = 0;
	fields = Object.fromEntries(FIELDS.map((name) => [name, { sum: 0, known: 0 }]));
	unsplit = { unsplitInput: 0, unsplitOutput: 0 };
	add(values, calls = 1) {
		this.calls += calls;
		for (const [name, field] of Object.entries(this.fields)) {
			if (typeof values[name] !== "number") continue;
			field.sum += values[name];
			field.known += calls;
		}
		for (const name of UNSPLIT) this.unsplit[name] += values[name] ?? 0;
	}
	/** The cells of a row, and in `partial` how many calls report a field that some calls leave out. */
	cells() {
		const cells = {}, partial = {};
		for (const [name, { sum, known }] of Object.entries(this.fields)) {
			cells[name] = known || !this.calls ? sum : UNKNOWN;
			if (known && known < this.calls) partial[name] = known;
		}
		return { ...cells, ...this.unsplit, ...(Object.keys(partial).length ? { partial } : {}) };
	}
}

/**
 * The rows of one file-based system. `calls` and `recalls` come from the readers; each id counts one time, also when a
 * resumed or copied session holds it again. The copy with the largest output is the final one. `failed` counts the files and
 * folders that were not read: a day with nothing found is then unknown, not 0.
 */
export function fileRows(system, days, { calls, recalls, failed = 0 }, { withRecall = true } = {}) {
	const byId = new Map();
	for (const call of calls) {
		const seen = byId.get(call[0]);
		if (!seen) byId.set(call[0], call);
		else if ((call[7] ?? 0) > (seen[7] ?? 0)) byId.set(call[0], [call[0], seen[1] < call[1] ? seen[1] : call[1], ...call.slice(2)]);
	}
	const totals = new Map(days.map((day) => [day, new Totals()]));
	for (const [, time, uncachedInput, cacheWrite, cacheRead, visibleOutput, reasoning, output, unsplitInput] of byId.values()) {
		const day = Number.isNaN(Date.parse(time)) ? "" : dayOf(time);
		totals.get(day)?.add({ uncachedInput, cacheWrite, cacheRead, visibleOutput, reasoning, unsplitInput, unsplitOutput: visibleOutput === null ? output : null });
	}
	const recall = new Map(days.map((day) => [day, { blocks: 0, notices: 0, entries: 0, resources: 0 }]));
	const seen = new Set();
	for (const [id, time, notice, entries, resources] of recalls) {
		const sum = Number.isNaN(Date.parse(time)) ? undefined : recall.get(dayOf(time));
		if (!sum || seen.has(id)) continue;
		seen.add(id);
		sum.blocks += 1; sum.notices += notice ? 1 : 0; sum.entries += entries; sum.resources += resources;
	}
	return days.map((day) => ({
		day, system, calls: totals.get(day).calls, ...totals.get(day).cells(),
		...(withRecall ? { recall: recall.get(day) } : {}),
		...(failed ? { unreadFiles: failed } : {}),
	})).map((row) => (failed && !row.calls && !row.recall?.blocks
		? { ...unknownRows(system, [row.day], "nothing found, and some files or folders were not read")[0], unreadFiles: failed } : row));
}

/** Rows of a system that could not be read: every number is unknown, and `reason` says why. */
export const unknownRows = (system, days, reason) => days.map((day) => ({
	day, system, calls: UNKNOWN, ...Object.fromEntries([...FIELDS, ...UNSPLIT].map((name) => [name, UNKNOWN])), reason,
}));

/** Read the files in worker threads, the largest first. */
async function scanFiles(jobs, workers) {
	const found = new Map();
	const queue = [...jobs].sort((a, b) => a.size - b.size);
	await Promise.all(Array.from({ length: Math.min(workers, queue.length) }, () => new Promise((resolve, reject) => {
		const worker = new Worker(new URL("./usage-scan.mjs", import.meta.url), { workerData: { usageScan: true } });
		const next = () => {
			const job = queue.pop();
			if (job) worker.postMessage(job);
			else worker.terminate().then(() => resolve(), reject);
		};
		worker.on("message", ({ system, calls, recalls, failed }) => {
			const sums = found.get(system) ?? { calls: [], recalls: [], failed: 0 };
			for (const call of calls) sums.calls.push(call);
			for (const item of recalls) sums.recalls.push(item);
			sums.failed += failed ? 1 : 0;
			found.set(system, sums);
			next();
		});
		worker.on("error", reject);
		next();
	})));
	return found;
}

/** The successful calls of the LiteLLM gateway, from its table of daily sums. `run` returns the text of the query. */
export async function litellmRows(days, run) {
	// A row of the table is one key, model and endpoint. A row with no successful call holds the tokens of failed calls only.
	const sql = `select date, (endpoint like '%embeddings%')::int, sum(successful_requests), sum(prompt_tokens), sum(cache_creation_input_tokens),
		sum(cache_read_input_tokens), sum(completion_tokens), sum((failed_requests > 0)::int)
		from "LiteLLM_DailyUserSpend" where date >= '${days[0]}' and date <= '${days.at(-1)}' and successful_requests > 0 group by 1, 2`;
	const sums = new Map();
	for (const line of (await run(sql)).trim().split("\n").filter(Boolean)) {
		const [day, embedding, ...values] = line.split("|");
		sums.set(`${day}:${embedding === "1" ? "litellm-embeddings" : "litellm"}`, values.map(Number));
	}
	return ["litellm", "litellm-embeddings"].flatMap((system) => days.map((day) => {
		const [calls, prompt, written, read, output, mixed] = sums.get(`${day}:${system}`) ?? [0, 0, 0, 0, 0, 0];
		const totals = new Totals();
		// The table has 0 for a cache number that the provider does not report, and it has no column for reasoning.
		if (calls && system === "litellm") totals.add({ ...(read ? { uncachedInput: Math.max(0, prompt - read - written), cacheRead: read } : { unsplitInput: prompt - written }),
			cacheWrite: written || null, unsplitOutput: output }, calls);
		// An embedding call has no cache and no reasoning.
		else if (calls) totals.add({ uncachedInput: prompt, cacheWrite: null, cacheRead: 0, visibleOutput: output, reasoning: 0 }, calls);
		return { day, system, calls, ...totals.cells(), ...(mixed ? { rowsWithFailedCalls: mixed } : {}) };
	}));
}

/** The LLM calls of all Hindsight banks. `get` returns the JSON of a path. */
export async function hindsightRows(days, get) {
	const totals = new Map(days.map((day) => [day, new Totals()]));
	const banks = (await get("/v1/default/banks")).banks ?? [];
	if (!banks.length) return unknownRows("hindsight", days, "the server has no bank");
	let kept = 30; // the longest period that the server reports
	for (const bank of banks) {
		const stats = await get(`/v1/default/banks/${encodeURIComponent(bank.bank_id)}/llm-requests/stats?period=30d&call_type=llm`);
		kept = Math.min(kept, stats.retention_days ?? kept);
		for (const { time, total, tokens } of stats.buckets) {
			if (!total) continue;
			// The server sends 0 for a detail that the model provider does not report.
			const reasoning = tokens.thoughts || null, cached = tokens.cached || null;
			totals.get(dayOf(time))?.add({ cacheWrite: null, reasoning, cacheRead: cached,
				...(cached === null ? { unsplitInput: tokens.input } : { uncachedInput: Math.max(0, tokens.input - cached) }),
				...(reasoning === null ? { unsplitOutput: tokens.output } : { visibleOutput: Math.max(0, tokens.output - reasoning) }) }, total);
		}
	}
	// The server deletes its call records after some days: an older day is not a day without calls, and it can be cut.
	const oldest = dayOf(Date.now() - (kept - 1) * DAY_MS);
	return days.map((day) => (day < oldest
		? unknownRows("hindsight", [day], `the server reports ${kept} days`)[0]
		: { day, system: "hindsight", calls: totals.get(day).calls, ...totals.get(day).cells() }));
}

/** The folders in `dir`. `unread` gets the error of a folder that is there and cannot be read. */
const childFolders = (dir, unread = () => {}) => {
	try { return readdirSync(dir, { withFileTypes: true }).filter((entry) => entry.isDirectory()).map((entry) => join(dir, entry.name)); } catch (error) {
		if (error?.code !== "ENOENT" && error?.code !== "ENOTDIR") unread(error);
		return [];
	}
};
const uniqueFolders = (dirs, unread) => [...new Set(dirs.flatMap((dir) => {
	try { return [realpathSync(dir)]; } catch (error) { if (error?.code !== "ENOENT") unread(error); return []; }
}))];
/** Why a root folder gives no numbers, or "" when it can be read. */
const rootProblem = (dir) => { try { readdirSync(dir); return ""; } catch (error) { return `the session folder is not readable: ${error?.code ?? "error"}`; } };

/** All rows, sorted by system and day. */
export async function usageRows({ env = process.env, from, to, store = "", litellmContainer = "", hindsightUrl = "", workers = Math.min(8, availableParallelism()), claude = claudeEdition() }) {
	const days = daysBetween(from, to), since = Date.parse(from), root = home(env);
	const jobs = [], systems = ["pi"], problems = new Map(), unread = new Map();
	const miss = (system) => () => unread.set(system, (unread.get(system) ?? 0) + 1);
	const add = (system, files, options) => { for (const file of files) jobs.push({ system, ...file, options }); };
	const jsonl = (name) => name.endsWith(".jsonl");
	if (claude) {
		systems.unshift("claude-code");
		systems.push("agy");
		const projects = join(root, ".claude", "projects"), brain = join(root, ".gemini", "antigravity-cli", "brain");
		problems.set("claude-code", rootProblem(projects));
		problems.set("agy", rootProblem(brain));
		add("claude-code", filesBelow(projects, jsonl, since, 8, miss("claude-code")));
		// A conversation can have no log folder yet.
		const missed = (error) => { if (error?.code !== "ENOENT") miss("agy")(); };
		add("agy", childFolders(brain).flatMap((dir) => filesBelow(join(dir, ".system_generated", "logs"), (name) => name === "transcript_full.jsonl", since, 0, missed)));
	}
	const ledgerDir = env.OPENVIKING_RECALL_LEDGER_DIR || join(root, ".openviking", "pi-recall-ledger");
	const piRoots = [join(root, ".pi", "agent", "sessions"), ...childFolders(join(root, ".pi", "profiles")).map((dir) => join(dir, "sessions"))];
	const piFolders = uniqueFolders(piRoots, miss("pi"));
	if (piFolders.every(rootProblem)) problems.set("pi", rootProblem(piFolders[0] ?? piRoots[0]));
	for (const dir of piFolders) add("pi", filesBelow(dir, jsonl, since, 8, miss("pi")), { ledgerDir });
	if (store) {
		const missed = miss("openviking");
		const sessions = childFolders(store, missed).flatMap((account) => childFolders(join(account, "user"), missed)).flatMap((user) => childFolders(join(user, "sessions"), missed));
		if (sessions.length) systems.push("openviking");
		for (const dir of sessions) add("openviking", filesBelow(dir, (name) => name === ".meta.json", since, 0, missed));
	}
	const found = await scanFiles(jobs, workers);
	// Without the recall ledger of the Pi extension, the recalls of Pi are not known.
	const withRecall = (system) => system !== "openviking" && (system !== "pi" || !rootProblem(ledgerDir));
	const rows = systems.flatMap((system) => {
		if (problems.get(system)) return unknownRows(system, days, problems.get(system));
		const { calls, recalls, failed } = found.get(system) ?? { calls: [], recalls: [], failed: 0 };
		return fileRows(system, days, { calls, recalls, failed: failed + (unread.get(system) ?? 0) }, { withRecall: withRecall(system) });
	});
	if (!systems.includes("openviking")) rows.push(...unknownRows("openviking", days, store ? "no session in --store" : "no --store"));

	const attempt = async (names, missing, read) => {
		if (missing) return names.flatMap((name) => unknownRows(name, days, missing));
		try { return await read(); } catch (error) {
			return names.flatMap((name) => unknownRows(name, days, `not readable: ${error?.code ?? error?.name ?? "error"}`));
		}
	};
	rows.push(...await attempt(["litellm", "litellm-embeddings"], litellmContainer ? "" : "no --litellm-container", () => litellmRows(days, async (sql) => {
		// The container knows its own database user and name. The session is read-only.
		const command = 'PGOPTIONS="-c default_transaction_read_only=on" exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -F "|" -c "$1"';
		return (await promisify(execFile)("docker", ["exec", litellmContainer, "sh", "-c", command, "sh", sql], { timeout: 30_000 })).stdout;
	})));
	const key = env.HINDSIGHT_API_KEY;
	rows.push(...await attempt(["hindsight"], !hindsightUrl ? "no --hindsight-url" : key ? "" : "no HINDSIGHT_API_KEY", () => hindsightRows(days, async (path) => {
		const response = await fetch(new URL(path, hindsightUrl), { headers: { authorization: `Bearer ${key}` }, redirect: "error", signal: AbortSignal.timeout(15_000) });
		if (!response.ok) throw Object.assign(new Error("status"), { code: `HTTP ${response.status}` });
		return response.json();
	})));
	const today = dayOf(Date.now());
	return rows.map((row) => (row.day === today ? { ...row, partialDay: true } : row));
}

const share = (part, whole) => (whole ? `${((100 * part) / whole).toFixed(1)}%` : "-");

/** The rows as a Markdown table. `*` marks a number that some calls of the row do not report, `†` a count of sessions. */
export function table(rows) {
	const cell = (row, name) => `${row[name]}${row.partial?.[name] ? "*" : ""}`;
	return [
		"| Day | System | Calls | Uncached input | Cache write | Cache read | Visible output | Reasoning | Input, no split | Output, no split | Recalls | On notices | Entries | Resources |",
		"| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
		...rows.map((row) => `| ${[`${row.day}${row.partialDay ? " (to now)" : ""}`, row.system, `${row.calls}${row.system === "openviking" && row.calls !== UNKNOWN ? "†" : ""}`, ...[...FIELDS, ...UNSPLIT].map((name) => cell(row, name)),
			...(row.recall ? [row.recall.blocks, `${row.recall.notices} (${share(row.recall.notices, row.recall.blocks)})`, row.recall.entries, `${row.recall.resources} (${share(row.recall.resources, row.recall.entries)})`] : ["-", "-", "-", "-"])].join(" | ")} |`),
	].join("\n");
}

const USAGE = `Usage: usage-report.mjs [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--store <folder>] [--litellm-container <name>] [--hindsight-url <url>] [--out <file>]
`;

/** The command. Returns the exit code: 0, 1 when the file cannot be written, or 2 for a bad argument. */
export async function main(argv, { env = process.env, stdout = process.stdout, stderr = process.stderr } = {}) {
	const today = dayOf(Date.now()), options = { from: today, to: today };
	const names = { "--from": "from", "--to": "to", "--store": "store", "--litellm-container": "litellmContainer", "--hindsight-url": "hindsightUrl", "--out": "out" };
	for (let index = 0; index < argv.length; index += 2) {
		const name = names[argv[index]], value = argv[index + 1];
		const date = name === "from" || name === "to";
		if (!name || !value || (date && (!/^\d{4}-\d{2}-\d{2}$/.test(value) || Number.isNaN(Date.parse(value))))) { stderr.write(USAGE); return 2; }
		options[name] = value;
	}
	if (options.from > options.to) { stderr.write(USAGE); return 2; }
	const rows = await usageRows({ ...options, env });
	if (options.out) {
		const part = `${options.out}.${process.pid}.part`;
		try {
			writeFileSync(part, `${rows.map((row) => JSON.stringify(row)).join("\n")}\n`, { mode: 0o600, flag: "wx" });
			chmodSync(part, 0o600);
			renameSync(part, options.out);
		} catch (error) {
			stderr.write(`usage-report: cannot write the --out file: ${error?.code ?? "error"}\n`);
			return 1;
		}
	}
	stdout.write(`${table(rows)}\n`);
	for (const reason of new Set(rows.filter((row) => row.reason).map((row) => `${row.system}: ${row.reason}`))) stdout.write(`- ${reason}\n`);
	if (rows.some((row) => row.system === "openviking" && row.calls !== UNKNOWN)) stdout.write("- † openviking: the number of sessions, not of calls\n");
	for (const missed of new Set(rows.filter((row) => row.unreadFiles).map((row) => `${row.system}: ${row.unreadFiles}`))) stdout.write(`- ${missed} files or folders not read, so the numbers of this system can be too low\n`);
	return 0;
}
