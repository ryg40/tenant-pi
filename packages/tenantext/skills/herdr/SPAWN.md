# Start a new agent

Set `S` to the absolute `scripts` directory beside the loaded `SKILL.md`, including a plugin cache copy.

## 1. Before you start a pane

- Start a pane only when the user asks for one.
- Run `python3 $S/panes.py`. If an agent for the same task runs already, use it with `herdr_watch_start` in Pi, else with `ask.py`. Do not start a second one.

## 2. Roles

| Role | Focus | Usual file access | Session | Tab |
| --- | --- | --- | --- | --- |
| `coordinator` | Plans, delegates, checks results, reports to the user | write | primary | `coordinator` |
| `researcher` | Context gatherer. The web first, then the machine | read, and result files outside the project | task session | `researcher` |
| `scout` | Context gatherer. The machine first, then the web. Finds and quotes facts; a judgement of a diff goes to a reviewer | read, and result files outside the project | task session | `scout` |
| `worker` | One bounded change, verified | write | task session | `worker` |
| `reviewer` | Review of a plan, a diff or code | read | task session | `reviewer` |

A role is an order of preference, not a set of limits. Each role prompt starts
with "The task has priority", then gives its methods in order, with a fallback
for each. `spawn.py` removes no tool unless you add `--strict`, with one
exception: the desktop tools.

The read roles (`researcher`, `scout`, `reviewer`) start without the desktop
tools of the computer-use modules. A pi pane gets `--exclude-tools
computer_use_*`, which matches the Linux tools `computer_use_linux_*` and the
macOS tools `computer_use_*`; a Claude Code pane gets `--disallowedTools
mcp__plugin_computer-use-linux_computer-use-linux`. Pi does not register an
excluded tool, so the deferred tool search of the macOS module cannot load it
either (source reading of Pi 1.4.0). The `coordinator` and the
`worker` keep them. These tools read the screen and send input to the desktop,
and the screen content goes to the model provider; a read role does not need
them. A pane without the module ignores the option (source reading for pi:
the option only filters tool names).

A task that needs the desktop in a read role has two ways:

- pi: add native arguments after `--`. A later `--exclude-tools` replaces the
  earlier list (source reading of the Pi 1.4.0 argument parser), so
  `-- --exclude-tools ''` keeps every tool, and `-- --exclude-tools edit,write`
  keeps the desktop tools under `--strict`.
- Claude Code: start a `worker` pane instead. Not verified: whether a later
  `--disallowedTools` replaces the earlier one.

The `researcher` and the `scout` are both context gatherers with the same tools.
The `researcher` starts with the web. The `scout` starts with the local machine,
and can read a repository on the web or the documentation of an app when the
task needs it. Use the role whose first focus fits the larger part of the task.

## 2a. Resources: tools and skills with their locations

`resources.json` is a catalog of the tools, skills and processes that a started
agent can use. It is a list of suggestions in order of preference, not a set of
limits.

| Step | What happens |
| --- | --- |
| Launch | `spawn.py` finds, for each entry, the first location that is present on the machine. It puts one line for each entry into the role prompt: title, when to use it, how to load it, location. |
| Work | The agent starts with the first entry that fits. It loads the full text of an entry only when it uses it. |
| Failure | The agent goes to the next entry and records the error. `resources.py` shows the list again with the state of each location at that time. |
| No entry works | The agent reports what it tried. The coordinator corrects the task or asks the user. |

```bash
python3 $S/resources.py                # all entries, with the location that is present
python3 $S/resources.py --group web    # one group: web or local
python3 $S/resources.py --role scout   # one role; omit --role to show every entry
python3 $S/resources.py --group web --role scout   # one group for one role
python3 $S/resources.py harness-web    # one entry, with all its locations
```

Default entry for the web: `harness-web`, the web tools of the harness. Default
order for the machine: `local-search`, `local-machine`, `local-services`.

A machine file at `~/.config/herdr-skill/resources.json` adds or replaces
entries for one machine. `resources.local.example.json` shows the format.
`install.sh` does not change the machine file.

An entry can have a `roles` list of names from `roles.json`, for example
`"roles": ["scout"]`. Only those roles see the entry in their prompts.
Without `roles`, every role can see it. An empty list shows it to no role.
This filters prompt suggestions, not tool access. Invalid `roles` values stop
the launch with the catalog path and the reason.

The catalog ships no entry that only one machine has. These entries are
optional. Add them to the machine file when the machine has them:

| Optional entry | What to set | Effect |
| --- | --- | --- |
| A search MCP server, for example `donsetch` in the example file | `kind` with the value `mcp`, a `url` location, and `mcp_server` when the server name is not the id of the entry. An optional `headers_helper` shell command supplies dynamic HTTP headers; use a helper that reads credentials from the environment. An `order` below 30 puts it before `harness-web`. | The role prompt lists it. For Claude Code, `spawn.py` writes an MCP configuration with each such server for a role with web access, includes `headersHelper` when `headers_helper` is set, and allows its tools as `mcp__<server>`. |
| A desktop browser skill, for example `desktop-browser` in the example file | `kind` with the value `skill` and a `file` location of the skill on the machine | The role prompt lists it with its location. |

With no MCP entry, `spawn.py` gives Claude Code no MCP configuration and allows
no MCP tool. The session keeps the MCP servers of the user.

For a Pi wrapper, set `launch.pi_executable` in the machine file to an absolute
executable path, such as the installed `tenant-pi` launcher. Model discovery
uses that executable. New POSIX shell panes receive a shell-local `pi` function
that calls the wrapper; Herdr still tracks the agent as `pi`. Existing panes
and shell startup files remain unchanged. Without this setting, `pi` remains
the launcher. An invalid path or unsupported shell fails without fallback.

A Pi pane without a transcript path: when the pane has no Herdr Pi
integration or no `HERDR_SOCKET_PATH`, Herdr knows no transcript path of it.

- `ask.py`
  with a prompt (also the watch of `herdr_spawn` or `herdr_watch_start` with a
  prompt) then reads the session file of the pane on disk, in
  `<agent dir>/sessions/--<cwd with / as ->--/`, when exactly one file of the
  cwd matches. A file matches when a user entry ends with the prompt (a prompt
  of 20 to 200 characters) or holds the whole prompt (a longer prompt).
  Herdr shows the pane as idle and stalls on the prompt, so `ask.py` looks for
  the file for up to 60 seconds after the stall and then follows the turn in
  the file. The turn ends when the last message entry after the prompt is a
  final assistant reply (text, no tool call, no `error` or `aborted` stop) and
  the file has not changed for 5 seconds. A `custom_message` entry after the
  reply means that a new turn can run. No file in that time gives exit 5; a
  turn that still works at the timeout gives exit 124. Before it prints the
  reply, `ask.py` checks the file again by the rule that found it; a file that
  fails the check gives "no transcript path" and the screen.
  `ask.py` keeps the path of that file in the pane record. `ask.py
  --wait-only`, a wait-only watch and `last-reply.py` then read the file that
  an earlier prompt in this pane found. `--wait-only` follows it by the same rule. They read it only when the record of
  this pane id has the same agent name and a Pi harness, the file exists, and
  its header `cwd` is the current cwd of the pane. They also refuse the file
  when its header time is earlier than the pane record, or when another
  session file of the same folder has a later header time (after `/new`,
  `/resume` or a restart in the pane, or a later session in the same cwd).
  A new `spawn.py` record for a reused pane id has no path. Else they still say "no transcript path".
  The agent directories are `PI_CODING_AGENT_DIR` of the caller,
  `~/.pi/agent` and `~/.pi/profiles/*`. A `sessionDir` setting of Pi or
  `PI_CODING_AGENT_SESSION_DIR` moves the files out of reach of this search.

The DonSeTch example uses `headers_helper` to read `DONSETCH_HTTP_TOKEN` when
Claude Code connects or reconnects. The generated MCP configuration stores only
the helper command, not the token. The desktop browser is also an optional machine setting, as in
`resources.local.example.json`.

The source of truth is `roles.json`, `roles/<role>.md` and `resources.json` in this directory. A role sets no model. `contract.json` holds the exit codes of `ask.py` and `spawn.py` for the programs that start them.

| Session | Tab | Result format | Close after |
| --- | --- | --- | --- |
| primary (`coordinator`, or any role with `--interactive`) | The tab of the role | Normal answers to the user | Never. It belongs to the user. |
| task session | The tab of the role | `FINAL_COMPRESSED_CONTEXT` block | Yes, unless the user says "leave open" or "HITL" |

Optional `~/.config/herdr-skill/models.json` has the shape `{"roles":{"<role>":{"<harness>":{"model":"<name>","thinking":"<level>"}}}}`. The reviewer also takes `slots` (section "Reviewer slots" below).
Each key is optional; `XDG_CONFIG_HOME` replaces `~/.config` when set. For `spawn.py`, the order is its arguments, then the role models in force, then the file. The coordinator chooses the arguments: a role models choice of the owner (`SKILL.md`, section B) comes before the file.
With no model from any of them, `spawn.py` starts no pane and exits with 2; `agy` is the exception (section 3b). With no `--thinking`, the role models in force give their level for the same harness and account, also with an explicit model; an `agy` slug that carries an effort (for example `-low`) keeps that effort. Else `models.json` gives a level when no model is named, else the harness chooses.
An exact model ID in the request skips the file, except for the level: with no level, a table name in the request takes the level of the file, and so does an exact ID when the role models in force name a table name with no level (section "Model table"). A requested thinking level wins. The launch harness selects its entry.
The skill ships no model choice. Invalid files stop the launch with their path and reason.

- `--interactive` is for a session that the user works in. It gets no task session result format.
- `--owner-word "<text>"` carries a later word of the owner for this task or this role: a task-role pane whose inputs differ from the role models in force starts (section 3a, "Role set launch").
- `--handoff-file <path>` is for a coordinator only; `handoff.py` gives it. The record of the new coordinator keeps the path, and the section "Role models of the owner" of the file counts for the panes that it starts.
- "herdr fable" and "herdr opus" always mean `--harness claude`.
- pi: `spawn.py` checks the model against `pi --list-models`. A name that matches more than one provider gives exit 2 and the list of full names.
- Each agent that `spawn.py` starts can load this skill, so an agent in a task session can read and prompt other panes.
- The tab, the pane position and the name are fixed by `LAYOUT.md`. There is no input for them.

### Reviewer slots

The reviewer role has four slots. Each slot holds a harness, a model, a thinking level, and for `claude` an account. Slot 1 is the main reviewer: it has the merge gate. Slots 2 to 4 are optional. A council takes the filled slots as its members (the council skill).

In `models.json`, the slots go in `roles.reviewer.slots`, with the keys `"1"` to `"4"`:

```json
{"roles": {"reviewer": {
  "pi": {"model": "<provider>/<model>", "thinking": "high"},
  "slots": {
    "1": {"harness": "pi", "model": "<provider>/<model>", "thinking": "high"},
    "2": {"harness": "agy", "model": "gemini-4-neon-medium", "thinking": "medium"},
    "3": {"harness": "claude", "account": "2", "model": "<model ID>", "thinking": "high"}
  }}}}
```

- A slot needs `harness` and `model`. `account` is `1`, `2` or `3` and applies only to `claude`.
- A file without `slots` reads as before: its reviewer entry is slot 1 only.
- Slot 1 of the file gives the model and the thinking level of a reviewer on its harness and account. It comes before the entry of that harness.
- The role models line, the `roles=` value of the handoff command and the section "Role models of the owner" name slot 1 `reviewer` and slots 2 to 4 `reviewer2` to `reviewer4`. Examples: `reviewer2: --harness agy --model gemini-4-neon-medium --thinking medium` in a line, `reviewer2:agy:gemini-4-neon-medium:medium` in a `roles=` value. A text without these keys parses as before.
- `spawn.py` accepts a reviewer pane whose inputs match a slot that the role models in force name. When the role models in force name a reviewer slot (`reviewer`, `reviewer2`, `reviewer3` or `reviewer4`), only the slots that they name pass the check of `spawn.py`, and the slots of `models.json` add no slot. When no role models are in force, or they name no reviewer slot, `spawn.py` does not check the reviewer, and the slots of `models.json` give defaults only. A council takes its default members from the reviewer slots in force: the slots of the role models in force, else the slots of `models.json`. Slot 1 and slots 2 to 4 come from the same source.
- Each other check stays: other inputs exit with 5, and `--owner-word` still lets the pane start. Without `--model`, the first slot with the same harness and account gives the model. The field `role_models` of the output names the `slot`.

### Free review

The free review is an advisory reviewer pane beside the main reviewer, for example on a local model at no quota cost. The command `/free-review` (`/tenantext:free-review` in Claude Code) turns it on or off for one coordinator session; `free_review.py` does the work.

