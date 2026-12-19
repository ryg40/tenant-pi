import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash, hash, randomUUID } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { type TestContext } from "node:test";

const pkg = join(import.meta.dirname, "..");
const bin = join(pkg, "claude-code/bin");
const live = "Claude Code-credentials";
const service = (dir: string) => `${live}-${createHash("sha256").update(dir.normalize()).digest("hex").slice(0, 8)}`;

// Redirect the absolute system tool in a child only. No test process gets access to a real Keychain.
const preload = `import cp from 'node:child_process';
import os from 'node:os';
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
const run = cp.spawnSync;
Object.defineProperty(process, 'platform', { value: 'darwin' });
const home = process.env.HOME;
os.userInfo = () => ({homedir: fs.existsSync(home + '/redirect') ? home + '/elsewhere' : home, username: 'fixture'});
const rename = fs.renameSync;
fs.renameSync = (src,dst) => {
  if (fs.existsSync(home + '/stop') && dst === home + '/' + fs.readFileSync(home + '/stop','utf8')) throw Error('stop');
  return rename(src,dst);
};
cp.spawnSync = (file, args, options) => file !== '/usr/bin/security' ? run(file, args, options) :
  run(process.execPath, [process.env.HOME + '/security.mjs', ...args], options);
syncBuiltinESMExports();`;

const security = String.raw`import * as fs from 'node:fs';
const path = name => import.meta.dirname + '/' + name;
const args = process.argv.slice(2);
const marker = fs.readFileSync(path('marker'), 'utf8');
const visible = JSON.stringify([args, process.env]);
if (visible.includes(marker) || visible.includes(Buffer.from(marker).toString('hex'))) fs.writeFileSync(path('leak'), 'yes');
const [verb, id, code] = fs.readFileSync(path('fault'), 'utf8').split('|');
function fail(action, service) {
  if (verb !== action || (id !== service && id !== '*')) return;
  process.stderr.write(marker);
  process.stdout.write(marker);
  process.exit(Number(code));
}
if (args[0] === '-i') {
  const input = fs.readFileSync(0, 'utf8');
  if (input.length > 4095) fs.writeFileSync(path('unsafe'), 'yes');
  // security -i processes at most 4095 bytes at a time. The last command sets the exit status.
  for (const line of input.match(/.{1,4095}|\n/g) ?? []) {
    if (line === '\n') continue;
    const m = /^add-generic-password -U -a "fixture" -s "([^"]+)" -w "(.*)"$/.exec(line);
    if (!m) { fs.writeFileSync(path('unsafe'), 'yes'); process.exitCode = 1; continue; }
    fail('write', m[1]);
    const value = m[2].replace(/\\(.)/g,'$1');
    fs.writeFileSync(path(m[1]), value, {mode: 0o600});
    fail('written', m[1]);
    const live = path('Claude Code-credentials');
    if (path(m[1]) !== live && fs.existsSync(path('hook'))) {
      const update = JSON.parse(fs.readFileSync(path('hook')));
      fs.writeFileSync(live, JSON.stringify(update).replace(/[^ -~]/g, c => '\\u'+c.charCodeAt(0).toString(16).padStart(4,'0')));
      fs.unlinkSync(path('hook'));
    }
    process.exitCode = 0;
  }
} else {
  const name = args[args.indexOf('-s') + 1];
  if (args[args.indexOf('-a') + 1] !== 'fixture') process.exit(1);
  fs.appendFileSync(path('calls'), name + '\n');
  fail(args[0], name);
  if (!fs.existsSync(path(name))) process.exit(44);
  if (args[0] === 'delete-generic-password') fs.unlinkSync(path(name));
  else if (args[0] === 'find-generic-password' && args.includes('-w')) {
    const data = fs.readFileSync(path(name));
    process.stdout.write((data.some(b => b < 32 || b > 126) ? data.toString('hex') : data.toString()) + '\n');
  }
  else process.exit(1);
}`;

