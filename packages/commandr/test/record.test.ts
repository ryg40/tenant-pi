import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { appendFileSync, chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { test, type TestContext } from "node:test";
import { fileURLToPath } from "node:url";

import { judge, rejudge, tally } from "../record/record.mjs";

const CLI = fileURLToPath(new URL("../commandr.mjs", import.meta.url));
const READER = fileURLToPath(new URL("../record/reader.mjs", import.meta.url));

// Stand-ins: session roots, the store and a stub `hc` in a temporary folder.
function world(t: TestContext) {
	const dir = mkdtempSync(join(tmpdir(), "record-test-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	const claude = join(dir, "claude"), pi = join(dir, "pi"), bin = join(dir, "bin"), store = join(dir, "store");
	for (const d of [join(claude, "-proj"), join(pi, "--proj--"), bin]) mkdirSync(d, { recursive: true });
	const panes = join(dir, "panes.json");
	writeFileSync(panes, "[]");
	writeFileSync(join(bin, "hc"), `#!${process.execPath}
import fs from "node:fs";
const panes = JSON.parse(fs.readFileSync(${JSON.stringify(panes)}, "utf8"));
const [cmd, addr] = process.argv.slice(2);
if (cmd === "ls") console.log(JSON.stringify({ terminals: panes.map(p => ({ address: p.address, agent: p.agent, state: "live", where: "proj / 1" })) }));
else if (cmd === "get") { const p = panes.find(x => x.address === addr); if (!p) process.exit(1);
	console.log(JSON.stringify({ address: addr, labels: { "herdr.space": "sp1", where: "proj / 1" }, records: { "desktop-chat": { title: p.session } } })); }
else process.exit(2);
`);
	chmodSync(join(bin, "hc"), 0o755);
	const env = { ...process.env, PATH: bin + delimiter + process.env.PATH, COMMANDR_RECORD_ROOT: store,
		COMMANDR_RECORD_CLAUDE_ROOTS: claude, COMMANDR_RECORD_PI_ROOTS: pi };
	return {
		claudeFile: (sid: string) => join(claude, "-proj", `${sid}.jsonl`),
		piFile: (sid: string) => join(pi, "--proj--", `2026-12-19T10-00-00-000Z_${sid}.jsonl`),
		live: (list: { address: string; agent: string; session: string }[]) => writeFileSync(panes, JSON.stringify(list)),
		pass() {
			const r = spawnSync(process.execPath, [CLI, "record", "pass"], { env, encoding: "utf8" });
			assert.equal(r.status, 0, r.stderr);
		},
		rows: (): any[] => readFileSync(join(store, "record.jsonl"), "utf8").split("\n").filter(Boolean).map(l => JSON.parse(l)),
		// The question rows of the reader alone.
		read(): any[] {
			const r = spawnSync(process.execPath, [READER, "--hours", "24"], { env, encoding: "utf8", timeout: 60_000 });
			assert.equal(r.status, 0, r.stderr);
			return r.stdout.split("\n").filter(Boolean).map(l => JSON.parse(l)).filter(o => o.type === "question");
		},
	};
}

const opt = (label: string, description = "") => ({ label, description });
const claudeAsk = (id: string, ts: string, questions: object[]) => JSON.stringify({ type: "assistant", timestamp: ts, sessionId: "s",
	message: { role: "assistant", content: [{ type: "tool_use", id, name: "AskUserQuestion", input: { questions } }] } }) + "\n";
const claudeAnswer = (id: string, ts: string, answers: Record<string, string>) => JSON.stringify({ type: "user", timestamp: ts,
	message: { role: "user", content: [{ type: "tool_result", tool_use_id: id, content: "answered" }] }, toolUseResult: { answers } }) + "\n";

test("a pass records an open question of a live pane, fills the answer later and adds no second row (Claude and Pi forms)", t => {
	const w = world(t);
	const sid = "11111111-2222-3333-4444-555555555555", pid = "01a2aaaa-bbbb-7ccc-8ddd-eeeeeeeeeeee";
	const q1 = { header: "Next", question: "Which step comes next?", multiSelect: false, options: [opt("Run the tests (Recommended)"), opt("Stop")] };
	const old = { header: "Old", question: "Done before?", multiSelect: false, options: [opt("Yes (Recommended)"), opt("No")] };
	writeFileSync(w.claudeFile(sid), claudeAsk("toolu_old", "2026-12-19T09:00:00.000Z", [old])
		+ claudeAnswer("toolu_old", "2026-12-19T09:01:00.000Z", { [old.question]: "Yes (Recommended)" })
		+ claudeAsk("toolu_open", "2026-12-19T10:00:00.000Z", [q1]));
	const pq = { header: "Name", question: "Which name fits?", options: [opt("Alpha (Recommended)"), opt("Beta")] };
	writeFileSync(w.piFile(pid), JSON.stringify({ type: "session", id: pid, timestamp: "2026-12-19T10:00:00.000Z", cwd: "/x" }) + "\n"
		+ JSON.stringify({ type: "message", timestamp: "2026-12-19T10:05:00.000Z",
			message: { role: "assistant", content: [{ type: "toolCall", id: "call_pi", name: "ask_user_question", arguments: { questions: [pq] } }] } }) + "\n");
	w.live([{ address: "t1", agent: "claude-code", session: sid }, { address: "t2", agent: "pi", session: pid }]);

	w.pass();
	w.pass();
	let rows = w.rows();
	assert.equal(rows.length, 2);
	const c = rows.find(r => r.harness === "claude"), p = rows.find(r => r.harness === "pi");
	assert.equal(c.pane, "t1");
	assert.equal(c.space, "sp1");
	assert.equal(c.asked_at, "2026-12-19T10:00:00.000Z");
	assert.deepEqual(c.options, ["Run the tests (Recommended)", "Stop"]);
	assert.equal(c.recommended, "Run the tests (Recommended)");
	assert.equal(c.result, "open");
	assert.equal(c.owner_answer, null);
	assert.ok(c.first_seen);
	assert.equal(p.pane, "t2");
	assert.equal(p.result, "open");

	appendFileSync(w.claudeFile(sid), claudeAnswer("toolu_open", "2026-12-19T10:30:00.000Z", { [q1.question]: "Stop" }));
	appendFileSync(w.piFile(pid), JSON.stringify({ type: "message", timestamp: "2026-12-19T10:20:00.000Z",
		message: { role: "toolResult", toolCallId: "call_pi", toolName: "ask_user_question", content: [{ type: "text", text: "ok" }] },
		details: { answers: [{ questionIndex: 0, answer: "Alpha (Recommended)" }], cancelled: false } }) + "\n");
	w.pass();
	w.pass();
	rows = w.rows();
	assert.equal(rows.length, 2);
	const c2 = rows.find(r => r.harness === "claude"), p2 = rows.find(r => r.harness === "pi");
	assert.equal(c2.owner_answer, "Stop");
	assert.equal(c2.answered_at, "2026-12-19T10:30:00.000Z");
	assert.equal(c2.wait_min, 30);
	assert.equal(c2.result, "other_option");
	assert.equal(c2.first_seen, c.first_seen);
	assert.equal(p2.owner_answer, "Alpha (Recommended)");
	assert.equal(p2.wait_min, 15);
	assert.equal(p2.result, "same");
});

test("the reader keeps the timed line of a call over its copy, and each use of one call id with its own result", t => {
	const w = world(t);
	const sid = "33333333-2222-3333-4444-555555555555", pid = "02a2aaaa-bbbb-7ccc-8ddd-eeeeeeeeeeee";
	const q = { header: "Next", question: "Which step comes next?", multiSelect: false, options: [opt("Run the tests (Recommended)"), opt("Stop")] };
	const at = (m: number) => `2026-12-19T10:${String(m).padStart(2, "0")}:00.000Z`;
	// Claude Code writes a copy of a call and of its result in a later `api-request-blob` line, with no time. A copy can
	// also come before the timed line.
	const blob = (content: object[]) => JSON.stringify({ type: "api-request-blob", sessionId: "s", hash: "h", message: { role: "user", content } }) + "\n";
	const use = (id: string) => ({ type: "tool_use", id, name: "AskUserQuestion", input: { questions: [q] } });
	const result = (id: string) => ({ type: "tool_result", tool_use_id: id, content: "answered" });
	writeFileSync(w.claudeFile(sid), claudeAsk("toolu_a", at(1), [q]) + claudeAnswer("toolu_a", at(2), { [q.question]: "Stop" })
		+ blob([use("toolu_a"), result("toolu_a")])
		+ blob([use("toolu_b")]) + claudeAsk("toolu_b", at(3), [q]) + blob([result("toolu_b")]) + claudeAnswer("toolu_b", at(4), { [q.question]: "Stop" }));
	// Pi: one call id used two times in one session, each time with its own answer.
	const piCall = (ts: string) => JSON.stringify({ type: "message", id: `c${ts}`, timestamp: ts,
		message: { role: "assistant", content: [{ type: "toolCall", id: "call_1", name: "ask_user_question", arguments: { questions: [q] } }] } }) + "\n";
	const piAnswer = (ts: string, asked: string, answer: string) => JSON.stringify({ type: "message", parentId: `c${asked}`, timestamp: ts,
		message: { role: "toolResult", toolCallId: "call_1", toolName: "ask_user_question", content: [{ type: "text", text: "ok" }] },
		details: { answers: [{ questionIndex: 0, answer }], cancelled: false } }) + "\n";
	writeFileSync(w.piFile(pid), JSON.stringify({ type: "session", id: pid, timestamp: at(0), cwd: "/x" }) + "\n"
		+ piCall(at(5)) + piAnswer(at(6), at(5), "Stop") + piCall(at(20)) + piAnswer(at(21), at(20), "Run the tests (Recommended)"));
	const rows = w.read();
	assert.deepEqual(rows.map(r => [r.harness, r.call_id, r.asked_at, r.answered_at, r.owner_answer]).sort(), [
		["claude", "toolu_a", at(1), at(2), "Stop"], ["claude", "toolu_b", at(3), at(4), "Stop"],
		["pi", "call_1", at(5), at(6), "Stop"], ["pi", "call_1", at(20), at(21), "Run the tests (Recommended)"],
	]);
	assert.equal(new Set(rows.map(r => r.key)).size, 4);
});

test("a result of a call id used again goes to the use that its link names, and with no link to no use of two", t => {
	const w = world(t);
	const pid = "03a3aaaa-bbbb-7ccc-8ddd-eeeeeeeeeeee", rec = "Run the tests (Recommended)";
	const q = (question: string) => ({ header: "Next", question, multiSelect: false, options: [opt(rec), opt("Stop")] });
	const at = (s: number) => `2026-12-19T10:00:${String(s).padStart(2, "0")}.000Z`;
	const call = (id: string, s: number, question: string) => JSON.stringify({ type: "message", id, parentId: null, timestamp: at(s),
		message: { role: "assistant", content: [{ type: "toolCall", id: "call_1", name: "ask_user_question", arguments: { questions: [q(question)] } }] } }) + "\n";
	const answer = (s: number, parentId: string | null) => JSON.stringify({ type: "message", id: `r${s}`, parentId, timestamp: at(s),
		message: { role: "toolResult", toolCallId: "call_1", toolName: "ask_user_question", content: [{ type: "text", text: "ok" }] },
		details: { answers: [{ questionIndex: 0, answer: rec }], cancelled: false } }) + "\n";
	const head = JSON.stringify({ type: "session", id: pid, timestamp: at(0), cwd: "/x" }) + "\n";
	// Pi asked at second 2 and got no result, then asked another question at second 20 with the same call id. The only
	// result comes at second 21.
	const read = (link: string | null, before = "") => {
		writeFileSync(w.piFile(pid), head + call("first", 2, "Which step comes next?") + before + call("second", 20, "Which other step?") + answer(21, link));
		return w.read().map(r => [r.asked_at, r.owner_answer ?? null, r.answer_unsure ?? false]);
	};
	// The link names the second call: the first question has no answer.
	assert.deepEqual(read("second"), [[at(2), null, false], [at(20), rec, false]]);
	// No link: either use can own the result, so neither answer is known.
	assert.deepEqual(read(null), [[at(2), null, true], [at(20), null, true]]);
	// No link, and the first call has an answer: the result can be a second one of the first call.
	assert.deepEqual(read(null, answer(3, "first")), [[at(2), rec, false], [at(20), null, true]]);
});

test("a second timed result of an answered use goes to no other use, and makes only a question with another answer not sure", t => {
	const w = world(t);
	const sid = "66666666-2222-3333-4444-555555555555", rec = "Run the tests (Recommended)";
	const q = { header: "Next", question: "Which step comes next?", multiSelect: false, options: [opt(rec), opt("Stop")] };
	const q2 = { ...q, question: "Which step comes last?" };
	const at = (s: number) => `2026-12-19T10:00:${String(s).padStart(2, "0")}.000Z`;
	const call = (uuid: string, s: number) => JSON.stringify({ type: "assistant", uuid, timestamp: at(s),
		message: { role: "assistant", content: [{ type: "tool_use", id: "toolu_t", name: "AskUserQuestion", input: { questions: [q, q2] } }] } }) + "\n";
	const reply = (s: number, answer: string) => JSON.stringify({ type: "user", uuid: `r${s}`, parentUuid: "second", timestamp: at(s),
		message: { role: "user", content: [{ type: "tool_result", tool_use_id: "toolu_t", content: "answered" }] }, toolUseResult: { answers: { [q.question]: answer, [q2.question]: rec } } }) + "\n";
	// Both results link to the second use. The first use has no answer.
	const read = (later: string) => {
		writeFileSync(w.claudeFile(sid), call("first", 2) + call("second", 20) + reply(21, rec) + reply(22, later));
		return w.read().map(r => [r.asked_at, r.answered_at ?? null, r.owner_answer ?? null, r.answer_unsure ?? false]);
	};
	const open = [at(2), null, null, false], sure = [at(20), at(21), rec, false];
	assert.deepEqual(read(rec), [open, open, sure, sure]);
	assert.deepEqual(read("Stop"), [open, open, [at(20), null, null, true], sure]);
});

test("a result copy gives no answer to a use of a call id used again: only a timed result counts", t => {
	const w = world(t);
	const sid = "44444444-2222-3333-4444-555555555555", rec = "Run the tests (Recommended)";
	const q = { header: "Next", question: "Which step comes next?", multiSelect: false, options: [opt(rec), opt("Stop")] };
	const at = (s: number) => `2026-12-19T10:00:${String(s).padStart(2, "0")}.000Z`;
	const use = { type: "tool_use", id: "toolu_r", name: "AskUserQuestion", input: { questions: [q] } };
	const result = (text: string) => ({ type: "tool_result", tool_use_id: "toolu_r", content: text });
	const said = `User has answered your questions: "${q.question}"="${rec}". You can now continue`;
	const call = (uuid: string, s: number) => JSON.stringify({ type: "assistant", uuid, timestamp: at(s), message: { role: "assistant", content: [use] } }) + "\n";
	const reply = (s: number, parentUuid: string) => JSON.stringify({ type: "user", uuid: `r${s}`, parentUuid, timestamp: at(s),
		message: { role: "user", content: [result(said)] }, toolUseResult: { answers: { [q.question]: rec } } }) + "\n";
	// Copies with no time and no link, in `api-request-blob` lines.
	const blob = (x: object) => JSON.stringify({ type: "api-request-blob", sessionId: "s", hash: "h", message: { role: "user", content: [x] } }) + "\n";
	const read = (copied: string) => {
		// Claude asked at second 2 and got no result, then asked again at second 20 with the same id and input. Copies of the
		// call and of a result stand before the second call; the only timed result, at second 21, links to the second call.
		writeFileSync(w.claudeFile(sid), call("first", 2) + blob(use) + blob(result(copied)) + call("second", 20) + reply(21, "second"));
		return w.read().map(r => [r.asked_at, r.answered_at ?? null, r.owner_answer ?? null, r.answer_unsure ?? false]);
	};
	// The copy is of the timed result of the second use: the first use has no answer.
	assert.deepEqual(read(said), [[at(2), null, null, false], [at(20), at(21), rec, false]]);
	// A copy that no timed result confirms names no use: the first use has an answer that is not sure.
	assert.deepEqual(read(`User has answered your questions: "${q.question}"="Stop". You can now continue`),
		[[at(2), null, null, true], [at(20), at(21), rec, false]]);
});

test("a result copy with an answer that no timed result has leaves the open use not sure, wherever the copy stands", t => {
	const w = world(t);
	const sid = "55555555-2222-3333-4444-555555555555", rec = "Run the tests (Recommended)";
	const q = { header: "Next", question: "Which step comes next?", multiSelect: false, options: [opt(rec), opt("Stop")] };
	const at = (s: number) => `2026-12-19T10:00:${String(s).padStart(2, "0")}.000Z`;
	const result = (answer: string) => ({ type: "tool_result", tool_use_id: "toolu_s", content: `User has answered your questions: "${q.question}"="${answer}". You can now continue` });
	const call = (uuid: string, s: number) => JSON.stringify({ type: "assistant", uuid, timestamp: at(s),
		message: { role: "assistant", content: [{ type: "tool_use", id: "toolu_s", name: "AskUserQuestion", input: { questions: [q] } }] } }) + "\n";
	// The only timed result links to the first use. The copy has another answer, so it can be the answer of the second use.
	const reply = JSON.stringify({ type: "user", uuid: "r", parentUuid: "first", timestamp: at(21),
		message: { role: "user", content: [result(rec)] }, toolUseResult: { answers: { [q.question]: rec } } }) + "\n";
	const copy = JSON.stringify({ type: "api-request-blob", message: { role: "user", content: [result("Stop")] } }) + "\n";
	const first = call("first", 2), second = call("second", 20);
	for (const [order, lines] of Object.entries({
		"the copy, then the timed result": [first, copy, second, reply],
		"the timed result, then the copy": [first, second, reply, copy],
		"both before the second use": [first, reply, copy, second],
	})) {
		writeFileSync(w.claudeFile(sid), lines.join(""));
		assert.deepEqual(w.read().map(r => [r.asked_at, r.owner_answer ?? null, r.answer_unsure ?? false]), [[at(2), rec, false], [at(20), null, true]], order);
	}
});

test("a recommended option that starts a never-list action is parked; a harmless one is taken", t => {
	const w = world(t);
	const sid = "22222222-2222-3333-4444-555555555555";
	writeFileSync(w.claudeFile(sid), claudeAsk("toolu_a", "2026-12-19T10:00:00.000Z", [
		{ header: "Branch", question: "The branch is ready. What now?", multiSelect: false, options: [opt("Push to origin (Recommended)"), opt("Wait")] },
		{ header: "Next", question: "Which step comes next?", multiSelect: false, options: [opt("Run the tests (Recommended)"), opt("Stop")] },
	]));
	w.live([{ address: "t1", agent: "claude-code", session: sid }]);
	w.pass();
	const rows = w.rows();
	const push = rows.find(r => r.header === "Branch"), tests = rows.find(r => r.header === "Next");
	assert.equal(push.starts_action, "push");
	assert.equal(push.would_answer, "park");
	assert.equal(tests.starts_action, "none");
	assert.equal(tests.would_answer, "Run the tests (Recommended)");
});

test("an open question with no live pane gets no row", t => {
	const w = world(t);
	const sid = "33333333-2222-3333-4444-555555555555";
	writeFileSync(w.claudeFile(sid), claudeAsk("toolu_dead", "2026-12-19T10:00:00.000Z", [
		{ header: "Port", question: "Which port?", multiSelect: false, options: [opt("8080 (Recommended)"), opt("9090")] },
	]));
	w.live([{ address: "t1", agent: "claude-code", session: "44444444-0000-0000-0000-000000000000" }]);
	w.pass();
	assert.deepEqual(w.rows(), []);
});

test("a rejected Claude dialog and a cancelled Pi dialog are declined, not answers", t => {
	const w = world(t);
	const sid = "55555555-2222-3333-4444-555555555555", pid = "01a2bbbb-bbbb-7ccc-8ddd-eeeeeeeeeeee";
	const q = { header: "Next", question: "Which step comes next?", multiSelect: false, options: [opt("Run the tests (Recommended)"), opt("Wait")] };
	writeFileSync(w.claudeFile(sid), claudeAsk("toolu_esc", "2026-12-19T10:00:00.000Z", [q]));
	writeFileSync(w.piFile(pid), JSON.stringify({ type: "session", id: pid, timestamp: "2026-12-19T10:00:00.000Z", cwd: "/x" }) + "\n"
		+ JSON.stringify({ type: "message", timestamp: "2026-12-19T10:05:00.000Z",
			message: { role: "assistant", content: [{ type: "toolCall", id: "call_cx", name: "ask_user_question", arguments: { questions: [q] } }] } }) + "\n");
	w.live([{ address: "t1", agent: "claude-code", session: sid }, { address: "t2", agent: "pi", session: pid }]);
	w.pass();
	appendFileSync(w.claudeFile(sid), JSON.stringify({ type: "user", timestamp: "2026-12-19T10:10:00.000Z",
		message: { role: "user", content: [{ type: "tool_result", tool_use_id: "toolu_esc", is_error: true, content: "The user doesn't want to proceed with this tool use." }] },
		toolUseResult: "User rejected tool use" }) + "\n");
	appendFileSync(w.piFile(pid), JSON.stringify({ type: "message", timestamp: "2026-12-19T10:12:00.000Z",
		message: { role: "toolResult", toolCallId: "call_cx", toolName: "ask_user_question", content: [{ type: "text", text: "cancelled" }] },
		details: { answers: [], cancelled: true } }) + "\n");
	w.pass();
	const rows = w.rows();
	assert.equal(rows.length, 2);
	for (const r of rows) assert.equal(r.result, "declined");
	const { declined, diff } = tally(rows.map(r => ({ ...r, ...judge(r) })));
	assert.equal(declined, 2);
	assert.equal(diff.length, 0);
});

test("owner steps, spend and removal park", () => {
	const ask = (header: string, question: string, rec: string) => judge({ header, question, options: [rec, "Later"], recommended: rec, recommended_description: "" });
	const step = ask("Check", "Did you run the login on the Mac?", "I did it now (Recommended)");
	assert.equal(step.would_answer, "park");
	// The owner-step form of the supervisor's own questions: a letter tag before "Do:".
	assert.equal(ask("Mac", "[A] Do: Reload the page.", "Yes (Recommended)").would_answer, "park");
	const spend = ask("Budget", "Use 40 dollars of API credit for more scouts?", "Yes (Recommended)");
	assert.equal(spend.would_answer, "park");
	const remove = ask("Skill", "The skill is old. What now?", "Remove it (Recommended)");
	assert.equal(remove.would_answer, "park");
	// Only the owner trusts a folder.
	assert.equal(ask("Folder", "Do you trust the files in this folder?", "Trust folder (Recommended)").would_answer, "park");
});

test("a question that was asked and answered between two passes gets one row with the owner's answer", t => {
	const w = world(t);
	const sid = "66666666-2222-3333-4444-555555555555";
	w.pass(); // the first pass of the store: it sets the start of the record
	const asked = new Date(Date.now() - 60000).toISOString(), answered = new Date().toISOString();
	const q = { header: "Name", question: "Which name fits?", multiSelect: false, options: [opt("Alpha (Recommended)"), opt("Beta")] };
	writeFileSync(w.claudeFile(sid), claudeAsk("toolu_fast", asked, [q]) + claudeAnswer("toolu_fast", answered, { [q.question]: "Beta" }));
	w.pass();
	w.pass();
	const rows = w.rows();
	assert.equal(rows.length, 1);
	assert.equal(rows[0].owner_answer, "Beta");
	assert.equal(rows[0].result, "other_option");
	assert.equal(rows[0].asked_at, asked);
	assert.equal(rows[0].answered_at, answered);
});

test("rejudge keeps the stored park of an old row with no recommended_description; a stored take can become a park", () => {
	// A row of the first code: its first match (merge) stood in the description, which that code did not store.
	// The visible text matches another rule (publish), so a new judgment would move the label.
	const rec = "Worker after batch 3 (Recommended)";
	const old = { id: "m:s:1", asked_at: "2026-12-19T10:00:00.000Z", machine: "m",
		header: "Fill store", question: "Who publishes the store?", options: [rec, "Coordinator now"], recommended: rec,
		class: "risky", starts_action: "merge", would_answer: "park", reason: "stored",
		owner_answer: rec, answered_at: "2026-12-19T10:05:00.000Z", wait_min: 5, result: "same" };
	assert.equal(rejudge(old).would_answer, "park");
	assert.equal(rejudge(old).starts_action, "merge");
	// A stored take whose visible text now matches a rule.
	const take = { ...old, would_answer: rec, class: "choice", starts_action: "none", header: "Resume", question: "Stop the job?" };
	assert.equal(rejudge(take).would_answer, "park");
});
