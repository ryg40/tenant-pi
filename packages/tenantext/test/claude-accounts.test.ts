import assert from "node:assert/strict";
import { fileEnv } from "./claude-file-fixture.ts";
import test from "node:test";
import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import { fileURLToPath } from "node:url";
import { meterState, setMeter } from "../shared/quota-meters.mjs";
import { chmodSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, readlinkSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { accountsRoot, AccountError, adopt, login, status, use } from "../shared/claude-accounts.mjs";
import { createAnthropicMeter } from "../extensions/anthropic-usage/accounts.ts";
import { parseAnthropicSettings } from "../extensions/anthropic-usage/settings.ts";
import { fileSharedStore, sharedReadingPath } from "../extensions/anthropic-usage/shared.ts";
import type { AnthropicCredential } from "../extensions/anthropic-usage/detect.ts";
import { anthropicStatus } from "../extensions/ops-footer/adapters.ts";

// Fixture values, built in parts. They are not credentials.
const part = (name: string) => [name, "fixture", "value".repeat(4)].join("-");
const NOW = Date.parse("2026-11-17T12:00:00Z");
const oauth = (name: string) => ({ accessToken: part(`${name}access`), refreshToken: part(`${name}refresh`), expiresAt: NOW + 3_600_000, subscriptionType: "max", scopes: ["user:inference"] });
const account = (name: string) => ({ accountUuid: `uuid-${name}`, emailAddress: `fixture-${name}` });

function fixtureHome() {
	const home = mkdtempSync(join(tmpdir(), "claude-accounts-"));
	const env = { HOME: home, ...fileEnv } as NodeJS.ProcessEnv;
	mkdirSync(join(home, ".claude"), { recursive: true });
	const credentials = join(home, ".claude", ".credentials.json"), claudeJson = join(home, ".claude.json");
	const write = (path: string, value: unknown) => { mkdirSync(join(path, ".."), { recursive: true }); writeFileSync(path, JSON.stringify(value), { mode: 0o600 }); };
	const read = (path: string) => JSON.parse(readFileSync(path, "utf8"));
	const slot = (n: string, file: string) => join(accountsRoot(env, home), n, file);
	return { home, env, credentials, claudeJson, write, read, slot, done: () => rmSync(home, { recursive: true, force: true }) };
}

test("use saves the live login to its slot first, then changes only claudeAiOauth and oauthAccount in the live files", () => {
	const f = fixtureHome();
	try {
		f.write(f.credentials, { claudeAiOauth: oauth("one"), mcpOAuth: { server: { kept: true } } });
		f.write(f.claudeJson, { oauthAccount: account("one"), projects: { kept: 1 }, theme: "dark" });
		adopt("1", { env: f.env, home: f.home, now: NOW });
		f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
		f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two"), onboarding: "slot-only" });
		// Claude Code renewed the live login after the adopt.
		const renewed = { ...oauth("one"), accessToken: part("onerenewed"), refreshToken: part("onerotated") };
		f.write(f.credentials, { claudeAiOauth: renewed, mcpOAuth: { server: { kept: true } } });

		use("2", { env: f.env, home: f.home, now: NOW + 1000 });
		assert.deepEqual(f.read(f.slot("1", ".credentials.json")).claudeAiOauth, renewed, "the renewed live login is saved to slot 1");
		assert.deepEqual(f.read(f.credentials), { claudeAiOauth: oauth("two"), mcpOAuth: { server: { kept: true } } });
		assert.deepEqual(f.read(f.claudeJson), { oauthAccount: account("two"), projects: { kept: 1 }, theme: "dark" });
		assert.equal(statSync(f.credentials).mode & 0o777, 0o600);
		assert.equal(statSync(f.claudeJson).mode & 0o777, 0o600);

		use("1", f);
		f.write(f.credentials, { claudeAiOauth: { accessToken: renewed.accessToken } });
		use("2", f);
		assert.deepEqual(f.read(f.slot("1", ".credentials.json")).claudeAiOauth, renewed, "an incomplete live login does not replace the saved login");
	} finally { f.done(); }
});

test("use 3 saves the live login back to its own slot first, then makes slot 3 live", () => {
	const f = fixtureHome();
	try {
		f.write(f.credentials, { claudeAiOauth: oauth("one"), mcpOAuth: { server: { kept: true } } });
		f.write(f.claudeJson, { oauthAccount: account("one"), projects: { kept: 1 } });
		adopt("1", { env: f.env, home: f.home, now: NOW });
		f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
		f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
		f.write(f.slot("3", ".credentials.json"), { claudeAiOauth: oauth("three") });
		f.write(f.slot("3", ".claude.json"), { oauthAccount: account("three") });
		const renewed = { ...oauth("one"), accessToken: part("onerenewed"), refreshToken: part("onerotated") };
		f.write(f.credentials, { claudeAiOauth: renewed, mcpOAuth: { server: { kept: true } } });

		use("3", { env: f.env, home: f.home, now: NOW + 1000 });
		assert.deepEqual(f.read(f.slot("1", ".credentials.json")).claudeAiOauth, renewed, "the renewed live login is saved to slot 1");
		assert.deepEqual(f.read(f.slot("2", ".credentials.json")).claudeAiOauth, oauth("two"), "slot 2 is unchanged");
		assert.deepEqual(f.read(f.credentials), { claudeAiOauth: oauth("three"), mcpOAuth: { server: { kept: true } } });
		assert.deepEqual(f.read(f.claudeJson), { oauthAccount: account("three"), projects: { kept: 1 } });
	} finally { f.done(); }
});

test("a Claude sign-in respects the live slot at completion and protects both logins on cancellation or a duplicate", t => {
	const f = fixtureHome();
	t.after(f.done);
	f.write(f.credentials, { claudeAiOauth: oauth("old"), kept: true });
	f.write(f.claudeJson, { oauthAccount: account("one"), kept: true });
	adopt("1", f);
	f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
	f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
	const signIn = (id: string, mode = "new") => login("1", { ...f, run: (_program, _args, { env }: { env: NodeJS.ProcessEnv }) => {
		const dir = env.CLAUDE_CONFIG_DIR!;
		assert.deepEqual(listFiles(dir), []);
		f.write(join(dir, ".credentials.json"), { claudeAiOauth: oauth(mode) });
		f.write(join(dir, ".claude.json"), { oauthAccount: { ...account(id), updated: true } });
		if (mode === "switch") {
			assert.throws(() => use("2", f), AccountError);
			// An external client can still change the live account while the browser is open.
			f.write(f.credentials, { claudeAiOauth: oauth("two") });
			f.write(f.claudeJson, { oauthAccount: account("two") });
			f.write(join(accountsRoot(f.env, f.home), "state.json"), { active: "2" });
		}
		return { status: mode === "cancel" ? 1 : 0 };
	} });
	f.write(f.credentials, { claudeAiOauth: oauth("renewed"), kept: true });
	assert.equal(signIn("one").status, 0);
	assert.deepEqual(f.read(f.claudeJson), { oauthAccount: { ...account("one"), updated: true }, kept: true });
	assert.deepEqual(f.read(f.credentials), { claudeAiOauth: oauth("new"), kept: true });
	assert.deepEqual(f.read(f.slot("1", ".credentials.json.prev")).claudeAiOauth, oauth("renewed"));
	use("1", f);
	assert.deepEqual(f.read(f.slot("1", ".credentials.json")).claudeAiOauth, oauth("new"));
	assert.deepEqual(f.read(f.credentials), { claudeAiOauth: oauth("new"), kept: true });
	const before = homeFiles(f.home);
	assert.notEqual(signIn("one", "cancel").status, 0);
	assert.deepEqual(homeFiles(f.home), before);
	assert.throws(() => signIn("two", "duplicate"), AccountError);
	assert.deepEqual(homeFiles(f.home), before);
	assert.equal(signIn("one", "switch").status, 0);
	assert.deepEqual(f.read(f.slot("1", ".credentials.json")).claudeAiOauth, oauth("switch"));
	assert.deepEqual(f.read(f.credentials).claudeAiOauth, oauth("two"));
	assert.deepEqual(f.read(f.claudeJson).oauthAccount, account("two"));
	assert.equal(status(f).stateActive, "2");
});

test("use refuses with no write when the live login belongs to no slot", () => {
	const f = fixtureHome();
	try {
		f.write(f.credentials, { claudeAiOauth: oauth("one") });
		f.write(f.claudeJson, { oauthAccount: account("one") });
		adopt("1", { env: f.env, home: f.home, now: NOW });
		f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
		f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
		// A third account is logged in live, outside the store.
		f.write(f.credentials, { claudeAiOauth: oauth("three") });
		f.write(f.claudeJson, { oauthAccount: account("three") });
		const before = [f.credentials, f.claudeJson, f.slot("1", ".credentials.json"), f.slot("2", ".credentials.json"), join(accountsRoot(f.env, f.home), "state.json")]
			.map(path => [path, readFileSync(path, "utf8")]);
		assert.throws(() => use("2", { env: f.env, home: f.home, now: NOW + 1000 }), AccountError);
		for (const [path, text] of before) assert.equal(readFileSync(path, "utf8"), text, path);
	} finally { f.done(); }
});

/** The text of each file, to show that a refused command wrote nothing. */
const snapshot = (paths: string[]) => paths.map(path => [path, readFileSync(path, "utf8")]);
/** The names of every entry under a folder, sorted. A link is not followed. */
const listFiles = (dir: string): string[] => readdirSync(dir, { recursive: true }).map(String).sort();
const homeFiles = (home: string) => snapshot(listFiles(home).map(name => join(home, name)).filter(path => lstatSync(path).isFile()));

test("use refuses with no write when the live files name different accounts", () => {
	const f = fixtureHome();
	try {
		f.write(f.credentials, { claudeAiOauth: oauth("one") });
		f.write(f.claudeJson, { oauthAccount: account("one") });
		adopt("1", { env: f.env, home: f.home, now: NOW });
		f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
		f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
		// The live credentials hold the login of slot 2, but .claude.json still names the account of slot 1.
		f.write(f.credentials, { claudeAiOauth: oauth("two") });
		const before = snapshot([f.credentials, f.claudeJson, f.slot("1", ".credentials.json"), f.slot("2", ".credentials.json"), join(accountsRoot(f.env, f.home), "state.json")]);
		assert.throws(() => use("1", { env: f.env, home: f.home, now: NOW + 1000 }), AccountError);
		for (const [path, text] of before) assert.equal(readFileSync(path, "utf8"), text, path);
	} finally { f.done(); }
});

test("use and adopt refuse with no write when CLAUDE_CONFIG_DIR is a slot folder", () => {
	const f = fixtureHome();
	try {
		f.write(f.credentials, { claudeAiOauth: oauth("one") });
		f.write(f.claudeJson, { oauthAccount: account("one") });
		adopt("1", { env: f.env, home: f.home, now: NOW });
		f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
		f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
		// A session of claude2 while slot 1 is active: its config folder is the slot 2 folder.
		const env = { ...f.env, CLAUDE_CONFIG_DIR: join(accountsRoot(f.env, f.home), "2") } as NodeJS.ProcessEnv;
		const before = snapshot([f.credentials, f.claudeJson, f.slot("1", ".credentials.json"), f.slot("1", ".claude.json"),
			f.slot("2", ".credentials.json"), f.slot("2", ".claude.json"), join(accountsRoot(f.env, f.home), "state.json")]);
		for (const slot of ["1", "2"]) {
			assert.throws(() => use(slot, { env, home: f.home, now: NOW + 1000 }), AccountError, `use ${slot}`);
			assert.throws(() => adopt(slot, { env, home: f.home, now: NOW + 1000 }), AccountError, `adopt ${slot}`);
		}
		for (const [path, text] of before) assert.equal(readFileSync(path, "utf8"), text, path);

		// ~/.claude is a link to the slot 2 folder, and CLAUDE_CONFIG_DIR is unset.
		rmSync(join(f.home, ".claude"), { recursive: true, force: true });
		symlinkSync(join(accountsRoot(f.env, f.home), "2"), join(f.home, ".claude"));
		const names = listFiles(f.home);
		const linked = snapshot([...before.map(([path]) => path).filter(path => path !== f.credentials)]);
		for (const slot of ["1", "2"]) {
			assert.throws(() => use(slot, { env: f.env, home: f.home, now: NOW + 1000 }), AccountError, `use ${slot}, ~/.claude linked`);
			assert.throws(() => adopt(slot, { env: f.env, home: f.home, now: NOW + 1000 }), AccountError, `adopt ${slot}, ~/.claude linked`);
		}
		for (const [path, text] of linked) assert.equal(readFileSync(path, "utf8"), text, path);
		assert.deepEqual(listFiles(f.home), names, "no new file, also no .prev file");
	} finally { f.done(); }
});

test("adopt refuses a missing live account ID or a slot that holds another account", () => {
	const f = fixtureHome();
	try {
		f.write(f.credentials, { claudeAiOauth: oauth("one") });
		const incomplete = homeFiles(f.home);
		assert.throws(() => adopt("1", f), AccountError);
		assert.deepEqual(homeFiles(f.home), incomplete);
		f.write(f.claudeJson, { oauthAccount: account("one") });
		adopt("1", { env: f.env, home: f.home, now: NOW });
		f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
		f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
		// A third account is logged in live. Slot 1 is active and holds the only copy of account one.
		f.write(f.credentials, { claudeAiOauth: oauth("three") });
		f.write(f.claudeJson, { oauthAccount: account("three") });
		const before = snapshot([f.slot("1", ".credentials.json"), f.slot("2", ".credentials.json"), join(accountsRoot(f.env, f.home), "state.json")]);
		for (const slot of ["1", "2"]) assert.throws(() => adopt(slot, { env: f.env, home: f.home, now: NOW + 1000 }), AccountError, slot);
		for (const [path, text] of before) assert.equal(readFileSync(path, "utf8"), text, path);
	} finally { f.done(); }
});

test("the usage reading of one account never shows on the row of the other after a switch", async () => {
	const f = fixtureHome();
	try {
		f.write(f.credentials, { claudeAiOauth: oauth("one") });
		f.write(f.claudeJson, { oauthAccount: account("one") });
		adopt("1", { env: f.env, home: f.home, now: NOW });
		f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
		f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
		// Each token has its own reading: account one 70% left, account two 20% left.
		const used: Record<string, number> = { [part("oneaccess")]: 30, [part("twoaccess")]: 80 };
		let fail = false;
		const fetcher = async (credential: AnthropicCredential) => {
			if (fail) return { success: false as const, error: "HTTP 429", auth: false };
			return { success: true as const, usage: { windows: [{ label: "7d", remainingPercent: 100 - used[credential.token] }] } };
		};
		let now = NOW;
		const meter = () => createAnthropicMeter({
			settings: () => parseAnthropicSettings({}), detect: () => ({ env: f.env, home: f.home }), emit: () => {}, fetcher, clock: () => now,
			sharedFor: slot => fileSharedStore(sharedReadingPath(f.env, f.home, slot)), claimRenew: () => true, renew: async () => {},
		});
		// One entry per row in slot order: the percent left of each window.
		const rows = (value: unknown) => anthropicStatus(value, now)?.accounts.map(a => a.windows.map(w => w.percent));

		const first = meter();
		assert.deepEqual(rows(await first.refresh(true)), [[70], [20]]);

		use("2", { env: f.env, home: f.home, now: now + 1000 });
		// Another client right after the switch: it takes each slot's shared reading.
		now += 60_000;
		assert.deepEqual(rows(await meter().refresh()), [[70], [20]]);
		// The first client after the switch, with failed requests: each row keeps its own last reading.
		now += 6 * 60_000; fail = true;
		assert.deepEqual(rows(await first.refresh(true)), [[70], [20]]);
	} finally { f.done(); }
});

test("status reports real slot entries that also exist in ~/.claude as unshared, ignoring links and slot-own files", () => {
	const f = fixtureHome();
	try {
		f.write(f.credentials, { claudeAiOauth: oauth("one") });
		f.write(f.claudeJson, { oauthAccount: account("one") });
		adopt("1", { env: f.env, home: f.home, now: NOW });
		f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
		f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
		f.write(f.slot("3", ".credentials.json"), { claudeAiOauth: oauth("three") });
		f.write(f.slot("3", ".claude.json"), { oauthAccount: account("three") });

		// Shared entries in ~/.claude: CLAUDE.md, settings.json, skills/.
		writeFileSync(join(f.home, ".claude", "CLAUDE.md"), "shared-secret-marker");
		writeFileSync(join(f.home, ".claude", "settings.json"), "{}");
		mkdirSync(join(f.home, ".claude", "skills"), { recursive: true });
		mkdirSync(join(f.home, ".claude", "backups"), { recursive: true });

		// Slot 1 (live): a real directory in its slot folder is not reported as unshared.
		mkdirSync(f.slot("1", "skills"), { recursive: true });

		// Slot 2: CLAUDE.md is a real file (unshared), settings.json is a symlink (shared), backups is slot-own.
		writeFileSync(f.slot("2", "CLAUDE.md"), "own-content-never-printed");
		symlinkSync(join(f.home, ".claude", "settings.json"), f.slot("2", "settings.json"));
		mkdirSync(f.slot("2", "backups"), { recursive: true });
		writeFileSync(f.slot("2", "slot-only.txt"), "not-in-main");

		// Slot 3: skills is a real directory (unshared).
		mkdirSync(f.slot("3", "skills"), { recursive: true });

		const report = status({ env: f.env, home: f.home, now: NOW });
		const bySlot = Object.fromEntries(report.slots.map(s => [s.slot, s.unshared]));
		assert.deepEqual(bySlot["1"], []);
		assert.deepEqual(bySlot["2"], ["CLAUDE.md"]);
		assert.deepEqual(bySlot["3"], ["skills"]);
		const serialized = JSON.stringify(report);
		assert.equal(serialized.includes("shared-secret-marker"), false);
		assert.equal(serialized.includes("own-content-never-printed"), false);
	} finally { f.done(); }
});

function commandHome() {
	const f = fixtureHome();
	const profile = join(f.home, "demo");
	const env = { ...f.env, PI_CODING_AGENT_DIR: profile, PATH: process.env.PATH };
	const runtime = fileURLToPath(new URL("bundle/cli.js", import.meta.resolve("@earendil-works/pi-coding-agent")));
	const script = join(import.meta.dirname, "../scripts/account.mjs");
	const select = (family: string, slot: string) => spawnSync(process.execPath, [script, runtime, "demo", "use", family, slot], { env });
	const table = join(f.home, ".config/herdr-skill/model-table.json");
	const rows = ["claude", "codex"].map(family => ({ alias: family, family, harness: family === "claude" ? family : "pi",
		thinking: ["high"], accounts: { "1": { model: "first" }, "2": { model: "second" } } }));
	f.write(table, { active: { claude: "1", codex: "1" }, rows });
	f.write(f.credentials, { claudeAiOauth: oauth("one") });
	f.write(f.claudeJson, { oauthAccount: account("one") });
	adopt("1", f);
	f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: oauth("two") });
	f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
	for (const family of ["claude", "codex"] as const) setMeter(family, "2", false, f.home);
	return { ...f, env, profile, select, table, rows };
}

