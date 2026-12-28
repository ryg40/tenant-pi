---
name: bash-to-skills
description: "Finds the shell work that agents repeat across sessions (scripts, inline programs, command chains) and recommends for each one: keep as script, make a skill, or add to a codemode MCP server. Use when the user asks which repeated commands or scripts to turn into a skill or a tool, or types /bash-to-skills."
---
# bash-to-skills

Find the **repeated shell work** of the local agent sessions and recommend what to package. This run ends with a report to the user. A script, a skill or a tool is a separate change, on the user's word.

Let `SKILL_ROOT` be the directory that contains this SKILL.md.

## 1. Run the analysis

```bash
python3 "$SKILL_ROOT/scripts/analyze.py"
```

The script reads the session files of the agent programs of this machine, read-only and offline, and prints the report folder. `--help` lists the flags. The request of the user sets the scope: `--days`, `--max-sessions`, `--role`, `--harness`.

- Exit code 3: no session in the window. Raise `--days`, or name the session folder with `--pi-home`.
  For Claude Code sessions, the flag is `--claude-home`. <!-- edition:full-line -->
- `not parsed` above 0 in the head table of `report.md`: the counts are too low. Tell the user the number.

Completion: `report.md` exists and you read its head table.

## 2. Check each candidate

The recommendation of a row comes from counts alone; the report prints its rules. A shape hides the arguments, so two different procedures can share one row. Check each row with `make a skill` or `add to codemode`, and the first ten rows of the candidate table:

1. Read the script file. For an `inline` or `chain` row, open two of the session files that the report names and search them for the program of the shape.
2. Confirm or change the recommendation with the table below.

| Recommendation | It holds when |
| --- | --- |
| `keep as script` | One project or few sessions use the script. A script of one repository stays in that repository. |
| `save as script` | The same steps occur again with other values, and they have a loop, a condition or parsing. |
| `make a skill` | An agent decides between the steps, or must know when to start the procedure. |
| `add to codemode` | The input is fixed, the output is data, no step needs a decision, and other code uses the output. |
| `drop` | The row is plain commands in a row, one-time work, or two different procedures behind one shape. |

Also read the table "Plain commands": a plain command with a high average length, for example `ssh` or `curl`, can hold a repeated procedure in its arguments. Check it the same way when it has many sessions.

Completion: each checked row has a recommendation and one sentence of reason from what you read.

## 3. Report to the user

1. Give one table: the candidate, its uses, sessions and projects, the recommendation, the reason and the next change.
2. Name the saved scripts with no use in the window. The user decides to merge or delete them.
3. Give the path of `report.md`.
4. Ask which candidates to package. For each one that the user names, read [`TARGETS.md`](TARGETS.md) and follow the section of its recommendation.

## Privacy

The report holds shapes, counts, folder names and session file paths of this user. A shape leaves out the argument values, and the script replaces each credential-shaped part that it knows with `<redacted>` and prints the count. **The redaction can miss a secret.** It does not see a value with no password word before it, for example `mysql -pX` or `curl -u me:X`, or a name and its value apart, for example in a table. Read the report for such values before you quote a row, and when you see one, name only the place. A command with a password option counts under its program and subcommand, as each command does, because a shape holds no option. When the path of a script itself names a secret with a value, the whole shape is `<line left out: may hold a secret>`: such scripts share one row, so give that row no recommendation. Keep the report on this machine, and copy no line of a session file into a ticket, a commit or a page.
