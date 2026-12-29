// The ops-footer status line of agy: the transcript scan, the input fields and the plain line. Run: node --test 'tests/*.test.mjs'
import assert from "node:assert/strict";
import { setMeter } from "../../tenantext/shared/quota-meters.mjs";
import { execFile, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
	appendFileSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, statSync, symlinkSync, utimesSync, writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import {
	currentWindowUsed, fallbackLine, footerSettings, inferEffort, mapAgentState, mergeHealthUrls, openVikingMemory,
	profileCache, profileReading, resolveProfileDir, scanTranscript, slotLimits, transcriptAllowed, usageLimits, withLock,
} from "../scripts/statusline-ops-footer.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const script = join(here, "..", "scripts", "statusline-ops-footer.mjs");

function scratch(t) {
	const dir = mkdtempSync(join(tmpdir(), "agy-statusline-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	return dir;
}

const line = value => JSON.stringify(value) + "\n";

test("the scan adds each agy entry type once and reads only complete lines", t => {
	const path = join(scratch(t), "transcript.jsonl");
	writeFileSync(path, [
		line({ type: "USER_INPUT", created_at: "2026-01-01T12:00:00Z", content: "u".repeat(40) }),
		line({ type: "SYSTEM_MESSAGE", content: "s".repeat(8) }),
		line({ type: "GENERIC", content: "g".repeat(12) }),
		line({ type: "PLANNER_RESPONSE", model: "model-one", input_tokens: 100, cache_read_tokens: 20, output_tokens: 30,
			thinking: "t".repeat(16), tool_calls: [{ name: "run_command" }, { name: "read_file" }] }),
		"not json\n",
	].join(""));
	let scan = scanTranscript(path, null);
	assert.equal(scan.startedAt, Date.parse("2026-01-01T12:00:00Z"));
	assert.deepEqual(scan.estimates, { prompt: 12, assistant: 26, think: 4, tools: 3 });
	assert.deepEqual(scan.totals, { input: 100, output: 30, cacheRead: 20, cacheWrite: 0 });
	assert.equal(scan.sys, 85);
	assert.equal(scan.tools, 2);
	assert.equal(scan.state, "working");
	assert.equal(scan.model, "model-one");

	// A line without its end waits for the next run; the scan reads no byte twice.
	const last = line({ type: "PLANNER_RESPONSE", model: "model-two", input_tokens: 150, output_tokens: 5 });
	appendFileSync(path, last.slice(0, 20));
	scan = scanTranscript(path, scan);
	assert.equal(scan.totals.output, 30);
	appendFileSync(path, last.slice(20));
	scan = scanTranscript(path, scan);
	assert.deepEqual(scan.totals, { input: 250, output: 35, cacheRead: 20, cacheWrite: 0 });
	assert.equal(scan.sys, 85);
	assert.equal(scan.lastInputTokens, 150);
	assert.equal(scan.state, "idle");
	assert.equal(scan.model, "model-two");
	assert.equal(scanTranscript(path, scan).totals.input, 250);

	// A shorter file is a new transcript: the scan starts again.
	writeFileSync(path, line({ type: "PLANNER_RESPONSE", input_tokens: 7, status: "ERROR" }));
	scan = scanTranscript(path, scan);
	assert.equal(scan.totals.input, 7);
	assert.equal(scan.state, "failed");
});

test("the agent state of the input maps to a footer state, else the scan state stays", () => {
	assert.equal(mapAgentState("THINKING", "idle"), "working");
	assert.equal(mapAgentState("input_needed", "idle"), "waiting");
	assert.equal(mapAgentState("error", "idle"), "failed");
	assert.equal(mapAgentState("done", "working"), "idle");
	assert.equal(mapAgentState("something-new", "working"), "working");
	assert.equal(mapAgentState(undefined, "failed"), "failed");
});

test("the effort comes from the input fields first, then the model id", () => {
	assert.equal(inferEffort({ model: { effort: "High" }, effort: "low" }, "m-low"), "high");
	assert.equal(inferEffort({ effort: { level: "medium" } }, "m-low"), "medium");
	assert.equal(inferEffort({ effort_level: "max" }, "m"), "max");
	assert.equal(inferEffort({}, "gemini-4-neon-xhigh"), "xhigh");
	assert.equal(inferEffort({ thinking: { enabled: true } }, "m"), "on");
	assert.equal(inferEffort({}, "m"), "off");
});

test("the used context prefers current_usage, then used_percentage, then the scan", () => {
	const scan = { lastInputTokens: 900 };
	const usage = { input_tokens: 100, cache_read_input_tokens: 20, cache_creation_input_tokens: 3 };
	assert.equal(currentWindowUsed({ current_usage: usage, used_percentage: 50, context_window_size: 1000 }, scan), 123);
	assert.equal(currentWindowUsed({ current_usage: {}, used_percentage: 12.5, context_window_size: 1000 }, scan), 125);
	assert.equal(currentWindowUsed({ used_percentage: 12.5, total_input_tokens: 5 }, scan), 900);
});

test("a measured 0 is a reading, and the session total is never the window fill", () => {
	const scan = { lastInputTokens: 900 };
	assert.equal(currentWindowUsed({ current_usage: { input_tokens: 0 }, used_percentage: 50, context_window_size: 1000 }, scan), 0);
	assert.equal(currentWindowUsed({ current_usage: { input_tokens: 0, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 } }, scan), 0);
	assert.equal(currentWindowUsed({ used_percentage: 0, context_window_size: 1000 }, scan), 0);
	assert.equal(currentWindowUsed({ current_usage: { input_tokens: "7" }, used_percentage: 1, context_window_size: 1000 }, scan), 10);
	assert.equal(currentWindowUsed({ total_input_tokens: 5 }, {}), undefined);
	assert.equal(currentWindowUsed({ current_usage: {}, total_input_tokens: 5 }, { lastInputTokens: null }), undefined);
});

test("the health URLs of the profile replace those of the Pi agent folder", () => {
	assert.deepEqual(mergeHealthUrls({ healthUrls: { OV: "marker-global", OK: "marker-ok" } }, { healthUrls: { OV: "marker-profile" } }),
		{ OV: "marker-profile", OK: "marker-ok" });
	assert.deepEqual(mergeHealthUrls({ healthUrls: ["bad"] }, undefined), {});
	assert.deepEqual(mergeHealthUrls(undefined, { healthUrls: { OK: "marker-ok" } }), { OK: "marker-ok" });
});

test("the profile folder: the variable, then the profiles folder, then ~/.pi/agent", t => {
	const home = scratch(t);
	const profiles = join(home, ".pi", "profiles");
	assert.equal(resolveProfileDir({}, home), join(home, ".pi", "agent"));
	mkdirSync(join(profiles, "a"), { recursive: true });
	writeFileSync(join(profiles, "a", "settings.json"), "{}");
	assert.equal(resolveProfileDir({}, home), join(profiles, "a"));
	mkdirSync(join(profiles, "b", "ops-footer"), { recursive: true });
	writeFileSync(join(profiles, "b", "ops-footer", "settings.json"), "{}");
	assert.equal(resolveProfileDir({}, home), join(profiles, "b"));
	assert.equal(resolveProfileDir({ PI_CODING_AGENT_DIR: join(profiles, "a") }, home), join(profiles, "a"));
	assert.equal(resolveProfileDir({ PI_CODING_AGENT_DIR: join(home, "missing") }, home), join(profiles, "b"));
	mkdirSync(join(profiles, "tenant-pi-full"));
	assert.equal(resolveProfileDir({}, home), join(profiles, "tenant-pi-full"));
	mkdirSync(join(profiles, "tenant-pi"));
	assert.equal(resolveProfileDir({}, home), join(profiles, "tenant-pi"));
	assert.equal(resolveProfileDir({ PI_FOOTER_PROFILE: join(home, "chosen") }, home), join(home, "chosen"));
});

test("the report mode prints the report and exits 0 with no input and an empty home", async t => {
	const home = scratch(t);
	const env = { PATH: process.env.PATH, HOME: home };
	const result = await new Promise(resolve => {
		// Standard input stays open: a read of it would hang until the time limit.
		const child = execFile(process.execPath, ["--no-warnings", script, "--report"], { env, cwd: home, timeout: 10000 },
			(error, stdout, stderr) => resolve({ code: error ? error.code ?? error.signal : 0, stdout, stderr }));
		t.after(() => child.stdin.destroy());
	});
	assert.equal(result.code, 0, result.stderr);
	assert.match(result.stdout, /^agy session lines: no status line/);
	assert.match(result.stdout, /\nMODEL /);
	assert.match(result.stdout, /\nLIMITS unavailable\n/);
	assert.equal(existsSync(join(home, ".cache")), false);
});

test("the report filters cached slots, and a disabled slot cannot claim a background poll", t => {
	const home = scratch(t), profile = join(home, ".pi/profiles/tenant-pi"), cache = join(home, ".cache/claude-pi-footer");
	const entry = join(home, "relocated.mjs");
	copyFileSync(script, entry);
	const env = { PATH: process.env.PATH, HOME: home, PI_FOOTER_NO_REFRESH: "1", PI_FOOTER_TENANTEXT: join(here, "../../tenantext") };
	const run = (...args) => execFileSync(process.execPath, ["--no-warnings", entry, ...args], { env, cwd: home, encoding: "utf8", timeout: 10000 });
	const write = (path, value) => {
		mkdirSync(dirname(path), { recursive: true });
		writeFileSync(path, line(value), { mode: 0o600 });
	};
	write(join(profile, "settings.json"), { extensions: ["extensions/codex-accounts/index.ts", "extensions/anthropic-usage/index.ts"] });
	const providers = ["openai-codex", "openai-codex-2"];
	write(join(profile, "auth.json"), Object.fromEntries(providers.map(p => [p, {}])));
	const now = Date.now();
	write(join(cache, "codex-usage.json"), { profileKey: profileCache("codex-usage", profile, home).key,
		snapshot: { checkedAt: now, staleAfter: 60000, accounts: providers.map(provider => ({ provider, state: "ok",
			windows: [{ label: "7d", remainingPercent: 70 }] })) } });
	const store = join(home, ".local/state/claude-accounts");
	write(join(store, "state.json"), { active: "1" });
	const login = { claudeAiOauth: { refreshToken: ["fixture", "one"].join("-") } };
	for (const dir of [join(home, ".claude"), join(store, "1")]) write(join(dir, ".credentials.json"), login);
	write(join(cache, "usage-1.json"), { at: now, limits: [{ kind: "weekly_all", percent: 20 }] });
	const before = run("--report");
	for (const name of [/Codex1/, /Codex2/, /Claude1/]) assert.match(before, name);
	setMeter("claude", "1", false, home);
	setMeter("claude", "2", false, home);
	setMeter("codex", "2", false, home);
	const after = run("--report");
	assert.match(after, /Codex1/);
	assert.doesNotMatch(after, /Codex2|Claude1/);
	run("--refresh-usage", "2");
	assert.equal(existsSync(join(cache, "usage-2.json")), false);

	// The last enabled login is gone. A report only reads; a direct refresh clears just that slot.
	const reading = () => JSON.parse(readFileSync(join(cache, "codex-usage.json"), "utf8")).snapshot.accounts;
	write(join(profile, "auth.json"), {});
	const original = reading();
	run("--report");
	assert.deepEqual(reading(), original);
	run("--refresh-quota", "codex");
	assert.deepEqual(reading().filter(a => a.windows.length).map(a => a.provider), ["openai-codex-2"]);
});

test("without tenantext the command prints one plain line and exits 0", async t => {
	const home = scratch(t);
	const input = { model: { display_name: "Model X" }, context_window: { used_percentage: 41.6 }, cwd: join(home, "demo") };
	const env = { PATH: process.env.PATH, HOME: home, XDG_CACHE_HOME: join(home, "cache"), PI_FOOTER_NO_REFRESH: "1",
		PI_FOOTER_TENANTEXT: join(home, "nonexistent") };
	const result = await new Promise(resolve => {
		const child = execFile(process.execPath, ["--no-warnings", script], { env, timeout: 10000 },
			(error, stdout, stderr) => resolve({ code: error ? error.code ?? 1 : 0, stdout, stderr }));
		child.stdin.end(JSON.stringify(input));
	});
	assert.equal(result.code, 0, result.stderr);
	assert.equal(result.stdout, "agy · Model X · 42% · demo");
	assert.equal(fallbackLine("not json"), "agy");
});

test("the plain line is one printable line", () => {
	const raw = JSON.stringify({ model: { display_name: "Mo\x1b[31mdel\x1b[0m\nX\r\u0007\u009b2J" },
		cwd: "/tmp/dir\x1b]0;title\x07name\nnext\u0085" });
	const out = fallbackLine(raw);
	assert.doesNotMatch(out, /[\x00-\x1f\x7f-\x9f]/);
	assert.equal(out.split("\n").length, 1);
	assert.match(out, /^agy · /);
	assert.doesNotMatch(fallbackLine("", "/tmp/x\ny"), /[\x00-\x1f]/);
});

test("a transcript path below antigravity-cli outside brain/<id>/.system_generated/logs is never read", t => {
	const home = scratch(t);
	const cli = join(home, ".gemini", "antigravity-cli");
	const logs = join(cli, "brain", "abc-1", ".system_generated", "logs");
	mkdirSync(logs, { recursive: true });
	const entry = line({ type: "PLANNER_RESPONSE", input_tokens: 11 });
	const good = join(logs, "transcript.jsonl");
	writeFileSync(good, entry);
	// Forbidden: settings.json, the sign-in file, another .jsonl in antigravity-cli, and links to them from outside.
	writeFileSync(join(cli, "settings.json"), entry);
	writeFileSync(join(cli, "antigravity-oauth-token"), entry);
	writeFileSync(join(cli, "other.jsonl"), entry);
	writeFileSync(join(logs, "transcript_full.jsonl"), entry);
	const outside = join(home, "outside");
	mkdirSync(outside);
	symlinkSync(join(cli, "settings.json"), join(outside, "settings-link.jsonl"));
	symlinkSync(join(cli, "other.jsonl"), join(outside, "other-link.jsonl"));
	symlinkSync(good, join(outside, "good-link.jsonl"));
	symlinkSync(cli, join(outside, "cli-dir"));
	const forbidden = [join(cli, "settings.json"), join(cli, "antigravity-oauth-token"), join(cli, "other.jsonl"),
		join(logs, "transcript_full.jsonl"), join(outside, "settings-link.jsonl"), join(outside, "other-link.jsonl"),
		join(outside, "good-link.jsonl"), join(outside, "cli-dir", "other.jsonl"), join(logs, "..", "..", "..", "other.jsonl")];
	for (const path of forbidden) {
		const scan = scanTranscript(path, null, home);
		assert.equal(scan.offset, 0, path);
		assert.equal(scan.totals.input, 0, path);
	}
	assert.equal(transcriptAllowed(join(cli, "settings.json"), home), false);
	assert.equal(scanTranscript(good, null, home).totals.input, 11);
	// A plain .jsonl file outside antigravity-cli is read (the unit tests use such files).
	writeFileSync(join(outside, "plain.jsonl"), entry);
	assert.equal(scanTranscript(join(outside, "plain.jsonl"), null, home).totals.input, 11);
});

test("an open /goal of agy gives the goal row, and its end marker removes it", async t => {
	const home = scratch(t), work = scratch(t);
	// agy names the transcript below antigravity/ and writes it below antigravity-cli/.
	const logs = join(home, ".gemini", "antigravity-cli", "brain", "c1", ".system_generated", "logs");
	mkdirSync(logs, { recursive: true });
	const path = join(logs, "transcript.jsonl");
	const markers = "include <!-- GOAL_COMPLETE --> ... include <!-- GOAL_CANCELLED -->";
	writeFileSync(path, [
		line({ type: "USER_INPUT", created_at: new Date(Date.now() - 2 * 3_600_000).toISOString(), content: `<USER_REQUEST>\n/goal Write n.txt.\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n/goal is a [Slash Command]:\nThe user has marked this task with /goal. ${markers}\n</ADDITIONAL_METADATA>` }),
		line({ type: "PLANNER_RESPONSE", content: "The file is not there yet." }),
		line({ type: "SYSTEM_MESSAGE", content: `Stop hook blocked termination: ... ${markers}` }),
	].join(""));
	const input = { session_id: "c1", workspace: { current_dir: work },
		transcript_path: join(home, ".gemini", "antigravity", "brain", "c1", ".system_generated", "logs", "transcript.jsonl") };
	// The row is wide enough for the whole work path, also below a long temporary folder: the footer shortens a long path.
	const width = String(Math.max(100, work.length + 100));
	const env = { PATH: process.env.PATH, HOME: home, XDG_CACHE_HOME: join(home, "cache"), PI_FOOTER_NO_REFRESH: "1", PI_FOOTER_WIDTH: width, NO_COLOR: "1" };
	const output = () => new Promise(resolve => {
		const child = execFile(process.execPath, ["--no-warnings", script], { env, timeout: 20000 }, (error, stdout, stderr) => {
			assert.equal(error, null, stderr);
			resolve(stdout);
		});
		child.stdin.end(JSON.stringify(input));
	});
	// The folder row of the footer is not in the plain line: the footer rendered.
	const footer = text => text.split("\n").some(row => row.includes(work));
	let text = await output();
	assert.match(text, /\/goal active \(\d+h\)/);
	assert.ok(footer(text), text);
	appendFileSync(path, line({ type: "PLANNER_RESPONSE", content: "Done.\n\n<!-- GOAL_COMPLETE -->" }));
	text = await output();
	// The goal row, not a folder name with /goal in the work path.
	assert.doesNotMatch(text, /\/goal (active|paused)/);
	assert.ok(footer(text), text);
});

test("saved rows show again only while they fit: the agent works, the same session, no run at work", t => {
	const home = scratch(t), cache = join(home, "cache", "claude-pi-footer");
	const env = { PATH: process.env.PATH, HOME: home, XDG_CACHE_HOME: join(home, "cache"), PI_FOOTER_NO_REFRESH: "1", PI_FOOTER_WIDTH: "120", NO_COLOR: "1" };
	const rows = (model, agent_state, session_id = "s1", pane = "") => execFileSync(process.execPath, ["--no-warnings", script], {
		env: { ...env, HERDR_PANE_ID: pane }, cwd: home, encoding: "utf8", timeout: 20000,
		input: JSON.stringify({ session_id, agent_state, cwd: home, model: { id: model } }) });
	// Set the start of the last full run: the test does not depend on the speed of the machine.
	const file = join(cache, "agy-session-s1.json");
	const lastRun = at => {
		const stored = JSON.parse(readFileSync(file, "utf8"));
		writeFileSync(file, JSON.stringify({ ...stored, run: { ...stored.run, at } }));
	};
	// The plain line has the model but no agent state: with the state word, a full run rendered the rows.
	const rendered = (text, model, state) => {
		assert.match(text, new RegExp(model));
		assert.match(text, new RegExp(`\\b${state}\\b`));
	};
	const first = rows("model-one", "working");
	rendered(first, "model-one", "working");
	lastRun(Date.now());
	assert.equal(rows("model-two", "working"), first);
	lastRun(Date.now() - 1000);
	rendered(rows("model-two", "idle"), "model-two", "idle");
	lastRun(Date.now() - 1000);
	rendered(rows("model-three", "idle"), "model-three", "idle");

	lastRun(Date.now() - 5000);
	const ended = Number(execFileSync(process.execPath, ["-p", "process.pid"], { encoding: "utf8" }));
	writeFileSync(join(cache, "agy-session-s1.run"), JSON.stringify({ pid: ended, at: Date.now() - 5000 }));
	rendered(rows("model-four", "idle"), "model-four", "idle");

	// Before the first prompt agy sends an empty ID.
	rendered(rows("model-five", "working", "", "pane-1"), "model-five", "working");
	rendered(rows("model-six", "working", "", "pane-2"), "model-six", "working");
});

test("the goal goes when the transcript cannot confirm it: a complete row that does not parse, or no transcript", t => {
	const path = join(scratch(t), "transcript.jsonl");
	const goal = line({ type: "USER_INPUT", content: "<USER_REQUEST>\n/goal Write n.txt.\n</USER_REQUEST>\n/goal is a [Slash Command]:" });
	writeFileSync(path, goal + line({ type: "PLANNER_RESPONSE", model: "model-one" }));
	let scan = scanTranscript(path, null);
	assert.ok(scan.goal);
	// A row without its end waits for the next run, and the goal stays.
	appendFileSync(path, '{"type":"PLANNER_RESPONSE","content":"<!-- GOAL_CAN');
	scan = scanTranscript(path, scan);
	assert.ok(scan.goal);
	// The row ends with no closing brace: it does not parse, and it can hold the end marker.
	appendFileSync(path, 'CELLED -->"\n');
	scan = scanTranscript(path, scan);
	assert.equal(scan.goal, null);
	assert.equal(scan.model, "model-one");
	assert.equal(scan.offset, statSync(path).size);
	appendFileSync(path, goal);
	scan = scanTranscript(path, scan);
	assert.ok(scan.goal);
	rmSync(path);
	scan = scanTranscript(path, scan);
	assert.equal(scan.goal, null);
	assert.equal(scan.model, "model-one");
});

test("a new file of the same size at the transcript path starts a fresh scan", t => {
	const dir = scratch(t);
	const path = join(dir, "transcript.jsonl");
	writeFileSync(path, line({ type: "PLANNER_RESPONSE", input_tokens: 100 }));
	const first = scanTranscript(path, null);
	assert.equal(first.totals.input, 100);
	const replacement = join(dir, "next.jsonl");
	writeFileSync(replacement, line({ type: "PLANNER_RESPONSE", input_tokens: 200 }));
	renameSync(replacement, path);
	// The cache round trip of the session file keeps dev and ino.
	const second = scanTranscript(path, JSON.parse(JSON.stringify(first)));
	assert.equal(second.totals.input, 200);
	assert.notEqual(second.ino, first.ino);
});

test("the global ~/.pi/agent health URLs apply also when PI_CODING_AGENT_DIR names a profile", t => {
	const home = scratch(t);
	const profile = join(home, ".pi", "profiles", "work");
	mkdirSync(join(home, ".pi", "agent", "ops-footer"), { recursive: true });
	mkdirSync(join(profile, "ops-footer"), { recursive: true });
	writeFileSync(join(home, ".pi", "agent", "ops-footer", "settings.json"), JSON.stringify({ healthUrls: { OV: "marker-global" } }));
	writeFileSync(join(profile, "ops-footer", "settings.json"), JSON.stringify({ healthUrls: { OK: "marker-profile" } }));
	const old = process.env.PI_CODING_AGENT_DIR;
	process.env.PI_CODING_AGENT_DIR = profile;
	t.after(() => { if (old === undefined) delete process.env.PI_CODING_AGENT_DIR; else process.env.PI_CODING_AGENT_DIR = old; });
	assert.equal(resolveProfileDir(process.env, home), profile);
	assert.deepEqual(footerSettings(resolveProfileDir(process.env, home), home).healthUrls, { OV: "marker-global", OK: "marker-profile" });
});

test("a Claude usage response with only five_hour and seven_day gives two limits", () => {
	const limits = usageLimits({ five_hour: { utilization: 12, resets_at: "2026-11-27T18:00:00Z" },
		seven_day: { utilization: 40.5, resets_at: "2026-12-01T00:00:00Z" } });
	assert.deepEqual(limits.map(l => [l.kind, l.percent, l.resets_at]),
		[["session", 12, "2026-11-27T18:00:00Z"], ["weekly_all", 40.5, "2026-12-01T00:00:00Z"]]);
	assert.deepEqual(usageLimits({ limits: [{ kind: "session", percent: 3 }], five_hour: { utilization: 9 } }).map(l => [l.kind, l.percent]),
		[["session", 3]]);
	assert.deepEqual(usageLimits({}), []);
	assert.deepEqual(usageLimits(null), []);
});

test("the Codex and Copilot caches of two profiles never mix", t => {
	const home = scratch(t);
	const main = join(home, ".pi", "profiles", "tenant-pi");
	const other = join(home, ".pi", "profiles", "other");
	mkdirSync(main, { recursive: true });
	mkdirSync(other, { recursive: true });
	const a = profileCache("codex-usage", main, home), b = profileCache("codex-usage", other, home);
	assert.equal(a.file, "codex-usage.json");
	assert.match(b.file, /^codex-usage-[0-9a-f]{8}\.json$/);
	assert.notEqual(a.key, b.key);
	assert.match(profileCache("copilot-usage", other, home).name, new RegExp(`^copilot-usage-${b.key}$`));
	// Only a reading with the key of the cache is accepted, also under the plain name of the default profile.
	const legacy = { attemptAt: 1, snapshot: {} };
	assert.equal(profileReading(legacy, a), undefined);
	assert.equal(profileReading({ ...legacy, profileKey: b.key }, a), undefined);
	assert.deepEqual(profileReading({ ...legacy, profileKey: a.key }, a), { ...legacy, profileKey: a.key });
	assert.equal(profileReading(legacy, b), undefined);
	assert.equal(profileReading({ ...legacy, profileKey: a.key }, b), undefined);
	assert.deepEqual(profileReading({ ...legacy, profileKey: b.key }, b), { ...legacy, profileKey: b.key });
});

test("the lock: one of two overlapping runs runs, the lock file stays, and the next run takes it", async t => {
	const dir = scratch(t);
	const path = join(dir, "meter.lock");
	let entered, release;
	const started = new Promise(done => { entered = done; });
	const gate = new Promise(done => { release = done; });
	// A failed assertion still ends the first run, so its lock holder ends too.
	t.after(() => release());
	const first = withLock("meter", async () => { entered("entered"); await gate; return "ran"; }, dir);
	// Fail fast instead of hanging if the first lock attempt exits without entering the task (e.g. missing python3).
	assert.equal(await Promise.race([started, first.then(() => "exited")]), "entered");
	let secondRan = false;
	assert.equal(await withLock("meter", async () => { secondRan = true; return "ran"; }, dir), undefined);
	assert.equal(secondRan, false);
	release();
	assert.equal(await first, "ran");
	assert.equal(statSync(path).mode & 0o777, 0o600);
	// The lock file is never deleted, and the kernel lock ended with the first run.
	assert.equal(await withLock("meter", async () => "again", dir), "again");
	assert.equal(existsSync(path), true);
	// No lock folder: no lock, and the task does not run.
	assert.equal(await withLock("meter", async () => "ran", join(dir, "absent")), undefined);
});

test("the OpenViking row needs a session id and takes the time of the cursor file", t => {
	const dir = scratch(t);
	const state = join(dir, "agy"), ov = join(dir, "ov");
	mkdirSync(state); mkdirSync(ov);
	writeFileSync(join(state, "s1.json"), JSON.stringify({ sentStep: 3, committedStep: 3 }));
	const at = Date.parse("2026-01-02T03:04:05Z");
	utimesSync(join(state, "s1.json"), at / 1000, at / 1000);
	writeFileSync(join(ov, "last-capture.json"), JSON.stringify({ cc_session_id: "", commit_count: 4, ts: at }));
	assert.deepEqual(openVikingMemory("", at + 1000, state, ov), { running: [] });
	assert.deepEqual(openVikingMemory(undefined, at + 1000, state, ov), { running: [] });
	const memory = openVikingMemory("s1", at + 1000, state, ov);
	assert.equal(memory.last, "commit");
	assert.equal(memory.added, undefined);
	// A recall after the mtime of the cursor and before now wins: the cursor counts at its file time, not at now.
	writeFileSync(join(ov, "last-recall.json"), JSON.stringify({ cc_session_id: "s1", count: 2, ts: at + 500 }));
	assert.equal(openVikingMemory("s1", at + 1000, state, ov).last, "recall");
});

test("Claude slot row keeps the weekly chip and drops the session chip from mixed input", t => {
	const dir = scratch(t);
	const now = Date.parse("2026-12-11T12:00:00Z");
	const futureIso = "2026-12-12T12:00:00Z";
	writeFileSync(join(dir, "usage-2.json"), JSON.stringify({
		at: now,
		account: "a2",
		limits: [
			{ kind: "session", percent: 25, resets_at: futureIso },
			{ kind: "weekly_all", percent: 30, resets_at: futureIso },
		],
	}));
	const row = slotLimits({ slot: "2", accountKey: "a2" }, now, 60_000, false, dir);
	assert.equal(row?.account.label, "Claude2");
	assert.deepEqual(row?.account.windows.map(w => [w.name, w.percent]), [["7d", 70]]);
});

test("agy status line shows an expired saved Claude slot as `login expired`, drops reset windows, and keeps the group not stale", async t => {
	const root = scratch(t);
	const home = join(root, "home");
	const stateHome = join(root, "state");
	const cacheHome = join(root, "cache");
	const claudeDir = join(home, ".claude");
	const profile = join(home, ".pi", "profiles", "tenant-pi");
	const store = join(stateHome, "claude-accounts");
	const cacheDir = join(cacheHome, "claude-pi-footer");
	const now = Date.now();
	const futureIso = new Date(now + 3600_000).toISOString();
	const pastIso = new Date(now - 60_000).toISOString();
	const key = uuid => createHash("sha256").update(uuid).digest("hex").slice(0, 12);

	mkdirSync(profile, { recursive: true });
	writeFileSync(join(profile, "settings.json"), JSON.stringify({ extensions: ["extensions/anthropic-usage/index.ts"] }));
	mkdirSync(store, { recursive: true });
	writeFileSync(join(store, "state.json"), JSON.stringify({ active: "1", switchedAt: 0 }));

	const writeLogin = (dir, uuid, token, expiresAt) => {
		mkdirSync(dir, { recursive: true });
		writeFileSync(join(dir, ".credentials.json"), JSON.stringify({ claudeAiOauth: { accessToken: token, expiresAt } }));
		writeFileSync(join(dir, ".claude.json"), JSON.stringify({ oauthAccount: { accountUuid: uuid } }));
	};
	writeLogin(claudeDir, "fixture-account-1", "fixture-live-slot-login", now + 3600_000);
	writeLogin(join(store, "1"), "fixture-account-1", "fixture-live-slot-login", now + 3600_000);
	writeLogin(join(store, "2"), "fixture-account-2", "fixture-old-slot-login", now - 60_000);
	writeLogin(join(store, "3"), "fixture-account-3", "fixture-old-slot-login", now - 60_000);

	mkdirSync(cacheDir, { recursive: true });
	writeFileSync(join(cacheDir, "usage-1.json"), JSON.stringify({
		at: now - 60_000, attemptAt: now, account: key("fixture-account-1"),
		limits: [{ kind: "weekly_all", percent: 40, resets_at: futureIso }],
	}));
	writeFileSync(join(cacheDir, "usage-2.json"), JSON.stringify({
		at: now - 3 * 3600_000, attemptAt: now, account: key("fixture-account-2"),
		limits: [{ kind: "weekly_all", percent: 45, resets_at: futureIso }],
	}));
	writeFileSync(join(cacheDir, "usage-3.json"), JSON.stringify({
		at: now - 60_000, attemptAt: now, account: key("fixture-account-3"),
		limits: [{ kind: "session", percent: 10, resets_at: futureIso }, { kind: "weekly_all", percent: 20, resets_at: pastIso }],
	}));

	const env = {
		PATH: process.env.PATH, HOME: home, XDG_STATE_HOME: stateHome, XDG_CACHE_HOME: cacheHome,
		CLAUDE_CONFIG_DIR: claudeDir, PI_FOOTER_PROFILE: profile,
		PI_FOOTER_NO_REFRESH: "1", PI_FOOTER_WIDTH: "120", NO_COLOR: "1",
	};
	const result = await new Promise(resolve => {
		const child = execFile(process.execPath, ["--no-warnings", script], { env, cwd: home, timeout: 10000 },
			(error, stdout, stderr) => resolve({ code: error ? error.code ?? error.signal : 0, stdout, stderr }));
		child.stdin.end("{}");
	});
	assert.equal(result.code, 0, result.stderr);
	const lines = result.stdout.split("\n");
	const row = label => lines.flatMap(l => l.split(" · ")).find(part => part.startsWith(`${label} `)) ?? "";
	const liveRow = row("Claude1*"), row2 = row("Claude2"), row3 = row("Claude3");
	assert.ok(liveRow && !liveRow.includes("login expired") && !liveRow.includes("error"), liveRow);
	assert.ok(row2.includes("55%") && row2.includes("login expired") && !row2.includes("error"), row2);
	assert.ok(row3.includes("login expired") && !/\d+%/.test(row3) && !row3.includes("error"), row3);
	assert.equal(lines.some(l => /\bstale\b/.test(l)), false, result.stdout);
});
