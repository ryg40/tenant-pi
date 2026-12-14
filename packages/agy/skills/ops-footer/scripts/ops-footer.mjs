#!/usr/bin/env node
/**
 * The command /ops-footer of Antigravity CLI (agy). report (the default) prints the text of /ops-footer report with the
 * report function of the status line of the kit (packages/agy/scripts/statusline-ops-footer.mjs --report); help prints
 * what each Pi subcommand means in agy. The script reads no standard input, prints text only and changes no file.
 *
 * Usage: node ops-footer.mjs [report|on|off|refresh|settings|save|layout|help]
 */
import { realpathSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const SELF = realpathSync(fileURLToPath(import.meta.url));
// <kit>/packages/agy/skills/ops-footer/scripts/ops-footer.mjs
const AGY = resolve(dirname(SELF), "..", "..", "..");
const STATUSLINE = join(AGY, "scripts", "statusline-ops-footer.mjs");

export const HELP = [
	"| Command | In agy |",
	"| --- | --- |",
	"| /ops-footer, /ops-footer report | Print the report: every value that the status line hides |",
	"| /ops-footer on, /ops-footer off | Not in agy. The kit install sets the key statusLine of ~/.gemini/antigravity-cli/settings.json; kit_agy.py remove deletes it |",
	"| /ops-footer refresh | Not in agy. The status line starts its own refresh runs of the quota and health readings |",
	"| /ops-footer settings | Not in agy. The status line reads the Pi footer settings: ~/.pi/agent/ops-footer/settings.json, then ops-footer/settings.json of the Pi profile |",
	"| /ops-footer save | Not in agy. The status line has no session settings to save |",
	"| /ops-footer layout | Not in agy. The status line always uses the default layout v4 |",
	"| /ops-footer help | This table |",
].join("\n");

export async function run(command = "report") {
	if (command !== "report") return HELP + "\n";
	const { report } = await import(pathToFileURL(STATUSLINE).href);
	return report();
}

const entry = (() => { try { return realpathSync(process.argv[1] ?? ""); } catch { return ""; } })();
if (entry === SELF) {
	try { process.stdout.write(await run(process.argv[2])); }
	catch { process.stdout.write("agy ops-footer report: the status line script of the kit did not load.\n"); }
	process.exit(0);
}