function fixture(t: TestContext) {
	const home = mkdtempSync(join(tmpdir(), "keychain-"));
	t.after(() => rmSync(home, { recursive: true, force: true }));
	const marker = randomUUID();
	const item = (name: string) => ({ claudeAiOauth: { accessToken: marker + name, refreshToken: name + marker, expiresAt: Date.now() + 600_000 } });
	const write = (name: string, value: unknown) => writeFileSync(join(home, name), typeof value === "string" ? value : JSON.stringify(value), { mode: 0o600 });
	const read = (name: string) => JSON.parse(readFileSync(join(home, name), "utf8"));
	const root = ".local/state/claude-accounts";
	const slot = (n: string) => service(join(home, root, n));
	const account = (name: string) => ({ oauthAccount: { accountUuid: name } });
	const fault = (action = "", id = "", code = 0) => write("fault", [action, id, code].join("|"));
	write("marker", marker);
	write("preload.mjs", preload);
	write("security.mjs", security);
	fault();
	mkdirSync(join(home, ".claude"));
	write(live, { ...item("first"), mcpOAuth: { keep: true } });
	write(".claude.json", account("one"));
	const run = (...args: string[]) => {
		const env = { HOME: home, USER: "fixture", PATH: process.env.PATH, PI_FOOTER_TENANTEXT: pkg, NODE_DEBUG: existsSync(join(home, "debug")) ? "child_process" : "" };
		const r = spawnSync(process.execPath, ["--import", join(home, "preload.mjs"), ...args], { cwd: import.meta.dirname, env, encoding: "utf8", timeout: 10_000 });
		assert.ok(!r.error && r.status !== null);
		assert.ok(![marker, Buffer.from(marker).toString("hex")].some(value => (r.stdout + r.stderr).includes(value)));
		assert.ok(!["unsafe", "leak"].some(file => existsSync(join(home, file))));
		return r.status;
	};
	const command = (...args: string[]) => run(join(bin, "claude-account.mjs"), ...args);
	const start = (slot: string) => run(join(bin, "claude-slot.mjs"), `claude${slot}`, slot);
	const matches = (id: string, name: string) => read(id).claudeAiOauth.refreshToken === name + marker;
	const second = () => {
		assert.equal(command("adopt", "1"), 0);
		mkdirSync(join(home, root, "2"));
		write(slot("2"), item("second"));
		write(`${root}/2/.claude.json`, account("two"));
	};
	const signIn = (n: string, id: string) => {
		write("new", item("replacement"));
		return run("--input-type=module", "-e", `
			import { login } from '../shared/claude-accounts.mjs';
			import { createHash } from 'node:crypto';
			import { copyFileSync, writeFileSync } from 'node:fs';
			try {
				login(process.argv[1], { run: (_, args, {env}) => {
					const dir = env.CLAUDE_CONFIG_DIR;
					copyFileSync(env.HOME + '/new', env.HOME + '/Claude Code-credentials-' + createHash('sha256').update(dir.normalize()).digest('hex').slice(0,8));
					writeFileSync(dir + '/.claude.json', JSON.stringify({oauthAccount:{accountUuid:process.argv[2]}}));
					return {status:0};
				} });
			} catch (error) { process.exitCode = error.partial ? 3 : 2; }
		`, n, id);
	};
	return { home, root, slot, command, start, second, item, write, matches, read, run, fault, signIn };
}

