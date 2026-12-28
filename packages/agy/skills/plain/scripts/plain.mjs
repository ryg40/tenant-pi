#!/usr/bin/env node
/**
 * The command /plain of Antigravity CLI (agy): the state of the plain language rules of tenantext in agy.
 *
 * In agy the rules are the always-on rule file <gemini>/config/rules/style.md, a link of the kit to
 * packages/agy/rules/style.md (scripts/kit_agy.py, RULES). agy reads the rule files of that folder before each turn. "Off" is
 * a copy of style-off.md (trigger manual, no text) in place of the link: the installer keeps a file of the user, so the
 * choice survives an update, and scripts/kit_inventory.py accepts that exact file. on and off print the manual step.
 *
 * Usage: node plain.mjs [status|on|off|rules|help] [--gemini DIR]
 * --gemini is the agy user folder, as in kit_agy.py (default ~/.gemini). The script prints text only and changes no file.
 * Exit 0, or 2 for a usage error.
 */
import { closeSync, constants, fstatSync, openSync, readFileSync, readlinkSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const SELF = realpathSync(fileURLToPath(import.meta.url));
// <kit>/packages/agy/skills/plain/scripts/plain.mjs
const KIT = resolve(dirname(SELF), "..", "..", "..", "..", "..");
const KIT_RULE = join(KIT, "packages", "agy", "rules", "style.md");
const OFF_RULE = join(KIT, "packages", "agy", "skills", "plain", "style-off.md");
const NAME = "style.md";

/** The agy user folder: --gemini DIR with ~ expanded and made absolute, as kit_agy.py does; else ~/.gemini. */
export function geminiFolder(value, home = homedir()) {
	if (!value) return join(home, ".gemini");
	const expanded = value === "~" ? home : value.startsWith("~/") ? join(home, value.slice(2)) : value;
	return isAbsolute(expanded) ? resolve(expanded) : resolve(process.cwd(), expanded);
}

/** The place of the rule file (absent, a kit link, a link to another place, or a file of the user) and its text. */
function inspectRule(path) {
	let target;
	try { target = readlinkSync(path); }
	catch (error) {
		if (error.code !== "EINVAL") return { place: { path, kind: "absent" } };
		return { place: { path, kind: "user-file" }, text: readRule(path, constants.O_NOFOLLOW) };
	}
	const first = resolve(dirname(path), target);
	const kit = first.startsWith(KIT + "/");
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

const NEXT_TURN = "agy reads its rules before each turn, so a change counts from the next turn, also in a running session.";
const INSTALL = "The next kit install with the module agy sets the link again: `install.sh --upgrade <profile> --with agy,<your other modules>`. "
	+ "Name each module and AWS row that you use: the run removes the agy links and sandbox rules of a module that you leave out, and turns off an AWS row that you leave out.";

function kitFile(path) {
	try { return readFileSync(path, "utf8"); } catch { return undefined; }
}

/** The trigger and the text of a rule file; no trigger when the frontmatter is absent, and then agy drops the file. */
function parseRule(text) {
	const head = text?.match(/^---\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/);
	const trigger = head?.[1].match(/^trigger:[ \t]*(["']?)([\w-]+)\1[ \t]*(?:#.*)?\r?$/m)?.[2];
	return { trigger, body: head ? text.slice(head[0].length) : text };
}

/** What agy gets from the rule file: `on` only for the text of the kit with the trigger always_on. The off file is a regular
 * file, as in kit_inventory.py: a kit install can replace a link with the same text. */
function ruleState({ place, text }) {
	const kit = kitFile(KIT_RULE);
	const { trigger, body } = parseRule(text);
	const kitText = text !== undefined && kit !== undefined && body === parseRule(kit).body;
	return { trigger, kitText, on: kitText && trigger === "always_on", offFile: place.kind === "user-file" && text !== undefined && text === kitFile(OFF_RULE) };
}

function placeText(place) {
	if (place.kind === "absent") return "absent";
	if (place.kind === "user-file") return "a file of the user (not a link of the kit)";
	const broken = place.readable ? "" : " (broken: the target cannot be read)";
	return `${place.kind === "kit-link" ? "a link of the kit" : "a link to another place"} -> \`${place.target}\`${broken}`;
}

export function status(rules) {
	const { place, text } = inspectRule(join(rules, NAME));
	const state = ruleState({ place, text });
	const content = text === undefined ? "-" : state.kitText ? "the text of the kit" : state.offFile ? "the off file of /plain off" : "not the text of the kit";
	const meaning = state.on ? "agy puts the plain language rules into each turn."
		: state.offFile ? "The rules are off, and a kit install keeps them off. `/plain on` gives the steps back."
		: text === undefined && place.kind === "user-file" ? "The file cannot be read, so its state is not known."
		: text === undefined ? `agy gets no plain language rules. ${INSTALL}`
		: state.kitText ? "agy does not load the rules by itself: only the trigger `always_on` does that. `/plain on` gives the steps."
		: "This file does not hold the plain language rules of the kit. `/plain on` gives the steps.";
	return [
		"| Item | Value |",
		"| --- | --- |",
		`| rules | ${state.on ? "on" : "off"} |`,
		`| rule file | \`${place.path}\`: ${placeText(place)} |`,
		`| content | ${content} |`,
		`| trigger | ${text === undefined ? "-" : (state.trigger ?? "none in the frontmatter")} |`,
		`| kit file | \`${KIT_RULE}\` |`,
		"",
		`${meaning} ${NEXT_TURN}`,
	].join("\n");
}

export function on(rules) {
	const { place, text } = inspectRule(join(rules, NAME));
	const state = ruleState({ place, text });
	if (state.on) return `The rules are on: \`${place.path}\` is ${placeText(place)} with the text of the kit. Nothing to do.`;
	const link = `ln -s ${quote(KIT_RULE)} ${quote(place.path)}`;
	const lines = ["This command changes no file. To switch the rules on:", ""];
	if (place.kind === "absent") lines.push(`Set the link of the kit: \`mkdir -p ${quote(dirname(place.path))} && ${link}\``);
	else {
		// The user made this file or link, so the steps keep a copy unless it is the off file or a link of the kit.
		const own = !state.offFile && place.kind !== "kit-link";
		if (own) lines.push(`Warning: \`${place.path}\` is ${placeText(place)}. Step 1 moves it out of the way and deletes nothing.`, "");
		lines.push(
			own ? `1. Keep your own rule under another name: \`mv -n ${quote(place.path)} ${quote(place.path + ".own")}\``
				: `1. Remove the ${place.kind === "user-file" ? "off file" : "link"}: \`unlink ${quote(place.path)}\``,
			`2. Set the link of the kit: \`${link}\``,
		);
	}
	return [...lines, "", NEXT_TURN].join("\n");
}

export function off(rules) {
	const { place, text } = inspectRule(join(rules, NAME));
	const state = ruleState({ place, text });
	if (state.offFile) return `The rules are off: \`${place.path}\` holds the off file, and a kit install keeps it. Nothing to do.`;
	if (place.kind === "user-file" || place.kind === "other-link") {
		if (!state.kitText) return `\`${place.path}\` is ${placeText(place)}. It is not the link of the kit, so this command gives no step for it.`;
		return [
			`This command changes no file. \`${place.path}\` is ${placeText(place)} with the text of the kit. To switch the rules off, put the off file in its place:`,
			"",
			`1. Keep your own rule under another name: \`mv -n ${quote(place.path)} ${quote(place.path + ".own")}\``,
			`2. Then write the off file: \`cp -n ${quote(OFF_RULE)} ${quote(place.path)}\``,
			"",
			`A kit install keeps the off file, so the rules stay off. ${NEXT_TURN}`,
		].join("\n");
	}
	const copy = `cp ${quote(OFF_RULE)} ${quote(place.path)}`;
	if (place.kind === "absent") {
		return [
			`The rules are off: \`${place.path}\` is absent. ${INSTALL} To keep them off, write the off file:`,
			"",
			`\`mkdir -p ${quote(dirname(place.path))} && ${copy}\``,
		].join("\n");
	}
	return [
		"This command changes no file. To switch the rules off, replace the link of the kit with the off file:",
		"",
		`1. Remove the link: \`unlink ${quote(place.path)}\``,
		`2. Then write the off file: \`${copy}\``,
		"",
		"Warning: do step 1 first. A write through the link changes the file of the kit.",
		"",
		`A kit install keeps the off file, so the rules stay off. ${NEXT_TURN}`,
	].join("\n");
}

export function rulesText(rules) {
	const { place, text } = inspectRule(join(rules, NAME));
	if (ruleState({ place, text }).on) return text;
	const kit = kitFile(KIT_RULE);
	if (kit === undefined) return `The rules are not on at \`${place.path}\`, and there is no kit file at \`${KIT_RULE}\`.`;
	return `The rules are not on at \`${place.path}\`. The kit file \`${KIT_RULE}\` holds:\n\n${kit}`;
}

export const HELP = [
	"| Command | Effect |",
	"| --- | --- |",
	"| /plain, /plain status | On or off, read from the rule file style.md in the rules folder of agy |",
	"| /plain on, /plain off | The manual steps that set the link style.md, or replace it with the off file; the command changes no file |",
	"| /plain rules | Print the rules |",
	"| /plain help | This table |",
	"",
	NEXT_TURN,
].join("\n");

export function run(argv, home = homedir()) {
	const args = [...argv];
	let gemini;
	const at = args.indexOf("--gemini");
	if (at >= 0) {
		gemini = args[at + 1];
		if (!gemini) return { code: 2, text: "plain.mjs: --gemini needs a folder" };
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
