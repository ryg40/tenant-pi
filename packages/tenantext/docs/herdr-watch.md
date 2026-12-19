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
2. `herdr_spawn` only: the extension runs `spawn.py` of the herdr skill and waits for it, at most 180 seconds. `spawn.py` starts the agent in a new pane and prints the pane id and the name. `herdr_spawn` starts no coordinators. In the full edition, `agy_skip.py` controls coordinator starts separately with `--coordinators`. When the task setting is on for the space, `spawn.py` gives non-interactive `agy` task panes `--dangerously-skip-permissions` and session-only `trustedWorkspaces` for the real `cwd`, and `herdr_spawn` reports `agy_skip: on` and `details.spawn.agy_skip: true` (warning: `agy` runs each command except its built-in denylist, reads and writes outside the work folder go through without a question, and the owner no longer sees the trust question for task panes in that space). When the start fails, the tool returns an error and stops here.
3. The extension writes the prompt to a file and starts `ask.py` of the herdr skill as a child process. The tool returns with a task id. It does not wait for the reply.
4. The session goes on. The owner can send other prompts.
5. `ask.py` sends the prompt to the pane, waits for the reply and exits.
   On exit 4 after a `BLOCKED:` line, the extension runs `auto_approve.py answer --pane <pane>` of the herdr skill (full edition only, when present): the same check as `watch.py --blocked`. When it answers an agy permission card in a space with auto-approval on (exit 0), the extension runs `ask.py --wait-only` with the time that is left, and the line of `auto_approve.py` goes to `stderr.txt`. Else the watch ends with exit 4. For an agy pane, the wait-only run gives the screen tail and the status `no transcript path, read the screen`: read the result file of the task.
6. The extension sends one custom message of the type `herdr-watch` into the session. When Pi is idle, the message starts a turn. When a turn runs, the message waits as a follow-up until that turn ends.

The extension starts no process when it loads. A pane or a watch starts only from a tool.

## The task ledger

In a terminal of the Herdr app (`HC_TERMINAL_ID` is set) with `watch.py` beside `ask.py`, each watch is also a task in the ledger of the space. The ledger is one private file per space under the state folder of the herdr skill: mode 600, a lock, an atomic replace. `delegate.py` writes the same ledger.

1. Before the send, `watch.py --register` records the task: the pane with its creation time (the generation), parent, role, space and turn, the coordinator terminal that owns it, the result file and the deadline. A pane has one open or final task per turn: a second registration for the same turn names the first task and records nothing. A registration for a pane that another coordinator started needs the authority of a collect (below).
2. A watcher process, `watch.py --task <key>`, in a session of its own, sends the task one time and waits. Before the send and before it takes the reply, it compares the live terminal with the record: generation, parent, space, role and role label, turn, and the Claude Code session where the core gives one. On a mismatch it reads nothing and records the cause. It writes the outcome, with an outcome id, to the folder of the task, then to the ledger: ready, or blocked with the cause. `session_shutdown` and the exit of Pi do not stop it; a reboot does, and the next collect lists the task as blocked.
3. In a live session the notification arrives as before (steps 5 and 6). It holds the reply only when the watcher ended with exit 0 and its outcome file names it; on an error exit it has the cause and no reply text.
4. `herdr_collect` (`watch.py --collect`) checks each task against its live terminal and the outcome turn, and returns one page: the ledger (requested, done with proof, running, blocked with the decision, next check) and the finished replies that fit. The page stays below the output limit of the extension. A long reply comes as its file path, its size and a part; the page says how many ready replies wait for the next call. The extension then acknowledges the shown outcomes (`watch.py --ack KEY:OUTCOME,...`), and only then a task is collected. A shown reply without the acknowledgment comes again at the next collect, marked as shown before. A proof file that cannot be read gives a blocked row and no acknowledgment. `herdr_collect` with `show` gives a collected reply again.
5. At a session start (a restart, a reload, a new or a resumed session) with a UI, the extension runs a peek of the ledger. When this pane may collect open tasks, a notice waits for the next turn. It starts no turn, reads no reply, starts no watcher and sends no input.

