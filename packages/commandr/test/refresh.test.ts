import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { appendFileSync, cpSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, symlinkSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";

const kit = join(import.meta.dirname, "..");
const CORE = ["classify.mjs", "cli.mjs", "core.mjs", "jsonl.mjs", "judge.mjs", "policy.md", "reader.mjs", "rules.mjs"];
// Constants, so that the edition check does not read the invented source text as an import of this file.
const LEFT_OUT = "./report.mjs", EVAL = "../commandr-core/eval.mjs", BESIDE = "./core.mjs", FOLDER = "../commandr-core/core.mjs/";

// A copy of the package, and an invented source repository with the lines that the kit edits. `core.mjs` has a CRLF line end.
function scratch(t: TestContext) {
	const dir = mkdtempSync(join(tmpdir(), "commandr-refresh-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	const pkg = join(dir, "kit"), repo = join(dir, "source");
	cpSync(kit, pkg, { recursive: true, filter: (path) => !path.endsWith("node_modules") });
	mkdirSync(join(repo, "commandr-core"), { recursive: true });
	mkdirSync(join(repo, "test"));
	for (const name of CORE) writeFileSync(join(repo, "commandr-core", name), `// new ${name}\r\n`);
	writeFileSync(join(repo, "commandr-core/cli.mjs"), `await import("${LEFT_OUT}");\n`);
	writeFileSync(join(repo, "test/commandr-core.test.ts"), `import { dirname, join } from "node:path";
mkdtempSync(fileURLToPath(new URL("./commandr-core-test-", import.meta.url)))
`);
	writeFileSync(join(repo, "test/commandr-core-classify.test.ts"), `import { replay, table } from "${EVAL}";
test("the replay counts rows", () => {
});
"weekly report to Someone."
`);
	const git = (...args: string[]) => {
		const result = spawnSync("git", ["-C", repo, "-c", "user.name=t", "-c", "user.email=t", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", ...args], { encoding: "utf8" });
		assert.equal(result.status, 0, result.stderr);
	};
	const commit = () => { git("add", "-A"); git("commit", "-q", "-m", "source"); };
	git("init", "-q", "-b", "main");
	commit();
	const refresh = () => spawnSync("python3", ["-B", join(pkg, "refresh_core.py"), repo], { encoding: "utf8" });
	const tree = () => Object.fromEntries(readdirSync(pkg, { recursive: true, encoding: "utf8" }).sort()
		.filter((name) => !lstatSync(join(pkg, name)).isDirectory()).map((name) => [name, readFileSync(join(pkg, name), "latin1")]));
	const refused = (name: string) => {
		const before = tree(), result = refresh();
		assert.equal(result.status, 1);
		assert.ok(result.stderr.split(/[\s:,]+/).includes(name), result.stderr);
		assert.deepEqual(tree(), before);
	};
	return { dir, pkg, repo, commit, refresh, refused };
}

test("a refresh keeps an unknown file and refuses, then copies the exact bytes", (t) => {
	const { pkg, repo, refresh, refused } = scratch(t);
	const extra = join(pkg, "commandr-core/notes.txt");
	writeFileSync(extra, "mine");
	refused("notes.txt");
	unlinkSync(extra);
	const result = refresh();
	assert.equal(result.status, 0, result.stderr);
	for (const name of CORE) assert.deepEqual(readFileSync(join(pkg, "commandr-core", name)), readFileSync(join(repo, "commandr-core", name)));
});

test("a refresh keeps a link and its target", (t) => {
	const { dir, pkg, refused } = scratch(t);
	const link = join(pkg, "commandr-core/core.mjs"), outside = join(dir, "outside");
	writeFileSync(outside, "mine");
	unlinkSync(link);
	symlinkSync(outside, link);
	refused("commandr-core/core.mjs");
	assert.ok(lstatSync(link).isSymbolicLink());
	assert.equal(readFileSync(outside, "utf8"), "mine");
});

test("only the cli can name a module that the kit leaves out, and a path counts from its file", (t) => {
	const { repo, commit, refused } = scratch(t);
	writeFileSync(join(repo, "commandr-core/core.mjs"), `await import("${LEFT_OUT}");\n`);
	commit();
	refused("commandr-core/core.mjs");
	// The kit has this file in `commandr-core/`, not beside the test.
	writeFileSync(join(repo, "commandr-core/core.mjs"), "");
	const source = readFileSync(join(repo, "test/commandr-core.test.ts"), "utf8");
	appendFileSync(join(repo, "test/commandr-core.test.ts"), `import "${BESIDE}";\n`);
	commit();
	refused("test/commandr-core.test.ts");
	// Node reads a path with a last slash as a folder.
	writeFileSync(join(repo, "test/commandr-core.test.ts"), source + `import "${FOLDER}";\n`);
	commit();
	refused("test/commandr-core.test.ts");
});
