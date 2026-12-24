import assert from "node:assert/strict";
import { test } from "node:test";
import { RULES_BLOCK, estimateTokensFromText } from "../src/rules.ts";

test("rule block stays within the per-turn budget", () => {
	const tokens = estimateTokensFromText(RULES_BLOCK);
	assert.ok(tokens <= 250, `rule block is ~${tokens} tokens, budget is 250`);
});
