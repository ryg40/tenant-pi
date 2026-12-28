# The agy harness of the herdr skill

`SPAWN.md`, section 3b, points to this file.
Set `S` to the absolute `scripts` directory beside the loaded `SKILL.md`, including a plugin cache copy.

`agy` is the Antigravity CLI of Google. herdr-core reports an `agy` pane with
the agent name `antigravity`; the scripts call it `agy`. Herdr 1 starts it
with `herdr agent start --kind agy`.

## Start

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
  outcome in `first_message` (`SPAWN.md`, "Role set launch"). `agy` has no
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
  its role prompt requires a stop before a deploy, a deletion, or a push that the
  standing permission of the owner does not cover.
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

## Model and effort

| Input | Rule |
| --- | --- |
| No model | `agy` starts with its own default model. This is no error, unlike `pi` and `claude`. |
| `--model <slug>` | The slug must be in the first column of `agy models`, a line `slug<TAB>name`. An unknown slug gives exit 2 and the list. When `agy models` fails (for example before the sign-in), exit 2. |
| `--thinking` | `low`, `medium`, `high`, `xhigh` or `max` (the values of `agy --effort`) becomes `--effort <level>`. `off` or `minimal` gives exit 2. |
| A slug with an effort part, for example `-xhigh` | The slug carries the effort, so `spawn.py` adds no `--effort`. A thinking level that names another effort gives exit 2: give the slug with the effort that you want, or leave the thinking level out. |
| `agy` not in `PATH` | Exit 2 with a message that names `agy`. |

`models.json` takes an `agy` entry in a role, for example `"worker": {"agy": {"model": "<slug of agy models>"}}`.

## The reply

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
(`SPAWN.md`, section 4). `close.py` ends an `agy` pane that `spawn.py` recorded, as for
the other harnesses. `handoff.py` starts an `agy` coordinator with
`--harness agy`, or by default from an `agy` coordinator. `--account` with
`agy` gives exit 2.
herdr-core puts the sender line `<hc from=...>` around each prompt, so the
transcript shows that an agent sent it.

## Permission cards

A tool call that agy does not clear by itself stops the pane on a card: the status is `blocked` with the kind
`permission`, and the screen ends with a header (`MCP`, `Command`), the request, a question (`Allow calling this
tool?`, `Run this command?`), numbered answers and the hint line `↑/↓ Navigate · tab Amend`. Answer 1 allows this call,
answer 2 allows it for the conversation, answer 3 writes a permanent rule to `~/.gemini/antigravity-cli/settings.json`.
The key `1` answers the card at once. In its default Auto mode, agy runs file reads and writes and the commands that
its safety check clears with no card. The folder-trust question at the start also has the kind `permission`, but it
is no card. In a space with auto-approval on, the watcher answers each card with answer 1 (`SKILL.md`, "Auto-approval
of agy permission cards").

## The limits of the Antigravity terms

- Start only the official `agy` program, with its own sign-in.
- The skill never reads, copies or reuses the Antigravity login. Under `~/.gemini/`, scripts open only transcripts.
  For a handoff input that agy cuts, `ask.py` checks the same row in `transcript_full.jsonl` beside `transcript.jsonl`.
  When either `agy_skip.py` setting applies, `spawn.py` and `herdr-role-set` pass only a session-only `--settings` argument on the
  command line and still never read or change the saved `agy` settings file.
- No script of the skill puts `agy -p` (`--print`) or `agy acp` behind a
  model endpoint or uses them at all.
- The provider does not confirm in words that another agent may type
  prompts into `agy`. Decide with that fact before you use this harness.

## Not proven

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
