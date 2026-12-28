// Shared by the hooks coordinator-start.mjs of Claude Code and agy: run `init.py --session-start` of the herdr skill.
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { kitFile } from "./context-limit.mjs";

/** The limit from the start of the hook process, with a slow start of Node in it. */
const WAIT_MS = 500;
const INIT = join("skills", "herdr", "scripts", "init.py");

/** init.py of the kit around this file or of the plugin copy, else of the kit clone behind the link of the herdr skill. A clone older than this plugin can have an init.py without the
 * option: that one would claim the role by other rules, so it does not run. */
function initScript() {
	const script = [join(import.meta.dirname, "..", "..", INIT), join(import.meta.dirname, "..", INIT)].find(existsSync) ?? kitFile(INIT);
	try { return script && readFileSync(script, "utf8").includes("--session-start") ? script : undefined; } catch { return undefined; }
}

/** Wait for the script until the limit; never throws. The script goes on alone after the limit, has a limit of its own, and
 * proves its terminal by the process of the agent, the parent of the hook. */
export function claimAtStart() {
	return new Promise(done => {
		const script = initScript();
		if (!script) return done();
		setTimeout(done, Math.max(0, WAIT_MS - performance.now()));
		const child = spawn("python3", [script, "--session-start", String(process.ppid)], { detached: true, stdio: "ignore" });
		child.on("error", done);
		child.on("close", done);
	});
}
