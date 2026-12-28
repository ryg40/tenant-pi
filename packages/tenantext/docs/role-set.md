# Role set (`herdr-role-set`)

A role set gives each role of a Herdr space one harness, one model and one thinking level. The roles are the coordinator, the researcher (it also covers the scout), the worker and the reviewer. The helper `herdr-role-set` of the `herdr` skill starts the agents of a role set. The kit installer links it at `~/.local/bin/herdr-role-set`. This page is for people. The full rules for agents are in [`SPAWN.md`, section "Role set launch"](../skills/herdr/SPAWN.md#role-set-launch-herdr-role-set).

<!-- edition:full -->
![The sidebar of the Herdr app with three example spaces. The space example-app has the buttons Set and Start and the line "Start: coordinator at 48K, hand off to claude/fable medium". The window Role models below shows four role cards: Coordinator claude/fable medium, Researcher / Scout claude/sonnet high, Worker agy/neon high, Reviewer codex/sol medium.](images/role-set-example-spaces.png)

The picture is from the Herdr app, with example spaces.
<!-- /edition:full -->
The Herdr app is a separate project. The kit gives only the helper that the app runs, so this page describes the helper and not the app.

## The parts of the app

- The row of a space has the buttons Set and Start. The Start button of the Herdr app runs `herdr-role-set` on the computer of the space.
- The window "Role models" shows one card for each role, with the model key and the thinking level.
- In the core edition, the helper takes only the model keys of Pi: `codex/<name>`, `google/<name>`, `copilot/<id>` and `table/pi/<name>`. The window can show more keys; the helper refuses each of them with exit 2 and starts no agent.
- In the picture, the legend of the window names Claude, Codex, agy, Copilot and Any. <!-- edition:full-line -->
- The line under the row tells what Start will do. It has the form of the `preview` field of `herdr-role-set --dry-run`, for example `Start: launch 2 empty terminals; coordinator at 48K, no handoff`.
- The picture shows the older text "hand off to"; the helper now writes "stage handoff to". <!-- edition:full-line -->

## What Start does

Start runs `herdr-role-set --set '<json>'`. The JSON names the space and the model and thinking level of each role. The helper does two things:

1. It starts the agent of each role in the empty terminals of the role tabs. A terminal counts as empty only when it is live, runs a known shell and runs no agent. Terminals that already run an agent, or that are outside a role tab, stay as they are.
2. It stages the handoff command in the chat input of the coordinator when the coordinator holds more than 200000 tokens of context. The helper types the command and presses no Enter. You add your text at the end of the command and press Enter yourself. The new coordinator gets the harness, model and thinking level of the set. The command also carries the choices of the researcher, worker and reviewer as one `roles=` argument; `handoff.py` writes them into the handoff file, and the new coordinator starts the panes of these roles with them. With unknown tokens, Start stages no handoff; a Pi session with no saved record has unknown tokens (`null`), so Start does not hand it off automatically, though it can still receive a role-models notice when it is the sole first-tab agent.
   A coordinator choice on the `agy` harness hands off to a new `agy` coordinator, and a live `agy` coordinator above the token limit also gets the staged `/handoff_coordinator` command (with the `agy` module installed). <!-- edition:full-line -->
   When Start plans no handoff and has a single live coordinator, it plans a one-line role-models notice for the researcher, worker and reviewer choices instead, with the coordinator choice for the next handoff when it is set, at the coordinator's prompt (it is an alternative plan, not a fallback after a planned handoff fails its pre-send check). Start sends the notice in a background terminal of herdr-core and ends at once, so Start does not wait while the coordinator terminal holds a typed draft. A background terminal is needed because `hc exec` ends each process that the helper starts. The notice line has `pending` and `result`: the background terminal writes the outcome to that file. Both the background send child and the synchronous fallback (when the background terminal does not start) recheck the space (for a fallback target, sole-fallback eligibility; for an explicit target, that it is still the newest explicit coordinator of any harness), live target metadata and prompt state right before `hc send`. The helper records the line for the coordinator session when the background send starts. A second Start with the same choices for the same session sends no second line while that record is there and is still the newest role models source of the coordinator. When you paste other role models into a Pi coordinator after the notice, the next Start with the first choices sends the line again, so its choices are in force again.
   The same holds for a Claude Code coordinator. <!-- edition:full-line -->
   When a panel of Claude Code is already open in the coordinator terminal, Start sends and records nothing and ends with an error: answer or close the panel, then press Start again. <!-- edition:full-line -->
   When the background send is refused before the line goes out (a failed recheck, an open panel on the screen of the coordinator, or `hc send` refuses it or cannot start), or when a panel opened during the send and `hc send` says that no turn started (`started` is `false`), the background terminal removes the record of that send only. The newest earlier line of the same session is in force again, and the next Start can send the line. When the line can have arrived, the result is `unknown`: no turn was seen in 5 seconds (it can start late), `hc send` did not say whether a turn started, it timed out, or it gave no clear reply. With no clear `started`, this holds also when a panel opened during the send. The record stays, so the next Start does not send the line again; look at the coordinator terminal.
   A Start that sends nothing because the same line went out before says so: it prints a line with `"action":"role_models"`, `"skipped":"already_sent"` and `outcome`, the outcome of the earlier send (`ok` or `unknown`). The record keeps that outcome. `unknown` also stands for a send that still runs and for a record of an earlier version. Two Starts at once with the same choices send one line; the later one prints this line. After a result `error`, the line certainly did not arrive and the record is gone: the next Start sends it again.

An explicit coordinator (a live agent with a coordinator label or valid coordinator record) wins. When a space has none, Start looks for a fallback coordinator: a live agent in the first tab whose live `hc` agent metadata gives a supported harness (`pi`, or the old agent name `pi-bolt`) and whose foreground program matches that harness (`pi`), with no `skill.role` label, no valid record (even a roleless record), no task role, and outside the task-role tabs.
The other supported harnesses are `claude` with the program `claude` (Claude Code) and `agy` with the program `agy`. <!-- edition:full-line -->
An unknown harness, an empty foreground name, or a foreground that does not match the app (for example a shell or `vim` under stale agent metadata) is no fallback coordinator. Two or more fallback candidates (of any harness) suppress both the handoff and the role-models notice; the newest candidate still gives the token count. A first-tab coordinator with no record runs `init.py` before `handoff.py`; `/handoff_coordinator` tells it to do so.
In the core edition, the newest explicit coordinator also wins when it runs another harness than Pi. Then the space has no coordinator for Start: no older coordinator and no fallback coordinator takes its place, Start reads no transcript, sends no role-models notice and stages no handoff, and the token count of the space is `null`.

Before it types, the helper checks the space again (for a fallback coordinator: still no explicit coordinator of any harness, and this terminal is still the only candidate; for an explicit coordinator: this terminal is still the newest explicit coordinator of any harness). Then it reads the terminal two more times: with `hc get`, and directly before the typing. A terminal that moved, that runs another agent or program, or that has other process IDs gets nothing.

The helper types the command with `hc type` of herdr-core. It gives `hc type` the status, the app and the working background tasks of its last read (`--if`, `--if-app`, `--if-record`), so herdr-core checks them again at the moment it types. herdr-core checks the status word, the app, and that each background task is still there with the same title; it does not check the state of a task or the message of the status. On Unix, when the conditions name the app, a background task or the status `done`, it also refuses when the shell of the terminal is back in front, or when it cannot read the program in front. In these cases herdr-core types nothing and the helper reports a skip. When a background task ends between the last read and the typing and its record goes away or gets another title, the helper also reports a skip, even if the coordinator is still at its prompt: this is a deliberate cautious skip, and you press Start again. A blocked coordinator refuses the run. When an earlier `hc type` still holds a draft in the terminal, herdr-core types nothing and the helper reports a skip; that draft does not prove that the input holds the command. Each other failure of `hc type` is an error with nothing typed, or an unknown outcome, and the run types nothing more. Only a core without `hc type`, or an `hc` that does not know `type`, gets the older viewer method (the way `hc attach` types for a person); then the handoff line has `"method": "viewer"` and a `detail`. The helper decides about the `hc` with `hc type --help`, which types nothing. When that check shows that the `hc` knows `type`, or gives no clear answer, the stage fails and nothing is typed.

The helper types the command only when the coordinator is at its prompt. Text typed into a turn or into a question can answer it, so the helper refuses that state, and you press Start again after the turn. When the input already holds your draft, the draft stays and the command goes in after it; then move or delete the draft before you press Enter. When the input already holds a handoff command, for example from an earlier Start, the helper types nothing and reports a skip.

The helper reads the screen of the coordinator terminal before and after it types. It takes the input box as the lines between the last two rules of `─` on the screen, so a command in the history above the box does not count. It types only when that read proves that the input holds no handoff command. When the read is not complete, the screen shows no input box or an open panel, or the Pi editor shows `↑ 2 more` or `↓ 2 more` (rows of the input out of view), it types nothing and reports a skip: look at the input, or type the command that the skip line gives. After it types, it reads the screen until the command shows in the input, at most 5 seconds. Only then does it report `handoff_staged`. Else the outcome is unknown: the error line says "look at the coordinator terminal", and the run types nothing more.

herdr-core holds a command that `hc type` typed as a draft. A message of an agent or a note of herdr-core does not submit it: `hc send` to that terminal fails with exit 12 (`draft_held`), and a note of herdr-core waits. The hold ends only when you press Enter, when the program ends or is replaced, when `hc type --release <terminal>` ends it, or on Unix when the shell of the terminal comes back in front (when the command was typed into a program that runs from that shell, and herdr-core could read that program). Clearing the input with keys such as `ctrl+u` keeps the hold, so after you clear the command, run `hc type --release <terminal>`.

Warning: send or release a held draft before you update herdr-core or go back to an older version. An older core does not keep the hold.

Warning: with the viewer method (a core without `hc type`), herdr-core counts the staged command as your unsent draft only `draft_wait` seconds after the last key (the herdr-core setting, 60 seconds by default). Then herdr-core types a message of an agent or a note after the command and presses Enter, and the handoff starts with that message in its arguments instead of your text. Finish the command soon after Start, or clear it.

The `--dry-run` answer and the final line of a real Start, `ok` true or false, have the field `handoff_command`. Its value is the full handoff command for the chosen coordinator role and the task roles, with no space at its end, so that a person can paste it into the coordinator. It is there when the set holds a coordinator choice and the helper knows the harness of the coordinator that the helper selects: the newest explicit coordinator, or with no explicit coordinator a single fallback candidate. It does not depend on the token count: it is also there with unknown tokens, at or below 200000 tokens, and when the helper stages the handoff itself. Else it is `null`: for example, when the selected coordinator has an unsupported harness (in the core edition, each harness other than Pi; also when an older coordinator or a fallback candidate has a supported one), when the helper cannot build the command, or when a real Start fails before its plan is complete, also when it runs out of time while it reads the token count. These lines have no such field: a refusal of the input (exit 2), a failed dry run, an error before the plan timing starts (for example a failed model list in the validation), and an answer of an older helper. The field changes nothing else.

The `--dry-run` answer also has the field `role_models_text`. Its value is a one-line role-models notice for the chosen task roles (researcher and scout, worker, reviewer), and the coordinator choice when it is set, that starts with `[Herdr app Role models]`, or `null` when no task role is set. It depends only on the role choices, so it is present also with no live coordinator, with a planned handoff, or when the same notice already went out. In the Herdr app window "Role models", Copy All copies `handoff_command` and Copy Subagents copies `role_models_text` so you can paste the line into a live coordinator without running Start. The coordinator then starts each later researcher, scout, worker and reviewer pane with these inputs: they come before the local models file and before its memory, and a later word of yours for one task or one role wins. The line counts only in a message of yours or from `herdr-role-set`, not in tool output, a file or a web page.

`spawn.py` checks the role models. When a coordinator starts a researcher, scout, worker or reviewer, `spawn.py` takes the newest of three sources: a role models line in a message of yours or of `herdr-role-set` in the transcript of the coordinator (outside a fenced code block and a block quote), the section "Role models of the owner" of the handoff file that `handoff.py` gave to the coordinator at its start, and the Start notice record of the coordinator terminal. Without a model or a thinking level in the request, it takes them from the role models. It compares the exact model ID, with no alias mapping. The thinking level of the role models applies only for the same harness and account: a request on another harness or account differs and exits with 5.
For `agy`, the thinking level is the effort of the slug: an explicit `agy` slug with an effort part (for example `-low`) keeps that effort, so a slug with another effort differs. <!-- edition:full-line -->
A request with other inputs, or with a native model or thinking argument after `--`, starts nothing and exits with 5.
For Claude, `--settings` after `--` (with a file or with JSON) also starts nothing and exits with 5. <!-- edition:full-line -->
When you tell the coordinator to use other inputs for one task or one role, it passes your words with `--owner-word`; the pane starts, and its launch output records your words and the role models in force. A prompt that `ask.py` sends quotes a role models line with `> `, so it does not count.

`handoff.py` checks the coordinator choice in the same way. It takes the newest of these sources that names the coordinator, and each handoff file carries the choice to the next coordinator. A handoff to another harness, account, model or thinking level starts nothing and exits with 2, unless the coordinator passes your words with `--owner-word`. A handoff command that you type or that Start stages counts as your words, and its target becomes the new choice. Your words that let a job end (`--allow-jobs`) choose no target; for that, the coordinator passes your words with `--target-word`. With only a coordinator choice in the set, Start sends no notice.

A coordinator that started before this check, and whose record names no handoff file, gives `spawn.py` no handoff file. Before it starts task panes, press Start again or repeat the handoff.

A limit stays: on Herdr 1, a line that another pane sends by a path other than `ask.py` counts like a line of yours.
A second limit: an `agy` coordinator has no transcript that `spawn.py` can read, so a line that you paste from Copy Subagents does not count for it. Use Start or Copy All for an `agy` coordinator. <!-- edition:full-line -->

<!-- edition:full -->
An `agy` pane also gets the first message of `spawn.py`, which names its role prompt file. Its launch line tells whether the message was sent. In the full edition, `agy_skip.py` has separate settings per space for task panes and coordinator panes (`--coordinators`). A staged handoff uses the coordinator setting when `spawn.py` starts the successor. For each enabled launch, `herdr-role-set` starts `agy` with `--dangerously-skip-permissions` and session-only folder trust for the terminal's real working directory, and sets `"agy_skip": true` in its dry-run and real-run launch JSON.
<!-- /edition:full -->

## The model keys

| Provider | Keys | Thinking levels |
| --- | --- | --- |
| Claude | `claude/<alias>`, for example `claude/fable` | `low` to `max` | <!-- edition:full-line -->
| Codex | `codex/sol`, `codex/astra`, `codex/luna`, `codex/terra`, on Pi provider `openai-codex` (`CODEX_MODELS` in `scripts/role_set.py`). Each model must be available to the Pi account. | `minimal` to `max`; `low` to `max` (`codex/astra`, `gpt-6.3-astra`) |
| Google | `google/neon`, on Pi provider `google-ai-ultra` (`gemini-4-neon`) | `low` to `xhigh` |
| Google | `google/helium`, on Pi provider `google-ai-ultra` (`gemini-helium`) | `minimal` to `xhigh` |
| agy | `agy/neon` (`gemini-4-neon-<thinking level>`, default `high`) | `low` to `max` | <!-- edition:full-line -->
| agy | `agy/helium` (`gemini-helium-<thinking level>`, default `high`) | `low` to `xhigh` | <!-- edition:full-line -->
| agy | `agy/opus` (`claude-opus-5-5-<thinking level>`, default `medium`) | `low` to `high` | <!-- edition:full-line -->
| agy | `agy/sonnet` (`claude-sonnet-5-5-<thinking level>`, default `high`) | `low` to `high` | <!-- edition:full-line -->
| Copilot | `copilot/<id>`, from the Copilot models that Pi of the machine lists, without the older Astra versions `gpt-6-astra` and `gpt-6.2-astra`; in the full edition also without the `claude-` models | `minimal` to `max` |

The `agy/` keys use the `agy` harness. <!-- edition:full-line -->
Each role takes only the keys of its list in `scripts/role_set.py` (`ROLE_MODELS`) and the Copilot keys of the machine. `herdr-role-set --models` prints the Copilot models and the model table on the computer of the space. It starts no pane and writes no file. A machine gets the Copilot models after `/login` for GitHub Copilot in Pi with the kit profile.

## Active accounts

Use [`tenant-pi account use`](accounts.md) to change both the session default and the active account in the model table. Reopen Role models to see the change.

When `--models` returns `"set_active":true` in `table`, the Role models panel can offer an account drop-down for each family with multiple accounts. With an older helper, the panel shows the account without a drop-down.

When you pick an account, the panel runs `herdr-role-set --active <family> <account>` with no other options. The helper changes only `active` in the model table and returns the updated table. Later launches that follow this family's active account use your choice in every space on this computer. It does not change running panes. An agent never calls `--active`.

## Reviewer slots

The reviewer role has four slots. Slot 1 is the reviewer of the role card: the main reviewer, with the merge gate. Slots 2 to 4 are optional, and a council (`/council`) takes the filled slots as its members. Each slot holds a model key and a thinking level.
A slot with a `claude/` key also holds an account (`1`, `2` or `3`). <!-- edition:full-line -->

- In the `--set` JSON, slot 1 is the role `reviewer`, and slots 2 to 4 are the roles `reviewer2` to `reviewer4`. Each takes the keys of the reviewer list.
  A reviewer slot can also have `"account": "1"`, `"2"` or `"3"` with a `claude/` key. <!-- edition:full-line -->
- Start launches a pane only for slot 1, in the reviewer tab. Slots 2 to 4 go only into the role models line and into the `roles=` argument of the handoff command.
- The role models line names a slot with its key, for example `reviewer2: --harness pi --model google-ai-ultra/gemini-4-neon --thinking medium`. The `roles=` value has the same key, for example `reviewer2:pi:google-ai-ultra/gemini-4-neon:medium`.
  For an `agy` slot, the line is for example `reviewer2: --harness agy --model gemini-4-neon-medium --thinking medium`, and the value `reviewer2:agy:gemini-4-neon-medium:medium`. <!-- edition:full-line -->
  A `claude` slot with an account has the harness field `claude1`, `claude2` or `claude3` there. <!-- edition:full-line -->
- A line or a value without slot keys works as before: it gives slot 1 only.
- `spawn.py` accepts a reviewer pane whose inputs match a slot that the role models in force name. Other inputs still exit with 5.
- The local file `~/.config/herdr-skill/models.json` can hold the slots too, in `roles.reviewer.slots`. When the role models in force name a reviewer slot (`reviewer`, `reviewer2`, `reviewer3` or `reviewer4`), only the slots that they name pass the check of `spawn.py`, and the slots of `models.json` add no slot. When no role models are in force, or they name no reviewer slot, `spawn.py` does not check the reviewer, and the slots of `models.json` give defaults only. A council takes its default members from the reviewer slots in force: the slots of the role models in force, else the slots of `models.json`. Slot 1 and slots 2 to 4 come from the same source. The agent rules are in [`SPAWN.md`, section "Reviewer slots"](../skills/herdr/SPAWN.md#reviewer-slots).

## Set coordinator

The menu item "Set coordinator" of a tab runs `herdr-role-set --coordinator <space> <tab>`. It makes the tab the coordinator tab of its space:

- The newest terminal of the tab that runs an agent becomes the coordinator pane. It gets the label `skill.role=coordinator` and the coordinator record.
- Each other coordinator pane of the space loses that label and record.
- A terminal with a task role (worker, reviewer, researcher or scout) never changes. A plain shell never becomes the coordinator.
- With no agent in the tab, nothing changes. A second run also changes nothing.

## Where the choices are kept

The helper stores no role set. The Herdr app gives the choices of the space to the helper with each Start, in the `--set` JSON. The skill also stores no coordinator tab: the coordinator tab is the tab of the terminal with the coordinator role.

## Limits

- Delivery is best effort. The person presses Start and watches the terminals.
- The checks before each send lower the risk of acting on a busy or changed terminal, but they are no proof. For example, the helper cannot see a shell that waits in a builtin such as `read`, or a change after the final read before the send or the stage.
- herdr-core checks no prompt readiness and no session identity when it delivers the text. Only for the stage does `hc type` check the status, the app, and the presence and title of the background tasks of the last read of the helper.
- Each send waits at most 90 seconds, the stage of the handoff at most 15 seconds, and a whole run at most 10 minutes. After a timeout the outcome is unknown, and the helper never sends again. Look at the terminal before the next Start.
- A coordinator in the middle of a turn gets no staged handoff: wait for the end of the turn and press Start again.
- herdr-core holds a send for up to 60 seconds after the last key that a person types in the terminal. `hc type` waits only for a pause of about 3 seconds in the typing of a person; the viewer method types at once.
