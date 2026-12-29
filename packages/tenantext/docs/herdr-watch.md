# herdr-watch

`herdr-watch` is a Pi extension. It waits on an agent in a Herdr pane in the background. The coordinator gets control back at once and keeps taking prompts. When the pane finishes, the reply arrives in the session as a task notification. The model reads it and acts on it.

Without the extension, a coordinator calls `ask.py` of the herdr skill in its shell tool. That call blocks the turn for the whole run of the worker.

`herdr_spawn` also starts the pane. One call runs `spawn.py` of the herdr skill, sends the task and starts the watch.

## The rule

In Pi with this extension, the watch is the default:

- Start every task session with `herdr_spawn`.
- Send a prompt to a pane that exists with `herdr_watch_start`.
- Use the blocking `ask.py` only when the user says to wait for the reply or not to use the watch, or in a session without these tools.

The tools give this rule to the model as prompt guidelines. The herdr skill (`SKILL.md` section B, `SPAWN.md` sections 3 to 5) and the role prompt of the coordinator say the same.

## How it works

1. The model calls `herdr_spawn` with the inputs of a new pane and a prompt, or `herdr_watch_start` with a pane that exists and a prompt.
2. `herdr_spawn` only: the extension runs `spawn.py` of the herdr skill and waits for it, at most 180 seconds. `spawn.py` starts the agent in a new pane and prints the pane id and the name. `herdr_spawn` starts no coordinators.
   In the full edition, `agy_skip.py` controls coordinator starts separately with `--coordinators`. When the task setting is on for the space, `spawn.py` gives non-interactive `agy` task panes `--dangerously-skip-permissions` and session-only `trustedWorkspaces` for the real `cwd`, and `herdr_spawn` reports `agy_skip: on` and `details.spawn.agy_skip: true` (warning: `agy` runs each command except its built-in denylist, reads and writes outside the work folder go through without a question, and the owner no longer sees the trust question for task panes in that space). <!-- edition:full-line -->
   When the start fails, the tool returns an error and stops here.
3. The extension writes the prompt to a file and starts `ask.py` of the herdr skill as a child process. The tool returns with a task id. It does not wait for the reply.
4. The session goes on. The owner can send other prompts.
5. `ask.py` sends the prompt to the pane, waits for the reply and exits.
   On exit 4 after a `BLOCKED:` line, the watch ends with exit 4.
   In the full edition, the extension first runs `auto_approve.py answer --pane <pane>` of the herdr skill, when present: the same check as `watch.py --blocked`. When it answers an agy permission card in a space with auto-approval on (exit 0), the extension runs `ask.py --wait-only` with the time that is left instead, and the line of `auto_approve.py` goes to `stderr.txt`. For an agy pane, the wait-only run gives the screen tail and the status `no transcript path, read the screen`: read the result file of the task. <!-- edition:full-line -->
6. The extension sends a custom message of the type `herdr-watch` into the session. When Pi is idle, the message starts a turn. Otherwise, the message waits until the current run ends.

The extension starts no process when it loads. Only a tool starts a pane or sends a prompt.

## The task ledger

In a terminal of the Herdr app (`HC_TERMINAL_ID` is set) with `watch.py` beside `ask.py`, each watch is also a task in the ledger of the space. The ledger is one private file per space under the state folder of the herdr skill: mode 600, a lock, an atomic replace. `delegate.py` writes the same ledger.

