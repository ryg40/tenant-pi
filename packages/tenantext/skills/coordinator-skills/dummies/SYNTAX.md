# The report syntax, for programs

This file is for programs that read a dummies report, and for their authors. A session that writes a report does not need it: `COMPACT.md` and `DETAILED.md` hold each rule for the writer. The kit has two readers: report.ts of the next-prompt extension, and the Travelr job of servr.

## Compact report syntax 2

This is the chat contract of the report and outcome. The log `DUMMIES.md` keeps its own schema in `LOG.md`.

Compatibility: syntax 2 replaces syntax 1. Programs reject legacy uppercase-subject reports and mixed forms as ambiguous; they use no fallback. Historical chat and log entries stay unchanged. No action label is converted into an item number. An older reader calls a report with `context` lines ambiguous.

A program reads only the last assistant message of the session. It skips each line in a code fence and each line that starts with `>`: these are examples and quotes. Only a quote line that matches `^> \*\*Warning:\*\* ` outside a fence still counts as a warning. A fence line starts with three or more backticks or three or more tildes, after at most three spaces. The fence closes at the next line that holds only the same character, at least as many times, after at most three spaces and before spaces only; with no such line, the fence runs to the end of the message. The program skips both fence lines and every line between them.

Each pattern matches one whole line without its line end. A program removes no space from a line: a block line that ends with a space matches no pattern, so the report is ambiguous. A condition holds no colon, except in a time such as 08:45 (a colon between two digits), because the first other colon after the actor ends the condition.

```text
report   ^\*\*REPORT [1-9][0-9]*(?: \((?:[2-9]|[1-9][0-9]+) turns\))?\*\* \S(?:.*\S)?$
outcome  ^\*\*OUTCOME\*\* \S(?:.*\S)?$
item     ^- \*\*\[([1-9][0-9]*)\]\*\* (Done|Failed|Unverified|Running|Blocked|Proposal|Needs approval|Retired): \S(?:.*\S)?$
warning  ^\*\*Warning:\*\* \S(?:.*\S)?$
next     ^\*\*Next:\*\*$
action   ^- \*\*\[([a-z]+)\]\*\* (Agent|Owner decides|Owner)(?:, ((?:[^:]|(?<=[0-9]):(?=[0-9]))+))?: (\S(?:.*\S)?)$
context  ^ {4}- (\S(?:.*\S)?)$
none     ^\*\*Next:\*\* None\. \S(?:.*\S)?$
```

- The block in order: one `report` or `outcome` line, the `item` lines, the `warning` lines, then one `next` line or one `none` line. Empty lines can separate these groups. An empty line holds nothing or spaces only.
- One or more `item` lines are required. One or more `action` lines follow the `next` line without an empty line between them.
- A `context` line follows an `action` line or another `context` line of that action directly. A reader keeps all captured texts in order in the optional list `context` of the action. With no bullets, the field is absent. A program shows at most the first two. The label, actor, condition and text stay the same.
- The block ends at the first empty line after its last `action`, `context` or `none` line, or at the end of the message. A bullet with the `context` pattern separated from its action by empty lines makes the report ambiguous. A wrong indent or a bullet without an action matches no pattern in the block. A warning in the prose after the block still counts.
- The unsafe character rule covers the bullets. They neither select an action nor enter the draft.
- The first `action` line of each actor group is the recommendation: the first `Owner` or `Owner decides` line, and the first `Agent` line. The order of the groups is a rule for the writer: a program accepts the `Agent` lines before or after the owner lines. The capture groups of an `action` line give the action label, actor, optional condition and action text, not a subject reference.
- Validate both sequences independently: item numbers start at `1` and increase by one; action labels follow the base-26 order of `COMPACT.md` from `a`.
- Missing: no `report` or `outcome` line, or no `next` or `none` line after it.
- Ambiguous: multiple report/outcome lines; an unknown or out-of-order block line; no items; `next` without an action directly below it; a duplicate, skipped, reordered or wrong-case label in either sequence. Legacy and mixed forms are ambiguous: a message that also holds an action block of detailed report syntax 2 (below) is mixed.
- There is no maximum count of items or actions. The warning count is a style rule only.
- Missing, ambiguous and `none` reports give no suggestion. A program never guesses a subject link from position, label or prose.

### Next-prompt selection for the compact form

Independent labels carry no subject linkage. The next-prompt reader therefore suppresses its draft for the whole report when any of these appears:

- An `Owner` or `Owner decides` action, before or after the `Agent` actions.
- A condition on any action.
- A `Needs approval`, `Retired`, `Proposal` or `Blocked` item anywhere in the block.
- A warning line anywhere in the readable lines, also after the block: a line that starts with `**Warning:**`, or a quote line that matches `^> \*\*Warning:\*\* `.
- An unsafe character anywhere in the block: a control character, the tab too; a format character (Unicode category `Cf`, which holds the zero-width, hidden and bidirectional controls); U+2028 or U+2029.

Otherwise the block holds only unconditional `Agent` actions, and only the first of them is eligible. `Done`, `Failed`, `Unverified` and `Running` are facts, not permission. The reader never promotes a later action when the first is ineligible. This rule intentionally hides safe actions beside unrelated approval or retired work rather than guessing their relation. Free text is not a machine-verifiable permission system. The draft says `Continue action <label>: <action text>` and remains subject to the normal safety and approval checks. Tab inserts only a draft; Enter submits it. The reader's length and editor/session guards can also suppress it.

