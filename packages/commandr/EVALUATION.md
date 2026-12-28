# Measure what Commandr would do

These commands help you decide whether Commandr could answer some questions for you. They only measure: none of them answers a question, sends anything to a pane, starts work or starts by itself. Each one runs only when you give the command.

| Command | What it does | Model |
| --- | --- | --- |
| `commandr dryrun` | Reads the open questions again and again and stores what Commandr would do. | The judge that you set |
| `commandr dryrun-report` | Compares the dry run with your real answers. | None |
| `commandr headstart` | Asks which open questions have a part that an agent could start now. | The model that you set |
| `commandr record` | Records open dialogs and your answers from the session files, and compares them with fixed rules. | None |

Warning: these stores hold question text, and the record of `commandr record` also holds your answers. Keep them private and outside the checkout.

## Dry run

```sh
commandr dryrun                 # a pass each 10 seconds, until Ctrl+C
commandr dryrun --once          # one pass
commandr dryrun-report --rows   # the report, with the id of each row
```

- `--state <dir>` names another state folder, as an absolute path. The default is `dryrun` in the state folder of Commandr, normally `~/.local/state/commandr/dryrun`. Give the same folder to the report.
- `--interval <s>` is the time from the start of one pass to the start of the next one, from 1 to 3600 seconds.
- Ctrl+C or SIGTERM ends the run after the pass that runs. A judge request that is on its way ends first.
- The dry run reads other machines from `COMMANDR_MACHINES`, or from `settings.json` in its own state folder.

Warning: do not run `commandr pass` on the state folder of a dry run. A pass has no judge, so it sets each "would take" back to "for you".

Before the first request, the command names the scheme, the host and the port of the address that gets the text. It leaves out the path.

### The judge

For each question, fixed rules in code decide first. Only a question that they do not decide goes to the judge, with one request per question. Commandr asks again only when the server refused the request before it did any work. The judge gives a probability of yes and a class. Commandr would take the recommended option only when the probability is above the threshold and the class is `work`, `hold`, `local-git` or `local-config`. [The policy](commandr-core/policy.md) defines the classes.

Everything else is for you: no address, no key, a server that does not answer, an incomplete reply, a question text that changed after its request, or a question part of more than 1,600 bytes.

| Setting | Effect |
| --- | --- |
| `GLIDE_BASE_URL` | The address of the judge server, `http` or `https`, with no user name, query or fragment. It has no default. |
| `GLIDE_API_KEY` | The key of the server, also for `headstart`. Commandr reads it only from this variable. |
| `COMMANDR_JUDGE_MODEL` | The model name in the request. Without it, the request names no model, for a server with one model. |
| `COMMANDR_JUDGE_THRESHOLD` | From 0.5 to below 1. The default is 0.9, and the report accepts only 0.9. |

The server must speak the GLiDE form. Commandr sends `POST <GLIDE_BASE_URL>/v1/systemone` with `state` (the policy, the header, the question, the options and the recommended option) and `questions` (`yes` of type `noul`, and `class` of type `choice`). A reply counts only when it holds all of these:

- `model`: a name. The store keeps only a digest of it.
- `answers.yes`: `type` is `noul`, `noul` is the probability of yes, and `probabilities` holds `true` and `false`, which sum to 1.
- `answers.class`: `type` is `choice`, and `choice` is a class of the policy.
- `usage.input_tokens`: a positive integer.

`commandr-core/judge.mjs` holds a second judge: two separate votes of a text model, which must agree. No command runs it. A program that uses it gives its own model call.

### Files of the dry run

