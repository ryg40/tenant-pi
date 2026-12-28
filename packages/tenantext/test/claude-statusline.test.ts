// Claude Code status line context-window caching and standalone installer tests.
import assert from "node:assert/strict";
import { setMeter } from "../shared/quota-meters.mjs";
import { spawnSync } from "node:child_process";
import {
	closeSync, constants, existsSync, fstatSync, mkdirSync, mkdtempSync, openSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { test, type TestContext } from "node:test";
import { plainPaint } from "../extensions/ops-footer/paint.ts";
import { quotaRows } from "../extensions/ops-footer/render.ts";
import { accountText } from "./footer-fixtures.ts";
import type { LimitsSnapshot } from "../extensions/ops-footer/types.ts";
import { quotaView } from "../extensions/ops-footer/view.ts";

const claudeCodeDir = join(import.meta.dirname, "..", "claude-code");
const statuslineScript = join(claudeCodeDir, "scripts", "statusline-pi-footer.mjs");
const installScript = join(claudeCodeDir, "install-statusline.mjs");

function scratch(t: TestContext): string {
	const dir = mkdtempSync(join(tmpdir(), "claude-statusline-test-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	return dir;
}

/** Minimal offline tenantext stub so statusline-pi-footer.mjs executes main() without external Pi packages. */
function writeTenantextStub(root: string): string {
	const stub = join(root, "tenantext-stub");
	mkdirSync(join(stub, "extensions", "ops-footer", "layouts"), { recursive: true });
	mkdirSync(join(stub, "extensions", "context-meter"), { recursive: true });
	writeFileSync(
		join(stub, "extensions", "ops-footer", "layouts", "index.ts"),
		'export const defaultLayout = "v4";\nexport const layouts = { v4: () => ({ above: [], below: ["stub"] }) };\n',
	);
	writeFileSync(
		join(stub, "extensions", "ops-footer", "paint.ts"),
		"export const ansiPaint = { fg: (_k: string, t: string) => t };\nexport const plainPaint = ansiPaint;\n",
	);
	writeFileSync(
		join(stub, "extensions", "ops-footer", "render.ts"),
		"export const ALERT_DECAY_MS = 600_000;\nexport const alertKeys = () => [];\n",
	);
	writeFileSync(
		join(stub, "extensions", "context-meter", "snapshot.ts"),
		"export const snapshot = () => ({});\nexport const contextState = () => ({});\n",
	);
	writeFileSync(
		join(stub, "extensions", "ops-footer", "git.ts"),
		"export class GitAdapter { async refresh() { return undefined; } }\n",
	);
	writeFileSync(join(stub, "extensions", "ops-footer", "adapters.ts"), "export {};\n");
	return stub;
}

function runStatusline(root: string, stub: string, input: Record<string, unknown>, overrides: NodeJS.ProcessEnv = {}) {
	const home = join(root, "home");
	const cacheHome = join(root, "cache");
	const claudeDir = join(home, ".claude");
	mkdirSync(claudeDir, { recursive: true });
	const env: NodeJS.ProcessEnv = {
		PATH: process.env.PATH,
		HOME: home,
		XDG_CACHE_HOME: cacheHome,
		CLAUDE_CONFIG_DIR: claudeDir,
		PI_CODING_AGENT_DIR: join(home, ".pi", "agent"),
		PI_FOOTER_PROFILE: join(home, ".pi", "profiles", "absent"),
		PI_FOOTER_TENANTEXT: stub,
		PI_FOOTER_NO_REFRESH: "1",
		PI_FOOTER_WIDTH: "100",
		NO_COLOR: "1",
		...overrides,
	};
	const result = spawnSync(process.execPath, ["--no-warnings", statuslineScript], {
		input: JSON.stringify(input),
		env,
		encoding: "utf8",
		timeout: 10_000,
	});
	assert.equal(result.status, 0, result.stderr);
	return { result, cacheDir: join(cacheHome, "claude-pi-footer") };
}

function runInstaller(args: string[], home: string, extraEnv: NodeJS.ProcessEnv = {}) {
	return spawnSync(process.execPath, ["--no-warnings", installScript, ...args], {
		env: { PATH: process.env.PATH, HOME: home, ...extraEnv },
		encoding: "utf8",
		timeout: 10_000,
	});
}

test("session cache saves a valid context window size and computed used tokens, and loads older cache files", (t) => {
	const root = scratch(t);
	const stub = writeTenantextStub(root);
	const cacheDir = join(root, "cache", "claude-pi-footer");
	mkdirSync(cacheDir, { recursive: true });

	// Pre-populate an older version-1 session cache with no input/inputAt keys.
	const transcriptPath = join(root, "s1.jsonl");
	writeFileSync(transcriptPath, "");
	const legacy = {
		version: 1,
		scan: {
			path: transcriptPath,
			offset: 0,
			totals: { input: 10, output: 5, cacheRead: 0, cacheWrite: 0 },
			estimates: { prompt: 0, assistant: 0, think: 0, tools: 0 },
			sys: null,
			pending: null,
			tools: 0,
			state: "idle",
		},
		alerts: {},
	};
	writeFileSync(join(cacheDir, "session-s1.json"), JSON.stringify(legacy));

	const before = Date.now();
	runStatusline(root, stub, {
		session_id: "s1",
		transcript_path: transcriptPath,
		context_window: { context_window_size: 200_000, total_input_tokens: 42_000 },
	});
	const after = Date.now();

	const s1 = JSON.parse(readFileSync(join(cacheDir, "session-s1.json"), "utf8"));
	assert.equal(s1.version, 1);
	assert.deepEqual(s1.input, { context_window: { context_window_size: 200_000, used_tokens: 42_000 } });
	assert.equal(typeof s1.inputAt, "number");
	assert.ok(s1.inputAt >= before && s1.inputAt <= after);

	// Used tokens computed from used_percentage * context_window_size when total_input_tokens is absent.
	runStatusline(root, stub, {
		session_id: "s2",
		context_window: { context_window_size: 1_000_000, used_percentage: 12.5 },
	});
	const s2 = JSON.parse(readFileSync(join(cacheDir, "session-s2.json"), "utf8"));
	assert.deepEqual(s2.input, { context_window: { context_window_size: 1_000_000, used_tokens: 125_000 } });
	assert.equal(typeof s2.inputAt, "number");
	assert.ok(Number.isFinite(s2.inputAt) && s2.inputAt > 0);
});

test("session cache writes no window value when the size is absent or invalid", (t) => {
	const root = scratch(t);
	const stub = writeTenantextStub(root);

	const badCases: Array<[string, Record<string, unknown>]> = [
		["absent", {}],
		["zero", { context_window: { context_window_size: 0 } }],
		["negative", { context_window: { context_window_size: -200_000 } }],
		["string", { context_window: { context_window_size: "200000" } }],
		["null", { context_window: { context_window_size: null } }],
		["bool", { context_window: { context_window_size: true } }],
		["neg-product", { context_window: { context_window_size: -1000, used_percentage: -50 } }],
	];
	for (const [id, payload] of badCases) {
		const { cacheDir } = runStatusline(root, stub, { session_id: id, ...payload });
		const saved = JSON.parse(readFileSync(join(cacheDir, `session-${id}.json`), "utf8"));
		assert.equal(saved.input, undefined, id);
		assert.equal(saved.inputAt, undefined, id);
	}

	// Zero total_input_tokens is not positive, so used_tokens is omitted while valid window size is kept.
	const { cacheDir } = runStatusline(root, stub, {
		session_id: "zero-used",
		context_window: { context_window_size: 200_000, total_input_tokens: 0, used_percentage: 50 },
	});
	const zeroUsed = JSON.parse(readFileSync(join(cacheDir, "session-zero-used.json"), "utf8"));
	assert.deepEqual(zeroUsed.input, { context_window: { context_window_size: 200_000 } });

	// A subsequent run with a bad size clears a previously saved window size from the cache.
	runStatusline(root, stub, {
		session_id: "zero-used",
		context_window: { context_window_size: -1 },
	});
	const cleared = JSON.parse(readFileSync(join(cacheDir, "session-zero-used.json"), "utf8"));
	assert.equal(cleared.input, undefined);
	assert.equal(cleared.inputAt, undefined);
});

test("the Pi profile is PI_FOOTER_PROFILE, else tenant-pi when it is a folder, else tenant-pi-full", (t) => {
	const root = scratch(t);
	const stub = writeTenantextStub(root);
	// The row budget of the chosen profile shows which folder the script reads.
	writeFileSync(
		join(stub, "extensions", "ops-footer", "layouts", "index.ts"),
		'export const defaultLayout = "v4";\nexport const layouts = { v4: (_d: any, _c: any, s: any) => ({ above: [], below: [String(s.maximumRows)] }) };\n',
	);
	const pi = join(root, "home", ".pi");
	const profiles = join(pi, "profiles");
	const writeRows = (dir: string, maximumRows: number) => {
		mkdirSync(join(dir, "ops-footer"), { recursive: true });
		writeFileSync(join(dir, "ops-footer", "settings.json"), JSON.stringify({ maximumRows }));
	};
	const rows = (profile?: string) =>
		runStatusline(root, stub, { session_id: "profile" }, { PI_FOOTER_PROFILE: profile }).result.stdout;

	// No profile folder: the row budget of PI_CODING_AGENT_DIR is the fallback of the profile budget.
	writeRows(join(pi, "agent"), 9);
	assert.equal(rows(), "9");

	// Only the folder of an older install; PI_CODING_AGENT_DIR is also a folder and does not select the profile.
	writeRows(join(profiles, "tenant-pi-full"), 7);
	assert.equal(rows(), "7");

	// A file with the name tenant-pi is no profile.
	writeFileSync(join(profiles, "tenant-pi"), "");
	assert.equal(rows(), "7");
	rmSync(join(profiles, "tenant-pi"));

	writeRows(join(profiles, "tenant-pi"), 6);
	assert.equal(rows(), "6");

	writeRows(join(root, "chosen"), 5);
	assert.equal(rows(join(root, "chosen")), "5");
	// An empty value counts as not set.
	assert.equal(rows(""), "6");
});

test("install-statusline writes the kit statusLine with record and backup, updates on clone move, and removes only its own", (t) => {
	const root = scratch(t);
	const home = join(root, "home");
	const claudeDir = join(root, "claude-config");
	mkdirSync(home, { recursive: true });
	mkdirSync(claudeDir, { recursive: true });
	const settingsPath = join(claudeDir, "settings.json");
	const recordPath = join(claudeDir, "tenantext", "tenant-kit-statusline.json");
	const initialText = '{\n    "theme": "dark"\n}\n';
	writeFileSync(settingsPath, initialText);

	// plan writes nothing.
	const plan = runInstaller(["plan", "--claude-dir", claudeDir], home);
	assert.equal(plan.status, 0, plan.stderr);
	assert.equal(readFileSync(settingsPath, "utf8"), initialText);
	assert.throws(() => readFileSync(recordPath), { code: "ENOENT" });
	assert.deepEqual(readdirSync(claudeDir).filter((n) => n.startsWith("settings.json.bak-")), []);

	// apply sets statusLine, creates one backup, writes the record with mode 0600, and keeps existing keys.
	const apply = runInstaller(["apply", "--claude-dir", claudeDir], home);
	assert.equal(apply.status, 0, apply.stderr);
	const expectedValue = {
		type: "command",
		command: `node --no-warnings '${statuslineScript}'`,
		padding: 0,
		refreshInterval: 10,
	};
	const afterApply = JSON.parse(readFileSync(settingsPath, "utf8"));
	assert.equal(afterApply.theme, "dark");
	assert.deepEqual(afterApply.statusLine, expectedValue);
	const readRecord = () => {
		const fd = openSync(recordPath, constants.O_RDONLY | constants.O_NOFOLLOW);
		try {
			assert.equal(fstatSync(fd).mode & 0o777, 0o600);
			return JSON.parse(readFileSync(fd, "utf8"));
		} finally { closeSync(fd); }
	};
	assert.deepEqual(readRecord(), { version: 1, statusLine: expectedValue });
	const backupsAfterFirst = readdirSync(claudeDir).filter((n) => n.startsWith("settings.json.bak-"));
	assert.equal(backupsAfterFirst.length, 1);
	assert.equal(readFileSync(join(claudeDir, backupsAfterFirst[0]), "utf8"), initialText);

	// Second apply is idempotent and makes no extra backup.
	const second = runInstaller(["apply", "--claude-dir", claudeDir], home);
	assert.equal(second.status, 0, second.stderr);
	assert.equal(readdirSync(claudeDir).filter((n) => n.startsWith("settings.json.bak-")).length, 1);

	// A moved clone: statusLine matches its record, so apply updates both to the current clone path.
	const movedValue = {
		type: "command",
		command: "node --no-warnings '/old-clone/packages/tenantext/claude-code/scripts/statusline-pi-footer.mjs'",
		padding: 0,
		refreshInterval: 10,
	};
	writeFileSync(settingsPath, JSON.stringify({ theme: "dark", statusLine: movedValue }, null, 2) + "\n");
	const movedRecord = openSync(recordPath, constants.O_WRONLY | constants.O_TRUNC | constants.O_NOFOLLOW);
	try { writeFileSync(movedRecord, JSON.stringify({ version: 1, statusLine: movedValue }, null, 2) + "\n"); }
	finally { closeSync(movedRecord); }
	const moved = runInstaller(["apply", "--claude-dir", claudeDir], home);
	assert.equal(moved.status, 0, moved.stderr);
	assert.deepEqual(JSON.parse(readFileSync(settingsPath, "utf8")).statusLine, expectedValue);
	assert.deepEqual(readRecord(), { version: 1, statusLine: expectedValue });

	// remove deletes only the kit's statusLine and records null.
	const removed = runInstaller(["remove", "--claude-dir", claudeDir], home);
	assert.equal(removed.status, 0, removed.stderr);
	const afterRemove = JSON.parse(readFileSync(settingsPath, "utf8"));
	assert.equal(afterRemove.theme, "dark");
	assert.equal(Object.hasOwn(afterRemove, "statusLine"), false);
	assert.deepEqual(readRecord(), { version: 1, statusLine: null });
});

test("install-statusline preserves a user statusLine unless --replace is passed", (t) => {
	const root = scratch(t);
	const home = join(root, "home");
	const claudeDir = join(root, "claude-config");
	mkdirSync(home, { recursive: true });
	mkdirSync(claudeDir, { recursive: true });
	const settingsPath = join(claudeDir, "settings.json");
	const recordPath = join(claudeDir, "tenantext", "tenant-kit-statusline.json");
	const userStatusLine = { type: "command", command: "node /custom/mine.mjs", padding: 1 };
	const initialText = JSON.stringify({ statusLine: userStatusLine, theme: "light" }, null, 2) + "\n";
	writeFileSync(settingsPath, initialText);

	// apply without --replace leaves the user's statusLine untouched and creates no backup or record.
	const skipped = runInstaller(["apply", "--claude-dir", claudeDir], home);
	assert.equal(skipped.status, 0, skipped.stderr);
	assert.equal(readFileSync(settingsPath, "utf8"), initialText);
	assert.equal(existsSync(recordPath), false);
	assert.deepEqual(readdirSync(claudeDir).filter((n) => n.startsWith("settings.json.bak-")), []);

	// remove also leaves the user's statusLine untouched.
	const removeSkipped = runInstaller(["remove", "--claude-dir", claudeDir], home);
	assert.equal(removeSkipped.status, 0, removeSkipped.stderr);
	assert.equal(readFileSync(settingsPath, "utf8"), initialText);

	// apply --replace backs up settings.json, installs the kit statusLine, and records it.
	const replaced = runInstaller(["apply", "--claude-dir", claudeDir, "--replace"], home);
	assert.equal(replaced.status, 0, replaced.stderr);
	const expectedValue = {
		type: "command",
		command: `node --no-warnings '${statuslineScript}'`,
		padding: 0,
		refreshInterval: 10,
	};
	const afterReplace = JSON.parse(readFileSync(settingsPath, "utf8"));
	assert.equal(afterReplace.theme, "light");
	assert.deepEqual(afterReplace.statusLine, expectedValue);
	assert.deepEqual(JSON.parse(readFileSync(recordPath, "utf8")), { version: 1, statusLine: expectedValue });
	assert.equal(readdirSync(claudeDir).filter((n) => n.startsWith("settings.json.bak-")).length, 1);

	// Once the user edits the installed statusLine, apply without --replace and remove both keep it.
	const userEdited = { ...expectedValue, refreshInterval: 30 };
	const editedText = JSON.stringify({ statusLine: userEdited, theme: "light" }, null, 2) + "\n";
	writeFileSync(settingsPath, editedText);
	const keepEdited = runInstaller(["apply", "--claude-dir", claudeDir], home);
	assert.equal(keepEdited.status, 0, keepEdited.stderr);
	assert.equal(readFileSync(settingsPath, "utf8"), editedText);
	const removeEdited = runInstaller(["remove", "--claude-dir", claudeDir], home);
	assert.equal(removeEdited.status, 0, removeEdited.stderr);
	assert.equal(readFileSync(settingsPath, "utf8"), editedText);
	assert.deepEqual(JSON.parse(readFileSync(recordPath, "utf8")), { version: 1, statusLine: null });
});

test("install-statusline writes live ~/.claude when CLAUDE_CONFIG_DIR is a slot folder, and refuses explicit --claude-dir on a slot folder", (t) => {
	const root = scratch(t);
	const home = join(root, "home");
	const liveDir = join(home, ".claude");
	const slot2 = join(home, ".local", "state", "claude-accounts", "2");
	mkdirSync(liveDir, { recursive: true });
	mkdirSync(slot2, { recursive: true });

	// Inherited CLAUDE_CONFIG_DIR pointing to slot 2 redirects to live ~/.claude.
	const applied = runInstaller(["apply"], home, { CLAUDE_CONFIG_DIR: slot2 });
	assert.equal(applied.status, 0, applied.stderr);
	assert.equal(existsSync(join(liveDir, "settings.json")), true);
	assert.equal(existsSync(join(slot2, "settings.json")), false);

	// Explicit --claude-dir pointing to slot 2 refuses and writes nothing there.
	const refused = runInstaller(["apply", "--claude-dir", slot2], home);
	assert.equal(refused.status, 1);
	assert.equal(existsSync(join(slot2, "settings.json")), false);
	assert.equal(existsSync(join(slot2, "tenantext")), false);
});

test("Claude status line rows keep the weekly chip and drop the session chip from mixed input", (t) => {
	const root = scratch(t);
	const stub = writeTenantextStub(root);
	writeFileSync(
		join(stub, "extensions", "ops-footer", "layouts", "index.ts"),
		'export const defaultLayout = "v4";\nexport const layouts = { v4: (data: { anthropic?: { accounts?: unknown } }) => ({ above: [], below: [JSON.stringify(data.anthropic?.accounts ?? [])] }) };\n',
	);
	mkdirSync(join(stub, "shared"), { recursive: true });
	writeFileSync(
		join(stub, "shared", "claude-accounts.mjs"),
		'export const accountsRoot = () => ".";\nexport const readState = () => ({ switchedAt: 0 });\nexport const slotSources = () => [{ slot: "1", active: true, accountKey: "a1" }, { slot: "2", active: false, accountKey: "a2" }];\n',
	);
	const cacheDir = join(root, "cache", "claude-pi-footer");
	mkdirSync(cacheDir, { recursive: true });
	const now = Date.now();
	const futureSec = Math.floor(now / 1000) + 3600;
	const futureIso = new Date(now + 3600_000).toISOString();
	writeFileSync(
		join(cacheDir, "usage-2.json"),
		JSON.stringify({
			at: now,
			account: "a2",
			limits: [
				{ kind: "session", percent: 25, resets_at: futureIso },
				{ kind: "weekly_all", percent: 30, resets_at: futureIso },
			],
		}),
	);

	const { result } = runStatusline(root, stub, {
		session_id: "mixed-limits",
		cost: { total_duration_ms: 1000 },
		rate_limits: {
			five_hour: { used_percentage: 20, resets_at: futureSec },
			seven_day: { used_percentage: 40, resets_at: futureSec },
		},
	});
	const accounts = JSON.parse(result.stdout) as Array<{ label: string; windows: Array<{ name: string; percent: number }> }>;
	assert.deepEqual(
		accounts.map((a) => [a.label, a.windows.map((w) => [w.name, w.percent])]),
		[
			["Claude1*", [["7d", 60]]],
			["Claude2", [["7d", 70]]],
		],
	);
	// Neither the live session nor a saved reading restores a disabled row.
	const home = join(root, "home");
	const saved = () => readFileSync(join(cacheDir, "rate-limits-1.json"), "utf8");
	const before = saved();
	setMeter("claude", "1", false, home);
	const live = { cost: { total_duration_ms: 1 }, rate_limits: { seven_day: { used_percentage: 95, resets_at: futureSec } } };
	const remaining = JSON.parse(runStatusline(root, stub, live).result.stdout);
	assert.deepEqual(remaining.map((a: { label: string }) => a.label), ["Claude2"]);
	assert.equal(saved(), before);
	setMeter("claude", "2", false, home);
	assert.deepEqual(JSON.parse(runStatusline(root, stub, live).result.stdout), []);
});

/** A profile with the Google AI Ultra meter and Antigravity, and the reading of each login in the shared cache. */
async function googleFooter(t: TestContext) {
	const { sharedReadingPath } = await import("../extensions/google-ultra-usage/shared.ts");
	const root = scratch(t);
	const tenantext = join(import.meta.dirname, "..");
	const profile = join(root, "profile");
	const cacheDir = join(root, "cache", "claude-pi-footer");
	const bin = join(root, "bin");
	for (const dir of [join(profile, "ops-footer"), join(profile, "anthropic-usage"), cacheDir, bin]) mkdirSync(dir, { recursive: true });
	writeFileSync(join(profile, "settings.json"), JSON.stringify({ extensions: ["extensions/ops-footer/index.ts", "extensions/google-ultra-usage/index.ts"] }));
	writeFileSync(join(profile, "ops-footer", "settings.json"), JSON.stringify({ maximumRows: 12, antigravityUsage: "on" }));
	writeFileSync(join(profile, "anthropic-usage", "settings.json"), JSON.stringify({ mode: "off" }));
	// `agy` only has to be on the PATH: no background run starts.
	writeFileSync(join(bin, "agy"), "#!/bin/sh\nexit 1\n", { mode: 0o755 });
	const login = { x: "profile-x", y: "profile-y" };
	writeFileSync(join(profile, "auth.json"), JSON.stringify({ "google-ai-ultra": { type: "oauth", dpopKey: login } }));
	const now = Date.now();
	writeFileSync(join(cacheDir, "antigravity-usage.json"), JSON.stringify({
		at: now - 1000, windows: [{ name: "7d", percent: 40, resetsAt: now + 86_400_000 }],
		other: [{ name: "Claude and GPT models", windows: [{ name: "7d", percent: 90, resetsAt: now + 86_400_000 }] }],
	}));
	const readingOf = (key: { x: string; y: string }) => join(cacheDir, basename(sharedReadingPath({ dpopKey: key })));
	return {
		own: readingOf(login), other: readingOf({ x: "other-x", y: "other-y" }),
		reading: JSON.stringify({ checkedAt: now - 1000, remaining: 75, resetsAt: now + 86_400_000 }),
		rows: () => runStatusline(root, tenantext, { session_id: "google", cwd: root }, {
			PATH: `${bin}:${process.env.PATH}`, PI_FOOTER_PROFILE: profile, PI_FOOTER_WIDTH: "200",
		}).result.stdout.split("\n"),
	};
}
const googleMeter = (row: string) => /\bGoogle\b/.test(row);
const antigravityMeter = (row: string) => /\bAntigravity\b/.test(row);

test("Claude status line shows the Google reading of the profile login on the Antigravity row, and no reading of another login", async (t) => {
	const google = await googleFooter(t);
	writeFileSync(google.other, google.reading);
	const other = google.rows();
	assert.ok(other.some(antigravityMeter), "control: the Antigravity meter shows");
	assert.ok(!other.some(googleMeter), "a reading of another login shows no Google meter");

	writeFileSync(google.own, google.reading);
	const rows = google.rows();
	// The value of each meter (Google 75, Antigravity 40 used or 60 left), on one row.
	assert.ok(rows.some((row) => /\bGoogle\b.*\b75(?:\.\d+)?%/.test(row) && /\bAntigravity\b.*\b(?:40|60)(?:\.\d+)?%/.test(row)), rows.join("\n"));
});

test("Claude status line shows no Google meter when the reading path is a link to the reading of another login", async (t) => {
	const google = await googleFooter(t);
	writeFileSync(google.other, google.reading);
	symlinkSync(google.other, google.own);
	const rows = google.rows();
	assert.ok(rows.some(antigravityMeter), "control: the Antigravity meter shows");
	assert.ok(!rows.some(googleMeter), rows.join("\n"));
});

/** Slot 1 live; slots 2 and 3 saved with expired tokens; slot 2 has a usage reading of the given age. Lookups select one slot by its label. */
function expiredSlotRows(t: TestContext, readingAgeMs: number) {
	const root = scratch(t);
	const stub = writeTenantextStub(root);
	writeFileSync(
		join(stub, "extensions", "ops-footer", "layouts", "index.ts"),
		'export const defaultLayout = "v4";\nexport const layouts = { v4: (data: { anthropic?: unknown }) => ({ above: [], below: [JSON.stringify(data.anthropic ?? null)] }) };\n',
	);
	const now = Date.now();
	const slotDirs = ["2", "3"].map((n) => join(root, "slots", n));
	for (const dir of slotDirs) {
		mkdirSync(dir, { recursive: true });
		writeFileSync(join(dir, ".credentials.json"), JSON.stringify({ claudeAiOauth: { accessToken: "fixture-old", expiresAt: now - 60_000 } }));
	}
	mkdirSync(join(stub, "shared"), { recursive: true });
	// The stub store keeps the real mark rule of the shared module.
	const realStore = JSON.stringify(join(import.meta.dirname, "..", "shared", "claude-accounts.mjs"));
	writeFileSync(
		join(stub, "shared", "claude-accounts.mjs"),
		`export { loginExpiredMark } from ${realStore};\nexport const accountsRoot = () => ".";\nexport const readState = () => ({ switchedAt: 0 });\nexport const slotSources = () => [{ slot: "1", active: true, accountKey: "a1" }, { slot: "2", active: false, accountKey: "a2", configDir: ${JSON.stringify(slotDirs[0])} }, { slot: "3", active: false, accountKey: "a3", configDir: ${JSON.stringify(slotDirs[1])} }];\n`,
	);
	const cacheDir = join(root, "cache", "claude-pi-footer");
	mkdirSync(cacheDir, { recursive: true });
	const futureIso = new Date(now + 3600_000).toISOString();
	writeFileSync(join(cacheDir, "usage-2.json"), JSON.stringify({ at: now - readingAgeMs, attemptAt: now, account: "a2", limits: [{ kind: "weekly_all", percent: 45, resets_at: futureIso }] }));

	const { result } = runStatusline(root, stub, {
		session_id: "expired-slot",
		cost: { total_duration_ms: 1000 },
		rate_limits: { seven_day: { used_percentage: 40, resets_at: Math.floor(now / 1000) + 3600 } },
	});
	const limits = JSON.parse(result.stdout) as LimitsSnapshot;
	const view = quotaView(limits, now);
	const rows = quotaRows(view, 120, plainPaint, () => false, now);
	return {
		slot: (label: string) => limits.accounts.find((a) => a.label === label),
		row: (label: string) => accountText(rows.map(r => r.text), label),
		view,
	};
}

test("Claude status line shows an expired slot login as `login expired` after its stale reading, or alone, never `error`", (t) => {
	const { slot, row, view } = expiredSlotRows(t, 3 * 3600_000);
	const withReading = slot("Claude2")!, empty = slot("Claude3")!;
	assert.deepEqual([withReading.state, withReading.expired ?? false, withReading.windows.map((w) => w.percent)], ["unknown", true, [55]]);
	assert.deepEqual([empty.state, empty.expired ?? false, empty.windows], ["unknown", true, []]);
	const row2 = row("Claude2"), row3 = row("Claude3");
	assert.ok(row2.includes("55%") && row2.includes("login expired") && !row2.includes("error"));
	assert.ok(row3.includes("login expired") && !row3.includes("error"));
	assert.equal(view.stale, false);
});

test("Claude status line shows a fresh reading of an expired slot login as ok, with no `login expired` mark", (t) => {
	const { slot, row } = expiredSlotRows(t, 60_000);
	const fresh = slot("Claude2")!;
	assert.deepEqual([fresh.state, fresh.expired ?? false, fresh.windows.map((w) => w.percent)], ["ok", false, [55]]);
	const row2 = row("Claude2");
	assert.ok(row2.includes("55%") && !row2.includes("login expired") && !row2.includes("error"));
});
