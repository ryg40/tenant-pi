// /plain off keeps rules/style.md away from agy, and /plain on brings it back.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, readlinkSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { run } from "../skills/plain/scripts/plain.mjs";

const KIT_RULE = fileURLToPath(new URL("../rules/style.md", import.meta.url));
const OFF_RULE = fileURLToPath(new URL("../skills/plain/style-off.md", import.meta.url));

// The commands that the text gives in inline code, in their order. No shell runs them: a word is plain text and single quotes,
// with \' for an apostrophe, and another form fails. A && in quotes is a part of a path.
const WORD = String.raw`(?:'[^']*'|\\'|[\w./-])+`;
const chain = line => line.replace(/('[^']*'|\\')| && /g, (_, word) => word ?? "\0").split("\0");
const follow = text => [...text.matchAll(/`((?:unlink|cp|ln|mv|mkdir) [^`]*)`/g)].flatMap(([, line]) => chain(line)).forEach(command => {
	assert.match(command, new RegExp(`^${WORD}(?: ${WORD})*$`));
	const [program, ...args] = command.match(new RegExp(WORD, "g")).map(word => word.replace(/'([^']*)'|\\'/g, (_, quoted) => quoted ?? "'"));
	execFileSync(program, args);
});
// agy drops a rule file without a valid trigger, and gives no message.
const trigger = path => readFileSync(path, "utf8").match(/^---\n(?:.*\n)*?trigger: (\S+)\n(?:.*\n)*?---\n/)?.[1];

test("agy loads the style rule on each turn, and the printed steps of /plain switch it off and on again", t => {
	const gemini = mkdtempSync(join(tmpdir(), "agy-plain's && -"));
	t.after(() => rmSync(gemini, { recursive: true, force: true }));
	const rule = join(gemini, "config", "rules", "style.md");
	mkdirSync(join(gemini, "config", "rules"), { recursive: true });
	symlinkSync(KIT_RULE, rule);
	const kit = readFileSync(KIT_RULE, "utf8");
	const plain = command => run([command, "--gemini", gemini]).text;

	assert.equal(trigger(rule), "always_on");
	follow(plain("off"));
	assert.equal(trigger(rule), "manual");
	assert.ok(!readFileSync(rule, "utf8").includes("## Output language"));
	assert.equal(readFileSync(KIT_RULE, "utf8"), kit);
	follow(plain("on"));
	assert.equal(trigger(rule), "always_on");
});

test("/plain on and off move a link of the user aside and leave its target alone", t => {
	const gemini = mkdtempSync(join(tmpdir(), "agy-plain-own-"));
	t.after(() => rmSync(gemini, { recursive: true, force: true }));
	const rule = join(gemini, "config", "rules", "style.md");
	mkdirSync(join(gemini, "config", "rules"), { recursive: true });
	for (const [command, source, result] of [["off", KIT_RULE, "manual"], ["on", OFF_RULE, "always_on"]]) {
		const own = join(gemini, `${command}.md`);
		const text = readFileSync(source, "utf8");
		writeFileSync(own, text);
		symlinkSync(own, rule);
		follow(run([command, "--gemini", gemini]).text);
		assert.equal(trigger(rule), result);
		assert.equal(readlinkSync(`${rule}.own`), own);
		assert.equal(readFileSync(own, "utf8"), text);
		rmSync(rule);
		rmSync(`${rule}.own`);
	}
});
