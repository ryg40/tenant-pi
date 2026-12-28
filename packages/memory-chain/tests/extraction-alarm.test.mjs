import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { check, judge, main, STATE_FILE } from "../src/extraction-alarm.mjs";

const NOW = Date.UTC(2026, 0, 2, 12);
const MINUTE = 60_000;

function scratch(t) {
	const dir = mkdtempSync(join(tmpdir(), "extraction-alarm-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	return dir;
}
/** Archives as `[minutes ago, ".done" | ".failed.json" | both]`. */
function fixture(root, archives) {
	const store = join(root, "store");
	archives.forEach(([ago, ...markers], index) => {
		const dir = join(store, "acc", "user", `u${index % 2}`, "sessions", `s${index}`, "history", "archive_001");
		mkdirSync(dir, { recursive: true });
		const when = new Date(NOW - ago * MINUTE);
		for (const marker of markers) { writeFileSync(join(dir, marker), "{}"); utimesSync(join(dir, marker), when, when); }
		utimesSync(dir, when, when);
	});
	return store;
}
const run = (root, store) => check({ store, now: NOW, file: join(root, "state", STATE_FILE) });
const done = (count, from = 100) => Array.from({ length: count }, (_, index) => [from + index, ".done"]);

test("a healthy store gives no alarm; markers older than 24 hours and a young archive with no marker do not count", (t) => {
	const root = scratch(t);
	const state = run(root, fixture(root, [...done(10), [25 * 60, ".failed.json"], [5]]));
	assert.deepEqual([state.done, state.failed, state.rate, state.streak, state.waiting, state.alarm], [10, 0, 0, 0, 0, false]);
});

test("a rate above 2% gives the alarm from two failures on; 2% does not", (t) => {
	const a = scratch(t), b = scratch(t), c = scratch(t);
	assert.equal(run(a, fixture(a, [[200, ".failed.json"], [201, ".failed.json"], ...done(98)])).alarm, false);
	assert.equal(run(c, fixture(c, [[200, ".failed.json"], ...done(48)])).alarm, false);
	const state = run(b, fixture(b, [[200, ".failed.json"], [201, ".failed.json"], ...done(97)]));
	assert.deepEqual([state.alarm, state.failing, state.failed, state.streak], [true, true, 2, 0]);
});

test("archives with no marker after 2 hours give the alarm, also after days and also when an attempt changed the folder", (t) => {
	const root = scratch(t), store = fixture(root, [[3 * 60, "messages.jsonl"], [5 * 24 * 60, "messages.jsonl"], [3 * 60, "messages.jsonl", ".meta.json"]]);
	const now = new Date(NOW - MINUTE);
	utimesSync(join(store, "acc/user/u0/sessions/s2/history/archive_001"), now, now);
	const state = run(root, store);
	assert.deepEqual([state.done, state.failed, state.waiting, state.failing, state.alarm], [0, 0, 3, false, true]);
});

test("a pause of OpenViking gives the alarm at once; a damaged pause file is an error, not a pass", (t) => {
	const root = scratch(t), store = fixture(root, done(10)), pause = (text) => { writeFileSync(join(root, "session_extraction_pause.json"), text); return run(root, store); };
	const state = pause('{"version":1,"accounts":{"a":{}}}');
	assert.deepEqual([state.paused, state.waiting, state.failing, state.alarm], [1, 0, false, true]);
	assert.equal(pause('{"version":1,"accounts":{}}').alarm, false);
	assert.deepEqual((({ error, alarm }) => [error, alarm])(pause("{")), ["EPAUSEFILE", undefined]);
});

test("a new retry of an old archive does not wait yet", (t) => {
	const root = scratch(t), store = fixture(root, [[9 * 24 * 60, "messages.jsonl"]]);
	const archive = join(store, "acc/user/u0/sessions/s0/history/archive_001"), copy = join(archive, ".failure-before-t1.json"), when = new Date(NOW - 5 * MINUTE);
	writeFileSync(copy, "{}");
	utimesSync(copy, when, when);
	utimesSync(archive, when, when);
	assert.equal(run(root, store).waiting, 0);
});

test("five failures in a row give the alarm at a low rate; four do not", () => {
	const markers = (failures) => [...Array.from({ length: 1000 }, (_, at) => ({ at, failed: false })), ...Array.from({ length: failures }, (_, i) => ({ at: 2000 + i, failed: true }))];
	assert.deepEqual([judge(markers(4)).alarm, judge(markers(5)).alarm, judge(markers(5)).streak], [false, true, 5]);
	assert.equal(judge([]).alarm, false);
});

test("a retry that worked counts as done", (t) => {
	const root = scratch(t);
	assert.deepEqual([1, 0], (({ done: ok, failed }) => [ok, failed])(run(root, fixture(root, [[10, ".failed.json", ".done"]]))));
});

test("the state file is private and the store stays as it was", (t) => {
	const root = scratch(t), store = fixture(root, [[10, ".failed.json"], ...done(3)]);
	const list = () => readdirSync(store, { recursive: true }).sort().map((name) => `${name} ${statSync(join(store, name)).mtimeMs}`);
	const before = list();
	run(root, store);
	assert.deepEqual(list(), before);
	assert.equal(statSync(join(root, "state", STATE_FILE)).mode & 0o777, 0o600);
	assert.deepEqual(readdirSync(join(root, "state")), [STATE_FILE]);
});

test("a store that is missing, has no account or has no archive is an error state and exit 1, never a quiet pass; a bad argument is exit 2", (t) => {
	const root = scratch(t), io = { env: { HOME: root }, stdout: { write() {} }, stderr: { write() {} } };
	mkdirSync(join(root, "empty"));
	mkdirSync(join(root, "other/acc/user/u/sessions/s/another-layout"), { recursive: true });
	for (const [name, code] of [["missing", "ENOENT"], ["empty", "ENOSTORE"], ["other", "ENOARCHIVE"]]) {
		assert.equal(main(["--store", join(root, name)], io), 1);
		const state = JSON.parse(readFileSync(join(root, ".local/state/tenant-pi/memory-chain", STATE_FILE), "utf8"));
		assert.deepEqual([state.error, state.alarm], [code, undefined]);
	}
	assert.equal(main([], io), 2);
});
