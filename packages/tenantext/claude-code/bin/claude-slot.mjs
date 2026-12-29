#!/usr/bin/env node
/**
 * The checks and the mirror of claude1, claude2 and claude3. `claude-slot.sh` runs it and then starts `claude` with `exec`.
 * See packages/tenantext/docs/claude-accounts.md.
 *
 * Usage: node claude-slot.mjs <name> <slot>
 *
 * It makes every check first. On a refusal it writes a message to stderr, exits with 1 and changes no file. Then:
 * - for the active slot it prints `live`: the caller starts plain `claude` with no CLAUDE_CONFIG_DIR;
 * - for another slot it links each entry of ~/.claude into the slot folder, writes <slot folder>/.claude.json and
 *   prints the slot folder: the caller starts `claude` with CLAUDE_CONFIG_DIR=<slot folder>.
 *
 * The launcher always uses ~/.claude and ~/.claude.json as the live files. A CLAUDE_CONFIG_DIR of the caller does
 * not apply: the active command removes it.
 */
import { existsSync, lstatSync, readdirSync, readFileSync, readlinkSync, realpathSync, renameSync, rmSync, statSync, symlinkSync } from "node:fs";
import { join, relative } from "node:path";
import { accountsRoot, checkHome, checkPending, isSlot, isSlotOwnEntry, liveLogin, readState, SLOTS, sameAccount, sameToken, slotDir, slotLogin, withAccountLock, writeAtomic } from "../scripts/claude-accounts.mjs";

class Refusal extends Error {}

const [name = "claude-slot", slot] = process.argv.slice(2);
const SWITCH = "Nothing was changed. Check the accounts with: claude-account status. Finish or redo the switch with: claude-account use <slot>.";
const record = value => value !== null && typeof value === "object" && !Array.isArray(value) ? value : undefined;

/** A JSON file that must exist and parse. */
function readJson(path, label) {
	let text;
	try { text = readFileSync(path, "utf8"); } catch { throw new Refusal(`${label} is missing or cannot be read. ${SWITCH}`); }
	try { return JSON.parse(text); } catch { throw new Refusal(`${label} does not parse. ${SWITCH}`); }
}
const realPath = path => { try { return realpathSync(path); } catch { return undefined; } };

const LAUNCHER_NAMES = SLOTS.map(s => `claude${s}`);

/** Every check of the launcher. Returns what to start. Writes nothing. */
function check() {
	if (!isSlot(slot)) throw new Refusal(`usage: ${LAUNCHER_NAMES.join("|")} [claude arguments]`);
	const home = process.env.HOME;
	if (!home) throw new Refusal("HOME is not set.");
	const env = { ...process.env };
	delete env.CLAUDE_CONFIG_DIR;
	const root = accountsRoot(env, home);
	checkHome(env, home);
	checkPending(root);
	const main = join(home, ".claude");
	const liveCredentials = join(main, ".credentials.json"), liveClaudeJson = join(home, ".claude.json");

	// The state file names the active slot.
	readJson(join(root, "state.json"), "The state.json of the account store");
	const state = readState(root);
	if (!state) throw new Refusal(`The state.json of the account store names no slot (${SLOTS.join(", ")}). ${SWITCH}`);
	const active = state.active;

	// Never follow a slot credential link, even if the Keychain currently takes precedence.
	const dir = slotDir(root, slot);
	const credentials = join(dir, ".credentials.json");
	const stat = lstatSync(credentials, { throwIfNoEntry: false });
	if (stat && (!stat.isFile() || realPath(credentials) === realPath(liveCredentials)))
		throw new Refusal(`Check the .credentials.json of slot ${slot}. It must be a regular file separate from the live file. ${SWITCH}`);
	const labels = { [liveClaudeJson]: "~/.claude.json", [liveCredentials]: "~/.claude/.credentials.json" };
	const read = path => readJson(path, labels[path] ?? `The store file ${relative(root, path)}`);
	const liveMain = realPath(main);
	if (liveMain && SLOTS.some(s => realPath(slotDir(root, s)) === liveMain)) throw new Refusal(`~/.claude is a slot folder of the account store. ${SWITCH}`);
	const requested = slotLogin(root, slot, path => existsSync(path) ? read(path) : undefined);
	if (typeof requested.oauth?.refreshToken !== "string") throw new Refusal(`slot ${slot} has no login. Run: claude-account login ${slot}`);
	const live = liveLogin(env, home, read);
	if (!live.oauth) throw new Refusal(`The live Claude login has no claudeAiOauth. ${SWITCH}`);
	if (!live.account) throw new Refusal(`~/.claude.json has no oauthAccount. ${SWITCH}`);
	const activeLogin = slot === active ? requested : slotLogin(root, active, read);
	if (!sameAccount(live, activeLogin)) throw new Refusal(`The live login is not the account of the active slot ${active} in state.json. ${SWITCH}`);
	for (const other of SLOTS) {
		if (other === active) continue;
		const otherOauth = (other === slot ? requested : slotLogin(root, other, path => existsSync(path) ? read(path) : undefined)).oauth;
		if (sameToken(live.oauth, otherOauth))
			throw new Refusal(`The live credentials hold the login of slot ${other}, but state.json names slot ${active}. A switch stopped before its end. ${SWITCH}`);
	}

	if (slot === active) return { live: true };

	// The mirror: a real slot folder, and both .claude.json files parse.
	const dirStat = lstatSync(dir);
	if (dirStat.isSymbolicLink() || !dirStat.isDirectory()) throw new Refusal(`The folder of slot ${slot} is not a real folder of the account store. Nothing was changed.`);
	let mainIsDir = false;
	try { mainIsDir = statSync(main).isDirectory(); } catch { /* Missing: refused below. */ }
	if (!mainIsDir) throw new Refusal("~/.claude is not a folder. Nothing was changed.");
	const mainJson = record(readJson(liveClaudeJson, "~/.claude.json"));
	if (!mainJson) throw new Refusal("~/.claude.json holds no JSON object. Nothing was changed.");
	const slotJson = record(readJson(join(dir, ".claude.json"), `The .claude.json of slot ${slot}`));
	if (!record(slotJson?.oauthAccount)) throw new Refusal(`The .claude.json of slot ${slot} has no oauthAccount. Nothing was changed. Run: claude-account login ${slot}`);
	return { live: false, dir, main, mainJson, slotJson };
}

