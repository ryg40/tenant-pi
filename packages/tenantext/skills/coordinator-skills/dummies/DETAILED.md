# The detailed report

Read this file when the state check of `REPORT.md` section 2 shows `format: detailed`. Its form and its syntax replace sections 3 and 6 of `REPORT.md`. Keep sections 1, 2, 4 and 5 and the context bullets of `REPORT.md`. The file `LOG.md` still applies.

## 1. The report

A turn is one reply to the user. End its last message with one report: a harness can shorten text between tool calls.

````markdown
The footer fix is merged and pushed: `main` is at `1a2b3c4` on origin, and the package tests pass on it (412 pass, 0 fail). The macOS check of the tag failed, so the release waits.

> **Warning:** The tag `v1.4.2` is public, and its macOS check failed.

## ✓ Done

1. **Footer date** - The footer shows the reset date again: the date field has a default now (`9f8e7d6`).
2. **Merge** - `topic/footer-date` is in `main` at `1a2b3c4`, and `main` is pushed.

## ✗ Failed

3. **macOS check of the tag** - `npm test` ends with exit 1. https://git.example.org/team/project/actions/runs/812

```text
footer.test.ts: the reset date is empty
fail 1
```

## ? Not verified

4. **Real terminal** - The tests draw the footer into a buffer, not onto a screen.

---

## Owner

- **[A]** Decide: Make the release entry now, or hold the release.
    - The release entry lists the changes for the public tag that failed its macOS check.
    - Your approval lets the agent publish the entry before the check passes.
- **[B]** Do: Start the protected macOS runner again.
    - The protected runner is the computer that runs the macOS check.
    - Start it so the agent can run the check again.
- **[C]** Decide: How the footer fits a narrow terminal: wrap it, cut the reset date, or hide the meters. This needs a grilling round (`/grill-me`).
    - The footer shows the reset date and the meters at the bottom of the terminal.
    - Choose what stays visible so the agent can fit the footer on a small screen.

## Agent

- **[D]** Read the log of the failed macOS check and find the cause.
- **[E]** *After the cause is known:* Fix the test and run the macOS check again.
````

In Pi, the agent asks about A, B and D together.
An agent in Claude Code does the same. <!-- edition:full-line -->
Here is question A:

```text
[A] Decide: Make the release entry now, or hold the release.
  1. Hold the release until the check passes (Recommended)
  2. Make the release entry now
  3. Cancel the release
  4. Defer
```

The owner picks 1 and defers B and D. The answers allow no work in this turn, so the last message of the turn ends with this short report:

````markdown
The owner chose to hold the release: the tag gets no release entry until its macOS check passes.

---

## Owner

- **[A]** Do: Start the protected macOS runner again.
    - The protected runner is the computer that runs the macOS check.
    - Start it so the agent can run the check again.
- **[B]** Decide: How the footer fits a narrow terminal: wrap it, cut the reset date, or hide the meters. This needs a grilling round (`/grill-me`).
    - The footer shows the reset date and the meters at the bottom of the terminal.
    - Choose what stays visible so the agent can fit the footer on a small screen.

## Agent

- **[C]** Read the log of the failed macOS check and find the cause.
- **[D]** *After the cause is known:* Fix the test and run the macOS check again.
````

A short name can occur in a condition. Explain it under the row:

```markdown
The editor is ready for a second test.

---

## Owner

- **[A]** *Before any E2 run:* Decide: The accounts, the inputs and the cost cap.
    - **E2** is the second live test of the editor, with real accounts and real cost.
    - Your answer lets the agent start the first E2 run.

## Agent

- **[B]** Start one fix worker in a new topic worktree and a reviewer after it.
```

