#!/usr/bin/env node
// Claude Code SessionStart and UserPromptSubmit hook of the agent-mail plugin. It prints one context line only when
// agent mail waits (mail-line.mjs). It reads no stdin, prints nothing on every other path and exits 0 on every path,
// so a failed check never stops the session or the prompt.
import { mailLine } from "./mail-line.mjs";

try {
	const line = await mailLine();
	if (line) process.stdout.write(line + "\n");
} catch {
	// mailLine does not throw; this keeps exit 0 if it ever does.
}
process.exit(0);