test("account use changes just one family's default, meter and Role models selection at a time", t => {
	const f = commandHome();
	t.after(f.done);
	const settings = join(f.profile, "settings.json"), auth = join(f.profile, "auth.json");
	const original = { defaultProvider: "openai-codex", defaultModel: "sample", enabledModels: ["other"], kept: true };
	f.write(settings, original);
	const provider = "openai-codex-2";
	const credentials = { [provider]: { type: "oauth", access: part("access"), refresh: part("renew"), expires: NOW, accountId: part("two") } };
	f.write(auth, credentials);
	assert.equal(f.select("claude", "2").status, 0);
	assert.deepEqual(f.read(f.credentials).claudeAiOauth, oauth("two"));
	assert.deepEqual(f.read(f.table), { active: { claude: "2", codex: "1" }, rows: f.rows });
	assert.deepEqual(f.read(settings), original);
	assert.equal(meterState("claude", "2", f.home), "enabled");
	assert.equal(meterState("codex", "2", f.home), "disabled");
	const before = snapshot([f.credentials, f.claudeJson, f.slot("1", ".credentials.json"), auth]);
	assert.equal(f.select("codex", "2").status, 0);
	assert.deepEqual(f.read(settings), { ...original, defaultProvider: provider, enabledModels: ["other", provider + "/sample"] });
	assert.deepEqual(f.read(f.table), { active: { claude: "2", codex: "2" }, rows: f.rows });
	assert.equal(meterState("codex", "2", f.home), "enabled");
	assert.deepEqual(snapshot([f.credentials, f.claudeJson, f.slot("1", ".credentials.json"), auth]), before);
});

