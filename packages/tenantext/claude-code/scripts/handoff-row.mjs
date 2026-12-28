#!/usr/bin/env node
// The numbers of the handoff row of the panel (hooks/panel.tsx): node handoff-row.mjs <transcript>
// It prints {"limit": <tokens>, "tokens": <tokens>} for a coordinator with a limit file, else {}. The limit, the role
// check and the count are the functions of the check that gives the order (goal-carry.mjs). `tokens` is absent while the
// count is not known. The panel runs this in a process of its own, so that reading the transcript never stops the input.
import { pathToFileURL } from "node:url";
import { contextSize, goalModule } from "./context-limit.mjs";

let output = {};
try {
	const file = process.env.HC_TERMINAL_ID && goalModule("limit.ts");
	// A kit clone from before the row has no rowLimit.
	const limit = file && await (await import(pathToFileURL(file).href)).rowLimit?.();
	if (limit) {
		output = { limit };
		output.tokens = contextSize(process.argv[2]).tokens;
	}
} catch {
	// No limit: no row. A new session has no transcript yet: the limit alone.
}
process.stdout.write(`${JSON.stringify(output)}\n`);