- Config: the host file `<XDG_CONFIG_HOME or ~/.config>/herdr-skill/free-review.json` gives `model` (provider/model, as the Pi list names it) and `thinking`. `free-review.example.json` of the skill shows the form. The skill stores no model ID.
- State: per coordinator session, off at start. `free_review.py on` needs a coordinator record, the config file and a model that the Pi list names; else it exits with 1 and the state stays off. The state is a field of the coordinator record, bound to the agent process of the pane: a new agent in the same pane starts with it off. `on` and `off` with `--notes <NOTES.md>` append one state line to the session notes.
- Handoff: while the state is on, `handoff.py` writes the section "Free review" with a line that starts with `State: on.` into the handoff file, and `spawn.py --handoff-file` puts the state into the record of the new coordinator. First `handoff.py` removes each copy of the section that it wrote earlier: the heading and its whole lines. So a copied handoff file cannot turn it on. A section "Free review" of your own stays, and so does text after a removed copy. When your section would give the new coordinator another state, `handoff.py` exits 2 and changes nothing (section "Coordinator handoff").
- The pane: harness `pi`, role `reviewer`, `--strict` (no `edit` and `write` tools), the model and thinking level of the config. While the state is on, `spawn.py` passes exactly these inputs also when the role models in force name other reviewer inputs. Each other check stays: a native model argument after `--` and other inputs exit with 5, and with the state off these inputs exit with 5 too.
- The task: a derived copy of the main review task. It differs only in its own result path: each mention of the main result path is replaced by the free result path. A task that does not name the main result path gives a skip. The free reviewer never gets the main result path.
- Claude Code and `agy`: start the main reviewer with `delegate.py` first, then one more background call:

```bash
python3 $S/free_review.py run --task <main task> --main-result <main result> --result <free result> \
  --cwd "$PWD" [--notes <NOTES.md>] [--subject <text>]
```

  With the state off it starts nothing and exits with 0. Else it writes the derived task and runs `delegate.py` as a child. When the main result file has content, the free reviewer gets 600 seconds more; then `run` stops the child, which prints the pane and its close command. Each failure of the child writes one skip line in the ledger and exits with 0. `run` never writes the main result file.
- Pi: run `python3 $S/free_review.py task` with the same paths. With the state on, it writes the derived task and prints one JSON line with the inputs of the pane. Start the pane with one `herdr_spawn` call: these inputs, `strict` true, the derived task as `prompt_file`, and a long `timeout_seconds`, for example 3600. The 600-second limit is not exact in Pi: when the notification has no result, note the cause and go on.
- Ledger: one file for each host, `<state folder>/free-review/ledger.jsonl`, one JSON line for each review run: `time`, `repo`, `subject`, `findings`, `confirmed`, `dropped`, `missed_by_main` (confirmed findings that the main reviewer missed), `minutes` and `skip` (the cause, or `null`). After a result, confirm or drop each finding of the free reviewer, write the reason in the notes, then run `free_review.py record --subject <text> --findings N --confirmed N --dropped N --missed-by-main N --minutes N`. A run with no result: `record --subject <text> --skip <cause>` (the skips of `run` and `task` are in the ledger already).
- Report: a run counts only with a result (`skip` is `null`). At each tenth run, `record` prints that the report is due. `free_review.py report` prints the sums and the number of skips; give them to the owner.
- Limits: a council starts no free reviewer. The free review is no part of the merge gate: each exit of `run`, `task` and `record` except a usage error is 0.

### Model table

The model table of the owner maps short names to launches:
`<XDG_CONFIG_HOME or ~/.config>/herdr-skill/model-table.json`, in the shape of `model-table.example.json`.
`scripts/model_table.py` reads it; `spawn.py`, `delegate.py`, `handoff.py`, `role_set.py` and `herdr_spawn` use it
or pass the name to `spawn.py`. With no table file, each script works as before. A table file that is not valid stops
the launch with exit 2, and the message names the file and the fault: also a name, a family, an account or a model ID
with a control character or a lone surrogate, and the constants `NaN` and `Infinity`.

- Name: `--model` takes the `alias` or a name of the `also` list of a row, with no regard to case. A whole name wins:
  `local-x-medium` is a name before it is `local-x` plus a level. Else the longest level word at the end is the level
  (`low`, `medium`, `high`, `xhigh`, `max`; `off` and `minimal` for Pi), with or without a separator: `opus5.5xhigh`,
  `opus5.5 xhigh`, `opus5.5-xhigh` and `--model opus5.5 --thinking xhigh` are equal.
- Row: it gives the harness, the account and the exact model ID, so `--harness` and `--account` are optional. A
  `--harness` or a `--thinking` that contradicts the name, and a level that the row does not list, exit with 2. An
  agy row puts the level into the slug (`<model>-<level>`).
- Exact ID: a text with `/`, or a `model` of an account of the table (for an agy row: the slug with each listed
  level), is an exact model ID. It skips name resolution and never changes: `openai-codex/<model>` is always
  Codex account 1. A table whose name is an exact ID, also as an exact ID plus a level, is not valid. Another text that
  is no table name works as before. The table wins over a native short name of a harness.
- Pi token limits: add `"limits": {"worker": {"contextWindow": 350000, "compactAtTokens": 325000}}` to a Pi row
  in `model-table.json`. Use the role name as the key. The limits apply to every account of that row.
  `spawn.py` matches the final `provider/model`, even for an exact ID. Use the same limits on rows that share a role and model.
  Each value is optional. Use positive integers in tokens. If you set both, keep `compactAtTokens` at or below
  `contextWindow`. A missing value keeps the usual setting.
  - Use a role from `roles.json`. Put the model and provider in `--model` before `--`.
    Native `--model` or `--provider` overrides exit with 2 if either model has limits for this role or the match is unclear.
    The role models check runs first and can refuse the override with exit 5.
  - `TENANTEXT_LIMITS_MODEL` names the selected `provider/model`. Switching away restores the other model's configured window
    and the launcher's compaction setting. Switching back restores the pane limits. Reload and resume check the active model.
  - `contextWindow` sets `TENANTEXT_CONTEXT_WINDOW`. The `context-window` extension only lowers a window.
  - `compactAtTokens` sets `TENANTEXT_PANE_COMPACT_AT_TOKENS`. At 325,000 tokens or more in this example,
    `settled-compact` summarizes with the kit instructions after a completed turn and its tools, before the next turn.
    It skips aborted, failed and truncated responses. Pi checks its own threshold after this step.
    With the default reserve, Pi checks for more than 350,000 − 16,384 = 333,616 tokens.
    Pi also checks before new prompts and handles overflow. A larger reserve can put its threshold below the pane limit.
    Without a pane threshold, the launcher setting applies after the run settles (default: 400,000).
  - Without `contextWindow`, `spawn.py` refuses a threshold that exceeds the window shown by `pi --list-models`
    when the listing proves the excess. A threshold above the real window has no effect if the listing omits or rounds it.
  - Check `session_env` in the output of `spawn.py --dry-run` before you start a pane.
- No level: the role models in force give the level (same harness and account), else `models.json` for the role and
  the harness (its `thinking`, else the level at the end of its table name when that name names the same row), else
  the harness chooses. An exact ID with no level takes the level of `models.json` the same way when the role models in
  force name a table name with no level. An agy row with no level exits with 2.
- Active account: the root value `active` gives one account per account family, for example
  `{"claude": "2", "codex": "2"}`. A row with one account needs no entry. Only the owner changes the active account.
  The owner can edit the file, run `python3 $S/model_table.py active <family> <account>` or use the Role models panel of the Herdr app.
  The panel runs `herdr-role-set --active` when the owner picks an account. Both commands change only `active`.
  `python3 $S/model_table.py active` shows the active accounts. No program switches the account by itself.
  An agent never calls `--active`. Only the owner runs `tenant-pi account login`, `adopt` or `use`.
  `login` uses `model_table.py add` to add a missing slot to matching rows without changing `active`.
  `use` changes the session default and the active account together. See [Accounts](../../docs/accounts.md).
- `--account N` selects account N of the row for one launch, also with no `--model` when the role models in force or
  `models.json` name a table name, and for Pi. A role slot whose row has no account N is no match. An empty
  `--account` exits with 2.
- Bad account: the check applies to the row of a table name in the request or in `models.json`, and to the row of
  each role choice in force whose final launch equals the launch (each reviewer slot, in each slot order, also with
  `--owner-word`). A launch that differs from each role choice gets the check of its own row only; an exact ID with no
  such row is not checked. The account is bad when it has no login (the
  mark `"login": false` in the table, or `login: false` in the shared Codex reading), or when the shared meter cache of
  the footer (`<XDG_CACHE_HOME or ~/.cache>/claude-pi-footer/`) shows 0% left in an open window. Codex: the reading of
  the footer profile (`codex-usage.json`, or `codex-usage-<key>.json` of another profile); each refusal needs a fresh
  `checkedAt`, also `login: false`, and a cached row a fresh `goodAt` too. Claude: `usage-<N>.json` with an account
  key that no newer reading of another slot holds; `rate-limits-<N>.json` has no account key, so it never refuses and
  never counts as quota. A strictly newer reading of the same window with quota lifts a 0%. When a 0% or the missing
  login remains, `spawn.py` starts no pane and exits with 2. The message names the account, the cause, the other accounts of the row with
  verified quota and with no reading, and the command that changes `active`. There is no fallback. Only `--account N`
  on the command line starts the launch, with a warning. A missing, old, unverified or malformed reading, and a value
  that does not convert, is no refusal.
- Role models and `models.json`: they can hold table names. A role part that names no table name reads as before
  the table, also with a table file: it starts with `--harness`, one such part that does not read voids the line, and
  a part that starts with `--model` is no part. A part whose `--model` value names a table name (also in matching
  quotes, which never stay in the model ID) takes `--model quickhigh`, `--model quick-high`, `--model quick high` and
  `--model quick --thinking high`, and `--harness` can stay out. Such a part that does not read stays in force and
  matches no launch (exit 5, unless `--owner-word`), also in the section of the handoff file; the other roles keep
  their choices. The role models check of `spawn.py` resolves both sides to the final launch (the harness, the
  account, the model ID and the level in force) with one resolution and compares them; each other difference exits
  with 5. A word of the owner (`--owner-word`) permits a launch that differs from the role models; the request
  resolves the same way. A table role gives its row and its account to a request with no `--model`; an `--account`
  or a `--thinking` of the request changes only that value (agy: the level in the slug). With `--owner-word` and no
  `--model`, an `--account` that this row lacks exits with 2, and `models.json` gives no other model. A slot with an
  exact ID matches only the same account, as before the table.
- Snapshot: `spawn.py` loads the table one time per launch, before the resolution; a table that is not valid stops
  each launch, also one with no model. The `active` command waits at most 10 seconds for a lock file beside the
  table, refuses a file that changed while it ran or that has a duplicate key, and keeps the line endings. The lock
  keeps `active` commands apart; an editor does not take it, so an editor save in the same moment can be displaced.
  The helper saves the current table as `model-table.json.prev` just before the replacement, even if the replacement fails.
- Output: the JSON line and the pane record carry the field `table` (the name, the row, the account and the level).

## 3. Start

In Pi with the `herdr_spawn` tool (the `herdr-watch` extension), start every
task session with `herdr_spawn`. One call does sections 3 and 4: it runs
`spawn.py`, sends the task with `ask.py` and watches the pane in the background.
Section 4 gives its parameters. Use the commands below for a dry run, for a
coordinator handoff, and in a session without the tool.

```bash
python3 $S/spawn.py --harness pi --role researcher --model example-model --thinking medium --cwd "$PWD" --dry-run   # shows the resolved values
python3 $S/spawn.py --harness pi --role researcher --model example-model --thinking medium --cwd "$PWD"
python3 $S/spawn.py --harness claude --role coordinator --model claude-opus-5-5 --thinking medium --cwd "$PWD"
python3 $S/spawn.py --harness pi --role scout --cwd "$PWD"                                                # model from the local file, else exit 2
python3 $S/spawn.py --harness claude --account 2 --role worker --model haiku --thinking low --cwd "$PWD"   # "launch claude2 haiku low worker"
```

`--account 1`, `2` or `3` starts the program `claude1`, `claude2` or `claude3` in place of `claude`, with the login of that
account slot (`docs/claude-accounts.md`, section "claude1, claude2 and claude3"). The flags, the role prompt and the
session variables stay the same. The output gets `account`, and the pane label shows the program, for example
`claude2:haiku/low`. When the program is not on `PATH`, `spawn.py` starts no pane and exits with 2; install it with
`node packages/tenantext/claude-code/install-launcher.mjs --slots`.

With a name of the model table, `--account` selects that account of its row, also for Pi (section "Model table"). Pi
has no account-specific launcher: its output names the account only in `table.account`, with no top-level `account`,
and its pane label shows `pi`.

The output is one JSON line with `name`, `model`, `model_source` and `thinking`.
`model_source` is `request`, `role models, <source>` or `models.json`, including with `--dry-run`. For a name of the
model table it is `model table name <name>` (a request), or the source and `, model table name <name>`. For `agy` with
no model from any source it is `harness default`: agy starts with its own default model.
A live launch also reports `pane_id` and `placement`; a dry run reports `command` instead.
Standard error reports `model: <name> (from <model_source>)`, for example `(from request)` or `(from role models, [Herdr app Start] line)`.
The name is the handle for `ask.py` and `close.py`. Tell the user
the name, harness, role, model and thinking level.

You can start several panes of one role at once. All spaces share one pane creation lock per backend
(`locks/spawn-<backend>.lock` in the state folder). Each launch waits up to 60 seconds for the lock.
If the wait expires, `spawn.py` exits with 1 before it creates a pane. A dry run takes no lock.

Before the agent starts, `spawn.py` sets the variables of the session in the shell
of the new pane, so the agent and each command that it runs inherit them.
`session_env` in the output shows them.