test("Keychain switches save the renewal first, keep one backup and never send a secret on argv or in the environment", t => {
	const f = fixture(t);
	f.write(".claude/.credentials.json", f.item("stale"));
	f.second();
	f.write(live, { ...f.item("renewed"), mcpOAuth: { keep: true } });
	f.fault("write", f.slot("1"), 36);
	assert.notEqual(f.command("use", "2"), 0);
	assert.ok(f.matches(live, "renewed") && f.matches(f.slot("1"), "first"));
	f.fault("write", live, 51);
	assert.notEqual(f.command("use", "2"), 0);
	assert.ok(f.matches(live, "renewed") && f.matches(f.slot("1"), "renewed"));
	assert.ok(!existsSync(join(f.home, f.root, "pending.json")));
	assert.equal(f.read(`${f.root}/state.json`).active, "1");
	f.fault();
	assert.equal(f.command("use", "2"), 0);
	assert.ok(f.matches(live, "second") && f.matches(f.slot("1") + ".prev", "first"));
	assert.ok(f.read(live).mcpOAuth.keep && f.matches(".claude/.credentials.json", "stale"));
	assert.equal(f.command("use", "1"), 0);
	assert.ok(f.matches(live, "renewed"));
	assert.equal(f.start("2"), 0);
	assert.equal(f.run("--input-type=module", "-e", `
		import { createAnthropicMeter } from '../extensions/anthropic-usage/accounts.ts';
		const seen = new Set();
		const meter = createAnthropicMeter({ settings: () => ({mode:'auto', sources:['claude-code'], pollSeconds:300}),
			detect: () => ({}), emit: () => {}, fetcher: async c => { seen.add(c.token.slice(36)); return {success:true,usage:{windows:[]}}; } });
		await meter.refresh(true);
		if (!seen.has('renewed') || !seen.has('second') || seen.size !== 2) process.exit(1);
	`), 0);
});

test("a failed or malformed Keychain read cannot select a stale file, update a slot or start a launcher", t => {
	const f = fixture(t);
	f.second();
	f.write(".claude/.credentials.json", f.item("stale"));
	f.write(live, f.item("renewed"));
	for (const code of [36, 51, 1, 0]) {
		f.fault("find-generic-password", live, code);
		assert.notEqual(f.command("status"), 0);
		assert.notEqual(f.command("use", "2"), 0);
		assert.notEqual(f.start("2"), 0);
	}
	f.fault("find-generic-password", f.slot("1"), 36);
	assert.notEqual(f.command("adopt", "1"), 0);
	assert.ok(f.matches(live, "renewed") && f.matches(f.slot("1"), "first"));
	assert.ok(!existsSync(join(f.home, f.slot("1") + ".prev")));
	assert.equal(f.read(`${f.root}/state.json`).active, "1");
});

test("child process tracing cannot log a Keychain write", t => {
	const f = fixture(t);
	f.write("debug", "on");
	assert.notEqual(f.command("adopt", "1"), 0);
	assert.ok(!existsSync(join(f.home, f.slot("1"))));
});

test("an oversized Keychain update cannot truncate the only live login", t => {
	const f = fixture(t);
	f.second();
	f.write(live, { ...f.item("renewed"), mcpOAuth: { large: "x".repeat(4100) } });
	assert.equal(f.command("use", "2"), 2);
	assert.equal(f.signIn("1", "new"), 2);
	assert.ok(f.matches(live, "renewed") && f.matches(f.slot("2"), "second"));
	assert.ok(f.matches(f.slot("1"), "first") && !existsSync(join(f.home, f.slot("1") + ".prev")));
});

test("a staged Keychain login cannot overwrite a duplicate or leave its temporary credential behind", t => {
	const f = fixture(t);
	f.second();
	assert.notEqual(f.signIn("2", "one"), 0);
	assert.ok(f.matches(f.slot("2"), "second"));
	assert.equal(f.signIn("2", "two"), 0);
	assert.ok(f.matches(f.slot("2"), "replacement") && f.matches(live, "first"));
	assert.equal(readdirSync(f.home).filter(n => n.startsWith(live)).length, 4);
});

test("a live renewal during the outgoing save stops use and a live sign-in", t => {
	for (const login of [false, true]) {
		const f = fixture(t);
		f.second();
		f.write("hook", f.item("rotated"));
		assert.equal(login ? f.signIn("1", "new") : f.command("use", "2"), 3);
		assert.ok(f.matches(live, "rotated") && f.matches(f.slot("1"), "first"));
		assert.equal(f.read(".claude.json").oauthAccount.accountUuid, "one");
	}
});

test("a new Keychain item during a file switch wins over the file snapshot", t => {
	const f = fixture(t);
	f.second();
	f.write(".claude/.credentials.json", f.read(live));
	rmSync(join(f.home, live));
	f.write("hook", f.item("rotated"));
	assert.equal(f.command("use", "2"), 3);
	assert.ok(f.matches(live, "rotated") && f.matches(".claude/.credentials.json", "first"));
});

