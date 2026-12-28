#!/usr/bin/env node
// The core commands of `commandr`: pass, queue, status, dryrun, dryrun-report, headstart. None sends anything to a pane.
// `pass`, `queue` and `status` load no module of the evaluation: the others import theirs when they run.
import { isAbsolute, join, resolve } from "node:path";
import { parseArgs } from "node:util";

import { openQuestions, ownStore, pass, plain, queue, status } from "./core.mjs";

const USAGE = `Usage: commandr pass | queue [--json] | status | dryrun | dryrun-report | headstart
See README.md and EVALUATION.md of the package.
`;

const [cmd, ...args] = process.argv.slice(2);
// Before the dispatch: a call for help runs no command, and no command ignores an argument that it does not know.
const help = args.includes("--help") || args.includes("-h");
const json = cmd === "queue" && args[0] === "--json";
const extra = ["pass", "queue", "status", "headstart"].includes(cmd) ? args[json ? 1 : 0] : undefined;

// The options of a dry run command. Each error of the call is a usage error (exit 2).
function options(spec) {
	try {
		const o = parseArgs({ args, options: { state: { type: "string" }, ...spec } }).values;
		// A dry run has a store of its own: a plain pass on it would take its answers back.
		o.state ??= join(ownStore().root, "dryrun");
		if (!isAbsolute(o.state)) throw new Error("--state must be an absolute path");
		const intervalS = o.interval === undefined ? undefined : Number(o.interval);
		if (intervalS !== undefined && !(intervalS >= 1 && intervalS <= 3600)) throw new Error("--interval must be 1 to 3600 seconds");
		return { ...o, root: resolve(o.state), intervalS };
	} catch (err) {
		process.stderr.write(`commandr: ${plain(err.message)}\n`);
		process.exit(2);
	}
}

try {
	if (help) process.stdout.write(USAGE);
	else if (extra !== undefined) {
		process.stderr.write(`commandr: ${cmd} takes no ${cmd === "queue" ? "argument beside --json" : "argument"}, and nothing ran: ${plain(extra)}\n`);
		process.exitCode = 2;
	} else if (cmd === "pass") {
		const r = pass();
		// A damaged store or a setting that stops the pass: the pass read no machine and wrote nothing. The error of a machine
		// can be text of another machine (`hc exec`): each text goes through `plain`.
		for (const d of r.storeDamage) process.stdout.write(`store damage: ${plain(d)}\n`);
		for (const m of r.machines) {
			process.stdout.write(m.ok
				? `${m.machine}: ${m.files} files, ${m.bad} bad\n`
				: `${m.machine}: not seen (${plain(m.error)})\n`);
		}
		if (r.settingError) process.stdout.write(`setting error: ${plain(r.settingError)}\n`);
		if (!r.machines.length) {
			process.stdout.write("the pass stopped: it read no machine and wrote nothing\n");
			process.exitCode = 1;
		} else process.stdout.write(`pass ${r.at}: ${r.added} new, ${r.changed} changed, ${r.lost} lost, ${r.classified} answers changed, ${r.bad} bad, ${r.badStore} bad store files\n`);
	} else if (cmd === "queue") {
		process.stdout.write(json ? `${JSON.stringify(openQuestions())}\n` : queue());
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
		const r = await headStart({ out: (l) => process.stdout.write(`${plain(l)}\n`) });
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
	process.stderr.write(`commandr: ${plain(err.message)}\n`);
	process.exitCode = 1;
}