| Session | `OPENVIKING_RECALL_COMPRESS` |
| --- | --- |
| Task session (`worker`, `reviewer`, `scout`, `researcher`) | `off` |
| Primary session (`coordinator`, or `--interactive`) | default of the harness |

`OPENVIKING_RECALL_COMPRESS=off` turns the recall compressor of the memory
plugin off, so a task session makes no compressor model call.

## 3a. In a pane of the Herdr app

The Herdr app (`herdr-app`) keeps each pane as a terminal of herdr-core, and
`hc` is the CLI of herdr-core. Such a pane has `HC_TERMINAL_ID`. `spawn.py`
chooses the path from the backend (the `backend` entry of `contract.json`).
With no `HC_TERMINAL_ID` the backend is Herdr 1 with no check. When
`HC_TERMINAL_ID` is set, a candidate counts only when its pane or terminal is
live and is an ancestor of `spawn.py`; then a stale `HERDR_ENV` or
`HERDR_PANE_ID` does not count.

| The backend | Path |
| --- | --- |
| Herdr 1 (a classic Herdr pane, for example in kitty) | the `herdr` CLI, as section 3 says |
| herdr-core, and the terminal has the labels `herdr.space` and `herdr.tab` | `hc run` |
| herdr-core without these labels, or not clear | exit with an error; nothing starts |

When both candidates count, the nearer one (the inner one) wins. The `hc run`
path needs only `hc` (or `herdr-core`), not `herdr-app`.

On the `hc run` path the inputs, the name, the role prompt and the output line
are the same. These points differ:

- If `hc run` refuses a name with `name_taken` and gives no address, `spawn.py`
  reads the names again and tries once more with a higher number.
  `delegate.py` shows both names on standard error. The task goes only to the ready pane, once.
- The new terminal gets the labels `herdr.space` and `herdr.tab`, so the app
  shows it as a pane in the space of the caller. Each role has one tab in a
  space, and a coordinator goes into the tab of the caller (`LAYOUT.md`,
  section "On herdr-core"). The label `herdr.tab.name=<role>` names a new
  role tab in an app that reads it; an older app shows a number.
- The new coordinator of a handoff gets the label `herdr.split=down`, so the
  app puts its pane below the pane of the caller. No other role gets this
  value. An older app ignores it and puts the pane to the right.
- Each role other than coordinator gets the label `herdr.split=auto`, so the
  app splits the largest pane of the role tab, with the same split rule as
  Herdr 1. The app reuses no free pane. An older app ignores the value and
  puts the pane to the right of the last pane.
- A launch with a model gives the label `agent.model=<model>` (the resolved
  model ID, for example `claude-opus-5-5`), and `agent.thinking=<level>`
  when a thinking level is in force. For agy the level is its effort; a slug
  that carries the effort (`-high`) gets no `agent.thinking`. herdr-core puts
  both into its note to the parent: `<hc>t7 proj-worker-1 (claude-opus-5-5
  medium) is blocked (permission). See: hc read t7</hc>`. An older core
  ignores them. A launch with the default model of the harness gets neither
  label. The labels hold the model and level of the launch; a later model
  change inside the agent does not change them.
- Each role other than coordinator gets the label
  `skill.coordinator=<address>` in the same `hc run`: the address of the
  caller when the caller is a coordinator, else the valid `skill.coordinator`
  of the caller. Else no label. The link is for display only (`LAYOUT.md`,
  "Coordinator link"). `--dry-run` shows it in `command`.
- herdr-core gives a new terminal its own environment. `spawn.py` starts the
  agent through an interactive shell of the user (`$SHELL -ic`), so the agent
  gets the same `PATH` and variables as a pane that the user opens.
- `pane_id` in the output is the herdr-core address, for example `t13`. The
  output has `"backend": "herdr-core"`.
- `init.py` and `panes.py` work there too: `init.py` prints the space, the
  tab, the role and the role tabs, and `panes.py` lists the live local
  terminals of the space. `ask.py`, `last-reply.py` and `close.py` work as
  sections 4 and 5 say; `handoff.py` works as the section "Coordinator
  handoff" says.
- These scripts act only on a local, live terminal (no address with `/`).
  `ask.py` sends each prompt once. For `agy`, it uses `hc send` and follows the transcript.
  For other agents, it uses `hc send --wait`. A message to you
  ends that wait early: `ask.py` prints one line on stderr and waits again
  with `hc wait`, never with a second send. The hint after a timeout is
  `ask.py <address> --wait-only`.
- Transcripts: herdr-core wraps the sent text, so the user entry of the
  target is `<hc from="...">prompt</hc>`. The `from` value is your address,
  or your address and your name, for example
  `<hc from="t1f tenant-pi-worker-1">`. A Claude Code pane names
  its session in `~/.claude/sessions/<pid>.json`; `ask.py` reads the session
  of the same pid, also after `/clear` or a resume. A Pi pane writes to
  `<agent dir>/sessions/<folder of the cwd>/` (a `spawn.py` pane has
  the profile folder under `~/.pi/profiles/` in `PI_CODING_AGENT_DIR`). On
  herdr-core the end of a Pi turn comes from the status of the core, not from
  the session file. After the turn, `ask.py` searches for the one file that
  holds the prompt, inside or outside the wrapper, every 2 seconds for up to
  20 seconds, inside `--timeout`.
- `close.py` ends a terminal with `hc kill` only when `spawn.py` wrote a
  valid record for it on herdr-core in your space. Its refusal line names
  `hc kill <address>` as the command that the user can order.
- Exit 4 also covers an agent that gave no status in the start time. Read its
  screen with `hc read <name>`.

### Role set launch (`herdr-role-set`)

`scripts/role_set.py` (linked at `~/.local/bin/herdr-role-set` by the kit
installer) is the helper that the Start button of the Herdr app runs on the
computer of the space. It runs with no `HC_TERMINAL_ID`, no `HERDR_ENV` and no
`init.py` record, and takes its space and role settings from `--set '<json>'`
(plus optional `--dry-run`). The space ID is an opaque non-empty UTF-8 string
with no whitespace and no control characters, passed to `hc` as one argument
without a shell; a well-formed space ID with no live local terminals exits `0`
with zero actions.

An overview for people, with a picture of the Herdr app, is in
[`docs/role-set.md`](../../docs/role-set.md).

- Empty shell terminals in role tabs (`LAYOUT.md`, with `researcher` covering
  `scout`) get the configured harness, model and thinking through the same
  command builder as `spawn.py`. A terminal is treated as empty only when it is
  live, reports no app, agent, valid skill record or status state, and its
  foreground process is a known shell with `foreground.pid == terminal.pid`.
  Terminals that already host an agent, have an unknown foreground, or lie
  outside a role tab are skipped. Each launch command and prompt is built and
  the pane record is read from disk before the final `hc get` of the terminal;
  after that read, validation checks fresh metadata against the pre-read record
  and saved terminal identity (no state file such as a pane record, job file or
  transcript is read between the final `hc get` and `hc send`), and `hc send`
  follows directly. If the space, role
  tab, foreground, or agent state changed, the terminal is skipped.
- When the coordinator role is set and a live Claude Code, Pi or `agy` coordinator's
  input-side transcript context size (from the transcript lookup of `ask.py` for
  Claude Code and Pi, or the single open presence lock on `/proc` on Linux for
  `agy`) is above 200000 tokens, `herdr-role-set` stages the handoff command in
  the chat input of the coordinator and presses no Enter: the owner adds text at
  the end and submits it. The command is
  `/tenantext:handoff_coordinator <harness> <model> [<thinking>] [roles=...]`
  for Claude Code and `/handoff_coordinator <harness> <model> [<thinking>]
  [roles=...]` for Pi and `agy`, with one space at the end. A Pi profile of
  the kit has both names. The staging keeps the plain name for a session that
  has only that name, for example an `agy` session. The coordinator is the live agent
  with the coordinator record or label (newest if more than one). A space with
  no explicit coordinator uses a fallback coordinator: a live agent whose live
  `hc` agent metadata (`status.app` or top-level `agent`) gives a supported
  harness (`claude`, `pi`, `pi-bolt` or `agy`) and whose foreground program is
  one that this harness runs under (`FALLBACK_FOREGROUND`: `claude` for Claude
  Code, `pi` for `pi` and the old agent name `pi-bolt`, `agy` for `agy`), with no `skill.role` label,
  no valid record (even a roleless record) and no task role, outside the
  task-role tabs, whose `where` label ends in ` / 1` or ` / coordinator`. An
  unknown harness, an empty foreground name, or a foreground that does not match
  the app (for example a shell or `vim` under stale `claude-code` metadata) is
  no fallback coordinator. Its harness comes only from live `hc` agent
  metadata, never from a saved record. Two or more fallback candidates
  of any harness (Claude Code, Pi, `agy`, or mixed) suppress both the handoff
  and the role-models notice; the newest candidate still supplies the token
  count, and above 200000 tokens with a coordinator choice the reason is
  `more than one possible coordinator`. A Pi session with no saved record has
  unknown tokens (`null`), so Start does not hand it off automatically (it can
  still receive a role-models notice when it is the sole fallback candidate).
  A first-tab coordinator with no coordinator record must run `init.py` before
  `handoff.py`; `/handoff_coordinator` instructs this step. When one or more
  task roles are set, the last argument is `roles=<role>:<harness>:<model>[:<thinking>],...`: the
  `spawn.py` inputs of researcher, worker and reviewer, in this order, for each
  role that is not on Any, then the filled reviewer slots `reviewer2` to
  `reviewer4` (section "Reviewer slots"). A `claude` slot with an account has
  the harness field `claude1`, `claude2` or `claude3`. A value with a space, a comma or a colon refuses the
  run before any launch. A coordinator choice with the `agy` harness hands off
  to an `agy` coordinator: the command carries `agy` and the slug of the choice,
  for example `gemini-4-neon-xhigh`, and no thinking level, because the slug
  holds the effort. A table choice (the item "Model table labels" below) gives
  the harness and the name of its row instead, and its level as its own
  argument, also for `agy` (`agy neon high`): `spawn.py` builds the slug of the
  row from the level. A live `agy` coordinator gets a token count (from its single
  open presence lock on `/proc` on Linux) and stages `/handoff_coordinator`
  above 200000 tokens, using the `agy` command skill that the `agy` module
  links. On platforms without `/proc` (such as macOS) or without a unique
  presence lock, its token count is `null` and no handoff is staged.
  Unknown tokens give `null` and no handoff. Before the stage, the helper
  finishes the command build, transcript lookup, token count, space-wide
  sole-fallback check (for fallback targets: still no explicit coordinator and
  this terminal is still the sole fallback candidate), and target pane record
  read before its `hc get`; after that read, `validate_coordinator_reread` and
  `coordinator_prompt_state` read no state file. A coordinator whose space, role
  tab, harness, PID, fallback eligibility, transcript, or token threshold
  changed is skipped (reason on stderr, exit `0`). A still-eligible coordinator
  at its prompt gets the command: state `idle` or `done`, or state `working`
  with a `status.msg` that ends in ` still running` and at least one child
  record in state `working` (`hc get` gives a child record as an object with
  `state` or as its bare state string). Claude Code reports that `working` form
  after a completed turn while it waits for background shells, agents or
  monitors (for example `1 shell still running`); in a turn the message is the
  detail of the tool call. Any other `working`, `blocked`, missing or other
  state refuses with exit `1` and a line that says what the owner can do (for a
  turn: wait for the end of the turn and press Start again), because text typed
  into a turn or into a question can answer it. No retry. A tool detail that
  itself ends in ` still running` while a background task runs looks like the
  prompt; then the command goes into the input during the turn.
- The stage: `hc send` always presses Enter, so the helper types with
  `hc type` (feature `type_draft` of `herdr-core`), which types one line with
  no Enter and holds it as a draft. It reads the pane record again, then runs
  `hc connect` in framed mode: `terminal.get` (the last read, with the same
  in-memory checks directly before the typing) and `terminal.read` of the
  screen. Then it runs `hc --json type [conditions] -- <terminal> "<text>"`
  (never `--force`). The conditions come from the last read: `--if` with the
  status word, `--if-app` with `status.app`, and for `working` `--if-record`
  with each `working` child record that has a title. `herdr-core` checks them
  as it types: the status word, the app, and the presence and title of each
  named child record, not its state and not `status.msg`. So a background
  task that ends between the last read and the typing gives exit `10`, a skip,
  when its record goes away or gets another title, even when the coordinator
  is still at its prompt. This is a deliberate
  cautious skip; the owner presses Start again. Then the helper reads the
  screen again until the command shows in the input, at most 5 seconds. Each
  read and its reply end in these 5 seconds. Only the screen read-back proves
  the stage.
- The reply of `hc type` maps by exit code and `error.kind`, never by the
  message: exit `9` (`blocked`) refuses the run (exit `1`); exit `10`
  (`status_mismatch`: a condition changed, or on Unix, with `--if-app`,
  `--if-record` or `--if=done`, the shell of the terminal is back in front or
  the core cannot read the program in front) and exit `13` (`draft_present`,
  an earlier `hc type` still holds a draft; it does not prove this text) are
  skips (exit `0`). Each other refusal of the table of `hc type` is a failed
  stage with nothing typed. Exit `5` (`unavailable`), a timeout and each other
  reply, also a malformed one, are an unknown outcome. No reply types again:
  no second `hc type`, no `hc send`, no `hc type --release`, and no viewer
  method except after the two fallback replies of the next item, when
  `hc type` typed nothing.
