# The detailed report

Use this form when the state check of `REPORT.md` shows `format: detailed`. The rules of `REPORT.md` hold too.

## 1. The report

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
    - Only you: the runner is a computer in your room; after its start, the agent runs the check again.
- **[C]** Decide: How the footer fits a narrow terminal: wrap it, cut the reset date, or hide the meters. This needs a grilling round (`/grill-me`).
    - The footer shows the reset date and the meters at the bottom of the terminal.
    - Choose what stays visible so the agent can fit the footer on a small screen.

## Agent

- **[D]** Open a ticket for a second macOS runner, which is outside this task.
- **[E]** *After the runner is back:* Run the macOS check again and fix its cause.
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
    - Only you: the runner is a computer in your room; after its start, the agent runs the check again.
- **[B]** Decide: How the footer fits a narrow terminal: wrap it, cut the reset date, or hide the meters. This needs a grilling round (`/grill-me`).
    - The footer shows the reset date and the meters at the bottom of the terminal.
    - Choose what stays visible so the agent can fit the footer on a small screen.

## Agent

- **[C]** Open a ticket for a second macOS runner, which is outside this task.
- **[D]** *After the runner is back:* Run the macOS check again and fix its cause.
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
7. Actions: `## Owner`, then `## Agent`. Leave a section out when it is empty.
   - Owner line: `- **[A]** Decide: <text with the choices>` when the owner decides, or `- **[A]** Do: <text>` when only the owner can act. Agent line: `- **[C]** <text>`.
   - Give each Owner row two context bullets, four spaces in, with no empty line. Do this for an Agent row only when it uses a short reference. Follow "Context bullets" in `REPORT.md`.
   - Labels: `A` to `Z`, then `AA` to `AZ`, `BA` to `ZZ`, then `AAA`: bijective base-26. They run in one sequence over both sections and restart at `A` in each report. The recommended action is first in each section.
   - A condition is `*<condition>:* ` in italics directly after the label, before `Decide:` or `Do:`. It holds no colon, except in a time such as 08:45, and no `*`. It can name another label: "after your answer to A".
   - With no action: after `---`, the heading `## Next` and the line `None. <reason>`. The reason says if no safe next action exists or if no work is left.
8. A program reads the actions, so keep their form exactly: the first row stands below its heading with at most one empty line, no empty line stands between the rows, no other text stands between `## Owner` and `## Agent`, no `##` heading follows them, and no line ends with a space.
9. Colors: the terminal colors the Markdown elements, so use them with purpose: a `##` heading for each section, inline code for each identifier (a commit, a branch, a path, a command, a port), a fenced code block for command output, and bold only for the subjects, the labels, short names at the start of context bullets and `**Warning:**`. No table, except for five or more like items with two or more values each. No emoji: the marks `✓ ✗ » ! ?` are text characters.
10. Between tool calls, write at most one short sentence of status, and only when the state changed. Do not announce the next step ("Next, I will ...") and do not write a line that says only that you wait. A report does not copy a file that you wrote in the same turn: give its absolute path and the result.

## 2. The outcome

At the end of the work, `REPORT.md` section 5 and `LOG.md` apply with this form. The outcome is a detailed report of the whole work. It is the last report of the turn in which the work ends, and the log entry and its `added:` line belong to it. The `added:` line stands above the outcome only when the entry was added: with `log: off`, there is no `added:` line. The `--summary` of the log entry is the result in 12 words or less, written by you.

With no ready question or no question tool, add the entry, then end the last message with the outcome and its `added:` line. With a ready question, follow the four steps of `REPORT.md` section 5.

The report before the dialog has the form of section 1. Its last action asks for approval of the new profile, with two context bullets below it. The owner approves it in the dialog. The agent changes the profile and runs the health check. Then it adds the log entry and ends the last message of the turn with the outcome:

````markdown
added: ~/example/.local/DUMMIES.md | Jan 5, 2026, 3:07 PM EST | Agent: Pi | Model: example/model

The new service profile is live with eight slots: the owner approved it, and its health check passes (3 of 3 probes).

---

## Next

None. No work is left.
````