/**
 * `projects` of the new slot copy: that of ~/.claude.json, plus each folder trust that the slot copy holds. Such a trust
 * is the answer of the user in a pane of this account, which ~/.claude.json does not know, or an earlier copy from
 * ~/.claude.json. The two look the same, so a trust that the user takes back in ~/.claude.json stays here.
 */
function projectsWithTrust(mainProjects, slotProjects) {
	const trusted = Object.entries(record(slotProjects) ?? {}).filter(([, entry]) => record(entry)?.hasTrustDialogAccepted === true);
	if (!trusted.length) return mainProjects;
	const projects = record(mainProjects) ?? {};
	// Object.fromEntries makes an own key of each path, also of `__proto__`.
	return { ...projects, ...Object.fromEntries(trusted.map(([path]) =>
		[path, { ...(Object.hasOwn(projects, path) ? record(projects[path]) : undefined), hasTrustDialogAccepted: true }])) };
}

/** Link each shared entry of ~/.claude into the slot folder, remove the dead links into ~/.claude, write .claude.json. */
function mirror({ dir, main, mainJson, slotJson }) {
	for (const entry of readdirSync(main)) {
		if (isSlotOwnEntry(entry)) continue;
		const src = join(main, entry), dst = join(dir, entry);
		let stat;
		try { stat = lstatSync(dst); } catch { /* No entry: link it. */ }
		if (stat && !stat.isSymbolicLink()) { console.error(`${name}: ${dst} is a real file, not a link to ${src}. It is not shared.`); continue; }
		if (stat && readlinkSync(dst) === src) continue;
		// A new link under a temp name, then a rename: the entry is never missing.
		const temporary = `${dst}.${process.pid}.link.tmp`;
		rmSync(temporary, { force: true });
		symlinkSync(src, temporary);
		renameSync(temporary, dst);
	}
	for (const entry of readdirSync(dir)) {
		const dst = join(dir, entry);
		if (!lstatSync(dst).isSymbolicLink() || existsSync(dst)) continue;
		if (readlinkSync(dst).startsWith(`${main}/`)) rmSync(dst, { force: true });
	}
	const next = { ...slotJson, ...mainJson, oauthAccount: slotJson.oauthAccount };
	if (Object.hasOwn(mainJson, "projects")) next.projects = projectsWithTrust(mainJson.projects, slotJson.projects);
	writeAtomic(join(dir, ".claude.json"), next);
}

try {
	if (!process.env.HOME) throw new Refusal("HOME is not set.");
	withAccountLock(process.env.HOME, () => {
		const decision = check();
		if (decision.live) process.stdout.write("live\n");
		else { mirror(decision); process.stdout.write(`${decision.dir}\n`); }
	});
} catch (error) {
	console.error(error instanceof Refusal ? `${name}: ${error.message}` : `${name}: ${error.message}. The start stopped.`);
	process.exitCode = 1;
}