test("account use refuses an incomplete login, invalid table or running Claude slot before writing", async t => {
	const f = commandHome();
	t.after(f.done);
	const check = () => {
		const before = homeFiles(f.home);
		assert.equal(f.select("claude", "2").status, 2);
		assert.deepEqual(homeFiles(f.home), before);
	};
	const path = f.slot("2", ".credentials.json");
	rmSync(path);
	check();
	f.write(path, { claudeAiOauth: oauth("two") });
	f.write(f.slot("2", ".claude.json"), {});
	check();
	f.write(f.slot("2", ".claude.json"), { oauthAccount: account("two") });
	const valid = f.read(f.table);
	f.write(f.table, { rows: [], active: false });
	check();
	if (process.platform !== "linux") return;
	f.write(f.table, valid);
	const fake = join(f.home, "claude");
	symlinkSync("/bin/bash", fake); // not a coreutils program: uutils refuses to run under another name
	const child = spawn(fake, ["-c", "read line"], { env: { ...f.env, CLAUDE_CONFIG_DIR: f.slot("2", "") } });
	t.after(() => child.kill());
	await once(child, "spawn");
	check();
});

test("account links control only the requested meter; Claude use enables it only after success", t => {
	const f = fixtureHome();
	t.after(f.done);
	const env = { ...f.env, PATH: process.env.PATH, XDG_STATE_HOME: join(f.home, "elsewhere") };
	const installer = join(import.meta.dirname, "..", "claude-code", "install-launcher.mjs");
	const bin = join(f.home, ".local", "bin");
	const run = (name: string, ...args: string[]) => spawnSync(join(bin, name + "-account"), args, { env, encoding: "utf8", timeout: 5000 });
	for (let i = 0; i < 2; i++) assert.equal(spawnSync(process.execPath, [installer, "--account"], { env }).status, 0);
	const state = (provider: "codex" | "claude", slot: string) => meterState(provider, slot, f.home);
	f.write(f.credentials, { claudeAiOauth: oauth("one") });
	f.write(f.claudeJson, { oauthAccount: account("one") });
	const before = snapshot([f.credentials, f.claudeJson]);
	assert.equal(run("codex", "use", "2").status, 0);
	assert.equal(run("claude", "activate", "1").status, 0);
	assert.equal(run("claude", "deactivate", "2").status, 0);
	assert.equal(run("claude", "use", "2").status, 2, "slot 2 is empty");
	assert.equal(run("codex", "deactivate", "2", "3").status, 2);
	assert.equal(run("claude", "activate", "../2").status, 2);
	assert.deepEqual(snapshot([f.credentials, f.claudeJson]), before);
	assert.deepEqual(["1", "2", "3"].map(n => state("codex", n)), ["default", "enabled", "default"]);
	assert.deepEqual(["1", "2", "3"].map(n => state("claude", n)), ["enabled", "disabled", "default"]);
	assert.equal(statSync(join(f.home, ".local/state/tenant-pi/quota-meters/codex-2.json")).mode & 0o777, 0o600);
	assert.equal(run("claude", "adopt", "1").status, 0);
	const target = join(accountsRoot(env, f.home), "2");
	f.write(join(target, ".credentials.json"), { claudeAiOauth: oauth("two") });
	f.write(join(target, ".claude.json"), { oauthAccount: account("two") });
	for (let i = 0; i < 2; i++) {
		assert.equal(run("claude", "deactivate", "2").status, 0);
		assert.equal(run("claude", "use", "2").status, 0);
		assert.equal(state("claude", "2"), "enabled", "switch and already selected");
		assert.deepEqual(f.read(f.claudeJson).oauthAccount, account("two"));
	}
	assert.doesNotMatch(run("claude", "status").stdout, /fixture-two/);
	assert.match(run("claude", "status", "--email").stdout, /fixture-two/);
	const pref = join(f.home, ".local/state/tenant-pi/quota-meters/claude-1.json");
	f.write(pref, { enabled: "invalid" });
	const partial = run("claude", "use", "1");
	assert.equal(partial.status, 3);
	assert.match(partial.stderr, /\S/);
	assert.deepEqual(f.read(f.claudeJson).oauthAccount, account("one"));
	assert.deepEqual(f.read(pref), { enabled: "invalid" });
});

