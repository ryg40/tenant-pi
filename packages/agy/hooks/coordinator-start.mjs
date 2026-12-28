#!/usr/bin/env node
// SessionStart hook for Antigravity CLI (agy): a session in the first tab of a space of the Herdr app becomes its
// coordinator (`init.py --session-start` of the herdr skill). It always prints {} and exits 0.
import { realpathSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { printRun } from "./print-run.mjs";

const here = dirname(realpathSync(fileURLToPath(import.meta.url)));

/** True for a conversation of a subagent. An input that does not come whole within 200 ms counts as one. */
function subagent() {
	return new Promise(done => {
		let text = "";
		setTimeout(done, 200, true);
		process.stdin.setEncoding("utf8").on("error", () => done(true)).on("data", chunk => {
			text += chunk;
			try {
				const input = JSON.parse(text);
				done((input.rootConversationId ?? input.conversationId) !== input.conversationId);
			} catch { /* a part of the input */ }
		});
	});
}

try {
	if (process.env.HC_TERMINAL_ID && !printRun() && !await subagent()) {
		const run = join(here, "..", "..", "tenantext", "claude-code", "scripts", "coordinator-start-run.mjs");
		await (await import(pathToFileURL(run).href)).claimAtStart();
	}
} catch { /* no claim */ }
process.stdout.write("{}\n", () => process.exit(0));