A task is read and changed only by its owner terminal, by the accepted successor of the owner in the handoff journal (`handoffs.jsonl` beside the handoff file of the coordinator record of the successor), or, when the owner terminal has ended, by a coordinator pane whose record of `init.py` or `spawn.py` names the same space. A terminal with a task role label or a task role name holds no coordinator authority. A record that stores the `created_ms` of its terminal counts only for that terminal.

Delivery counts by outcome id, not by task key: a timeout or blocked notice never stands for a later reply. When `herdr_collect` took a reply while its notification waited in the queue, the notification names the task and does not repeat the reply.

A wait-only watch answers a permission card only for a ledger task that this session registered with its prompt and whose send the ledger records with a turn count. A wait for the task of another session or owner, for a pane with no task, or after a refused send answers no card, also when the ledger cannot record it. The card must be in the output of the current attempt of the task. While it waits for a result file, the watcher of a sent task answers each agy permission card of its pane in a space with auto-approval on, also a card of a later turn. When `watch.py --register` refuses because it cannot check the identity of the caller or of the pane, the tool fails and starts no ordinary wait. `herdr_watch_stop` marks the watch stopped before it signals the watcher: no notification and no turn follow, and the tool says so when the ledger did not record the stop. A watch whose ledger task is stopped, also by another session, ends with no notification.

herdr-core counts a turn when it ends: the status leaves working. A pane in any status but working and blocked has ended its turn. The wait of a task ends at the count after its send. A card in the task turn keeps the task, so a wait-only watch after the approval reads the end of the same work, also when that work ended before the wait. A second card in that work keeps the task only when the wait-only watch starts while the pane shows that card; after more turns, the count cannot tell one more approval from a later turn. Then a wait-only watch on a pane whose newest task is a file task is refused and names the result file: read the file, then stop the task. A wait-only watch on a pane that works on a new turn gets a new task. A task whose send has no turn count gets no wait. After a refused send (`NOT SENT:` in the output), send the prompt again, as a new task; that send retires the unsent task of the same pane. When the delivery is not known, read the pane with `last-reply.py` before any second send.

A collected or stopped task leaves the ledger 7 days after its end, with its task folder (prompt, outputs and outcome). When the ledger cannot record a task, the watch runs as before and its start line says that a restart loses the reply.

## Requirements

The kit does not install or check these host tools:

- The `herdr` command. `ask.py` uses it.
- Python 3 as `python3` on `PATH`.
- The scripts of the herdr skill.
- A Pi session that runs inside a Herdr pane. `ask.py` stops when `HERDR_ENV` is not `1`.

The extension looks for the scripts of the skill in this order:

1. `$HERDR_SKILL_DIR/scripts/`, when `HERDR_SKILL_DIR` is set. Then no other place is searched.
2. `~/.agents/skills/herdr/scripts/`, the installed skill. When this path resolves into the kit copy, as after `install.sh` of the herdr skill, the extension skips it: the kit copy is the same folder.
3. `skills/herdr/scripts/` of this package, the kit copy.

`herdr_watch_start` takes the first directory with `ask.py`. `herdr_spawn` takes the first directory with `spawn.py`, and then uses `ask.py` and `close.py` of the same directory. When a script is not found, the tool fails with an error that names each searched path. No process starts then.

## Tools and the command

| Name | What it does |
| --- | --- |
| `herdr_spawn` | Starts a task session with `spawn.py`, then starts a watch on its pane. Parameters: see the next section. The call returns when `spawn.py` has started the pane: after about 10 to 60 seconds, at most 180 seconds. Then the watch runs in the background. Returns the spawn facts (pane id, name, model, thinking level, placement), the task id, the process id and the file paths. |
| `herdr_watch_start` | Starts a watch. Parameters: `pane` (pane id or agent name), `prompt` or `prompt_file` (exactly one), or `wait_only: true` with neither, `timeout_seconds` (default 1500), `label` (optional short text), `result_file` (in a terminal of the Herdr app: the watcher waits for this file; a file with content is refused). With `wait_only`, `ask.py` runs with `--wait-only`: it sends no prompt and gives the last reply when the pane settles. A `wait_only` call on a ledger task waits again with the new `timeout_seconds`. Returns the task id, the pane, the process id and the file paths. |
| `herdr_watch_status` | Without `id`: one line for each watch of the session, with the state, the elapsed time and the exit code. With `id`: one watch, its files and the last 2000 characters of its output. |
| `herdr_watch_stop` | Sends `SIGTERM` to the process group of one watch: `ask.py` and the `herdr` command that it waits on. The pane keeps running. No notification follows for a stopped watch. The id is the watch id or the 16-character key of its ledger task; a key stops the running attempt of the task, also after a re-arm, and the key of a task of an earlier session also works. The ledger keeps the task stopped. |
| `herdr_collect` | Returns one page of the task ledger with the finished replies that fit, and acknowledges them (section "The task ledger"). `show` (optional): the key of a collected task, to show its reply again. A coordinator session calls it before each report, until no ready reply remains. |
| `/herdr-watch [id]` | Shows the same list, or one watch, to the user. |