test("unsafe parents, links and malformed preferences stay untouched and fail closed", t => {
	const f = fixtureHome();
	t.after(f.done);
	const parent = join(f.home, ".local"), base = join(parent, "state/tenant-pi/quota-meters");
	symlinkSync(join(f.home, ".claude"), parent);
	assert.throws(() => setMeter("codex", "1", true, f.home));
	assert.equal(meterState("codex", "1", f.home), "invalid");
	assert.deepEqual(listFiles(join(f.home, ".claude")), []);
	rmSync(parent);
	mkdirSync(base, { recursive: true });
	const pref = (n: number) => join(base, `codex-${n}.json`);
	writeFileSync(pref(1), '{"enabled":true,"enabled":false}', { mode: 0o600 });
	symlinkSync(pref(1), pref(2));
	writeFileSync(pref(3), '{"enabled":true}');
	chmodSync(pref(3), 0o644); // Set the unsafe mode even under umask 077.
	const before = snapshot([pref(1), pref(3)]);
	for (const slot of ["1", "2", "3"]) {
		assert.equal(meterState("codex", slot, f.home), "invalid");
		assert.throws(() => setMeter("codex", slot, false, f.home));
	}
	assert.deepEqual(snapshot([pref(1), pref(3)]), before);
	assert.equal(readlinkSync(pref(2)), pref(1));
});

