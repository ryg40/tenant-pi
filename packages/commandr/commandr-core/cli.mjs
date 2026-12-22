#!/usr/bin/env node
// Commandr core, dry-run form. Commands: pass, queue, status, dryrun, dryrun-report, headstart. It sends nothing to a pane.
import { isAbsolute, resolve } from "node:path";
import { parseArgs } from "node:util";

import { pass, plain, queue, status } from "./core.mjs";

const USAGE = `Usage: node commandr-core/cli.mjs <command>

  pass     Read the question records of all machines one time and copy them to the store.
  queue    Print the open questions by machine and space, and each machine not seen.
  status   Print the counts, the last pass and the bad records (JSON).
  dryrun --state <dir> [--interval <s>] [--once]
           Run the pass with the GLiDE judge in a loop in the foreground (default: each 10 s), one log line per pass.
           Ctrl+C or SIGTERM ends it after the pass that runs. --once runs one pass.
  dryrun-report --state <dir> [--rows]
           Print the run and the pass lines of the dry run. No text of a question is in it.
           --rows adds the ids of the "would answer" rows and of the lost questions.
  headstart
           Ask the head start model about the open questions of the owner, and write the answers to
           headstart.jsonl in the store. Off with no COMMANDR_HEADSTART_URL.

Settings: COMMANDR_STATE_ROOT (store of pass, queue, status and headstart), COMMANDR_REQUESTS_ROOT (input folder of this machine),
COMMANDR_MACHINE (name of this machine), COMMANDR_MACHINES (other machines, a comma list),
or "machines" in <state root>/settings.json. COMMANDR_DRY_SPACES (joined or off; default joined),
COMMANDR_CODE_LINE (veto or local; default veto).
Judge of dryrun: GLIDE_BASE_URL, GLIDE_API_KEY, COMMANDR_JUDGE_THRESHOLD (default 0.9).
Model of headstart: COMMANDR_HEADSTART_URL (its full address), COMMANDR_HEADSTART_MODEL (its name), GLIDE_API_KEY.
`;

// The options of a dry run command. Each error of the call is a usage error (exit 2).
function options(spec) {
	try {
		const o = parseArgs({ args: process.argv.slice(3), options: { state: { type: "string" }, ...spec } }).values;
		if (!o.state) throw new Error("--state <dir> is missing: a dry run has a state folder of its own");
		if (!isAbsolute(o.state)) throw new Error("--state must be an absolute path");
		const intervalS = o.interval === undefined ? undefined : Number(o.interval);
		if (intervalS !== undefined && !(intervalS >= 1 && intervalS <= 3600)) throw new Error("--interval must be 1 to 3600 seconds");
		return { ...o, root: resolve(o.state), intervalS };
	} catch (err) {
		process.stderr.write(`commandr-core: ${plain(err.message)}\n`);
		process.exit(2);
	}
}

const cmd = process.argv[2];
try {
	if (cmd === "pass") {
		const r = pass();
		// A damaged store or a setting that stops the pass: the pass read no machine and wrote nothing. The error of a machine
		// can be text of another machine (`hc exec`): each text goes through `plain`.
		for (const d of r.storeDamage) process.stdout.write(`store damage: ${plain(d)}\n`);
		if (!r.machines.length) process.exitCode = 1;
		for (const m of r.machines) {
			process.stdout.write(m.ok
				? `${m.machine}: ${m.files} files, ${m.bad} bad\n`
				: `${m.machine}: not seen (${plain(m.error)})\n`);
		}
		if (r.settingError) process.stdout.write(`setting error: ${plain(r.settingError)}\n`);
		process.stdout.write(`pass ${r.at}: ${r.added} new, ${r.changed} changed, ${r.lost} lost, ${r.classified} answers changed, ${r.bad} bad, ${r.badStore} bad store files\n`);
	} else if (cmd === "queue") {
		process.stdout.write(queue());
	} else if (cmd === "status") {
		// JSON escapes C0 but not DEL, C1, `\p{Cf}` (a format character, such as a bidi override), U+2028 and U+2029: they get
		// a `\u` escape too (one for each UTF-16 unit), so the value stays the same.
		const unit = (u) => `\\u${u.charCodeAt(0).toString(16).padStart(4, "0")}`;
		process.stdout.write(`${JSON.stringify(status(), null, 2).replace(/[\u007f-\u009f\u2028\u2029\p{Cf}]/gu, (c) => c.split("").map(unit).join(""))}\n`);
	} else if (cmd === "dryrun") {
		const { root, intervalS, once } = options({ interval: { type: "string" }, once: { type: "boolean" } });
		const { dryrun } = await import("./dryrun.mjs");
		await dryrun({ root, intervalS, once, out: (l) => process.stdout.write(`${plain(l)}\n`) });
	} else if (cmd === "dryrun-report") {
		const { root, rows } = options({ rows: { type: "boolean" } });
		const { report } = await import("./report.mjs");
		process.stdout.write(report({ root, rows }));
	} else if (cmd === "headstart") {
		const { headStart } = await import("./headstart.mjs");
		const r = await headStart();
		if (r.off) process.stdout.write("headstart is off: COMMANDR_HEADSTART_URL is not set\n");
		else if (r.damage) {
			for (const d of r.damage) process.stdout.write(`store damage: ${plain(d)}\n`);
			process.exitCode = 1;
		} else {
			process.stdout.write(`headstart: ${r.asked} answers of the model, ${r.headStarts} head starts, ${r.vetoed} stopped by a veto\n`);
			if (r.failed) process.stdout.write(`${r.failed} questions got no valid answer; the next run asks them again\n`);
			if (r.error) process.stdout.write(`stopped: the model gave no answer (${r.error}); the next run asks again\n`);
		}
	} else {
		process.stdout.write(USAGE);
		process.exitCode = cmd === undefined || cmd === "help" || cmd === "--help" ? 0 : 2;
	}
} catch (err) {
	process.stderr.write(`commandr-core: ${plain(err.message)}\n`);
	process.exitCode = 1;
}