- The fallback, the viewer method: only exit `1` (`needs_update`, a core
  without `type_draft`) and an `hc` with no subcommand `type`. After exit `2`
  (`usage`) the helper decides by the CLI alone, with one call that types
  nothing: `hc type --help`. Exit `2` with `usage` there means no subcommand
  `type`, so the fallback. Exit `0` means that the `hc` has `type`, so a
  failed stage with nothing typed; each other reply or a timeout is a failed
  stage with nothing typed too, and no fallback. On the same connection the
  helper sends `terminal.attach` as a typing viewer at the size of the
  terminal and with no display facts (so neither the size nor the colors
  change), and one data frame with the text and no Enter, as `hc attach` does
  for a person. The handoff line then has `"method": "viewer"` and a `detail`
  that says why, and each error line of that stage starts with the same fact.
- The input on the screen: the lines between the last two rules of `─` (the
  input box of Claude Code, Pi and `agy`). Text outside the box, for example the
  history above it, never counts. The compare ignores whitespace and box
  characters, so a command that wraps over more rows matches.
- The stage types only when the read proves that the input holds no handoff
  command. When the input already holds `/tenantext:handoff_coordinator` or
  `/handoff_coordinator`, the stage types nothing: a skip with the reason
  `a handoff command is already in the input`, exit `0`. So a second Start
  adds no second command.
- The stage also types nothing when the read is not `complete`, the screen is
  empty, the screen shows no input box, or a rule of the box holds the scroll
  marker of the Pi editor (`↑ 2 more` or `↓ 2 more`: rows of the input out of
  view). Then the skip reason tells the owner to look at the input or to type
  the command, and gives the command. Exit `0`.
- The stage waits at most 15 seconds. A failed stage is exit `1` with a line
  that starts with `handoff not staged:`, and nothing is typed. After the
  write, only the input box of a complete read-back proves the stage: a
  read-back without the command or without an input box, a failed or late
  read or a lost connection is an unknown outcome (exit `1`, with
  `look at the coordinator terminal`), and the run types nothing more. The line
  of a staged command is
  `{"version":1,"action":"handoff_staged","terminal":"<address>","ok":true}`
  (with `method` and `detail` after the viewer method); it counts in `done`
  and has no `pending` and no `result`.
- A draft of the owner in the input stays: the command goes in at the
  cursor, after the draft, and is no slash command until the owner moves or
  deletes the draft. The helper refuses only a handoff command in the input,
  no other draft.
- `herdr-core` holds the text of `hc type` as a draft: `hc send` to that
  terminal fails with exit `12` (`draft_held`) and core notes wait, until the
  owner presses Enter, the program ends or is replaced,
  `hc type --release <terminal>` ends the hold, or on Unix the shell of the
  terminal comes back in front (when the text was typed into a program that
  runs from that shell, and the core could read that program). Guessed clears
  (`ctrl+u`, `ctrl+c`, `Esc Esc`) keep the hold. Warning: send or release a
  held draft before a core upgrade or downgrade; an older core does not keep
  it.
- Warning, the viewer method only: an agent message or a core note to the
  coordinator waits for that draft only `draft_wait` seconds after the last
  key (`herdr-core` config, default 60). Then `herdr-core` types it after the
  command and presses Enter, and the handoff starts with that text in its
  arguments. Finish the command soon after Start, or clear it.
- A real run that plans no handoff (for example tokens at or below 200000,
  unknown tokens such as a Pi session with no saved record or an `agy` session
  without a unique presence lock, or no coordinator choice) and has a single live coordinator plans
  one line, the role models notice, when one or more task roles are set. The
  notice is an alternative plan when no handoff is planned, not a fallback after
  a planned handoff fails its pre-send recheck, and two or more fallback
  candidates suppress it as well. The line starts with
  `[Herdr app Start]` and gives the `spawn.py` inputs of researcher (also
  scout), worker and reviewer, and the rules: they come before the local
  models file and before memory, and a later word of the owner for one task or
  one role wins. The parent, the detached send child, and the synchronous fallback
  each run the same pre-send recheck as the handoff (space-wide sole-fallback
  check for fallback targets, pane record read before the final `hc get`, then
  `validate_coordinator_reread` and `coordinator_prompt_state` with no state-file
  read; no transcript or token check). A coordinator that is not at its prompt or that
  changed gets nothing: a skip line on stderr and exit `0` in the parent or
  synchronous fallback, or `outcome: "not_delivered"` and `ok: false` in the
  result file from the detached child. The send runs in a background terminal
  of `herdr-core` (see below), with the files
  `<state>/role-set/notice-send-<run id>.json` and `notice-job-<run id>.json`
  (the child removes the job file when it reads it; result files older than
  7 days go at a later send), `--if idle` for `idle` and never `--force`. In the
  fallback in the run, a send that fails is a skip line and exit `0`. The line
  is `{"version":1,"action":"role_models","terminal":"<address>","ok":true,"pending":true,"result":"<path>"}`
  (no `pending` and `result` in the fallback), it does not count in `done`, and
  `times` has `notice`. The record `<state>/role-set/notice-last.json` (mode
  600) keeps the address, the roles value, the coordinator program PID and the
  terminal PID; a later Start with the same four values sends no notice while
  that entry is still the newest role models source of the coordinator. When a
  later role models line in the transcript of a Claude Code or Pi coordinator
  gives another choice, or its transcript cannot be read, the same Start sends
  the notice again and writes the entry again. The compare takes what the
  owner chose, not only the launch of today: the launch, the row and the kind
  of account. A name of a row with more than one account, given with no
  account, follows the active account. An exact ID, a name with `--account` (or
  `claude1` to `claude3`) and a name of a row with one account are fixed. The
  row of a name is its row. The row of an exact ID is the one row that gives
  its launch; an exact ID that more than one row gives has no row. So a pasted
  `--model opus5.5medium` is another choice than a Start card with Claude
  account 2, also while account 2 is active, and the reverse. Two rows with
  the same launch are two choices, and an exact ID that both rows give is a
  third choice. Two spellings of one choice of the same kind stay equal, for
  example `slughigh` and `slug-model-high`, two forms of the same fixed
  account, or a name with `--account 2` and its exact ID when one row gives
  that launch. The
  parent writes the entry before it starts the background send, and the job
  carries the value and both PIDs. When the child ends with a known
  `not_delivered` outcome (a refused recheck, or `hc send` reports
  `not_delivered`), it removes that entry if the entry still holds the same
  value and PIDs, before it writes the result file, so the next Start can send
  the notice. An `ok`, `error` or unknown outcome keeps the entry, and a pending
  send keeps it until the child ends. When the background terminal does not
  start, the parent removes the entry and writes it again only after a
  delivered synchronous send. Entries older than
  7 days go; a record that cannot be read or written never fails the run. A
  dry run has `role_models`: `true` when these conditions hold at plan time
  (the prompt state is not part of it). A dry run also has `role_models_text`:
  the same one-line notice with `[Herdr app Role models]` in place of
  `[Herdr app Start]` for the owner to copy and paste into a live coordinator,
  or `null` when no task role is set. It depends only on the task-role choices:
  it is present also with no live coordinator, with a planned handoff, or when
  the notice record holds an equal send. A role models line counts only in a message
  of the owner (typed or pasted), from `herdr-role-set`, or as the section
  "Role models of the owner" of the handoff file that started the session; a
  line in tool output, a quoted example, another file or a web page does not
  count.
- `spawn.py` checks the role models for each researcher, scout, worker and
  reviewer that a coordinator pane starts (a pane with a coordinator record).
  It collects three sources, and the newest by time wins:
  - A role models line in the transcript of the caller: the path that Herdr
    gives, else the session of the calling Claude Code process, else
    `PI_SESSION_FILE` (the bash tool of Pi and `herdr_spawn` set it). The line
    starts a line of a message of the owner or of `herdr-role-set`, outside a
    fenced code block and a block quote. A message of another agent pane
    (`<hc from=...>`), a tool result, a hook or SDK prompt does not count. A
    forwarded block inside a message of the owner, for example after a draft,
    does not count either. A forwarded block starts at an opener that
    herdr-core types: `<hc from="...">`, or `<hc>` and the address of a child
    pane (`<hc>t7 worker exited ...`). It ends at its `</hc>` in the same
    message. Each other `<hc>` or `<hc ...>` is text. Only the tags give the
    end of a block: each opener inside a block needs its own `</hc>` first,
    also in an example. An opener with no end is text. An opener inside a
    fence, a block quote or an inline code span of the owner is text too. An
    inline code span counts only when its opening and closing backticks are
    on the line of the opener. The lines after such text count as usual. Each
    line end of Python ends a line (also U+2028), and `ask.py` quotes a role
    models line at each of them.
  - The section "Role models of the owner" of the handoff file in the record of
    the caller, at the time of the record. `handoff.py` gives the file to
    `spawn.py` as `--handoff-file` when it starts the new coordinator. The text
    of a prompt gives no handoff file.
  - The entry of the Start notice record for the caller terminal, when its
    terminal pid and its coordinator process still match.

  The newest source counts as a whole; a role that it does not name gets no
  check. The researcher choice also applies to the scout. Without `--model`,
  the role models give the model and the thinking level before `models.json`.
  The check compares the exact model ID after the usual resolution (harness,
  account, model, thinking level): pass the ID of the role models or no
  `--model`. `spawn.py` maps a Claude alias only through the model table: with
  a table row that has `opus`, `opus` is that row; else `opus` differs from
  `claude-opus-5-5`. A Pi short name that `pi --list-models` resolves to the
  same ID is the same. For `agy`, the thinking level is the effort of the slug
  or `--effort`. A reviewer passes with the inputs of a reviewer slot that the
  role models in force name (section "Reviewer slots"). Inputs that differ start nothing:
  exit 5. A native model,
  provider, thinking or effort argument after `--` (also in `extra_args` of
  `herdr_spawn`) is refused the same way; for Claude also `--settings` (a file
  or JSON), because its `env` and model routing can change the model and the
  effort. `--owner-word "<text>"` carries a
  later word of the owner: the pane starts, and the field `role_models` of the
  output and of the pane record holds the role models in force, the text, and
  the native arguments that it let pass (`native_args`). With no role models in
  force, there is no check.
- `ask.py` puts `> ` before each line of a prompt that starts with a role
  models prefix, so a prompt of another agent does not set the role models of
  its target.
- Limits of the check. An `agy` coordinator has no transcript that `spawn.py`
  can read: a `[Herdr app Role models]` line that the owner pastes does not
  count for it, so the owner uses Start or Copy All for an `agy` coordinator. On Herdr 1,
  a line that another pane sends by a path other than `ask.py` has no mark of
  its origin and counts like a line of the owner.
- Delivery is best effort by the owner's decision (the owner presses Start and
  watches the terminals). The pre-send checks lower the risk of acting on an
  occupied or changed terminal, but are no proof (for example, a shell waiting
  in a builtin such as `read`, or a change after the final read, is not ruled
  out), and `herdr-core` performs no prompt-readiness or session-identity
  check at delivery time; only the stage gives it the status word, the app
  and the working child records of the last read as conditions of `hc type`.
  Each `hc send` waits for the smaller of
  90 seconds and the remaining 10-minute run deadline; on timeout, the helper
  reports an unknown delivery outcome and never sends again; the background
  notice send waits 90 seconds and writes that outcome to its result file.
  `herdr-core` holds a send up to 60 seconds after a person's last key in the
  terminal, so a draft near the end of the run can give that unknown outcome.
  The stage of the handoff does not wait for a draft: `hc type` waits only
  for a pause of about 3 seconds in the typing of a person, and the viewer
  method types at once.
- An `agy` pane gets the role prompt file and the first message of
  `spawn.py` (`agy_first_message`), after the other launches and the
  staged handoff. The startups of the panes can overlap; the helper waits at most
  90 seconds in total for their ready status: `status.app` is the `agy` app
  of `herdr-core` (`antigravity`), the `foreground` program is `agy`, and
  the state is `idle` or `done`. Then the helper tries to deliver the
  message with `hc send` (`--if idle` for `idle`) and does not wait for the
  turn. The launch line of an `agy` pane reports the outcome and has two
  more keys: `role_prompt` (the file, as in `spawn.py`) and
  `first_message` (`"sent"`: delivered, the turn is not confirmed; or `"not
  sent"`). A `"not sent"` line also has `first_message_error` (for example a
  startup question, no ready status in 90 seconds with what the terminal
  runs, a failed send, or a run that stopped first). The line keeps
  `ok: true` and the terminal address, and the run goes on. Check
  `first_message` before a task goes to the pane: for `"not sent"`, read
  the terminal and send the first message by hand if it is needed.