## Detailed report syntax 2

This is the chat contract of the detailed form. A program reads only the last assistant message of the session. A line ends at a line feed, with an optional carriage return before it. The program skips the lines of code fences and the lines that start with `>`, by the rule of compact report syntax 2, except a quote line that matches `warning`. A pattern with `$` matches one whole readable line; the others test its start. A program removes no space. An older reader calls a report with `context` lines ambiguous.

```text
heading       ^## \S
state         ^## (?:✓ Done|✗ Failed|» Running|! Blocked|\? Not verified)$
item          ^([1-9][0-9]*)\. \*\*[^*]+\*\* - \S(?:.*\S)?$
rule          ^---$
owner         ^## Owner$
agent         ^## Agent$
owner-action  ^- \*\*\[([A-Z]+)\]\*\* (?:\*((?:[^:*]|(?<=[0-9]):(?=[0-9]))+):\* )?(Decide|Do): (\S(?:.*\S)?)$
agent-action  ^- \*\*\[([A-Z]+)\]\*\* (?:\*((?:[^:*]|(?<=[0-9]):(?=[0-9]))+):\* )?(?!\*|(?:Agent|Owner decides|Owner|Decide|Do)[:,])(\S(?:.*\S)?)$
context       ^ {4}- (\S(?:.*\S)?)$
row           ^- \*\*\[[A-Z]+\]\*\*(?= )
next          ^## Next$
none          ^None\. \S(?:.*\S)?$
added         ^added: \S
warning       ^(?:> \*\*Warning:\*\* |\*\*Warning:\*\*)
action-1      ^- \*\*\[([A-Z]+)\]\*\* (Agent|Owner decides|Owner)(?:, ((?:[^:]|(?<=[0-9]):(?=[0-9]))+))?: (\S(?:.*\S)?)$
```

- Syntax 1: sessions that started before this form write detailed report syntax 1: a `next` line over `action-1` lines or one `none` line, with no `rule` line. Readers still read it. `Decide` is the actor `Owner decides` of syntax 1, and `Do` is `Owner`.
- Detection: a message with a `report` or `outcome` line of compact syntax 2 is compact. It is ambiguous when a competing line stands below a `next`, `owner` or `agent` line, after at most one empty line. A competing line holds no hidden character (next rule) and matches `action-1` or `none` below `next`, or `row` below `owner` or `agent`. Else a message with a syntax 2 block (`owner` or `agent`, at most one empty line, a `row` line) is syntax 2; with a `next` line too, it is ambiguous. An `owner` or `agent` line over other text is a syntax 1 subject heading. Else a message with a `next` line is syntax 1, or syntax 2 with no action. Else the report is missing.
- A detailed message is ambiguous when a readable line holds a hidden character: a control character other than the tab, a format character (Unicode category `Cf`), U+2028 or U+2029. A carriage return that is not before a line feed is such a control character.
- Headline: the first non-empty line, or the next one after an `added` line. A headline that starts with `#` or `---` is ambiguous: no result paragraph.
- Action block: an `owner`, `agent` or `next` line, at most one empty line, then its lines: `owner-action` lines, `agent-action` lines, or `action-1` lines or one `none` line. It ends at the first empty line after its last line, or at the end of the message. An empty line holds nothing or spaces only. Text after the last block gives no action; in syntax 2, a list line there that starts like a `row` line (`^[ \t]*[-*+] \*\*\[`) is ambiguous.
- In syntax 2, a `context` line follows an `owner-action`, an `agent-action` or another `context` line of that row directly. It can end the block. A bullet separated from its action by empty lines makes the report ambiguous. A wrong indent, a bullet without an action or a bullet under `action-1` matches no pattern in a block.
- Keep all captured texts in order in the optional list `context` of that row. With no bullets, omit the field. Show at most the first two. The label, actor, condition and text stay the same. The hidden and unsafe character rules cover the bullets. They neither select an action nor enter the draft.
- Syntax 2 is ambiguous when `owner` or `agent` stands twice or `agent` stands before `owner`, when no `rule` line stands directly before the first action heading (at most one empty line between), when text other than empty lines stands between the two blocks, or when a block has no action line. A `heading` line after the last block makes the report missing.
- Syntax 1 is ambiguous with more than one `next` line or with no `action-1` line and no `none` line. Its `next` line must be its last `heading` line, else the report is missing.
- Both: a line in a block that matches no pattern, or a label out of the base-26 order of `DETAILED.md` rule 7 (one sequence over both blocks), is ambiguous. In syntax 1, a program accepts `Agent` actions before or after the owner actions.
- A `warning` line anywhere outside a code fence is a warning, also after the blocks. The `state` and `item` lines are rules for the writer; a reader takes no state from them, and they do not change the draft.

### Next-prompt selection for the detailed form

The next-prompt reader gives no draft when the report has an owner action (`Decide` or `Do`, or `Owner` or `Owner decides` in syntax 1), an action with a condition, a `warning` line, or an unsafe character from the first paragraph to the end of the last block. An unsafe character is a hidden character or a tab; the same rule serves compact syntax 2. Else only the first Agent action is eligible: the draft says `Continue action <label>: <action text>`. The compact rule for `Needs approval`, `Proposal`, `Blocked` and `Retired` items has no equal here: an approval is a `Decide` action.