1. Before the send, `watch.py --register` records the task: the pane with its creation time (the generation), parent, role, space and turn, the coordinator terminal that owns it, the result file and the deadline. A pane has one open or final task per turn: a second registration for the same turn names the first task and records nothing. A registration for a pane that another coordinator started needs the authority of a collect (below).
2. A watcher process, `watch.py --task <key>`, in a session of its own, sends the task one time and waits. Before the send and before it takes the reply, it compares the live terminal with the record: generation, parent, space, role and role label, turn, and the session where the core gives one (section "Limits"). On a mismatch it reads nothing and records the cause. It writes the outcome, with an outcome id, to the folder of the task, then to the ledger: ready, or blocked with the cause. `session_shutdown` and the exit of Pi do not stop it; a reboot does, and the next collect lists the task as blocked.
3. In a live session the notification arrives as before (steps 5 and 6). It holds the reply only when the watcher ended with exit 0 and its outcome file names it; on an error exit it has the cause and no reply text.
4. `herdr_collect` (`watch.py --collect`) checks each task against its live terminal and the outcome turn, and returns one page: the ledger (requested, done with proof, running, blocked with the decision, next check) and the finished replies that fit. The page stays below the output limit of the extension. A long reply comes as its file path, its size and a part; the page says how many ready replies wait for the next call. The extension then acknowledges the shown outcomes (`watch.py --ack KEY:OUTCOME,...`), and only then a task is collected. A shown reply without the acknowledgment comes again at the next collect, marked as shown before. A proof file that cannot be read gives a blocked row and no acknowledgment. `herdr_collect` with `show` gives a collected reply again.
5. At session start, the extension checks the ledger in interactive and RPC sessions. A notice about open tasks waits for the next turn. With a compatible `watch.py`, each such session also follows the open tasks that it may collect. A session without the coordinator role may collect only the tasks that its own terminal owns.

### Inherited waits

An interactive or RPC coordinator checks the ledger after each `herdr_collect` and after a refused watch registration. It also checks every 10 seconds while any task is open. With no open task or running watch, it checks for a file change first. A change of authority can occur without a ledger write, so even an open task of another coordinator keeps the checks active. A session without the coordinator role runs the 10-second checks only while its own terminal has an open task: from the first successful registration, until a check shows none. It wakes for these tasks also after `/reload`, and never for a task of another terminal. A session that becomes coordinator after its start checks the ledger from its first `herdr_collect`. This covers a handoff, a restart after a usage limit, `/reload`, `/new`, `/resume` and `/fork`.