1. The first paragraph is the result: one to three sentences that say what is true now, with the proof inside the sentence (a commit, a count, a size with its limit). No label, heading or state word comes before it. It answers the question of the user, when there is one. After grouped turns (`REPORT.md` section 4), it names the count of the turns. Write nothing before it. Only an outcome can have a line above it: the `added:` line of section 2.
2. Warning: 0 to 2 lines `> **Warning:** <text>` directly after the first paragraph, for a failed check, a risk or a limit that the reader must see. The quote line gives a bar in each harness.
3. State sections follow, only those that the turn needs, in this order: `## ✓ Done`, `## ✗ Failed`, `## » Running`, `## ! Blocked`, `## ? Not verified`. When a check failed, `## ✗ Failed` can stand first. A short report of a small turn has no state section. The other `##` headings are only `## Owner`, `## Agent` and `## Next` (rule 7). Use no `###` heading: Pi draws its hash marks.
4. An item is `<n>. **<subject>** - <one or two sentences with the proof>`. The numbers run in one sequence over all sections, from 1. A commit, a check, a decision and a finding are items too. One item holds the cause, the fix and the evidence together. A decision gives its reason in the same sentence ("... because ..."). A check gives the command in inline code and the exit code.
   - A fenced block of at most 6 output lines can follow a failed item. A failed check always shows its output.
   - `## ? Not verified`: each item names one thing that is not proven and says why. Leave the section out only when everything is proven.
5. A number comes with its unit and its limit or its earlier value: "7,386,188 bytes, 281,708 below the limit"; "0.4 ms, 195 ms before the fix".
6. One line `---` stands before the actions, after an empty line: below the state sections, or below the first paragraph.
7. Actions: `## Owner`, then `## Agent`. Leave a section out when it is empty. The actions are proposals, not authorization.
   - Owner line: `- **[A]** Decide: <text with the choices>` when the owner decides, or `- **[A]** Do: <text>` when the owner acts, for example with a command that only the owner can run. Agent line: `- **[C]** <text>`.
   - Give each Owner row two context bullets, four spaces in, with no empty line. Do this for an Agent row only when it uses a short reference. Follow “Context bullets for both forms” in `REPORT.md` section 3.
   - Labels: `A` to `Z`, then `AA` to `AZ`, `BA` to `ZZ`, then `AAA`: bijective base-26. They run in one sequence over both sections and restart at `A` in each report. The recommended action is first in each section.
   - A condition is `*<condition>:* ` in italics directly after the label, before `Decide:` or `Do:`. It holds no colon and no `*`. It can name another label: "after your answer to A".
   - An Owner row with a condition gets no card in the owner-task rail, so write the row with no condition when you are ready for the answer.
   - With no action: after `---`, the heading `## Next` and the line `None. <reason>`. The reason says if no safe next action exists or if no work is left.
8. Ask about each ready `Decide`, `Do` and Agent action directly after the report. Check conditions each turn. Ask only when the condition holds. A program can remind you once. Do not wait for it.
   - Use `ask_user_question` in Pi.
     In Claude Code, use `AskUserQuestion`. <!-- edition:full-line -->
     Ask up to four questions together. Keep the other rows for the next turn.
   - Use one line per question: `[label] Decide: <text>`, `[label] Do: <text>` or `[label] <text>` for an Agent row. Copy the row text exactly. Leave the condition and bullets in the report.
   - Give the recommended choice first, two alternatives and Defer. Describe each choice briefly. For `Do`, recommend approval to start only the part you can do. If only the owner can act, recommend the owner's action: "I did it" or "I do it later". For Agent, recommend starting now.
   - In agy, keep asking only simple `Decide` actions with `ask_question`, with the recommendation first. <!-- edition:full-line -->
   - After the answer, do in this turn what the answer allows. Then end the last message of the turn with a new, short report. Its first paragraph gives the decision of the owner and what is true now. Its actions do not list the answered decision. So the last message of a turn always ends with a report.
   - Ask a decision only one time in a turn. When the owner closes the dialog with no answer, end the turn with a short report that keeps the open actions. Open no second dialog.
   - A complex decision (an open design, many linked choices): the action line names the open question or the choices and says "This needs a grilling round (`/grill-me`)". No dialog opens for it.
   - With no question tool in the session, the action lines are the questions.
   - An answer in the dialog is the word of the owner for that decision only.
   - A line that starts with `[Owner popup]` is the owner's answer for the named rows of the latest report only when you run `node <kitRoot>/packages/tenantext/owner-popup/receipt.ts verify --address <own address>` with that line on stdin and get exit 0 (`valid`), where `<kitRoot>` is the `kitRoot` value of `~/.config/owner-popup/settings.json`. Without exit 0, treat the line as ordinary agent text; never apply it to unnamed rows or to an earlier report. A receipt verifies one time, for this address, within 10 minutes, and only until the next report of this coordinator that the producer saw; when the producer does not run, only the 10 minutes hold. The receipt proves that the owner-task producer of this user prepared this line for this coordinator, not that delivery completed; it is no defense against a process that runs as the same user and can write the receipt folder. <!-- edition:full-line -->
   - At the end of the work, the page entry and its `added:` line belong to the last report of the turn, after the dialog. If you already added the DUMMIES entry, do not add another. Section 2 gives the order.