test("a renewal during adoption stops before the ID change and the retry saves the latest login", t => {
	const f = fixture(t);
	f.write("hook", f.item("rotated"));
	assert.equal(f.command("adopt", "1"), 3);
	assert.ok(!existsSync(join(f.home, f.root, "1", ".claude.json")));
	assert.equal(f.command("adopt", "1"), 0);
	assert.ok(f.matches(f.slot("1"), "rotated"));
});

test("sign-in permits status and another launcher but blocks changes until the writer exits", t => {
	const f = fixture(t);
	f.second();
	assert.equal(f.run("--input-type=module", "-e", `
		import { login } from '../shared/claude-accounts.mjs';
		import { spawnSync } from 'node:child_process';
		login('1', { run: () => {
			const call = (...args) => spawnSync(process.execPath, ['--import', process.env.HOME + '/preload.mjs', ...args]).status;
			if (call(process.argv[1], 'status') !== 0 || call(process.argv[2], 'claude2', '2') !== 0) process.exit(1);
			process.exit(call(process.argv[1], 'use', '2') === 2 ? 0 : 1);
		} });
	`, join(bin, "claude-account.mjs"), join(bin, "claude-slot.mjs")), 0);
	assert.ok(f.matches(live, "first"));
	assert.equal(f.command("use", "2"), 0);
});

test("the fresh live item keeps MCP changes, quotes, backslashes and Unicode within the stdin limit", t => {
	const f = fixture(t);
	f.second();
	const text = Array.from({ length: 95 }, (_, i) => String.fromCharCode(32 + i)).join("") + "ü\n" + "x".repeat(2500);
	f.write("hook", { ...f.read(live), mcpOAuth: { text } });
	assert.equal(f.command("use", "2"), 0);
	assert.ok(f.read(live).mcpOAuth.text === text);
});

test("a successful exit without a verified backup or saved login never permits a live write", t => {
	const f = fixture(t);
	f.second();
	f.write(live, f.item("renewed"));
	for (const key of [f.slot("1") + ".prev", f.slot("1")]) {
		f.fault("write", key, 0);
		assert.equal(f.command("use", "2"), 3);
		assert.ok(f.matches(live, "renewed") && f.matches(f.slot("1"), "first"));
	}
});

test("an interrupted use or live sign-in refuses a changed login under the old ID but accepts the exact write", t => {
	for (const login of [false, true]) {
		const f = fixture(t);
		f.second();
		const action = () => login ? f.signIn("1", "new") : f.command("use", "2");
		f.write("stop", ".claude.json");
		assert.equal(action(), 3);
		const expected = login ? "replacement" : "second";
		assert.ok(f.matches(live, expected));
		const written = f.read(live);
		const note = `${f.root}/pending.json`;
		assert.equal(f.read(note).written, true);
		f.write(live, f.item("changed"));
		f.write("stop", "");
		const files = [live, f.slot("1"), f.slot("2"), ".claude.json", `${f.root}/1/.claude.json`, `${f.root}/2/.claude.json`, note, `${f.root}/state.json`];
		const snapshot = () => files.map(file => readFileSync(join(f.home, file), "utf8"));
		const before = snapshot();
		assert.equal(f.command("adopt", "1"), 2);
		assert.equal(f.command("use", "1"), 2);
		assert.equal(f.signIn("2", "new"), 2);
		assert.notEqual(f.start("1"), 0);
		assert.equal(action(), 2);
		assert.ok(snapshot().every((value, i) => value === before[i]));
		f.write(live, written);
		assert.equal(action(), 0);
		assert.ok(!existsSync(join(f.home, note)));
		assert.ok(f.matches(live, expected) && f.matches(f.slot("1"), login ? expected : "first"));
		assert.equal(f.read(".claude.json").oauthAccount.accountUuid, login ? "new" : "two");
		assert.equal(f.start("1"), 0);
	}
});

