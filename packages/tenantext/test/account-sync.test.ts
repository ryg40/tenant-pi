import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test, { type TestContext } from "node:test";
import { fileURLToPath } from "node:url";

const runtime = fileURLToPath(new URL("bundle/cli.js", import.meta.resolve("@earendil-works/pi-coding-agent")));

// No launcher on the real PATH can have this name: install.sh accepts no underscore at the start.
const name = "_account_sync_stub";

/** A home with Codex slot 2, a stub `hc` with the machines, and a stub `ssh` that notes its target and runs the remote
 * line in a home of that machine. `launchers` gives the exit code of the account command there, or the whole launcher.
 * A file `.startup` in that home runs first, as the startup file of a shell there. */
function fixture(t: TestContext, states: Record<string, string>, launchers: Record<string, number | string>) {
	const home = mkdtempSync(join(tmpdir(), "account-sync-"));
	t.after(() => rmSync(home, { recursive: true, force: true }));
	const write = (path: string, text: string) => { mkdirSync(dirname(path), { recursive: true }); writeFileSync(path, text, { mode: 0o755 }); };
	const calls = join(home, "calls"), bin = join(home, "bin"), profile = join(home, "profile");
	const machines = Object.entries(states).map(([name, state]) => ({ name, state, target: `at-${name}`, via: false, temporary: false, session: null }));
	write(join(bin, "hc"), `#!/bin/sh\n[ "$*" = "machine ls --json" ] && echo '${JSON.stringify({ machines })}'\n`);
	// The target is the first word that is no option and no value of one; the command follows it.
	write(join(bin, "ssh"), `#!/bin/sh
while :; do case $1 in --) shift; break;; -o|-S) shift 2;; -*) shift;; *) break;; esac; done
echo "$1" >> "${calls}"
export HOME="${home}/$1"; shift
[ ! -f "$HOME/.startup" ] || . "$HOME/.startup"
exec /bin/sh -c "$*"
`);
	const node = join(home, "account.mjs");
	write(node, `import { appendFileSync } from "node:fs";\nappendFileSync(${JSON.stringify(calls)}, process.argv.slice(3).join(" ") + "\\n"); process.exit(Number(process.argv[2]));`);
	for (const [machine, launcher] of Object.entries(launchers)) {
		write(join(home, `at-${machine}`, ".local/bin", name), typeof launcher === "string" ? launcher
			: `#!/bin/sh\nif [ "\${1-}" = account ]; then shift; exec node "${node}" ${launcher} account "$@"; fi\nexit 9\n`);
	}
	write(join(home, ".local/state/herdr-core/default/core.lock"), join(home, "core.sock"));
	const saved = { type: "oauth", access: "a", refresh: "r", expires: 1, accountId: "two" };
	write(join(profile, "auth.json"), JSON.stringify({ "openai-codex-2": saved }));
	const use = (slot: string) => spawnSync(process.execPath, [join(import.meta.dirname, "../scripts/account.mjs"), runtime, name, "use", "codex", slot, "--sync"],
		{ encoding: "utf8", env: { HOME: home, PATH: `${bin}:${process.env.PATH}`, PI_CODING_AGENT_DIR: profile } });
	return { use, startup: (machine: string, text: string) => write(join(home, `at-${machine}`, ".startup"), text), calls: () => existsSync(calls) ? readFileSync(calls, "utf8").trim().split("\n") : [] };
}

test("account --sync calls only the connected machines, with the same family and slot and without --sync", t => {
	const f = fixture(t, { alpha: "connected", away: "unreachable", bare: "connected", beta: "connected" }, { alpha: 0, away: 0, beta: 0 });
	const result = f.use("2");
	assert.equal(result.status, 0, result.stderr);
	assert.deepEqual(f.calls(), ["at-alpha", "account use codex 2", "at-bare", "at-beta", "account use codex 2"]);
});

test("account --sync calls no other machine when this machine refuses", t => {
	const f = fixture(t, { alpha: "connected" }, { alpha: 0 });
	assert.equal(f.use("3").status, 2);
	assert.deepEqual(f.calls(), []);
});

test("account --sync goes on after a machine that fails, and exits with 3", t => {
	const f = fixture(t, { alpha: "connected", beta: "connected" }, { alpha: 2, beta: 0 });
	assert.equal(f.use("2").status, 3);
	assert.deepEqual(f.calls().filter(line => line.startsWith("at-")), ["at-alpha", "at-beta"]);
});

test("account --sync takes no exit 0 for done when the account command did not run there", t => {
	const launchers = { alpha: '#!/bin/sh\nexec node -e 0 "$@" # exec node account.mjs\n', beta: 0 };
	for (const machine of ["alpha", "beta"] as const) {
		const f = fixture(t, { [machine]: "connected" }, { [machine]: launchers[machine] });
		if (machine === "beta") f.startup(machine, "exit 0\n");
		const result = f.use("2");
		assert.equal(result.status, 3, `${machine}: ${result.stdout}`);
		assert.doesNotMatch(result.stdout, /^(alpha|beta): done/m);
	}
});
