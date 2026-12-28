# agy

Full edition only. This guide is the `agy` part of [the module guide](modules.md): the module for Antigravity CLI and its codemode server.

The `agy` module gives Antigravity CLI, the `agy` command, these parts of the kit:

- the plain language reply style of tenantext, the kit rules and the kit skills;
- the kit command rules and the terminal sandbox rules of six kit skills;
- the OpenViking memory hooks and the `ops-footer` status line.

It is the in-tree package `packages/agy`, and its installer script is `scripts/kit_agy.py`. Its manifest status is `unverified`; the manifest gaps name the open facts. See `packages/agy/README.md` for each file and key.

## Install the module

1. Run `agy` one time and sign in, so that the folder `~/.gemini/config` exists. The kit never installs the `agy` program and never touches its login.
2. Choose the complete module list for `--with`: `agy`, each other module that you use, and the AWS rows that you want to keep. `--with all` leaves `agy` out. The run removes the `agy` links of a module that you leave out. Without `mcp-codemode`, it removes the codemode server of the kit from `agy`.
3. When the profile still has the old MCP adapter, first follow [Review the servers first](modules.md#review-the-servers-first). Then see the plan with that list. Each step of the module is on a line that starts with `agy:`. If the profile has no kit launcher, add `--runtime <absolute path to Pi>` to both commands: this one and the one without `--dry-run` in step 4.

   ```sh
   ./install.sh --upgrade <name> --with agy,<your other modules> --dry-run
   ```

4. Read [the warnings](#before-you-say-yes), then run the same command without `--dry-run`. Change nothing else, so that the run does what the plan showed. You can also choose the modules on the installer screen.
5. Start a new `agy` session.

The step asks nothing more. A JSON file gets one backup, and only when its content changes. Each other key and file stays.

Without `~/.gemini/config`, the run prints one line: `Run agy one time and sign in, then run the installer again.` It creates nothing under `~/.gemini` and finishes the other modules.

Run the installer again, with the same complete module list, after an update of the OpenViking plugin, after a move of the clone, or after a change of an `XDG_*` folder. The written keys and rules name the plugin folder, the path of the clone and these folders. The run deletes the recorded rules with an old path and sets the `statusLine` command to the new path of the clone. Then start a new `agy` session.

Warning: do not run `kit_agy.py plan` or `apply` by hand without the `--skill` options and the other options of your modules. The script takes a missing option as a module that you did not choose, so `apply` removes the kit links of those skills and their sandbox rules. If the profile has no kit launcher, add `--runtime <absolute path to Pi>` to both `install.sh` commands that follow. To see or repair the state, use `./install.sh --upgrade <name> --with agy,<your other modules> --dry-run`, then the same command without `--dry-run`.

### Before you say yes

Warning: the `command(...)` rules let some commands leave the `agy` terminal sandbox with no question. These are the named Herdr scripts, `page.py`, `state.py status`, three read-only `okknow` commands, the five allowed command prefixes of `heliumpublic` (`tab`, `get`, `snapshot`, `screenshot` and `open`), the search command of `memory-search` and the mail check of `agent-mail`. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file. The plan says so on an `agy: warning:` line. The rules apply to a new `agy` session.

Warning: with the OpenViking part, the hooks send the conversation of each `agy` session to your OpenViking server. The Claude Code plugin does the same for Claude Code. The plan says so on its `agy: openviking:` line.

### One step for you

A sandboxed command reaches no server. When a sandboxed command must reach your tracker server or your OpenKnowledge server, add a rule for each server to `permissions.allow` of `~/.gemini/antigravity-cli/settings.json`, in this form. The kit cannot do it.

```json
"read_url(<server>)"
```

### DUMMIES in agy

The kit never touches `~/.gemini/GEMINI.md`; that file stays yours. To turn DUMMIES on for `agy`, run the script of the skill. It writes a marked block into `~/.gemini/GEMINI.md`:

```sh
python3 <clone>/packages/tenantext/skills/coordinator-skills/dummies/scripts/state.py on --harness agy --autostart
```

An `agy` coordinator session then writes the DUMMIES report (Claude Code, Pi and `agy` use the same compact form) and adds the log entry when the log is on. The writer highlights the action text of each Owner row with one inline code span. Any URL follows the span as plain text.

## Remove the module

A later run without `agy` removes nothing. To remove the module, run:

```sh
python3 <clone>/scripts/kit_agy.py remove
```

It deletes only the parts of the kit:

- The links into the clone in `rules/` and `skills/`, including `handoff_coordinator`, `spawn_agent`, `free-review`, `plain` and `ops-footer`.
- The entries `mcpServers.openviking` and `mcpServers.codemode`, the codemode entry while it equals the entry of its record `tenant-kit-codemode-entry.json`.
- The `hooks.json` keys `tenant-kit` and `openviking` while their commands run files of the clone.
- The allow rules of the record.
- The key `statusLine` while it equals the value of the record `tenant-kit-statusline.json`. A `statusLine` of yours stays, and the record then holds `null`.

These stay: the login, each other file and key, the backups, `~/.gemini/GEMINI.md` and a rule of the user, also when it is equal to a rule of the kit. An install by an older kit wrote no record. Its three OpenViking rules and sandbox rules stay after `remove`; delete them by hand when you want.

## What the installer does

### 1. Rule files

It links these files into `~/.gemini/config/rules/`. A file of your own, or a working link of your own to another place, stays, with one `skipped:` line:

| Rule file | When |
| --- | --- |
| `style.md`: the plain language reply style | Always, unless you have your own file or link there, for example after [`/plain off`](#plain-language-on-and-off) |
| `tenant-kit.md`: the terms line, the pointers to the kit skills and to `~/.agents/skills/`, the sandbox use of the kit scripts and four coordinator rules | Always, unless you have your own file or link there |
| `tenant-kit-artifactr.md` | With the `servr` module |
| `memory-search.md` of `packages/memory-chain/agy-rules` | With the `memory-search` module, when the skill place `memory-search` is the kit's link |
| `agent-mail.md` of `packages/agent-mail/agy-rules` | With the `agent-mail` module, when the skill place `agent-mail` is the kit's link |

### 2. Skills

It links each kit skill of the chosen modules into `~/.gemini/config/skills/<name>`. These are the skills that the installer links into `~/.claude/skills`.

- It replaces a broken link or a link into the clone, and keeps each other file or link with one `skipped:` line.
- It removes a link into the clone whose skill left the list. A link that you made by hand to the `memory-search` skill or rule goes at the next install with `agy`, unless you also choose `memory-search`. An allow rule that you wrote by hand stays.
- A skill that you turned off for `agy` on the Configuratr page gets no link and no sandbox rule, and its place stays as it is; see [the Configuratr page](../../packages/servr/README.md#skills-that-stay-off-after-an-install).

Some skills provide slash commands. They come from `packages/agy/skills/`:

| Skill | When | Command |
| --- | --- | --- |
| `handoff_coordinator`, `spawn_agent`, `free-review` | With the skill `herdr` in the list. A run without `herdr` removes the kit's links. | `/handoff_coordinator`, `/spawn_agent`, `/free-review`. `agy` gets no `/tenantext:` name of them; see [the commands of the herdr skill](../herdr-setup.md#the-commands-of-the-herdr-skill). |
| `plain` | Always | `/plain` shows the state of the rule file `style.md` and prints the manual steps for `on` and `off`. See [Plain language on and off](#plain-language-on-and-off). |
| `ops-footer` | Always | `/ops-footer` prints the report of the status line. |

With the `walkr` module, it also links `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me` to the copies in `~/.agents/skills/` that the Walkr setup writes, because the Walkr skills in the clone are templates. The `agy` step runs after the `walkr` step, so these copies exist on a first install. A copy that does not exist gets no link and one line. A run with `agy` and without `walkr` removes these links of the kit. A link of the same form that the user made counts as the kit's.

### 3. Command rules

It sets the `hooks.json` key `tenant-kit`: a `PreToolUse` handler for `run_command` that applies the kit command rules.

### 4. OpenViking

It writes this part only when it finds a complete OpenViking Claude Code plugin, with its proxy and hook modules. The kit does not install the plugin. The installer and the hooks take the first complete folder in this order:

1. The folder in `AGY_OV_PLUGIN_ROOT`, when it is set. Then they check no other folder.
2. The local folder that the `openviking` marketplace of Claude Code names in `~/.claude/plugins/`.
3. The plugin folders outside the cache that `~/.claude/plugins/installed_plugins.json` names, from the newest version to the oldest.
4. The version folders in `~/.claude/plugins/cache/openviking/openviking-memory/`, from the newest to the oldest.

In each folder they look for the hook modules in `lib/` first, then in `scripts/shared/`. The hooks also set smaller recall values for `agy`; see [the variables](../../packages/agy/README.md#the-hooks).

- The `hooks.json` key `openviking` holds the session recall, the prompt recall and the capture.
- The entry `mcpServers.openviking` goes into `mcp_config.json`.
- Three read-only allow rules go into `~/.gemini/antigravity-cli/settings.json`.

Without the plugin, it writes none of them, removes its own older ones and says so in one line.

### 5. Sandbox rules

The terminal sandbox of `agy` hides `~/.config`, the host processes and the network. The installer writes rules into `permissions.allow` of `~/.gemini/antigravity-cli/settings.json`, by the chosen skills:

| Skill | Rules |
| --- | --- |
| `herdr` | Mounts of the herdr-skill config and state folders and of the herdr-core runtime folder (the installer's choice `<XDG_RUNTIME_DIR>/herdr-core`). A `command(python3 <dir>/<script>)` rule for each of the eight pane scripts. |
| `dummies` | A mount of the dummies-skill config folder. A `command(...)` rule for `page.py` and for `state.py status`. |
| `okknow` | `command(okknow read)`, `command(okknow ls)` and `command(okknow search)` |
| `heliumpublic` | `command(heliumpublic tab)`, `command(heliumpublic get)`, `command(heliumpublic snapshot)`, `command(heliumpublic screenshot)` and `command(heliumpublic open)`. These prefixes apply only when the installer selects the `heliumpublic` skill for `agy`. |
| `memory-search` | `command(node <dir>/search.mjs)` in the link folder and in the folder of the skill in the clone |
| `agent-mail` | `command(python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check)`, the read-only mail check. `send`, `claim`, `reply`, `close` and `init` keep the normal approval. |

- A skill place in `~/.gemini/config/skills/` that the installer skipped gets no rule with its path.
- The installer records each allow rule that it adds in `~/.gemini/config/tenant-kit-allow-rules.json`, and removes each recorded rule that it no longer writes. A rule that was in `permissions.allow` before is yours: the installer leaves it and does not record it.
- The rule file `tenant-kit.md` tells the agent to run these commands with `BypassSandbox`.

### 6. The status line

In the same write of `settings.json`, it sets the key `statusLine` to the `ops-footer` status line of the kit: the command `node --no-warnings <clone>/packages/agy/scripts/statusline-ops-footer.mjs`. It records the exact value in `~/.gemini/config/tenant-kit-statusline.json`.

- It sets the key only when it is absent or equal to the value of that record, so a move of the clone updates the path. A `statusLine` of yours stays, with one `skipped:` line, and the allow rules of step 5 still go in. A `statusLine` with the same command and a change of yours, for example `"enabled": false`, is yours.
- A `permissions` or `permissions.allow` of the wrong type stops the whole write of `settings.json`, the `statusLine` too.
- The status line shows the rows of the Pi footer: the model, Git, the context bar, the quota rows of the active Pi profile and the memory and service rows. It waits on no network call: it reads the cache `~/.cache/claude-pi-footer/` and refreshes it in a background run. Without the Pi package `@earendil-works/pi-tui` in `packages/tenantext/node_modules`, it shows one plain line.

See "The status line" in `packages/agy/README.md`.

### 7. Herdr, the shell and codemode

- When the `herdr` command is on `PATH`, it runs `herdr integration install antigravity-cli`.
- It warns when a shell start file holds the `PATH` line of the `agy` installer. That line can put plain `pi` and `claude` before the kit launchers. It changes no shell file.
- With the module `mcp-codemode` too, it gives `agy` the codemode server of the kit. See [codemode in agy](#codemode-in-agy).

## What the module never does

These limits respect the terms of the Antigravity service. The module installs files only.

- It never reads, copies, moves or prints the Antigravity login. The status line script never opens `settings.json` or a login file of `agy`.
- Under `~/.gemini/antigravity-cli/`, `settings.json` is the only existing file that it reads or edits, and only for `permissions.allow` and `statusLine`. It writes a backup and a temporary file beside it.
- No part of the kit runs `agy -p` or `agy acp` behind a model endpoint.
- It never writes the model of `agy`.

## Plain language on and off

The rule file `style.md` tells `agy` to write replies, documents, commits and tickets in plain language (ISO 24495-1:2023). `agy` puts it into each turn.

1. Type `/plain` in `agy`. It says whether the rules are on.
2. To switch them off, type `/plain off` and run the two commands that it prints, in their order. The first removes the link of the kit, or moves your own copy or link aside. The second puts a rule file with no text and the trigger `manual` in its place.
3. To switch them on again, type `/plain on` and run the two commands that it prints.

A change counts from the next turn, also in a running session. The rules stay off after an update of the kit, because the installer keeps a file of yours. The forms of roles and reports and the safety checks stay when the rules are off.

## Codemode in agy

With the modules `agy` and `mcp-codemode` (`install.sh --with agy,mcp-codemode,<your other modules and AWS rows>`), the `agy` step also installs the codemode MCP server of the kit, `packages/agy-codemode`. In it, the model writes a script that calls the MCP tools of the servers of your Pi profile, as with the Pi tool `codemode`. Only the output of the script reaches the model, and the `agy` prompt lists no tool of those servers.

A script reaches only the MCP tools of the listed servers: no file, no network, no shell and no environment value. The credentials of the servers stay in the server process. See `packages/agy-codemode/README.md`.

### Choose the servers and tools

The list file `~/.gemini/config/tenant-kit-codemode.json` names the servers of `<profile>/mcp.json` that a script reaches and, per server, the read-only tools:

| Server in the default list | Read-only tools |
| --- | --- |
| `okknow` | `search`, `audit`, `links` and `history` |
| `donsetch` | `web_fetch` and `web_search` |
| `grep` | `searchGitHub` |

Edit the file to add a server, for example `ha`, or a read-only tool. A tool that is not on the list asks, also a new tool of a server. The installer writes the file only when no file has that name. It never writes over it, and `remove` keeps it.

### Read a script before you approve it

The tool `codemode_read` runs a script that calls only read-only tools, with no question. For the tool `codemode`, `agy` asks before each script. The approval card shows only `codemode/codemode`, not the script.

Warning: do not answer with option 3. It writes `mcp(codemode/codemode)` to `permissions.allow` of `~/.gemini/antigravity-cli/settings.json`. Then `agy` asks for no later `codemode` script. `kit_agy.py plan` and `apply` print one `agy: warning:` line for each such rule; delete it by hand.

To read the script:

1. Press no key on the card. The first key can answer it.
2. Press `ctrl+o`. The history expands, and the call line shows the script as JSON, above the open card.
3. Answer with option 1 (allow this call) or option 2 (this conversation).

### What the installer writes for codemode

1. It checks that `node` can load the two dependencies of `packages/agy-codemode`. When one does not load, it runs `npm ci --ignore-scripts --omit=dev` there and checks again; this needs network access to the npm registry. When both load, it runs no `npm ci` and does not compare their versions with the lock file.
2. It writes the list file, when it is absent.
3. It writes the server entry `mcpServers.codemode` into `~/.gemini/config/mcp_config.json`, and the exact entry into the record `~/.gemini/config/tenant-kit-codemode-entry.json`. The entry names the list file and `<profile>/mcp.json` of the profile of the run. An entry `codemode` that is not the entry of the record is yours, also one of the same shape: it stays, and the installer writes no codemode entry and no rule.
4. It adds one allow rule, `mcp(codemode/codemode_read)`. The tool `codemode` gets no rule.

A run with `agy` and without `mcp-codemode` removes the server entry and the rule of the kit and keeps the list file.

## What was verified

Verified in a live `agy` session on Linux with `agy` 1.5.18, each without an approval question:

- the skills list with the kit skills;
- a command that the `PreToolUse` hook denied with the reason of the rule table;
- the context and the memories that the OpenViking hooks `SessionStart` and `PreInvocation` put into the session;
- the `find`, `search` and `read` tools of the `openviking` MCP server;
- the eight Herdr pane scripts and a live delegation to `claude`, `pi` and `agy`;
- `okknow read`, `okknow ls` and `okknow search`, and `page.py` of the skill `dummies`.

The installer tests ran with `agy` 1.5.15 on Linux, in scratch homes.

Not verified:

- the rows of the status line inside a running `agy` screen (the script ran with a synthetic input against a live Pi profile);
- the slash commands `/handoff_coordinator`, `/spawn_agent`, `/free-review`, `/plain` and `/ops-footer` in a live `agy` session;
- whether a skill name with a colon gives a slash command in `agy` (`agy plugin validate` accepts such a skill folder, and the documents of `agy` name no rule);
- the capture of the OpenViking hook `Stop`;
- macOS, and classic Herdr with an `agy` pane;
- a sandbox with other defaults than the mode `auto` of `agy` 1.5.18, and a mount rule for a folder that does not exist yet;
- whether `agy update` writes the installer `PATH` line again;
- a live `agy` session with the codemode server and the real servers, and the token cost of the tool descriptions in such a session.
