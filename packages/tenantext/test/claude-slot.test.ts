import assert from "node:assert/strict";
import { fileEnv } from "./claude-file-fixture.ts";
import test from "node:test";
import { execFile, spawnSync } from "node:child_process";
import { promisify } from "node:util";
import { closeSync, constants, existsSync, lstatSync, mkdirSync, mkdtempSync, openSync, readdirSync, readFileSync, readlinkSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const script = fileURLToPath(new URL("../claude-code/bin/claude-slot.sh", import.meta.url));

// Fixture values, built in parts. They are not credentials.
const part = (name: string) => [name, "fixture", "value".repeat(4)].join("-");
const oauth = (name: string) => ({ accessToken: part(`${name}access`), refreshToken: part(`${name}refresh`), subscriptionType: "max" });
const account = (name: string) => ({ accountUuid: `uuid-${name}`, emailAddress: `fixture-${name}` });

/**
 * A temp home with a store (slot 1 and 2 logged in, the live login is the login of the active slot) and a fake `claude`
 * first on PATH that records its environment.
 */
function fixtureHome(active: string, slots: string[] = ["1", "2"]) {
	const home = mkdtempSync(join(tmpdir(), "claude-slot-"));
	const write = (path: string, text: string, mode = 0o600) => { mkdirSync(join(path, ".."), { recursive: true }); writeFileSync(path, text, { mode }); };
	const json = (path: string, value: unknown) => write(path, JSON.stringify(value));
	const store = join(home, ".local", "state", "claude-accounts");
	json(join(store, "state.json"), { active, switchedAt: 1 });
	for (const slot of slots) {
		json(join(store, slot, ".credentials.json"), { claudeAiOauth: oauth(`slot${slot}`) });
		json(join(store, slot, ".claude.json"), { oauthAccount: account(`slot${slot}`) });
	}
	json(join(home, ".claude", ".credentials.json"), { claudeAiOauth: oauth(`slot${active}`) });
	json(join(home, ".claude", ".credentials.json.prev"), { claudeAiOauth: oauth("old") });
	json(join(home, ".claude", "settings.json"), { theme: "dark" });
	json(join(home, ".claude.json"), { oauthAccount: account(`slot${active}`), mcpServers: { fixture: { command: "true" } } });
	const seen = join(home, "seen");
	write(join(home, "fakebin", "claude"), `#!/bin/sh\nprintf '%s\\n%s\\n' "\${CLAUDE_CONFIG_DIR-unset}" "\${CLAUDE_ACCOUNT_SLOT-}" > '${seen}'\n`, 0o755);
	const makeEnv = (extra: Record<string, string> = {}) => {
		const env: NodeJS.ProcessEnv = { ...process.env, ...fileEnv, HOME: home, PATH: `${join(home, "fakebin")}:${process.env.PATH}`, ...extra };
		delete env.XDG_STATE_HOME;
		if (!("CLAUDE_CONFIG_DIR" in extra)) delete env.CLAUDE_CONFIG_DIR;
		return env;
	};
	const start = (args: string[], extra: Record<string, string> = {}) =>
		spawnSync("bash", [script, ...args], { env: makeEnv(extra), encoding: "utf8" });
	const startAs = (launcher: string, args: string[] = [], extra: Record<string, string> = {}) => {
		const link = join(home, "fakebin", launcher);
		if (!existsSync(link)) symlinkSync(script, link);
		return spawnSync(link, args, { env: makeEnv(extra), encoding: "utf8" });
	};
	const run = (args: string[], extra: Record<string, string> = {}) => {
		const result = start(args, extra);
		assert.equal(result.status, 0, result.stderr);
		const [configDir, slot] = readFileSync(seen, "utf8").split("\n");
		return { configDir, slot };
	};
	const runAs = (launcher: string, args: string[] = [], extra: Record<string, string> = {}) => {
		const result = startAs(launcher, args, extra);
		assert.equal(result.status, 0, result.stderr);
		const [configDir, slot] = readFileSync(seen, "utf8").split("\n");
		return { configDir, slot };
	};
	return { home, store, seen, write, json, start, startAs, run, runAs, makeEnv, done: () => rmSync(home, { recursive: true, force: true }) };
}

test("the other slot keeps its own login and account, keeps a real file, and starts claude in the slot folder", () => {
	const f = fixtureHome("1");
	try {
		const dir = join(f.store, "2");
		const credentials = join(dir, ".credentials.json");
		const before = readFileSync(credentials, "utf8");
		// A real file of the slot with the name of an entry of ~/.claude.
		f.write(join(f.home, ".claude", "CLAUDE.md"), "shared");
		f.write(join(dir, "CLAUDE.md"), "own");

		const seen = f.run(["2", "auth", "status"]);
		assert.equal(seen.configDir, dir);
		assert.equal(seen.slot, "2");
		assert.equal(readFileSync(credentials, "utf8"), before, "the slot login is unchanged");
		assert.equal(lstatSync(credentials).isSymbolicLink(), false, "the slot login is no link to ~/.claude");
		assert.equal(existsSync(join(dir, ".credentials.json.prev")), false, "no saved login of ~/.claude is linked in");
		const claudeJson = JSON.parse(readFileSync(join(dir, ".claude.json"), "utf8"));
		assert.deepEqual(claudeJson.oauthAccount, account("slot2"));
		assert.deepEqual(claudeJson.mcpServers, { fixture: { command: "true" } });
		assert.equal(lstatSync(join(dir, "CLAUDE.md")).isSymbolicLink(), false);
		assert.equal(readFileSync(join(dir, "CLAUDE.md"), "utf8"), "own");
	} finally { f.done(); }
});

test("the active slot starts claude with no CLAUDE_CONFIG_DIR, also when the caller set one", () => {
	const f = fixtureHome("2");
	try {
		const seen = f.run(["2"], { CLAUDE_CONFIG_DIR: join(f.store, "1") });
		assert.equal(seen.configDir, "unset");
		assert.equal(seen.slot, "2");
	} finally { f.done(); }
});

/** Each file, link and folder under the home, with its content or its link target. The fake `claude` is left out. */
function tree(home: string) {
	const out: Record<string, string> = {};
	const walk = (dir: string) => {
		for (const entry of readdirSync(dir, { withFileTypes: true })) {
			const path = join(dir, entry.name);
			if (path === join(home, "fakebin")) continue;
			if (entry.isSymbolicLink()) out[path] = `link:${readlinkSync(path)}`;
			else if (entry.isDirectory()) { out[path] = "folder"; walk(path); }
			else {
				const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
				try { out[path] = `file:${readFileSync(fd, "utf8")}`; } finally { closeSync(fd); }
			}
		}
	};
	walk(home);
	return out;
}

test("the launcher refuses a state or a login that does not agree, before any change", () => {
	type Fixture = ReturnType<typeof fixtureHome>;
	const cases: [string, (f: Fixture) => void][] = [
		["state.json is missing", f => rmSync(join(f.store, "state.json"))],
		["state.json is invalid", f => f.write(join(f.store, "state.json"), "{ not json")],
		["the live oauthAccount is another account", f => f.json(join(f.home, ".claude.json"), { oauthAccount: account("other") })],
		["the live refresh token is the saved token of the other slot", f => f.json(join(f.home, ".claude", ".credentials.json"), { claudeAiOauth: oauth("slot2") })],
		["the slot .credentials.json has no claudeAiOauth", f => f.json(join(f.store, "2", ".credentials.json"), { mcpOAuth: {} })],
		["the slot .credentials.json is a link to the live file", f => {
			rmSync(join(f.store, "2", ".credentials.json"));
			symlinkSync(join(f.home, ".claude", ".credentials.json"), join(f.store, "2", ".credentials.json"));
		}],
	];
	for (const [name, change] of cases) {
		const f = fixtureHome("1");
		try {
			change(f);
			const before = tree(f.home);
			const result = f.start(["2", "auth", "status"]);
			assert.notEqual(result.status, 0, name);
			assert.equal(existsSync(f.seen), false, `${name}: claude did not start`);
			assert.deepEqual(tree(f.home), before, `${name}: no file changed`);
		} finally { f.done(); }
	}
});

test("claude3 refuses when slot 3 has no login, and it changes no file", () => {
	const f = fixtureHome("1");
	try {
		const before = tree(f.home);
		const result = f.startAs("claude3", ["auth", "status"]);
		assert.notEqual(result.status, 0);
		assert.equal(existsSync(f.seen), false, "claude did not start");
		assert.deepEqual(tree(f.home), before, "no file changed");
	} finally { f.done(); }
});

test("with slot 3 active, parallel launches of slots 1 and 2 each run in their own slot folder", async () => {
	const f = fixtureHome("3", ["1", "2", "3"]);
	try {
		const dir1 = join(f.store, "1"), dir2 = join(f.store, "2");
		const creds1Before = readFileSync(join(dir1, ".credentials.json"), "utf8");
		const creds2Before = readFileSync(join(dir2, ".credentials.json"), "utf8");

		f.write(join(f.home, "fakebin", "claude"), '#!/bin/sh\nprintf "%s:%s" "$CLAUDE_ACCOUNT_SLOT" "$CLAUDE_CONFIG_DIR"\n', 0o755);
		const start = async (slot: string) => {
			const link = join(f.home, "fakebin", "claude" + slot);
			symlinkSync(script, link);
			return (await promisify(execFile)(link, ["auth", "status"], { env: f.makeEnv() })).stdout;
		};
		assert.deepEqual(await Promise.all([start("1"), start("2")]), [`1:${dir1}`, `2:${dir2}`]);

		assert.equal(readFileSync(join(dir1, ".credentials.json"), "utf8"), creds1Before);
		assert.equal(readFileSync(join(dir2, ".credentials.json"), "utf8"), creds2Before);
		assert.deepEqual(JSON.parse(readFileSync(join(dir1, ".claude.json"), "utf8")).oauthAccount, account("slot1"));
		assert.deepEqual(JSON.parse(readFileSync(join(dir2, ".claude.json"), "utf8")).oauthAccount, account("slot2"));
	} finally { f.done(); }
});

test("an upgrade to ~/.claude and ~/.claude.json reaches claude2 and claude3 at their next start, keeping each slot's oauthAccount", () => {
	const f = fixtureHome("1", ["1", "2", "3"]);
	try {
		// Start both non-active slots once before the upgrade so both slot folders are already mirrored.
		f.runAs("claude2", ["auth", "status"]);
		f.runAs("claude3", ["auth", "status"]);

		// Simulate a kit upgrade writing a new entry in ~/.claude and a new top-level key in ~/.claude.json.
		const upgradeEntry = "kit-upgrade.json";
		const upgradeContent = JSON.stringify({ upgraded: true, version: 2 });
		f.write(join(f.home, ".claude", upgradeEntry), upgradeContent);
		f.json(join(f.home, ".claude.json"), {
			oauthAccount: account("slot1"),
			mcpServers: { fixture: { command: "true" } },
			kitUpgradeMarker: { applied: true },
		});

		for (const slot of ["2", "3"]) {
			const seen = f.runAs(`claude${slot}`, ["auth", "status"]);
			const dir = join(f.store, slot);
			assert.equal(seen.configDir, dir);
			assert.equal(seen.slot, slot);
			const linked = join(dir, upgradeEntry);
			const target = readlinkSync(linked);
			assert.equal(target, join(f.home, ".claude", upgradeEntry), `slot ${slot} links the new ~/.claude entry`);
			assert.equal(readFileSync(target, "utf8"), upgradeContent);
			const slotJson = JSON.parse(readFileSync(join(dir, ".claude.json"), "utf8"));
			assert.deepEqual(slotJson.kitUpgradeMarker, { applied: true }, `slot ${slot} gets the new ~/.claude.json key`);
			assert.deepEqual(slotJson.oauthAccount, account(`slot${slot}`), `slot ${slot} keeps its own oauthAccount`);
		}
	} finally { f.done(); }
});

test("a folder trust given in a pane of the other slot stays at its next start, and ~/.claude.json wins for all else", () => {
	const f = fixtureHome("1");
	try {
		const slotFile = join(f.store, "2", ".claude.json"), mainFile = join(f.home, ".claude.json");
		const trust = { hasTrustDialogAccepted: true };
		f.json(slotFile, { oauthAccount: account("slot2"), projects: {
			"/both": { ...trust, lastCost: 1 }, "/slot": { ...trust, lastCost: 1 }, "/odd": trust, "/no": { hasTrustDialogAccepted: false }, "/text": "x",
		} });
		const main = { oauthAccount: account("slot1"), projects: { "/both": { hasTrustDialogAccepted: false, lastCost: 2 }, "/main": trust, "/odd": null } };
		f.json(mainFile, main);
		f.run(["2"]);
		const slotJson = JSON.parse(readFileSync(slotFile, "utf8"));
		assert.deepEqual(slotJson.projects, { "/both": { ...trust, lastCost: 2 }, "/slot": trust, "/main": trust, "/odd": trust });
		assert.deepEqual(slotJson.oauthAccount, account("slot2"));
		assert.deepEqual(JSON.parse(readFileSync(mainFile, "utf8")), main, "~/.claude.json is unchanged");
	} finally { f.done(); }
});

test("with three slots and active 1, a live refresh token of slot 3 stops claude2 and claude3 before any change", () => {
	const f = fixtureHome("1", ["1", "2", "3"]);
	try {
		f.json(join(f.home, ".claude", ".credentials.json"), { claudeAiOauth: oauth("slot3") });
		const before = tree(f.home);
		for (const launcher of ["claude2", "claude3"]) {
			const result = f.startAs(launcher, ["auth", "status"]);
			assert.notEqual(result.status, 0, launcher);
			assert.equal(existsSync(f.seen), false, `${launcher}: claude did not start`);
			assert.deepEqual(tree(f.home), before, `${launcher}: no file changed`);
		}
	} finally { f.done(); }
});

test("with three slots and active 1, a live refresh token of slot 3 and unparseable slot 3 credentials stop claude1 and claude2 before any change", () => {
	const f = fixtureHome("1", ["1", "2", "3"]);
	try {
		f.json(join(f.home, ".claude", ".credentials.json"), { claudeAiOauth: oauth("slot3") });
		f.write(join(f.store, "3", ".credentials.json"), "{not json");
		const before = tree(f.home);
		for (const launcher of ["claude1", "claude2"]) {
			const result = f.startAs(launcher, ["auth", "status"]);
			assert.notEqual(result.status, 0, launcher);
			assert.equal(existsSync(f.seen), false, `${launcher}: claude did not start`);
			assert.deepEqual(tree(f.home), before, `${launcher}: no file changed`);
		}
	} finally { f.done(); }
});
