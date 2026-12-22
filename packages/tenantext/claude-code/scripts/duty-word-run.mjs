// Shared by the hooks duty-word.mjs of Claude Code and agy: `duty.py word` of the herdr skill gets the hook input itself,
// says "go" when it has proved its terminal and has the input, and writes alone (owner_words.py). The hook never reads the
// input, and its own limit ends the wait for an input pipe that stays open.
import { execFile, spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

/** The limit from the start of the hook process, with a slow start of Node in it. */
const WAIT_MS = 800;
const LOST = "The typed text is not in the duty book.";
const DUTY = join("skills", "herdr", "scripts", "duty.py");

/** duty.py beside this file in the kit, in the plugin copy, else through the link of the herdr skill. */
function dutyScript() {
	return [join(import.meta.dirname, "..", "..", DUTY), join(import.meta.dirname, "..", DUTY),
		...[process.env.CLAUDE_CONFIG_DIR, join(homedir(), ".claude")].filter(Boolean).map(base => join(base, DUTY))].find(existsSync);
}

/**
 * Read the pane record (`record_path` of _common.py) and call `known` with false when it shows no coordinator: that pane
 * gets no line. In doubt true. `cat` reads it: a stalled read inside Node, also an asynchronous one, holds process.exit.
 */
function lookUpPane(known) {
	const state = process.env.HERDR_SKILL_STATE_DIR || join(process.env.XDG_STATE_HOME || join(homedir(), ".local", "state"), "herdr-skill");
	const file = join(state, "panes", `${(process.env.HC_TERMINAL_ID ?? "").replace(/[:/]/g, "_")}.json`);
	return execFile("cat", ["--", file], { env: { ...process.env, LC_ALL: "C" } }, (error, text, problem) => {
		if (error) return known(!/No such file or directory/.test(problem));
		try { known(JSON.parse(text).role === "coordinator"); } catch { known(true); }
	});
}

/** Give the input of this hook to `duty.py word`. Resolves when the script takes it, ends, or at the limit; never throws. */
export function handOver(harness) {
	return new Promise(done => {
		let errors = "", line, coordinator, settled = false;
		const leave = () => {
			if (settled) return;
			settled = true;
			clearTimeout(limit);
			lookup.kill("SIGKILL");
			if (line && coordinator !== false) process.stderr.write(`${line}\n`);
			done();
		};
		/** With a line, the hook also needs the pane record, but it never waits for it past the limit. */
		const finish = text => {
			line ??= text;
			if (!line || coordinator !== undefined) leave();
		};
		const limit = setTimeout(() => {
			line ??= "duty-word: duty.py did not answer in time. It can still write the typed text: look in duty.py list before you add it.";
			leave();
		}, Math.max(0, WAIT_MS - performance.now()));
		const lookup = lookUpPane(answer => {
			coordinator = answer;
			if (line) leave();
		});
		const script = dutyScript();
		if (!script) return finish(`duty-word: no duty.py of the herdr skill. ${LOST}`);
		// A session of its own: the end of the hook does not stop the script.
		const child = spawn("python3", [script, "word", "--hook", harness, "--parent", String(process.pid), "--at", String(performance.timeOrigin / 1000)],
			{ detached: true, stdio: ["inherit", "pipe", "pipe"] });
		child.on("error", error => finish(`duty-word: ${error.message}. ${LOST}`));
		child.stderr.setEncoding("utf8").on("data", chunk => { errors += chunk; });
		child.stdout.once("data", () => finish());
		child.on("close", () => finish(errors.trim().split("\n").at(-1) || `duty-word: duty.py ended early. ${LOST}`));
	});
}
