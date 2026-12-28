#!/usr/bin/env node
// PreInvocation hook for Antigravity CLI (agy): each text that comes in at the prompt of a coordinator becomes a
// note in the duty book of the space (`duty.py word` of the herdr skill).
// agy runs PreInvocation before each model call; duty.py takes only the first call of a turn (invocationNum 0).
// agy joins texts that the owner types during a turn into one input. It always prints {}: no context, no block.
import { realpathSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { printRun } from "./print-run.mjs";

const here = dirname(realpathSync(fileURLToPath(import.meta.url)));

try {
	if (process.env.HC_TERMINAL_ID && !printRun()) {
		const run = join(here, "..", "..", "tenantext", "claude-code", "scripts", "duty-word-run.mjs");
		await (await import(pathToFileURL(run).href)).handOver("agy");
	}
} catch (error) {
	process.stderr.write(`[agy-kit] duty-word: ${error?.message}\n`);
}
process.stdout.write("{}\n", () => process.exit(0));
