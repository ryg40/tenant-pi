import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";

/** True for `agy -p`: it inherits HC_TERMINAL_ID of the coordinator that starts it. agy itself runs the hook. */
export function printRun() {
	let args;
	try { args = readFileSync(`/proc/${process.ppid}/cmdline`, "utf8").split("\0"); } catch {
		args = execFileSync("/bin/ps", ["-o", "args=", "-p", String(process.ppid)], { encoding: "utf8", timeout: 300 }).split(/\s+/);
	}
	return args.some(arg => /^--?(?:p|print|prompt)(?:=|$)/.test(arg));
}
