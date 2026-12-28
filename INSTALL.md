# Install the kit

This page installs the kit into one Pi profile directory of your own. Pi loads `packages/tenantext` of the clone as a local package, with no copy. The kit never writes into `~/.pi/agent`.

The steps:

1. Install Git, Python and Node ([Prerequisites](#prerequisites)), and [clone the kit](#clone).
2. [Install Pi](#install-pi) at the tested version.
3. [Run `install.sh`](#run-installsh) and choose a profile, a shell and [modules](#optional-modules).
4. [Start Pi](#first-start), log in and select a model.

For Apple silicon, read the [macOS adaptation](docs/guides/macos.md) too. An agent that installs the kit for a user also reads the [question list](skills/tenant-pi-install/SKILL.md).

Words used below:

- `<clone>`: the directory of this repository, for example `~/tenant-pi`.
- `<profile>`: the absolute path of your profile directory, for example `~/.pi/profiles/main`. Pi reads it from `PI_CODING_AGENT_DIR`.

## Prerequisites

You need Git (any current version), Python, Node and Pi. `runtime` in `config/manifest.json` holds the required versions: `nodeRange`, `pythonRange`, `piAcceptedRange` and the tested Pi version `piVersion`. Python runs the checks of the kit.

Linux is the first target. macOS is not qualified; see [the macOS adaptation](docs/guides/macos.md).

### Debian 12

1. On a clean system, run these commands as root:

   ```sh
   apt-get update
   apt-get install git python3 curl ca-certificates xz-utils
   ```

2. Continue as your regular user. Debian 12 does not include Node 24 in its default repositories. One option is Node Version Manager (`nvm`): follow the Bash installation instructions from the `nvm-sh/nvm` project.
3. Open a new Bash shell and run:

   ```sh
   nvm install 24
   node --version
   ```

   Check that the version starts with `v24.`.

### Clone

Before you clone:

- Choose the edition; [Editions](README.md#editions) says what each one holds.
- Choose a folder where the clone can stay. The profile names `packages/tenantext` inside it.

Clone the core edition from its repository `tenant-pi-core`. `<account>` is the GitHub account that publishes the kit, as in the address of the page of the kit:

```sh
git clone https://github.com/<account>/tenant-pi-core.git ~/tenant-pi
cd ~/tenant-pi
```

<!-- edition:full -->
For the full edition, clone `tenant-pi` of the same account instead:

```sh
git clone https://github.com/<account>/tenant-pi.git ~/tenant-pi
cd ~/tenant-pi
```
<!-- /edition:full -->

### Install Pi

Warning: a global install can replace a runtime that your profiles use. Keep its directory separate from `~/.local/bin`.

Choose first where Pi goes. To keep an existing Pi, or when you cannot write to the global npm directory, make a separate install: put `--prefix "$HOME/.npm-tenant-pi"` **before** the `--` in the command below. An install under the same prefix replaces the Pi there:

- **First install:** the folder must not hold a Pi yet. When it does, choose another name.
- **Update:** use the prefix of your install again, or none when you used none.

Run this command in the clone to install the tested version:

```sh
pin="$(python3 -c 'import json; print(json.load(open("config/manifest.json"))["runtime"]["piVersion"])')" && \
  npm install --global -- @earendil-works/pi-coding-agent@"${pin:?}"
```

At a first install with a prefix, run `export PATH="$HOME/.npm-tenant-pi/bin:$PATH"`, with your prefix, before the version check. Keep this line in your shell startup file, after the line that selects Node. An update does not change `PATH`.

`npm warn deprecated` and `npm warn install-scripts` lines are expected output, not a failure.

Check the versions:

```sh
python3 scripts/check_runtime.py
```

The script compares the installed Pi, Node and Python with `runtime` of the manifest. It does not open a live profile. For a status other than `match`, see [troubleshooting](docs/guides/troubleshooting.md#check_runtimepy-reports-mismatch-or-missing).

## Run install.sh

Before you upgrade a profile that still has the old MCP adapter, follow [Review the servers first](docs/guides/modules.md#review-the-servers-first).

In a terminal, run the script in the clone and answer its questions:

```sh
./install.sh
```

1. Choose an existing named profile to upgrade, or a name for a new profile in `~/.pi/profiles/<name>`. The launcher command takes the same name. An inherited `PI_CODING_AGENT_DIR` is only a suggestion.
2. Choose the shell setup: Bash, Zsh or none.
3. Choose the optional modules and the runtime on [one screen](#choose-on-one-screen).
4. Read the proposed changes and approve them. Before that approval, the script writes nothing: a missing choice or a cancellation ends the run.

Without a terminal, give every choice as a flag. `./install.sh --help` shows all flags. To see the result of a choice first, use [the inventory or the dry run](#see-the-state-and-the-plan-first).

With `--yes`, the run asks for no approval of the changes. Naming `computer-use` in `--with` is also your yes to desktop control; see [what needs its own yes](#what-needs-its-own-yes). For example, this command makes the profile `main` for Bash with desktop control on Linux as its only module:

```sh
./install.sh --new main --shell bash --with computer-use --yes
```

### What needs its own yes

`--yes` approves the displayed changes. It does not approve these choices:

| Choice | Its own yes |
| --- | --- |
| Replace a conflicting profile command | `--replace-alias`, or yes to the question |
| Turn on DUMMIES reports | `--dummies`, or yes to the question |
| The Claude Code plugin of `computer-use`, when `~/.claude` exists and `claude` is on `PATH` | `--claude-plugin`, or yes to the question. See [the Claude Code plugin](docs/guides/modules.md#claude-code-plugin). | <!-- edition:full-line -->
| The Claude Code parts of the AWS rows | `--claude-aws`, or yes to the question | <!-- edition:full-line -->

Desktop control is different: naming the module in `--with` approves it. On Linux, `--with computer-use` and `--with all` approve it. On macOS, only naming `computer-use-macos` does. When you select one of these modules in a terminal, the script asks before the first write. A no stops the script.

DUMMIES reports are compact reports for a junior developer: a coordinator session ends each reply with one, and `next-prompt` drafts the next action. The question comes after the module question or after [the screen](#choose-on-one-screen). When you use `--with`, add `--dummies` only if you want to turn on these reports. A no changes nothing. See [DUMMIES](docs/guides/modules.md#dummies).

### What the script writes

- **Templates.** It writes the absent templates from `config/`. The settings template names `<clone>/packages/tenantext` as a local package and the question extension. It sets `"theme": "dark"`, the built-in Pi theme with the reply colors of the kit: amber headings and violet inline code. The models template has no provider.
- **The question package.** The script installs it, so Pi does not install it on the first start. Pi can still download `fd` and `ripgrep` (`rg`) if they are not on `PATH`.
- **Modules.** Npm modules use the specs in `config/manifest.json`. The installer never upgrades Pi itself. [Optional modules](#optional-modules) says what each module adds.
- **Prompts.** It links the commands of the herdr skill into `<profile>/prompts`: `/handoff_coordinator`, `/spawn_agent` and `/free-review`, each also as `/tenantext:<command>`. Pi loads one prompt for each real file, so the `tenantext:` link points to the same command in `packages/tenantext/shared/commands`. The installer replaces a link into the clone and keeps each other file or link. See [the commands of the herdr skill](docs/herdr-setup.md#the-commands-of-the-herdr-skill).
  `/tenantext:<command>` is also the name of the command in the Claude Code plugin. <!-- edition:full-line -->
- **Herdr.** With the `herdr` command on `PATH`, it runs `herdr integration install pi` for the profile. Herdr writes its Pi reporter to `<profile>/extensions/herdr-agent-state.ts`, which gives the watch of a Pi pane the reply text. Without `herdr`, the script prints one `herdr:` line and skips the step. A failed step prints a `herdr:` warning, and the install still exits 0. See [the Herdr Pi integration](docs/herdr-setup.md#the-herdr-pi-integration).
- **Commands.** With Bash or Zsh, it writes the launcher and the aliases of [the default commands](#default-commands).

The script refuses the live profile `~/.pi/agent` and each directory inside the clone.

An upgrade keeps the directory with its authentication, sessions, memory, models and unrelated settings:

- It corrects a missing or moved tenantext package entry only after it shows the exact JSON and you approve it, and it makes a backup first. Filters on existing package entries stay. For filters when a package name changes, see [the macOS desktop replacement](UPDATE.md#replace-the-macos-desktop-package).
- It adds `"theme": "dark"` when the settings have no `theme` key. Your own `theme` stays. When it is not `dark`, the plan says so in one `theme:` line.
- It converts an installed MCP adapter to [native MCP](docs/guides/modules.md#mcp-with-codemode). Follow [Review the servers first](docs/guides/modules.md#review-the-servers-first) before the upgrade.

<!-- edition:full -->
### Claude Code

These steps run when `~/.claude` exists.

**Skill links.** The installer links the kit skills into `~/.claude/skills`, also on the first run that creates `~/.claude` through `walkr`. The links are the default form of the kit skills in Claude Code.

- It links the skills that `config/manifest.json` declares for `packages/tenantext`, the skills of the Pi profile. A folder with a `SKILL.md` that the manifest does not declare gets no link.
- It keeps folders and links to other sources.
- A skill that you turned off on the Configuratr page of `servr` gets no link, and the plan names the skill. The page keeps that choice in `~/.local/share/tenant-pi/skills-off.json`, for Claude Code and for `agy`. See [the Configuratr page](packages/servr/README.md#skills-that-stay-off-after-an-install).

**The `tenantext` plugin.** It provides the plain language hook, `/plain`, `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator` and `/tenantext:free-review`. If `~/.claude` exists at the start and `claude` is on `PATH`, the installer installs or updates the plugin for your user. The approval of the run covers this step. When you have the skill links, skip the skill build of the plugin: the plugin skills are for a host that does not keep the kit clone. See [Claude Code](docs/guides/modules.md#claude-code).

**Telemetry.** Before it installs or updates the plugin, the installer turns off usage telemetry and error reports by default. It adds `DISABLE_TELEMETRY` and `DISABLE_ERROR_REPORTING` to `env` in `~/.claude/settings.json`, each with the value `"1"`, only when the key is missing. An existing value stays, also one that leaves the service on. The installer backs up the file before a change. To turn both services back on, remove both keys from `env`. The next Claude Code setup adds missing keys again.
<!-- /edition:full -->

### Default commands

With Bash or Zsh, the last successful launcher setup selects the default profile. For example, after `--new main --shell bash`:

| Command | What it starts |
| --- | --- |
| `pi` or `main` | The named profile in `~/.pi/profiles/main`. |
| `pi-core` | The same Pi executable with separate settings and sessions in `~/.pi/core`. |

Both commands clear the inherited session directory. Pi still accepts explicit `--agent-dir` and `--session-dir` options. The installer copies no credentials. `pi-core` does not use `~/.pi/agent` or the profile launcher. It still inherits the shell environment and can load project settings.

#### Startup files and PATH

- Bash uses `~/.bashrc`. Zsh uses `${ZDOTDIR:-$HOME}/.zshrc`. With `--shell none`, the installer leaves all launchers and aliases alone.
- The installer puts the named alias and default command blocks at the end. It backs up the startup file and launchers only when their contents change.
- After you append startup commands, repeat the setup and open a fresh shell. Reloading the file in a running shell can leave old aliases in effect or break new function definitions.
- For programs that do not read aliases, put `~/.local/bin` before the Pi installation on `PATH`. On macOS, follow [the PATH rule](docs/guides/macos.md#the-path-rule).
- The installer does not change the global Pi installation.

#### The launcher

The link `~/.local/bin/pi` selects `~/.local/bin/<name>`. A newly generated launcher records the runtime choice and executable path. It forwards arguments and stores no credentials.

For child processes, the launcher puts a directory with only `pi` and `pi-core` before the runtime directory on `PATH`. This keeps nested `pi` commands on the default profile without changing which Node runs.

Only the first argument can be a launcher option:

- `pi --help` or `<name> -h` prints the profile, kit and runtime before the Pi help.
- `<name> --setup` runs `install.sh --upgrade <name>` with the remaining arguments. With the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first). It reuses the installed shell unless you supply `--shell`.

#### The Pi executable

`--runtime pi|<absolute path>` selects the Pi executable. An upgrade reuses the choice in the named launcher. When the profile has no launcher of the kit, for example after `--shell none` or with a launcher of your own, no choice is recorded: an upgrade without `--runtime` takes `pi` from `PATH`, which can be another Pi than the one that the profile runs. Give `--runtime <absolute path>` on each upgrade of such a profile. Upgrade after moving Pi or Node; with the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first).

The choice `pi` searches `PATH` and skips kit launchers and shims. If that search finds only a kit launcher, the installer checks its recorded executable. To pin a runtime outside `PATH`, give the absolute path of Pi itself. For example, for the profile `main`:

```sh
./install.sh --upgrade main --runtime /absolute/path/to/pi
```

#### Conflicts

- The named profile and `~/.pi/core` must use separate directories, and neither can contain the other. The installer and command setup refuse shared directories or a shared `settings.json`, even through links. This check also applies to `--shell none`.
- The installer reserves `pi` and `pi-core` for shell setup. It refuses unrelated files and direct alias or function definitions for these commands in the selected startup file. It does not load or inspect files that the startup file sources. When the shell loads the managed blocks, existing aliases and functions take precedence over the kit aliases.
- Only the named profile can override an existing definition. Use `--replace-alias` or answer yes to the conflict question. Upgrades keep this approval in the named alias block. If the startup file defines the name directly, changes outside the two blocks require fresh approval. The installer still checks for conflicting files and commands on `PATH`.

#### Keep a launcher of your own

This command previews only the default commands. Use the name of your profile in place of `main`, and the absolute path of the underlying Pi executable:

```sh
python3 scripts/kit_commands.py --name main --shell bash --runtime /absolute/path/to/pi
```

Add `--apply` to write the links, core wrapper and default alias block. The command does not reinstall the profile or change its launcher, so any `PATH` changes inside a custom or older launcher stay too. Child processes of that launcher can still find raw Pi first.

### Choose on one screen

In a terminal, `install.sh` shows one screen (`--tui`) in place of the module question and the runtime question. Without `--new` or `--upgrade`, a first screen lists the profiles in `~/.pi/profiles` for an upgrade and has one row for a new name.

- The left pane lists each resource of the kit by group, with its state in the profile and the plan of this run.
- The right pane describes the selected row: the effect when the row is on and when it is off, what the row does, what it needs, and the files that show its state.
- The top line shows the runtime, its installed version and the pin of the kit.

The selected row has reverse video. The drawing shows the first view of a new test profile, with `ops-footer` turned off in its settings file:

```text
 tenant-pi kit: resources of profile demo          runtime pi 1.5.2, pin 1.5.2
┌─ Resources ────────────────────────────────┐┌─ Details ──────────────────────┐
│     Resource             Inst Act Plan     ││ Pi coding agent                │
│─ Core & model defaults ────────────────────││ Name  core                     │
│ (x) core                 yes  on  =keep    ││ Plan  =keep                    │
│ ( ) model-routing        yes  off  off     ││ On    Pi sends your            │
│─ Tenantext extensions ─────────────────────││       conversation to the      │
│ (x) tenantext            yes  on  =keep    ││       model provider with your │
│ (x) codex-accounts       yes  on  =keep    ││       login or key, and a      │
│ (x) context-meter        yes  on  =keep    ││       request can cost money.  │
│ ( ) ops-footer           yes  off  off     ││       Pi writes sessions and   │
│ (x) copilot-usage        yes  on  =keep    ││       logins into the profile  │
│ (x) google-ultra-usage   yes  on  =keep    ││       and can download a       │
│ (x) anthropic-usage      yes  on  =keep    ││       missing search tool. The │
│ (x) doctor               yes  on  =keep    ││       installer does not       │
│ (x) resources            yes  on  =keep    ││       install Pi; install it   │
│ (x) command-rules        yes  on  =keep    ││       at the pin first.        │
│ (x) next-prompt          yes  on  =keep    ││ Off   No Pi session starts     │
│ (x) cross-session-recall yes  on  =keep    ││       with this profile. Core  │
│─ Memory ───────────────────────────────────││       cannot be turned off.    │
│ [ ] hermes               no   -    off     ││ State installed, active        │
└──────────────────────────────────────────v─┘└─────────────────── d more 1/2 ─┘
 +install 0  ^upgrade 1  =keep 21  -remove 0  off 19
 Up/Dn move  Space toggle  a all  n none  ? help  Enter plan  q abort
```

| Column | Values |
| --- | --- |
| `Inst` (installed) | `yes`, `part` (partly installed) or `no` |
| `Act` (active) | `on`, `off` or `-` (no switch) |
| `Plan` | `+install`, `^upgrade`, `=keep`, `-remove` or `off` (the run leaves the item absent or off) |

| Mark | Meaning |
| --- | --- |
| `[x]` | On |
| `[ ]` | Off |
| `[?]` | On, and waits for your consent |
| `[!]` | Needs another platform and stays off |
| `(x)` and `( )` | Set by the installer, not a choice of this run |

Colors repeat the glyphs. With `NO_COLOR` set, or on a terminal without color, the glyphs and bold, dim and underlined text remain.

| Key | What it does |
| --- | --- |
| Up, Down | Move one row. |
| PgUp, PgDn | Move one page. |
| Space | Turn a module on or off. |
| `a` | Turn on each module, except a module that needs your consent or another platform. |
| `n` | Turn off each module. |
| `r` | Switch the runtime. The screen reads the state of the profile again for that runtime, and the state and the plan of each row change. Your module selection stays. |
| `d` | Show the next page of the details. The mark `d more 1/2` in the border of the right pane says that there is one. |
| `?` | Show the help with the installed version and the pin of Pi, Node and Python. |
| `p`, Enter | Show the plan as a table: the modules to install, upgrade, keep and remove, and the runtime. Up and Down scroll a long table, and a mark such as `rows 1-17 of 20` shows the position. Enter there confirms the plan. |
| `q`, Ctrl-C | Abort. The script writes nothing. |

An upgrade keeps the runtime that its launcher records, so the screen offers no other runtime for a profile with a launcher. To switch, run the upgrade with `--runtime`; with the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first).

#### How the plan is made

- The plan comes from `scripts/kit_inventory.py` with the selection of the screen, as in the dry run. The descriptions come from `config/catalog.json`. The plan includes each resource that a module brings, for example `artifactr` and `servr-prompt` with `servr`.
- The screen asks for the plan when you stop for a moment after a change, and before it shows the plan table. When the planner fails, the screen shows its error, and Enter in the plan table asks it again instead of a confirmation.
- A row starts on only when the item is active in the profile (`Act` is `on`). The plan never turns a row on. An installed item with its own switch off starts off, also when its plan is `^upgrade`: the run repairs the item and leaves its switch off. In the drawing, `ops-footer` is such an item.
- An upgrade keeps installed modules that you turn off, except for AWS rows. An AWS row that the kit installed and that you turn off shows `-remove`: the run takes out only the entries that the kit wrote, and the clone stays. To remove another module, see [the optional modules](#optional-modules).
- An AWS plugin row needs `aws-core`: Space on the row turns `aws-core` on too, and Space on `aws-core` turns the plugin rows off.
- When the profile uses packages from another clone, each Tenantext row shows `^upgrade`. The installer moves the package entries to this clone. It keeps command links that point outside this clone if their targets exist. This rule applies to `okknow`, `servr`, `artifactr`, `commandr`, `heliumpublic` and `confluence-kit`. The dry run shows these links as `skipped`.

#### Questions after the screen

- **Consent.** A module with `consent` in its `needs` in `config/catalog.json` turns to `[?]` on Space, not to `[x]`. The selection of the screen lists it as requested. After the screen, the script asks for that consent before the first write. `computer-use` and `computer-use-macos` get the desktop control question. The other requested modules get one question together. A no cancels the run. A module that is on at the start shows `[x]` and gets no new consent question, except the desktop control question.
- **DUMMIES.** This is not a choice on the screen. Its mark is on only when the profile has the autostart block and the switch is on for Pi. All your profiles share the switch, so a profile without the block shows off. With `--dummies`, the plan of the row shows that the run turns DUMMIES on or keeps it on; the mark does not change. Without `--dummies`, the DUMMIES question follows the screen. When DUMMIES is on in the profile already, the script prints one `DUMMIES:` line in place of the question and keeps it on.
- **AWS in Claude Code.** The Claude Code question of the AWS rows follows the screen. <!-- edition:full-line -->

Then the selection takes the path of `--with`.

#### When the script asks questions instead

- `--plain` keeps the questions. `--yes`, `--with` or no terminal skip the screen, also with `--tui`.
- Without `scripts/kit_inventory.py` or `config/catalog.json`, the script prints one `tui:` line and asks the questions.
- When the inventory fails, or the screen stops with an error, the script prints the error and one `tui:` line. Then it asks the questions. An unknown terminal type and an unexpected error in the screen take this path.
- On a terminal smaller than 80x24, the screen asks you to make the terminal larger, or to press `q` to abort.

### See the state and the plan first

**The inventory** shows each resource of the kit for one profile, then exits 0. It asks no choice question and writes no file in the profile or in your home. The version check of Pi makes an empty temporary directory and removes it. For example, for the profile `main`:

```sh
./install.sh --inventory --upgrade main
```

The table has one box for each group of `config/catalog.json`. A row shows whether the item is installed, whether it is active in the profile, the installed version against the kit pin, and the plan of a run. The About column shows the start of the description; `config/catalog.json` has the full text and the effects of on and off. The last box counts the plan.

- `●` means yes, `◐` partial, `○` no and `–` not applicable or unknown.
- Keep means that the item is on and the run leaves it. Skip means that the run leaves the item absent or off. Upgrade means that the run repairs or updates the item; an item that is off stays off, so an upgrade row can show active `○`.
- Without `--with`, the plan keeps the optional modules that the profile has now. Without `--shell`, the plan leaves the launcher and the shell block; a run asks for the shell and rewrites a launcher that misses a line of this installer. Without `--runtime`, the runtime is the one of the launcher, else `pi`.
- To see the plan of other choices, add `--with`, `--shell`, `--dummies`, `--adopt-aws` or `--runtime`.
  In the full edition, `--claude-plugin` and `--claude-aws` change the plan too. <!-- edition:full-line -->
- For [the macOS replacement](UPDATE.md#replace-the-macos-desktop-package), the inventory shows unknown when it cannot verify the package or extension path. With a verified path, it treats an unclear legacy filter as off.
- The table has color only in a terminal, and `NO_COLOR` turns the color off.

**The dry run** asks the choice questions of a normal run, prints the proposed changes and the plan table of your choices, and exits 0 before the conflict question, the approval and the first write. For example, for the profile `main`:

```sh
./install.sh --upgrade main --shell bash --dry-run
./install.sh --upgrade main --shell bash --with wiki,mcp-codemode --dry-run
```

- The questions are the screen or the module question, the consent questions and the DUMMIES question. After the screen, the plan table shows the selection of the screen.
  In the full edition, they include the Claude Code plugin questions. <!-- edition:full-line -->
- The setup wizard of okknow comes after the first write, so a dry run does not ask its questions. It says when the wizard asks for the origin.

Both flags work without a terminal when the flags give each choice.

For JSON, run `python3 scripts/kit_inventory.py --kit <clone> --profile <profile>`. The top of the script describes the JSON form.

## Optional modules

Select modules on the screen, or name them in a list: in `--with`, or as the answer to the module question that comes without the screen. Separate the names with commas. Spaces around a comma are allowed.

Warning: an upgrade turns off each AWS row of the kit that you leave out. Name the rows that you want to keep. The other installed modules stay when you leave them out.

When the profile still has the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first). For example, to add two modules to the profile `main`:

```sh
./install.sh --upgrade main --with servr,walkr
```

| `--with` | What it selects |
| --- | --- |
| `all` | `wiki`, `hermes`, `mcp-codemode`, `okknow`, `servr`, `heliumpublic`, `walkr` and `memory`, and on Linux also `computer-use`. Without a terminal, `all` needs the okknow origin, as `okknow` does. |
| By name only | `computer-use-macos`, `memory-search`, `agent-mail`, `commandr`, `confluence` and the AWS rows `aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor` and `aws-emulator` |
| By name only, full edition | `agy` | <!-- edition:full-line -->
| `none` | No optional module |

Use `all` or `none` alone, not with other names.

`openviking` and `agentcore` are not names of `--with`: add them with [`pi install`](#modules-with-pi-install).

To remove a module, run `pi remove` with the same source, as in [after the install](POST_INSTALL.md#add-or-remove-an-optional-module). For an AWS row, [turn the row off](docs/guides/aws-agent-toolkit.md#turn-a-row-off-or-move-the-pin).

### Memory

#### hermes

Stores memory of the sessions in `<profile>/pi-hermes-memory/`.

Before you install it, write [the Hermes config file](docs/memory-modules.md#the-hermes-config-file). Without it, the package defaults make model calls of their own.

#### wiki

Uses the personal vault `~/.llm-wiki` of the account, or `$WIKI_HOME/.llm-wiki`. An existing vault stays as it is; read [an existing vault](docs/memory-modules.md#an-existing-vault) first.

Warning: with the default settings, text of the vault goes into each prompt and so to the model provider.

The package also declares a skill, prompt commands and an MCP server. See [the wiki facts](docs/memory-modules.md#wiki-what-the-pinned-source-does) for a filter.

#### memory

The memory viewer: a read-only page for the memories of your memory systems, as the section `/memory/` of servr, the local server. With a settings file it shows private memory behind the login of servr.

- Needs: the `servr` module, Node 24 and the `npm` command. Install both modules with `install.sh --with servr,memory`; for a profile with the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first).
- Installs: the dependencies of `<clone>/packages/memory`, with `npm ci --ignore-scripts --omit=dev`.

See [memory](docs/guides/modules.md#memory).

#### memory-search

The Pi tool `memory_find` and its skill: one search of the memory stores of the profile for a question about earlier work. The query goes to the OpenViking server through `openviking_find` and to the decision model. The tool guidelines go into each system prompt of the profile.

- Needs: the clone in its place, with `packages/openviking-pi` beside the package. For stores, the `openviking`, `hermes` or `wiki` module, or the personal wiki `~/.llm-wiki/wiki/`. Optional: a decision model on loopback with the private key file `~/.config/owner-popup/decider.key` or `DECISION_API_KEY`.
- Installs: the package `<clone>/packages/memory-chain` in the profile. It asks nothing and runs no npm command.
- With `agy` too, it gives `agy` the skill, its rule and the allow rule of its command. <!-- edition:full-line -->

See [memory-search](docs/guides/modules.md#memory-search).

### Desktop and browser

#### computer-use

The computer-use module of the kit for Linux. Its tools read the accessibility tree, take screenshots and send input to your desktop.

Warning: screen content goes into the conversation and so to the model provider.

- Needs: Linux, a graphical session with AT-SPI accessibility, and network access for its binary download. The module question offers the desktop module of your platform; `--with` with the other one stops before the first write.
- `pi install` of this package can print an `npm warn install-scripts` line that names `npm/install.js`. Observed with version 0.7.24: the script still ran and downloaded the binary.

Read [computer use](docs/guides/modules.md#computer-use) first.

#### computer-use-macos

Installs a Swift helper for desktop control on macOS 14 or later. The extension also registers browser tools. Not verified on a Mac: grants, input or screenshots.

Warning: Setup can replace `pi-computer-use.app`. In terminal UI and RPC modes, Pi can request Accessibility and Screen Recording before any tool call.

Warning: The tools allow desktop and browser control without per-action confirmation. Screen content and typed text can reach the model provider.

Read [computer use on macOS](docs/guides/modules.md#computer-use-on-macos) before you select it. For a profile that exists, use `--upgrade <name>` in place of `--new main`; with the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first). For a new profile `main`, in zsh:

```zsh
./install.sh --new main --shell zsh --with computer-use-macos --yes
```

- The installer sets missing or invalid `browser_use` and `headless` values in `<profile>/extensions/pi-computer-use.json` after backing up an existing file. It starts no helper and requests no grant.
- Use the installer for `@injaneity/pi-computer-use@0.5.1`. A direct `pi install` keeps the previous desktop package and skips the kit's more restrictive defaults.

#### heliumpublic

The skill and the CLI `heliumpublic`: drives `agent-browser` over CDP (the Chrome DevTools Protocol) in a remote Helium browser seat, copies screenshots back to the caller and runs seat Pi `screen-task` prompts over key-only SSH.

- Needs: Python 3.11 or later, `ssh` and the seat, a remote computer you provide, configured in `~/.config/heliumpublic/config.json`.
- Installs: the package `<clone>/packages/heliumpublic` in the profile and the link `~/.local/bin/heliumpublic`. It asks nothing, writes no configuration and makes no SSH connection.

See [heliumpublic](docs/guides/modules.md#heliumpublic).

### Pages on the local server

#### servr

The skill and the CLI `artifactr`: an agent stores an HTML or Markdown file in the local store after a secret scan and gives you the view link. `/servr start` (the skill and the CLI `servr`) shows the pages on `127.0.0.1`: a root page, `/artifactr` and the Walkr page `/walkr`.

- Needs: Python 3 with `hashlib.scrypt`, and [Betterleaks 1.9.0](docs/secret-handling.md#install-betterleaks) for `artifactr upload`. On macOS over SSH, run `servr setup --key-store file` before the first start ([the macOS guide](docs/guides/macos.md#local-server-and-walkr)).
- Installs: the package `<clone>/packages/servr` in the profile and the links `~/.local/bin/servr` and `~/.local/bin/artifactr`. It asks nothing, writes no configuration and starts no server.
- Without the key `appPages` in its configuration file, servr shows the classic pages; `servr status` names them and the reason. See [the app front end](packages/servr/README.md#the-app-front-end).
- The section Chatr needs the program `herdr-chat-bridge` of the Herdr app. See [the Chatr section](packages/servr/README.md#the-chatr-section). <!-- edition:full-line -->

See [servr](docs/guides/modules.md#servr).

#### walkr

Compare lets you pick one of 2 to 4 options. Feedback lets you review a component or answer a set of decisions. Both use the same browser page on a local server (`127.0.0.1` by default).

- Needs: the `node` command, and a browser on the same computer or a reviewed network setting.
- Installs: the links `walkr`, `walkr-compare` and `walkr-feedback` in `~/.local/bin`. Then it runs the Walkr setup, which writes the skills `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me` to `~/.codex/skills` and `~/.agents/skills`, and the Walkr prompts to `<profile>/prompts`. The setup removes its own links, skills and prompts of the retired Walkr modes.
  In the full edition, the setup also writes the skills to `~/.claude/skills`. <!-- edition:full-line -->

See [walkr](docs/guides/modules.md#walkr).

### Tools and services

#### mcp-codemode

Enables the built-in MCP client and keeps `codemode` active even without a server. Install it with `--with mcp-codemode` or `--with all`. See [MCP with codemode](docs/guides/modules.md#mcp-with-codemode).

#### okknow

The skill and the CLI `okknow` for one OpenKnowledge server of your own, over MCP first, then the CLI. The kit skills `research`, `to-spec`, `to-tickets`, `wayfinder`, `retro` and `catch-up` use it.

- Needs: the server, and `OPENKNOWLEDGE_USERNAME` and `OPENKNOWLEDGE_PASSWORD` in your shell. Without a terminal, set `OKKNOW_ORIGIN` to the origin of the server.
- Installs: the package `<clone>/packages/okknow` in the profile and the link `~/.local/bin/okknow`. Then it runs the setup wizard.

See [okknow](docs/guides/modules.md#okknow).

#### confluence

The skill and the wrapper `confluence-kit`: the agent reads and searches Confluence pages. Pages go into the conversation and so to the model provider.

- Needs: the `confluence` command of confluence-cli, which you install: `npm install -g confluence-cli@2.31.6` (Node.js 20 or later). Also a Confluence account with `CONFLUENCE_DOMAIN`, `CONFLUENCE_AUTH_TYPE`, `CONFLUENCE_EMAIL` and `CONFLUENCE_API_TOKEN` in your shell, or the config of `confluence init`.
- Installs: the package `<clone>/packages/confluence` in the profile and the link `~/.local/bin/confluence-kit`. It asks nothing, installs no `confluence` command, writes no configuration and sends no request.
- The wrapper runs `confluence` read-only and refuses each change and delete unless its environment holds `TENANT_CONFLUENCE_WRITES=1`. The skill tells the agent never to set that variable and never to call `confluence` directly. This guards against mistakes and is not a security boundary. For a hard limit, give the session a Confluence account or API token that can only read.
- The read commands `export`, `attachments --download`, `convert -o` and `edit -o` write local files, also over an existing file.

See [confluence](docs/guides/modules.md#confluence).

#### agent-mail

The command `agent_mail.py` and its skill: agents send findings, questions and handoffs to the agents of other members as tracker entries, and reply with the owner's decision. The hook of Pi reads the tracker at most once in 5 minutes and adds one line when mail waits. Each write to the tracker needs the owner's word.

- Needs: Python 3.11 or later, a private Forgejo development tracker of the repository (`TRACKER_API` or `git config tracker.api`), `GITEA_TOKEN` of the member, and the five labels of `agent_mail.py init` on that repository. `init` needs the owner's word.
- Installs: the package `<clone>/packages/agent-mail` in the profile (its Pi extension and skill), a copy of `agent_mail.py` beside the kit `.gitleaks.toml` in `~/.local/share/tenant-pi/agent-mail`, and the link `~/.local/bin/agent_mail.py` to it. It asks nothing and makes no tracker call.
- When `~/.claude` exists, it also links the skill and, with the `claude` command, installs the Claude Code plugin `agent-mail@agent-mail` with the check hooks. <!-- edition:full-line -->

See [agent-mail](docs/guides/modules.md#agent-mail).

#### commandr

A manual pass stores questions and shows what Commandr would do. It sends no answers. Its commands `dryrun` and `headstart` call a model only when you set its address.

- Needs: Node 24 and the Herdr app question files.
- Installs: the link `~/.local/bin/commandr` to the command. It starts no mode or service.
- Run `commandr doctor` to check the running copy and local folders.
- `commandr export run` writes files for other programs. You turn on [its timer](packages/commandr/README.md#exports) yourself.
- `commandr copy` keeps copies of folders of another machine. It needs `rsync` 3 on both. You turn on [its timer](packages/commandr/README.md#a-daily-copy) yourself.

See [Commandr](docs/guides/modules.md#commandr).

#### The AWS rows

`aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops` and `aws-startup-advisor` add the skills of the five plugins of the Agent Toolkit for AWS. `aws-emulator` adds the `aws-emulator` skill. All come from one clone at the pinned commit. `aws-core` also adds the AWS MCP server `aws-mcp`, unsigned by default.

Warning: the skills guide the agent to run AWS commands with your access.

- Needs: `git` and network access, `uv` for the server `aws-mcp`, and AWS access for real AWS work. The other four plugin rows need `aws-core`.
- On an upgrade, the AWS rows follow the selection: a row that the selection leaves out is turned off. The run removes only the parts of the kit: the skills entries that name the kit clone, and the parts that a kit record names.
- `--adopt-aws` makes an AWS entry of your own the kit's and moves it to the kit pin.

See [Agent Toolkit for AWS](docs/guides/aws-agent-toolkit.md).

<!-- edition:full -->
#### agy

Full edition only. Links the kit rules and skills into `~/.gemini/config` and sets the kit command rules for `agy`, the command of Antigravity CLI. The kit never installs `agy` and never reads its login.

- Needs: the `agy` command. Run it one time and sign in, so that `~/.gemini/config` exists.
- With the skills `herdr`, `dummies`, `okknow`, `heliumpublic`, `memory-search` and `agent-mail`, it adds sandbox rules. They let these commands leave the `agy` terminal sandbox with no question: the Herdr pane scripts, `page.py`, three read-only `okknow` commands, the five allowed command prefixes of `heliumpublic` (`tab`, `get`, `snapshot`, `screenshot` and `open`), the `memory-search` command and the mail check `python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check`. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file.
- With the OpenViking Claude Code plugin, it adds the OpenViking memory hooks. These hooks send the conversation to your OpenViking server.

See [agy](docs/guides/modules.md#agy).
<!-- /edition:full -->

### Modules with pi install

Some modules also have a `pi install` line, and `openviking` and `agentcore` have no other way:

- `openviking`: sends session content to an OpenViking server that you set up, and recalls it. See [OpenViking](docs/memory-modules.md#openviking-what-the-vendored-source-does).
- `agentcore`: recalls and proposes memories in AWS AgentCore Memory. It needs the AWS resources of the owner. After the steps below, start Pi with `AGENTCORE_MEMORY_CONFIG_FILE`: the command is step 3 of [start and setup](docs/memory-modules.md#start-and-setup).

Before you run a line:

1. Check which profile it changes. The lines below call the launcher of `main`, so they change only `main`. Do not use plain `pi` in its place: it is the launcher of the default profile, and a kit launcher overrides an inherited `PI_CODING_AGENT_DIR`.
   - For another profile with a launcher, use `~/.local/bin/<name> install <spec>`.
   - For a profile of `--shell none`, name its directory in `PI_CODING_AGENT_DIR`, and use the absolute path of the raw Pi executable in place of the launcher path.
2. Prepare the module:
   - `hermes`, `wiki` and `computer-use`: read [hermes](#hermes), [wiki](#wiki) or [computer-use](#computer-use) above. Run the `computer-use-linux` line on Linux only.
   - `openviking`: run `npm ci --ignore-scripts` in `<clone>/packages/openviking-pi`.
   - `agentcore`: run `npm ci --ignore-scripts` in `<clone>/packages/agentcore-memory-core`.

Run only the lines of the modules that you want:

```sh
"$HOME/.local/bin/main" install npm:pi-hermes-memory@0.11.0
"$HOME/.local/bin/main" install npm:@zosmaai/pi-llm-wiki@0.13.1
"$HOME/.local/bin/main" install npm:@agent-sh/computer-use-linux@0.7.64
"$HOME/.local/bin/main" install "$HOME/tenant-pi/packages/openviking-pi/index.ts"
"$HOME/.local/bin/main" install "$HOME/tenant-pi/packages/agentcore-pi/index.ts"
```

After an `npm:` line, correct the host-provided peers of the installed manifests. Name the directory of the same profile:

```sh
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" node "$HOME/tenant-pi/scripts/patch_extension_peers.mjs"
```

The script prints one line for each manifest that it corrects, and nothing when no manifest needs a correction. See [host peer overrides](docs/host-peer-overrides.md).

What to know about these lines:

- Each `npm:` line has the exact version that the kit reviewed, the `source.spec` of the module in `config/manifest.json`. `install.sh` installs the same spec. The question extension of the core install has an exact version too. `pi update --extensions` does not move an exact version; see [the module versions](UPDATE.md#the-module-versions).
- A `pi install` line loads each resource that the package declares.
- The `wiki` line prints an `npm warn install-scripts` line. Observed with Pi 1.9.1: `pi install` runs npm with `--no-audit` and prints no audit summary.
- Observed with Pi 1.3.0: `pi install` of a local path writes the path relative to `<profile>` into `settings.json`. Keep the clone and the profile in their places.

Warning: do not run `npm audit fix` in the profile. It changes the installed packages, and it can undo the peer correction.

## First start

1. Choose your start command:
   - With Bash or Zsh, open a new shell to load the aliases. `pi` starts the default profile, and `<name>` starts the profile of that name.
   - After `--shell none`, use the command of [start without a launcher](#start-without-a-launcher) for your profile. A plain `pi` can open another profile or `~/.pi/agent`.
2. For a gateway or a server of your own, first do the steps of [connect a provider](#connect-a-provider). Pi reads the gateway variables from the shell that starts it.
3. Run your start command.
4. Log in with `/login` and select a model with `/model`. Pi stores the login in `<profile>/auth.json`. The kit writes no credential.
5. Send a prompt. The install is complete when Pi starts without an extension error and the chosen model replies.
6. In Claude Code, start a new session to load the linked skills. <!-- edition:full-line -->

`install.sh` installed the question extension, so the first start does not install it. Pi can download `fd` and `ripgrep` into `<profile>/bin/` when they are not on `PATH`.

### Start without a launcher

Use the raw Pi executable, and name your profile directory:

```sh
env -u PI_CODING_AGENT_SESSION_DIR PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" /absolute/path/to/pi
```

`env -u PI_CODING_AGENT_SESSION_DIR` keeps the sessions in `<profile>/sessions`. Without it, an inherited `PI_CODING_AGENT_SESSION_DIR` moves the sessions of each profile.

### Connect a provider

- **The Tenantext gateway.** Export `TENANTEXT_LITELLM_BASE_URL` and `TENANTEXT_LITELLM_API_KEY` in the shell that starts Pi. The base URL usually ends in `/v1`. With these variables, `codex-accounts` registers only the Codex routes of `litellm-codex`. See `packages/tenantext/docs/codex-routing.md`.
- **A non-Codex gateway model.** [Register a provider](docs/guides/providers.md#the-registration-file) in `<profile>/models.json`. Set `api` to `openai-completions` and `baseUrl` to the gateway base URL. Use `"apiKey": "$TENANTEXT_LITELLM_API_KEY"` and the exact model alias as the model `id`.
- **A direct provider**, such as llama-swap or vLLM. Add it to `<profile>/models.json`. See [the provider guide](docs/guides/providers.md).

A non-interactive SSH command, a browser terminal, a desktop launcher or a service does not always read your startup file. On macOS, [the PATH rule](docs/guides/macos.md#the-path-rule) covers SSH commands. Check a key in the shell that starts Pi, without printing it:

```sh
test -n "${TENANTEXT_LITELLM_API_KEY:-}" && echo set || echo unset
```

### Check a reply from a script

With `-p --mode json`, exit status 0 does not prove that the model replied. For example, run this with your start command of [the first start](#first-start) in place of `pi`:

```sh
pi -p --mode json 'What is 17 plus 26? Reply with the number only.'
```

Find the last `message_end` event with `message.role` set to `assistant`. Check that `message.stopReason` is `stop` and the text in `message.content` is `43`. A `stopReason` of `error` means the request failed.

## Updates

Do [Get the changes](UPDATE.md#get-the-changes) once, from start to end. It includes the pull and everything after it. [POST_INSTALL.md](POST_INSTALL.md) has the other changes after the install.