Each tool has `executionMode: "sequential"`. Pi runs it one at a time with the other tool calls of a batch, so a `prompt_file` that an earlier call of the batch writes is complete when the watch reads it.

### Parameters of `herdr_spawn`

| Parameter | Value | `spawn.py` gets |
| --- | --- | --- |
| `harness` | `pi`, `claude` or `agy` (the Antigravity CLI; see `SPAWN.md` of the herdr skill, section "The agy harness") | `--harness` |
| `role` | `researcher`, `scout`, `worker` or `reviewer`. `coordinator` is refused. | `--role` |
| `account` | Optional. `1`, `2` or `3`, claude only: the pane starts `claude1`, `claude2` or `claude3`. | `--account` |
| `model` | Optional only when `models.json` of the herdr skill names a model for the role and the harness. Without a model, `spawn.py` starts no `pi` or `claude` pane, and the tool returns its exit 2 with the message. An `agy` pane starts with the default model of `agy`. | `--model` |
| `thinking` | Optional. `off`, `minimal`, `low`, `medium`, `high`, `xhigh` or `max` | `--thinking` |
| `cwd` | Required. The absolute working directory of the new agent. | `--cwd` |
| `prompt` or `prompt_file` | Exactly one. The task. | nothing; `ask.py` sends it |
| `timeout_seconds` | Default 1500 | nothing; `ask.py --timeout` |
| `label` | Optional short text for the notification | nothing |
| `result_file` | In a terminal of the Herdr app: the result file of the task. The watcher waits for it, and `herdr_collect` shows its verdict line. A file with content is refused. | nothing; `watch.py --register --result` |
| `unattended` | Default false. Claude write roles only. | `--unattended` |
| `strict` | Default false | `--strict` |
| `extra_args` | Optional list of native arguments of the harness | the list after `--` |

The extension runs `python3 spawn.py` with an argument list. No shell runs. The working directory of the process is the working directory of the session.

### Errors of `herdr_spawn`

These checks fail before any process starts. The tool throws an error:

- The role `coordinator`. A coordinator is a primary session, not a task session. For a coordinator handoff, use `/handoff_coordinator`, or run `handoff.py --file <handoff.md>` one time in `bash` (`SPAWN.md` of the skill). Do not start a coordinator with `spawn.py` or `herdr_spawn`.
- A `cwd` that is not an absolute path.
- Both or neither of `prompt` and `prompt_file`, an empty prompt, or a bad `timeout_seconds`.
- `--unattended` in `extra_args`. It is an option of `spawn.py`: set `unattended` to true.
- No `spawn.py`, or no `ask.py` beside it.

These cases return an error result (`isError: true`). No watch starts:

| Case | The result names |
| --- | --- |
| Exit 1: the start failed. An unconfirmed `agy` role turn can leave the pane open. | The exit code, its meaning, the last 2000 characters of the standard error and of the output |
| Exit 2: an input is not valid. Nothing was started. | The same |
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

## The watch row of Claude Code and agy

The `agy` part of this section is for the full edition only.

Claude Code and `agy` have no watch tool: a coordinator there waits with `ask.py` or `watch.py` of the herdr skill in a background shell. While such a wait runs, one row names each wait, for example `watch: tenant-pi/worker1 12m · tenant-pi/reviewer1 3m`. With more than three waits, the row gives the count and the longest time. With no wait, the row is absent.

