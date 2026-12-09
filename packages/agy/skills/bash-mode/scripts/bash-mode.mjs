#!/usr/bin/env node
/**
 * The command /bash-mode of Antigravity CLI (agy): the switch of bash-mode for this conversation.
 *
 * Usage: node bash-mode.mjs [status|on|off|help]
 * The conversation is ANTIGRAVITY_CONVERSATION_ID, which agy sets in the environment of run_command. The state is
 * one file for each conversation in agyStateDir() of packages/tenantext/claude-code/scripts/bash-mode-rules.mjs;
 * the PreToolUse hook packages/agy/hooks/bash-mode.mjs reads it. Exit 0, or 2 without a conversation id.
 */
import { realpathSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

// <kit>/packages/agy/skills/bash-mode/scripts/bash-mode.mjs
const KIT = resolve(dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "..", "..", "..", "..");
const { agyStateDir, isOn, setOn, statusText, validSessionId } = await import(
	pathToFileURL(resolve(KIT, "packages", "tenantext", "claude-code", "scripts", "bash-mode-rules.mjs")).href);

const HELP = [
	"| Command | Effect |",
	"| --- | --- |",
	"| /bash-mode | Status of this conversation |",
	"| /bash-mode on | The kit hook denies the built-in file, search and web tools; read_file reads images only |",
	"| /bash-mode off | All tools back |",
	"",
	"agy keeps declaring the tools to the model; the hook bash-mode of the kit (hooks.json key tenant-kit) denies each call.",
].join("\n");

const word = process.argv[2] ?? "status";
const id = process.env.ANTIGRAVITY_CONVERSATION_ID;
if (!["status", "on", "off"].includes(word)) {
	console.log(HELP);
} else if (!validSessionId(id)) {
	console.log("bash-mode: no conversation id (ANTIGRAVITY_CONVERSATION_ID is not set). Nothing changed.");
	process.exitCode = 2;
} else {
	const dir = agyStateDir();
	try {
		if (word !== "status") setOn(dir, id, word === "on");
		console.log(statusText("agy", isOn(dir, id), id));
	} catch (error) {
		console.log(`bash-mode: the state file was not written (${error?.message || error}). Nothing changed.`);
		process.exitCode = 1;
	}
}
