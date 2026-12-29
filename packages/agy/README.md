# agy

The files of the kit component `agy`. They set up Antigravity CLI (`agy`) with the kit: two always-on rules, the kit skills, the kit command rules, the terminal sandbox rules of six kit skills, the OpenViking memory hooks, the `ops-footer` status line and, with the module `mcp-codemode`, the codemode server of `packages/agy-codemode`. The installer script is `scripts/kit_agy.py`.

## What the component installs

`agy` reads its user files from `~/.gemini/`. The installer writes only the parts below.

| Place | What |
| --- | --- |
| `~/.gemini/config/rules/style.md` | Link to `rules/style.md`: the plain language rules of tenantext (the text of `/tenantext:plain rules`), always on. The description of the file repeats the main rule, because `agy` shortens a large rule file to its description when all rules together pass its token budget. After `/plain off`, this place holds a copy of `skills/plain/style-off.md` instead; see [Plain language on and off](#plain-language-on-and-off). |
| `~/.gemini/config/rules/tenant-kit.md` | Link to `rules/tenant-kit.md`: the terms line, the pointers to the kit skills and to `~/.agents/skills/`, the sandbox use of the kit scripts and four coordinator rules, always on. |
| `~/.gemini/config/rules/tenant-kit-artifactr.md` | Link to `rules/tenant-kit-artifactr.md`, only with the module `servr`. |
| `~/.gemini/config/rules/memory-search.md` | Link to `packages/memory-chain/agy-rules/memory-search.md`, only with the skill `memory-search` of the module `memory-search`: when to run that skill. A run without that skill removes the kit's link. |
| `~/.gemini/config/rules/agent-mail.md` | Link to `packages/agent-mail/agy-rules/agent-mail.md`, only with the skill `agent-mail` of the module `agent-mail`: when and how to run the mail check. A run without that skill removes the kit's link. |
| `~/.gemini/config/skills/<name>` | One link for each kit skill of the chosen modules. |
| `~/.gemini/config/skills/handoff_coordinator`, `spawn_agent`, `free-review`, `carried-goal` | Only when the skill `herdr` is in the `--skill` list: links to `skills/handoff_coordinator`, `skills/spawn_agent`, `skills/free-review` and `skills/carried-goal` of this component. In `agy`, each skill is a slash command (`/<name>`), so these provide `/handoff_coordinator`, `/spawn_agent`, `/free-review` and `/carried-goal`. Claude Code and Pi also name them `/tenantext:handoff_coordinator`, `/tenantext:spawn_agent` and `/tenantext:free-review`; `agy` gets no such name, because its documents do not show that a skill name with a colon gives a slash command. A run without `herdr` removes the kit's links. |
| `~/.gemini/config/skills/plain`, `ops-footer`, `bash-mode` | Always: links to `skills/plain`, `skills/ops-footer` and `skills/bash-mode` of this component, for the slash commands `/plain`, `/ops-footer` and `/bash-mode` (see [bash-mode](#bash-mode)). `/plain` shows the state of the rule file `style.md` and prints the manual steps for `on` and `off`; it changes no file. `/ops-footer` prints the report of the status line (`scripts/statusline-ops-footer.mjs --report`). |
| `~/.gemini/config/skills/walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder`, `walkr-grill-me` | Only with the module `walkr` (`--walkr`): a link to the copy `~/.agents/skills/<name>` that the Walkr setup writes. The Walkr skills in the kit clone are templates with `{{...}}` placeholders, so the link does not go into the clone. A copy that does not exist gets no link and one line. |
| `~/.gemini/config/hooks.json`, key `tenant-kit` | A `PreToolUse` handler for `run_command` (`hooks/pre-tool-use.mjs`), a `PreToolUse` handler for the tools of bash-mode (`hooks/bash-mode.mjs`, matcher `BASH_MODE_MATCHER` of `kit_agy.py`), a `SessionStart` launcher for Travelr session jobs (`hooks/travelr-job.mjs`), a `SessionStart` handler for the coordinator of the first tab (`hooks/coordinator-start.mjs`), a `PreInvocation` handler for the notes of typed texts (`hooks/duty-word.mjs`) and a `Stop` handler for the carried goal of a coordinator (`hooks/goal-carry.mjs`). |
| `~/.gemini/config/hooks.json`, key `openviking` | `SessionStart`, `PreInvocation` and `Stop` handlers: the three OpenViking hooks. Only with the plugin, see below. |
| `~/.gemini/config/mcp_config.json`, `mcpServers.openviking` | `node <plugin>/servers/mcp-proxy.mjs`. Only with the plugin. |
| `~/.gemini/antigravity-cli/settings.json`, `permissions.allow` | `mcp(openviking/find)`, `mcp(openviking/search)`, `mcp(openviking/read)`. Only with the plugin. |
| `~/.gemini/config/mcp_config.json`, `mcpServers.codemode` | `node <clone>/packages/agy-codemode/server.mjs --list <list file> --mcp <profile>/mcp.json`. Only with the module `mcp-codemode`, and only when the key is absent or equal to the entry of the record `tenant-kit-codemode-entry.json`; see [Codemode](#codemode). |
| `permissions.allow`, with the module `mcp-codemode` | `mcp(codemode/codemode_read)`. No rule for the tool `codemode`. |
| `~/.gemini/config/tenant-kit-codemode.json` | The list file of the codemode server, with the defaults, mode `0600`. Only with the module `mcp-codemode`, and only when no file has that name. |
| `permissions.allow`, with the skill `herdr` | Mounts: `read_file(<config home>/herdr-skill)`, `write_file(<state home>/herdr-skill)` and `write_file(<herdr-core runtime folder>)`. Commands: `command(python3 <dir>/<script>)` for `init.py`, `panes.py`, `spawn.py`, `ask.py`, `last-reply.py`, `close.py`, `handoff.py`, `resources.py`, `watch.py`, `delegate.py`, `free_review.py`, `duty.py`, `permissions.py` and `open_sessions.py`, in `~/.gemini/config/skills/herdr/scripts` and in the folder of the skill in the kit clone. |
| `permissions.allow`, with the skill `dummies` | Mount: `read_file(<config home>/dummies-skill)`. Commands: `command(python3 <dir>/page.py)` and `command(python3 <dir>/state.py status)` in the two kinds of folder. No rule for `state.py on`, `off`, `log` or `format`: they change the state file. |
| `permissions.allow`, with the skill `okknow` | `command(okknow read)`, `command(okknow ls)`, `command(okknow search)`. The other `okknow` commands keep the normal approval. |
| `permissions.allow`, with the skill `heliumpublic` | `command(heliumpublic <name>)` for the five allowed command prefixes `tab`, `get`, `snapshot`, `screenshot` and `open`. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file. `agy` asks before each other subcommand. The CLI reads user config and an SSH key outside the sandbox and connects over SSH. |
| `permissions.allow`, with the skill `memory-search` | `command(node <dir>/search.mjs)` in `~/.gemini/config/skills/memory-search/scripts` and in the folder of the skill in the kit clone: the search command of the skill. It reads the memory stores and sends the query to the OpenViking server and to the decision model on loopback. |
| `permissions.allow`, with the skill `agent-mail` | `command(python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check)`: the read-only mail check, by the full path of the command copy of `install.sh --with agent-mail`. It sends `GITEA_TOKEN` to the tracker of the repository. `send`, `claim`, `reply`, `close` and `init` keep the normal approval. |
| `~/.gemini/antigravity-cli/settings.json`, `statusLine` | `{"type": "command", "command": "node --no-warnings <clone>/packages/agy/scripts/statusline-ops-footer.mjs", "enabled": true, "padding": 0, "stack_with_default": false}`. Only when the key is absent or equal to the value of the record `tenant-kit-statusline.json`. See [The status line](#the-status-line). |
| `~/.gemini/config/tenant-kit-allow-rules.json` | The record of the allow rules that the installer added: `{"version": 1, "rules": [...]}`. See [Allow rules](#allow-rules). |
| `~/.gemini/config/tenant-kit-codemode-entry.json` | The record of the `mcpServers.codemode` entry that the installer wrote: `{"version": 1, "codemode": <object or null>}`, mode `0600`, no backup. See [Codemode](#codemode). |
| `~/.gemini/config/tenant-kit-statusline.json` | The record of the `statusLine` value that the installer wrote: `{"version": 1, "statusLine": <object or null>}`, mode `0600`, no backup. See [The status line](#the-status-line). |

The terminal sandbox of `agy` hides `~/.config`, the host processes and the network. A `read_file(<path>)` rule mounts a folder read-only, a `write_file(<path>)` rule mounts it read-write. A `command(<prefix>)` rule lets a command run with no question, also outside the sandbox when the agent sets `BypassSandbox`; the prefix matches the words of the command. `<config home>` is `XDG_CONFIG_HOME` when it is absolute, else `~/.config`. `<state home>` is `XDG_STATE_HOME` when it is absolute, else `~/.local/state`. The herdr-core runtime folder is the installer's choice `<XDG_RUNTIME_DIR>/herdr-core`, when `XDG_RUNTIME_DIR` is absolute; else the installer writes no such rule and prints one line. The rules hold absolute paths. A path gives a rule only when it holds only the characters `A-Z a-z 0-9 . _ / + @ -`; another path (for example with a space, a bracket or a quote) gives no rule and one `skipped:` line. With a home folder that is not absolute, the installer writes no sandbox rule. The rules of the path `~/.gemini/config/skills/<name>/scripts` come only when that place is the kit's link to the skill; a skipped skill place gets no such rule and one line, and the rules of the folder in the kit clone stay. The always-on rule `tenant-kit.md` tells the agent how to run these commands.

Warning: the `command(...)` rules let the named Herdr scripts, `page.py`, `state.py status`, three read-only `okknow` commands, the five allowed command prefixes of `heliumpublic` (`tab`, `get`, `snapshot`, `screenshot` and `open`), the search command of `memory-search` and the mail check of `agent-mail` leave the `agy` terminal sandbox with no question. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file. The plan says so before the yes. The rules apply to a new `agy` session.

The installer also runs `herdr integration install antigravity-cli` when the `herdr` command is on `PATH`. It warns when `~/.bashrc`, `~/.bash_profile`, `~/.zshrc` or `~/.zprofile` holds the line `# Added by Antigravity CLI installer`: the `PATH` line below it can put plain `pi` and `claude` before the kit shims. It changes no shell file.

The component never touches `~/.gemini/GEMINI.md`, never writes the key `model`, and never installs the `agy` program.

## Codemode

With the modules `agy` and `mcp-codemode`, `install.sh` checks that `node` can load the two dependencies of `packages/agy-codemode`. When one does not load, it runs `npm ci --ignore-scripts --omit=dev` there and checks again. When both load, it runs no `npm ci` and does not compare their versions with the lock file. Then it passes `--mcp-codemode <profile>` to `kit_agy.py`. The installer then writes three parts:

1. The list file `~/.gemini/config/tenant-kit-codemode.json`, only when no file or link has that name. It names the servers of `<profile>/mcp.json` that a script reaches and the read-only tools; the defaults are the servers `okknow`, `donsetch` and `grep`. A list file of the user is never written, and `remove` keeps it. The format is in [the server README](../agy-codemode/README.md#files).
2. The server entry `mcpServers.codemode`, and the record `tenant-kit-codemode-entry.json` with the exact entry. An entry `codemode` is the kit's only while it equals the entry of the record; with no record, no entry is the kit's. An entry `codemode` of the user, also one of the same shape, stays with one `skipped:` line that names the clash, and the installer then writes no codemode entry and no codemode rule. A record that is a link, invalid JSON or of another shape gives one `skipped:` line, and the installer then writes and deletes no codemode entry and adds no codemode rule; the codemode rule goes when the allow-rules record holds it.
3. The allow rule `mcp(codemode/codemode_read)`, by the rules of [Allow rules](#allow-rules). The tool `codemode` gets no rule, so `agy` asks for each `codemode` script.

`apply` without `--mcp-codemode` removes the kit's own entry and rule, and keeps the list file.

The approval card of a `codemode` call shows only `codemode/codemode`. Press `ctrl+o` while the card is open, and press no other key before: the history expands and the call shows the script as JSON, above the open card. Then answer with option 1 or 2. Option 3 writes `mcp(codemode/codemode)` to `permissions.allow`, and `agy` then asks for no later script. `kit_agy.py plan` and `apply` print one `warning:` line for each such rule while the module is chosen or `mcp_config.json` has an entry `codemode`. The check takes each rule in lower case with each space removed, and reports `mcp(<server>)` and `mcp(<server>/<tool>)` when `<server>` matches `codemode` and `<tool>` matches `codemode` as a glob pattern: for example `mcp(codemode)`, `mcp(codemode/*)`, `mcp(*/codemode)`, `mcp(*)` and `mcp(code*/*)`. Other spellings that `agy` may accept are not checked. The installer deletes no such rule: delete it by hand.

## bash-mode

`/bash-mode on` leaves the agent `run_command` and image reads for the rest of the conversation; `/bash-mode off` brings all tools back; `/bash-mode` shows the state. A new conversation starts with bash-mode off.

- The skill runs `skills/bash-mode/scripts/bash-mode.mjs` with `BypassSandbox`. The script takes the conversation from `ANTIGRAVITY_CONVERSATION_ID`, which `agy` sets for `run_command`, and writes `<XDG_STATE_HOME or ~/.local/state>/agy-bash-mode/<conversation id>.json` (`AGY_BASH_MODE_DIR` sets another folder). `agy` asks before the run, because the kit writes no allow rule for it.
- The hook `hooks/bash-mode.mjs` reads that file for the `conversationId` and the `rootConversationId` of its input. While it is on, it denies `write_file`, `edit_file` and `search_web` (the file and web tools that an `agy` session declared on 2026-12-08), the names `grep_search`, `list_dir` and `read_url_content` of the `agy` program, and a `read_file` of a file that is not a `.png`, `.jpg`, `.jpeg`, `.gif` or `.webp` file. The image rule checks the file name, not the content.
- Stays: `run_command`, the skills, the subagent tools, `call_mcp_tool` and the MCP tools.
- Limit: `agy --help` names no flag that removes a built-in tool, and a running session has no command for it. The model still sees the denied tools and learns of the switch from the first refusal. The hook entry in `hooks.json` applies to each session of the user, and it denies nothing for a conversation that has no state file with `on`.
- Not in `agy`: the script rule that bash-mode gives the agent in Claude Code and Pi (`scriptRule` of `packages/tenantext/shared/bash-mode-rules.mjs`). The `agy` command prints the state only, and no `agy` hook adds the rule.

## Preconditions

- The folder `~/.gemini/config` exists. It exists after `agy` ran one time and the user signed in. Without it, the installer prints one line and creates nothing.
- The OpenViking parts need a complete OpenViking Claude Code plugin with `servers/mcp-proxy.mjs` and the four required hook modules (`agent-hook-runtime.mjs`, `session-model.mjs`, `capture-utils.mjs`, `input-filters.mjs`) in `lib/` (1.x) or `scripts/shared/` (0.x). The module `pending-queue.mjs` is optional: without it, the commit sweep replays no pending writes. The installer and the hooks check `AGY_OV_PLUGIN_ROOT` first, else the in-place directory source of the `openviking` marketplace in `~/.claude/plugins/`, else the plugin folders outside the cache that `~/.claude/plugins/installed_plugins.json` names, from newest to oldest, else `~/.claude/plugins/cache/openviking/openviking-memory/<version>` from newest to oldest, skipping incomplete folders. Without a complete plugin, the installer warns on any incomplete folder it skipped, writes no OpenViking part, removes its own older ones, and prints one line. The kit does not install the plugin.

## Remove

`kit_agy.py remove` deletes only the fixed names of the component, and only while they are the kit's: the links in `rules/` and `skills/` that point into the kit clone (including `handoff_coordinator`, `spawn_agent`, `free-review`, `carried-goal`, `plain`, `ops-footer` and `bash-mode`), the Walkr links of the kit, the `hooks.json` keys `tenant-kit` and `openviking` when each command runs a file of the kit, `mcpServers.openviking` when it has the shape above, `mcpServers.codemode` while it equals the entry of its record (the record then holds `null`), and each allow rule of the record. The codemode list file `tenant-kit-codemode.json` stays. Everything else stays: each rule of the user (also one that is equal to a rule of the kit), the login, each other file under `~/.gemini/antigravity-cli/`, each other key, the `*.bak-<time>` backups, `~/.gemini/GEMINI.md` and the OpenViking cursors in `~/.local/state/agy-openviking/`.

`remove` deletes the key `statusLine` only while it equals, as JSON, the value of the record `tenant-kit-statusline.json`, and then sets the `statusLine` of the record to `null`. A `statusLine` of the user stays: one with another command, one of another clone that the record does not name, and the kit value with a change of the user (for example `"enabled": false` or an extra key).

`remove` leaves the parts that it cannot tell from the user's own: the empty `rules/` and `skills/` folders, and the empty keys and files that `apply` made (for example `hooks.json` as `{}`, `mcpServers` as `{}` and `permissions.allow` as `[]`). The record stays with an empty `rules` list.

An install by an older kit wrote no record. Its rules count as the user's: after `remove`, the three OpenViking rules and the sandbox rules of that install stay. The plan names how many entries are equal to a rule of the kit and are not in the record. Delete them by hand when you want.

## Plain language on and off

- `/plain status` reads the rule file. It says `on` only when the file holds the text of the kit with the trigger `always_on`.
- `/plain off` prints two steps: remove the link `style.md`, then copy `skills/plain/style-off.md` to that place. The copy has the trigger `manual` and no rule text, so `agy` does not load it. Do the steps in that order: a write through the link changes the file of the kit. When `style.md` is your own copy or link with the text of the kit, the first step moves it to `style.md.own` instead.
- `apply` and `remove` keep the copy, because it is a file and not a link. So the rules stay off after an update. `scripts/kit_inventory.py` accepts the exact copy in place of the link, so the installer keeps `agy` selected. An edited copy counts as a missing link.
- `/plain on` prints the steps back: remove the copy, then set the link.
- `agy` reads its rules before each turn, so a change counts from the next turn, also in a running session.

## Allow rules

The record `~/.gemini/config/tenant-kit-allow-rules.json` holds each allow rule that the installer itself put into `permissions.allow` and that is still there. Only these rules are the kit's.

- `apply` adds a wanted rule that is not in `permissions.allow`, and records it.
- A wanted rule that is in `permissions.allow` and not in the record is the user's. The installer leaves it and does not record it.
- `apply` deletes each rule of the record that it no longer writes, for example after the skill `herdr` left the list, or after a path changed.
- A rule that is not in the record is never deleted, also when its text is equal to a rule of the kit.
- A rule of the record that the user deleted from `permissions.allow` leaves the record at the next run.
- The installer writes `settings.json` first and the record after it. A run that stops between the two leaves a rule of the kit as the user's, never a rule of the user in the record.
- When the edit of `settings.json` is skipped, the record does not change. A record that is a link, invalid JSON or of another shape gives one `skipped:` line; the installer then adds and deletes no allow rule.

A link in `rules/` or `skills/` is the kit's when its own target path lies in the kit clone. The installer does not follow a chain of links, so a user's link to a second link into the kit stays. A user link straight to a file of the kit clone counts as the kit's, because the kit must replace its own older links after a file moves inside the clone.

A link `skills/walkr`, `skills/walkr-compare`, `skills/walkr-feedback`, `skills/walkr-wayfinder` or `skills/walkr-grill-me` is also the kit's when its own target path is `~/.agents/skills/<the same name>`. `apply` with `--walkr` keeps or sets it, `apply` without `--walkr` and `remove` delete it. A link of this form that the user or another tool made before the kit counts as the kit's too, because the kit keeps no record of its links. A real folder and a link to a place that exists stay, also a link to the copy of another Walkr name; `apply --walkr` prints one `skipped:` line for each when the copy of that name exists. `apply --walkr` replaces a broken link when the copy of that name exists.

## JSON files

- A JSON file gets one backup `<name>.bak-<UTC time>` just before a write, and only when its content changes. When that name exists, the backup gets a counter: `<name>.bak-<UTC time>-2`, `-3`, and so on. A backup never writes over a file.
- A changed file is written again in full, with an indent of two spaces. The data and the key order stay; the spacing can change.
- The record of the allow rules is written the same way and gets no backup.
- The allow rules and the key `statusLine` of `settings.json` change in one write, so a run makes at most one backup of that file.
- A link, a file with invalid JSON, or a file that is not a JSON object is skipped with one line. A file whose `mcpServers`, `permissions` or `permissions.allow` has the wrong type (for example a list for `mcpServers`) is skipped the same way. For `settings.json` this check runs on each edit, also when no rule is wanted: a wrong `permissions` or `permissions.allow` stops the whole write, the `statusLine` too. An invalid record stops only its own part.
- `apply` replaces a `hooks.json` key `tenant-kit` or `openviking` whose command is not in the kit, and prints one line `replaced: ...` for it. Older installers wrote these keys with commands outside the kit, so the kit must take the keys over.

## Run apply again

- After an update of the OpenViking plugin: the `mcp_config.json` entry names the version folder of the plugin.
- After the kit clone moves: the `hooks.json` keys, the `command(...)` rules and the `statusLine` command name the path of the clone. `apply` deletes the recorded rules with the old path and sets the `statusLine` command to the new path while the key equals its record. `remove` leaves `hooks.json` keys with the old path, because they no longer point into the kit.
- After a change of `XDG_CONFIG_HOME`, `XDG_STATE_HOME` or `XDG_RUNTIME_DIR`: the mount rules name these folders. `apply` deletes the recorded rules with the old folders.
- Then start a new `agy` session: a running session does not read a changed `settings.json`.

## The hooks

- `hooks/pre-tool-use.mjs` applies the kit command rules (`packages/tenantext/shared/command-rules.mjs`) to `run_command`. It finds the rule table by a path relative to its own real file. A denied command gets `{"decision":"deny","reason":...}` with the reason of the table; each other command gets `{"decision":"allow"}`, and `agy` applies its normal permission policy. A missing rule table allows the command and prints one line to stderr. The hook never blocks a session by its own error.
- `hooks/bash-mode.mjs` runs before `read_file`, `write_file`, `edit_file`, `search_web`, `grep_search`, `list_dir` and `read_url_content`. While bash-mode is on for the conversation or its root conversation, it denies these tools and a `read_file` of a file that is not an image. Each other call gets `{"decision":"allow"}`. See [bash-mode](#bash-mode).
- `hooks/duty-word.mjs` runs on `PreInvocation`. In a coordinator pane of the Herdr app, it gives its input to `duty.py word` of the `herdr` skill (`SPAWN.md`, "Notes of typed texts"). That script takes the input of the first model call of a turn (`invocationNum` 0). The hook skips `agy -p` runs; the script skips subagents. The hook always prints `{}`. It waits until 0.8 seconds after the start of Node at the latest.
- `hooks/goal-carry.mjs` runs on `Stop`. After a coordinator handoff, it holds the goal of the space at each turn end of the new coordinator with the rules of the Pi extension `goal` (`packages/tenantext/extensions/goal/carry.ts`): the reply `{"decision":"continue","reason":...}` gives the goal text back. It applies a typed `/carried-goal status|pause|resume|clear` line of the transcript (the skill `carried-goal`), and a typed `/goal` of the session ends the carried goal. A turn end after an interrupt of the owner, an error or a limit of `agy` (its `terminationReason`), each other turn end, and each failure get `{"decision":"stop"}`. Before the goal, it checks the context limit of a coordinator ([the module guide](../../docs/guides/modules.md)). It skips `agy -p` runs.
- `hooks/coordinator-start.mjs` runs on `SessionStart`. In a pane of the Herdr app, it runs `init.py --session-start` of the `herdr` skill (`LAYOUT.md`, "Session start"): a session in the first tab becomes the coordinator of its space. It skips `agy -p` runs and subagents, always prints `{}`, and waits until 0.5 seconds after the start of Node at the latest.
- `hooks/travelr-job.mjs` runs on `SessionStart`. It reads the hook input from stdin with size and time bounds, starts `servr travelr job --harness agy` detached with no wait and no output when `servr` is on `PATH`, and exits 0 on every path.
- `hooks/openviking-session-start.mjs`, `openviking-prompt-recall.mjs` and `openviking-capture.mjs` give `agy` the memory behavior of the OpenViking Claude Code plugin: session recall, prompt recall and capture. `hooks/openviking-lib.mjs` holds their shared code and the commit sweep of idle conversations. The sweep deletes the state file of a conversation that has nothing left to commit and no write in the plugin pending queue. It reads the queue for this and starts no replay. It deletes the file only when the state file and the transcript have had no activity for 14 days. A state file stays when it has no recorded transcript, when the time of its transcript cannot be read (for example, the transcript is gone), or when the queue or one of its entries cannot be read. When a conversation continues after the delete, its next capture sends its turns again. Upgrade limit: a state file that an earlier version wrote for a conversation that sent nothing (each turn filtered out) holds only the cursor, as a real earlier send does, so the sweep can still try a commit for it, at most 3 times. They import modules of the installed plugin at run time and never read the OpenViking connection themselves. Each one fails open: valid JSON on stdout, one line on stderr.

Variables of the OpenViking hooks:

| Variable | Effect |
| --- | --- |
| `AGY_OV_PLUGIN_ROOT` | The plugin folder, instead of the marketplace directory source and plugin cache. The installer reads it too. |
| `AGY_OV_STATE_DIR` | The state folder, instead of `~/.local/state/agy-openviking/`. |
| `AGY_OV_DRY_RUN=1` | Send and save nothing; report on stderr. |
| `OPENVIKING_RECALL_QUERY_FILTERS` | The filter rules of the prompt recall. The kit value drops a message that starts with `<task-notification>` or `<herdr-task-notification>`, and removes an `<hc ...>` wrapper but keeps its text. |
| `OPENVIKING_RECALL_EXCLUDE_URIS` | The addresses that the prompt recall never returns. The kit value names the resources of the account and of the user, and the session folders of the user. A search on request still finds them. |
| `OPENVIKING_PROFILE_TOKEN_BUDGET` | The token budget of the profile block at the session start. The kit value is 2000; the plugin default is 10000. |

The last three are settings of the OpenViking plugin. The hooks use the kit value when the variable is not set. An empty variable turns the filter or the exclusion off, and a value in the `plugin` section of `ovcli.conf` wins over the kit value. The plugin does not say where a value comes from, so the hooks treat a profile budget other than the plugin default of 10000 as your own. To get 10000, set the variable; the same number in `ovcli.conf` becomes 2000. An empty list in `ovcli.conf` counts as not set; to turn a list off, use an empty variable.

## The status line

`scripts/statusline-ops-footer.mjs` is the status line of `agy`. `agy` runs it and sends one JSON object on stdin: `session_id` or `conversation_id`, `transcript_path`, `model`, `effort`, `agent_state`, `workspace`, `cwd`, `context_window`, `cost`, `terminal_width` and `theme`. The script prints the rows of the Pi footer `ops-footer` with the renderers of `packages/tenantext/extensions/ops-footer`:

- while the transcript holds an open `/goal` of `agy`: a first row at the right, `◎ /goal active (1h)`, with the time since the `/goal` row; a reply of the model with `<!-- GOAL_COMPLETE -->` or `<!-- GOAL_CANCELLED -->` removes it, Esc and a restart of the conversation do not. Without an open `/goal` of `agy`, the same row shows the carried goal of a coordinator: the record of a space goal that names this terminal as its holder after a coordinator handoff, with its state and the time since the owner set it (`carriedRow` of `packages/tenantext/shared/goal-row.ts`)
- in a coordinator terminal of the Herdr app with a context limit in `~/.config/herdr-skill/handoff.json`: the next row at the right, `handoff 231k / 315k`, with the context now and the limit at which the `Stop` hook orders the handoff. `agy` gives the kit no place above the input, so this row is below it. The row shows `handoff at 315k` while the count is not known and `handoff due 318k / 315k` from the limit. The count is the one of the hook, but the row reads the last 8 MiB of the transcript and the hook reads all of it, so in a very long transcript the row can show only the limit. When `hc` does not answer in half a second, the script ends it and shows no handoff row; see [the module guide](../../docs/guides/modules.md)
- the model row: `antigravity/<model>`, the effort, the token totals and the cost
- the folder and Git row, the agent state and the duration
- the context bar
- the quota rows of the active Pi profile: Codex, Claude, Copilot and Antigravity
- the memory and service rows: OpenViking, OpenKnowledge through `okknow`, and servr
- while `ask.py` or `watch.py` of the herdr skill waits on another pane for this pane: one row that names each wait. The script reads the watch records of its own pane (not verified in a live `agy` session) and removes a record whose process is gone or whose start is more than its timeout plus 10 minutes ago; see [the watcher line](../tenantext/docs/herdr-watch.md#the-watch-row)

It reads the `agy` transcript (JSONL lines of the types `USER_INPUT`, `SYSTEM_MESSAGE`, `GENERIC` and `PLANNER_RESPONSE`) from the last offset only; when nothing is at the `transcript_path` below `~/.gemini/antigravity/brain/`, it reads the same path below `~/.gemini/antigravity-cli/brain/`, where `agy` writes the file. It finds `packages/tenantext` by a path relative to its own real file. The Pi profile of the quota rows is `PI_FOOTER_PROFILE`, else `PI_CODING_AGENT_DIR` when it names an existing folder, else `~/.pi/profiles/tenant-pi`, else `~/.pi/profiles/tenant-pi-full` (the folder of an older install), else `~/.pi/profiles/main`, else the first profile in `~/.pi/profiles/` with `ops-footer/settings.json` (then with `settings.json`), else `~/.pi/agent`. The health URLs are the `healthUrls` of `~/.pi/agent/ops-footer/settings.json` and of `<profile>/ops-footer/settings.json`; the profile wins. The reset times and the times of the report use the `timeZone` of `<profile>/ops-footer/settings.json`, else of `~/.pi/agent/ops-footer/settings.json`; an unknown name gives the system zone, as in Pi. The global settings are always the folder `~/.pi/agent`, also when `PI_CODING_AGENT_DIR` names a profile. The Codex and Copilot readings of a profile other than the default profile (`~/.pi/profiles/tenant-pi`, else `~/.pi/profiles/tenant-pi-full` of an older install, else `~/.pi/profiles/main`) go to `codex-usage-<key>.json` and `copilot-usage-<key>.json`, with `<key>` the first 8 hex digits of the SHA-256 of the real profile path (no secret). Only the real folder of the default profile gets the plain names `codex-usage.json` and `copilot-usage.json`. A separate folder `tenant-pi-full` next to `tenant-pi` is not the default and gets the keyed names. A link `tenant-pi-full -> tenant-pi` has the real path of `tenant-pi` and shares the plain cache. Each reading stores its `profileKey`, and the script shows or reuses a reading only when that key equals the key of the profile, also under a plain name. A reading without a key or with another key costs one refresh.

The transcript must be a regular file and not a link. Below `~/.gemini/antigravity-cli/` the script reads only `brain/<id>/.system_generated/logs/transcript.jsonl`, by the path and by its real path; it never opens `settings.json`, the sign-in file or another file there. A new file at the transcript path (another device or inode) starts a new scan.

The record `~/.gemini/config/tenant-kit-statusline.json` holds the exact `statusLine` value that `apply` wrote. The key is the kit's only while it equals that value as JSON; with no record, no `statusLine` is the kit's. `apply` sets the key when it is absent or the kit's, and records the new value; each other `statusLine` stays with one `skipped:` line. The installer writes `settings.json` first and the record after it. When the edit of `settings.json` is skipped, the record does not change. A record that is a link, invalid JSON or of another shape gives one `skipped:` line, and the installer then sets and deletes no `statusLine`; the allow rules still change.

`agy` starts the script on each change of its state, up to three times a second, and ends the call before it. In each session a full run starts at most one time in 2 seconds, also after a change of the agent state. Between two full runs:

- While the agent works, a call prints the rows of the last full run. The width, theme, colors, folder and terminal must be the same and the rows at most 10 seconds old.
- In each other state, a call prints these rows only when the input and the transcript have not changed either.
- Each other call waits until it can do its own full run. After 4 seconds it stops waiting. It then prints the last rows, also when they are more than 10 seconds old, if the width, theme, colors, folder, terminal and agent state are the same and either the agent works or the input and the transcript have not changed. Otherwise it prints the plain line with the model of its own input. That line stays until `agy` calls the script again, which can take a long time.

Before the first prompt `agy` sends no session ID: the terminal (`HC_TERMINAL_ID`, else `HERDR_PANE_ID`) then names the session. Without both, and when the cache folder cannot be written, each call does a full run.

The script shares the cache folder `~/.cache/claude-pi-footer/` with `ops-footer`. A run in the foreground waits on no network call: it reads the cache, and a stale reading starts one detached run with `--refresh-quota <meter>` or `--refresh-usage [slot]` under a lock file. A `python3` child holds a kernel `flock` lock on `<name>.lock` (mode `0600`) for the run; the kernel ends the lock when the run ends or crashes, and no run deletes the lock file. Without `python3`, no refresh runs. `PI_FOOTER_NO_REFRESH=1` stops these runs. When `packages/tenantext` or one of its modules does not load (for example `@earendil-works/pi-tui` is not in `packages/tenantext/node_modules`; see [the package guide](../../docs/packages.md)), the script prints one plain line, `agy · <model> · <percent> · <folder>`, and exits 0.

With `--report`, the script prints the text of `/ops-footer report` (`detailedReport` of the Pi footer) and exits 0. It reads no stdin, starts no refresh run and writes no file. The session lines (model, tokens, cost, context and the OpenViking session) come from the last status-line run of `agy` in the current folder: the status line keeps those input fields in its session cache. With no such run, the report says that these lines need a live session.

Other variables: `PI_FOOTER_TENANTEXT` (the tenantext folder), `PI_FOOTER_WIDTH`, `PI_FOOTER_MARGIN`, `PI_FOOTER_THEME`, `PI_FOOTER_CODEX_POLL`, `PI_FOOTER_SYS_WARN` and `PI_FOOTER_DEBUG=1` (errors on stderr). After a Codex login error, the Codex row keeps the last good reading only with a tenantext that exports `CREDENTIAL_ERRORS` from `extensions/codex-accounts/status.ts`; with an older tenantext in `PI_FOOTER_TENANTEXT`, the row shows the error.
If you move the script away from the kit and select an older kit without the cache helper, Codex shows only existing scoped successes or errors.
It does not poll Codex in that case. Without the preference helper, the script hides each numbered meter with a preference or an unsafe preference path.

## Terms of the Antigravity service

The component installs files only. It never reads, copies, moves or prints the Antigravity login. Under `~/.gemini/antigravity-cli/`, `settings.json` is the only existing file that the installer reads or edits (it writes a backup and a temporary file beside it), and only for `permissions.allow` and `statusLine`. The status line script never opens `settings.json` or a login file of `agy`; it checks the sign-in file with `stat` only. The rule `tenant-kit.md` tells the agent not to copy, print or reuse the login in another program, harness or proxy. No part of the kit runs `agy -p` or `agy acp` behind a model endpoint.

## Tests

```sh
npm test
```

The tests need no OpenViking plugin and no network.

## Not verified

Verified in a live `agy` session on Linux with `agy` 1.5.18:

- A denied command. The `PreToolUse` hook `hooks/pre-tool-use.mjs` denied `find / -maxdepth 0` at once with the reason of the rule table, `Use rg instead of find`.
- The OpenViking hooks `SessionStart` and `PreInvocation`. They put the context and the memories of OpenViking into the live session.
- The OpenViking MCP tools. `find`, `search` (a tiered recall of the skill `tenant-design`) and `read` of the `openviking` MCP server ran with no approval question.
- The skills list. The session loaded the kit skills, for example `herdr` and `tenant-design`.
- The sandbox rules that the installer wrote. Each of the eight Herdr pane scripts ran with no approval question, and a live delegation reached the three harnesses `claude`, `pi` and `agy`. `okknow read`, `okknow ls`, `okknow search` and `page.py` of the skill `dummies` also ran with no approval question.

Verified with `agy` 1.6.4 on Linux, in print runs with a marker word in a scratch rule file of a workspace (`.agents/rules/`): a rule with the trigger `always_on` reaches the session and the built-in subagent `research`. The same rule with the trigger `manual` does not reach the session.

Not verified:

- The rows of the status line inside a running `agy` terminal screen. The script was run with a synthetic `agy` input against a live Pi profile, outside the `agy` screen.
- A change of a rule file in the middle of a running `agy` session. The documents of `agy` say that it counts from the next turn.
- The slash commands `/plain` and `/ops-footer` in a live `agy` session. Their scripts ran by hand with a scratch home and, for the report, with the real home.
- The slash commands `/handoff_coordinator`, `/spawn_agent` and `/free-review` in a live `agy` session, and staging `/handoff_coordinator` into a live `agy` coordinator through `herdr-role-set`.
- The OpenViking hook `Stop`: the capture of the session in OpenViking.
- The codemode server in a live `agy` session with the real servers: an install with `--mcp-codemode` ran only against a scratch `--gemini` folder. The `ctrl+o` view of a script on the open card was seen with a prototype server and `agy` 1.5.19.
- macOS. The setup ran only on Linux: the installer tests with `agy` 1.5.15 in scratch homes, and the live proofs with `agy` 1.5.18. Whether herdr-core on macOS keeps its socket below `XDG_RUNTIME_DIR` is not known.
- Classic Herdr with an `agy` pane.
- A terminal sandbox with other defaults than the mode `auto` of `agy` 1.5.18.
- A mount rule for a folder that does not exist yet.
- Whether `agy update` writes the installer `PATH` line again.
