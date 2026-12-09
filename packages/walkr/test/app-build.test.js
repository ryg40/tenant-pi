import test from "./posix-only-mode.js";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { BuildError, buildApp, prune, takeLock } from "../src/app-build.js";
import { CURRENT_LINK, PREVIOUS_LINK } from "../src/app-files.js";
import { tmpRoot } from "./tmp-root.js";

/** Spawn a short-lived child process, wait for it to exit, and return its ended pid. */
function endedPid() {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ["-e", ""], { stdio: "ignore" });
    child.once("error", reject);
    child.once("close", () => resolve(child.pid));
  });
}

test("prune removes only unlinked build folders and staging folders of ended pids", async (t) => {
  const dir = fs.mkdtempSync(path.join(tmpRoot, "walkr-app-prune-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));

  const root = path.join(dir, "build");
  const outsideDir = path.join(dir, "outside");
  fs.mkdirSync(root);
  fs.mkdirSync(outsideDir);
  fs.writeFileSync(path.join(outsideDir, "keep.txt"), "outside-data\n");

  const currentDir = "1111111111111111";
  const previousDir = "2222222222222222-abcdef01";
  const unlinkedDir = "3333333333333333";
  const symlinkBuildName = "4444444444444444";
  const foreignDir = "notes";
  const foreignFile = "README.txt";
  const deadPid = await endedPid();
  const deadStaging = `.staging-5555555555555555-${deadPid}-deadbeef`;
  const liveStaging = `.staging-6666666666666666-${process.pid}-cafebabe`;

  for (const name of [currentDir, previousDir, unlinkedDir, foreignDir, deadStaging, liveStaging]) {
    fs.mkdirSync(path.join(root, name));
    fs.writeFileSync(path.join(root, name, "marker.txt"), `${name}\n`);
  }
  fs.symlinkSync(currentDir, path.join(root, CURRENT_LINK));
  fs.symlinkSync(previousDir, path.join(root, PREVIOUS_LINK));
  fs.symlinkSync(outsideDir, path.join(root, symlinkBuildName));
  fs.writeFileSync(path.join(root, foreignFile), "keep-file\n");

  prune(root);

  const expectedRemaining = [
    CURRENT_LINK,
    PREVIOUS_LINK,
    currentDir,
    previousDir,
    symlinkBuildName,
    foreignDir,
    foreignFile,
    liveStaging,
  ].sort();
  assert.deepEqual(fs.readdirSync(root).sort(), expectedRemaining);

  assert.equal(fs.existsSync(path.join(root, unlinkedDir)), false);
  assert.equal(fs.existsSync(path.join(root, deadStaging)), false);
  assert.equal(fs.readlinkSync(path.join(root, CURRENT_LINK)), currentDir);
  assert.equal(fs.readlinkSync(path.join(root, PREVIOUS_LINK)), previousDir);
  assert.equal(fs.lstatSync(path.join(root, symlinkBuildName)).isSymbolicLink(), true);
  assert.equal(fs.readlinkSync(path.join(root, symlinkBuildName)), outsideDir);
  assert.equal(fs.readFileSync(path.join(outsideDir, "keep.txt"), "utf8"), "outside-data\n");
  assert.equal(fs.readFileSync(path.join(root, foreignFile), "utf8"), "keep-file\n");
  for (const name of [currentDir, previousDir, foreignDir, liveStaging]) {
    assert.equal(fs.readFileSync(path.join(root, name, "marker.txt"), "utf8"), `${name}\n`);
  }
});

test("lock refuses a build while another process holds it and clears an ended pid entry", async (t) => {
  const dir = fs.mkdtempSync(path.join(tmpRoot, "walkr-app-lock-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));

  const appDir = path.join(dir, "app");
  const srcDir = path.join(dir, "src");
  const root = path.join(dir, "build");
  fs.mkdirSync(appDir);
  fs.mkdirSync(srcDir);
  fs.mkdirSync(root);
  fs.writeFileSync(path.join(appDir, "package.json"), "{}\n");
  fs.writeFileSync(path.join(root, "keep.txt"), "untouched\n");

  const sleeper = spawn(process.execPath, ["-e", "setTimeout(() => {}, 60000)"], { stdio: "ignore" });
  t.after(() => {
    try { sleeper.kill("SIGKILL"); } catch {}
  });
  const lockName = `.build.lock-${sleeper.pid}-deadbeef`;
  fs.writeFileSync(path.join(root, lockName), `${sleeper.pid}\n`);

  const before = fs.readdirSync(root).sort();
  await assert.rejects(
    () => buildApp({
      appDir,
      srcDir,
      root,
      install: "never",
      env: { PATH: process.env.PATH ?? "" },
      execPath: process.execPath,
    }),
    (error) => error instanceof BuildError
      && error.exitCode === 3
      && error.message.includes(String(sleeper.pid)),
  );
  assert.deepEqual(fs.readdirSync(root).sort(), before);

  const exited = new Promise((resolve) => sleeper.once("close", resolve));
  sleeper.kill("SIGKILL");
  await exited;

  const release = takeLock(root);
  try {
    assert.equal(fs.existsSync(path.join(root, lockName)), false);
  } finally {
    release();
  }
  assert.deepEqual(fs.readdirSync(root).sort(), ["keep.txt"]);
});
