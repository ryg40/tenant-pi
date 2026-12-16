// The reply colors mod of the kit plugin: the line split of a reply (claude-code/hooks/reply-split.ts).
import assert from "node:assert/strict";
import { test } from "node:test";

import { MAX_LENGTH, MAX_NODES, nodesOf, splitReply } from "../claude-code/hooks/reply-split.ts";
import type { Part } from "../claude-code/hooks/reply-split.ts";

// The reply goes whole to the engine: `ok` false and the full text.
function fallsBack(text: string): void {
	const { ok, parts } = splitReply(text);
	assert.equal(ok, false, JSON.stringify(text));
	assert.equal(parts[0]?.kind === "markdown" && parts[0].text, text);
	assert.equal(parts.flatMap(part => part.lines).join("\n"), text);
}

// The kinds and the visible text of the parts, without blank lines.
function shape(parts: Part[]): [string, string][] {
	return parts.filter(part => part.kind !== "blank").map(part => {
		if (part.kind === "fence") return [part.kind, part.body.join("\n")];
		if (part.kind === "quote") return [part.kind, part.rows.map(row => row.map(span => span.text).join("")).join("\n")];
		if ("spans" in part) return [part.kind, part.spans.map(span => span.text).join("")];
		return [part.kind, ""];
	});
}

test("a fenced code block keeps its content as code", () => {
	const body = ["# not a heading", "a `tick` stays", "- not an item", "**not bold**", "| a | b |", "|---|---|"];
	for (const [open, close] of [["```text", "```"], ["~~~text", "~~~"], ["````", "````"]]) {
		const text = ["Intro", open, ...body, close, "## After"].join("\n");
		const { ok, parts } = splitReply(text);
		assert.equal(ok, true);
		assert.deepEqual(shape(parts), [["paragraph", "Intro"], ["fence", body.join("\n")], ["heading", "After"]]);
	}
	// A reply that streams in has an open fence: the rest of the text stays code.
	const open = splitReply(["```", "# still code", "x = `y`"].join("\n"));
	assert.deepEqual(open.parts.map(part => part.kind), ["fence"]);
});

test("finding 1: link syntax goes to the engine; the mod builds no link", () => {
	for (const text of ["[Guide](https://example.org/after\\_hours)", "See [manual](target).", "![diagram](x.png)", "[a]: https://example.org"]) {
		fallsBack(text);
	}
});

test("finding 2: indented code in a list, after a heading or in a quote goes to the engine", () => {
	for (const text of [
		"- Item\n\n      [Guide](https://example.org/example) and `literal`",
		"- Item\n\n      plain code",
		"# Heading\n    code",
		">     code",
		"    code",
		"Intro\n\n    code",
		"Text\n  indented text",
	]) fallsBack(text);
});

test("finding 3: the work is one pass over each line", () => {
	const plain = { steps: 0 };
	const brackets = { steps: 0 };
	assert.equal(splitReply("a".repeat(MAX_LENGTH), plain).ok, true);
	assert.equal(splitReply("[".repeat(MAX_LENGTH), brackets).ok, true);
	assert.ok(brackets.steps <= plain.steps * 2, `${brackets.steps} steps against ${plain.steps}`);
	assert.ok(plain.steps <= MAX_LENGTH * 4);
	for (const mark of ["*", "`", "<", "&", "_", "]"]) {
		const work = { steps: 0 };
		splitReply(`x ${mark}`.repeat(MAX_LENGTH / 3), work);
		assert.ok(work.steps <= MAX_LENGTH * 4, `${mark}: ${work.steps} steps`);
	}
});

test("finding 4: an indented, tab-indented or spaced fence line goes to the engine", () => {
	for (const text of [
		"```text\n\t```\n# literal\n```",
		"  ```text\n    ```\n# literal\n  ```",
		"```\n    ```\n# literal\n```",
		"```\n  ```\n```",
		"```\n```  \n```",
		"- a\n  ```\n  x\n  ```",
	]) fallsBack(text);
});

test("finding 5: setext headings, escapes, HTML, underscores and entities go to the engine", () => {
	for (const text of [
		"Release **status**\n---",
		"Title\n===",
		"One *see \\* now*.",
		"<pre>\n**literal**\n</pre>",
		"a _x_ b",
		"a __x__ b",
		"_(a)_",
		"Fish &amp; chips.",
		"~~gone~~",
		"a*b*c",
		"***both***",
		"*open only",
		"Start `one\n**two**` end",
		"| a | b |\n|---|---|\n| 1 | 2 |",
		"* * *",
		"+ plus item",
		"1) paren item",
		"1. one\n1. one again",
		"- [ ] task",
		"a\tb",
	]) fallsBack(text);
});

test("input that it cannot parse comes back as the full text", () => {
	for (const text of ["a\u0007bell", "line\r\nend", "c1\u0085next", "c1\u009bcsi", "x".repeat(MAX_LENGTH + 1)]) fallsBack(text);
});

