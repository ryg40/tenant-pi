import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import type { ExtensionContext } from "@earendil-works/pi-coding-agent";

/**
 * At the start of a session in a pane of the Herdr app, `init.py --session-start` of the herdr skill makes a session in the
 * first tab the coordinator of its space. The start of Pi does not wait. Gives undefined when nothing runs (a print or RPC
 * run, no pane of the app), else a promise for the end of the script, which never fails.
 * Only the kit copy runs: an older init.py does not know the option.
 */
export function claimAtStart(ctx: ExtensionContext, kitScripts: string): Promise<void> | undefined {
	const script = join(kitScripts, "init.py");
	if (!process.env.HC_TERMINAL_ID || ctx.mode !== "tui" || !existsSync(script)) return undefined;
	return new Promise(done => {
		const child = spawn("python3", [script, "--session-start", String(process.pid)], { detached: true, stdio: "ignore" });
		child.on("error", () => done());
		child.on("close", () => done());
		child.unref();
	});
}
