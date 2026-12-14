// shared/mail-line.mjs is the source; the Claude Code plugin keeps a byte-equal copy, because the plugin cache of
// Claude Code holds only the claude-code/ folder. A tree without the plugin skips the comparison.
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const pkg = join(dirname(fileURLToPath(import.meta.url)), "..");
const copy = join(pkg, "claude-code", "scripts", "mail-line.mjs");

test("the Claude Code plugin carries a byte-equal copy of shared/mail-line.mjs", (t) => {
	if (!existsSync(join(pkg, "claude-code"))) return t.skip("no claude-code/ in this tree");
	assert.deepEqual(readFileSync(copy), readFileSync(join(pkg, "shared", "mail-line.mjs")));
});