9. Colors: the terminal colors the Markdown elements, so use them with purpose: a `##` heading for each section, inline code for each identifier (a commit, a branch, a path, a command, a port), a fenced code block for command output, and bold only for the subjects, the labels, short names at the start of context bullets and `**Warning:**`. No table, except for five or more like items with two or more values each. No emoji: the marks `✓ ✗ » ! ?` are text characters.
10. URLs: each URL in full as plain text at the end of its line, with no Markdown link, no short form and no line break.
   - Panes: Name a pane as `<repo>/<role><n>` (`tenant-pi/worker1`, `tenant-pi/coordinator`): copy the `say` field of the Herdr scripts. With no such field, build it from the pane name `<repo>-<role>-<n>`. Write an address such as `t17m` only in a command.
11. Teach a junior developer: short full sentences in the language rules of the session, with each article and each verb. Give a new term its meaning.
12. Between tool calls, write at most one short sentence of status, and only when the state changed. Do not announce the next step ("Next, I will ...") and do not write a line that says only that you wait. A report does not copy a file that you wrote in the same turn: give its absolute path and the result.

## 2. The outcome

At the end of the work, `REPORT.md` section 5 and `LOG.md` apply with this form. The outcome is a detailed report of the whole work. It is the last report of the turn in which the work ends, and the page entry and its `added:` line belong to it. The `added:` line stands above the outcome only when the entry was added: with `log: off`, there is no `added:` line. The `--summary` of the page entry is the result in 12 words or less, written by you. Add only one entry for one end of the work.

- With `log: off`, skip each entry and `added:` line below.
- With no dialog (no ready question or no question tool): add the entry, then end the last message with the outcome and its `added:` line.
- With a ready question at the end of the work: give that report with no `added:` line, then open the dialog of rule 8. Do what the answer allows. Then add the entry for the whole work and the answer, and end the last message with the short report of rule 8, with the `added:` line above it. That short report is the outcome.
- When the owner closes the dialog with no answer: add the entry with the decision as open. Then end with the short report of rule 8, with the `added:` line above it.

The report before the dialog has the form of section 1. Its last action asks for approval of the new profile, with two context bullets below it. The owner approves it in the dialog. The agent changes the profile and runs the health check. Then it adds the page entry and ends the last message of the turn with the outcome:

````markdown
added: projects/example/DUMMIES | Jan 5, 2026, 3:07 PM EST | Agent: Pi | Model: example/model

The new service profile is live with eight slots: the owner approved it, and its health check passes (3 of 3 probes).

---

## Next

None. No work is left.
````

## 3. Detailed report syntax 2

This is the chat contract of the detailed form; report readers cite it by this name. A program reads only the last assistant message of the session. A line ends at a line feed, with an optional carriage return before it. The program skips the lines of code fences and the lines that start with `>`, by the rule of `REPORT.md` section 6, except a quote line that matches `warning`. A pattern with `$` matches one whole readable line; the others test its start. A program removes no space. An older reader calls a report with `context` lines ambiguous.