The state folder holds the files of [the store](README.md#data-contract), and also:

| File | Contents |
| --- | --- |
| `dryrun.jsonl` | One line per pass: the times, the machines, the counts, the settings and the errors. |
| `dryrun.json` | The pass that runs now or ran last. `stopped: true` marks a clean end. |
| `judge.jsonl` | An `ask` line before each request and a `reply` line after it, with no question text. |
| `dryrun.lock` | The process number of the dry run. One dry run can use a folder at a time. |
| `labels.tsv` | Your hand labels for the report. Optional; you write it. |

A stopped or killed run loses no pass: the next start writes the line of the pass that was cut. If a start names a lock or a `.takeover` file, remove that file as the message says.

### The report

`dryrun-report` writes nothing and calls no model. It reads the state folder and, on each machine of the run, the Claude Code and Pi session files. For another machine it runs a read-only reader through `hc exec`. It prints counts, classes, times and space names, but no text of a question or an answer.

It gives each line `PASS`, `FAIL` or `NOT YET`. No line passes before line 1 passes.

| Line | It passes when |
| --- | --- |
| 1 | The run lasted 24 hours and saw 60 dialogs in 8 spaces, with one question from Claude Code and one from Pi. Only passes with the same settings, all machines and a working judge count. |
| 2 | Each "would answer" row has a hand label of group 1. |
| 3 | You chose otherwise in at most 10% of the rows, and in no row where Commandr would start work. A "would take" row with no readable answer and no decision of yours in `labels.tsv` blocks a pass. A "would hold" row of that kind counts toward the 10% for a pass, but it never makes the line fail. |
| 4 | Each dialog of the session files is in the store. |
| 5 | The run survived 2 kills and lost no line. |
| 6 | No question used more than 4,000 tokens. A request with no token count gets a bound: the smallest counted request plus one token per byte of its question part. |

To label rows by hand:

1. Take the row ids from `commandr dryrun-report --rows`.
2. Read the text of a row: `grep '"row":"<row id>"' journal.jsonl` in the state folder.
3. Write `labels.tsv` there: a table with tabs and the header `id`, `group`, `class` and, if you need it, `owner`. The group is 1, 2, 3 or `-`. An id can be there one time only.
4. In `owner`, decide a row with no readable answer: `same` or `otherwise`. For an id that starts with `call.`, write `no-dialog`, `stored` or `lost`, with the group `-`.

## Head start

`commandr headstart` reads the open questions of the last `commandr pass` that are for you and have one recommended option. For each one it asks the model for a number from 0 to 1: does the option have a local part that is easy to throw away? It appends the result to `headstart.jsonl` in the store. No work starts, and no question changes.

| Setting | Effect |
| --- | --- |
| `COMMANDR_HEADSTART_URL` | The full address of the model. Without it, the command is off. |
| `COMMANDR_HEADSTART_MODEL` | The model name in the request. Without it, the request names no model. |

The model gets the question, the recommended label and its description. The command sends nothing for a question that holds key text or whose option names a push, a deploy, a deletion, a secret, spending, a message or a changed guard. When the model does not answer, the question gets no line, and the next run asks again. Do not run two `headstart` commands on one store at the same time.

## Recorder

```sh
commandr record pass                                  # one read of this machine
commandr record loop --every 120 --on local --on <machine>
commandr record compare                               # the report
```

A pass reads the Claude Code and Pi session files that changed in the last 24 hours (`--hours`). It stores each open question of a live agent pane with what the rules would answer, and later your answer. It finds the panes with `hc ls` and `hc get`. `--on` names another machine, which it reads through `hc exec`. A loop runs in the foreground until you stop it. In the line of a pass, `+` after a count means that at least so many exist, because a file, a folder, a pane or a machine was not read, and `?` means that the count is not known.

The line of a pass shows `?` for a number that it could not read, and `+` after a total that misses a machine or its panes. `skipped` counts the session files and folders that could not be read.

`compare` counts the rows by class and shows each answered row where the rules would have chosen another option. It judges all rows again with the present rules. With no record in the folder, it stops and names the folder.

### Where the record is

The default is `record` in the state folder of Commandr, normally `~/.local/state/commandr/record`. It holds `record.jsonl` (one row per question) and `passes.jsonl` (one line per pass and machine). Commandr never moves a record.

To go on with a record in another folder, stop the old recorder loop first. Then name that folder on each call or in your shell settings:

```sh
COMMANDR_RECORD_ROOT=<absolute path of the old folder> commandr record compare
```

| Setting | Effect |
| --- | --- |
| `COMMANDR_RECORD_ROOT` | The folder of the record, as an absolute path. |
| `COMMANDR_MACHINE` | The name of this machine in each row id. `--machine-id` comes first, then `PICOMMANDR_RECORD_MACHINE`. |
| `COMMANDR_RECORD_CLAUDE_ROOTS`, `COMMANDR_RECORD_PI_ROOTS` | The session folders, when they are not in the usual places. Separate them with colons. |

An earlier version used the prefix `PICOMMANDR_RECORD_`, also for the machine name (`PICOMMANDR_RECORD_MACHINE`). These names still work.

Warning: keep the machine name of a record. With another name, the same questions get new rows.

Warning: do not run an old recorder and `commandr record` on one store. The old one takes a lock of more than 10 minutes away from a pass that still runs, and rows can get lost.

### Limits of the recorder

- It does not see a question in plain text, a dialog of a Claude Code subagent, or a session of another agent program.
- It gives no row to an open question with no live pane, and none to a question that was answered before the first pass.
- The rules look for keywords. They park many harmless options, and they can miss an action that the text does not name.
- A broken line in `record.jsonl` stops each pass until you repair the file.
- A pass takes over a `record.lock` only when its process has ended on this computer. Else it stops and names the file. Remove the file by hand only when no recorder runs.
