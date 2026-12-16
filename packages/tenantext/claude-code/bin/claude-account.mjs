#!/usr/bin/env node
/**
 * claude-account: log in Claude accounts and switch the live login of Claude Code between them.
 * See packages/tenantext/docs/claude-accounts.md. It prints no token, and no email unless `status --email` asks.
 */
import { AccountError, SLOTS, adopt, login, status, use } from "../scripts/claude-accounts.mjs";
import { meterState, setMeter } from "../scripts/quota-meters.mjs";

const HELP = `Usage: claude-account <command> [slot]

  adopt <slot>      Save the live Claude login into the slot and mark it active.
  login <slot>      Sign in privately. For the live slot, also update the live login.
  use <slot>        Switch the live login, then enable its meter.
  activate <slot>   Enable this meter only. No login change.
  deactivate <slot> Hide this meter and stop its quota polls. No login change.
  status [--email]  Show logins, plans, token states and meter preferences.
  help              Show this help.

Slots: ${SLOTS.join(", ")}. A running Claude Code session can keep the old login until it reads the file again.`;

const when = ms => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");
const [command = "status", ...args] = process.argv.slice(2);
function meterError(slot) {
	return new AccountError(`Check ownership, permissions and JSON in ~/.local/state/tenant-pi/quota-meters/claude-${slot}.json. The meter preference did not change.`);
}
function changeMeter(slot, enabled) {
	try { setMeter("claude", slot, enabled); } catch { throw meterError(slot); }
	console.log(`Claude ${slot} meter ${enabled ? "enabled. Readings require a configured slot" : "disabled"}.`);
}

try {
	if (["use", "login", "adopt", "activate", "deactivate"].includes(command) && !SLOTS.includes(args[0])) {
		throw new AccountError("Use slot 1, 2 or 3. See claude-account help.");
	} else if ((command === "activate" || command === "deactivate") && args.length === 1) {
		changeMeter(args[0], command === "activate");
	} else if (command === "adopt" && args.length === 1) {
		const { slot } = adopt(args[0]);
		console.log(`The live login is saved in slot ${slot}. Slot ${slot} is active.`);
	} else if (command === "login" && args.length === 1) {
		const { slot, status: code } = login(args[0]);
		if (code === 0) console.log(`Slot ${slot} has a login. Switch to it with: claude-account use ${slot}`);
		else { console.error(`claude auth login ended with exit ${code}. Slot ${slot} may have no login.`); process.exitCode = code || 1; }
	} else if (command === "use" && args.length === 1) {
		const { slot, changed } = use(args[0]);
		console.log(changed ? `Slot ${slot} is the live login now. Start a new Claude Code session to use it.` : `Slot ${slot} is already the live login. Its saved copy is up to date.`);
		try { changeMeter(slot, true); }
		catch (error) {
			console.error(`Slot ${slot} is live, but enabling its meter failed. ${error.message}`);
			process.exitCode = 3;
		}
	} else if (command === "status" && (args.length === 0 || (args.length === 1 && args[0] === "--email"))) {
		const report = status({ email: args[0] === "--email" });
		if (report.recovery) console.log(report.recovery);
		else if (!report.store) console.log("No account store. Start with: claude-account adopt 1");
		for (const s of report.slots) {
			const token = s.token === "none" ? "no token" : `token ${s.token}${s.expiresAt ? ` (expires ${when(s.expiresAt)})` : ""}`;
			console.log(`slot ${s.slot}${s.active ? " (active)" : ""}: ${s.login ? `login, plan ${s.plan ?? "unknown"}, ${token}` : "no login"}, meter ${meterState("claude", s.slot)}${s.email ? `, ${s.email}` : ""}`);
			if (s.unshared.length) console.log(`  not shared (real in slot and in ~/.claude): ${s.unshared.join(", ")}`);
		}
		if (!report.recovery && !report.liveSaved) console.log("The live login is saved in no slot. Save it with: claude-account adopt <slot>");
	} else if ((command === "help" || command === "--help") && !args.length) {
		console.log(HELP);
	} else {
		console.error(HELP);
		process.exitCode = 2;
	}
} catch (error) {
	console.error(error instanceof AccountError ? error.message : `claude-account failed: ${error?.code ?? "error"}. Nothing more was changed.`);
	process.exitCode = error.partial ? 3 : 2;
}