- In Claude Code, the row is the first row of the kit panel above the prompt: the module `claude-code/hooks/panel.tsx` of the `tenantext` plugin, see [the Claude Code panel](../README.md#claude-code-panel). The panel reads the record folder when the session starts and then every 10 seconds, so the age stays current. The kit status line of Claude Code has no watch row.
- In `agy`, the row is the last row of the kit status line, `statusline-ops-footer.mjs`. Each run of the status line reads the folder one time (one `readdir`).

The waits write the records:

- `ask.py` writes one record when its wait begins (with a prompt: before the send, because the send already waits for the turn; with `--wait-only`: at the start of the wait), on both backends.
- `watch.py --pane <id> --file <path> [--timeout <seconds>]` writes the same record, waits until the file is a regular file and not empty, and exits 0 (124 after the timeout, 3600 seconds by default).
- `delegate.py` runs `spawn.py`, then `ask.py` and `watch.py --blocked` as child processes, so its send and its wait write these records.
- Each one removes its record when it ends, on each exit path. A kill by a signal leaves the file. The status line, or the next wait in the same pane, then removes it, because its process is gone.

| Part | Value |
| --- | --- |
| Path | `<state>/watches/<HC_TERMINAL_ID>+<HERDR_PANE_ID>/<pid>.json`: `<state>` is `HERDR_SKILL_STATE_DIR`, else `<XDG_STATE_HOME or ~/.local/state>/herdr-skill`. An unset variable is empty in the key, and each character other than `A-Z`, `a-z`, `0-9`, `_` and `-` becomes `_`. New folders mode `0700`, file mode `0600` |
| Fields | `watcher` (the pane variable of the writer), `target` (the watched pane), `name` (the `say` name of the target, else its name or ID), `started` (epoch seconds), `pid`, `timeout` (seconds). No prompt text and no reply text |

The key holds both pane variables because the panel and the status line know their pane only from the environment. The Claude Code panel reads the environment of the Claude Code process. `agy` starts its status line command with its own environment. So both have the same `HC_TERMINAL_ID` (a pane of the Herdr app) or `HERDR_PANE_ID` (a Herdr 1 pane) as the `ask.py` that the agent runs (not verified in a live `agy` session). The status line input on stdin names no pane. A pane of one backend inside a terminal of the other inherits the outer variable, and the second variable keeps its key apart. A reader reads only the folder of its own key, so it never shows the wait of another pane. It removes a record whose process is gone, or whose start is more than its timeout plus 10 minutes ago, and leaves every other file. The panel checks a process on Linux with `/proc/<pid>`, and elsewhere with `kill -0` (not verified on macOS).

In Pi, `herdr_watch_start` and `herdr_spawn` run `ask.py` too, so the same record exists during a Pi watch. No Pi row reads it. When `session_shutdown` stops a watch with `SIGTERM`, its record stays in the folder of the Pi pane until the next wait, the Claude Code panel or the `agy` status line in that pane removes it.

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

The `status` line gives the meaning of the exit code of `ask.py`. The extension reads the meanings from `contract.json` of the herdr skill:

| Exit | Status | What to do |
| --- | --- | --- |
| 0 | `reply` | Use the reply. |
| 0 | `no new reply, read the screen` | `ask.py` found no new reply in the transcript. The output holds the screen tail. Read it. Do not send the prompt again before you know why. |
| 0 | `no transcript path, read the screen` | Herdr gave no transcript path for the pane, so `ask.py` cannot read the reply. The output holds the screen tail. Read it. Possible causes: the Herdr integration of the harness is missing in the agent directory of the pane, the pane runs without `HERDR_SOCKET_PATH`, or the transcript file does not exist yet. For a Pi pane and a watch with a prompt (`herdr_spawn` or `herdr_watch_start`), `ask.py` first reads the session file of the pane on disk when exactly one file matches the prompt (a prompt of 20 characters or more); then the status is `reply` and a `note:` line names the file. `ask.py` keeps the path of that file in the pane record. A wait-only watch and `last-reply.py` then read the file that an earlier prompt in this pane found, when the record of the pane id, the agent name, the Pi harness and the header `cwd` of the file still agree. They also refuse the file when its header time is earlier than the pane record, or when another session file of the same folder has a later header time (after `/new`, `/resume` or a restart in the pane, or a later session in the same cwd). This status remains when no file or more than one file matches, after a stall of Herdr, and for a wait-only watch of a Pi pane with no earlier match. See [the Herdr Pi integration](../../../docs/herdr-setup.md#the-herdr-pi-integration). |
| 1 | `error, read the stderr file` | Read `stderr.txt`. For example, the session does not run inside a Herdr pane. |
| 2 | `usage error or bad target, nothing sent` | Check the pane id with `panes.py` of the herdr skill. |
| 3 | `busy, the pane works on another turn, nothing sent` | Start the watch again later. |
| 4 | `blocked on a question, read the screen` | Show the screen text to the user. Do not answer it yourself. In a space with auto-approval on, an agy permission card does not end the watch (step 5 of "How it works"); a line `auto-approve:` in the stderr text says why a card was not answered. |
| 5 | `no turn started, read the screen` | Read the screen. Do not send the prompt again before you know why. |
| 6 | `API error, the transcript holds no other reply` | Read the commit of the agent. Send the task again only in a new pane. |
| 124 | `timeout, the pane still works` | The prompt was delivered. Wait, then read the reply with `last-reply.py` of the herdr skill. |
| none | `killed by signal <name>` | Another process ended `ask.py`. The extension then sends `SIGTERM` to the process group of `ask.py`, so the `herdr` command that it waited on ends too. |

## Limits

- Without the task ledger, the watches live in the memory of the Pi process. A child process does not outlive its session. `session_shutdown` sends `SIGTERM` to each running watch: at quit, reload, new session, resume and fork. A hook on the exit of the Node process does the same when Pi exits without that event. After `SIGKILL` of Pi, a child runs until the timeout of `ask.py`, and no one reads its output.
- A stop or a shutdown ends only the wait. The pane keeps running, and the prompt can be delivered already. Read the reply later with `last-reply.py` of the herdr skill.
- After a reload or in a new session, the list of watches is empty. The notifications that arrived stay in the session. The task ledger keeps the tasks: `herdr_collect` lists them.
- In print mode and JSON mode, Pi sends `session_shutdown` and exits when the run ends. A watch without a ledger task ends with Pi, and its notification does not arrive (source reading). A ledger watcher goes on; `herdr_collect` collects its reply later.
- A second prompt to a pane that works on a turn gets exit 3 from `ask.py`, and a second ledger registration for the same turn gets exit 3 from `watch.py --register`: no second send.
- The identity check covers the Claude Code session only: the core names no session or transcript for Pi and agy. For them, the generation, the role and the turn count stand for the session.

Not verified: the task ledger in a live space, a real Pi restart, a real handoff and a real agy card; the tests use a fake `hc`. Not verified: a live Pi session that starts a watch on a Herdr pane, takes a second prompt during the wait, and reads the notification. Not verified: a live `herdr_spawn` call that starts a real pane, gets control back after `spawn.py`, and closes the pane after the notification.

## Tests

`npm test` runs `test/herdr-watch.test.ts`. The test writes a fake `ask.py` and a fake `spawn.py` and selects them with `HERDR_SKILL_DIR`. The fake `ask.py` prints a given output and exits with a given code: 0, 1 to 6 or 124. It can wait for a gate file, and it can start a grandchild in its process group, like the `herdr` command of the real `ask.py`. The cases with a grandchild check that a stop, the exit hook and an external signal end it too. The fake `spawn.py` records its arguments and prints a JSON line, or exits with 1, 2 or 4. One case makes it ignore `SIGTERM`, so the `SIGKILL` step runs. Two cases write a fake `watch.py` and a fake `auto_approve.py` and set `HC_TERMINAL_ID`: a session start starts no turn, no watcher and no input; a wait-only watch answers no permission card after an earlier send through the ordinary path, for a task of no send or after a refused send, and answers it for a task that this session sent, from the output of the current attempt; a notification that waits while `herdr_collect` takes its reply does not repeat it; a stop by key or id, a stop by key after a re-arm and a stop by another session give no notification; a ledger watcher outlives `session_shutdown`. `skills/herdr/tests/test_task_ledger.py` runs the real `watch.py` against a fake `hc` and a fake `ask.py` that count turns as herdr-core does. No test starts the real `ask.py`, the real `spawn.py` or a `herdr` command.
