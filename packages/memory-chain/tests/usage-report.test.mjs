import assert from "node:assert/strict";
import { closeSync, fstatSync, mkdirSync, mkdtempSync, openSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test from "node:test";
import { daysBetween, hindsightRows, litellmRows, main, table, usageRows } from "../src/usage-report.mjs";
import { countEntries, isNotice } from "../src/usage-scan.mjs";

const DAY = "2026-01-02";
const at = (time) => `${DAY}T${time}:00.000Z`;
const uri = (path) => ["viking:", "", path].join("/");
const block = (...paths) => `<openviking-context>\n${paths.map(([path, type]) => `<memory uri="${uri(path)}" type="${type}" score="0.9" detail="uri" />`).join("\n")}\n</openviking-context>`;
const mixed = block(["user/u/memories/a.md", "events"], ["resources/b.md", "resources"], ["user/u/sessions/s/tool-results", "resources"]);

function scratch(t) {
	const dir = mkdtempSync(join(tmpdir(), "usage-report-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	return dir;
}
function put(path, lines) {
	mkdirSync(dirname(path), { recursive: true });
	writeFileSync(path, lines.map((line) => (typeof line === "string" ? line : JSON.stringify(line))).join("\n"));
}
const answer = (id, output, extra = {}) => ({ type: "assistant", uuid: `${id}-${output}`, timestamp: at("10:00"), message: { id, model: "m", usage: {
	input_tokens: 2, cache_creation_input_tokens: 10, cache_read_input_tokens: 100, output_tokens: output, output_tokens_details: { thinking_tokens: 3 }, ...extra } } });
const hook = (uuid, parentUuid, content) => ({ type: "attachment", uuid, parentUuid, timestamp: at("10:01"), attachment: { type: "hook_additional_context", hookEvent: "UserPromptSubmit", content: [content] } });
const row = (rows, system, day = DAY) => rows.find((item) => item.system === system && item.day === day);
const run = (root, options = {}) => usageRows({ env: { HOME: root }, from: DAY, to: DAY, workers: 2, claude: true, ...options });

test("Claude Code: one message id counts one time, over lines and over copied sessions, with its last output", async (t) => {
	const root = scratch(t);
	const lines = [answer("a", 5), answer("a", 20), answer("b", 7), { ...answer("s", 9), message: { ...answer("s", 9).message, model: "<synthetic>" } }, "{broken"];
	put(join(root, ".claude/projects/p/one.jsonl"), lines);
	put(join(root, ".claude/projects/p/copy.jsonl"), [answer("a", 5)]);
	put(join(root, ".claude/projects/p/one/subagents/agent.jsonl"), [answer("c", 4)]);
	const found = row(await run(root), "claude-code");
	assert.equal(found.calls, 3);
	assert.deepEqual([found.uncachedInput, found.cacheWrite, found.cacheRead, found.visibleOutput, found.reasoning], [6, 30, 300, 22, 9]);
	assert.equal(found.partial, undefined);
});

test("Claude Code: a recall counts as a notice recall through its own prompt, also for a queued prompt behind other attachments", async (t) => {
	const root = scratch(t);
	put(join(root, ".claude/projects/p/one.jsonl"), [
		{ type: "user", uuid: "u1", timestamp: at("10:00"), message: { content: "a question about <task-notification>" } }, hook("h1", "u1", mixed),
		{ type: "user", uuid: "u2", parentUuid: "h1", timestamp: at("10:00"), message: { content: [{ type: "text", text: "<task-notification>x" }] } }, hook("h2", "u2", mixed),
		{ type: "attachment", uuid: "q", parentUuid: "h2", timestamp: at("10:00"), attachment: { type: "queued_command", prompt: "<task-notification>y" } },
		{ type: "attachment", uuid: "x", parentUuid: "q", timestamp: at("10:00"), attachment: { type: "hook_success" } }, hook("h3", "x", mixed),
		hook("h3", "x", mixed),
		{ ...hook("h4", "u1", mixed), attachment: { type: "hook_additional_context", hookEvent: "SessionStart", content: [mixed] } },
	]);
	assert.deepEqual(row(await run(root), "claude-code").recall, { blocks: 3, notices: 2, entries: 9, resources: 6 });
});

test("Pi: a cache write that the provider does not report is unknown, and the recall comes from the ledger of the session", async (t) => {
	const root = scratch(t);
	const call = (id, usage, api = "openai-responses") => ({ type: "message", id, timestamp: at("11:00"), message: { role: "assistant", api, responseId: `r-${id}`, usage } });
	put(join(root, ".pi/agent/sessions/p/x.jsonl"), [
		{ type: "session", id: "sess-1" }, { type: "message", id: "m1", timestamp: at("11:00"), message: { role: "user", content: [{ type: "text", text: "hello" }] } },
		call("1", { input: 10, output: 8, cacheRead: 5, cacheWrite: 0, reasoning: 6 }), call("2", { input: 1, output: 2, cacheRead: 0, cacheWrite: 0 }), call("3", { input: 0, output: 0 }),
	]);
	put(join(root, ".openviking/pi-recall-ledger/sess-1.json"), [{ version: 1, entries: [{ key: "m1:abc", block: mixed }, { key: "gone:abc", block: mixed }] }]);
	const found = row(await run(root), "pi");
	assert.equal(found.calls, 2);
	assert.equal(found.cacheWrite, "unknown");
	assert.deepEqual([found.uncachedInput, found.visibleOutput, found.reasoning, found.unsplitOutput], [11, 2, 6, 2]);
	assert.deepEqual(found.partial, { visibleOutput: 1, reasoning: 1 });
	assert.deepEqual(found.recall, { blocks: 1, notices: 0, entries: 3, resources: 2 });
});

test("agy: the output has no split, and a recall belongs to the user input before it", async (t) => {
	const root = scratch(t);
	put(join(root, ".gemini/antigravity-cli/brain/c1/.system_generated/logs/transcript_full.jsonl"), [
		{ step_index: 0, type: "USER_INPUT", created_at: at("12:00"), content: "<USER_REQUEST>\n<herdr-task-notification>x</USER_REQUEST>" },
		{ step_index: 1, type: "SYSTEM_MESSAGE", created_at: at("12:00"), content: mixed },
		{ step_index: 2, type: "PLANNER_RESPONSE", created_at: at("12:00"), input_tokens: 4, cache_read_tokens: 6, output_tokens: 9 },
	]);
	const found = row(await run(root), "agy");
	assert.deepEqual([found.uncachedInput, found.cacheRead, found.cacheWrite, found.visibleOutput, found.reasoning, found.unsplitOutput], [4, 6, "unknown", "unknown", "unknown", 9]);
	assert.equal(found.recall.notices, 1);
});

test("OpenViking: 0 for both details means not reported, and the day is the day of the last commit", async (t) => {
	const root = scratch(t), store = join(root, "store");
	const meta = (name, usage) => put(join(store, "acc/user/u/sessions", name, ".meta.json"), [{ last_commit_at: at("09:00"), llm_token_usage: usage }]);
	meta("old", { prompt_tokens: 100, completion_tokens: 50, total_tokens: 150, cached_tokens: 0, reasoning_tokens: 0 });
	meta("new", { prompt_tokens: 100, completion_tokens: 50, total_tokens: 150, cached_tokens: 30, reasoning_tokens: 40 });
	meta("idle", { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 });
	const found = row(await run(root, { store }), "openviking");
	assert.deepEqual([found.calls, found.uncachedInput, found.cacheRead, found.visibleOutput, found.reasoning, found.unsplitInput, found.unsplitOutput], [2, 70, 30, 10, 40, 100, 50]);
	assert.deepEqual(found.partial, { uncachedInput: 1, cacheRead: 1, visibleOutput: 1, reasoning: 1 });
	assert.equal(row(await run(root), "openviking").uncachedInput, "unknown");
	assert.equal(row(await run(root, { store: join(root, "none") }), "openviking").calls, "unknown");
});

test("a session folder that cannot be read and a day with only unread files are unknown, not 0", async (t) => {
	const root = scratch(t), store = join(root, "store");
	put(join(root, ".claude/projects"), ["a file, not a folder"]);
	put(join(store, "acc/user/u/sessions/s/.meta.json"), ["{broken"]);
	const rows = await run(root, { store });
	for (const system of ["claude-code", "pi", "agy", "openviking"]) assert.deepEqual([row(rows, system).calls, row(rows, system).uncachedInput], ["unknown", "unknown"], system);
	assert.equal(row(rows, "openviking").unreadFiles, 1);
});

test("LiteLLM: the query takes successful rows only; a day without a row is 0, and a source that fails is unknown", async (t) => {
	let asked = "";
	const rows = await litellmRows([DAY, "2026-01-03"], async (sql) => { asked = sql; return `${DAY}|0|4|100|0|60|7|1\n${DAY}|1|9|50|0|0|0|0\n`; });
	assert.match(asked, /successful_requests > 0/);
	const chat = row(rows, "litellm");
	assert.deepEqual([chat.calls, chat.uncachedInput, chat.cacheRead, chat.cacheWrite, chat.reasoning, chat.unsplitOutput, chat.rowsWithFailedCalls], [4, 40, 60, "unknown", "unknown", 7, 1]);
	assert.equal(row(rows, "litellm-embeddings").uncachedInput, 50);
	assert.equal(row(rows, "litellm", "2026-01-03").uncachedInput, 0);
	const failed = row(await run(scratch(t), { litellmContainer: "no-such-container-of-the-test" }), "litellm");
	assert.equal(failed.calls, "unknown");
	assert.match(failed.reason, /^not readable/);
});

test("Hindsight: calls of all banks, an old day is unknown, and no bank is unknown", async (t) => {
	const today = new Date().toISOString().slice(0, 10), old = "2020-01-01";
	const get = async (path) => (path.endsWith("/banks") ? { banks: [{ bank_id: "a b" }] }
		: { retention_days: 7, buckets: [{ time: `${today}T00:00:00Z`, total: 2, tokens: { input: 10, cached: 4, output: 5, thoughts: 2 } }] });
	const rows = await hindsightRows([old, today], get);
	assert.equal(row(rows, "hindsight", old).calls, "unknown");
	const now = row(rows, "hindsight", today);
	assert.deepEqual([now.calls, now.uncachedInput, now.cacheRead, now.visibleOutput, now.reasoning], [2, 6, 4, 3, 2]);
	assert.equal((await hindsightRows([today], async () => ({ banks: [] })))[0].calls, "unknown");
	const bare = (path) => (path.endsWith("/banks") ? { banks: [{ bank_id: "b" }] } : { retention_days: null, buckets: [{ time: `${today}T00:00:00Z`, total: 1, tokens: { input: 10, cached: 0, output: 5, thoughts: 0 } }] });
	const [none] = await hindsightRows([today], async (path) => bare(path));
	assert.deepEqual([none.uncachedInput, none.cacheRead, none.visibleOutput, none.reasoning, none.unsplitInput, none.unsplitOutput], ["unknown", "unknown", "unknown", "unknown", 10, 5]);
	// The server would answer: only the missing key makes the row unknown.
	t.mock.method(globalThis, "fetch", async (url) => Response.json(bare(new URL(url).pathname)));
	const noKey = row(await usageRows({ env: { HOME: "/nonexistent" }, from: today, to: today, hindsightUrl: "http://127.0.0.1:1" }), "hindsight", today);
	assert.equal(noKey.calls, "unknown");
});

test("the command writes the rows to a private file, and refuses bad arguments and a file that it cannot write", async (t) => {
	const root = scratch(t), out = join(root, "rows.jsonl");
	const text = { out: "", err: "" };
	const io = { env: { HOME: root }, stdout: { write: (s) => { text.out += s; } }, stderr: { write: (s) => { text.err += s; } } };
	assert.equal(await main(["--from", DAY, "--to", DAY, "--out", out], io), 0);
	const file = openSync(out, "r");
	t.after(() => closeSync(file));
	assert.equal(fstatSync(file).mode & 0o777, 0o600);
	assert.ok(readFileSync(file, "utf8").trim().split("\n").every((line) => JSON.parse(line).day === DAY));
	assert.equal(await main(["--from", DAY, "--to", DAY, "--out", join(root, "no/such/rows.jsonl")], io), 1);
	assert.match(text.err, /cannot write the --out file: ENOENT/);
	for (const bad of [["--from"], ["--from", "2026-13-40"], ["--what", "x"], ["--from", "2026-01-03", "--to", DAY]]) assert.equal(await main(bad, io), 2);
});

test("small parts: days, notices, entries and the table", () => {
	assert.deepEqual(daysBetween("2026-01-30", "2026-02-01"), ["2026-01-30", "2026-01-31", "2026-02-01"]);
	assert.ok(isNotice("\n<task-notification>") && isNotice("<herdr-task-notification id='1'>") && !isNotice("see <task-notification>") && !isNotice("<task-notifications>"));
	assert.deepEqual(countEntries(mixed), { entries: 3, resources: 2 });
	const full = { day: DAY, system: "x", calls: 2, uncachedInput: 1 };
	assert.notEqual(table([{ ...full, partial: { uncachedInput: 1 } }]), table([full]), "a partial number has a mark");
});