- After an update, check which `watch.py` the extension selects (see [Requirements](#requirements)). Run `/reload` in a running Pi coordinator before it accepts a handoff.
- When an update brings a new `watch.py` to a session that still runs the old extension, the launch message can name the wrong output file. Until `/reload`, use the path of the notification or of the ledger, not the path of the launch message.
- The extension checks `follow_protocol` in the JSON from `watch.py --collect` and `watch.py --collect --peek`. Only version `1` supports automatic waits in this extension. An older script can collect replies without supporting automatic waits.
- Call `herdr_collect` for each work prompt and each recovery report if the tool is available. Collect even when the list of waits is empty.
- For listed waits, leave the `--handoff` commands to the extension only if the first line says `Inherited waits: automatic`. Otherwise, run each with `nohup <command> > <log> 2>&1 </dev/null & for i in $(seq 150); do [ -s <log> ] && break; sleep 0.2; done; cat <log>` and a separate log. The shell stays until the wait writes its first line, at most 30 s: its start after the check that it descends from the terminal, or a refusal. An empty log is no start: collect and check the task. A shell wait cannot wake Pi. Collect at the next ledger check. If the ledger gives no time, check each log for completion and collect again.
- For each matching handoff wait, the extension starts one `watch.py --task <key> --space <space> --wait-only --handoff` child. It follows the original watcher or resumes an interrupted wait with its original deadline. It sends no prompt and answers no approval.
- After a restart or manual takeover, the coordinator can have permission to collect without a matching handoff. The extension then follows the task through ledger checks alone. These checks also cover a lost child.
- An uncollected outcome starts a turn. The notification asks for `herdr_collect`; it contains no reply. A collected or stopped task starts no turn.
- A result file that arrives after the wait of its task ended, for example after a timeout, starts one more turn. The ledger keeps the old outcome until a collect takes the result. A later change of the file starts no turn. A shared result file, an uncertain send, or a live pane whose task a later wait refused as unresolved starts none. An interrupted wait gives this notification only after its deadline, because a handoff can resume it before.
- Pi suppresses repeat notifications only for the same task and outcome on one session branch; another coordinator or branch can wake too.
- A busy coordinator holds the notification until Pi is idle. If Pi clears a message before `message_end`, a later ledger check can send it again. Each interrupted attempt has its own notification ID. A direct `watch.py --task` wait takes a new attempt number; only the child of a registration claims the reserved number.
- The session stops a child that only observes. A child that took over the wait survives shutdown to publish its outcome.
- If Pi reports an incomplete ledger check, call `herdr_collect` to check the tasks manually. The extension cannot follow an incomplete page.

A task is read and changed only by its owner terminal, by the accepted successor of the owner in the handoff journal (`handoffs.jsonl` beside the handoff file of the coordinator record of the successor), or, when the owner terminal has ended, by a coordinator pane whose record of `init.py` or `spawn.py` names the same space. A terminal with a task role label or a task role name holds no coordinator authority. A record that stores the `created_ms` of its terminal counts only for that terminal.

Delivery counts by outcome id, not by task key: a timeout or blocked notice never stands for a later reply. When `herdr_collect` took a reply while its notification waited in the queue, the notification names the task and does not repeat the reply.

A wait-only watch answers an agy permission card only for a ledger task that this session registered with its prompt and whose send the ledger records with a turn count. <!-- edition:full-line -->
A wait for the task of another session or owner, for a pane with no task, or after a refused send answers no agy card, also when the ledger cannot record it. <!-- edition:full-line -->
The agy card must be in the output of the current attempt of the task. <!-- edition:full-line -->
The session file keeps each card that the auto-approval answered, so a restart of the session does not report it again. <!-- edition:full-line -->
When this save fails, the session shows one warning that names the card. If the next wait then ends before its claim, a restart reports the answered card again. <!-- edition:full-line -->
A successor session after a handoff does not have the saved entry either, so it can also report the answered card again. <!-- edition:full-line -->
While it waits for a result file, the watcher of a sent task answers each agy permission card of its pane in a space with auto-approval on, also a card of a later turn. <!-- edition:full-line -->
When `watch.py --register` refuses because it cannot check the identity of the caller or of the pane, the tool fails and starts no ordinary wait. `herdr_watch_stop` stops the local watch before it signals the watcher. If the ledger cannot confirm the stop, the tool reports an error. The local watch stays silent, but a new `wait_only` attempt can still wake Pi. A watch whose ledger task is stopped, also by another session, ends with no notification.

herdr-core counts a turn when it ends: the status leaves working. A pane in any status but working and blocked has ended its turn. The wait of a task ends at the count after its send. A card in the task turn keeps the task, so a wait-only watch after the approval reads the end of the same work, also when that work ended before the wait. A second card in that work keeps the task only when the wait-only watch starts while the pane shows that card; after more turns, the count cannot tell one more approval from a later turn. Then a wait-only watch on a pane whose newest task is a file task is refused and names the result file: read the file, then stop the task. A wait-only watch on a pane that works on a new turn gets a new task. A task whose send has no turn count gets no wait. After a refused send (`NOT SENT:` in the output), send the prompt again, as a new task; that send retires the unsent task of the same pane. When the delivery is not known, read the pane with `last-reply.py` before any second send.

A collected or stopped task leaves the ledger 7 days after its end, with its task folder (prompt, outputs and outcome). When the ledger cannot record a task, the watch runs as before and its start line says that a restart loses the reply.

## Requirements

The kit does not install or check these host tools:

- The `herdr` command. `ask.py` uses it.
- Python 3 as `python3` on `PATH`.
- The scripts of the herdr skill.
- A Pi session that runs inside a Herdr pane. `ask.py` stops when `HERDR_ENV` is not `1`.

The core edition uses `skills/herdr/scripts/` of this package alone, the kit copy, also when `HERDR_SKILL_DIR` is set. A skill folder of an older kit or of another edition can offer other harnesses.

<!-- edition:full -->
The full edition looks for the scripts of the skill in this order:

1. `$HERDR_SKILL_DIR/scripts/`, when `HERDR_SKILL_DIR` is set. Then no other place is searched.
2. `~/.agents/skills/herdr/scripts/`, the installed skill. When this path resolves into the kit copy, as after `install.sh` of the herdr skill, the extension skips it: the kit copy is the same folder.
3. `skills/herdr/scripts/` of this package, the kit copy.
<!-- /edition:full -->

`herdr_watch_start` takes the first directory with `ask.py`. `herdr_spawn` takes the first directory with `spawn.py`, and then uses `ask.py` and `close.py` of the same directory. When a script is not found, the tool fails with an error that names each searched path. No process starts then.

## Coordinator at the session start

At the start of a session in the terminal interface, in a pane of the Herdr app, the extension runs `init.py --session-start` of the kit copy of the herdr skill. A session in the first tab becomes the coordinator of its space. The start of Pi does not wait. See `LAYOUT.md` of the herdr skill, "Session start".

## Notes of typed texts

In a coordinator pane of the Herdr app, the extension gives each text that the owner types (the `input` event with the source `interactive`, in the terminal interface) and each answer of `ask_user_question` to `duty.py word` of the herdr skill. That script writes one note in the duty book for each. A dialog that the owner cancels gives nothing. The extension does not wait for the script and changes no input. A text that is not written gives a warning. See `SPAWN.md` of the herdr skill, "Notes of typed texts".

## Tools and the command

| Name | What it does |
| --- | --- |
| `herdr_spawn` | Starts a task session with `spawn.py`, then starts a watch on its pane. Parameters: see the next section. The call returns when `spawn.py` has started the pane: after about 10 to 60 seconds, at most 180 seconds. Then the watch runs in the background. Returns the spawn facts (pane id, name, model, thinking level, placement), the task id, the process id and the file paths. |
| `herdr_watch_start` | Starts a watch. Parameters: `pane` (pane id or agent name), `prompt` or `prompt_file` (exactly one), or `wait_only: true` with neither, `timeout_seconds` (default 1500), `label` (optional short text), `result_file` (in a terminal of the Herdr app: the watcher waits for this file; a file with content is refused), `then` and `duty` (in a terminal of the Herdr app: the next step after the result, and the name of its row in the duty book; `herdr_spawn` takes them too; section B2 of the herdr skill), `reviews` and `round` (for a reviewer pane; see the next section). With `wait_only`, `ask.py` runs with `--wait-only`: it sends no prompt and gives the last reply when the pane settles. For an automatic inherited wait, the tool attaches without sending a prompt or changing the deadline. It returns the watch ID, pane and ledger key. A new wait after a timeout uses the new `timeout_seconds`. A new watch returns the task ID, pane, process ID and file paths. |
| `herdr_watch_status` | Without `id`: one line for each watch of the session, with the state, the elapsed time and the exit code. With `id`: one watch, its files and the last 2000 characters of its output. |
| `herdr_watch_stop` | Sends `SIGTERM` to the process group of one watch: `ask.py` and the `herdr` command that it waits on. The pane keeps running. No notification follows for a stopped watch. The id is the watch id or the 16-character key of its ledger task; a key stops the running attempt of the task, also after a re-arm, and the key of a task of an earlier session also works. Only a confirmed ledger stop keeps the task stopped. |
| `herdr_collect` | Returns one page of the task ledger with the finished replies that fit, and acknowledges them (section "The task ledger"). `show` (optional): the key of a collected task, to show its reply again. A coordinator session calls it before each report, until no ready reply remains. |
| `/herdr-watch [id]` | Shows the same list, or one watch, to the user. |

Each tool has `executionMode: "sequential"`. Pi runs it one at a time with the other tool calls of a batch, so a `prompt_file` that an earlier call of the batch writes is complete when the watch reads it.

### Parameters of `herdr_spawn`

| Parameter | Value | `spawn.py` gets |
| --- | --- | --- |
| `harness` | `pi` | `--harness` |
| `harness` in the full edition | Also `claude` or `agy` (the Antigravity CLI; see [`AGY.md`](../skills/herdr/AGY.md) of the herdr skill) | `--harness` | <!-- edition:full-line -->
| `role` | `researcher`, `scout`, `worker` or `reviewer`. `coordinator` is refused. | `--role` |
| `account` | Optional. `1`, `2` or `3`. With a name of the model table (in `model`, or named by the role models in force or `models.json`): that account of its row, for one launch. `spawn.py` refuses it with an exact model ID. | `--account` |
| `account` for `claude` | `1`, `2` or `3`: the pane starts `claude1`, `claude2` or `claude3`. | `--account` | <!-- edition:full-line -->
| `model` | Optional only when `models.json` of the herdr skill names a model for the role and the harness. Without a model, `spawn.py` starts no `pi` pane, and the tool returns its exit 2 with the message. | `--model` |
| `model` in the full edition | The same for a `claude` pane. An `agy` pane starts with the default model of `agy`. | `--model` | <!-- edition:full-line -->
| `thinking` | Optional. `off`, `minimal`, `low`, `medium`, `high`, `xhigh` or `max` | `--thinking` |
| `cwd` | Required. The absolute working directory of the new agent. | `--cwd` |
| `prompt` or `prompt_file` | Exactly one. The task. | nothing; `ask.py` sends it |
| `timeout_seconds` | Default 1500 | nothing; `ask.py --timeout` |
| `label` | Optional short text for the notification | nothing |
| `result_file` | In a terminal of the Herdr app: the result file of the task. The watcher waits for it, and `herdr_collect` shows its verdict line. A file with content is refused. | nothing; `watch.py --register --result` |
| `reviews` | Role `reviewer` only, in a terminal of the Herdr app: what the task reviews, as one full commit hash, range `<a>..<b>` of full hashes, task key or pane address. A short hash, a branch or a tag becomes the full hash when the repository of the pane has it. `HEAD`, `@` and each other text stay as given. | nothing; `watch.py --register --reviews` |
| `round` | Role `reviewer` only, in a terminal of the Herdr app: the number of the review round, 1 to 99 | nothing; `watch.py --register --round` |
| `unattended` | Default false. Claude write roles only. | `--unattended` | <!-- edition:full-line -->
| `strict` | Default false | `--strict` |
| `extra_args` | Optional list of native arguments of the harness | the list after `--` |

The extension runs `python3 spawn.py` with an argument list. No shell runs. The working directory of the process is the working directory of the session.

### Errors of `herdr_spawn`

These checks fail before any process starts. The tool throws an error:

- The role `coordinator`. A coordinator is a primary session, not a task session. For a coordinator handoff, use `/handoff_coordinator`, or run `handoff.py --file <handoff.md>` one time in `bash` (`SPAWN.md` of the skill). Do not start a coordinator with `spawn.py` or `herdr_spawn`.
- A `cwd` that is not an absolute path.
- A `reviews` or `round` of another form, or for another role than `reviewer`.
- Both or neither of `prompt` and `prompt_file`, an empty prompt, or a bad `timeout_seconds`.
- `--unattended` in `extra_args`. It is an option of `spawn.py`: set `unattended` to true.
- No `spawn.py`, or no `ask.py` beside it.

These cases return an error result (`isError: true`). No watch starts:

| Case | The result names |
| --- | --- |
| Exit 1: the start failed. | The exit code, its meaning, the last 2000 characters of the standard error and of the output |
| Exit 1 of an `agy` pane: an unconfirmed role turn can leave the pane open. | The same | <!-- edition:full-line -->
| Exit 2: an input is not valid. Nothing was started. | The same |
| Exit 2 of a `claude` pane: Claude Code does not trust the folder. Nothing was started. | The same. The standard error names the folder and the step of the user. | <!-- edition:full-line -->
| Exit 4: the agent stopped at a startup question. The pane stays open. | The same, the pane id, the name, and a line that says that the question is the screen text at the end of the standard error. `spawn.py` prints that screen. The line names `last-reply.py` for an empty text. No `close:` command: the pane waits for the decision of the user. |
| Exit 0, but no JSON line with `name` and `pane_id` | The same |
| `spawn.py` runs longer than 180 seconds | The same. The extension sends `SIGTERM` to the process group of `spawn.py`, and `SIGKILL` after 5 seconds when it still runs. A new pane can stay open without a task. |
| The user stops the tool call while `spawn.py` runs | The same. The extension sends `SIGTERM` to the process group of `spawn.py`, and `SIGKILL` after 5 seconds when it still runs. A new pane can stay open without a task. |

The details of an error result hold `spawn` (the facts, or null), `exitCode`, `signal`, `timedOut` and `aborted`.

A relative `prompt_file` is read from the working directory of the session. The extension copies the prompt into the task directory, so a later change of the file has no effect.

The task ids are `w1`, `w2` and so on, in the order of the start.

## Files

Each session that starts a watch makes one state directory `herdr-watch-<random>` in the temporary directory of the system. Each watch has one directory in it:

| File | Content |
| --- | --- |
| `<task>/prompt.md` | The prompt |
| `<task>/stdout.txt` | The output of `ask.py`: a status line, then `--- reply ---` and the complete reply |
| `<task>/stderr.txt` | The error output of `ask.py` |

The extension passes `--max-chars 1000000` to `ask.py`. Without it, `ask.py` clips the reply at 8000 characters. The extension does not delete the state directory.

## The watch row

The `agy` part of this section is for the full edition only. <!-- edition:full-line -->

While a Herdr pane waits for other panes, one row shows each wait, for example `watch: tenant-pi/worker1 12m · tenant-pi/reviewer1 3m`. With more than three waits, the row gives the count and the longest time. With no wait, the row is absent.

- In Pi, `herdr-watch` shows the row directly above the editor in the terminal interface only. It reads the watch records at session start and every 10 seconds. Drawing the row makes no model request. The ledger check on the same timer can start a turn. The row includes `herdr_spawn`, `herdr_watch_start`, handoff children and waits from the shell of this pane.
- In Claude Code, the row is in the kit panel above the prompt: the module `claude-code/hooks/panel.tsx` of the `tenantext` plugin, see [the Claude Code panel](claude-code.md#claude-code-panel). The panel reads the record folder when the session starts and then every 10 seconds, so the age stays current. The kit status line of Claude Code has no watch row. <!-- edition:full-line -->
- In `agy`, the row is the last row of the kit status line, `statusline-ops-footer.mjs`. Each run of the status line reads the folder one time (one `readdir`). <!-- edition:full-line -->

The waits write the records:

- On both backends, `ask.py` writes one record before the send or at the start of `--wait-only`.
- For a ledger task, `watch.py --task` writes the record in a background thread instead of its `ask.py` child. It keeps the record while it waits for a result file, even after Pi exits. A new session in the same pane sees the wait. An accepted successor sees it in its own pane when `--wait-only --handoff` follows or resumes the wait. If the thread fails, the wait continues without a row.
- `watch.py --pane <id> --file <path> [--timeout <seconds>]` writes the same record, waits until the file is a regular file and not empty, and exits 0 (124 after the timeout, 3600 seconds by default).
- `delegate.py` runs `spawn.py`, then `ask.py` and `watch.py --blocked` as child processes, so its send and its wait write these records.
- Each process removes its record at its normal exit. For `watch.py --task`, the main thread removes the record after any attempt to publish the ledger outcome. A slow removal can delay the end of the watcher process and Pi's notification. After a signal or an exit during a write, the next process that writes a record in that pane removes the leftover records and temporary files; a refresh removes only records. A killed follower can appear beside its replacement until its parent collects the exit status or the record expires.

| Part | Value |
| --- | --- |
| Path | `<state>/watches/<HC_TERMINAL_ID>+<HERDR_PANE_ID>/<pid>.json`: `<state>` is `HERDR_SKILL_STATE_DIR`, else `<XDG_STATE_HOME or ~/.local/state>/herdr-skill`. An unset variable is empty in the key, and each character other than `A-Z`, `a-z`, `0-9`, `_` and `-` becomes `_`. New folders mode `0700`, file mode `0600` |
| Fields | `watcher` (the pane variable of the writer), `target` (the watched pane), `name` (the `say` name of the target, else its name or ID), `started` (epoch seconds), `pid`, `timeout` (seconds). No prompt text and no reply text |

Each reader uses the pane variables from its own environment. `HC_TERMINAL_ID` names a Herdr app terminal. `HERDR_PANE_ID` names a Herdr 1 pane. The key keeps both variables to distinguish a nested pane from its outer terminal. Outside a Herdr pane, the reader checks no folder.

Pi uses the rules in `shared/watch-row.ts` of this package.
The Claude Code panel shares these rules: the plugin keeps a byte-equal copy in `claude-code/hooks/watch-row.ts`. <!-- edition:full-line -->
Each reader checks only its own folder. It removes a record only if the process is gone or the age exceeds the timeout by more than 10 minutes. Pi checks the process with signal zero.
The panel uses `/proc/<pid>` on Linux and `kill -0` elsewhere. Not verified: the panel check on macOS and the row in a live `agy` session. <!-- edition:full-line -->

## The notification

```text
<herdr-task-notification>
task: w1 (docs review)
pane: <pane>
status: reply
exit: 0
output file: <tmp>/herdr-watch-<random>/w1/stdout.txt
reply (first 412 characters):
pane=<pane> agent=pi status=idle cwd=<dir> elapsed=95s transcript=<file>
--- reply ---
<the reply of the pane>
</herdr-task-notification>
```

A notification for a pane that `herdr_spawn` started:

```text
<herdr-task-notification>
task: w2 (fix)
pane: <pane_id> (<project>-worker-1)
status: reply
exit: 0
output file: <tmp>/herdr-watch-<random>/w2/stdout.txt
reply (first 380 characters):
pane=<pane_id> agent=pi status=idle cwd=<dir> elapsed=240s transcript=<file>
--- reply ---
<the reply of the pane>
close: python3 <scripts>/close.py <pane_id>
</herdr-task-notification>
```

- The label is in parentheses after the task id, when the watch has one.
- The label, the pane id and the name are one line each. The extension replaces control characters, line breaks and bidirectional controls with a space. A label has at most 80 characters; a pane id and a name have at most 64. `ask.py` gets the pane as it was given.
- For a pane that `herdr_spawn` started, the `pane` line names the pane id and the name: `pane: <pane_id> (<name>)`. The last line before `</herdr-task-notification>` gives the command that closes the pane by its id: `close: python3 <scripts>/close.py <pane_id>`. `<scripts>` is the directory of the `spawn.py` that started the pane. Run it after you verify the result.
- After a timeout (exit 124) or a blocked status (exit 4), the notification has no `close:` line. The pane still works or waits for the user. Do not close it then.
- A watch from `herdr_watch_start` has only the pane that was given. Its notification has no name and no `close:` line.
- The notification holds at most 12000 characters of the output. Then one line says how many characters more are in the output file.
- When `stderr.txt` is not empty, a section `stderr` follows with its last 2000 characters.
- In the terminal, the message shows one headline and the first line of the reply. Expand the message to see all of it.
- When the session has a user interface, a short notice also tells the user that the pane finished.

### Status words

The private handoff uses the same exit codes but writes its own reason to the journal.
For exit 5, `draft hold or send timeout` means that no input appeared after a draft hold or a send timeout.
A visible but incomplete agy input prevents this reason. It does not prove delivery. <!-- edition:full-line -->
Recover the waits with `handoff.py --reconcile --attempt <id>` before adoption. See [Coordinator handoff](../skills/herdr/SPAWN.md#coordinator-handoff).

The `status` line gives the meaning of the exit code of `ask.py`. The extension reads the meanings from `contract.json` of the herdr skill:

| Exit | Status | What to do |
| --- | --- | --- |
| 0 | `reply` | Use the reply. |
| 0 | `no new reply, read the screen` | `ask.py` found no new reply in the transcript. The output holds the screen tail. Read it. Do not send the prompt again before you know why. |
| 0 | `no transcript path, read the screen` | Herdr gave no transcript path for the pane, so `ask.py` cannot read the reply. The output holds the screen tail. Read it. Possible causes: the Herdr integration of the harness is missing in the agent directory of the pane, the pane runs without `HERDR_SOCKET_PATH`, or the transcript file does not exist yet. For a Pi pane and a watch with a prompt (`herdr_spawn` or `herdr_watch_start`), `ask.py` first reads the session file of the pane on disk when exactly one file matches the prompt (a prompt of 20 characters or more); then the status is `reply` and a `note:` line names the file. `ask.py` keeps the path of that file in the pane record. A wait-only watch and `last-reply.py` then read the file that an earlier prompt in this pane found, when the record of the pane id, the agent name, the Pi harness and the header `cwd` of the file still agree. They also refuse the file when its header time is earlier than the pane record, or when another session file of the same folder has a later header time (after `/new`, `/resume` or a restart in the pane, or a later session in the same cwd). This status remains when no file or more than one file matches, after a stall of Herdr, and for a wait-only watch of a Pi pane with no earlier match. See [the Herdr Pi integration](../../../docs/herdr-setup.md#the-herdr-pi-integration). |
| 0 | `cannot read transcript, read the screen` | The transcript of the pane exists, but each read of it failed. The output holds the screen tail, not a reply. Read it. Do not send the prompt again before you know why. |
| 1 | `error, read the stderr file` | Read `stderr.txt`. For example, the session does not run inside a Herdr pane. |
| 2 | `usage error or bad target, nothing sent` | Check the pane id with `panes.py` of the herdr skill. |
| 3 | `busy, the pane works on another turn, nothing sent` | Start the watch again later. |
| 4 | `blocked on a question, read the screen` | Show the screen text to the user. Do not answer it yourself. |
| 4, agy | `blocked on a question, read the screen` | In a space with auto-approval on, an agy permission card does not end the watch (step 5 of "How it works"); a line `auto-approve:` in the stderr text says why a card was not answered. | <!-- edition:full-line -->
| 5 | `no turn started, read the screen` | Read the screen. Do not send the prompt again before you know why. |
| 6 | `API error, the transcript holds no other reply` | Read the commit of the agent. Send the task again only in a new pane. |
| 124 | `timeout, the pane still works` | The prompt was delivered. For a ledger task with a result file, a second notification follows when the file arrives. Otherwise, wait again with `wait_only`. |
| none | `killed by signal <name>` | Another process ended `ask.py`. The extension then sends `SIGTERM` to the process group of `ask.py`, so the `herdr` command that it waited on ends too. |

## Limits

- Without the task ledger, the watches live in the memory of the Pi process. A child process does not outlive its session. `session_shutdown` sends `SIGTERM` to each running watch: at quit, reload, new session, resume and fork. A hook on the exit of the Node process does the same when Pi exits without that event. After `SIGKILL` of Pi, a child runs until the timeout of `ask.py`, and no one reads its output.
- A stop or a shutdown ends only the wait. The pane keeps running, and the prompt can be delivered already. Read the reply later with `last-reply.py` of the herdr skill.
- A reload or a new session clears the old watch list. With a compatible `watch.py`, the session rebuilds the open waits that it may collect from the ledger. `herdr_watch_status` shows the new watch IDs.
- In print mode and JSON mode, Pi sends `session_shutdown` and exits when the run ends. A watch without a ledger task ends with Pi, and its notification does not arrive (source reading). A ledger watcher goes on; `herdr_collect` collects its reply later.
- A second prompt to a pane that works on a turn gets exit 3 from `ask.py`, and a second ledger registration for the same turn gets exit 3 from `watch.py --register`: no second send.
- The core names no session or transcript for a Pi pane. For it, the generation, the role and the turn count stand for the session.
- The identity check covers the session only for Claude Code. The core names no session or transcript for agy either, so the same holds for it. <!-- edition:full-line -->

Not verified: the task ledger in a live space, a real Pi restart and a real handoff; the tests use a fake `hc`.
Not verified: a real agy card. <!-- edition:full-line -->
Not verified: a live Pi session that starts a watch on a Herdr pane, takes a second prompt during the wait, and reads the notification. Not verified: a live `herdr_spawn` call that starts a real pane, gets control back after `spawn.py`, and closes the pane after the notification.

## Tests

`npm test` runs `test/herdr-watch.test.ts`. The test writes a fake `ask.py` and a fake `spawn.py` and passes their folder to the extension as `kitScripts`. The fake `ask.py` prints a given output and exits with a given code: 0, 1 to 6 or 124. It can wait for a gate file, and it can start a grandchild in its process group, like the `herdr` command of the real `ask.py`. The cases with a grandchild check that a stop, the exit hook and an external signal end it too. The fake `spawn.py` records its arguments and prints a JSON line, or exits with 1, 2 or 4. One case makes it ignore `SIGTERM`, so the `SIGKILL` step runs. Ledger tests use a fake `watch.py` and a fake `auto_approve.py` with `HC_TERMINAL_ID`. They check permission cards, collection during delivery, stops and the lifetime of the original watcher. They also check that a successor follows each inherited wait once, sends no prompt and wakes once for an outcome. `skills/herdr/tests/test_task_ledger.py` runs the real `watch.py` against a fake `hc` and a fake `ask.py` that count turns as herdr-core does. No test starts the real `ask.py`, the real `spawn.py` or a `herdr` command.