test("a recovery note holds the SHA-256 hex of each login JSON, the form of earlier releases, and the retry finishes", t => {
	const f = fixture(t);
	f.second();
	const fingerprint = (name: string) => hash("sha256", JSON.stringify(f.read(name).claudeAiOauth));
	const expected = [fingerprint(live), fingerprint(f.slot("2"))];
	f.write("stop", ".claude.json");
	assert.equal(f.command("use", "2"), 3);
	const note = `${f.root}/pending.json`;
	assert.deepEqual([f.read(note).before, f.read(note).after], expected);
	f.write("stop", "");
	assert.equal(f.command("use", "2"), 0);
	assert.ok(!existsSync(join(f.home, note)));
	assert.ok(f.matches(live, "second"));
});

test("a third live account stops recovery before it can receive the target ID", t => {
	const f = fixture(t);
	f.second();
	f.write("stop", ".claude.json");
	assert.equal(f.command("use", "2"), 3);
	f.write("stop", "");
	f.write(live, f.item("third"));
	f.write(".claude.json", { oauthAccount: { accountUuid: "three" } });
	assert.equal(f.command("use", "2"), 2);
	assert.equal(f.command("use", "1"), 2);
	assert.equal(f.read(".claude.json").oauthAccount.accountUuid, "three");
	assert.ok(f.matches(live, "third") && f.matches(f.slot("1"), "first") && f.matches(f.slot("2"), "second"));
});

test("an uncertain write permits status but requires an owner check before manual adoption", t => {
	const f = fixture(t);
	f.second();
	f.fault("written", live, 51);
	assert.equal(f.command("use", "2"), 3);
	f.fault();
	f.write(live, f.item("rotated"));
	assert.equal(f.command("use", "2"), 2);
	assert.equal(f.command("adopt", "1"), 2);
	assert.equal(f.command("status"), 0);
	assert.ok(f.matches(live, "rotated") && f.matches(f.slot("1"), "first"));
	// The owner signs in again and confirms the live account before retiring the note.
	f.write(".claude.json", { oauthAccount: { accountUuid: "two" } });
	const note = join(f.home, f.root, "pending.json");
	renameSync(note, note + ".saved");
	assert.equal(f.command("adopt", "2"), 0);
	assert.ok(f.matches(f.slot("2"), "rotated") && f.matches(f.slot("1"), "first"));
});

test("cancelling a retry with the original pair intact leaves no recovery note", t => {
	const f = fixture(t);
	f.second();
	const original = f.read(f.slot("2"));
	f.fault("written", f.slot("2"), 51);
	assert.equal(f.signIn("2", "new"), 3);
	f.fault();
	f.write(f.slot("2"), original);
	const note = join(f.home, f.root, "pending.json");
	assert.ok(existsSync(note));
	assert.equal(f.run("--input-type=module", "-e", `
		import { login } from '../shared/claude-accounts.mjs';
		process.exit(login('2', { run: () => ({ status: 1 }) }).status);
	`), 1);
	assert.ok(!existsSync(note));
	assert.equal(f.start("2"), 0);
});

test("an interrupted saved sign-in cannot pair the new login with the previous account ID", t => {
	const f = fixture(t);
	f.second();
	f.write("stop", f.root + "/2/.claude.json");
	assert.equal(f.signIn("2", "new"), 3);
	f.write("stop", "");
	assert.equal(f.command("use", "2"), 2);
	assert.notEqual(f.start("2"), 0);
	assert.equal(f.signIn("2", "ignored"), 0);
	assert.equal(f.read(f.root + "/2/.claude.json").oauthAccount.accountUuid, "new");
	assert.ok(f.matches(f.slot("2"), "replacement") && f.matches(f.slot("2") + ".prev", "second"));
});

test("without a recovery note only the slot whose tokens are live can finish a split pair", t => {
	const f = fixture(t);
	f.second();
	f.write(live, f.read(f.slot("2")));
	assert.equal(f.command("adopt", "1"), 2);
	assert.equal(f.signIn("1", "new"), 2);
	assert.notEqual(f.start("2"), 0);
	assert.ok(f.matches(f.slot("1"), "first"));
	assert.equal(f.command("use", "2"), 0);
	assert.equal(f.read(".claude.json").oauthAccount.accountUuid, "two");
});

