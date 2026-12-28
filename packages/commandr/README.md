# Commandr

Commandr lists Herdr app questions and shows who would answer them. This version only simulates decisions. It sends no answers.

`pass`, `queue` and `status` call no model. Separate commands [measure what Commandr would do](EVALUATION.md): a dry run with a judge, a head start test and a recorder. Only `dryrun` and `headstart` call a model, and only one whose address you set.

For other programs, [`export`](#exports) writes what these commands know into files, without the text of a question.

It also keeps the [standing orders](#standing-orders) of the owner: one text that all coordinators of this machine, or of each machine that you name, read.

And it runs [one heavy program at a time](#heavy-programs), each with a time limit.

Two commands only look: [`watch` and `fleet`](#watch-the-spaces) show what happens in the spaces of the Herdr app, how large the sessions are and what is left of each account.

Two commands carry [requests to Commandr and its orders](#requests-to-commandr-and-its-orders) to the spaces: `tell` and `order-space`. Neither carries a word of the owner.

It can also keep [a daily copy](#a-daily-copy) of folders of another machine.

## Install and check

1. Install Node 24. The command needs `node` on `PATH` but no npm dependencies.
2. Select `commandr` during a kit install or upgrade. Keep the other modules that you use in the selection.
3. Run `commandr doctor`. Use `~/.local/bin/commandr` if your shell cannot find the command.

The [installer](../../INSTALL.md#optional-modules) links `~/.local/bin/commandr` to this clone. `--with all` leaves it out. The install starts no service, timer or mode. It reads no questions.

If `node` on `PATH` is not Node 24, Commandr looks for Node 24 in nvm, fnm, Volta, asdf and Homebrew. It uses the newest Node 24 it finds. Set `COMMANDR_NODE` to the path of a Node 24 executable to replace this search.

`doctor` checks Node, the files of the package, the local folders, the settings and the locks that a pass cannot recover. It also checks that `python3` starts and loads the Python parts, and the settings of `watch`, `heavy`, `copy` and `tell`, without starting one of them. It does not look for `hc`, `ssh` or `rsync`. It shows whether a judge and a head start model are set, but does not contact them. Of the judge address it shows only the scheme, the host and the port. It makes no changes or remote calls. It reports a missing input folder as an empty input. A missing state folder is normal if the first pass can create it. A failed check gives a nonzero exit code.

## Read questions

Warning: A pass keeps question text, options and permission details after the original records disappear. Keep the state folder private and outside the checkout.

1. Run `commandr pass`. One pass reads the available records and updates the local store.
2. Run `commandr queue`. The queue groups open questions by machine and space. `--json` gives them without their text.
3. Run `commandr status`. The JSON output includes the last pass, counts, read errors and store problems. Before the first pass, or when the questions cannot be listed, each count is `null` and `unknown` says why.

A pass checks the store before it writes. In these cases it writes nothing and gives exit code 1:

- The store folder, `questions/`, `journal.jsonl`, `staged.json`, `pass.lock` or `pass.lock.takeover` is a symbolic link or has the wrong file type.
- `journal.jsonl` is a hard link at the start of the pass: the file has a second name.
- The store overlaps the input folder.
- A newer Commandr wrote the store, or a file of the store cannot be read, so its format is not known (see [Versions of a store](#versions-of-a-store)).

Warning: Do not make hard-link backups of the store during a pass. A link made after the journal check can share the next append and permission change.

A symbolic link at `machines.json` or at a question file does not stop a pass. When the pass writes that file, it replaces the link. The target of the link does not change. Commandr reads through a link at these files and at `settings.json`.

`queue` and `status` read the store without updating it. Neither command refreshes the questions. `queue` ends with a warning for each machine whose questions can be missing or be over. The causes are those of [`doubt`](#exports), for example `no reading` for a machine that the last pass did not read. The questions of a machine that you no longer read stay open. Commandr does not close them, because a shell with other settings would then close real ones.

A pass compares the end of a question with the clock of the machine that it came from. When that clock differs from the one here by more than 5 seconds, the machine has the cause `the clocks differ`: set the clocks right. The simulation treats spaces as joined for classification only. `pass` has no judge, so a question that needs a vote stays with you. A recommendation is not an answer.

## Standing orders

A standing order is a text that you type once and that the coordinators of all spaces, or of the projects that you name, then follow. Run these commands in your own terminal:

| Command | Effect |
| --- | --- |
| `commandr order add --all "<text>"` | Gives an order to all spaces. |
| `commandr order add --project <name>,<name> "<text>"` | Gives an order to the named projects. A name is a space or a repository folder. |
| `commandr order list` | Shows the open orders. `--history` also shows the replaced and ended ones. |
| `commandr order add --all --machine <machine>,<machine> "<text>"` | Gives an order here and on the named machines. `--machine all` takes each machine of the list below. |
| `commandr order replace <id> "<text>"` | Gives a new order in place of an old one, on the same machines. It keeps the scope unless you name another one. |
| `commandr order end <id>` | Ends an order, on the same machines. |
| `commandr order send <id> --machine <machine>` | Repeats an order, or its end, for a machine that did not get it. |

There is no default scope. Without a text, the command asks for it, so you need no shell quotes. It shows the exact text, the scope and the machines, and writes only after you type `yes`. Without a terminal, `add`, `replace`, `end` and `send` refuse; an agent can run `list`. One exception needs no terminal: `receive-row`, the receiving side for other machines (see "Limits").

Then the command tells each live coordinator that it showed before your `yes` through `hc send` that the order exists. It looks for them again after the `yes`: a pane that closed, is now another terminal, or left its space gets nothing. A coordinator that is new since the question gets nothing either. The command names each one that it did not reach. It sends nothing to a pane that shows a question, holds text in its input, has an open panel or runs on another machine. When a message starts no turn, the command says so and does not send it again. These coordinators read the file at their next start or report, on another machine only the file of that machine.

### Orders for other machines

Without `--machine`, an order stays on this machine. With it, you type the order and `yes` one time here, and each named machine gets the same order with the same ID.

1. Write the SSH names of your machines to `~/.config/herdr-skill/machines.json`, for example `{"machines": ["local", "<host>"]}`. `local` is this machine; it always gets the order. The command takes no other name.
2. Check that `ssh <host>` works without a password, and that the kit there has a `commandr` with this function.
3. Give the order with `--machine`.

The command connects with `ssh -o BatchMode=yes` and sends the order as data on the standard input, never as a part of a shell command. The other machine writes the order into its own file. Then it tells its own coordinators, with the same checks as here.

The command names each machine that did not confirm: not reachable, no `commandr`, an older one, or no answer in time. The exit code is then not 0, and the output shows the `send` command for this machine only. A repeat never writes an order twice. It also closes the earlier orders that this one replaced, also when an old one arrives late.

An order from another machine can close or replace only orders that came from the same machine. An order that you gave here, or one from a third machine, stays open, and the output of the command says so. So give a freeze, a hold and the end of one on the machine where it counts. Role models in an order count only on the machine where you gave it.

`send`, `replace` and `end` compare the machines of the order with the present `machines.json`. A machine that you removed there gets nothing, and the command names it.

Replace or end an order on the machine where you gave it. On the others, `list` shows it with `from <machine>`, and the command refuses. `from` is the host name of the sending machine: after a new host name, its older orders stay open there. If that machine is gone, give a new order that says the opposite: a later order beats an earlier one.

If a command stops with "is in use" each time, a crash can have left both the lock `orders.jsonl.lock` and its takeover file `orders.jsonl.lock.takeover`. The message names their folder. Stop every order command on this machine, and give no order from another machine to it. Then remove these two files there, and never `orders.jsonl` itself.

Limits:

- The terminal and the typed `yes` stop an agent that runs the command in its normal shell. They do not prove who typed: a program that opens its own terminal, or any program of your account that writes the file, can add an order. Check with `commandr order list --history`.
- `commandr order receive-row` is the receiving side for other machines. It needs no terminal and asks nothing. It takes one complete order from its standard input and checks only its form. It does not prove that you typed the order, that the sending machine asked you, or which machine sent it. Any program that can run a command as you on that machine can use it. Do not run it yourself.
- If you start to type in a pane after the check of its input, `hc` waits up to 60 seconds after your last key. Then it sends the message together with your text.
- A panel of Claude Code that opens after the last look at a pane does not stop the message.
- An order never permits a public release, a deletion of data, a payment or a change of a secret. It adds no step to `~/.config/herdr-skill/permissions.json`, but it can forbid one, for example with a freeze.

The file is `~/.config/herdr-skill/orders.jsonl` (or under `XDG_CONFIG_HOME`), with mode `0600`. Each line holds one full state of an order: `id`, `at` (UTC), `text`, `scope` (`"all"` or a list of names) and `state` (`open`, `replaced` or `ended`), then also `closed_at` and `replaced_by`. `machines` names the other machines of the order, `replaces` the earlier orders that it replaces, and `from` the machine that sent it. The last line of an ID counts, and an order in the `replaces` of another one with the same `from` is closed. The command only adds lines, one command at a time (`orders.jsonl.lock`). A line that it cannot read hides no other order; `list` gives its number.

## Heavy programs

A build, a test suite, a browser run or a measurement can take the whole computer. `commandr heavy` lets only one of them run at a time. It needs `python3`.

| Command | Effect |
| --- | --- |
| `commandr heavy run <kind> -- <command...>` | Waits until no other heavy program runs, then runs the command. The kind is `build`, `test`, `browser` or `measure`; `status` shows it. |
| `commandr heavy run --limit <seconds> <kind> -- <command...>` | The same with another limit, up to `maxLimit`. |
| `commandr heavy status` | Shows who runs, for how long, with which limit and how much CPU, and how many programs wait. It stops nothing. |

At its limit the command gets SIGTERM, and SIGKILL after 10 seconds, with all processes of its group. The exit code is then 124. If a process still lives after SIGKILL, the next program can start all the same, and the command tries to write a message about it to stderr. The time in the queue does not count. The other exit codes are that of the command, 2 for bad input, 126 or 127 when the command cannot start, and 128 plus the signal number after a signal.

- When the command ends, the processes that it left in the background of its group end too. A process that made a session of its own, such as a daemon, goes on.
- When `commandr heavy run` is killed, a second process ends the command and then frees the lock. If both are killed at the same moment, the lock is free but the command goes on.
- The waiting programs have no order: each one tries once a second.
- `scripts/worktree_check.py` of this kit follows the same rule for the `.holder` file below, but it goes on without a record when something else is there.
- `scripts/worktree_check.py` always takes the default lock file. It does not read `heavy.lock` of the settings: when you change that, the check and `commandr heavy` can run at the same time.
- Do not start it through `commandr heavy run`. It takes the same lock by itself. It stops with a message when it tries to take the lock, which can be after its wait for a low load.
- If `node` on `PATH` is older than 22.15, SIGKILL of `commandr` does not reach the command. The limit still ends it.

A program that takes the lock by itself, for example with `flock`, keeps the others out too. `status` shows it with "no limit". The number that waits counts the other programs that `status` can see with the lock file open; a program and the one that started it count as one. The CPU use counts the processes of the holder that still live at the end of the sample of one second. On Linux, the limit and the time are "unknown" when the process started more than a second after its record was written, because the record is then from an earlier process with the same number. On macOS, `status` knows only a holder that wrote its record beside the lock; the CPU use and the number that waits are "unknown" there.

The settings are optional. They are in `settings.json` in the store, here with the defaults, in seconds:

```json
{"heavy": {"lock": "~/.cache/heavy-jobs/heavy.lock", "limit": 600, "maxLimit": 3600}}
```

Programs keep each other out only when they use the same lock file. No program may delete or replace the lock file, because the next one would then not see who holds it. The lock file must not be a symbolic link or lie in the store. With a setting that it cannot use, the command starts nothing.

Beside the lock file, a file with the suffix `.holder` names the present holder: the folder, the command with its arguments, the process ID, the start and the limit. It goes away at the end of the run. The next run replaces an empty regular file or an old record of that name. It leaves anything else there alone and starts nothing. Give no secret as an argument.

## Watch the spaces

These commands need `python3` and `hc`. They only read: they send nothing to a pane, start no agent, ask no model and use no network beside `hc`.

| Command | Effect |
| --- | --- |
| `commandr watch` | Waits for the next event, prints it and ends. Start it again for the next one. |
| `commandr watch --moving <key>` | Also tells when no pane of this space works. Repeat it for more spaces. |
| `commandr watch --until 2026-01-31T23:30Z` | Also ends at this time. It needs the full date and the zone. |
| `commandr fleet` | Shows the sizes of the live sessions, the spaces, the free disk space and what is left of each account. `--json` gives one JSON object. |
| `commandr fleet wait-size <pane or key> --at <tokens>` | Waits until a pane, or the coordinator of a space, has this size. |
| `commandr fleet wait-quota <account> --at <percent>` | Waits until this much or less is left in the 7-day window, or in the window of `--window`. |

`watch` and the two waits end after 6 hours, or after `--max` seconds, with exit code 124. This limit also covers what a wait asks through `hc`; `watch` first finishes the look that it began. A wait for a pane asks only the machine of the pane. A wait for a space asks each machine for its panes, because the coordinator can be on any of them, but reads only the sessions on the machine of the coordinator. The other exit codes are 0 for an event or a limit that was reached, 1 for an error and 2 for bad input. A wait also ends with 3 when no such pane or space exists, 4 without a reading and 5 when a new quota window began.

A space has a key, its label `herdr.space`. `fleet` shows the key behind the name. The name is only for display: two spaces can have the same name or the same folder.

The events of `watch`, with the settings that change them:

- A space has a coordinator for the first time, or had one and has none for `noCoordinator` minutes. What a machine has until each of its panes was read one time counts as there before, and a handoff is no event. The output lists both at the next end. While a pane or a machine that cannot be read could hold the coordinator, this time stands still. A machine in `mayBeOff` counts for this only when a pane of the space was last seen there. The same holds before the output says that a `--moving` space does not exist.
- The session of a coordinator reaches `size` tokens, and each `sizeStep` tokens after that. For Claude Code, no size is known for `noSize` minutes.
- A question is open for `question` minutes, also in a task pane.
- No pane of a `--moving` space works for `still` minutes.
- A machine or a pane cannot be read for `unreadable` minutes.
- A machine has less than `diskGB` free at the home folder, or that cannot be read for `noDisk` minutes.
- The time of `--until` is there.

A value that cannot be read is shown as unknown with a short cause, and its limit or time does not count then. When a machine or a pane does not answer, it stays in the output as it was last seen, with that time. A machine that never answered has nothing to show, and the output names it. While a pane or a machine that cannot be read could hold more of a space, `fleet` shows "at least" before the number of its panes, and a missing coordinator as "not certain". In the JSON, `doubt` names these panes and machines with the cause. When the clock of this computer is set during a watch, the times move with it. A clock that is set between two runs is not noticed. Time in which this computer sleeps counts, also for `--max`: directly after it wakes, a question can be hours old, and other times of the list above can be over.

`fleet` shows the pace of each quota window: `USE/H` is the percentage used for each hour, and `LASTS/H` the one that lasts until the window ends. Both need a present reading and the end of the window, else they show `?`. The use also needs earlier readings, at least 3 minutes before, which only a running `commandr watch` collects. It covers at least `paceOver` minutes when there are enough readings. A new window begins a new series, and so does a reading that shows more left than the one before, or an end that moved by more than an hour. A wait reports a new window only when the former end has passed. Many readings are whole percents, so a short time gives a coarse number.

Only Claude Code sessions have a size, and only on Linux. For the others the cause is "not supported", and no event comes from it. The quota readings are the files that the status line of this kit writes on this machine. For Codex, that is the file of the profile that the status line shows (`PI_FOOTER_PROFILE`, else the default one). A file of another profile, or one that does not name its profile, is unknown. A reading older than `quotaAge` minutes, or from before the end of its window, is unknown, and its last value is shown with its age.

The settings are optional. They are in `settings.json` in the store. Without them, both commands work for this machine, and their output names what is not configured. Here with the defaults, except for the first three and the names:

```json
{"watch": {
  "machines": ["host1", "laptop1"], "mayBeOff": ["laptop1"], "accounts": ["claude1", "openai-codex"],
  "names": {"claude1": "first account", "host1": "server"},
  "quotaFolder": "~/.cache/claude-pi-footer",
  "size": 290000, "sizeStep": 40000, "unreadable": 3, "noCoordinator": 3, "question": 10, "still": 25,
  "noSize": 15, "noDisk": 20, "quotaAge": 60, "paceOver": 60, "diskGB": 20
}}
```

- `machines` are the names in `hc machine ls` of the other machines. It is not the `machines` list of a pass, because a pass copies the question text of its machines into the store. A machine in `mayBeOff` gives no event when it does not answer.
- `accounts` are the accounts that must have a reading. `fleet` shows one without a file as unknown. Other accounts with a file are shown too.
- `names` gives a display name to an account, a machine or the key of a space.

`watch` keeps its times, the last look, the last sizes and the quota readings in `watch.json` in the store, or in the file of `--state`. That file must lie outside the folders of Commandr, of its questions and of the `herdr` settings, because its lock would stop their commands. `fleet` reads only `watch.json` in the store, not the file of `--state`, and writes nothing. Only one watch can use a state file. `watch` stops, and leaves the file alone, when it holds something else or when another program changed it.

## Requests to Commandr and its orders

Here, Commandr is one coordinator session that directs the coordinators of all spaces. These commands need `hc`; `order-space` also needs `python3`.

| Command | Effect |
| --- | --- |
| `commandr tell --source window "<text>"` | Gives a request to the present Commandr and prints its ID. The source is `window`, `bot` or `terminal`. |
| `commandr tell answer <ID> "<text>"` | Keeps the answer of Commandr to a request. It sends nothing. |
| `commandr tell list` | Shows the requests and the space orders with their state. `--json` gives one JSON object. There, `answer_unknown` has a cause when nobody could look for the answer. |
| `commandr order-space <space key> --goal "<text>" --until <time> --known <time>` | Commandr gives an order to the coordinator of one space. |

Do not mix up the two kinds of orders:

| | `commandr order` | `commandr order-space` |
| --- | --- | --- |
| Who gives it | The owner, in a terminal, with a typed `yes` | Commandr |
| For whom | All spaces, or the named projects | The coordinator of one space |
| How long | Until the owner ends it | Until the time of `--until` |
| Where it is | `orders.jsonl` in `~/.config/herdr-skill/` (or under `XDG_CONFIG_HOME`) | `requests.json` in the store |

Both sends work in the same way:

- The command looks for the live coordinator of the space when it sends, so a text also arrives after a handoff. With none, or with two during a handoff, it sends nothing.
- A pane that shows a question, holds text in its input or has an open panel gets nothing.
- Directly before the paste, the command looks for the coordinator again. Another pane, a second coordinator, a pane that lost its role, another space, another program or a newer terminal at the same address stops the send. Then it reads the screen once more, with the rule of the line above: a draft, a question or a panel that came in the meantime stops the send too.
- During a handoff, the command sends nothing. It sees one by the label `skill.handoff` of the new pane, or by the old pane, which has the role of a retired coordinator until it closes. `commandr order` skips such a pane too, and names it. When the label or the old pane stays, no text arrives: run `handoff.py --reconcile` of the `herdr` skill with `--file <handoff.md>` or `--attempt <id>`, which shows the state and a safe next step. Close an old pane only when the handoff is over, its jobs have ended and it holds no open question.
- One send runs at a time on this machine. A second call says that a send runs, and sends nothing.
- This machine has no name in a pane address. An address with a name of this machine before it, for example `local/t1`, gets nothing.
- The text arrives on one line inside an `<hc from="commandr tell">` or `<hc from="commandr order-space">` mark, so that nobody takes it for typed text. The brackets `<`, `>`, `[` and `]` arrive as `‹`, `›`, `(` and `)`, so no text can look like a tag. A text can have 4000 characters.
- The exit code is 0 for sent, 1 for not sent, 2 for bad input or missing settings, and 3 for "not sure".

"Not sure" means that the text can have arrived. The command never repeats such a send, and it refuses the same text for the same space:

1. Look at the terminal that the output names.
2. If the text is not there, repeat the command with `--looked <ID>`. It goes out with a new ID. The ID must be that of the same text for the same space.

When the command itself was killed, its text can still be on the way. Then `--looked` works only 5 minutes after the start of that send.

### Set the space of Commandr

`tell` has no default place. Without this part of `settings.json` in the store, it says what is missing and sends nothing:

```json
{"tell": {"space": "space-key-1", "machine": "local"}}
```

- `space` is the key of the space, which `commandr fleet` shows.
- `machine` is `local` on the machine where Commandr runs. On another machine it is the name of that machine in `hc machine ls`.

The record of a request is on the machine that sent it. Commandr answers on its own machine, with the command that the text gives. `tell list` on the sending machine reads the answers through `hc exec` on the machine to which each request went, also after a change of the settings. When it cannot, it says so. If the store there is not at its default place, the core of `hc` on that machine must have `COMMANDR_STATE_ROOT` in its environment.

### When an order of Commandr is stopped

`--known` is the time up to which Commandr has read the space. Before the last look at the pane, `order-space` asks the `herdr` skill when the newest text came in there (`duty.py newest`). The source is the duty book of the space, which that skill keeps. For another machine it asks the skill at `~/.agents/skills/herdr` there. The order is stopped when:

- a text came in after `--known`, also one that is no text of the owner, because the book does not tell them apart
- a note of a text that has no row in the book came or went after `--known`
- the time is not known: the book is missing, holds no text at all or belongs to another pane, a row or a note is damaged, one of these files is a link or no regular file of your account, the skill there is missing or too old to answer, or the clock of the other machine differs by more than 5 seconds

The difference of the clocks and the duration of the call count against the order. So a text that came in shortly before `--known` can stop it too.

`--known` can be at most 14 days old, because the book drops a closed text after that time. Each time needs its date and its zone.

Limits:

- A gap stays between the last look at the pane (its state and labels, then its screen) and the paste, for `tell` too. A person can start a draft, or a panel can open, in that moment. `hc` can wait up to 60 seconds for a person who types, and it then checks only the program, a question and a draft. A handoff, a new text or a panel of Claude Code in that time does not stop it. No sign shows a handoff before its new pane exists, or when the old pane was closed before the work prompt arrived. If the pane was at rest and starts to work, `hc` does not send an order. The note of a text can also come up to 30 seconds after the text. So the coordinator checks again when it starts the work. A word of the owner stops the order only when it conflicts with it.
- A session whose hook is off or old notes no texts. The command sees only that no text came in.
- An order chooses the work and its order in time. It approves no push, deploy, restart, deletion, cost, secret or public step.
- The source mark and the check of the space prevent mistakes. They do not stop a hostile program: each program of your account can run these commands with any source, or type into a terminal.

## A daily copy

`commandr copy` brings folders of another machine to this computer and keeps some dated copies of them, for example the working folder and the state of Commandr. The other machine is only read. It needs `python3`, SSH without a password, and `rsync` 3 on both machines. The `rsync` that macOS brings is another program and is not supported.

Warning: A copy holds all that the source holds, also keys, passwords and login files that lie there. Leave such files out with `exclude`, and keep the target on a disk that only you can read.

| Command | Effect |
| --- | --- |
| `commandr copy run` | Makes one copy, then removes the oldest ones above `keep`. |
| `commandr copy run --accept-smaller` | The same, also when a folder has less than half of the files or bytes of the last copy. An empty folder is never accepted. |
| `commandr copy status` | Shows the newest complete copy with its age and size, and the last failure. `--json` gives one JSON object. The exit code is 0 only for the state `good`. |
| `commandr copy restore <copy> <folder>` | Writes a copy into an empty or a new folder on this computer and compares the copy and the restored folder with the list of the copy, each file by its hash. `<copy>` is the dated name of a copy that the target in `to` made, or the path of any copy. The output names the machine and the folders that it came from. |

The settings are in `settings.json` in the store of this computer. The first three have no default:

```json
{"copy": {
  "machine": "host1",
  "folders": {"work": "/srv/work", "state": "~/.local/state/commandr"},
  "to": "~/copies/host1",
  "keep": 7, "exclude": ["*.key", "/cache/"], "freeGB": 20
}}
```

- `machine` is the SSH name of the other machine.
- `folders` gives each folder a short name. The copy has it under `data/<name>/`. `~/` is the home folder on the other machine.
- `to` must be new, empty or a target of this command, and the folder above it must exist. The command refuses a link, a repository, the root, your home folder, a folder above it, and any other folder with something in it. A target that became one of these later is refused too. Do not name a folder that a repository would commit. Use a disk of this computer, because a network disk may not support the lock.
- A target belongs to one `machine` and one `folders`, with the names and the paths. When you change one of them, `run` changes nothing, `status` is not `good`, and both ask for a new target. The copies in the old target stay, and `restore` still reads them by their path. You can change `keep`, `exclude` and `freeGB` at any time.
- `exclude` holds `rsync` patterns, for each folder. The default is none.
- `freeGB` is the free space that must stay on the disk of the target. The command stops below this limit. It looks before the copy, each second during it, after each folder and before the copy gets its name. Between two looks, more can be used.

What a copy is:

- It grows as `partial-<date>` and gets its dated name (UTC) as the last step, after `rsync` ended without an error for each folder, the list is complete and the files are on the disk. When a run fails before that, nothing older changes. When a step after it fails, the new copy is complete, and some of the oldest copies above `keep` can be gone already. The next run removes what a killed one left.
- `list.json` in the copy names each folder, file and link with its size, link target and SHA-256. A file that cannot be read makes the run fail. The counts of files and bytes come from this list. When `copy.json` tells other counts, the copy is unusable. The next run compares its size with the newest copy that has a usable list. When there are copies and none has one, the run stops and asks for `--accept-smaller`.
- A file that changes during the copy: a file that its program replaces as a whole is there in its old or its new state. A log that only grows is there up to a point, and its last line can be cut. A file that is changed in place, such as a database, can be a mix of old and new. Different files can come from different moments of the run. When files go away during the copy, the folder is copied again, up to 3 times, and then the run fails.
- An unchanged file is a hard link to the same file in the copy before, so it needs almost no space. It is compared by content each time. Change nothing inside a copy: the change would show in the others too.
- Links are copied as links. Owners, hard links, extended attributes, sockets, pipes and devices are not copied. Each folder has the mode `0700`, also after a restore. Files keep their mode, except that you can always read them and that the set-user-ID and set-group-ID bits are removed.
- The command renames and removes only folders whose mark has their name and the ID of this target, and never the copy that it just made. Everything else in the target stays, also an empty `partial-<date>` folder of a run that was killed at its start. You can remove that one yourself.
- When the very first run is killed at its start, the target can hold one file `new-<letters>` and no `commandr-copy.json`. Then each run refuses the target, because it cannot know whose file that is. Look into the folder with `ls -la`, and name another new or empty folder in `to`. The command never removes the file.
- When something is mounted below the target, the run fails and removes nothing.
- When the newest copy is not older than the clock of this computer says, the run stops before it copies. Set the clock right. If the copy was made with a wrong clock, use a new target, or remove that one dated folder yourself after a look into it.

`status` compares the paths, kinds, sizes and link targets of the newest copy with its list, and whether you can read each file. It does not read the content, so it does not notice a file with other content of the same size. `restore` does. With 65,000 files (450 MB) on an SSD and the files in memory, `status` took half a second and the list 1 second.

`keep` counts the newest copies, also damaged ones.

Warning: With `keep` 2, a good copy and a newer damaged one, the next good run removes the good old one, and only the newest copy can be restored.

`status` stops at the first good copy, so `unusable` is a lower bound: an older copy can be damaged without a sign.

The states are `good`, `old` (more than 36 hours), `none` and `unknown`, with a cause. A copy that is not as its list tells, or that has a time in the future, counts as unusable, and `status` then looks at the one before it. A failure after the newest copy is shown beside a state that is still `good`. When `rsync` is missing on one of the machines, the run fails and says on which one; there is no other way of transport.

### Turn on the daily run

Nothing turns it on for you. The timer starts at around 05:30 to 05:40 local time (`systemd` can add up to a minute), or later when the computer was off or slept.

1. Run `commandr copy run` and `commandr copy status` by hand.
2. In this folder, run:

   ```bash
   install -D -m 0644 -t ~/.config/systemd/user copy/systemd/commandr-copy.service copy/systemd/commandr-copy.timer
   systemctl --user daemon-reload
   systemctl --user start commandr-copy.service
   systemctl --user status commandr-copy.service
   ```

3. If the status shows the exit code 127, `node` is not in the `PATH` of the service file. If it shows 1, read the cause with `journalctl --user -u commandr-copy.service`. When SSH could not log in there but can in your terminal, the service may not reach your SSH agent. Set `PATH` or `SSH_AUTH_SOCK` with `systemctl --user edit commandr-copy.service`.
4. Run `systemctl --user enable --now commandr-copy.timer`.
5. The timer runs only while you are logged in. `loginctl enable-linger` changes that.

A failed run shows as `failed` with its exit code in `systemctl --user status commandr-copy.service`: 1 when it made no copy or when a step after the copy failed, such as the removal of an old one, 2 for a setting or a target that it refuses. `systemctl --user disable --now commandr-copy.timer` turns the daily run off. The copies stay.

### Start Commandr from a copy

1. Make sure that Commandr on the old machine is stopped and stays off.
2. On this computer, run `commandr copy restore <copy> <folder>`. Go on only when it says that each one is the same.
3. On the new machine, install the kit with the module `commandr`, and stop each `commandr` command there.
4. Bring `<folder>/<name>/` of each folder to its old path there, for example with `rsync -a`. The path must be new or an empty real folder, not a link: `rsync` replaces files of the same name without a question.
5. Delete the copied lock files. They hold process numbers of the old machine, and another process can have such a number here. "The store" is here only the one that you brought in step 4.
   - Look first, because a copy keeps links: `ls -ld <store> <store>/dryrun <store>/record`, with no `/` at the end. The line of each one that is there must begin with `d` (a real folder). `l` is a link.
   - Delete nothing through a link. Remove only the link itself, and put a real folder with the files that you want to keep in its place. Commandr refuses the store or `dryrun/` as a link, but it writes through a link `record/`.
   - When all of them are real folders and no `commandr` command runs there, delete each of these in the store that is there: `pass.lock`, `dryrun/dryrun.lock`, `dryrun/pass.lock`, `record/record.lock`, `requests.json.lock`, `requests.json.send`, and the same names with `.takeover`. Each must be a regular file (`-` in `ls -l`). If one is a link, remove only the link itself.
   - If you also brought a folder of `dryrun --state` or `COMMANDR_RECORD_ROOT` from outside the store, do the same there, with the names of `dryrun/` or `record/`.
6. Set the names of the machines right. Without this, the open questions of the old machine never close, and texts go to the old one:
   - First, if the copied `settings.json` is a link, replace the link with a file of its own. An edit through the link would change the file that it names.
   - `COMMANDR_MACHINE` on the new machine: the old name keeps the old questions and closes them at the next pass. With a new name, they stay in the queue with a warning.
   - `COMMANDR_MACHINES`, or `machines` in `settings.json`, on each machine whose `pass` read the old one.
   - `tell.machine` in `settings.json` on each other machine that sends requests to Commandr. On the new machine it is `local`.
   - `watch.machines`, `watch.mayBeOff` and `watch.names` in `settings.json` on each machine that watched the old one.
7. Run `commandr doctor`, `commandr pass` and `commandr status` there. Then start the session of Commandr in its working folder.

## Input and settings

The local input folder is `~/.local/state/herdr-app/chat-requests/`. Commandr reads `req_<32 hex digits>.json` files with `v: 1` and `type: "request.open"`. It never changes these files. A dialog can contain several questions. A permission card gives one question.

The kit does not install the Herdr app or `hc`. A pass can use `hc get` to read space names. If the lookup fails, the space stays unknown. By default a pass reads only this machine. For each configured remote machine it runs the read-only Node reader through `hc exec`. A failed read leaves the last known questions in the store.

| Setting | Effect |
| --- | --- |
| `COMMANDR_NODE` | Selects the Node 24 executable when the starting Node version is not 24. |
| `COMMANDR_REQUESTS_ROOT` | Changes the local input folder. |
| `COMMANDR_STATE_ROOT` | Changes the store folder. It must be an absolute path apart from the input folder, and no link. Each command that uses the store refuses another one; `queue` and `status` show the damage. `heavy` and `fleet` only read it, but they too need a store folder that they can write, when it exists. `--state` and `COMMANDR_RECORD_ROOT` name a place of their own, which does not depend on it; `watch --state` still uses the `watch` settings of the store. Use a separate folder for each machine that runs the core. |
| `COMMANDR_MACHINE` | Names this machine. The default is the first part of its system name. |
| `COMMANDR_MACHINES` | Lists other machine names, separated by commas. Otherwise the core reads the optional `machines` list in `settings.json` in the store. |
| `COMMANDR_DRY_SPACES` | `joined` simulates a decision. `off` clears the simulated decision on each open question during the next pass. Neither setting enables answers. |
| `COMMANDR_CODE_LINE` | `veto` uses the standard rules. `local` also requires a local action verb in the recommended label. |

The settings of the judge, the head start model and the recorder are in [the evaluation guide](EVALUATION.md).

## Data contract

`pass` writes below `~/.local/state/commandr/` by default. It creates directories with mode `0700` and files with mode `0600`. It does not change permissions on existing directories. The core only reads `settings.json`.

| Path in the store | Contents | Version and time |
| --- | --- | --- |
| `questions/<id>.json` | One question, identified by machine, session, call, question index and record ID. Includes text, options, state, `unread` and `wouldAnswer`. | `v: 2`, `askedAt`, `firstSeen`, `lastSeen`. A decision has `wouldAnswer.at`. |
| `machines.json` | A map of machine names to read results, file counts and errors. | `lastTry` and, after a successful read, `lastSeen`. No version field. |
| `journal.jsonl` | One JSON object per line. Events include new questions, state and decision changes, errors, and the begin (`pass-start`) and the end (`pass`) of each pass. | `at` per event. No version field. |
| `staged.json` | The writes of a change that a pass has not finished. The next pass finishes them. | `v: 2` |
| `pass.lock`, `pass.lock.takeover` | Temporary locks for a pass and recovery of an old lock. | Process ID only. |
| `watch.json` | The state of [`watch`](#watch-the-spaces): the last look at each pane (address, space key, name, role, status), the sizes, the quota readings and since when something is so. No question text. | `v: 1`, and a time with its date for each entry |
| `watch.json.lock` | The lock file of `watch`. It is empty and stays. | None |
| `export/` | The six files of [`export run`](#exports). | `v: 1`, `run` and `written_at` |
| `export.lock` | The lock file of `export run`. It is empty and stays. | None |
| `deliverables.jsonl`, `digest.jsonl` | The records of [`done` and `digest add`](#records-in-your-words), in the words of their writer. | `v: 1` and `at` per line |
| `requests.json` | The texts of [`tell` and `order-space`](#requests-to-commandr-and-its-orders) with their state, and the answers of Commandr. A row leaves the file at the next write after 30 days. A damaged row stops each command that reads the file. | `v: 1`, `written_at`, and `at`, `state_at` and `ended` for each row. `ended` is null when the send has no known end. |
| `requests.json.lock`, `requests.json.send` | Temporary locks for a change of `requests.json` and for one send, also with `.takeover`. | Process ID only. |
| `headstart.jsonl` | The answers of the head start model, with no question text. Only `headstart` writes it. | `at` per line. No version field. |
| `dryrun/` | The store of `dryrun`: the same files, and [its own](EVALUATION.md#files-of-the-dry-run). | As in this table. |
| `record/` | The store of [`record`](EVALUATION.md#recorder), with question text and your answers. | Times per row. No version field. |
| `goals/` | The goal records of the module `goal` and of the `herdr` skill. No Commandr command reads or changes them. They are here when `XDG_STATE_HOME` is not set. | Not part of this contract. |

A question can be `open`, `closed` or `lost`. When a record disappears after a successful read, its open questions become `lost`. A damaged input record keeps the stored question open but prevents a simulated choice. The core can rename damaged store records with `.bad` or a numbered `.bad` suffix. Writes can use temporary files with `.tmp.<pid>` or `.new.<pid>` suffixes.

### Versions of a store

A new version reads the stores of an older one. A record with no field `v` has the format 1. Each kind of file has its own highest format: 2 for a question and `staged.json`, and 1 for each other file. When a command that writes finds a larger `v`, also in a part of `staged.json`, it stops with exit code 1 before it writes, and names the file. A failed format read or question listing stops the write. During a recorder loop, a read error skips that pass and the loop tries again. A running `dryrun` or `record loop` checks again before each pass and before it stores the result, `dryrun` also before it marks its end. Both exit with code 1 on a newer format. `queue` and `status` show it as store damage. Update Commandr on this machine, then run the command again.

### A record of an earlier recorder

Commandr never moves a record. To go on with one in another folder:

1. Stop the old recorder loop.

   Warning: Two recorders on one store can lose rows, because an old recorder takes a lock of more than 10 minutes away from a pass that still runs.

2. Set `COMMANDR_RECORD_ROOT` to the absolute path of the old folder.
3. Keep the machine name of the old rows: set it with `--machine-id`, `PICOMMANDR_RECORD_MACHINE` (the old name, which still works) or `COMMANDR_MACHINE`. The first one that is set counts. With another name, the same questions get new rows.

See [where the record is](EVALUATION.md#where-the-record-is).

### Exports

`commandr export run` writes what the commands above know into six files for other programs, one time. It asks the command that owns each source: the readers of `fleet` for the spaces and quotas, `commandr queue --json`, `commandr tell list --json` and `commandr copy status --json`. It needs `python3`, and `hc` for the spaces. It sends nothing to a pane.

The files are in `export/` in the store. Only this command writes there; a reader only reads. The table names every field:

| File | Contents |
| --- | --- |
| `spaces.json` | `machines` (a reading each); `spaces`: `key`, `name`, `coordinators`, `panes`, `read_at`, `doubt`, `unknown`; `panes`: `address`, `machine`, `space`, `status`, `asked_at`, `read_at`, `agent`, `role`, `unknown`; `sizes`: `pane`, `machine`, `account`, `tokens`, `doubt`; `scans`: for each machine why its list of sessions is not complete, or `null`. `doubt` at the top names each machine and pane that could hold a space that is not in the file. |
| `queue.json` | `questions`: `id`, `state`, `space`, `machine`, `pane`, `class`, `unread`, `asked_at`, `age_seconds`, with their `doubt`. `requests`, of `commandr tell` and `commandr order-space`: `id`, `kind`, `state`, `at`, `state_at`, `ended`, `until`, `known`, `answered`, `answer_unknown`, `answered_at`. |
| `quotas.json` | `quotas`: `account`, `window`, `left`, `resets_at` and `pace` (`use`, `lasts`, `over_minutes`, `read_at`, `unknown`), with `unknown` and `doubt` for the whole list. |
| `deliverables.jsonl` | The records of `commandr done`. |
| `digest.jsonl` | The lines of `commandr digest add`. |
| `health.json` | `machines`: `answers`, `unknown`, `read_at`, `since`, `last_answer`; `unlisted`: machines with live panes that `hc` knows and the settings do not, so their spaces are not here; `pass` and `watch`: the time of the last one; `copy`: `state`, `copies`, `unusable`, `running`, `newest` (`started_at`, `finished_at`, `files`, `bytes`) and `last_failure` (`at`); `export`: `began_at` and `previous`. |

Each file also has `kind`, `v`, `run` and `written_at`; `spaces.json` and `quotas.json` have `read_at`. A `.json` file is one object. In a `.jsonl` file the first line has these four, `unknown` and the number of `damaged` lines, and each other line is one record. A record that cannot be read, or that has a time in the future, is there as `{"damaged": true, "line": <number>}`, without its text.

The files hold only IDs, numbers, times and fixed words, with two exceptions: the display name of a space, and what you or an agent wrote for `done` and `digest add`. They hold no text of a question, a request or an answer, no alias of an account, no name of a model, no path and no error text. For those, use `commandr fleet`. A word of another program becomes `other`: an agent other than `claude-code`, `pi`, `antigravity` and `codex`, and a role that the `herdr` skill does not have. The quota windows are `5h`, `7d`, `7d model` for that of one model, and `other`. An account has its ID; one that is named after a text of its provider is `agy-other` or `other`. So two rows can have the same account and window.

How to read the files:

- **One set.** Each file is whole at every moment. The six belong together only when their `run` is the same. When it differs, a run is putting its files in place or was cut there: read them again.
- **Age.** Treat a file as unknown when its `written_at` is missing or damaged, in the future, or more than 10 minutes old. A run that fails before it puts the files in place leaves the old ones; one that fails while it does so leaves files with different `run`. This needs a correct clock. Times of other machines can be up to 5 minutes ahead, because clocks differ. A question that is open since a time later than that makes its pane unknown.
- **Reading.** A reading is `{"value", "read_at", "unknown"}`. When `unknown` has a cause, `value` is `null`, and `last` can hold the last known value with its time. No cause means "none" or zero.
- **Doubt.** An empty list means "none" only when `unknown` is `null` and `doubt` is empty. `doubt` names what could hide more, each with its cause: a machine, a pane, `the store`, `the settings`, `the watch` (its state file cannot be used, so the last looks and the quota samples are missing) or `the accounts` (none is in the settings, so a missing one is not noticed).
- **Names.** This machine is `local`. A pane on another machine has the name of the machine before it.

Each cause is one of these:

| Cause | Meaning |
| --- | --- |
| `not supported` | This version has no reader for it. |
| `not configured` | A setting is missing. |
| `no file`, `no session`, `no reply yet`, `no reading`, `no time`, `too few readings`, `no end of the window` | The source is there or can be, but it does not have this yet. |
| `cannot start`, `no answer in time`, `failed`, `cannot be read` | The reading failed. |
| `wrong form`, `time in the future` | The answer or the file is damaged, or its clock is wrong. The whole source is unknown then, not only the damaged part. |
| `not found`, `not connected` | `hc` does not know the machine or the pane, or has no connection to it. |
| `old`, `the window ended` | The last value is too old to count. |
| `the clocks differ` | The clock of that machine differs from the one here by more than 5 seconds, so a question there can be open or over. |
| `no finished pass` | A `commandr pass` runs or was cut, so the questions could be from two moments. |

In `queue.json`, the list is that of the last finished `commandr pass`, and the export starts no pass. A pass that was cut stays `no finished pass` until the next one ends. After a pass of more than 60 minutes ago, `questions` is unknown and `last` has the old list. `unread: true` means that the last read of the record failed. A `null` as space, pane, class or age is not known. The status and the time of a question that is open now are also in `panes` of `spaces.json`, which needs no pass.

`answered` of a request is `null` when nobody could look: `answer_unknown` has the cause, for example that the machine with the answer did not answer. For a space order it is always `not supported`, because its answer comes as a request of its own. `ended: null` means that the send has no known end.

In `health.json`, `answers` is `null` when `hc` itself gave no list, because then nobody knows. `since` is the time of the first run that saw the same without a gap of 10 minutes, so it can be so for longer.

The command writes all six files as copies first. Only when all are on the disk does it give them their names, `health.json` last. It changes no file and ends with exit code 2 when the store is a link or overlaps the folder of the questions, when one of the six names is a link, has a second name (a hard link), or holds something else or a newer format, when the folder is open to other users, or when another export runs. Move a foreign file away yourself. A run ends after at most 120 seconds: what `hc` did not answer within 60 seconds is unknown, with the cause. A run that is killed at once can leave a folder `tmp...` in the export folder. Delete that folder, also when the next run complains about a second name, but only while no export runs, and only when it is a real folder that holds nothing but files with the six names above.

#### Records in your words

Two commands add one record each. They check the form and keep the text as it is. No program writes these sentences.

```bash
commandr done --name "shorter wait for a check" --result "A check starts at once when the computer is free." \
  --kind faster --state live --proof "commit 1a2b3c4" --before "9 min" --after "2 min"
commandr digest add "Moved the next start to the second account until Monday."
```

- `commandr done` is for the coordinator of a space. `--result` is one sentence that says what is better for the user. `--kind` is `faster`, `safer`, `looks better`, `new ability`, `fixed`, `cheaper` or `upkeep`. `--state` is `planned`, `moving`, `waits for you`, `done` or `live`; the last two need `--proof`. Give `--before` and `--after` only when they are measured. `--repo` and `--goal-revision` are optional. The space is that of the pane, or the one of `--space`.
- `commandr digest add` is for Commandr: one line for each thing that it changed.

The records are in `deliverables.jsonl` and `digest.jsonl` in the store. They are only added to. A file takes at most 16 MB; the command then refuses a new record, and you move the file away. Both commands refuse a store that is a link or overlaps the folder of the questions. For a new state, add a record with the same name again: the last one counts. Put no secret into a record.

#### Turn on the regular export

Nothing turns it on for you. The timer starts an export 2 minutes after the last one ended, so the files get a little older than 2 minutes. It needs systemd.

1. Run `commandr export run` by hand and look at the files.
2. In this folder, run:

   ```bash
   install -D -m 0644 -t ~/.config/systemd/user export/systemd/commandr-export.service export/systemd/commandr-export.timer
   systemctl --user daemon-reload
   systemctl --user start commandr-export.service
   systemctl --user status commandr-export.service
   ```

3. If the status shows the exit code 127, `node` is not in the `PATH` of the service file. Set `PATH` with `systemctl --user edit commandr-export.service`. Set these there too, with the values of the shell that runs `commandr pass`, when that shell has them: `COMMANDR_STATE_ROOT`, `COMMANDR_REQUESTS_ROOT`, `COMMANDR_MACHINE`, `COMMANDR_MACHINES`, `COMMANDR_DRY_SPACES`, `COMMANDR_CODE_LINE`, and `PI_FOOTER_PROFILE` of the status line. Without the names of the machines, the export takes this one for another one.
4. Run `systemctl --user enable --now commandr-export.timer`.

`hc` starts the Herdr app when it does not run, also when you run `commandr export run` by hand. In the service, the app would end with the service. So the service does nothing while the socket of the app (`herdr-core/default.sock` in your runtime folder) is not there, and the files grow old. It looks only one time, before the start: an old socket, or an app that ends in that moment, is not noticed.

To turn it off, run `systemctl --user disable --now commandr-export.timer`. The files stay and grow old. To remove the service, delete `commandr-export.service` and `commandr-export.timer` in `~/.config/systemd/user`.

## Remove

These rules hold for each step:

- **Stop first.** Turn off the timers (step 1). Then stop each `commandr` command on this machine, also `watch`, `dryrun` and `record loop`, and wait until no copy, export or send runs. Start none, and send no order to this machine, until you are done.
- **Use the places that your commands use.** "The store" is the folder in `COMMANDR_STATE_ROOT`, else `~/.local/state/commandr/`. `COMMANDR_RECORD_ROOT` (or its older name `PICOMMANDR_RECORD_ROOT`), `XDG_CONFIG_HOME` and the option `--state` move other files. Look for them where the commands ran: in that shell and in the service files.
- **Keep the questions of the Herdr app.** The folder in `COMMANDR_REQUESTS_ROOT`, else `~/.local/state/herdr-app/chat-requests/`, is not part of Commandr.
- **Delete nothing through a link.** When a folder or a file of a step is a link, leave it and its target alone. The one exception is the link `~/.local/bin/commandr` in step 1: remove the link itself, not its target.
- **Look before you delete.** Open each file, and look into each folder. Delete only what the step describes, by its full name, and a folder only when it is empty then (a dated copy of step 5 goes as a whole). Keep each thing that you are not sure about.

Warning: Nothing here can be undone. Steps 2 to 7 each delete data, and none of them is needed to stop Commandr.

1. Turn off the timers that you turned on: `systemctl --user disable --now commandr-copy.timer` and `systemctl --user disable --now commandr-export.timer`. Delete `commandr-copy.service`, `commandr-copy.timer`, `commandr-export.service` and `commandr-export.timer` in `~/.config/systemd/user`, where you installed them. The command `~/.local/bin/commandr` is a link: remove the link itself, and only if it points into this clone.
2. The standing orders are in `${XDG_CONFIG_HOME:-$HOME/.config}/herdr-skill/orders.jsonl`. Coordinators still read them. Delete this one file, on each machine with its own place, to drop all orders and their history. Keep the rest of the folder.
3. The question text and the working files are in the store. A file of Commandr has one of these names, or one of them with an ending such as `.bad`, `.lock`, `.takeover`, `.send` or `.tmp.<number>`. The [data contract](#data-contract) tells what each one holds.
   - In the store: `journal.jsonl`, `machines.json`, `staged.json`, `pass.lock`, `headstart.jsonl`, `watch.json` and `requests.json`.
   - In `questions/`: `q_<16 hex digits>.json`.
   - In `dryrun/`, or the folder of `dryrun --state`: the names above, `dryrun.json`, `dryrun.jsonl`, `dryrun.lock` and `judge.jsonl`. You wrote `labels.tsv` and `settings.json` there yourself.
   - In `record/`, or the folder in `COMMANDR_RECORD_ROOT`: `record.jsonl`, `passes.jsonl` and `record.lock`.
   - The file of `watch --state`, with `"kind": "commandr-watch"` in it, and its `.lock`.
4. The exports are in `export/` in the store: `spaces.json`, `queue.json`, `quotas.json`, `health.json`, `deliverables.jsonl` and `digest.jsonl`. Delete one only when `export/` is a real folder and the first object in the file has `"kind": "commandr-export"`. A file that `export run` refused is not one of them. Then delete `export.lock` in the store if it is an empty file.
5. The dated copies of `commandr copy` are in the folder that `copy.to` in `settings.json` names. That folder can also hold other work. A copy is a real folder with a name such as `2026-01-31T233000Z`, and its `copy.json` has `"kind": "commandr-copy"` and the same name. Delete only the copies that you no longer need.

   Warning: Each copy holds all that the source held, also secrets. It can be the only copy of a source that is gone.

6. The histories of `done` and `digest add` are the files `deliverables.jsonl` and `digest.jsonl` in the store itself, not in `export/`. Delete one only when you want to lose it.

   Warning: These two files are the only place of these records. An export has only a copy.

7. Delete `settings.json` in the store last, because step 5 needs it, and only if you wrote it for Commandr alone.

Warning: Do not delete the store as a whole, and never `~/.local/state/commandr/goals/`. It holds the active `/goal` records of the module `goal`.

## Tests

Run `npm test` in this directory with Node 24 (it also covers `export`, `done` and `digest`), `python3 -B -m unittest discover -s heavy/tests` for the heavy programs, and the same with `watch/tests` for `watch` and `fleet` and with `copy/tests` for `copy`. The tests use invented records and stand-ins. This package is the source of Commandr.