test("lists nest at the text column of the parent and keep their text", () => {
	const text = ["- **Outer**", "  - `inner`", "    continuation", "1. one", "   - under one", "2. two"].join("\n");
	const { ok, parts } = splitReply(text);
	assert.equal(ok, true);
	assert.deepEqual(shape(parts), [
		["item", "Outer"], ["item", "inner"], ["paragraph", "continuation"], ["item", "one"], ["item", "under one"], ["item", "two"],
	]);
	// A nested mark that does not sit at the text column of its parent goes to the engine.
	fallsBack("1. one\n  - two spaces");
});

test("the mod draws the four-space context bullets of a report", () => {
	const actions = `---

## Owner

- **[A]** *Before any E2 run:* Decide: The accounts, the inputs and the cost cap.
    - **E2** is the second live test of the editor, with real accounts and real cost.
    - Your answer lets the agent start the first E2 run.

## Agent

- **[AA]** Start one fix worker in a new topic worktree and a reviewer after it.
    - Read the log.
- Notes
    - Other details.`;
	const table = "| Check | Result |\n| --- | --- |\n| Build | Passed |\n";
	for (const top of ["The editor is ready for a second test.\n", table]) {
		const text = `${top}\n${actions}`;
		const { ok, parts } = splitReply(text);
		assert.equal(ok, true);
		assert.equal(parts.flatMap(part => part.lines).join("\n"), text);
		if (top === table) {
			assert.equal(parts[0]?.kind === "markdown" && parts[0].text, top);
			assert.equal(parts[1]?.kind, "rule");
		}
		const bullets = parts.filter(part => part.kind === "item" && part.context);
		assert.deepEqual(bullets.map(part => part.kind === "item" && [part.context, part.indent.length]), [
			["action", 6], ["action", 6], ["action", 7], ["list", 4],
		]);
		assert.ok(bullets[0]?.kind === "item" && bullets[0].spans[0]?.bold);
	}
	for (const [row, style] of [
		["- **[a]** Owner decides, after the test: Choose.", "action"],
		["- **[B]** Read the log.", "action"],
		["- **[a]** Owner:note", "list"],
		["- **[A]** *Example only*", "list"],
	]) {
		const bullet = splitReply(row + "\n    - More detail.").parts.find(part => part.kind === "item" && part.context);
		assert.equal(bullet?.kind === "item" && bullet.context, style, row);
	}
	fallsBack(`${table}\n---\n\n## Next\n\n- Notes\n    - https://example.org/check`);
	fallsBack(`${table}\n${actions}\n\n${table}`);
	fallsBack(`${table}\n~~~markdown\n\n${actions}`);
});

test("finding 9: a bare URL stays plain text", () => {
	const url = "https://git.example.org/team/project/actions/runs/812";
	const { ok, parts } = splitReply(`See ${url} now.`);
	assert.equal(ok, true);
	assert.deepEqual(parts[0]?.kind === "paragraph" && parts[0].spans, [{ kind: "text", text: `See ${url} now.` }]);
});

test("a _ inside a word or a bare URL stays plain text", () => {
	const text = "A snake_case name, β_γ_δ and http://127.0.0.1:6790/v/example_artifact_slug here.";
	const { ok, parts } = splitReply(text);
	assert.equal(ok, true);
	assert.deepEqual(shape(parts), [["paragraph", text]]);
});

test("round 7, point 8: the sample report keeps the colored path; its fence follows an empty line below a numbered item", () => {
	const text = [
		"The footer fix is merged and pushed: `main` is at `1a2b3c4` on origin, and the package tests pass on it (412 pass, 0 fail). The macOS check of the tag failed, so the release waits.",
		"",
		"> **Warning:** The tag `v1.4.2` is public, and its macOS check failed.",
		"",
		"## Done",
		"",
		"1. **Footer date** - The footer shows the reset date again: the date field has a default now (`9f8e7d6`).",
		"2. **Merge** - `topic/footer-date` is in `main` at `1a2b3c4`, and `main` is pushed.",
		"",
		"## Failed",
		"",
		"3. **macOS check of the tag** - `npm test` ends with exit 1. https://git.example.org/team/project/actions/runs/812",
		"",
		"```text",
		"footer.test.ts: the reset date is empty",
		"fail 1",
		"```",
		"",
		"## Not verified",
		"",
		"4. **Real terminal** - The tests draw the footer into a buffer, not onto a screen.",
		"",
		"---",
		"",
		"## Owner",
		"",
		"- **[A]** Decide: Make the release entry now, or hold the release.",
		"- **[B]** Do: Start the protected macOS runner again.",
		"",
		"## Agent",
		"",
		"- **[C]** Read the log of the failed macOS check and find the cause.",
		"- **[D]** *After the cause is known:* Fix the test and run the macOS check again.",
	].join("\n");
	const { ok, parts } = splitReply(text);
	assert.equal(ok, true);
	assert.deepEqual(parts.filter(part => part.kind !== "blank").map(part => part.kind), [
		"paragraph", "quote", "heading", "item", "item", "heading", "item", "fence", "heading", "item", "rule",
		"heading", "item", "item", "heading", "item", "item",
	]);
});

