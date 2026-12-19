#!/usr/bin/env node
/**
 * The command /ste of Antigravity CLI (agy): the state of the Simplified English rules of tenantext in agy.
 *
 * In agy the rules are the always-on rule file <gemini>/config/rules/style.md, a link of the kit to
 * packages/agy/rules/style.md (scripts/kit_agy.py, RULES). agy loads each always-on rule file of that folder at the start
 * of a session. No hook and no setting of agy switches one rule file, so on and off print the manual step.
 *
 * Usage: node ste.mjs [status|on|off|rules|help] [--gemini DIR]
 * --gemini is the agy user folder, as in kit_agy.py (default ~/.gemini). The script prints text only and changes no file.
 * Exit 0, or 2 for a usage error.
 */
import { closeSync, constants, fstatSync, openSync, readFileSync, readlinkSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const SELF = realpathSync(fileURLToPath(import.meta.url));
// <kit>/packages/agy/skills/ste/scripts/ste.mjs
const KIT = resolve(dirname(SELF), "..", "..", "..", "..", "..");
const KIT_RULE = join(KIT, "packages", "agy", "rules", "style.md");
const NAME = "style.md";

/** The agy user folder: --gemini DIR with ~ expanded and made absolute, as kit_agy.py does; else ~/.gemini. */
export function geminiFolder(value, home = homedir()) {
	if (!value) return join(home, ".gemini");
	const expanded = value === "~" ? home : value.startsWith("~/") ? join(home, value.slice(2)) : value;
	return isAbsolute(expanded) ? resolve(expanded) : resolve(process.cwd(), expanded);
}

/** The place of the rule file: absent, a kit link, a link to another place, or a file of the user. */
export function rulePlace(rules, kitRule = KIT_RULE) {
	const path = join(rules, NAME);
	return inspectRule(path, kitRule, false).place;
}

function inspectRule(path, kitRule = KIT_RULE, includeUserText = true) {
	let target;
	try { target = readlinkSync(path); }
	catch (error) {
		if (error.code !== "EINVAL") return { place: { path, kind: "absent" } };
		return { place: { path, kind: "user-file" }, text: includeUserText ? readRule(path, constants.O_NOFOLLOW) : undefined };
	}
	const first = resolve(dirname(path), target);
	const kit = first === kitRule || first.startsWith(KIT + "/");
	// Read the captured target, not a possible replacement of the link. Let the OS resolve any ".." in it.
	const text = readRule(isAbsolute(target) ? target : dirname(path) + "/" + target);
	return { place: { path, kind: kit ? "kit-link" : "other-link", target, readable: text !== undefined }, text };
}

function readRule(path, extraFlags = 0) {
	try {
		const fd = openSync(path, constants.O_RDONLY | constants.O_NONBLOCK | extraFlags);
		try { return fstatSync(fd).isFile() ? readFileSync(fd, "utf8") : undefined; }
		finally { closeSync(fd); }
	} catch { return undefined; }
}

/** A path in single quotes for a shell command that the owner pastes. */
const quote = path => "'" + path.replace(/'/g, "'\\''") + "'";

const RUNNING = "A running agy session keeps the rules that it loaded until a new session starts.";
const INSTALL = "The next kit install (install.sh with the module agy, or scripts/kit_agy.py apply) sets the link again.";

function placeText(place) {
	if (place.kind === "absent") return "absent";
	if (place.kind === "user-file") return "a file of the user (not a link of the kit)";
	const broken = place.readable ? "" : " (broken: the target cannot be read)";
	return `${place.kind === "kit-link" ? "a link of the kit" : "a link to another place"} -> \`${place.target}\`${broken}`;
}

export function status(rules) {
	const { place, text } = inspectRule(join(rules, NAME));
	const loaded = place.kind !== "absent" && (place.kind === "user-file" || place.readable);
	const head = text?.match(/^---\n([\s\S]*?)\n---/);
	const mode = head?.[1].match(/^trigger:\s*(\S+)/m)?.[1];
	return [
		"| Item | Value |",
		"| --- | --- |",
		`| rules | ${loaded ? "on" : "off"} |`,
		`| rule file | \`${place.path}\`: ${placeText(place)} |`,
		`| trigger | ${loaded ? (mode ?? "none in the frontmatter") : "-"} |`,
		`| kit file | \`${KIT_RULE}\` |`,
		"",
		loaded
			? `agy loads this rule file at the start of each session${mode === "always_on" ? " (trigger always_on)" : ""}. ${RUNNING}`
			: `agy loads no Simplified English rules in a new session. ${INSTALL}`,
	].join("\n");
}

export function on(rules) {
	const place = rulePlace(rules);
	if (place.kind === "kit-link" && place.readable) return `The rules are on: \`${place.path}\` is the link of the kit. Nothing to do.`;
	if (place.kind === "user-file" || (place.kind === "other-link" && place.readable)) {
		return `\`${place.path}\` is ${placeText(place)}. agy loads it as it is. The kit keeps a file or a link of the user and sets no link there.`;
	}
	return [
		"This command changes no file. To switch the rules on, do one of these steps:",
		"",
		`1. Run the kit install with the module agy. It sets the link \`${place.path}\` -> \`${KIT_RULE}\`.`,
		`2. Or set the link yourself: \`mkdir -p ${quote(dirname(place.path))} && ln -sfn ${quote(KIT_RULE)} ${quote(place.path)}\``,
		"",
		`The rules apply from the next agy session. ${RUNNING}`,
	].join("\n");
}

export function off(rules) {
	const place = rulePlace(rules);
	if (place.kind === "absent") return `The rules are off: \`${place.path}\` is absent. Nothing to do. ${INSTALL}`;
	if (place.kind !== "kit-link") {
		return `\`${place.path}\` is ${placeText(place)}. It is not the link of the kit, so this command gives no step for it.`;
	}
	return [
		"This command changes no file. To switch the rules off, remove the link of the kit:",
		"",
		`\`unlink ${quote(place.path)}\``,
		"",
		`The kit file \`${KIT_RULE}\` stays. ${INSTALL} ${RUNNING}`,
	].join("\n");
}

export function rulesText(rules) {
	const { place, text } = inspectRule(join(rules, NAME));
	if (text !== undefined) return text;
	let kit;
	try { kit = readFileSync(KIT_RULE, "utf8"); } catch { return `No rule file at \`${place.path}\` and no kit file at \`${KIT_RULE}\`.`; }
	return `No rule file is active at \`${place.path}\`. The kit file \`${KIT_RULE}\` holds:\n\n${kit}`;
}

export const HELP = [
	"| Command | Effect |",
	"| --- | --- |",
	"| /ste, /ste status | The state of the rule file style.md in the rules folder of agy |",
	"| /ste on, /ste off | The manual step that sets or removes the link style.md; the command changes no file |",
	"| /ste rules | Print the rule file |",
	"| /ste help | This table |",
	"",
	RUNNING,
].join("\n");

export function run(argv, home = homedir()) {
	const args = [...argv];
	let gemini;
	const at = args.indexOf("--gemini");
	if (at >= 0) {
		gemini = args[at + 1];
		if (!gemini) return { code: 2, text: "ste.mjs: --gemini needs a folder" };
		args.splice(at, 2);
	}
	const rules = join(geminiFolder(gemini, home), "config", "rules");
	const command = args[0] ?? "status";
	const text = command === "status" ? status(rules) : command === "on" ? on(rules) : command === "off" ? off(rules)
		: command === "rules" ? rulesText(rules) : HELP;
	return { code: 0, text };
}

const entry = (() => { try { return realpathSync(process.argv[1] ?? ""); } catch { return ""; } })();
if (entry === SELF) {
	const { code, text } = run(process.argv.slice(2));
	(code ? process.stderr : process.stdout).write(text.endsWith("\n") ? text : text + "\n");
	process.exitCode = code;
}