test("a cleanup failure hides neither a successful login nor a partial write", t => {
	const f = fixture(t);
	f.second();
	f.fault("delete-generic-password", "*", 36);
	assert.equal(f.signIn("2", "two"), 0);
	assert.ok(f.matches(f.slot("2"), "replacement"));
	f.write("stop", ".claude.json");
	assert.equal(f.signIn("1", "new"), 3);
});

test("a malformed OAuth field or bare hex stops a switch, but an MCP-only item has no login", t => {
	const f = fixture(t);
	f.second();
	for (const value of [null, "invalid", [], { subscriptionType: "ü" }]) {
		f.write(live, { claudeAiOauth: value });
		assert.equal(f.command("status"), 2);
		assert.equal(f.command("use", "2"), 2);
	}
	f.write(live, { mcpOAuth: { kept: true } });
	assert.equal(f.command("status"), 0);
	assert.equal(f.command("adopt", "1"), 2);
	assert.equal(f.command("use", "2"), 0);
	assert.ok(f.read(live).mcpOAuth.kept);
});

test("a Keychain hit skips a broken file and an unsafe home or missing USER cannot select another login", t => {
	const f = fixture(t);
	f.write(".claude/.credentials.json", "{");
	f.second();
	assert.equal(f.run("--input-type=module", "-e", `
		import { status, adopt } from '../shared/claude-accounts.mjs';
		const env = { ...process.env };
		delete process.env.USER;
		if (!status({ env, home: env.HOME + '/' }).slots[0].login) process.exit(1);
		try { adopt('1', { env: {HOME:env.HOME} }); process.exit(1); } catch {}
	`), 0);
	f.write(".claude/.credentials.json", f.item("first"));
	for (const [n, name] of [["1", "first"], ["2", "second"]]) f.write(f.root + "/" + n + "/.credentials.json", f.item(name));
	f.write("redirect", "yes");
	assert.equal(f.command("use", "2"), 2);
	assert.notEqual(f.start("1"), 0);
	assert.equal(f.signIn("2", "other"), 2);
});

test("a rejected footer read records an error before a second refresh can prompt again", t => {
	const f = fixture(t);
	f.second();
	f.fault("find-generic-password", live, 36);
	f.write("calls", "");
	const script = join(pkg, "claude-code/scripts/statusline-pi-footer.mjs");
	for (let i = 0; i < 2; i++) assert.equal(f.run(script, "--refresh-usage", "1"), 0);
	assert.equal(f.read(".cache/claude-pi-footer/usage-1.json").loginError, true);
	assert.equal(readFileSync(join(f.home, "calls"), "utf8").trim(), live);
});

test("discovery never reads a secret and each poll reads a source once, including after refusal", t => {
	const f = fixture(t);
	f.second();
	f.fault("find-generic-password", live, 36);
	f.write("calls", "");
	assert.equal(f.run("--input-type=module", "-e", `
		import { createAnthropicMeter } from '../extensions/anthropic-usage/accounts.ts';
		import { accountsRoot, slotSources } from '../shared/claude-accounts.mjs';
		import { readFileSync } from 'node:fs';
		const calls = () => readFileSync(process.env.HOME + '/calls','utf8').trim().split('\\n').filter(Boolean);
		if (!slotSources(accountsRoot())[0].active || calls().length) process.exit(1);
		let now = Date.now();
		const meter = createAnthropicMeter({ settings: () => ({mode:'auto', sources:['claude-code'], pollSeconds:300}),
			detect: () => ({}), emit: () => {}, clock: () => now, fetcher: async () => ({success:true,usage:{windows:[]}}) });
		if ((await meter.refresh()).state !== 'error' || new Set(calls()).size !== 3) process.exit(2);
		now += 60001;
		await meter.refresh(false, 60000);
		if (calls().length !== 3) process.exit(3);
		now += 240000;
		await meter.refresh();
		if (calls().length !== 6) process.exit(4);
	`), 0);
});