- In the full edition, `herdr-role-set` checks the space's separate `agy_skip.py`
  settings for task and coordinator launches on `core`. Each enabled launch
  uses the rules of `spawn.py` (section 3b): `--dangerously-skip-permissions` and session-only
  `--settings '{"trustedWorkspaces":["<real cwd>"]}'` from the terminal's
  existing absolute working directory (never the helper's own `cwd`), and sets
  `"agy_skip": true` on each affected entry in `--dry-run` `launch` and on the
  real-run `launch` line. A missing, relative or non-directory terminal `cwd`
  refuses the launch; a working directory change on the pre-send `hc get`
  skips the terminal. Staging a handoff starts nothing. The successor uses the
  coordinator setting at launch. Neither setting affects `pi` or `claude`.
- Dry run prints one preview JSON line on stdout (including `launch` and
  `skip`). A real run writes only finished `launch`/`handoff_staged`/`role_models` action lines
  (`ok: true`) and the final summary line on stdout, with one plain line on
  stderr for each skipped terminal (both plan-time and delivery-time skips,
  combining reasons, excluding a coordinator that gets a staged handoff, and
  replacing line breaks and control characters in dynamic fields with spaces).
  The final summary line of a real run, `ok` true or false, has `times`: the
  whole milliseconds of each step that ran (`total`, `discover`, `plan`,
  `launch`, `notice`, and for a handoff `context`, `get`, `stage`), with
  `coordinator_status` (the status read before the stage).
  The notice `hc send` runs in a background terminal of `herdr-core`
  (`hc run --bg --no-parent --rm --no-notify`, with no space or tab label),
  because `hc exec` ends each process that the helper starts when the helper
  ends. So the run does not wait for a send that `herdr-core` holds. The notice
  line has `pending: true` and `result`, the path of the file
  `<state>/role-set/notice-send-<run id>.json` where the child writes `ok`,
  `outcome`, `error`, `send_ms` and `send_result` (the JSON object of
  `hc send --json`) when the send ends. When the background terminal does not
  start, the helper sends in the run itself, with no `pending`. The stage of
  the handoff needs no background terminal: `hc type` waits for no draft,
  only for a short quiet pause, and `herdr-core` takes the keys of a viewer
  at once, so the stage ends within its 15 seconds.
  Exit codes are in `contract.json` (`role_set`: `0` ok, `1` action or internal
  error, `2` bad input).
- The fixed model keys are `claude/<alias>`, `codex/<name>`, `google/neon`
  (Pi, `google-ai-ultra/gemini-4-neon`), `agy/neon` (the harness `agy`,
  model `gemini-4-neon-<thinking level>`, default `high`), `agy/opus`
  (`claude-opus-5-5-<thinking level>`, default `medium`), and `agy/sonnet`
  (`claude-sonnet-5-5-<thinking level>`, default `high`). The thinking levels
  are `low` to `max` for `claude` and `agy/neon`, `low` to `high` for
  `agy/opus` and `agy/sonnet`, `low` to `xhigh` for `google`, and
  `minimal` to `max` for `codex` (`low` to `max` for `codex/astra`) and
  `copilot`.
- Model table labels. With the model table of the owner (section "Model
  table"), a role takes a table label `table/<harness>/<name>`, for example
  `table/pi/astra`: the `alias` of a row and its harness. It takes each level
  that the row lists; the window offers its own display list of them. The run
  reads the table one time (`spawn.TABLE`) for its checks, its texts and each
  launch; the check of the notice record reads the table again.
  - Refusals (exit `2`, `{"version":1,"ok":false,"error":"<cause>"}`, before
    anything starts): no table file, a table that is not valid (the fault), no
    row with that name and harness, a level that the row does not list, no level
    for a row whose slug carries the level (`agy`), and an `account` key
    together with a table label. A row whose alias does not match
    `[A-Za-z0-9._-]{1,64}` cannot be a label.
  - An old fixed label follows the table at each of its levels
    (`model_table.follow`, one place for `role_set.py` and the app). At one
    level, the candidates are the rows of the same harness with an account
    whose model is the exact model of the label at that level today. A model
    with `<level>` counts with each level that the row lists; a literal slug
    counts as it is. With exactly one row that lists the level, the label means
    that row at this level. An `agy` label with no level takes its default
    effort, and the row must list that effort. No row, more than one row, a
    level that the row does not list, an `account` key, no table file or a
    table that is not valid: the label keeps its exact model, as before. An
    exact ID that a request names stays exact: `openai-codex/<model>` is still
    Codex account 1.
  - A label whose one row at a level has a name with no label shape fails
    closed at that level. The label means that row, and no text can name the
    row; its exact ID would drop the checks of the row. A Start that launches
    the choice or sends it in a text refuses. `labels.<label>.cause` names the
    row only when no level of the label follows a row with a label shape.
  - A launch of a table label or of a label that follows a row takes the
    active account of the row (the root `active`), not the account whose model
    matched. So `codex/astra` starts on the active Codex account, and a Claude
    label starts `claude<active>` (for example `claude2`) for a task pane, and
    for the new coordinator of a handoff. With no level, `models.json` gives
    the level for the role, else the harness chooses.
  - The texts name the row: `reviewer: --harness pi --model astra --thinking
    medium` in the role models line, `reviewer:pi:astra:medium` in `roles=`
    and in the notice record, and `claude opus5.5 xhigh` or `agy neon high` as
    the target of the handoff command. A label that follows no row gives its
    exact ID. With no valid table, the texts are those of before the table.
  - Before it uses a text, the helper reads the text back as the new
    coordinator reads it. Each choice must read back as the same launch, and a
    table choice as the same row on the same account. So the reader of the
    text applies the checks of the row: the account, the login, the quota and
    the level. The helper never writes the exact ID of a row in place of its
    name. The read-back uses the compare of the notice record: a fixed account
    stays fixed, and a name that follows the active account stays a name that
    follows, also in the `roles=` value of a planned handoff.
  - A text in which a choice does not read back is not given: the dry run
    gives `role_models_text` or `handoff_command` as `null`. The check is per
    choice: a part that a reader refuses changes no other choice.
  - The Copy text and `start_refusal` are independent. `start_refusal` names a
    text that does not read back only when the run sends that text: the role
    models notice that the run plans, or the handoff command of a planned
    handoff. A choice that `roles=` cannot hold (a space, a comma or a colon,
    for example a Copilot ID with a colon) skips the notice, as before the
    table. With a planned handoff, the Start refuses it. The first Start after
    a change of the value sends the notice again (the record compares the
    value).
  - The dry run has `table_roles`: for each key with a table choice whose row
    has a label shape, the table lookup now: `{"label","saved","name",
    "harness","account","model","thinking","problem"}` (`saved`: the label of
    the payload; `problem`: the text of `model_table.account_problem`, or
    `null`). It is not the whole launch: a `thinking` of `null` takes the level
    of `models.json` or of the harness. It is `{}` with no such key. It has
    `start_refusal`: the text of the first choice that Start would use and
    cannot carry, else `null`. Start uses the choice of each launch of the
    plan, each choice of a text that it sends, and the coordinator choice with
    a planned handoff. It refuses a label that fails closed, a text that does
    not read back, and a launch that the table refuses: the row, the level, a
    bad account, or no program `claude<N>`. The dry run looks up no model in
    the listing of Pi or agy; only a `copilot/<id>` label reads the Pi listing.
    A table that is not valid gives its fault in `start_refusal` for each
    Start, also with no launch.
  - The real run resolves each launch before the first launch, with the steps
    of `spawn.py` `main`: `apply_table` for a table choice, `resolve` (with the
    listing of Pi or agy), `check_table_account`. With a model table, it also
    resolves the target of a planned handoff command with these steps, as
    `spawn.py` gets it from `handoff.py`; with no table file, the handoff is
    staged as before the table. The start refusal, or a launch that these steps
    refuse, refuses the whole run: exit `1`,
    `{"version":1,"ok":false,"done":0,"error":"<text>"}` with `times` and
    `handoff_command`. There is no fallback to another account.
- `herdr-role-set --models` is read-only. It starts no pane, writes no file and
  calls no `hc` command. It runs `--list-models` with the Pi launcher of
  `spawn.py` (`launch.pi_executable`, else `pi`), reads the model table and the
  meter cache, and prints one JSON line:

  ```json
  {"version":1,"ok":true,"providers":{"copilot":{"models":["copilot/<id>"],"thinking":["minimal","low","medium","high","xhigh","max"]}},"table":{"version":1,"status":"ok","error":null,"active":{},"rows":[],"left_out":[],"labels":{},"set_active":true}}
  ```

  `models` holds each `github-copilot` model of the listing as `copilot/<id>`,
  in the order of the listing. The Claude models of Copilot (IDs that start
  with `claude-`) are left out. A listing with no `github-copilot` line gives
  `"models":[]` and exit `0`. A failed listing (no Pi, a non-zero exit, or no
  result in 20 seconds) prints `{"version":1,"ok":false,"error":"<cause>"}`
  with `table` and exits `1`. The table never makes `--models` fail:
  - `table.status` is `ok`, `none` (no table file) or `invalid` (`error`: the
    fault, one line of at most 300 characters). With `none` and `invalid`,
    `active`, `rows`, `left_out` and `labels` are empty. A helper with `table`
    accepts table labels and follows old labels.
  - `table.set_active` is `true` for all three statuses. It tells the panel that
    the helper supports `--active`. With an older helper that omits this field,
    the panel shows the account without a drop-down.
  - `active` is the root `active` of the table. `rows` has one object per row
    with a label shape, in table order: `{"label","name","harness","family",
    "levels","needs_level","account","accounts","model","problem"}`. `levels`
    is the whole `thinking` list of the row; `needs_level` is `true` when the
    slug carries the level; `account` is the account of a launch now;
    `model` is the model of that account (with `<level>` for `agy`);
    `problem` is the text of `model_table.account_problem` or `null`. A row
    with no label shape goes to `left_out` as `{"name","harness","cause"}`.
  - `labels` has one entry per fixed label: `{"harness","exact","row",
    "levels","default_level","cause"}`. `exact` is its model today (`agy`:
    with `<level>`); `row` is the label of the row that it follows, or `null`;
    `levels` are the levels with which it follows the row; `default_level` is
    the default effort of an `agy` label; `cause` says why `row` is `null`.
    The entry has room for one row. A label that follows two rows at other
    levels gives the first of them in table order, with its levels only.
- `herdr-role-set --active <family> <account>` saves the owner's choice on the
  computer of the space. An agent never calls `--active`. Only the owner runs
  `tenant-pi account login`, `adopt` or `use`. An agent can read `tenant-pi account status`.
  The command takes no other argument, not even `--dry-run`.
  It uses the same lock and `.prev` file as `model_table.py active` (section
  "Model table"). It lists no Copilot models, calls no `hc` command and starts
  no pane. It reads the table again and prints one JSON line:
  `{"version":1,"ok":true,"table":{...}}` (exit `0`). The `table` field has
  the same form as in `--models`. Bad arguments or a table error leave the
  table unchanged: `{"version":1,"ok":false,"error":"<one line>"}` (exit `2`).
  With any other exit code or no answer, the helper may already have saved the
  choice. Read the table again with `--models`.
- `herdr-role-set --coordinator-tokens` is read-only. In one call (bounded by a
  20-second deadline) it lists live local terminals across all spaces, picks
  each space's coordinator (an explicit coordinator wins; otherwise the newest
  live agent with live `hc` agent metadata, no shell foreground, no `skill.role`
  label, no valid record, no task role and outside task-role tabs whose `where`
  label ends in ` / 1` or ` / coordinator`), reads its transcript token
  count, and prints one JSON line:

  ```json
  {"version":1,"ok":true,"spaces":{"<space id>":128000,"<other space id>":null}}
  ```

  It counts Claude Code and Pi via `ask.py`, and on Linux counts `agy` via the
  single open regular `~/.gemini/antigravity-cli/presence/<id>.lock` descriptor
  of an `agy` process owned by the terminal PID (`foreground.pid`, else the
  single `agy` child of the terminal PID) and the last `DONE`
  `PLANNER_RESPONSE` (`input_tokens` + `cache_read_tokens`) in its transcript.
  Unverified ownership, unreadable descriptors or child listings, zero or
  multiple presence locks, a missing transcript, or no `/proc` (such as macOS)
  gives `null`.
  For a Pi coordinator, the live `desktop-chat` child record of the terminal
  (app `pi`, title the session ID, msg the session file) wins over the saved
  session link when live `hc` agent metadata names Pi, the foreground
  program is `pi`, and the foreground `argv` names no other agent. The `argv`
  check reads the program of `argv[0]`, or the script after `node`, `nodejs`
  or `bun`, as the Herdr app does. It does not read shell wrappers such as
  `bash -lc`. The count comes from that one file: a regular file, not a link,
  under `sessions` of a Pi agent directory, whose header has that ID and an
  absolute working directory with the same real path as an absolute working
  directory of the terminal. A record that is `null`, that
  fails a check, or whose file has no turn after its last compaction gives
  `null`. Without the record or the live Pi evidence, the saved-link count
  stays. This count is for display only: `--coordinator-tokens`, and
  `coordinator_tokens` and the preview of `--dry-run`. A real `--set` does not
  read the record. The handoff decision, the notice and the revalidation use
  the saved-link count only. A preview line that names a handoff or its skip
  reason shows the saved-link count, marked `saved` when the display count
  differs.
  `--set` and its `--dry-run` use the same coordinator fallback rule for
  `coordinator_tokens`, and require a single fallback candidate for handoff and
  role-models notice (two or more fallback candidates of any harness suppress
  both actions while the newest still supplies the count; see the handoff rule
  above).
  Extra arguments exit `2`; a core failure or deadline exit `1` with
  `{"version":1,"ok":false,"error":"<cause>"}`.
- Each of the four roles also takes a key `copilot/<id>`. For a set with a
  `copilot/` key, the helper lists the models one time and accepts the key
  only when `--models` would show it. The key starts the harness `pi` with the
  model `github-copilot/<id>`. A key that is not in the list refuses the whole
  set before anything starts, with exit `2` and the key in the message. A failed
  listing refuses the set with exit `1` and the cause.
- A machine gets the Copilot models after `/login` for GitHub Copilot in Pi
  with the kit profile.
- `herdr-role-set --coordinator <space> <tab> [--dry-run]` makes a tab the
  coordinator tab of its space. The menu item "Set coordinator" of a tab runs
  it. `<space>` is the value of the label `herdr.space`, `<tab>` the value of
  the label `herdr.tab`. Both IDs follow the rule of the space ID. The skill
  stores no tab: the coordinator tab is the tab of the terminal with the
  coordinator role.
  - The candidates are the live terminals of the tab that run an agent. A
    terminal with a task role is never a candidate and never changes: a
    `skill.role` label, a `-<role>-<n>` name or a valid record of `worker`,
    `reviewer`, `researcher` or `scout`. A plain shell is no candidate, also
    when a saved record names the agent of an earlier session.
  - One candidate becomes the coordinator pane. Of two or more, the newest
    (the greatest `created_ms`) becomes the coordinator pane; in a stack it is
    the bottom pane. With no candidate, nothing changes.
  - The chosen terminal gets the label `skill.role=coordinator` and the
    coordinator record of `init.py`. Then each other terminal of the space with
    a coordinator label or record and no task role loses them: `hc label <t>
    skill.role=` and the removal of its record, as `handoff.py` does. The
    coordinator role and record of a terminal of another space never change.
  - Then the task panes of each cleared terminal move to the chosen terminal:
    `hc label <t> skill.coordinator=<chosen>` (`LAYOUT.md`, "Coordinator
    link"). The move covers the task panes of all local spaces. When a later
    clear fails, the move runs for the terminals that were cleared before it,
    before the failure line: a second run does not clear them again.
  - Each `hc` call of the move gets the time left of one limit: 10 s, and no
    later than 25 s after the start of the run (the tab menu waits 30 s for
    the JSON line). The limit bounds the timeouts of the `hc` calls, not the
    start of each process. With no time left the move reads nothing. A failed
    or skipped move prints one warning line on stderr; a closed stderr loses
    the line and stops nothing. The move changes neither the exit code nor the
    JSON line.
  - A second run changes nothing and prints `"changed":false`. A handoff from
    the chosen pane works as usual: the new coordinator goes below it and gets
    the label and the record, and the old pane ends.
  - Output is one JSON line:

    ```json
    {"version":1,"ok":true,"space":"<space>","tab":"<tab>","coordinator":"<address>","cleared":["<address>"],"changed":true,"dry_run":false}
    ```

    `coordinator` is `null` when the tab has no candidate. An unknown space or
    tab gives `"coordinator":null`, `"changed":false` and exit `0`.
    `--dry-run` makes no `hc label` call, writes no file, and prints the line
    of a real run with `"dry_run":true`.
  - Bad input (a missing ID, an invalid ID, or another argument) prints
    `{"version":1,"ok":false,"error":"<cause>"}` and exits `2`. A failed
    `hc label` or record write stops the run with exit `1` and the line with
    `"ok":false`, `"flagged"` (the chosen terminal has the label), the
    `cleared` terminals so far and `"error"`. The run time limit and an
    internal error after the start of the changes, or an output error of the
    success line, give the same line, with `coordinator`, `flagged`, `cleared`
    and `changed`. `changed` is `true` when a label really changed (set or
    cleared) or a record write ended, also when a later step failed.

### Coordinator handoff

In the full edition, `handoff.py` starts an `agy` successor through `spawn.py --role coordinator`. Only the coordinator setting of its space applies (section 3b).

A handoff transfers coordinator ownership only and closes the old pane after a confirmed handoff; use a worker pane for delegated edits and a reviewer pane for review. To hand your work to the next coordinator session, use the command `/handoff_coordinator`, or do these steps in this order:

1. Run `python3 $S/handoff.py --check-caller` before all other preparation. It uses the same caller check as the transfer. On success it prints `role=coordinator` and the default harness. It starts or writes nothing. On exit 0 (`role=coordinator`), continue. On exit 2 with `role=none` (no coordinator record yet), continue; step 3 runs `init.py`. On exit 10 (a task role), stop at once: write no file and close no pane. On any other exit, stop and report its line.
2. Write the handoff file (state of the work, open items, files, decisions) at a path agreed with the user.
3. Run `python3 $S/init.py` only when your pane has no coordinator record (`role=none`).
4. Run the transfer one time:

```bash
python3 $S/handoff.py --file <handoff.md> [--harness claude|pi|agy] [--account 1|2|3] [--model m] [--thinking t] [--timeout 900] [--roles <value>] [--job-wait 10] [--job-limit 86400] [--allow-jobs <pid,...> --owner-word "<words>"]
```

In Pi, run it in `bash`, in the foreground. Give the bash tool no `timeout` argument, and do not abort the call: an abort or a tool timeout kills `handoff.py` before its cleanup. The `--timeout` of the script is a different setting. In Claude Code, run it with `run_in_background: true`, because the wait can pass the 10-minute limit of a foreground call. In `agy`, run it as one plain background command with `BypassSandbox` set to true and no shell variable, as `tenant-kit.md` says.

Never run `spawn.py --role coordinator`, `ask.py` or a second `handoff.py` by hand for a handoff. `handoff.py` starts the new pane and sends both prompts itself.

The new pane starts with a pending attempt ID. Acknowledge the first prompt and wait for the work prompt.
While the handoff is pending, `spawn.py` and `handoff.py` (including `--check-caller`) refuse with exit 2.
`init.py` and `close.py` refuse with exit 1. Inspect the attempt with the read-only recovery command below.

`--account 1`, `2` or `3` starts the new coordinator with the program `claude1`, `claude2` or `claude3`, as `spawn.py --account` does. The user says `claude1`, `claude2` or `claude3` in place of `claude`, before the model: give `--harness claude --account 1`, `2` or `3`. `--model` also takes a name of the model table (section "Model table"): then the row gives the harness, and `--account` selects an account of the row. With another harness and no table name, `handoff.py` exits 2 and starts nothing.

`--roles` takes the value of the `roles=` argument of the handoff command unchanged: `<role>:<harness>:<model>[:<thinking>]`, joined by commas. The roles are researcher, scout, worker and reviewer, and the reviewer slots `reviewer2` to `reviewer4` (section "Reviewer slots"); the new coordinator gets the same slots in force. The harness is `pi`, `claude` or `agy`, or `claude1`, `claude2` or `claude3` for an account of `claude`, which the section "Role models of the owner" writes as `--harness claude --account 1`, `2` or `3`.

A bad `--roles` value exits 2 and starts nothing. This includes a backtick, a fourth field that is no thinking level, and a role that does not read back from its section with the same launch. For a model ID with a colon, give its name of the model table. A model table that is not valid also exits 2 and starts nothing, also with no `--roles` and no `--model`.

A handoff with no `--roles` carries no role models to the new coordinator. Use a new handoff file for each handoff. The readers take a section and its lines only at column 0 and outside a code fence, where `handoff.py` writes them. So a role line in the fenced copy of a screen that `handoff.py` writes, in a code block or in an indented example is no choice. Without a handoff, the dry-run field `role_models_text` of `herdr-role-set` gives the same task-role choices as one copyable `[Herdr app Role models]` line for a live coordinator.

`handoff.py` removes only the copies of its sections that it wrote earlier. Such a copy is the heading and the lines that `handoff.py` writes under it, in their order, each line whole. Text after a copy, before the next heading, stays in place. A section of your own under the same heading stays whole, with its subheadings, also when its first line starts like a line of `handoff.py`. Sometimes the new coordinator would read other role models or another free review state from such a section. Then `handoff.py` exits 2 before it changes the file, and starts nothing. The message names the heading: rename it or move its text.

A file of an earlier `handoff.py` can leave a code fence of the notes open to its end. In such a file, the readers read only the generated tail. The tail starts at the last heading "Open panes at the handoff" after which each fence closes. The sections "Role models of the owner" and "Free review" count only directly before that heading, with the whole lines of that writer. A closed example in the notes never counts. Neither does a section with other text, for example a state line with more text after `State: on.`. An example with exactly the lines of that writer, directly before that heading, counts: its text is the same as generated text. Without such a heading, the open fence hides each section.

On herdr-core, `handoff.py` first checks your pane for jobs. On Linux it waits for commands that need the pane to read their output. On macOS it waits for possible jobs, including commands that write to files. It skips `/usr/bin/caffeinate` without a command and stdio tool servers from the user configuration. This includes wrappers and children that share their streams. Two `/usr/sbin/lsof` checks must confirm that Pi or Claude Code holds both other ends of the same two pipes or sockets. Servers listed only in the project configuration still count as jobs. If jobs remain after `--job-wait` seconds (default 10), it exits 9, lists each command and process ID (PID), and starts nothing.

On macOS, collect or stop tasks or name running watcher jobs (`delegate.py`, `watch.py`, Pi) with `--allow-jobs`; the ledger and result files stay.

To wait for a build, give a larger `--job-wait`. After a refusal, ask the owner before letting any listed job end with the pane. For those jobs only, retry with `--allow-jobs <pid,...> --owner-word "<words>"`. A PID missing from the new scan gives exit 2. On Linux, a PID that a ready watchdog keeps also gives exit 2. The handoff can wait for other jobs before it learns this.

Warning: If the macOS scan fails, the handoff stops with exit 9. Closing the pane can end jobs that the scan missed.

Only if the owner accepts that risk after the refusal, retry with `--allow-jobs unknown --owner-word "<words>"`. If the scan now succeeds, that option gives exit 2. Check the jobs before trying again.

Before the run, check that your pane runs no long command: a long command belongs in a worker pane (coordinator role, rule 2). Put each open question for the owner into the handoff file, in a section for the new coordinator, and open no question dialog in your last message before the run: the new coordinator gets the questions, not the owner.

Stop directing workers when the command starts. Do not run another handoff while it works.

| Step | What `handoff.py` does |
| --- | --- |
| Checks | Inside Herdr, your pane is a coordinator, the file exists and is not empty. A failed check starts nothing. |
| Panes | It appends the section "Open panes at the handoff" to the file: each open task pane of the workspace. With `--roles` it also writes the section "Role models of the owner": the `spawn.py` inputs of each role, which the new coordinator uses for each pane of these roles. First it removes each earlier copy of these sections that `handoff.py` wrote. A code fence that the file leaves open gets its closing line before these sections. |
| Start | The script saves an attempt ID and prints the launch phase. It streams the launch messages. It runs `spawn.py --role coordinator` with your inputs (and `--account` when given), else `models.json`. The harness defaults to the harness of the row for a name of the model table in `--model`, else to yours. The new pane appears below yours with the next number. |
| Confirm | The script prints the verified candidate ID, name and acceptance timeout. Then `ask.py` checks the exact start input and the final `HANDOFF-ACCEPTED` reply in the same transcript. It saves the path and a check of the transcript through that reply. |
| Commit | The script appends acceptance to `handoffs.jsonl` and syncs the file and its folder. It publishes a commit marker for this attempt and this row. Only a matching marker transfers ownership. |
| Success | The script sends the work prompt once with `ask.py --timeout 45`. The next user input in that transcript must match the complete work prompt. Another turn makes delivery uncertain. A timeout (124), a reply or `BLOCKED:` alone proves nothing. The work need not finish. |
| Before the commit | Failure closes only the verified new pane. If ownership or closure is uncertain, stop and inspect both panes. No work prompt goes out. When no new pane stays, the handoff file gets its text of before the call back. |
| After the commit | Only the new pane owns the work. Only a receipt for the work prompt permits closure. Without a receipt the old pane stays retired, even after an `unknown` or `failed` entry. Run the read-only recovery command before any input or manual close. |

The handoff uses a fresh Pi `--session-id`, the live Claude Code session or the agy conversation of the receiving process.
It checks the same receiver, file and unchanged acceptance before and after sending work.
A missing or ambiguous transcript cannot prove delivery. The script reports the path it checked or why it found none.

#### Recovery after interruption or uncertain delivery

The launch deadline includes one name retry on herdr-core and the shell checks on Herdr 1.
For agy it includes the first role turn.

| Backend | Pi | Claude Code | agy |
| --- | --- | --- | --- |
| herdr-core | 461 seconds | 401 seconds | 861 seconds |
| Herdr 1 | 1976 seconds | 1886 seconds | 2336 seconds |

After `spawn.py` exits, `handoff.py` reads its output for up to 5 more seconds, so the launch can end 5 seconds past the listed deadline.

The acceptance timeout starts separately. After an interruption, a launch timeout or exit 11, inspect the attempt without starting another handoff:

```bash
python3 -B $S/handoff.py --reconcile --file <handoff.md>
python3 -B $S/handoff.py --reconcile --attempt <id>
```

Use either command. The first shows all attempts for that file. The second uses the ID in the launch message or journal.
Run it in the same Herdr environment. It sends no input, changes no records or labels, starts no core and closes no pane.
Exit 0 means it printed a report, not that the handoff succeeded. Exit 2 means the arguments or attempt records are unavailable or invalid.

Each JSON line gives the last saved phase, both pane states, acceptance, commitment, outcome, transcript proof and a safe next step.
`acceptance` reports the journal row. Check `commitment` separately:

- `committed`: only the successor owns the work. A commit does not prove delivery.
- `not committed`: check candidate closure and restoration of the old pane before continuing.
- `unknown`: inspect both panes, the attempt and the journal. Send nothing and close neither pane.

A crash after the journal sync but before marker publication can leave the candidate pending and the old pane retired.
When no handoff is running, `--reconcile` can still show phase `excluded`, commitment `not committed` and no outcome.
In this case, inspect both panes and the journal. Do not send input or close a pane.
Check commitment and rollback before assigning work.

A change can precede its phase update. An unavailable backend gives an unknown state, not proof of absence.
On herdr-core the lookup uses the existing socket without a caller. On Herdr 1 it reads the pane and agent records.
Without `HC_SOCKET` or `HC_TERMINAL_SOCKET`, recovery uses the saved socket path. A different path gives an unknown state.
A manual close requires a fresh identity check. Check the old pane for jobs and unanswered questions first.

After commitment, the driver removes the core label `skill.handoff` and then the record field `handoff_attempt` before sending work.
A cleanup warning does not cancel the transfer. A tagged successor still needs the attempt, marker and journal.
If a script cannot verify the handoff, stop. Restore the original files at their original paths from the archive or backup.
Run `--reconcile` again. If the pane record lost its tag, restore its original tagged copy for that same live pane.
Without a verified commit and matching pane identity, ask the owner to review both panes. Never remove a tag to bypass the check.

The private folder `handoff-attempts` beside the journal keeps each attempt, including completed ones.
For new attempts, the `recorded` row alone grants no authority.
The script syncs a temporary marker, renames it to `<id>.commit`, then syncs its folder.
The marker identifies both panes and contains the SHA-256 digest of the exact acceptance row.
If the final sync fails, the visible matching marker still commits. The script sends no work and requests no close.
A power loss before that sync can lose the marker. Check recovery again after a restart.
Older attempts without `requires_commit` still use the `recorded` row.
The outcome for that attempt is `delivered` (proof), `unknown` (uncertain send) or `failed` (local failure or rollback).
An interruption or write error can leave no outcome. A `done` phase records the outcome, not closure.
A late transcript write can prove an earlier uncertain delivery. Recovery checks the same acceptance and exact work input without changing the journal.
Never repeat an uncertain send.

#### Backend details

The script rechecks both panes under the journal lock before the acceptance write and immediately before marker publication.
It also rechecks the caller before retirement and closure. A confirmed missing or finished caller counts as closed.
It checks the pane, live application, process ID, creation time, role and local record where available.
A change before commitment stops the transfer. A later change prevents automatic closure.

The same scripts that refuse pending candidates also refuse retired core callers, with the same exit codes.
Herdr 1 has no retirement label to block the old caller after the script removes its record.

On herdr-core (a pane of the Herdr app) the steps and the exits are the same, with these points:

- Checks: your local app terminal needs a valid coordinator record for its space and the explicit label `skill.role=coordinator`. Run `init.py` for a new first-tab coordinator. A missing label blocks handoff even if a local coordinator record exists.
- Panes: the section lists the live local terminals of your space that are not you and no coordinator, and that host an agent or have a valid record. When the list of the core fails, exit 2 and nothing starts.
- Start: the new coordinator goes into your tab. The first coordinator of a space has no name, so it counts as number 1: the new one is `<project>-coordinator-2`, then `-3`.
- Start: the new coordinator gets the label `herdr.split=down`, so its pane appears below yours.
- Start: the new coordinator starts in the start folder of your terminal. In a terminal that the user opened by hand, it starts in the working folder of your agent process (on macOS: the start folder of the terminal).
- Exclusion: before recording acceptance, the script checks your terminal identity, sets and verifies `skill.role=retired-coordinator`, then removes your local coordinator record. A retirement failure sends no work. If the commit fails before publication, the script attempts to close the verified candidate. It restores the old role only after confirming candidate closure and old identity. If either check fails, inspect both panes and the journal before taking action.
- Open waits: the acceptance entry in `handoffs.jsonl` lists each open ledger wait in `open_waits`. Each entry gives the task key, pane, creation time, result path, attempt and deadline. The work prompt gives the successor one background command per wait. Follow `SKILL.md`, B1. A wait does not change the job checks.
- Task panes: directly after the commit, the task panes of your terminal move to the new coordinator: `hc label <t> skill.coordinator=<new>` (`LAYOUT.md`, "Coordinator link"). Before the acceptance and in a rollback no link changes. A failed move prints one warning and changes neither the exit code, the journal nor the next step.
- Questions: the successor owns any unanswered question. A blocked screen needs a successful, nonempty capture in the handoff file. If status, capture, or writing fails, the script keeps the original pane and directs the successor there. It does not send the question to the owner.
- Long commands (Linux): the scan checks visible detached jobs under the verified terminal agent. An unreadable scan refuses before spawn. A stdio tool server must be a direct child of Pi and lead its own session. Normally Pi holds the other ends of two distinct sockets on stdin and stdout. Some servers move these sockets to private descriptors that close on exec. For this case, stdin must point to `/dev/null`, and stdout and stderr must share a third socket. Pi must hold all three peers. On native little-endian Linux x86-64 and arm64, the scan also checks for one thread reading the first private socket. Missing or unstable proof leaves the process on the job list. The scan checks the transport, not the messages. Processes in the server session count as part of it. Descendants in separate sessions remain jobs. An interactive shell parent or a job with unverified output needs the bounded wait before spawn. Only existing regular-file or `/dev/null` outputs with `/dev/null` input qualify for retention. The script does not capture output. The scan excludes skill commands and in-session pipe-input helper trees. It does not cover later starts, same-session jobs, or jobs outside the visible ancestry.
- Jobs (macOS): `/bin/ps` lists the processes under the terminal root, including jobs under an interactive shell. The scan excludes the handoff, its ancestors, its own scan and processes that have ended. It cannot see later starts or processes outside that tree. It keeps no jobs after the handoff.
- Other platforms: the core handoff refuses an unsupported job scan. Herdr 1 uses its own pane protocol without this job check.
- File-output jobs (Linux): a child checks the sender and terminal before confirming readiness. If preparation fails, jobs wait before spawn. A dead watcher with remaining jobs before commitment triggers candidate rollback. After commitment, the script stops only a verified terminal-root agent for retention. Failed protection keeps the job details and withholds automatic closure. The child waits for the handoff timeout plus bounded overhead, at most one day. No delivery result means no closure. With a result, it checks retirement before acknowledging. It requests closure at job end or after `--job-limit` seconds. An acknowledgment does not prove eventual closure.
- Ordinary closure lets the running agent use its exit hooks. A failed kill permits another attempt only after a fresh identity check. On Linux, a verified retry helper with no jobs waits up to 60 seconds for the sender to exit. If it cannot verify exit, it does not kill. Live harness cleanup may end the helper.
- To show a pane to the user, use `hc read <address>` in place of `herdr agent read`.

The command closes your own pane after a confirmed handoff; do not close it yourself. No later turn follows, so before you run it, close each task pane that is done and whose result you have (`python3 $S/close.py <name>`), except a pane that the user said to keep ("leave open", "HITL" or "I'll review"). When the state check of `dummies` shows `log: on`, add the page entry of your session before the run, as `dummies/LOG.md` says. Leave open ledger waits for the successor. To stop a wait permanently, run `python3 $S/watch.py --stop <key>` instead of killing the background process. On Herdr 1, list open waits for the successor to resume with `ask.py <pane-id> --wait-only`. Your last message before the close is a short report in the active report format, with its Next block.

| Exit of `handoff.py` | Meaning | What to do |
| --- | --- | --- |
| 0 | Delivery succeeded. The old pane is gone, or the close request or watcher acknowledgment succeeded. | The successor continues. Eventual closure is not guaranteed. |
| 2 | A check failed. Nothing started. | Read the cause. If a handoff or a previous candidate still exists, inspect it instead of starting another. |
| 3 | Launch timed out, failed or gave no verified pane. | Run `--reconcile` before taking action. |
| 4 | Startup question | Show the captured question. The script attempts to close the unaccepted pane. |
| 5 | No acceptance. `ask.py` reports a missing transcript, no turn, no marker, a turn still working or ambiguous evidence. | Check the rollback result. Never send either prompt by hand. |
| 6 | The attempt record, exclusion or the acceptance record failed. No work prompt went out. | Inspect candidate rollback and old-role restoration before continuing. |
| 7 | A local step failed after publication, or the script could not verify the marker. | The old pane stays open. Check `commitment` with `--reconcile`. Never repeat an uncertain send. |
| 8 | Work reached the sole successor. The script kept the old pane for recovery, or closure is unconfirmed. | Inspect the successor, journal, jobs, and original questions before manual closure. Do not retry. |
| 9 | The job scan is unknown or unsupported, or long commands still run. Nothing started. | Check platform support and job visibility. Wait for known jobs or stop them on purpose. |
| 10 | `--check-caller`: the calling pane has a task role (`worker`, `reviewer`, `researcher` or `scout`). Nothing started. | Stop at once. Reply in one line that this pane is a `<role>` pane and that you ran no handoff step. |
| 11 | The script cannot confirm delivery. Only the successor owns the work. The old pane stays open. | Run `--reconcile` to check for late proof. Never repeat the work prompt. |

The exits of `spawn.py`:

| Exit | Meaning | What to do |
| --- | --- | --- |
| 0 | The agent is ready | Send the task. |
| 2 | An input is not valid, for example no model from the request or `models.json` (for `pi` and `claude`), or `agy` is not in `PATH`. Nothing was started | Read the message. Correct the input: for a missing model, ask the user for one. |
| 5 | The inputs, or a native model, provider, thinking or effort argument after `--` (for Claude also `--settings`), differ from the role models of the owner in force for the calling coordinator (section 3a, "Role set launch"). The one error line names the exact inputs in force and their source. Nothing was started | Start the pane with those exact inputs, or leave `--model` and `--thinking` out. Only when the owner chose other inputs for this task or this role, run it again with `--owner-word "<the words of the owner>"`. |
| 4 | The agent stopped at a startup question, for example folder trust. The standard error ends with the screen of the new pane, at most 1500 characters, under a line that names the read command | Show the question to the user. Wait for the decision. When the screen text is missing, read it with `herdr agent read <pane-id> --source visible`, in the Herdr app `hc read <address>`. |
| 1 | The start failed. An unconfirmed `agy` role turn can leave a pane ID in the result | Read the error. |

`herdr_spawn` gives the same exit codes. On exit 1, 2, 4 or 5 it returns an error
result with the exit code, its meaning, and the last lines of the standard error
and the output of `spawn.py`. It starts no watch then. On exit 4 the error
result also names the pane ID and the name, and says that the question is the
screen text at the end of the standard error. It names `last-reply.py` for an
empty text. It has no `close:` command, because the pane waits for the decision
of the user.

`spawn.py` sets the role prompt and the result format. Do not add them to the
task file.

Use `--strict` only when the user asks for hard limits. Read roles lose the edit tools.
Pi keeps the MCP servers of the profile and trusted project. Claude Code web roles get only the `mcp` entries of the catalog.
Without an entry, a strict Claude researcher has no web tool. The role also excludes `WebSearch` and `WebFetch`.

## 3b. The agy harness

`agy` is the Antigravity CLI of Google. herdr-core reports an `agy` pane with
the agent name `antigravity`; the scripts call it `agy`. Herdr 1 starts it
with `herdr agent start --kind agy`.

### Start

```bash
python3 $S/spawn.py --harness agy --role worker --cwd "$PWD"                                   # the default model of agy
python3 $S/spawn.py --harness agy --role worker --model gemini-4-neon-xhigh --cwd "$PWD"       # a slug of `agy models`
python3 $S/spawn.py --harness agy --role worker --thinking high --cwd "$PWD"                   # agy --effort high
```

- `spawn.py` starts `agy` in `--cwd` through the same shell start as the
  other harnesses. The tab, the name, the labels and the record follow
  `LAYOUT.md`. The output line has `"harness": "agy"` and the field
  `effort`, the value of `--effort` or `null`.
- An `agy` pane that `spawn.py` (or `herdr_spawn`) starts gets its role
  prompt (and, for a task session, its result format), as the other harnesses
  do. A role-set launch (`herdr-role-set`) tries to deliver the same first
  message without a wait for the turn, and its launch line reports the
  outcome in `first_message` ("Role set launch"). `agy` has no
  system-prompt flag, so `spawn.py` writes the role prompt to the same kind
  of file as for `claude` and `pi`. When the pane is ready, `spawn.py` sends
  one role-specific first message through `ask.py` that names the role prompt
  file and states whether the session is a primary coordinator session, an
  interactive primary session or a scoped task session; the agent replies
  with only its role name and waits for the next message. The pane counts as
  ready after that turn ends. The output line then has the fields `role_prompt`
  (the file) and `first_reply`; `--dry-run` shows the message in
  `first_message` and writes no file. A question in that turn gives exit 4;
  another failure of the turn gives exit 1, and the pane stays open. Before
  that wait, `spawn.py` prints one flushed stderr line
  `spawn.py started pane: {"pane_id": ..., "name": ...}` (prefix
  `spawn.started_line_prefix` of `contract.json`); the last stdout line stays
  the one JSON result. `herdr_spawn` reads that stderr line when it stops
  `spawn.py` at its limit (600 seconds for `agy`) or on a cancel, and names
  the pane and its close command.
- By default, `spawn.py` gives no `--dangerously-skip-permissions`, no `--settings` and no `--mode`.
  In the full edition, `agy_skip.py on --owner-word` covers task roles without `--interactive`.
  The separate `on --coordinators --owner-word` covers coordinator starts, including handoffs.
  When the setting for the role is on in the new pane's space, `spawn.py` adds
  `--dangerously-skip-permissions` and `--settings '{"trustedWorkspaces":["<real cwd>"]}'` for this session only.
  It sets `"agy_skip": true` in the launch JSON (`SKILL.md`, "Skip permissions on agy panes"). When the
  caller already gives `--dangerously-skip-permissions`, `spawn.py` adds no
  duplicate. When the caller gives `--settings`, `spawn.py` merges
  `trustedWorkspaces` into an inline JSON object and exits 2 without starting a
  pane for a file path, invalid JSON or a conflicting setting.
  Warning: with `--dangerously-skip-permissions`, `agy` runs each command
  except its built-in denylist, and reads and writes outside the work folder go
  through without a question. The owner sees no folder trust question for these panes.
  A coordinator holds the owner's approvals. With the coordinator setting on, only
  its role prompt requires a stop before a push, a deploy or a deletion.
  A running coordinator gets the arguments only at its next start.
  Native arguments after
  `--` go to `agy`, for example `-- --mode plan`. `spawn.py` refuses `-p`,
  `--print`, `--prompt`, `-i`, `--prompt-interactive` and `acp`, also after
  `--`: exit 2. It refuses these modes in each spelling (for example
  `-print`, `--print=x` or `-prompt=x`) and in each position, and it does
  not check other native arguments.
- `--strict` gives exit 2, because the skill sets no tool limit for `agy`.
  `--unattended` stays a `claude` option.
- `spawn.py` waits for the ready status of the pane as for the other
  harnesses. A startup question (folder trust, a login) gives exit 4: show
  it to the user and answer nothing.
- An `agy` worker that edits a worktree outside `--cwd` needs
  `-- --add-dir <worktree>`; else each edit stops on an "outside
  workspace" question.

### Model and effort

| Input | Rule |
| --- | --- |
| No model | `agy` starts with its own default model. This is no error, unlike `pi` and `claude`. |
| `--model <slug>` | The slug must be in the first column of `agy models`, a line `slug<TAB>name`. An unknown slug gives exit 2 and the list. When `agy models` fails (for example before the sign-in), exit 2. |
| `--thinking` | `low`, `medium`, `high`, `xhigh` or `max` (the values of `agy --effort`) becomes `--effort <level>`. `off` or `minimal` gives exit 2. |
| A slug with an effort part, for example `-xhigh` | The slug carries the effort, so `spawn.py` adds no `--effort`. A thinking level that names another effort gives exit 2: give the slug with the effort that you want, or leave the thinking level out. |
| `agy` not in `PATH` | Exit 2 with a message that names `agy`. |

`models.json` takes an `agy` entry in a role, as `models.example.json` shows.

### The reply

On both backends, `ask.py` searches for the sent prompt in
`~/.gemini/antigravity-cli/brain/<conversation id>/.system_generated/logs/transcript.jsonl`.
A single matching `USER_INPUT` identifies the turn. A working status alone cannot identify the reply.
After an uncertain core send, the script observes the same prompt without typing it again.
It checks for a late input for up to 60 seconds when the pane is not working.
After a match, it waits for the final response within the original timeout.
The role and handoff messages include a unique request ID.

The reply is the `content` of the last `PLANNER_RESPONSE` after that entry
and before the next `USER_INPUT`, when that step is done and calls no tool. A reply that the file cuts (its
`truncated_fields` names `content`) ends with a line that says so. When the
task names a result file, read that file before you close the pane or accept
the result. Read the rest on the screen only when the task asked for no file.
The line `note: the reply below is from the agy transcript on disk: <path>` comes before the
reply. Without exactly one file, or when the file has a shape that the
reader does not know, `ask.py` prints `NO TRANSCRIPT PATH` and the screen
tail. `ask.py --wait-only` and `last-reply.py` keep no file for an
`agy` pane: they show the screen tail.

A task session of `agy` ends its reply with the result block, as the other
harnesses do, and `ask.py` prints the "no result block" note when it is
missing. Send the task in the same form as to a `claude` or `pi` pane
(section 4). `close.py` ends an `agy` pane that `spawn.py` recorded, as for
the other harnesses. `handoff.py` starts an `agy` coordinator with
`--harness agy`, or by default from an `agy` coordinator. `--account` with
`agy` gives exit 2.
herdr-core puts the sender line `<hc from=...>` around each prompt, so the
transcript shows that an agent sent it.

### Permission cards

A tool call that agy does not clear by itself stops the pane on a card: the status is `blocked` with the kind
`permission`, and the screen ends with a header (`MCP`, `Command`), the request, a question (`Allow calling this
tool?`, `Run this command?`), numbered answers and the hint line `↑/↓ Navigate · tab Amend`. Answer 1 allows this call,
answer 2 allows it for the conversation, answer 3 writes a permanent rule to `~/.gemini/antigravity-cli/settings.json`.
The key `1` answers the card at once. In its default Auto mode, agy runs file reads and writes and the commands that
its safety check clears with no card. The folder-trust question at the start also has the kind `permission`, but it
is no card. In a space with auto-approval on, the watcher answers each card with answer 1 (`SKILL.md`, "Auto-approval
of agy permission cards").

### The limits of the Antigravity terms

- Start only the official `agy` program, with its own sign-in.
- The skill never reads, copies or reuses the Antigravity login. Under `~/.gemini/`, scripts open only transcripts.
  For a handoff input that agy cuts, `ask.py` checks the same row in `transcript_full.jsonl` beside `transcript.jsonl`.
  When either `agy_skip.py` setting applies, `spawn.py` and `herdr-role-set` pass only a session-only `--settings` argument on the
  command line and still never read or change the saved `agy` settings file.
- No script of the skill puts `agy -p` (`--print`) or `agy acp` behind a
  model endpoint or uses them at all.
- The provider does not confirm in words that another agent may type
  prompts into `agy`. Decide with that fact before you use this harness.

### Not proven

- On herdr-core, the ready status and the first message have a live proof:
  a pane started from a trusted folder read the role prompt file and
  answered with its role. A pane in an untrusted folder stops at the
  folder-trust question with exit 4. Exit 4 at a sign-in question is not
  tested live.
- The transcript schema is not documented. The fields above come from real
  files of `agy` 1.5.15. A sent prompt in a `USER_INPUT` entry was seen
  wrapped as `<USER_REQUEST>`, then `<hc from=...>`.
- `--model` together with `--effort` is not tested with `agy`.
- Trust covers only the exact folder: start `agy` from a trusted folder and
  give the work folder with `-- --add-dir <folder>`.
- On Herdr 1, the CLI supports `--kind agy`. The transcript check has no live handoff proof on this backend.
- The cards of an MCP tool call and of a command, and their answer with the key `1`, have a live proof on herdr-core
  (`agy` 1.5.26, Linux). A file card did not appear in Auto mode, so the watcher answers no file card. On Herdr 1, the
  auto-approval is not tested live.
- On herdr-core, a handoff from a `claude` coordinator to an `agy` coordinator and back has a live proof
  (`agy` 1.5.18, Linux): each new coordinator accepted, and each old pane closed. A handoff with `agy` on Herdr 1
  and a handoff between `pi` and `agy` are not proven.
- On herdr-core (`agy` 1.6.0, Linux), `--dangerously-skip-permissions` together with session-only
  `--settings '{"trustedWorkspaces":["<dir>"]}'` skipped the folder-trust question and permission cards without
  changing the saved `agy` settings file. The `agy_skip.py` switch on Herdr 1 is not tested live.

## 4. Give the task and collect the result

Write the task to a file under `/tmp/`. State the objective, the files or
sources in scope, the checks, and the stop condition.

Write methods as a preference with a fallback, not as a ban:

| Do not write | Write |
| --- | --- |
| "Use only X. No replacement." | "Prefer X. If X fails, use Y and say so in the result." |
| "Stop if X is not available." | "If X is not available, try Y. Report a blocker only when no method works." |
| "Read-only." for an agent that must save a report | "Do not change files of the project. Save the report to `<path>`." |

Forbid a method only when the user forbade it. Then say that the user did.
When an agent reports a blocker, read its error, correct the task or the
method, and send it again before you ask the user.

### In Pi: `herdr_spawn`

| Parameter | Value |
| --- | --- |
| `harness`, `role`, `model`, `thinking` | As for `spawn.py`. `model` and `thinking` are optional. `herdr_spawn` refuses the role `coordinator`: a coordinator is a primary session. |
| `account` | Optional. `1` or `2`, claude only: `--account` of `spawn.py`. |
| `cwd` | The absolute working directory of the new agent |
| `prompt` or `prompt_file` | The task. Give exactly one. |
| `timeout_seconds` | Seconds that `ask.py` waits for the reply. Default 1500. |
| `label` | Optional. A short label for the notification. |
| `unattended`, `strict` | The options `--unattended` and `--strict` of `spawn.py`. Default false. |
| `owner_word` | Optional. `--owner-word` of `spawn.py`: a later word of the owner for this task or this role. |
| `extra_args` | Optional. Native arguments of the harness. `spawn.py` gets them after `--`. |

The call returns when `spawn.py` has started the pane (about 10 to 60 seconds,
at most 180). It names the pane ID, the name, the model and a task ID; its
details have the field `role_models` of `spawn.py` when `spawn.py` reports it,
and `agy_skip: true` (with a line `agy_skip: on` in the reply) when the
full-edition `agy_skip.py` switch applied to the launch.
Then the watch runs in the background.
Tell the user the name, harness, role, model and thinking level. Then continue
with other work or end the turn. Do not wait, sleep or poll.

When the pane finishes, a `<herdr-task-notification>` message starts a turn:

- The `pane:` line names the pane ID and the name: `pane: <pane_id> (<name>)`.
- The `status:` line gives the meaning of the exit code of `ask.py`, as in the table of `SKILL.md`, section A2.
- The `close:` line is the command that closes the pane by its ID (section 5). After a timeout or a blocked status, the notification has no `close:` line: the pane still works.

### Without the tool: `ask.py`

Use the blocking `ask.py` only in Claude Code (there, call the `Bash` tool with
`run_in_background: true`), in a session without the tools, or when the user
says to wait for the reply or not to use the watch.

```bash
python3 $S/ask.py <name> --file /tmp/<task>.md --timeout 600
```

From a task session, use only the `FINAL_COMPRESSED_CONTEXT` block. Do not give the
raw transcript to the user.

Fan-out in Pi: call `herdr_spawn` one time for each task, all in one turn. Then
continue. The notifications arrive one by one, each with its pane ID.

Fan-out in Claude Code. Start all agents first. Then make one `Bash` call with
`run_in_background: true` for each line below, all in one turn:

```bash
python3 $S/ask.py proj-scout-1    --file /tmp/scout.md    --timeout 600
python3 $S/ask.py proj-reviewer-1 --file /tmp/reviewer.md --timeout 600
```

Each call reports when it ends. Continue with other work in the meantime.

Fan-out in a session without the tools and without a background shell. Run
the prompts in parallel in one blocking shell call, with a shell timeout above
`--timeout`:

```bash
python3 $S/ask.py proj-scout-1    --file /tmp/scout.md    --timeout 600 > /tmp/scout.out 2>&1 &
python3 $S/ask.py proj-reviewer-1 --file /tmp/reviewer.md --timeout 600 > /tmp/reviewer.out 2>&1 &
wait; tail -n +1 /tmp/scout.out /tmp/reviewer.out
```

## 5. Verify and close

- An idle agent is not proof of a result. Check that the files or the facts that you asked for exist.
- Close task panes after you have the result: `python3 $S/close.py <name> [<name> ...]`. On herdr-core, give the address or the name of a terminal.
- After a notification of `herdr_spawn`, run the command of its `close:` line. It closes the pane by its ID, not by its name. A name can come back for a later pane.
- Do not close a pane after the status `timeout, the pane still works` or `blocked on a question, read the screen`. The pane still works on the task or waits for the user.
- `close.py` refuses coordinator panes, interactive sessions, and panes that `spawn.py` did not start. That is correct.
- Leave the pane open when the user says "leave open", "HITL" or "I'll review". Report the pane ID and the name.

## Permission questions in claude agents

`spawn.py` starts each claude session in the `auto` permission mode. In that
mode the agent decides on most commands itself. A model without that mode (for
example Haiku 4.5) asks before each shell command. When an agent asks, it shows the
status `blocked`, and `ask.py` exits with 4. Show the question to the user and
wait.

Only when the user asks for an unattended worker, add `--unattended` (with
`herdr_spawn`: `unattended` true). It allows edits in advance. In the auto mode
the classifier still decides each shell command. It does not permit deploys,
restarts, deletion of live data, force-push, or output of secrets. State these
limits in the task file.
