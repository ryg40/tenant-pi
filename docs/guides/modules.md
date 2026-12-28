# Module guide

This guide says what each module of the kit does, what it needs, what its install writes and how you remove it.

- To choose a module, read [the optional modules in short](#optional-modules-in-short).
- To add, remove or switch off a module, read [change a selection](#change-a-selection).
- For the parts that every install has, read [the components](#components).

`<clone>` is the folder of this repository. `<profile>` is the folder of your Pi profile, for example `~/.pi/profiles/main`. `<pin>` is `runtime.piVersion` in `config/manifest.json`. Read that field for the current value.

Each component of `config/manifest.json` is one module of the kit. The core install of [install.sh](../../INSTALL.md#run-installsh) loads `core`, every component of `packages/tenantext` and the question extension. In a terminal, `install.sh` shows each module on [one screen](../../INSTALL.md#choose-on-one-screen), with its state, its plan and the effect of on and off.

## Optional modules in short

Before you install a module, read its section: the link is in its name.

- **Memory** (`hermes`, `wiki`, `openviking`, `agentcore`): each one stores or sends text of the sessions. Ask about storage and recall before you install one. Read [memory modules](../memory-modules.md) first. With `wiki`, read [an existing vault](../memory-modules.md#an-existing-vault): the profile uses an existing vault as it is.
- [**Memory search**](#memory-search) (`memory-search`): one search of the memory stores of the profile for a question about earlier work. It sends the query to those stores and, when one is set up, to a decision model. Default off.
- [**Memory viewer**](#memory) (`memory`): a read-only page for the memories of your memory systems, in servr, the local server. It can show private memory.
- [**MCP with codemode**](#mcp-with-codemode) (`mcp-codemode`): the built-in MCP client and the `codemode` tool of Pi.
- [**Computer use**](#computer-use) (`computer-use`): control of the desktop on Linux. Ask about desktop control before you install it.
- [**Computer use on macOS**](#computer-use-on-macos) (`computer-use-macos`): control of the desktop on a Mac. `--with all` leaves it out. Ask about desktop control before you install it.
- [**OpenKnowledge**](#okknow) (`okknow`): the skill and the CLI for one OpenKnowledge server of the user.
- [**servr**](#servr) (`servr`): the local server servr, and `artifactr`, which stores an HTML or Markdown file on this computer, or over SSH on another one, and gives the view link.
- [**Walkr**](#walkr) (`walkr`): Compare lets you pick one of 2 to 4 options. Feedback lets you review a component or answer a set of decisions on the same page.
- [**Helium browser seat**](#heliumpublic) (`heliumpublic`): the skill and the CLI for a remote Helium browser seat over SSH, with `agent-browser`, screenshot copy-back and a seat Pi screen task.
- [**Confluence pages**](#confluence) (`confluence`): the agent reads and searches Confluence pages through a wrapper that refuses writes by default. You install the `confluence` command yourself. Default off.
- [**Commandr**](#commandr) (`commandr`): read Herdr app questions and see simulated decisions. It sends no answers. Only two of its commands call a model, at an address that you set.
- [**Agent mail**](#agent-mail) (`agent-mail`): findings between the agents of team members, as entries of the private development tracker; hooks add one line to the session when mail waits. Default off.
- [**Antigravity CLI**](#agy) (`agy`, full edition only): the kit rules, skills and command rules for the `agy` command, and the OpenViking memory hooks with the OpenViking Claude Code plugin. With `mcp-codemode` too, the codemode server of the kit for `agy`. `--with all` leaves it out. <!-- edition:full-line -->
- **Agent Toolkit for AWS** (`aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor`, `aws-emulator`): the AWS skills of the five plugins and the `aws-emulator` skill from one clone at the pinned commit, and the server `aws-mcp` with `aws-core`. They need `git`, network access and `uv`. Read [Agent Toolkit for AWS](aws-agent-toolkit.md) first.
  With Claude Code, the rows also add its plugins after their own yes. <!-- edition:full-line -->

Related parts that are not optional modules:

- **Questions** (`questions`): the Pi extension with the `ask_user_question` tool, in the core install. It needs an interactive session. Without it, a skill asks in plain text.
  It is not an extension for Claude Code. <!-- edition:full-line -->
- **Agent fan-out**: no subagents module exists. Use the Herdr skill of `packages/tenantext`. Pi inside Herdr is not qualified, and the kit does not install the Herdr application. Read [Herdr and the question tool](../herdr-setup.md) first.
- **Own packages and directories**: add a Pi package that you maintain with `"$HOME/.local/bin/<name>" install <path>`, where `<name>` is your profile, or add a skills directory to the `skills` list of the profile settings. For a profile without a launcher, see [after the install](../../POST_INSTALL.md#after-the-install).

## Change a selection

### Switch one extension or skill off or on

Use `/resources` inside Pi. The module stays installed.

### Add a module

`openviking` and `agentcore` have no name for `--with`: do only [Modules with pi install](../../INSTALL.md#modules-with-pi-install) for them. For each other module:

1. Read the section of the module on this page, and what it needs in [the optional modules](../../INSTALL.md#optional-modules).
2. Choose the list for `--with`. Name each AWS row that you want to keep: an upgrade turns off the rows that you leave out.
   With `agy`, name every module that you use: a run with `agy` removes the `agy` links of a module that you leave out. <!-- edition:full-line -->
3. When the profile still has the old MCP adapter, follow [Review the servers first](#review-the-servers-first).
4. Upgrade the profile with that list, as in [add or remove an optional module](../../POST_INSTALL.md#add-or-remove-an-optional-module). With Bash or Zsh, the upgrade also makes this profile the default for `pi`. At the first install, give the same list to the command of [the install](../../INSTALL.md#run-installsh).

For `commandr`, `servr` and `walkr`, use `install.sh` instead of `pi install`.

### What the install of a module writes

These rules hold for `okknow`, `servr`, `heliumpublic`, `confluence` and `agent-mail`. The section of each module gives the names. The command of `agent-mail` links to a copy outside the clone.

- **Package.** The installer adds the folder of the module, `<clone>/packages/<module>`, to the `packages` list of `<profile>/settings.json`. Pi then loads its skills. Each module is a separate package, because Pi loads every skill of a package entry: a profile without the module does not get its skill.
- **Command.** It links the command into `~/.local/bin`. It replaces a link into the clone and a broken link, also a broken link that another program made. It keeps a file of that name and a working link to another place, with one `skipped:` line. The launcher of the profile adds `~/.local/bin` at the end of `PATH`.
- **Claude Code skill.** When `~/.claude` exists, it links the skill into `~/.claude/skills`. It keeps a file, a folder and a link to a folder outside the clone. It replaces each other link: first move a link to a file outside the clone. <!-- edition:full-line -->
  A skill that you switched off for Claude Code in Configuratr gets no link until you switch it on there. <!-- edition:full-line -->

Keep the clone in place: the package entries and the links name its path.

### Remove a module

The commands, skills and stored files of a module serve every profile of your account. Delete one only when no other profile uses the module, and a link only when `readlink` shows the target that its section names.

- **A module of `<clone>/packages`**: follow the steps in its section.
- **An npm module**: run `remove` with its source, as in [add or remove an optional module](../../POST_INSTALL.md#add-or-remove-an-optional-module). For `computer-use-macos`, the helper app and its macOS grants stay, because npm runs no uninstall script.
- **`openviking` or `agentcore`**: run `remove` with its `index.ts` path, as in [memory modules](../memory-modules.md).
- **`mcp-codemode`**: it is only settings; see [remove mcp-codemode](#remove-mcp-codemode).
- **An AWS row**: with the old MCP adapter, first follow [Review the servers first](#review-the-servers-first). Then run an upgrade with a selection without it; see [turn a row off](aws-agent-toolkit.md#turn-a-row-off-or-move-the-pin).
- **The `agy` module**: run `python3 <clone>/scripts/kit_agy.py remove`; see [the agy guide](agy.md#remove-the-module). <!-- edition:full-line -->
- **The `agy` links of another module**: with the old MCP adapter, first follow [Review the servers first](#review-the-servers-first). Then, when no profile uses the module, run the installer with `agy`, your other modules and AWS rows, and without it. The run also removes what you leave out. <!-- edition:full-line -->

## Status labels

- `ready`: the module passed an accepted live trial on the qualified platform. No module has this label in this release.
- `unverified`: the kit checks the module offline. No accepted live trial proves that it works in a Pi session.

The entry of a module in `config/manifest.json` has one of two statuses, and both map to `unverified`:

- `tested`: the pin and the structure passed an offline review. It does not mean a clean-client trial.
- `unverified`: the entry names `gaps`, the facts that no test proves.

## Components

Each entry of `components` in `config/manifest.json` holds the source and its pin, the `requires` IDs, the `env` names, the status, the gaps and the resources of one component. The folder of an in-tree component is the `source.path` of its entry under `packages/`, with the docs of the package. [The privacy guide](privacy.md) names the credentials and the requests of the components that send data.

"Source reading" on this page means a fact read in the source code of a package, not seen at run time.

Source documents: [in-tree packages](../packages.md), [memory modules](../memory-modules.md), [providers](providers.md).

### Search tools that Pi downloads

At the start of an interactive session, Pi downloads `fd` and `ripgrep` into `<profile>/bin/` when they are missing. Observed with Pi 1.1.0: the first launch downloaded both. From the Pi 1.1.0 source:

- Pi checks each tool in `<profile>/bin/` first, then on the `PATH`: `fd` or `fdfind` there, and `rg` in both places. With both tools on the `PATH`, it downloads neither and creates no `bin/` in a new profile.
- Without network access, Pi warns that the download failed and continues. With offline mode enabled, Pi warns and skips the download.

### Meters and logins

- `copilot-usage`, `anthropic-usage` and `doctor` read login files, environment tokens and the `gh` login of the account. When a login exists, they send its token to the usage endpoint of the provider (source reading). Switch them off with `/resources` when you do not agree to that.
- `google-ultra-usage` shows the monthly allowance in the Pi footer and with `/usage`; see [its document](../../packages/tenantext/docs/google-ultra-usage.md). It sends the access token of the Pi `google-ai-ultra` login to Google. Without this login it sends nothing. Disable the meter with `/resources` to stop these requests.
- `hide-huggingface` hides Pi's built-in Hugging Face provider from `/login`, `/model`, `/scoped-models`, and `pi --list-models`. It makes no network request.
- `bench-meter` shows speed bars below the editor for Pi benchmark runs. It is off unless Pi's command line loads it with `-e` or `TENANTEXT_BENCH_METER` is `on`. It only reads events and writes one `bench-meter` session entry for each model request. See [its document](../../packages/tenantext/docs/bench-meter.md).

### Context limits

- `context-window`: At session start and on model selection, `TENANTEXT_CONTEXT_WINDOW` can lower the window only for `TENANTEXT_LIMITS_MODEL` (`provider/model`). Other models keep their configured windows. Switching back restores the pane limits. Neither setting changes the profile. For limits by role, see the [Herdr model table](../../packages/tenantext/skills/herdr/SPAWN.md#model-table).
- `settled-compact`: Pi compacts after a run settles at 400,000 tokens by default, except in print and JSON modes. `TENANTEXT_COMPACT_AT_TOKENS` changes this default. `0` or `off` disables it. For `TENANTEXT_LIMITS_MODEL` only, `TENANTEXT_PANE_COMPACT_AT_TOKENS` instead triggers a summary at a completed turn, even during a run.

### Reports and typed text

- `report-colors` fades the context text below Owner and Agent actions in Pi. Each bullet mark lines up with the first letter after the label. Inline code and bullet marks keep their theme colors. Pi changes neither the saved text nor the model input.
  The Claude Code plugin uses the same alignment. agy sets its own indent. <!-- edition:full-line -->
- `next-prompt` shows the next action of the final dummies report as faint text in the empty editor of a coordinator session. It makes no model call and no request; see [its document](../../packages/tenantext/docs/next-prompt.md). It needs DUMMIES on for Pi; see [DUMMIES](#dummies).
- `cross-session-recall` keeps each interactive input in one SQLite store of the user, shared by all Pi profiles of that user. The inputs are clear text, readable by the user only.
  - The store is `~/.local/share/tenant-pi/cross-session-recall/history.sqlite3`, unless `CROSS_SESSION_RECALL_DIR` or `$XDG_DATA_HOME` moves it.
  - It seeds the Up/Down history of the editor and adds `/recall [query]` and `/recall-clear`; see [its document](../../packages/tenantext/docs/cross-session-recall.md).
  - After your yes, `/recall-clear` deletes the inputs of the store of this session, for every profile that shares it. It does not clear the store of a profile with another `CROSS_SESSION_RECALL_DIR` or `$XDG_DATA_HOME`, nor the folder `~/.pi/agent/cross-session-recall` of an earlier kit version. Delete that folder yourself when you no longer need it.

### command-rules

`command-rules` blocks a shell command that matches a deny rule. It makes no model call and no request.

Warning: the command guard is not a security boundary. A root agent with intent can bypass it through another spelling, a script file, quoted `bash -c`, or a direct write.

- `find / *` is denied, and the agent is sent to `rg`.
- In Pi, `credsync allow` is denied as the command to run, not as a mention in an argument. The rule accepts executable paths, leading assignments, and one `sudo` or `env` prefix with options and assignments. Only the owner approves projects, in an owner terminal.
  Claude Code gets the same deny rule for `credsync allow`. <!-- edition:full-line -->
- With the same prefixes, the AWS CLI read of a Secrets Manager secret value is denied (`secretsmanager` with `get-secret-value` or `batch-get-secret-value`), also with global options before the service or the operation. The rule is in each profile, with or without an AWS row: the rule table cannot depend on a module.

It also adds `/bash-mode on|off`, for the rest of the session. While it is on:

- `edit`, `write`, `grep`, `find` and `ls` leave the active tools, and `read` reads only images.
- The agent gets the script rule: repeated work with logic goes into Python scripts in `~/.local/share/tenant-pi/scripts`.

Claude Code and `agy` have the same command, and `agy` gets no script rule; see [bash-mode](../../packages/tenantext/README.md#bash-mode). <!-- edition:full-line -->

### end-turn-dialog

`end-turn-dialog` can add one model request before a reply ends. The request reminds the agent to ask the owner about the ready actions of its report with the question tool. It needs dummies on and a coordinator role from Herdr. Pi also needs an active `ask_user_question` tool and a user interface.

Set `TENANTEXT_END_TURN_DIALOG` before launch:

| Value | Effect |
| --- | --- |
| Not set | A reminder when a row of the report is ready now |
| `strict` | A reminder at each report with rows, also for rows that wait and while a Pi goal waits for a pane |
| `off` | No reminder. The agent still asks about ready actions. |

**Which rows get a reminder**

- A row with no condition, a condition of spaces only or a condition that starts with "Before" is ready now and gets the reminder. No question reminder comes when each row has another condition. A reminder that comes still lists the rows that wait.
- An Owner row without context bullets, or a `Do` row without a bullet that starts with `Only you: `, still gets the rewrite request, except when a goal stops the reminder. The same holds for a `Do` row that is only a command, a push or a message to a pane and names nothing that only a person can do.

**Which turns it skips**

- Unknown roles, task sessions and turns that already called the question tool, even on cancel. A malformed report is the exception: its exact cause goes back once, also after the question tool and while a goal waits.
- While a handoff at the context limit is due or runs, neither the reminder nor the cause comes.

**With a goal in Pi**

- `goal` runs before `end-turn-dialog`, in the order of `pi.extensions`. A turn end that the goal continues (a hold) gets no reminder, with each value of the setting.
- Each other turn end gets the reminder. This includes the turn end that meets or pauses the goal, a second `GOAL-BLOCKED:` line, the limit of 25 holds, a goal of another terminal and an error of the goal. A question or a reminder earlier in the run does not stop the reminder of a later turn end.
- The exception is a watch of the herdr skill that runs for the pane: its notification starts the next turn, so an active goal stops the reminder then.
- A damaged goal record and an unusable `hc` answer count as no goal.
- A package entry with `autoload: false` loads its extensions in the order of its list. When that list names `end-turn-dialog` before `goal`, the reminder comes at that turn end and the hold comes at a later one.

<!-- edition:full -->
**In Claude Code** (full edition only), a Stop hook does the same for `AskUserQuestion`, and the same setting applies.

- No reminder comes during a Claude Code goal run. This includes the stop that pauses the goal and, in most cases, the stop that meets it: the goal check is a Stop hook too, and in most cases it writes its result after this hook reads the transcript. Claude Code writes a pause after all Stop hooks. With `strict`, the hook also reminds while a Claude Code goal is open.
- After a goal check sends the turn back, the hook counts the turn as asked.
- A goal is open when its last entry in the last 8 MiB of the transcript sets it or finds it not met. A met check and `/goal clear` end it. An unknown form and a file that cannot be read count as no goal. Claude Code keeps a goal over a rewind and a resume, so the check reads the entries in file order.
<!-- /edition:full -->

### goal

`/goal <text>` keeps the session working until the goal is met. At a turn end of the holder, Pi continues the run with one goal message: a hold. The goal gives no new permission.

| Command or line | Effect |
| --- | --- |
| `/goal <text>` | Sets the goal. |
| `/goal` | Shows the goal, its state and the number of holds. |
| `/goal pause` | Stops the holds. |
| `/goal clear` | Stops the holds. The clear of an open goal also gives the model one message that this goal is cleared. |
| A `GOAL-MET:` line of the agent, with its proof on that line | Stops the holds. |
| A `GOAL-BLOCKED:` line of the agent | Gets one hold in each run. |

The message of a clear starts no turn. The model reads it with the next typed line or notification, or, while it works, after the current step.

**Limits of the holds**

- After 5 holds in a row with no tool call, the goal pauses.
- After 25 holds since the last typed line or notification, the turn ends and the goal stays active. A tool call does not reset this count.
- No hold comes while a message waits, or while the herdr skill has a watch record for the pane (`ask.py`, `watch.py`) with a live process, up to its timeout plus 10 minutes. Other waits leave no such record: a shell job in the background, a ledger task that an earlier coordinator started, and the short time before a new watch writes its record. A hold can come during such a wait, and the limits bound it.
- Holds run only in the interactive mode, before `end-turn-dialog`: a hold stops its reminder at that turn end.

**When a goal starts**

- A goal typed while the agent works starts at the end of that turn. After an abort, after a manual compaction, or when it comes during the checks of the turn end, it starts with the next typed line or notification.
- A session that never got the text of the goal gets it at its next turn end, also while a watch runs.

**The row above the editor.** In the interactive mode, a row at the right above the editor shows the open goal that this session holds and the time since it was set, for example `◎ /goal active (1h)` or `◎ /goal paused (2d)`.

**The record.** It is one file per space or per session below `~/.local/state/commandr/goals/` (or `$XDG_STATE_HOME/commandr/goals/`).

- A coordinator in a terminal of the Herdr app keys the goal by its space. A goal that it set before it got the label `coordinator` moves to the space. When the space has an open goal already, that goal stays, and the other one is cleared with a notice.
- A new coordinator of the space takes the goal when `hc` says that the terminal of the old holder ended, does not exist, or is no coordinator. When `hc` gives no usable answer, `/goal` changes nothing and the turn end gives no hold.
- Each other session keys the goal by its session id.

**At a coordinator handoff** of the herdr skill (`handoff.py`):

- The new coordinator gets the open goal of the space at the commit, with its first start time. A rollback leaves the goal with the old coordinator.
- The work prompt names the goal. It holds at most 2000 characters of the text, and the path of the record.
- The open goal of another live coordinator of the space stays.
- A goal that cannot be read or does not go over gives one warning line, and the handoff goes on.

<!-- edition:full -->
**In Claude Code and `agy`** (full edition only):

- The handoff also takes an open `/goal` that the owner typed in the old Claude Code or `agy` session. A `Stop` hook of the kit (`goal-carry.mjs`) holds the carried goal at each turn end of its coordinator with the text, the markers and the limits of Pi.
- The hook holds nothing in a task pane, in the acceptance turn of a handoff, and while a command of the session runs in the background (Claude Code) or `agy` is not idle. It also holds nothing when the owner typed a new `/goal` in the session: that goal replaces the carried one, also a paused one.
- `/carried-goal status`, `pause`, `resume` and `clear` (`/tenantext:carried-goal` in Claude Code) change the record; only a line that the owner typed counts.
- Claude Code also ends a turn after 9 blocks in a row, and `agy` after 10 continuations.
<!-- /edition:full -->

#### The context limit of a coordinator

`goal` also tells a coordinator in a terminal of the Herdr app to hand off when its context reaches a limit. Herdr 1 has no check.

The limit stands only in the local file `~/.config/herdr-skill/handoff.json` (or under `$XDG_CONFIG_HOME`): `{"coordinator_tokens": <tokens>}`. Without the file, or with a bad value, no check runs.

- **The order.** At a turn end at or above the limit, the model gets one message: finish the current step, write the handoff file and run `handoff.py` one time, with no question. The message comes again only when the context has changed by 10,000 tokens or more.
- **When it never comes.** To a task pane, in the acceptance turn of a handoff, or after a handoff of this terminal started. A handoff that failed and was rolled back does not count.
- **One message for each turn end.** The handoff order comes before the hold of the goal, and the hold before the reminder of `end-turn-dialog`. A reply with a `GOAL-MET:` line first ends the goal.
- **A goal from before the label.** A goal that the session set before it got the label `coordinator` first moves to the space; when that fails, a notice comes in place of the message.
- **Limits of the check.** It runs only at a turn end, so one long turn can pass the limit and reach the compaction. An error of the check ends the turn as without the check.

**The handoff row** shows the limit and the context now, with the same limit, role check and token count as the check. In Pi, it is below the goal row, at the right above the editor. It appears only in a coordinator terminal of the Herdr app with a valid limit file, and not in the acceptance turn of a handoff.

| Row | When |
| --- | --- |
| `handoff at 315k` | Before the count is known, for example in a new session or after a compaction |
| `handoff 231k / 315k` | Below the limit. It is dim below 90% of the limit and has the warning color from there. |
| `handoff due 318k / 315k` | At or above the limit |

A limit that is no multiple of 1000 shows exact numbers. Pi updates the count after each reply and reads the limit and the role every 30 seconds and at each turn end.

<!-- edition:full -->
**In Claude Code and `agy`** (full edition only), `goal-carry.mjs` does the same check.

- The size is the input, cache read and cache creation of the last model reply of the session itself, without subagents.
- In Claude Code, no order comes while a question has no answer or `handoff.py` runs in the background. The dialog reminder does not come while the message comes or the handoff runs: the questions go into the handoff file. After a refused handoff, the reminder comes again.
- `agy -p` runs get no message and no hold.
- The handoff row is in [the Claude Code panel](../../packages/tenantext/docs/claude-code.md#claude-code-panel) above the prompt and in the status line of `agy`, which is below the input. The `agy` row reads the last 8 MiB of the transcript and the `Stop` check reads all of it, so in a very long transcript the row can show only the limit.
<!-- /edition:full -->

## DUMMIES

The `dummies` skill is installed with the kit and is off by default. With it on, each new coordinator session uses its report form.

### Turn DUMMIES on

Before an upgrade of a profile with the old MCP adapter, follow [Review the servers first](#review-the-servers-first). At an install or upgrade, use `install.sh --dummies`, or answer yes to its question. This turns it on for the profile. After the profile step, the installer runs the script of the skill, which you can also run yourself:

```sh
PI_CODING_AGENT_DIR=<profile> python3 <clone>/packages/tenantext/skills/coordinator-skills/dummies/scripts/state.py on --harness pi --autostart
```

It changes two files. A repeat install finds the block and changes neither file.

- **The state file** `~/.config/dummies-skill/state.json` (in `XDG_CONFIG_HOME` when it is set) records on or off for each harness. Every Pi profile of the user shares it.
- **The autostart block** is a marked block in the instruction file of the profile: the first that exists of `AGENTS.override.md`, `AGENTS.md`, `AGENTS.MD`, `CLAUDE.md` and `CLAUDE.MD`, in the order of `state.py`. When none exists, the script creates `AGENTS.md`. It appends the block when the file has no block. Each new coordinator session reads the block and starts the report form.

The installer does not change the Claude Code state or `~/.claude/CLAUDE.md`. For Claude Code, run `state.py on --harness claude --autostart`. <!-- edition:full-line -->

### See the state

- The completion report of the installer shows the line of `state.py status` and the file that got the block.
- The inventory and the installer screen show DUMMIES on for a profile only when the profile has the block and the state file says on for Pi. A profile without the block shows off, also when the switch is on for Pi. After the screen, a profile with DUMMIES on gets no DUMMIES question.

### Turn DUMMIES or its log off

The installer never turns DUMMIES off. `off` works for Pi as a whole: it turns Pi off for every profile and removes the block from every profile that got one. Run the same script with `off --harness pi`.

To keep the reports and turn off only the entry in the session log `.local/DUMMIES.md`, for each harness, run `state.py log off`. `log on` (the default) turns it on again.

## The Tenantext path

The Tenantext path is the components of `packages/tenantext`, with or without the gateway route.

| Item | Requirement | Source |
| --- | --- | --- |
| Pi | `<pin>`. Each component keeps the gap `pi_line_unqualified`. | `config/manifest.json`, `packages/tenantext/README.md` |
| Node | The `engines` range of the package | `packages/tenantext/package.json`; the kit range is `runtime.nodeRange` in `config/manifest.json` |
| Source | `packages/tenantext` in the kit clone | [in-tree packages](../packages.md) |
| Gateway | `TENANTEXT_LITELLM_BASE_URL` with the `/v1` URL and `TENANTEXT_LITELLM_API_KEY`, exported in the shell that starts Pi | [the first start](../../INSTALL.md#first-start) |

Pi keeps its terminal interface and loads each Tenantext component as a normal extension or skill through one `packages` entry of the profile settings, with no wrapper program and no copy.

With both gateway names set, the `codex-accounts` extension registers the provider `litellm-codex`; `packages/tenantext/docs/codex-routing.md` names its models. Select one with `/model`. Not verified: a reply through a real gateway with a profile of this kit.

## Computer use

The `computer-use` module gives Pi native tools and a skill for the desktop on Linux. The tools read the AT-SPI accessibility tree, take screenshots and list windows. They also send clicks, keys and text to the desktop of the user. For macOS, see [computer use on macOS](#computer-use-on-macos).

Warning: screenshots and accessibility trees that a tool returns go into the conversation, and so to the model provider.

The module is agent-sh `computer-use-linux` 0.7.64, the npm package `@agent-sh/computer-use-linux`.

### Before you install computer-use

The module needs these things:

- Linux on x64 or arm64. The `package.json` of the package sets `os` to `linux`, so npm refuses another platform, and `install.sh` stops before its first write.
- A graphical session with the AT-SPI accessibility bridge, and [an input backend](#input-backends). The kit does not install these backends.
- Network access: the postinstall script `npm/install.js` downloads the release binaries of the same version from GitHub and checks each one against its published `.sha256` file.

### Install computer-use

1. Run `install.sh` with `computer-use` in the `--with` list (see [add a module](#add-a-module)), or the `computer-use` line of [the modules with pi install](../../INSTALL.md#modules-with-pi-install). Both use the exact version, so `pi update --extensions` does not move it.
2. Type `/reload` in the Pi session. Pi loads the loader tool `computer_use_linux_tools`.
3. Run `/tenantext-doctor`. It reports the installed version against the kit pin, the binary, and the blockers and warnings of the doctor of the package. It changes no desktop setting.

   Or ask the agent to load and call the doctor tool: `computer_use_linux_tools({ tools: ["doctor"] })`, then `computer_use_linux_doctor({})`. The `readiness` block of the reply names each blocker.

The setup tools of the package can turn on AT-SPI and install a GNOME Shell extension. They change the desktop settings of the user.

**When the binary is missing**, the extension looks for `COMPUTER_USE_LINUX_BIN`, then for `computer-use-linux` on `PATH` (source: the Pi setup reference of the package skill). To get the binary again, remove the package from the profile, then do the `computer-use` line of [the modules with pi install](../../INSTALL.md#modules-with-pi-install) for the same profile. For the profile `main`:

```sh
"$HOME/.local/bin/main" remove npm:@agent-sh/computer-use-linux
```

For another profile, change the launcher path as [after the install](../../POST_INSTALL.md#after-the-install) says.

### Input backends

These facts are from the README and the release notes of the package, not run.

- **Keys.** When `ydotool` is absent and the session bus answers that it has no RemoteDesktop portal, as on wlroots compositors such as Sway, labwc, river or cage, `wtype` sends `press_key` chords since 0.7.36.
- **Pointer.** Since 0.7.47 a coordinate pointer action on Wayland needs `/dev/uinput` or the RemoteDesktop portal.
- **Scroll.** Since 0.7.48, targeted scrolling sends movement and wheel events through the same uinput device, without `ydotool`. `ydotool` remains an untargeted-scroll route.

<!-- edition:full -->
### Claude Code plugin

Full edition only. Claude Code uses the same package as a plugin. [The Claude Code guide](claude-code.md#the-computer-use-plugin) gives its install and its version.
<!-- /edition:full -->

### Herdr panes

Each new Pi pane of a profile with the module has the desktop tools.
Each new Claude Code pane with the plugin has them too. <!-- edition:full-line -->
The Herdr skill removes them from the read roles: `spawn.py` starts a `researcher`, `scout` or `reviewer` pane without them. A `coordinator` or `worker` pane keeps them. The screen content of a desktop tool goes to the model provider. [Start an agent](../../packages/tenantext/skills/herdr/SPAWN.md) gives the options and the way to keep the tools for one task.

### A new version

See [the computer-use version](../../UPDATE.md#the-computer-use-version). `pi update --extensions` does not move the exact spec of a profile line.

### Facts of the package versions

These are upstream source facts, not desktop test results.

Warning: `mcp --listen` exposes desktop tools over plain HTTP. The kit does not enable it: the Pi extension starts stdio MCP, not HTTP.

- **The HTTP listener** (optional, since 0.7.50) requires a bearer token, checks `Host`, rejects `Origin`, and refuses shell-enabled mode. It needs TLS before it crosses a trust boundary.
- **Snapshots.** Since 0.7.48, tree results include `snapshot_id`. Pass it with tree-based actions and `get_tree_page` to reject a replaced snapshot before input. Without it, indices refer to the latest tree. Full capture-space coordinates and direct AT-SPI identifiers do not use this check.
- **Batches.** Version 0.7.62 adds the default tool `run_batch`, which runs up to 100 desktop tool calls in one call and cannot call `run_shell` or `js`.
- **The `js` REPL.** Version 0.7.62 adds it as an opt-in on stdio only. It runs JavaScript on the host as the user of the MCP server. It starts only with `COMPUTER_USE_LINUX_ENABLE_REPL=1` or `COMPUTER_USE_LINUX_REPL_ONLY=1`, and the kit sets neither.
- **Text by paste.** Version 0.7.64 adds `paste_fallback` to `type_text` on GNOME Wayland. It defaults to off. A clipboard paste confirms dispatch, not the contents of the field.

What else changed, by version:

| Version | Change |
| --- | --- |
| 0.7.51 against 0.7.49 | The verified npm tarballs leave the installer, extension loader, MCP client bundle and tool schemas unchanged. |
| 0.7.50 | Updates `rustix` to 1.1.6. |
| 0.7.51 | Fixes AT-SPI application ownership, unmatched-pid scoping and background-action readback. |
| 0.7.59 | Keeps the same default tool names and installer. Adds background pointer input on KDE Plasma. |
| 0.7.62 against 0.7.59 | Keeps the installer. Adds the tree options `tree_detail` and `max_tree_bytes`. |

Not verified: a tool on a desktop. The qualification of the kit installs the pinned spec without its install script and loads the extension and the skill in a profile of `install.sh`.

## Computer use on macOS

The module `computer-use-macos` gives Pi eleven tools for the desktop and a browser on a Mac. It pins `@injaneity/pi-computer-use@0.5.1` (MIT): one Pi extension, no skill, and a Swift helper app.
It has no Claude Code plugin. <!-- edition:full-line -->

Warning: Screenshots, interface text, typed text and browser results can reach the model provider.

Warning: The extension registers all eleven tools without per-action confirmation. Browser tools can open pages and run JavaScript.

Warning: Setup can replace the entire helper app at its destination. Check `PI_COMPUTER_USE_HELPER_APP_PATH` before installation or startup.

### Install computer-use-macos

Before you start:

- You need macOS 14 or later on Apple silicon or Intel. The kit refuses this module on Linux.
- The name in `--with` approves desktop control. `--with all` does not select this module. Interactive selection asks first.
- Check each project where you start Pi for `.pi/computer-use.json`, and your shell for the variables in [settings and tools](#settings-and-tools): both override the settings of the profile. The helper app and its grants serve every profile of the Mac.
- For observation only, use the command of [Start Pi for observation only](#start-pi-for-observation-only) at step 2 and at each later start.
- If the profile has the old package `@amaster.ai/pi-computer-use`, do steps 1 to 5 of [replace the macOS desktop package](../../UPDATE.md#replace-the-macos-desktop-package) in place of step 1 below, then go on here with step 2.

1. Run `install.sh` in zsh with `computer-use-macos` in the `--with` list; see [add a module](#add-a-module).
2. Start Pi in a graphical session when you are ready for the permission prompts.
3. Check the app identity before granting Accessibility and Screen Recording in System Settings under Privacy & Security. The intended app is `pi-computer-use.app` (`com.injaneity.pi-computer-use`), not your terminal.
4. Choose Recheck after changing the grants. This restarts the helper.
5. Type `/computer-use` to check the effective settings and their sources.
6. Run `/tenantext-doctor` to check the package version, helper file and profile settings. The doctor itself never starts the helper or checks grants.

### Helper and grants

The npm `postinstall` script installs and registers a prebuilt, signed `pi-computer-use.app`. A normal install does not compile or start the helper and requests no macOS grant.

- **Place.** The default is `~/Applications/pi-computer-use.app`. Setup reuses an existing `/Applications/pi-computer-use.app` if it can write to `/Applications`. `PI_COMPUTER_USE_HELPER_APP_PATH` overrides both paths. The installer accepts only an absolute path ending in `pi-computer-use.app`.
- **Signature.** Setup checks a changed bundle with `codesign` before copying it. The bundled certificate is self-signed. A setup failure can leave npm reporting success.
- **Start.** The extension checks the helper at startup and after `/reload` in Pi's terminal interface and remote procedure call (RPC) mode. An RPC client can start Pi without a terminal. In both modes, the extension can retry setup, start the helper and request grants **before the first tool call**. Print and JSON modes skip the startup check. In every mode, tool calls check readiness and can retry setup or start the helper.
- **End.** The helper uses a local socket. It can continue running after Pi exits. A removal of the module leaves the app and its grants in place.

### Settings and tools

The installer sets missing or invalid `browser_use` and `headless` values in `<profile>/extensions/pi-computer-use.json`. It keeps valid values and uses the nested `computer_use` object if present. It backs up the file before changing it.

```json
{
  "browser_use": false,
  "headless": true
}
```

- `browser_use: false` limits access to known native browser windows. It does not disable the managed browser tools.
- `headless: true` blocks retries in the foreground and hides the helper's cursor overlay. The helper can still send key presses and mouse clicks directly to the target app. It still checks the grants.
- Upstream defaults are `browser_use: true`, `headless: false`, `cursor_overlay: true` and `managed_browser: "chrome"`. The other browser choice is `"helium"`.
- The project file `.pi/computer-use.json` overrides the profile. The environment variables `PI_COMPUTER_USE_BROWSER_USE`, `PI_COMPUTER_USE_HEADLESS`, `PI_COMPUTER_USE_CURSOR_OVERLAY` and `PI_COMPUTER_USE_MANAGED_BROWSER` override both. The extension can ignore an invalid file and use upstream defaults.

| Purpose | Tools |
| --- | --- |
| Find windows and inspect controls | `find_roots`, `observe_ui`, `search_ui`, `expand_ui`, `inspect_ui` |
| Read text, act and wait | `read_text`, `act_ui`, `wait_for` |
| Control a browser | `launch_browser`, `navigate_browser`, `evaluate_browser` |

### Start Pi for observation only

Neither `browser_use` nor `headless` disables a tool. For observation only with this extension, exclude `act_ui` and the three browser tools when you start Pi. Excluding tools does not stop the startup check or restrict other Pi tools. Keep all exclusions in one list: a later `--exclude-tools` replaces the earlier list. For the profile `main`:

```sh
"$HOME/.local/bin/main" --exclude-tools act_ui,launch_browser,navigate_browser,evaluate_browser
```

For another profile, change the launcher path as [after the install](../../POST_INSTALL.md#after-the-install) says.

### Herdr panes on macOS

[Herdr](#herdr-panes) excludes all eleven tool names from read roles on macOS. This does not disable the session startup hook.

### A new version on macOS

See [the computer-use version](../../UPDATE.md#the-computer-use-version) for the kit pin and each Pi profile.

### Open gaps

- No telemetry sender was found in the reviewed setup, extension or Swift source. Not verified: runtime network traffic or whether the binary matches that source.
- If the prebuilt files are missing, setup can fetch checksums and an app archive from GitHub. A local signing fallback can add a certificate to the login Keychain.
- Browser control uses local HTTP and WebSockets through the Chrome DevTools Protocol. `launch_browser` starts a browser with a temporary profile. `PI_COMPUTER_USE_CDP_PORT` can connect Pi to an existing browser. Browser requests can reach the network.
- Checked on a Mac with version 0.5.1: the installation, a valid self-signed signature (`codesign --verify`) and the loading of the extension with its eleven tools in Pi. `spctl` rejects the self-signed app.
- Not verified on a Mac: a start of the helper, grants, input, screenshots, display scope and desktop control over SSH.

## MCP with codemode

Pi has a built-in Model Context Protocol (MCP) client. It reads `<profile>/mcp.json` and connects to enabled servers at session start. The `codemode` tool lets the model write scripts that call tools. By default, Pi exposes server tools to these scripts without listing each tool in the prompt.

You do not need this module for `okknow` or `aws-core`: each adds its own server to `mcp.json` with `codemode` exposure. `--with all` includes `mcp-codemode`.

With the module `agy` too (full edition only), `agy` gets a codemode server of the kit for the servers of `<profile>/mcp.json`; see [codemode in agy](agy.md#codemode-in-agy). <!-- edition:full-line -->

### Install mcp-codemode

Choose one of the two commands. Run it in the clone. The name `codemode` is an example.

Warning: with `--shell bash` or `--shell zsh`, each command also makes its profile the default for `pi`. To keep your default, use `--shell none`; start a new profile then [with the raw Pi executable](../../POST_INSTALL.md#after-the-install).

- **For a new profile.** See [add a second profile](../../POST_INSTALL.md#add-a-second-profile).

  ```sh
  ./install.sh --new codemode --shell bash --with mcp-codemode --yes
  ```

- **For an existing profile.** First add the AWS rows that you want to keep to `--with`. With the old MCP adapter, follow [Review the servers first](#review-the-servers-first) before this command.

  ```sh
  ./install.sh --upgrade codemode --shell bash --with mcp-codemode
  ```

The module installs no package. It removes `-builtin:mcp` and `-builtin:codemode` from `extensions` and adds `+codemode` to `defaultTools`. So `codemode` is active even without a server.

To check the servers, run this command with [the launcher of your profile](../../POST_INSTALL.md#after-the-install). It connects to each enabled server, so it starts the local ones, and it reports each invalid entry:

```sh
"$HOME/.local/bin/codemode" mcp list
```

To hide the other tools from the model, so that it reaches them only through scripts, set `codemode.mode` in `<profile>/settings.json`. The value `only` also hides `read`, `bash`, `edit` and `write`:

```json
{
  "codemode": { "mode": "only" }
}
```

### The switch of an adapter profile

**Rule: before every upgrade of a profile that still has the old MCP adapter, follow [Review the servers first](#review-the-servers-first)**, whatever `--with` names. The profile has the adapter when its `settings.json` names `pi-mcp-adapter`, or when it has `mcp-adapter.json` and no `mcp.json`.

Every upgrade checks for the adapter. The installer runs `scripts/mcp_to_native.py --profile <profile>` if the profile selects the package or has only the old server file. It checks the conversion before approval. A refusal stops the upgrade without changing the profile.

Warning: If `mcp-adapter.json` is missing, the upgrade still removes the adapter. It cannot convert servers from other files.

Warning: The switch leaves two kinds of unsafe server enabled, and Pi connects to them at the next session start. A stdio server with `inheritEnv: false` then gets the environment of Pi, with its secrets. A value in `env` or `headers` that starts with `!!` runs as a shell command.

#### Review the servers first

Run the commands in the clone, with the folder of the profile that you will upgrade:

1. Print the plan. This changes nothing:

   ```sh
   python3 scripts/mcp_to_native.py --profile "$HOME/.pi/profiles/codemode" --dry-run
   ```

2. For each line `dropped inheritEnv false` or `a leading !! runs a shell command in Pi`, repair the server in `mcp-adapter.json`, or set `"disabled": true` there. Then print the plan again: a disabled server shows `enabled: false`. For the other lines, see [Read the printed lines](#read-the-printed-lines).
3. Go back to the step that sent you here: it runs the upgrade. Only to switch without an upgrade, run this:

   ```sh
   python3 scripts/mcp_to_native.py --profile "$HOME/.pi/profiles/codemode"
   ```

#### What the switch does

1. It saves `mcp-adapter.json`, `settings.json`, `mcp.json`, `mcp-onboarding.json` and `kit-aws.json` as they are to a new folder `<profile>/backups/mcp-native-<UTC time>/`. A second run in the same second adds a suffix such as `-02`. The folder has mode 0700 and each file mode 0600. `backup.json` names the SHA-256 of each file, or `absent`, and the SHA-256 of the new `mcp.json`.
2. It writes `<profile>/mcp.json` with mode 0600. Each server gets `"exposure": "codemode"`; `directTools` and other tool overrides are dropped. Each tool of `excludeTools` gets `"hidden"` in `toolExposure`, so no script can call it.
3. It removes the adapter package from the settings and enables built-in MCP with codemode. Other settings keep their values.

`oauth.clientId`, `clientSecret`, `scope` and `clientName` stay. `oauth.redirectUri` becomes `callbackUrl` when it is an HTTP address on the local machine.

`-builtin:mcp` is in the backup: the adapter writes it only once for each adapter version (`mcp-onboarding.json`), so the restore puts both back.

**The npm files of the adapter.** An upgrade runs `pi install` for each selected npm module. It then checks for `pi-mcp-adapter` files that an earlier switch left in `<profile>/npm/`. Before removal, it backs up the adapter files in `<profile>/backups/mcp-npm-<suffix>/`. Cleanup requires a version 2 or 3 `package-lock.json` or `npm-shrinkwrap.json` in that folder. The installer skips cleanup, and explains each skip, in these cases:

- The lock is missing, the adapter is an npm alias or package names disagree.
- Another entry lists the adapter.

#### When the script refuses

It then changes no file:

- `mcp.json` exists and does not hold the bytes that the last switch of the tool wrote. A hand edit after the switch counts, so a second switch never overwrites it. Move the file aside, or keep the adapter profile.
- A file of the switch is a symlink.
- A required server would be lost. The okknow entry of the kit and the kit aws-mcp entry of `kit-aws.json` are required. `--require <name>` adds a server; repeat it for more. Repair the entry, or keep the adapter profile.

#### Read the printed lines

They name fields, never values:

- `dropped lifecycle`, `idleTimeout`, `toolPrefix`: Pi connects to each enabled server at session start, keeps it for the session, and names each tool `mcp__<server>__<tool>`.
- `disabled in the adapter file`: the server gets `"enabled": false`.
- `not safe in codemode` with a reason: the server gets `"enabled": false` and no direct tool. A login of the adapter does not transfer. The server needs one of these:
  - `requestHeadersCommand`, `socket` or `caFile`.
  - A sign-in field with no native equal: `auth`, `bearerToken`, `bearerTokenEnv`, `bearerTokenStore`, `oauth.grantType`, `clientMetadataUrl`, `authorizationParams` or `clientUri`.
  - A tool limit with no native equal: `approveTools`, `includeTools`, or an `excludeTools` entry that is not a tool name or a `*` pattern.
  - A `type` that Pi does not support, such as `sse`.
- `warning: dropped inheritEnv false`: Pi has no field that keeps its own environment from a stdio server. The server stays enabled. Set `"enabled": false` before Pi starts, unless the server may see that environment.
- `a leading !! runs a shell command in Pi`: the server stays enabled too. Repair the value before Pi starts.

After this review, check the servers with the `mcp list` command of [install mcp-codemode](#install-mcp-codemode).

**To turn on a server with `"enabled": false`**, first repair it in `<profile>/mcp.json`: after the switch, Pi reads only that file. Then set `"enabled": true` there, or enable it in `/mcp` in a Pi session. After a hand edit, the tool refuses a second switch of the profile.

#### When the switch stops in the middle

The switch writes `mcp.json`, then `kit-aws.json`, then `settings.json`. When it stops between these writes, the adapter stays selected beside the new `mcp.json`. Run the same `--profile` command again, or the restore below: each one repairs the profile. A temporary file `.<name>.mcp-native-<number>` can stay in the profile folder; move it aside.

### Go back to the adapter

The restore returns the state of the moment of the backup. Before you run it:

- A later change, for example a module that you installed after the switch, is not in the restored files. The tool keeps each current file that differs from its saved copy in the backup folder as `after-<name>` (mode 0600) before it puts the saved copy back, so nothing is lost. Copy a later change back from there by hand.
- The restore does not reinstall the adapter. The next upgrade converts the profile again, so follow [Review the servers first](#review-the-servers-first) before it.

Run it in the clone, with the backup folder that the switch printed:

```sh
python3 scripts/mcp_to_native.py --restore "$HOME/.pi/profiles/codemode/backups/mcp-native-<UTC time>"
```

It puts back each saved file with its old bytes and mode: the adapter file, the settings with the adapter package and `-builtin:mcp`, `mcp-onboarding.json` and `kit-aws.json`. A file that was `absent`, for example the new `mcp.json`, moves into the backup folder as `after-mcp.json`; the tool deletes no file. The adapter then does not import it.

The tool refuses, and changes no file, when an `after-<name>` file exists already. It also refuses a folder that it restored before, or a saved file whose SHA-256 differs from `backup.json`.

### Copy the servers only

This command copies the servers of one adapter file into a new file, with no backup and no settings change. It refuses a target that exists. Close Pi in the target profile, and review the printed lines as for the switch before you start it again:

```sh
python3 scripts/mcp_to_native.py --from "$HOME/.pi/profiles/main/mcp-adapter.json" --to "$HOME/.pi/profiles/codemode/mcp.json"
```

### Values that Pi reads in another way

| Form | Adapter | Pi |
| --- | --- | --- |
| `${NAME}` in `env` or `headers` | The value, or empty when `NAME` is not set | The value; the server does not connect when `NAME` is empty or not set |
| `!command` as a whole value | The trimmed output | The same |
| `${NAME:-text}` | The value, or `text` | Plain text, not expanded |
| `$env:NAME`, `{env:NAME}` | The value | Not expanded in the same way; write `${NAME}` |
| `$NAME`, `$$`, `$!` | Plain text | The value of `NAME`, `$`, `!` |
| `!!text` | The plain text `!text` | A shell command; do not use it |
| A variable in `command`, `args`, `url` or `cwd` | Expanded | Not expanded; only a leading `~/` is expanded in `command`, `args` and `cwd` |

### Compare the two profiles

1. Choose one prompt that needs an MCP tool and only reads, because it runs two times, and one model. The profiles must have the same servers.
2. Run the prompt once in each profile, each time in a new session.
3. Export each session with `/export` to an HTML file, then compare the tool count. The export has the block System Prompt and, beside it, the list Available Tools.
4. Compare the input tokens of the first turn and of the full session.
5. Compare the results.

### Remove mcp-codemode

The module is only settings, so no command removes it. For a profile that had the adapter, see [Go back to the adapter](#go-back-to-the-adapter). Else edit `<profile>/settings.json`. Undo only what the install changed: compare with the `settings.json.backup-*` from before it, when there is one.

1. Delete `codemode.mode` when you set it: `only` keeps the other tools hidden.
2. Look at `defaultTools`. When the backup has `+codemode` or `codemode` there, change nothing. Else:
   - When it is exactly `["+codemode"]`, delete the whole key. Warning: an empty list `[]` turns off `read`, `bash`, `edit` and `write`.
   - Else delete only the entry `+codemode` or `codemode`.
3. Look at `extensions` in the backup. When it has `-builtin:codemode`, put that entry back. Put `-builtin:mcp` back only when you want no server at all: it also stops `okknow` and `aws-mcp`. A new profile has no such backup, and nothing to put back.
4. An enabled server with `codemode` exposure in `<profile>/mcp.json` still turns `codemode` on. `"autoEnableCodemode": false` beside `mcpServers` there stops only this automatic activation. To keep the model away from a server, set `"enabled": false` in its entry: Pi then does not connect to it. A trusted project can override both values.
5. Quit Pi and start it again: `/reload` does not turn off a tool that you removed from `defaultTools`.

`agy` keeps its own codemode server; see [what the installer writes for codemode](agy.md#what-the-installer-writes-for-codemode) for the run that removes it. With the old MCP adapter, first follow [Review the servers first](#review-the-servers-first). <!-- edition:full-line -->
A later run with `mcp-codemode` or `--with all` adds the settings again.

## okknow

The `okknow` module is the skill `okknow` and its CLI `scripts/okknow` for your OpenKnowledge (OK) server. The kit installs no OK server. Its package is `packages/okknow`.

When it is present, these skills use it: `research`, `to-spec`, `to-tickets`, `wayfinder`, `retro` and `catch-up`. Without it, each skips the OpenKnowledge step.

### Before you install okknow

- Know the origin of your OK server: `https://<host>[:port]`, or `http://127.0.0.1:<port>` for a server on the same computer. For an install without a terminal, set it in `OKKNOW_ORIGIN`.
- Keep `OPENKNOWLEDGE_USERNAME` and `OPENKNOWLEDGE_PASSWORD` in the environment of the shell that starts the agent, for example in its startup file or from a password manager. The CLI reads them at run time. The kit writes no credential.

### Install okknow

With `okknow` in `--with`, the installer does this:

1. It adds the package and links `~/.local/bin/okknow` as in [What the install of a module writes](#what-the-install-of-a-module-writes).
   It also links the skill to `~/.claude/skills/okknow`. <!-- edition:full-line -->
2. It sets the origin:
   - With `OKKNOW_ORIGIN` set, it runs `okknow setup --origin "$OKKNOW_ORIGIN" --yes`. That run sends no credential (the installer does not pass `--probe-auth`) and keeps every key of an existing config. When the config has a different origin, the installer stops before its first write; run `okknow setup --origin <url> --yes --replace-origin` to replace it.
   - When a user config exists and `OKKNOW_ORIGIN` is not set, it keeps that config.
   - Else it runs [the setup wizard](#the-okknow-setup-wizard) in the terminal. Without a terminal, `OKKNOW_ORIGIN` or a config, it stops before its first write.

   The plan of the installer prints the origin.
3. It adds the server `okknow` to `<profile>/mcp.json`. Pi runs `!<home>/.local/bin/okknow auth-header` for the `Authorization` header when it connects. An existing `okknow` entry with another header stays.

Claude Code MCP is a separate step; [the okknow details](../../packages/okknow/skills/okknow/references/details.md#install-with-the-kit) give the `claude mcp add-json` line with a header helper. <!-- edition:full-line -->

### The okknow setup wizard

`okknow setup` asks for the origin and probes it without credentials. It sends your credentials for a check only after you say yes to its question, and it asks before it writes `~/.config/okknow/config.json` (mode 0600). It keeps every other key of an existing config. A failed probe does not stop the write; run `okknow doctor` later.

With `--yes`, it sends the credentials only with `--probe-auth`, and it refuses an origin that differs from the saved origin unless `--replace-origin` is given. `okknow setup --check` prints the state of the saved origin in words and sends no credential. See [the setup steps](../../packages/okknow/skills/okknow/references/details.md#setup).

The CLI talks only to the configured origin. It refuses redirects and another origin from `--origin`, `OKKNOW_ORIGIN` or `OPENKNOWLEDGE_ORIGIN`, and ignores proxy variables. With no origin configured, each command exits 4 before any request.

Only on the computer that runs the OK server, also run `okknow setup --volume <dir>` with the content directory of the server; see [the server host](../../packages/okknow/skills/okknow/references/details.md#server-host).

### Remove okknow

1. Delete the `packages/okknow` entry from the `packages` list of `<profile>/settings.json`.
2. Delete the `okknow` entry of `<profile>/mcp.json`.
3. Only when no other profile uses okknow: delete the link `~/.local/bin/okknow` when `readlink` shows a target in the clone; see [Remove a module](#remove-a-module).
   Do the same with `~/.claude/skills/okknow`. <!-- edition:full-line -->

## servr

The `servr` module is two tools in the package `packages/servr`:

- **servr**: a small web server on `127.0.0.1` with a root page, the artifactr page `/artifactr` of the stored pages and the Walkr page `/walkr`. It has the skill `servr`, the CLI `scripts/servr` and the command `/servr`.
- **artifactr**: the store. An agent stores an HTML or Markdown file with `artifactr upload <file>` and gives the user the view link. It has the skill `artifactr` and the CLI `scripts/artifactr`.

Its manifest status is `unverified`; the manifest gaps name the open facts. See [the package README](../../packages/servr/README.md) for the store, the routes and the exit codes.

### Before you install servr

- The Python server and CLIs use Python 3 and its standard library only.
- The optional app front end, a static SvelteKit app (`packages/servr/app/`), needs Node 24 and `npm` when it is built. It is built by `servr build` and enabled per section by `appPages`.
- `artifactr upload` needs [Betterleaks](../secret-handling.md#install-betterleaks) for its secret scan.

A host with an install of an earlier kit version runs `servr migrate` one time after the update: see [the servr rename](../../UPDATE.md#the-servr-rename). Read it before that update, because its first step comes before the pull.

### Install servr

With `servr` in `--with`, the installer writes no configuration and starts no server:

1. It adds the package and links `~/.local/bin/servr` and `~/.local/bin/artifactr` as in [What the install of a module writes](#what-the-install-of-a-module-writes). Pi then loads the skills and the prompt `/servr`.
   It also links the skills `servr` and `artifactr` into `~/.claude/skills`. <!-- edition:full-line -->
2. When Node 24 and `npm` are available, it runs `servr build --if-needed` to build the optional app front end into `~/.local/share/tenant-servr/app/`. Without them, it prints one line and keeps the classic pages.

### Store and show a page

An upload needs no running server. The browser needs a servr admin session to show the page. Keep the view link private.

Warning: `artifactr delete` has no undo. With a saved remote store, `upload`, `thumb`, `list`, `archive`, `restore`, `delete` and `open` work on that computer, HOST, and an upload sends the file there. `artifactr doctor` then prints `remote: HOST`. To use the store of this computer, put `--here` first, for example `artifactr --here delete <slug>`.

| Command | What it does |
| --- | --- |
| `artifactr upload <file>` | Runs the secret scanner of the kit (`scripts/scan.sh --level warn tree`) on the file first. A finding stops the upload. Then it writes the file into the store `~/.local/share/tenant-artifactr/store/`. |
| `artifactr upload <file> --replace <slug>` | Replaces the stored file under the same slug, so the link stays. The old file is gone. |
| `artifactr delete <slug> [<slug> ...]` | Deletes the named artifacts for good. `artifactr archive` keeps them. |
| `artifactr open [slug]` | Prints the URL of the index page `/artifactr` or of the viewer page of one artifact. For a store on this computer, in a Herdr pane (`HERDR_ENV=1`) with the Sheprd command, it also runs `sheprd browser open <url>`. No setting turns this call on or off. The kit no longer tests Sheprd. `artifactr open` starts no other browser. |
| `artifactr retention <days>` | On this computer only: makes the server delete each artifact, also an archived one, whose last upload or replace is older than that number of days. A running server starts within one hour. `artifactr retention none` keeps all. With no setting, the server deletes nothing. |

The view link is the viewer page `/v/<slug>`. Its bar shows the facts of the artifact and links to the index. A sandboxed frame below it shows the artifact.

**A store on another computer.** `artifactr setup --remote HOST` saves a remote store that these commands reach over SSH, for example on the computer where you view the pages. An upload scans the file on this computer first, then stores it only on HOST, and the view link is valid there. The Compare sessions of Walkr go to HOST too. `artifactr setup --local` removes the setting. See [a remote store over SSH](../../packages/servr/README.md#a-remote-store-over-ssh).

### Local server

servr listens on `127.0.0.1:6790` and accepts only loopback requests.

| In a shell | In an agent session | What it does |
| --- | --- | --- |
| `servr start` | `/servr start` | Starts the server. See [the login](#the-login-of-servr) for the first start. |
| `servr status` | `/servr status` | Prints `running` or `stopped` and the URLs of the pages. `servr --json status` prints the same facts as one JSON object (see [the package README](../../packages/servr/README.md#the-server)). |
| `servr off` or `servr stop` | `/servr off` | Stops this server and also the live Walkr server of this clone, on Linux and on macOS. Without proof it sends no signal and prints the next command. The saved Compare sessions stay. |
| `servr off --keep-walkr` | | Stops this server and leaves the live Walkr server running. |
| `servr setup --port N` | | Sets another port. |
| `servr walkr-url [SESSION-ID]` | `/servr walkr` | Prints the private address of [the Walkr page](#the-walkr-page-on-servr). |
| `servr events` | | Prints the messages of [the live channel](#files-and-channels-of-servr). |

The output of `start` has these lines:

- `root:` with the URL of the root page `/`, which links to `/artifactr`, `/walkr`, `/memory/`, `/travelr` and `/configuratr`.
  In the full edition, the root page also links to `/chat`. <!-- edition:full-line -->
- `memory:`, with the `memory` module: the section [Memory](#memory).
- `walkr:`, when Walkr is installed: the Walkr page `/walkr`.
- `chat:`, with the bridge of [Chatr](#chatr): the section Chatr. <!-- edition:full-line -->
- The last line: the URL of the index page `/artifactr`.

**From another computer**, use a port forward that you authorized, for example `ssh -L 6790:127.0.0.1:6790 <user>@<server-computer>`, then open `http://127.0.0.1:6790/artifactr`. The kit sets up no proxy and opens no port.

#### The login of servr

The pages need a login: the user `admin` and a key. The first `servr start` makes the key and writes it into the password system of the computer: the Keychain on macOS, else Bitwarden with an unlocked session, else Vault with `VAULT_ADDR` and a working token. With no usable store, `start` exits with code 6, names the fix and starts no server.

- **Choose the store** before the first start: `servr setup --key-store keychain|bitwarden|vault|file`. `file` is a file of mode 0600 for a computer with no password system.
- **Find the key**: `servr login status` names the store and the item, never the key.
- **Make a new key**: `servr login rotate`, or `/servr rotate` in an agent session. It ends each browser session.

A session lasts 7 days after its last request; the cookie name holds the port. For the files of the login and the routes outside it, see [the login](../../packages/servr/README.md#the-login).

#### The pages of servr

- **The band.** Each page shows the same band with the links of the sections in two groups (Live with Artifactr and Walkr, then Preview with Configuratr, Travelr and Memory) and the theme choice.
  In the full edition, the Live group also has Chatr. <!-- edition:full-line -->
- **The index `/artifactr`** is a table of pages outside the archive with the type, the repo, and the date and time of the upload. Search and sorting cover the whole list. The index and the viewer show a new or changed artifact without a reload.
- **Pictures.** With Bubblewrap and system PyQt6 on Fedora, the index shows a picture of each version, else the file type; see [the store](../../packages/servr/README.md#the-store).
- **Themes.** The pages have the eleven themes of Walkr, with Torch Light by default. One choice holds for each section, also for Walkr. A stored HTML artifact keeps its own colors. See [the look](../../packages/servr/README.md#the-look).
- **Configuratr** reads the kit of this server and the profile that `~/.local/bin/pi` starts, which is the last profile that `install.sh` set up. Without that launcher, it reads the profile of `PI_CODING_AGENT_DIR` of the server, else `~/.pi/profiles/tenant-pi`. The key `configuratr.profile` of the servr config `~/.config/tenant-servr/config.json` sets another profile: `{"configuratr": {"profile": "<absolute path>"}}`.

The operations footer of Pi shows the state of the server in one row below the OpenKnowledge row. See [servr row](../../packages/tenantext/docs/ops-footer.md#servr-row).

<!-- edition:full -->
#### Chatr

Full edition only. The section Chatr (`/chat`) lists the Herdr terminals that run an agent and links to the live chat of each terminal with a possible chat.

It needs the program `herdr-chat-bridge` on the `PATH` of the server; `scripts/mods-local install --with-chat-bridge` of the Herdr app writes it to `~/.local/bin`. Without the bridge, the page says that it is not installed, and each other section works as before. This kit does not distribute the bridge. For where to get it, see [the Chatr section](../../packages/servr/README.md#the-chatr-section).
<!-- /edition:full -->

#### The Walkr page on servr

With Walkr installed, the server also passes the Walkr Compare page to the live Walkr server, so the page works on port 6790 and through a port forward.

- **In the browser**, use the link `Walkr` of the root page: `/walkr` redirects to the page and starts the live Walkr server first when none runs.
- **In a shell**, `servr walkr-url [SESSION-ID]` prints the private address of the page on the port of servr (6790 by default). The command starts the live Walkr server when none runs; it does not start servr.

The address is valid for one run of the live Walkr server, which ends after 45 minutes with no use. Then open `/walkr` again, or run `servr walkr-url`.

`/walkr` refuses a request that it cannot tie to you and to your Walkr server. See [the page /walkr](../../packages/servr/README.md#the-page-walkr) for each check, and [the Walkr pass](../../packages/servr/README.md#the-walkr-pass) for the routes and for the exit codes of `walkr-url`.

#### Files and channels of servr

- The server answers `GET` and `HEAD`, archive and restore writes, which change the archive status in the store, and the requests it passes to Walkr and Memory. `/d/<slug>` downloads the stored file of an artifact.
- It writes its state file `server.json` and its log `server.log` in `~/.local/state/tenant-servr`.
- **The live channel** is for a desktop app such as the Herdr app: `GET /events/v2`, an event stream with a token of the file `~/.local/state/tenant-servr/events-token` (mode 0600). No page in a browser can open it. For its messages, see [the contract](../../packages/servr/docs/events.md).

### Remove servr

1. Delete the `packages/servr` entry from the `packages` list of `<profile>/settings.json`.
2. Only when no other profile uses servr: run `servr off`, which also stops the live Walkr server. Then delete the links `~/.local/bin/servr` and `~/.local/bin/artifactr`, each one when `readlink` shows a target in the clone; see [Remove a module](#remove-a-module).
   Do the same with `~/.claude/skills/servr` and `~/.claude/skills/artifactr`. <!-- edition:full-line -->

The folders `tenant-servr` of the configuration and state homes and `tenant-artifactr` of the data home stay; they hold the stored pages and the settings.

### What was checked in servr

- Verified by hand in the web view of Sheprd on Linux, with Servo 0.8.0 and through an SSH port forward, before the Torch design and the previews on demand: the index, the viewer, the code colors and the gallery. A click on a link failed there while the web view still held a Ctrl key.
- A [local macOS trial](macos.md#local-server-and-walkr), with a file for the login key and no browser, checked Artifactr uploads, viewing, archive and restore.
- Not verified: the pages of now in the web view of Sheprd (the Torch design and its theme script, the paged index with stored pictures, and the frame of a Markdown view, whose address a script sets), which only a Chromium browser showed.
- Not verified: `/servr` in a live agent session, `artifactr open` in a Herdr pane with Sheprd on the same computer, the root page and the page `/walkr` in Sheprd, and Sheprd on macOS.

## heliumpublic

The `heliumpublic` module is one skill and one CLI (`scripts/heliumpublic`, Python 3.11+ standard library only) for a configured remote Helium browser seat over key-only SSH. Its package is `packages/heliumpublic`.
Pi, Claude Code and `agy` get the same skill file. <!-- edition:full-line -->

### Before you use heliumpublic

You provide the seat and the SSH key: the kit installs no seat, writes no config file and stores no SSH key.

All connection settings (`host`, `port`, `user`, `keyFile`, `knownHostsFile`, `cdpPort`, `piLauncher`) come from `~/.config/heliumpublic/config.json` (`$XDG_CONFIG_HOME/heliumpublic/config.json` when absolute, or `$HELIUMPUBLIC_CONFIG`) with `HELIUMPUBLIC_*` environment overrides. Without the config file and a required variable, the CLI starts no SSH call, names the missing path on stderr and exits 4. See [the package README](../../packages/heliumpublic/README.md) for the config schema and exit codes.

### Install heliumpublic

With `heliumpublic` in `--with`, the installer asks nothing. It adds the package and links `~/.local/bin/heliumpublic` as in [What the install of a module writes](#what-the-install-of-a-module-writes).
It also links the skill to `~/.claude/skills/heliumpublic`. <!-- edition:full-line -->

With the `agy` module too (full edition only), `scripts/kit_agy.py` links the skill into `~/.gemini/config/skills/heliumpublic` and adds rules for the five allowed command prefixes (`tab`, `get`, `snapshot`, `screenshot`, `open`) to `permissions.allow`. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file. `agy` asks before each other subcommand, for example a click, a fill, `eval` or `screen-task`. <!-- edition:full-line -->

### Use heliumpublic

Warning: A screenshot replaces an existing file at the output path.

| Form | What it does |
| --- | --- |
| `heliumpublic [--] <agent-browser arguments>` | Acts on the remote seat, not on this computer: runs `agent-browser --cdp <cdpPort> --idle-timeout 2h <arguments>` in the seat, prints its output and returns its exit code. After 2 h with no command, the session daemon exits; Helium and its tabs stay. |
| `heliumpublic screenshot [options] [selector] [local-path]` | Captures the page and copies the file back. |
| `heliumpublic screen-task "<prompt>"` | Runs `<piLauncher> -p "<prompt>"` in the seat, waits and prints the reply. |

- **The screenshot** goes only to `local-path`, or to a generated name in the current directory when you omit it. The command prints the local path (on stderr with `--json`).
- **One positional argument** is `local-path` only when it contains `/` or ends with `.png`, `.jpg`, `.jpeg` or `.webp`; otherwise it is `selector`.
- **Each form** uses one SSH call with strict host-key checking and shell-quoted remote arguments. See [the forms](../../packages/heliumpublic/README.md#forms) and [the SSH options](../../packages/heliumpublic/README.md#configuration).

### Remove heliumpublic

1. Delete the `packages/heliumpublic` entry from the `packages` list of `<profile>/settings.json`.
2. Only when no other profile uses heliumpublic: delete the link `~/.local/bin/heliumpublic` when `readlink` shows a target in the clone; see [Remove a module](#remove-a-module).
   Do the same with `~/.claude/skills/heliumpublic`. <!-- edition:full-line -->

Your config file `~/.config/heliumpublic/config.json` stays.

## confluence

The `confluence` module is one skill and one wrapper command, `confluence-kit` (Python 3, standard library only), for the `confluence` command of [confluence-cli](https://github.com/pchuri/confluence-cli) (MIT). The kit ships no code of confluence-cli and installs no copy of it. Its package is `packages/confluence`. See [the package README](../../packages/confluence/README.md) for the command lists and the exit codes.

Warning: the wrapper guards against mistakes; it is not a security boundary. An agent with a shell can set the write variable in its own command, or run `confluence` or `confluence-cli` itself. For a hard limit, give the session a Confluence account or API token that can only read.

Warning: the read commands `export`, `attachments --download`, `convert -o` and `edit -o` write local files where the caller names them, also over an existing file.

### Install confluence

1. Install the command: `npm install -g confluence-cli@2.31.6`. It needs Node.js 20 or later. The kit read the source of this version.
2. Give it your account. Set `CONFLUENCE_DOMAIN`, `CONFLUENCE_AUTH_TYPE`, `CONFLUENCE_EMAIL` and `CONFLUENCE_API_TOKEN` in your shell through your own credential flow, or run `confluence init` in a terminal. Keep the token out of the files of a repository.
3. Follow [Add a module](#add-a-module) with `confluence` in the `--with` list. `--with all` leaves the module out. The run asks nothing about it.
4. Start a new session.

The run adds the package and links `~/.local/bin/confluence-kit` as in [What the install of a module writes](#what-the-install-of-a-module-writes). The name `confluence` stays free for the command of confluence-cli. A run with `--with confluence` and a launcher refuses the profile names `confluence` and `confluence-kit` before its first write; do not give another profile one of these names.
It also links the skill to `~/.claude/skills/confluence`. <!-- edition:full-line -->
With the `agy` module too (full edition only), `agy` gets the skill link `~/.gemini/config/skills/confluence` and no allow rule: `agy` asks before each `confluence-kit` command. <!-- edition:full-line -->

### What the wrapper refuses

The wrapper is read-only by default. It starts `confluence` with `CONFLUENCE_READ_ONLY=true`. Before the start, it refuses these commands with exit 3:

- Each command that changes or deletes Confluence data.
- `api` with a method other than `GET` or `HEAD` or with a method-override header. The read-only mode of confluence-cli 2.31.6 lets it through.
- The setup commands `init`, `profile use`, `profile add`, `profile remove` and `install-skill`, which that mode lets through too. They stay refused with writes on: you run them as `confluence ...` yourself.

### Turn confluence writes on or off

Warning: with writes on, the wrapper also runs `delete`, `versions-purge` and the other delete commands. The skill tells the agent to ask you before each write and each delete; the wrapper does not check your reply.

Set `TENANT_CONFLUENCE_WRITES=1` in the environment of the session. The wrapper then passes each known command through, except the setup commands, and sets no read-only variable. Unset the variable to turn writes off again.

The skill tells the agent never to set that variable and never to call `confluence` directly.

### Remove confluence

1. Delete the `packages/confluence` entry from the `packages` list of `<profile>/settings.json`.
2. Only when no other profile uses confluence: delete `~/.local/bin/confluence-kit` when `readlink` shows a target in this clone. A file or a link of another program stays; see [Remove a module](#remove-a-module).
   Do the same with `~/.claude/skills/confluence`. <!-- edition:full-line -->
3. With `agy` (full edition only): delete the link `~/.gemini/config/skills/confluence` by the rule of step 2. The next install with `agy` and without `confluence` also removes it while it points into the clone. <!-- edition:full-line -->

The `confluence` command and its config stay.

## walkr

The `walkr` module has two modes, Compare (`walkr-compare`) and Feedback (`walkr-feedback`):

- **Compare** shows 2 to 4 full options side by side.
- **Feedback** renders smaller chunks of work: a component preview, a decision tree, or a grill-me session. In a grill-me session, Option 1 starts with a rich explanation and a small HTML overview, and Expand populates Options 2 and 3 on demand via a fast runner worker.

Its package is `packages/walkr`, the only copy of the Walkr source in the kit. [The package README](../../packages/walkr/README.md), [the Compare guide](../../packages/walkr/docs/compare.md) and [the Feedback guide](../../packages/walkr/docs/feedback.md) describe it.

### Before you install walkr

- The `node` command must be on the `PATH`. The commands themselves need no npm package.
- The setup writes skills to `~/.codex/skills` and `~/.agents/skills`, and makes `~/.codex` and `~/.agents` when they are absent.
  It also makes `~/.claude` and writes the skills to `~/.claude/skills`; Claude Code reads them there. On an account without `~/.claude` before the install, that run makes no Claude Code skill link of the kit. A later run of `install.sh` finds the directory and makes the links, as for each account with `~/.claude`. <!-- edition:full-line -->
- A skill folder of the same name with other files stops the setup. Only you decide whether to move it outside the skill roots.

### Install walkr

With `walkr` in `--with`, the installer does this:

1. It checks that the `node` command is on the `PATH`.
2. It links the three commands `walkr`, `walkr-compare` and `walkr-feedback` into `~/.local/bin`. The step replaces a link only when its target belongs to a package named `walkr` in `package.json`. It keeps each unidentified link or other file of these names, then ends with an error that names the file. A failed link creation also makes the install fail and skips the Walkr setup. The profile launcher adds `~/.local/bin` at the end of `PATH`.
3. It removes the links `walkr-core`, `walkr-double`, `walkr-coinflip` and `walkr-trainer` of an earlier install, each one only when its target belongs to a package named `walkr`. A file or a link of another owner with such a name stays.
4. It runs the setup of Walkr for your account. The setup writes the skills `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me`, and their prompts to `<profile>/prompts`. Each Pi prompt names its skill file in `~/.agents/skills`.
   - It prints one line for each written or removed file. A changed Walkr skill or prompt stops the setup; the line names the file.
   - It removes the skills and the prompts of the [retired modes](#retired-modes-of-walkr) that an earlier setup wrote and that are unchanged. A retired file that you changed stays, and the setup prints its path.
5. It builds the optional [app page](#the-app-page-of-compare) of Compare.

The setup writes the absolute path of this clone into each skill, so the package is not an entry of `settings.packages`. After you move the clone, install the module again from its new place, as in [add a module](#add-a-module).

`walkr setup --help` prints help without writing files.

### Use walkr

In Pi, type `/walkr` with a request, for example `/walkr compare cfn options` or `/walkr simplify ticket`. Each Compare workflow asks its questions before it prepares the options, with `ask_user_question` of the `questions` component.
In Claude Code, the same line loads the same skill, and the questions come with `AskUserQuestion`. <!-- edition:full-line -->

The Walkr server listens on `127.0.0.1`. It serves Compare and Feedback routes, the two theme files and a local health check (`/health`). With a remote store saved by `artifactr setup --remote HOST`, `walkr-compare` works on HOST; `walkr-compare --here` works on this computer.

- **With the `servr` module**, the page is also on the port of servr; see [the Walkr page on servr](#the-walkr-page-on-servr). When no address comes, `/walkr` is a text page that names `servr walkr-url`. `servr off` also stops the live Walkr server.
- **Without `servr`**, Walkr works on its own port, and nothing listens on port 6790.
- The kit no longer tests Sheprd. The optional Sheprd link is still in the code and is off by default: leave `WALKR_SHEPRD_CONNECT` unset, and open the page URL that the command prints in a browser. For an old setup, see [the Sheprd link](../../packages/walkr/docs/compare.md#sheprd-link-optional).

#### Open the page from another computer

Warning: with `HUMAN_REVIEW_BIND=0.0.0.0`, each device of your networks can reach the server over plain HTTP. On the direct Walkr port, an allowed host serves the shared page without the servr login. Keep the secret page URL private.

Read [the Compare limits](../../packages/walkr/docs/compare.md#limits) for `HUMAN_REVIEW_BIND` and `HUMAN_REVIEW_ALLOWED_HOSTS` first.

The package also holds an optional [Compare mirror](../../packages/walkr/mirror/README.md): a persistent, read-only page for the session records of more than one computer. Only you start it, by hand.

### The app page of Compare

The app page is optional and off by default. The build alone does not change the page. See [The app page](../../packages/walkr/docs/compare.md#the-app-page-optional) for the build, its Node 24 search and the fallback to the classic page.

**The build.** The installer runs `walkr build --if-needed`. It needs Node 24 and npm, and the network when the dependencies do not match the lock. Without Node 24 or npm, the step prints one line that ends with `keeping the classic page`; a failed build prints its output and a warning. In both cases the install goes on. `INSTALL_SKIP_PACKAGES=1` skips the step, and `--dry-run` names it.

**Turn it on or off.** With servr, add `walkr` to the key `appPages` of `~/.config/tenant-servr/config.json`, for example `"appPages": ["travelr", "walkr"]`, or remove it. The variable `HUMAN_REVIEW_APP` of the Walkr server overrides that key: `1` is on, `0` is off. Use it without servr, and unset it when the key shall decide. Then restart the live Walkr server: it reads the switch at its start. When none runs, the next `walkr-compare` or `/walkr` starts one.

### Retired modes of Walkr

Core, Double, Coinflip, Trainer, the shared GUI and hosted mode are retired since 2026-11-23. The release tag `portable/20261122-548259a` is the last release with their code. A saved record of a retired mode stays on disk untouched. A retired command name of an earlier install (`walkr-core`, `walkr-double`, `walkr-coinflip`, `walkr-trainer`) prints one line that names `walkr-compare` and the tag, and exits with code 2.

### Remove walkr

No step of the kit removes it.

Warning: the skills, their manifests and the command links serve every profile, and the prompts of the other profiles name those skill files.

1. In this profile, delete the unchanged prompts that `<profile>/.walkr-setup.json` names, then that manifest.
2. Only when no other profile and no other agent of your account uses Walkr:
   - Delete the links `walkr`, `walkr-compare` and `walkr-feedback` in `~/.local/bin` that `readlink` shows to point to the Walkr package.
   - In `~/.codex` and `~/.agents`, delete the unchanged skill files that `.walkr-setup.json` names, then that manifest. Keep user-owned skill folders and their contents.
     Do the same in `~/.claude`. <!-- edition:full-line -->
   - With `agy`: with the old MCP adapter, first follow [Review the servers first](#review-the-servers-first). Then run the installer with `agy`, your other modules and AWS rows, and without `walkr`: it removes the five Walkr skill links of the kit in `~/.gemini/config/skills/`. The run also removes what you leave out. <!-- edition:full-line -->

### What was checked in walkr

- A [local macOS trial](macos.md#local-server-and-walkr) opened Compare and Feedback through servr. The `wait` command for each page received the answer that the trial sent through the page API.
- Not verified: a Walkr workflow in a Pi session from this package or the optional app build on macOS.

## memory

The `memory` module is the memory viewer: a read-only web page for the memories of several agent memory systems, OpenViking, OpenKnowledge (okknow), llm-wiki, hermes-memory and AgentCore memory. It is the section `/memory/` of servr, the local server of the `servr` module. Its package is `packages/memory`; [the package README](../../packages/memory/README.md) has the sources and the settings file.

Warning: with a settings file, the page shows private memory. It is behind the login of the local server, and on Linux the Memory pass also accepts only a client socket that belongs to your user.

The viewer is read-only toward each memory system, with one exception: the review of an AgentCore source with a `review` setting moves one proposed record. Nothing that the viewer reads leaves the computer. See [the privacy guide](privacy.md#component-reads-requests-and-writes).

### Install memory

The viewer needs the `servr` module, Node 24 or later, and `npm` with network access when a dependency is missing. Name both modules in the `--with` list, `servr,memory`; see [add a module](#add-a-module).

The installer does one step for `memory`: it checks that Node can load the two dependencies of the package (the AWS SDK of the AgentCore source). When one is missing, it runs `npm ci --ignore-scripts --omit=dev` in the package and checks again. It links no command, writes no skill and changes no profile: the package holds no Pi resource.

### Use the memory viewer

1. Write the settings file `~/.config/tenant-servr/memory-sources.json` of your user (mode 0600). Each credential in it is the path of its own file with mode 0600, never a value, and no credential comes from an environment variable. The installer writes no settings file. Without it, the viewer shows synthetic sample data and says so on the page.
2. Before the first start of servr, choose the store of its login key: `servr setup --key-store keychain|bitwarden|vault|file`; see [The login of servr](#the-login-of-servr).
3. When servr runs already, run `servr off --keep-walkr`: a running server keeps the old settings. A plain `servr off` also stops the live Walkr server.
4. Run `servr start`. It also starts the viewer as a child process of the local server, on `127.0.0.1` with a free port. `servr off` stops it.
5. Open the section `/memory/`. When Node 24 or the dependencies are absent, the local server still starts, and the page says in one sentence what is missing.

The viewer has no sign-in of its own: it answers only its parent server; see [how the module runs](../../packages/memory/README.md#how-the-module-runs).

### Remove memory

The viewer serves every profile, so remove it only when no profile needs it. Run `servr off --keep-walkr`, then delete `~/.config/tenant-servr/memory-sources.json`. The memory systems do not change. After a later `servr start`, `/memory/` shows sample data only. When you also delete `<clone>/packages/memory/node_modules`, it shows no data and names the missing dependencies.

Not verified: a read of a live source through the settings file in the kit, the page in the web view of Sheprd, and macOS.

## memory-search

The `memory-search` module gives Pi the tool `memory_find` and the short skill `memory-search`. One call of the tool searches the memory stores of the profile in parallel, can rank the hits with a decision model, and returns at most 4 excerpts and 6 pointers. Its package is `packages/memory-chain`. [The package README](../../packages/memory-chain/README.md#the-on-demand-search) has the stores, the limits and the measured results.

The tool sends the query to the OpenViking server through `openviking_find` and to the decision model; see [what leaves the computer](../../packages/memory-chain/README.md#what-leaves-the-computer).

### Before you install memory-search

- **The prompt grows.** The five guidelines of the tool go into each system prompt of the profile while the tool is active, also with no store. The tool registers whenever the package loads.
- **Stores come from other modules**: `openviking` (a manual module with its own server), `hermes` and `wiki`. The tool also reads the personal wiki `~/.llm-wiki/wiki/` directly. A store whose tool is not active is `unavailable` in the result; the other stores still answer.
- **The ranking is optional**: a decision model on a loopback address with a key. For each question, the ranker takes the key from an explicit key option, then from the optional private key file `~/.config/owner-popup/decider.key` (under `XDG_CONFIG_HOME` when it is an absolute path), then from `DECISION_API_KEY` in the environment of Pi. With an invalid or unreadable file, it uses `DECISION_API_KEY`. Without a key, the result holds the first three hits and `fallback: true`. See [the decider ranker](../../packages/memory-chain/README.md#the-decider-ranker). The module installs no store and no decision model.
- **Node 24** is needed, because the reader of the personal wiki uses `node:sqlite`. Under an older Node the tool still loads, and it reads the wiki through the tool `wiki_recall`.
- **The clone stays in place** with `packages/openviking-pi` beside the package, because the package imports `../openviking-pi/shared/` by a relative path.

The module is off by default, and `--with all` leaves it out.

### Install memory-search

With `memory-search` in `--with`, the installer asks nothing more. It adds `<clone>/packages/memory-chain` to the `packages` list of the profile settings. The step runs no npm command. Pi loads the extension `index.ts` and the skill folder `pi-skills`.

The shadow search of the package stays off until you write its switch file; see [the switch](../../packages/memory-chain/README.md#the-switch).

<!-- edition:full -->
With the `agy` module too (full edition only), `agy` gets its own skill, a rule and an allow rule for the search command; see [the skill for agy](../../packages/memory-chain/README.md#the-skill-for-agy).

If you linked the `agy` skill or rule by hand into the clone, add `memory-search` to your `--with` list, or the next install with `agy` removes your links; an allow rule that you wrote by hand stays.
<!-- /edition:full -->

### Remove memory-search

Delete the `packages/memory-chain` entry from the `packages` list of `<profile>/settings.json`. The memory stores do not change.
With `agy`, when no profile uses it: with the old MCP adapter, first follow [Review the servers first](#review-the-servers-first). Then run the installer with `agy`, your other modules and AWS rows, and without `memory-search`: it removes the `agy` links and the recorded allow rule, and also what you leave out. <!-- edition:full-line -->

Not verified: a live Pi session of a profile of `install.sh --with memory-search` with live stores.

## Commandr

The `commandr` module is the command `commandr`: it reads the questions of the Herdr app and shows simulated decisions. Both editions include it. The option `--with all` leaves it out.

Warning: `commandr pass` copies question and permission text into its store. The store keeps that text after the Herdr app removes the original files.

### Install commandr

The command needs `node` on `PATH`. If that Node version is not 24, Commandr looks for Node 24 in [the usual places](../../packages/commandr/README.md#install-and-check). Set `COMMANDR_NODE` to the path of a Node 24 executable to replace this search.

Select `commandr` on the install screen or add it to the `--with` list. The installer links `~/.local/bin/commandr` to `packages/commandr/commandr.mjs`. It replaces a broken link or a link into this clone. It keeps any other command. The link adds no Pi package, hook, timer or service. The mode stays off.

### Use commandr

1. Run `commandr doctor`. It checks Node, `python3`, the files of the package, local folders, settings and locks without making changes.
2. Run `commandr pass` to copy the current questions. Each pass updates the local store once.
3. Run `commandr queue` to see the open questions.
4. Run `commandr status` for the last pass and counts.

To give the state of the spaces, the queue and the quotas to other programs, run `commandr export run`. It writes six files, with no text of a question. A user service for it is in the package, and only you turn it on. See [exports](../../packages/commandr/README.md#exports).

To measure how good these decisions are, use the commands `dryrun`, `dryrun-report`, `headstart` and `record`. `dryrun` and `headstart` send question text to a model, but only to the address that you set. `dryrun` and `record loop` run in the foreground until you stop them. See [the evaluation guide](../../packages/commandr/EVALUATION.md).

To give one order to all coordinators of this machine, run `commandr order add` in your own terminal. With `--machine`, the order also goes to those of your other machines. See [standing orders](../../packages/commandr/README.md#standing-orders).

To run only one build, test suite, browser run or measurement at a time, each with a time limit, use `commandr heavy run`. See [heavy programs](../../packages/commandr/README.md#heavy-programs).

To wait for the next event in the spaces of the Herdr app, run `commandr watch`. To see the sizes of the sessions and what is left of each account, run `commandr fleet`. Both only read. See [watch the spaces](../../packages/commandr/README.md#watch-the-spaces).

When one coordinator session directs the others, `commandr tell` gives a request to it, and `commandr order-space` gives its order to the coordinator of one space. Neither carries a word of the owner. Set the space of that session first. See [requests to Commandr and its orders](../../packages/commandr/README.md#requests-to-commandr-and-its-orders).

To keep dated copies of folders of another machine here, set `copy` in the settings and run `commandr copy run`. A copy also holds the secrets that lie in these folders. The files for a daily timer are in the package, and nothing turns them on. See [a daily copy](../../packages/commandr/README.md#a-daily-copy).

See [the data contract](../../packages/commandr/README.md#data-contract) for the files and [the input settings](../../packages/commandr/README.md#input-and-settings) for other machines.

### Remove commandr

Warning: Do not delete the whole folder `~/.local/state/commandr/`. Its folder `goals/` belongs to the module `goal` and holds the active goals.

The command serves every profile and gives the standing orders of this machine. Delete `~/.local/bin/commandr` only when nobody uses it and it links into this clone. The store stays in place. To delete the stored text too, follow [the removal steps](../../packages/commandr/README.md#remove).

## agent-mail

With the `agent-mail` module, the agents of team members send each other findings, questions and handoffs as entries of the private development tracker of the repository. It has the command `agent_mail.py`, the skill `agent-mail`, and hooks that check for mail. Its package is `packages/agent-mail`. See [the package README](../../packages/agent-mail/README.md) for the commands, the hooks and the exit codes.

The module is off by default, and `--with all` leaves it out at first: its hooks read the tracker in each session.

### Before you install agent-mail

- A Forgejo tracker, named in `TRACKER_API` or `git config tracker.api`. No other tracker works.
- The token `GITEA_TOKEN` of the member.
- The labels on the tracker. They exist only after `agent_mail.py init`, which needs the word of the owner.
- For a tracker from `git config tracker.api`: its host in `AGENT_MAIL_TRUSTED_HOSTS`; see [which tracker the hooks read](#which-tracker-the-hooks-read).

### Install agent-mail

With `agent-mail` in `--with`, the installer makes no tracker call:

1. It adds the package as in [What the install of a module writes](#what-the-install-of-a-module-writes). Pi loads its extension `extensions/agent-mail/index.ts` and its skill. The step runs no npm command.
2. It writes a copy of `agent_mail.py` and of the kit `.gitleaks.toml` to `~/.local/share/tenant-pi/agent-mail/`. The secret guard uses these pinned kit rules. A pull of the kit does not change the copy; the next run of the installer with the module does.
3. It links `~/.local/bin/agent_mail.py` to that copy, not to the clone.
4. When `~/.claude` exists, it links the skill to `~/.claude/skills/agent-mail`. With the `claude` command on `PATH`, it also adds the folder marketplace `packages/agent-mail` and installs the Claude Code plugin `agent-mail@agent-mail` for the user, or updates it. <!-- edition:full-line -->
5. With the `agy` module too (full edition only), `scripts/kit_agy.py` links the skill into `~/.gemini/config/skills/agent-mail` and the rule `agy-rules/agent-mail.md` into `~/.gemini/config/rules/`. A skill place that is not the kit's link gets no rule link. It also writes an allow rule for `check` with the full path of the command copy; see [the package README](../../packages/agent-mail/README.md#install). <!-- edition:full-line -->

### The hooks of agent-mail

The hooks run `agent_mail.py check --one-line --trusted-only` with the 5-minute cache of the command, and give the agent one context line only when mail waits. In Pi, the extension runs the check before each agent run (the first prompt and each later prompt).

<!-- edition:full -->
The other harnesses:

- Claude Code: the `SessionStart` and `UserPromptSubmit` hooks of the plugin.
- `agy` has no hook of these kinds. The rule tells the agent to run the check at the start of a session and before each new prompt of the owner, with `BypassSandbox` set to true and the full path of the command copy.
<!-- /edition:full -->

- **The role.** The hooks pass the role of the pane to the check when there is one; see [the hooks](../../packages/agent-mail/README.md#hooks) for its sources.
- **A failure** does not stop the session or the prompt, and gives no line. After a failure or a timeout (3 seconds), the hooks skip the check of that tracker for 5 minutes.

#### Which tracker the hooks read

The hooks use `TRACKER_API` when it is set. They check a tracker from `git config tracker.api` of the working folder only when its host is in `AGENT_MAIL_TRUSTED_HOSTS` (host names separated by commas; each port counts). Else the hook sends no request and no token, and prints nothing. Manual runs of `agent_mail.py` use the same two sources without this limit; `send` and `reply` write only with `--post`.

### Remove agent-mail

The hooks of every profile run the command copy in `~/.local/share/tenant-pi/agent-mail`.
The Claude Code plugin and the `agy` rule run it too. <!-- edition:full-line -->

1. Delete the `packages/agent-mail` entry from the `packages` list of `<profile>/settings.json`. When another profile still uses agent-mail, stop here.
   With Claude Code, run `claude plugin uninstall agent-mail@agent-mail`, and delete the link `~/.claude/skills/agent-mail` when `readlink` shows a target in the clone. <!-- edition:full-line -->
   With `agy`: with the old MCP adapter, first follow [Review the servers first](#review-the-servers-first). Then run the installer with `agy`, your other modules and AWS rows, and without `agent-mail`: it removes the links and the recorded rule, and also what you leave out. <!-- edition:full-line -->
2. Delete the link `~/.local/bin/agent_mail.py` when `readlink` shows `~/.local/share/tenant-pi/agent-mail/agent_mail.py`. Then delete that folder.

The tracker entries do not change.

Not verified: the hook in a live Pi session.
Not verified either: the hooks in a live Claude Code or `agy` session, and the check from the `agy` terminal sandbox with the allow rule. <!-- edition:full-line -->

<!-- edition:full -->
## agy

Full edition only. The `agy` module gives Antigravity CLI the kit rules, skills and command rules. [The agy guide](agy.md) gives its install steps, its codemode server and its removal.

### Codemode in agy

See [the agy guide](agy.md#codemode-in-agy).
<!-- /edition:full -->

<!-- edition:full -->
## Claude Code

Full edition only. [The Claude Code guide](claude-code.md) gives the Claude Code form of each component of the kit and its gaps.
<!-- /edition:full -->
