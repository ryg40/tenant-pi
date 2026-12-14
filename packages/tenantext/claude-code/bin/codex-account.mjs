#!/usr/bin/env node
import { meterState, setMeter } from "../scripts/quota-meters.mjs";

const HELP = `Usage: codex-account <command> [slot]

  activate <slot>    Enable this meter. The profile must supply a quota source.
  use <slot>         Same as activate. No login, model or routing changes.
  deactivate <slot>  Hide this meter and stop its quota polls.
  status             Show meter preferences, not login or quota status.
  help               Show this help.

Slots: 1, 2, 3. Changes apply on the next meter refresh.`;

const [command = "status", ...args] = process.argv.slice(2);
const slots = ["1", "2", "3"];
if (command === "status" && !args.length) {
	for (const slot of slots) console.log(`Codex ${slot}: meter ${meterState("codex", slot)}`);
	console.log("Preferences only. Default follows the profile. Invalid means hidden. Check ~/.local/state/tenant-pi/quota-meters/.");
} else if (["activate", "use", "deactivate"].includes(command) && args.length === 1 && slots.includes(args[0])) {
	const enabled = command !== "deactivate";
	try {
		setMeter("codex", args[0], enabled);
		console.log(`Codex ${args[0]} meter ${enabled ? "enabled. Readings require a configured source" : "disabled"}. No login or model change.`);
	} catch {
		console.error(`Cannot save the meter. Check ownership, permissions and JSON in ~/.local/state/tenant-pi/quota-meters/codex-${args[0]}.json.`);
		process.exitCode = 2;
	}
} else if (["help", "--help"].includes(command) && !args.length) {
	console.log(HELP);
} else {
	console.error(HELP);
	process.exitCode = 2;
}
