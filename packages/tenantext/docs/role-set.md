# Role set (`herdr-role-set`)

A role set gives each role of a Herdr space one harness, one model and one thinking level. The roles are the coordinator, the researcher (it also covers the scout), the worker and the reviewer. The helper `herdr-role-set` of the `herdr` skill starts the agents of a role set. The kit installer links it at `~/.local/bin/herdr-role-set`. This page is for people. The full rules for agents are in [`SPAWN.md`, section "Role set launch"](../skills/herdr/SPAWN.md#role-set-launch-herdr-role-set).

![The sidebar of the Herdr app with three example spaces. The space example-app has the buttons Set and Start and the line "Start: coordinator at 48K, hand off to claude/fable medium". The window Role models below shows four role cards: Coordinator claude/fable medium, Researcher / Scout claude/sonnet high, Worker agy/neon high, Reviewer codex/sol medium.](images/role-set-example-spaces.png)

The picture is from the Herdr app, with example spaces. The Herdr app is a separate project. The kit gives only the helper that the app runs, so this page describes the helper and not the app.

## The parts in the picture

- The row of a space has the buttons Set and Start. The Start button of the Herdr app runs `herdr-role-set` on the computer of the space.
- The window "Role models" shows one card for each role, with the model key and the thinking level. Its legend names Claude, Codex, agy, Copilot and Any.
- The line under the row tells what Start will do. It has the form of the `preview` field of `herdr-role-set --dry-run`, for example `Start: launch 2 empty terminals; coordinator at 48K, no handoff`. The picture shows the older text "hand off to"; the helper now writes "stage handoff to".

## What Start does

Start runs `herdr-role-set --set '<json>'`. The JSON names the space and the model and thinking level of each role. The helper does two things:

1. It starts the agent of each role in the empty terminals of the role tabs. A terminal counts as empty only when it is live, runs a known shell and runs no agent. Terminals that already run an agent, or that are outside a role tab, stay as they are.
2. It stages the handoff command in the chat input of the coordinator when the coordinator holds more than 200000 tokens of context. The helper types the command and presses no Enter. You add your text at the end of the command and press Enter yourself. The new coordinator gets the harness, model and thinking level of the set. The command also carries the choices of the researcher, worker and reviewer as one `roles=` argument; `handoff.py` writes them into the handoff file, and the new coordinator starts the panes of these roles with them. With unknown tokens, Start stages no handoff; a Pi session with no saved record has unknown tokens (`null`), so Start does not hand it off automatically, though it can still receive a role-models notice when it is the sole first-tab agent. A coordinator choice on the `agy` harness hands off to a new `agy` coordinator, and a live `agy` coordinator above the token limit also gets the staged `/handoff_coordinator` command (with the `agy` module installed). When Start plans no handoff and has a single live coordinator, it plans a one-line role-models notice for the researcher, worker and reviewer choices instead, at the coordinator's prompt (it is an alternative plan, not a fallback after a planned handoff fails its pre-send check). Start sends the notice in a background terminal of herdr-core and ends at once, so Start does not wait while the coordinator terminal holds a typed draft. A background terminal is needed because `hc exec` ends each process that the helper starts. The notice line has `pending` and `result`: the background terminal writes the outcome to that file. Both the background send child and the synchronous fallback (when the background terminal does not start) recheck space-wide sole-fallback eligibility (for a fallback target), live target metadata and prompt state right before `hc send`. The helper records the line for the coordinator session when the background send starts. A second Start with the same choices for the same session sends no second line while that record is there. When the background send is refused before the line goes out (a failed recheck, or `hc send` refuses it), the background terminal removes the record, so the next Start can send the line.

An explicit coordinator (a live agent with a coordinator label or valid coordinator record) wins. When a space has none, Start looks for a fallback coordinator: a live agent in the first tab whose live `hc` agent metadata gives a supported harness (`claude`, `pi`, `pi-bolt` or `agy`) and whose foreground program matches that harness (`claude` for Claude Code, `pi` for Pi and Pi-Bolt, `agy` for `agy`), with no `skill.role` label, no valid record (even a roleless record), no task role, and outside the task-role tabs. An unknown harness, an empty foreground name, or a foreground that does not match the app (for example a shell or `vim` under stale `claude-code` metadata) is no fallback coordinator. Two or more fallback candidates (of any harness) suppress both the handoff and the role-models notice; the newest candidate still gives the token count. A first-tab coordinator with no record runs `init.py` before `handoff.py`; `/handoff_coordinator` tells it to do so.

Before it types, the helper checks the space again (for a fallback coordinator: still no explicit coordinator, and this terminal is still the only candidate). Then it reads the terminal two more times: with `hc get`, and directly before the typing. A terminal that moved, that runs another program or that has other process IDs gets nothing.

The helper types the command with `hc type` of herdr-core. It gives `hc type` the status, the app and the working background tasks of its last read (`--if`, `--if-app`, `--if-record`), so herdr-core checks them again at the moment it types. herdr-core checks the status word, the app, and that each background task is still there with the same title; it does not check the state of a task or the message of the status. On Unix, when the conditions name the app, a background task or the status `done`, it also refuses when the shell of the terminal is back in front, or when it cannot read the program in front. In these cases herdr-core types nothing and the helper reports a skip. When a background task ends between the last read and the typing and its record goes away or gets another title, the helper also reports a skip, even if the coordinator is still at its prompt: this is a deliberate cautious skip, and you press Start again. A blocked coordinator refuses the run. When an earlier `hc type` still holds a draft in the terminal, herdr-core types nothing and the helper reports a skip; that draft does not prove that the input holds the command. Each other failure of `hc type` is an error with nothing typed, or an unknown outcome, and the run types nothing more. Only a core without `hc type`, or an `hc` that does not know `type`, gets the older viewer method (the way `hc attach` types for a person); then the handoff line has `"method": "viewer"` and a `detail`. The helper decides about the `hc` with `hc type --help`, which types nothing. When that check shows that the `hc` knows `type`, or gives no clear answer, the stage fails and nothing is typed.

The helper types the command only when the coordinator is at its prompt. Text typed into a turn or into a question can answer it, so the helper refuses that state, and you press Start again after the turn. When the input already holds your draft, the draft stays and the command goes in after it; then move or delete the draft before you press Enter. When the input already holds a handoff command, for example from an earlier Start, the helper types nothing and reports a skip.

The helper reads the screen of the coordinator terminal before and after it types. It takes the input box as the lines between the last two rules of `─` on the screen, so a command in the history above the box does not count. It types only when that read proves that the input holds no handoff command. When the read is not complete, the screen shows no input box, or the Pi editor shows `↑ 2 more` or `↓ 2 more` (rows of the input out of view), it types nothing and reports a skip: look at the input, or type the command that the skip line gives. After it types, it reads the screen until the command shows in the input, at most 5 seconds. Only then does it report `handoff_staged`. Else the outcome is unknown: the error line says "look at the coordinator terminal", and the run types nothing more.

herdr-core holds a command that `hc type` typed as a draft. A message of an agent or a note of herdr-core does not submit it: `hc send` to that terminal fails with exit 12 (`draft_held`), and a note of herdr-core waits. The hold ends only when you press Enter, when the program ends or is replaced, when `hc type --release <terminal>` ends it, or on Unix when the shell of the terminal comes back in front (when the command was typed into a program that runs from that shell, and herdr-core could read that program). Clearing the input with keys such as `ctrl+u` keeps the hold, so after you clear the command, run `hc type --release <terminal>`.

Warning: send or release a held draft before you update herdr-core or go back to an older version. An older core does not keep the hold.

Warning: with the viewer method (a core without `hc type`), herdr-core counts the staged command as your unsent draft only `draft_wait` seconds after the last key (the herdr-core setting, 60 seconds by default). Then herdr-core types a message of an agent or a note after the command and presses Enter, and the handoff starts with that message in its arguments instead of your text. Finish the command soon after Start, or clear it.

The `--dry-run` answer and the final line of a real Start, `ok` true or false, have the field `handoff_command`. Its value is the full handoff command for the chosen coordinator role and the task roles, with no space at its end, so that a person can paste it into the coordinator. It is there when the set holds a coordinator choice and the helper knows the harness of the coordinator that the helper selects: the newest explicit coordinator, or with no explicit coordinator a single fallback candidate. It does not depend on the token count: it is also there with unknown tokens, at or below 200000 tokens, and when the helper stages the handoff itself. Else it is `null`: for example, when the selected coordinator has an unsupported harness (also when an older coordinator has a supported one), when the helper cannot build the command, or when a real Start fails before its plan is complete, also when it runs out of time while it reads the token count. These lines have no such field: a refusal of the input (exit 2), a failed dry run, an error before the plan timing starts (for example a failed model list in the validation), and an answer of an older helper. The field changes nothing else.

An `agy` pane also gets the first message of `spawn.py`, which names its role prompt file. Its launch line tells whether the message was sent.

## The model keys

| Provider | Keys | Thinking levels |
| --- | --- | --- |
| Claude | `claude/<alias>`, for example `claude/fable` | `low` to `max` |
| Codex | `codex/sol`, `codex/astra`, `codex/luna`, `codex/terra`, on Pi provider `openai-codex` (`CODEX_MODELS` in `scripts/role_set.py`). Each model must be available to the Pi account. | `minimal` to `max` |
| agy | `agy/neon` | `low` to `max` |
| Copilot | `copilot/<id>`, from the Copilot models that Pi of the machine lists | `minimal` to `max` |

Each role takes only the keys of its list in `scripts/role_set.py` (`ROLE_MODELS`) and the Copilot keys of the machine. `herdr-role-set --models` prints the Copilot models of the machine. It starts no pane and writes no file. A machine gets these models after `/login` for GitHub Copilot in Pi with the kit profile.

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