test("the parts of a kit report keep each line and give quotes and rules their own parts", () => {
	const text = [
		"The fix is merged: `main` is at `1a2b3c4`.",
		"",
		"> **Warning:** The tag `v1.4.2` is public.",
		"",
		"## ✓ Done",
		"",
		"1. **Footer date** - the date field has a default (`9f8e7d6`).",
		"",
		"## ✗ Failed",
		"",
		"```text",
		"fail 1",
		"```",
		"",
		"## ? Not verified",
		"",
		"---",
		"",
		"## » Running",
		"",
		"## ! Blocked",
		"",
		"- **[D]** *After the cause is known:* Fix the test.",
	].join("\n");
	const { ok, parts } = splitReply(text);
	assert.equal(ok, true);
	assert.equal(parts.flatMap(part => part.lines).join("\n"), text);
	assert.deepEqual(shape(parts), [
		["paragraph", "The fix is merged: main is at 1a2b3c4."],
		["quote", "Warning: The tag v1.4.2 is public."],
		["heading", "✓ Done"],
		["item", "Footer date - the date field has a default (9f8e7d6)."],
		["heading", "✗ Failed"],
		["fence", "fail 1"],
		["heading", "? Not verified"],
		["rule", ""],
		["heading", "» Running"],
		["heading", "! Blocked"],
		["item", "[D] After the cause is known: Fix the test."],
	]);
	const action = parts.at(-1);
	assert.deepEqual(action?.kind === "item" && action.spans, [
		{ kind: "text", text: "[D]", bold: true },
		{ kind: "text", text: " " },
		{ kind: "text", text: "After the cause is known:", italic: true },
		{ kind: "text", text: " Fix the test." },
	]);
});

test("round 7, point 1: a fence with a tag other than text goes to the engine; a text fence keeps its tag out of the body", () => {
	for (const text of ["```unknown\ncontent\n```", "```js\nconst x = 1;\n```", "~~~js\nconst y = 2;\n~~~", "```text extra\nx\n```", "```js title\nx\n```"]) {
		fallsBack(text);
	}
	for (const text of ["```text\nplain\n```", "```\nplain\n```"]) {
		const { ok, parts } = splitReply(text);
		assert.equal(ok, true);
		assert.deepEqual(shape(parts), [["fence", "plain"]]);
	}
});

test("round 7, point 2: nested ordered, wide, star, lazy and loose lists go to the engine", () => {
	for (const text of [
		"1. Outer\n   1. Inner\n      1. Deep\n2. Sibling",
		"- A\n  2. B",
		"1.  Item\n2. Next",
		"-  Item",
		"* First\n* Second",
		"- First\n* Second",
		"- Item\nPlain next",
		"- Item\n  cont\nPlain next",
		"- A\n\n  B\n\n- C",
		"- A\n\n- B",
		"1. A\n\n2. B",
		"- A\n\n  B",
	]) fallsBack(text);
	const { ok, parts } = splitReply("- A\n  more\n\nAfter the list");
	assert.equal(ok, true);
	assert.deepEqual(shape(parts), [["item", "A"], ["paragraph", "more"], ["paragraph", "After the list"]]);
});

test("round 7, point 3: a line below a quote and an empty quote line go to the engine", () => {
	for (const text of ["> First\n>\nOutside", "> First\n>\n> Second", "> Start\n#NoSpace", "> Start\n2. Not a new list", "> Start\nlazy", "> A\n> "]) {
		fallsBack(text);
	}
	const { ok, parts } = splitReply("> Line one\n> Line two\n\nOutside");
	assert.equal(ok, true);
	assert.deepEqual(shape(parts), [["quote", "Line one\nLine two"], ["paragraph", "Outside"]]);
});

test("round 7, point 4: a line of other white space goes to the engine", () => {
	for (const text of ["First\n\u00a0\nSecond", "First\n \u2003 \nSecond", "```text\n\u00a0\n```", "```text\n\tX\nA\tB\n```"]) fallsBack(text);
	// Inline code loses one ASCII space at each side only when it holds another character, also U+00A0.
	const { parts } = splitReply("This is ` \u00a0 ` okay.");
	assert.deepEqual(parts[0]?.kind === "paragraph" && parts[0].spans.map(span => span.text), ["This is ", "\u00a0", " okay."]);
	assert.equal(splitReply("First\n   \nSecond").ok, true);
});

test("round 7, point 5: a level 1 heading and a heading with text below it go to the engine", () => {
	for (const text of ["# One", "## Top\ntext next", "## Top\n- item", "## A\n## B"]) fallsBack(text);
	const { ok, parts } = splitReply("## Two\n\ntext\n\n###### Six");
	assert.equal(ok, true);
	assert.deepEqual(shape(parts), [["heading", "Two"], ["paragraph", "text"], ["heading", "Six"]]);
});

test("round 7, point 6: a reply that would draw more than MAX_NODES nodes goes to the engine", () => {
	const text = "x\n".repeat(29996) + "RowTail!";
	assert.ok(text.length <= MAX_LENGTH);
	fallsBack(text);
	const limit = "x\n".repeat(Math.floor((MAX_NODES - 4) / 3) - 1) + "x";
	const split = splitReply(limit);
	assert.equal(split.ok, true);
	assert.ok(nodesOf(split.parts) <= MAX_NODES);
});
