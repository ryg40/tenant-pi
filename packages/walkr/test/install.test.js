import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const clone = fs.realpathSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), ".."));
const script = path.join(clone, "install.sh");
const LINKS = {
  walkr: "src/cli.js",
  "walkr-compare": "src/walkr-compare.js",
  "walkr-feedback": "src/walkr-feedback.js",
};
const posix = process.platform !== "win32";

function fixture(t) {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "walkr-install-")));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const dirs = { home: path.join(root, "home"), bin: path.join(root, "bin"), stubs: path.join(root, "stubs"), log: path.join(root, "npm.log") };
  fs.mkdirSync(dirs.home);
  fs.mkdirSync(dirs.stubs);
  // The commands need no npm; only the optional build step (walkr build) may run it. A stub npm records a call.
  stub(dirs.stubs, "npm", `echo "$@" >> '${dirs.log}'`);
  return dirs;
}
function stub(dir, name, body) {
  const file = path.join(dir, name);
  fs.writeFileSync(file, `#!/bin/sh\n${body}\n`);
  fs.chmodSync(file, 0o755);
}
function install(dirs, args) {
  const env = { ...process.env, HOME: dirs.home, PATH: `${dirs.stubs}:${process.env.PATH}` };
  delete env.SUDO_USER;
  return spawnSync("sh", [script, "--bin-dir", dirs.binArg ?? dirs.bin, ...args], { cwd: dirs.cwd ?? dirs.home, env, encoding: "utf8" });
}
function tree(root) {
  if (!fs.existsSync(root)) return [];
  return fs.readdirSync(root, { recursive: true }).sort();
}

test("dry run writes nothing", { skip: !posix }, (t) => {
  const dirs = fixture(t);
  const result = install(dirs, ["--global", "--dry-run", "--yes"]);
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(tree(dirs.home), []);
  assert.equal(fs.existsSync(dirs.bin), false);
  assert.equal(fs.existsSync(dirs.log), false);
  assert.ok(result.stdout.split("\n").some((line) => line.includes("build --if-needed")), result.stdout);
});

test("install links exactly the two commands to their targets, and uninstall removes only them", { skip: !posix }, (t) => {
  const dirs = fixture(t);
  // An older install: a link of this clone for a retired command, and a file of another owner with a retired name.
  fs.mkdirSync(dirs.bin);
  fs.symlinkSync(path.join(clone, "src/walkr-core.js"), path.join(dirs.bin, "walkr-core"));
  fs.writeFileSync(path.join(dirs.bin, "walkr-double"), "not a link of the installer\n");
  const result = install(dirs, ["--global", "--skip-build", "--yes"]);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(fs.existsSync(dirs.log), false, "no npm run without the build step");
  assert.deepEqual(fs.readdirSync(dirs.bin).sort(), [...Object.keys(LINKS), "walkr-double"].sort());
  assert.equal(fs.readFileSync(path.join(dirs.bin, "walkr-double"), "utf8"), "not a link of the installer\n");
  fs.unlinkSync(path.join(dirs.bin, "walkr-double"));
  for (const [name, target] of Object.entries(LINKS)) {
    const link = path.join(dirs.bin, name);
    assert.ok(fs.lstatSync(link).isSymbolicLink(), name);
    assert.equal(fs.realpathSync(link), path.join(clone, target));
  }

  const foreign = path.join(dirs.bin, "other-tool");
  fs.writeFileSync(foreign, "keep me\n");
  const removed = install(dirs, ["--uninstall"]);
  assert.equal(removed.status, 0, removed.stderr);
  assert.deepEqual(fs.readdirSync(dirs.bin), ["other-tool"]);
  assert.equal(fs.readFileSync(foreign, "utf8"), "keep me\n");
});

test("the build step: no Node 24 prints one line, a failed build warns, and the install goes on", { skip: !posix }, (t) => {
  // A stub node: version 24 for the check, and the exit code of BUILD_RC for walkr build. The real build never runs.
  const dirs = fixture(t);
  const calls = path.join(dirs.stubs, "node.log");
  stub(dirs.stubs, "node", `if [ "$1" = --version ]; then echo v24.1.0; exit 0; fi
echo "$@" >> '${calls}'
echo "walkr: Node 24 is required to build the app page; install Node 24 or set WALKR_NODE" >&2
exit "$BUILD_RC"`);
  for (const [rc, out] of [["4", "stdout"], ["3", "stderr"]]) {
    process.env.BUILD_RC = rc;
    try {
      const result = install(dirs, ["--skip-setup", "--yes"]);
      assert.equal(result.status, 0, result.stderr);
      assert.deepEqual(fs.readdirSync(dirs.bin).sort(), Object.keys(LINKS).sort(), rc);
      const lines = result[out].split("\n").filter((line) => line.includes("keeping the classic page"));
      assert.equal(lines.length, 1, result.stdout + result.stderr);
      if (rc !== "4") assert.match(lines[0], /warning: app build failed \(exit 3\)/);
    } finally {
      delete process.env.BUILD_RC;
    }
  }
  assert.deepEqual(fs.readFileSync(calls, "utf8").trim().split("\n"), Array(2).fill(`${path.join(clone, "src/cli.js")} build --if-needed`));
  // --skip-build runs no build.
  fs.rmSync(calls);
  assert.equal(install(dirs, ["--skip-setup", "--skip-build", "--yes"]).status, 0);
  assert.equal(fs.existsSync(calls), false);
  assert.equal(fs.existsSync(dirs.log), false);
});

test("an old Node is refused before any write", { skip: !posix }, (t) => {
  const dirs = fixture(t);
  stub(dirs.stubs, "node", "echo v18.20.0");
  const result = install(dirs, ["--global", "--yes"]);
  assert.notEqual(result.status, 0);
  assert.equal(fs.existsSync(dirs.bin), false);
  assert.equal(fs.existsSync(dirs.log), false);
});

test("a bin path with .. through a missing directory creates no other directory", { skip: !posix }, (t) => {
  const dirs = fixture(t);
  const root = path.dirname(dirs.bin);
  dirs.binArg = path.join(root, "unused") + "/../bin";
  const result = install(dirs, ["--skip-setup", "--skip-build", "--yes"]);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(fs.existsSync(path.join(root, "unused")), false);
  assert.deepEqual(fs.readdirSync(dirs.bin).sort(), Object.keys(LINKS).sort());
});

test("a bin path with a newline in a component is refused before any write", { skip: !posix }, (t) => {
  const dirs = fixture(t);
  const root = path.dirname(dirs.bin);
  const target = path.join(root, "target\n");
  fs.mkdirSync(target);
  fs.symlinkSync(target, path.join(root, "alias"));
  // Directly in the argument, only through a link to such a directory, and relative to such a current directory.
  for (const [binArg, cwd] of [[path.join(target, "bin")], [path.join(root, "alias", "bin")], ["bin", target]]) {
    dirs.binArg = binArg;
    dirs.cwd = cwd;
    const result = install(dirs, ["--skip-setup", "--skip-build", "--yes"]);
    assert.notEqual(result.status, 0, binArg);
    assert.deepEqual(fs.readdirSync(root).sort(), ["alias", "home", "stubs", "target\n"]);
    assert.deepEqual(tree(target), []);
    assert.equal(fs.existsSync(dirs.log), false);
  }
});
