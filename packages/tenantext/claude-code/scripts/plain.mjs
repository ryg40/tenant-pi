#!/usr/bin/env node
// Backs the /plain command. Prints Markdown for the model to relay verbatim.
import { RULES_BLOCK, RULES_VERSION, estimateTokensFromText } from "./rules.mjs";
import { lastInjectionPath, loadSettings, readJson, saveSettings, settingsPath } from "./settings.mjs";

const [cmd = "status"] = process.argv.slice(2);
const settings = loadSettings();

function status() {
	const last = readJson(lastInjectionPath());
	const lines = [
		"| Item | Value |",
		"| --- | --- |",
		`| rules default | ${settings.rules ? "on" : "off"} |`,
		`| rule block | v${RULES_VERSION}, ~${estimateTokensFromText(RULES_BLOCK)} tokens, injected at each start of a session or a subagent and after /clear, resume, compaction and a fork |`,
		`| last hook run, main session | ${last ? `${last.at}, source ${last.source}, ${last.injected ? "injected" : "skipped"}` : "none recorded"} |`,
		`| settings file | \`${settingsPath()}\` |`,
		"",
		"Context size by source: run the built-in `/context`. Cost: `/cost`.",
	];
	return lines.join("\n");
}

const HELP = [
	"| Command | Effect |",
	"| --- | --- |",
	"| /plain | Status |",
	"| /plain on, /plain off | Default for new sessions and subagents, and for the next resume, /clear, compaction or fork |",
	"| /plain rules | Print the rule block |",
	"| /plain help | This table |",
	"",
	"Rules already injected in this session stay in context until /clear.",
].join("\n");

switch (cmd) {
	case "status":
		console.log(status());
		break;
	case "on":
	case "off":
		saveSettings({ ...settings, rules: cmd === "on" });
		console.log(`tenantext rules default set to ${cmd}. Takes effect at the next start of a session or a subagent, resume, /clear, compaction or fork.`);
		break;
	case "rules":
		console.log(RULES_BLOCK);
		break;
	default:
		console.log(HELP);
}