test("a disabled Claude slot gets no poll, renewal or cached row, even with every slot hidden", async t => {
	const f = fixtureHome();
	t.after(f.done);
	f.write(f.credentials, { claudeAiOauth: oauth("one") });
	f.write(f.claudeJson, { oauthAccount: account("one") });
	adopt("1", { env: f.env, home: f.home, now: NOW });
	f.write(f.slot("2", ".credentials.json"), { claudeAiOauth: { ...oauth("two"), expiresAt: NOW - 1 } });
	let polls = 0, renewals = 0;
	const meter = createAnthropicMeter({
		settings: () => parseAnthropicSettings({}), detect: () => ({ env: f.env, home: f.home }), emit: () => {}, clock: () => NOW,
		fetcher: async () => { polls++; return { success: true, usage: { windows: [{ label: "7d", remainingPercent: 50 }] } }; },
		claimRenew: () => true, renew: async () => { renewals++; },
	});
	setMeter("claude", "2", false, f.home);
	assert.deepEqual(anthropicStatus(await meter.refresh(), NOW)?.accounts.map(a => a.label), ["Claude1*"]);
	for (const slot of ["1", "3"]) setMeter("claude", slot, false, f.home);
	assert.deepEqual((await meter.refresh(true)).accounts, []);
	assert.equal(anthropicStatus(meter.snapshot(), NOW), undefined);
	assert.deepEqual([polls, renewals], [1, 0]);
	setMeter("claude", "2", true, f.home);
	await meter.refresh();
	assert.equal(renewals, 1);
	meter.stop();
});
