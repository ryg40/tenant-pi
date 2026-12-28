# The end of the work, and the log DUMMIES.md

`D` is the absolute `scripts` directory beside this file.

## The outcome report

When the work is complete, end your last message with one outcome report. It replaces the report of that turn and every prose summary of the work. It follows the `format:` part of the output of `state.py`:

- With `format: compact`, use "The outcome" of `COMPACT.md`.
- With `format: detailed`, use the outcome of `DETAILED.md` section 2.

When you added the log entry, give its `added:` line above the outcome report. With `log: off` in the output of `state.py`, there is no log entry and no `added:` line; the outcome report stays. When a question is ready at the end of the work, the report and its dialog come first, and the entry and the outcome after the answer: `REPORT.md` section 5 gives the steps.

## The log file

The log is the human session log of a project: one entry for each session, the newest first. The script `page.py` reads and writes it.

- In a Git repository, the log is `.local/DUMMIES.md` of the main checkout. A call from a worktree uses the same file.
- The log stays out of commits. `page.py add` makes sure that `info/exclude` of the shared Git directory has the line `/.local/DUMMIES.md`, so that Git ignores the file in each branch. When Git tracks the file, or a rule such as `!.local/` shows it, `add` stops and writes nothing. Only such a rule in a branch that you check out later, such a rule after the line in `info/exclude`, or `git add -f` can still put the log into a commit.
- Outside a Git repository, the log is `DUMMIES.md` in the directory `<XDG_CONFIG_HOME or ~/.config>/dummies-skill/logs/<project>`. Give `--project <slug>` to each command there.

Each harness of the user shares the file, and each computer has its own. `state.py` shows its path as `log: on (<path>)`.

The log keeps its own schema: the four labels and the Markdown tables below. Compact report syntax 2 and detailed report syntax 2 are chat contracts only. They do not apply to the log, and a program that reads a report never reads the log.

## Add the entry of this session

Skip this section when the output of `state.py` shows `log: off`. The user sets the switch with `python3 D/state.py log on|off`.

Write only the body. The script makes the entry heading, `### <Mon D, YYYY, H:MM AM|PM> <zone> | Agent: <agent> | Model: <model> | <summary>`, with the time in the zone of the log and the model of the session data. It adds the entry directly below the entries heading, reads the file back and proves that each older entry is unchanged.

````sh
python3 D/page.py add --summary "<the OUTCOME line, or for the detailed form the result: 12 words or less>" <<'EOF'
**Important:** <ONE ITEM IN CAPITAL LETTERS>
**Open:** <what is not done or not proven, and who must act>
**Next:** <the next step>
**Goal:** <the goal of the session>

#### Done

| # | Step | Resource and result |
| --- | --- | --- |
| 1 | <verb> | <the resource and what it gave> |
| 2 | <verb> | <the resource and what it gave> |
| 3 | <verb> | <the resource and what it gave> |
| 4 | <verb> | <the resource and what it gave> |
| 5 | <verb> | <the resource and what it gave> |

#### State at completion

| Item | Result |
| --- | --- |
| Source | <branch, commit, pushed or not pushed> |
| Checks | <command and result> |
EOF
````

- The entry is the outcome report in the schema of the log. The four label lines are necessary, in this order and form: `Important`, `Open`, `Next`, `Goal`. Write the entry in plain language (ISO 24495-1:2023) for a junior developer, as in the report. The log has no line limit: a sentence can be longer than in the chat.
- Map the outcome report to the labels. `Goal`: the goal at the start of the session. For the compact form: `Important`: the main warning or the most important item, in CAPITAL LETTERS. `Open`: the items that are not `Done` and not `Retired`, each with its state word, and the later actions of `**Next:**`. `Next`: the recommended next action, or `None.` and its reason. `#### Done`: the `Done` items, compressed to five rows. For the detailed form: `Important`: the main warning or the most important fact, in CAPITAL LETTERS. `Open`: the items of `## ✗ Failed`, `## » Running`, `## ! Blocked` and `## ? Not verified`, the warnings, and each action of `## Owner` and `## Agent` other than the one in `Next`. `Next`: the first action of `## Owner`, else of `## Agent`; with no action, the `None.` line below `## Next`. `#### Done`: the items of `## ✓ Done`, compressed to five rows; with no such item, the proven facts of the result paragraph.
- Write each subject in words. Report numbers and action labels are local to one report, so a label alone in the log names nothing.
- Keep a source change, a push, a build and a deployment apart. Name the commit identifiers, the endpoints and the checks with their results.
- Write no credential. Name the place of a secret, not its value.
- The script refuses a line that has the form of a credential, but this is a first guard only: you write no credential, also in a form that the script does not find.
- A routine session needs only the four labels. Add the two tables for work of more than one step. A heading in the body has four `#`.
- An older entry can have the labels of the old form: `Goal`, `Executed`, `Relevance`, `Effects` and `Next`. It stays as it is, and `check` accepts it.
- The first task of a session that ends gets its entry with the command above. In a long session, each later task that ends gets a new entry: the same command with `--again`.

After each `add` and each failure, `page.py` prints a line `page.py: next: ...`. Do what that line says, for each exit code. Never write the log in another way: not by hand, and not with another tool. Never repeat an `add` whose write is not proven (exit 9).

`add` creates the file when it is absent, with the zone of the system clock. When two sessions add at the same time, one waits for the other. When the script cannot read the session data, add `--harness pi`, `--model <identifier>` and `--session <id>`.
In Claude Code, give `--harness claude`, and in agy, `--harness agy`. <!-- edition:full-line -->
Never guess the model behind an alias: with no identifier the script writes `unknown`. The session is different: with no session identifier, `add` stops with exit 2. When your harness has no identifier, make one new unique text for this session and give it as `--session <id>` in each `add` of the session.

## Log summary

When the user asks where the project stands:

```sh
python3 D/page.py recent
```

Give the log summary in eight lines or less: where things stand, what was done and when, and what is open. Say that the log gives the last checked state. Before you act on a fact that can change (a branch, a deployment, a service), check it at its source.