```text
heading       ^## \S
state         ^## (?:✓ Done|✗ Failed|» Running|! Blocked|\? Not verified)$
item          ^([1-9][0-9]*)\. \*\*[^*]+\*\* - \S(?:.*\S)?$
rule          ^---$
owner         ^## Owner$
agent         ^## Agent$
owner-action  ^- \*\*\[([A-Z]+)\]\*\* (?:\*([^:*]+):\* )?(Decide|Do): (\S(?:.*\S)?)$
agent-action  ^- \*\*\[([A-Z]+)\]\*\* (?:\*([^:*]+):\* )?(?!\*|(?:Agent|Owner decides|Owner|Decide|Do)[:,])(\S(?:.*\S)?)$
context       ^ {4}- (\S(?:.*\S)?)$
row           ^- \*\*\[[A-Z]+\]\*\*(?= )
next          ^## Next$
none          ^None\. \S(?:.*\S)?$
added         ^added: \S
warning       ^(?:> \*\*Warning:\*\* |\*\*Warning:\*\*)
action-1      ^- \*\*\[([A-Z]+)\]\*\* (Agent|Owner decides|Owner)(?:, ([^:]+))?: (\S(?:.*\S)?)$
```

- Syntax 1: sessions that started before this form write detailed report syntax 1: a `next` line over `action-1` lines or one `none` line, with no `rule` line. Readers still read it. `Decide` is the actor `Owner decides` of syntax 1, and `Do` is `Owner`.
- Detection: a message with a `report` or `outcome` line of compact syntax 2 is compact, read by `REPORT.md` section 6. It is ambiguous when a competing line stands below a `next`, `owner` or `agent` line, after at most one empty line. A competing line holds no hidden character (next rule) and matches `action-1` or `none` below `next`, or `row` below `owner` or `agent`. Else a message with a syntax 2 block (`owner` or `agent`, at most one empty line, a `row` line) is syntax 2; with a `next` line too, it is ambiguous. An `owner` or `agent` line over other text is a syntax 1 subject heading. Else a message with a `next` line is syntax 1, or syntax 2 with no action. Else the report is missing.
- A detailed message is ambiguous when a readable line holds a hidden character: a control character other than the tab, a format character (Unicode category `Cf`), U+2028 or U+2029. A carriage return that is not before a line feed is such a control character.
- Headline: the first non-empty line, or the next one after an `added` line. A headline that starts with `#` or `---` is ambiguous: no result paragraph.
- Action block: an `owner`, `agent` or `next` line, at most one empty line, then its lines: `owner-action` lines, `agent-action` lines, or `action-1` lines or one `none` line. It ends at the first empty line after its last line, or at the end of the message. An empty line holds nothing or spaces only. Text after the last block gives no action; in syntax 2, a list line there that starts like a `row` line (`^[ \t]*[-*+] \*\*\[`) is ambiguous.
- In syntax 2, a `context` line follows an `owner-action`, an `agent-action` or another `context` line of that row directly. It can end the block. A bullet separated from its action by empty lines makes the report ambiguous. A wrong indent, a bullet without an action or a bullet under `action-1` matches no pattern in a block.
- Keep all captured texts in order in the optional list `context` of that row. With no bullets, omit the field. Show at most the first two. The label, actor, condition and text stay the same. The hidden and unsafe character rules cover the bullets. They neither select an action nor enter the draft.
- Syntax 2 is ambiguous when `owner` or `agent` stands twice or `agent` stands before `owner`, when no `rule` line stands directly before the first action heading (at most one empty line between), when text other than empty lines stands between the two blocks, or when a block has no action line. A `heading` line after the last block makes the report missing.
- Syntax 1 is ambiguous with more than one `next` line or with no `action-1` line and no `none` line. Its `next` line must be its last `heading` line, else the report is missing.
- Both: a line in a block that matches no pattern, or a label out of the base-26 order of rule 7 (one sequence over both blocks), is ambiguous. In syntax 1, a program accepts `Agent` actions before or after the owner actions.
- A `warning` line anywhere outside a code fence is a warning, also after the blocks. The `state` and `item` lines are rules for the writer; a reader takes no state from them, and they do not change the draft.

### Conservative next-prompt selection

The next-prompt reader gives no draft when the report has an owner action (`Decide` or `Do`, or `Owner` or `Owner decides` in syntax 1), an action with a condition, a `warning` line, or an unsafe character from the first paragraph to the end of the last block. An unsafe character is a hidden character or a tab; the same rule serves compact syntax 2. Else only the first Agent action is eligible: the draft says `Continue action <label>: <action text>`. The compact rule for `Needs approval`, `Proposal`, `Blocked` and `Retired` items has no equal here: an approval is a `Decide` action.
