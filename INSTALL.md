# Install the kit

This page installs the kit into one Pi profile directory of your own. Pi loads `packages/tenantext` of the clone as a local package, with no copy. The kit never writes into `~/.pi/agent`.

The [question list](skills/tenant-pi-install/SKILL.md) is for an agent that installs the kit for a user. For Apple silicon, read the [macOS adaptation](docs/guides/macos.md) too.

Words used below:

- `<clone>`: the directory of this repository, for example `~/tenant-pi`.
- `<profile>`: the absolute path of your profile directory, for example `~/.pi/profiles/main`. Pi reads it from `PI_CODING_AGENT_DIR`.

## Prerequisites

`runtime` in `config/manifest.json` holds the required versions: `nodeRange`, `pythonRange`, `piAcceptedRange` and the tested Pi version `piVersion`. Python runs the checks of the kit. Git can be any current version. Linux is the first target. macOS is not qualified; see [the macOS adaptation](docs/guides/macos.md).

### Debian 12

On a clean system, run these commands as root:

```sh
apt-get update
apt-get install git python3 curl ca-certificates xz-utils
```

Continue as your regular user. Debian 12 does not include Node 24 in its default repositories.
One option is Node Version Manager (`nvm`). Follow the Bash installation instructions from the `nvm-sh/nvm` project.
Open a new Bash shell and run:

```sh
nvm install 24
node --version
```

Check that the version starts with `v24.`.

### Clone

Clone the core edition from its repository `tenant-pi-core`. `<account>` is the GitHub account that publishes the kit, as in the address of the page of the kit:

```sh
git clone https://github.com/<account>/tenant-pi-core.git ~/tenant-pi
cd ~/tenant-pi
```

<!-- edition:full -->
Clone the full edition from its own repository, `tenant-pi`, of the same account instead:

```sh
git clone https://github.com/<account>/tenant-pi.git ~/tenant-pi
cd ~/tenant-pi
```
<!-- /edition:full -->

Keep the clone in its place. The profile names `packages/tenantext` inside it.

### Install Pi

Warning: a global install can replace a runtime that your profiles use. Keep its directory separate from `~/.local/bin`.

For a separate install, put `--prefix "$HOME/.npm-global"` **before** the `--` in the command below. Use this option if you cannot write to the global npm directory.

Run this command in the clone to install the tested version:

```sh
pin="$(python3 -c 'import json; print(json.load(open("config/manifest.json"))["runtime"]["piVersion"])')" && \
  npm install --global -- @earendil-works/pi-coding-agent@"${pin:?}"
```

If you used that prefix, run `export PATH="$HOME/.npm-global/bin:$PATH"` before the version check. Keep this line in your shell startup file, after the line that selects Node.

The `npm install` command can print `npm warn deprecated` and `npm warn install-scripts` lines. They are expected output, not a failure.

Check the versions:

```sh
python3 scripts/check_runtime.py
```

The script compares the installed Pi, Node and Python with `runtime` of the manifest. It does not open a live profile. For a status other than `match`, see [troubleshooting](docs/guides/troubleshooting.md#check_runtimepy-reports-mismatch-or-missing).

## Run install.sh

`install.sh` installs the question package, so Pi does not install it on the first start. Pi can still download `fd` and `ripgrep` (`rg`) if they are not on `PATH`.

```sh
./install.sh
```

The script offers an upgrade of an existing named profile or a new alternate profile in `~/.pi/profiles/<name>`. It asks for shell setup and optional modules, then shows the proposed changes for approval. In a terminal, the optional modules and the runtime come on [one screen](#choose-on-one-screen). The inherited `PI_CODING_AGENT_DIR` is only a suggestion. Without a terminal, supply every choice through flags. Run `./install.sh --help` to see the flags.

The module question and `--with` accept a list of module names. Separate the names with commas. Spaces around a comma are allowed.

- `all` includes `wiki`, `hermes`, `mcp-codemode`, `okknow`, `servr`, `heliumpublic`, `walkr` and `memory`. It also includes `computer-use` on Linux.
- Select `computer-use-macos`, `memory-search`, `agent-mail`, `commandr` and `confluence` by name.
- The full edition also accepts `agy` by name. <!-- edition:full-line -->
- Select AWS modules by name: `aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor` and `aws-emulator`.

Without a terminal, `--with all` needs the okknow origin, as `--with okknow` does. Use `all` or `none` alone, not with other names. For example, to select only desktop control on Linux:

```sh
./install.sh --new main --shell bash --with computer-use --yes
```

On macOS 14 or later, read [computer use on macOS](docs/guides/modules.md#computer-use-on-macos) before selecting `computer-use-macos`.

Warning: Setup can replace `pi-computer-use.app`. In terminal UI and RPC modes, Pi can request Accessibility and Screen Recording before any tool call.

Warning: The tools allow desktop and browser control without per-action confirmation. Screen content and typed text can reach the model provider.

In zsh:

```zsh
./install.sh --new main --shell zsh --with computer-use-macos --yes
```

- `computer-use` is for Linux only, and `computer-use-macos` is for macOS only. The module question offers the module of your platform. On another platform the script stops before its first write.
- On Linux, `--with computer-use` and `--with all` approve desktop control. On macOS, only naming `computer-use-macos` in `--with` approves it. Interactive selection of a computer-use module asks for approval before the first write. A no stops the script.
- `computer-use-macos` sets missing or invalid `browser_use` and `headless` values in `<profile>/extensions/pi-computer-use.json` after backing up an existing file. The install starts no helper and requests no grant.
- `walkr` links `walkr`, `walkr-compare` and `walkr-feedback` into `~/.local/bin` and runs the Walkr setup. The setup writes `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me` to `~/.codex/skills` and `~/.agents/skills`, and the Walkr prompts to `<profile>/prompts`. It removes its own links, skills and prompts of the retired Walkr modes. It needs the `node` command. See [walkr](docs/guides/modules.md#walkr).
  In the full edition, the setup also writes the skills to `~/.claude/skills`. <!-- edition:full-line -->
- `memory` installs the dependencies of `<clone>/packages/memory` with `npm ci --ignore-scripts --omit=dev`. It needs `servr`, Node 24 and the `npm` command. servr, the local server, then shows the memory viewer as its section `/memory/`. See [memory](docs/guides/modules.md#memory).
- `commandr` links the dry-run command to `~/.local/bin/commandr`. It starts no mode or service. Select it explicitly on install or upgrade. Run `commandr doctor` to check the running copy and local folders. See [Commandr](docs/guides/modules.md#commandr).
- `agent-mail` adds the package `<clone>/packages/agent-mail` to the profile (its Pi extension and skill), writes a copy of `agent_mail.py` beside the kit `.gitleaks.toml` to `~/.local/share/tenant-pi/agent-mail`, and links `~/.local/bin/agent_mail.py` to it. It asks nothing and makes no tracker call. `--with all` leaves it out. See [agent-mail](docs/guides/modules.md#agent-mail).
  In the full edition, when `~/.claude` exists, it also links the skill and, with the `claude` command, installs the Claude Code plugin `agent-mail@agent-mail` with the check hooks. <!-- edition:full-line -->
- `memory-search` adds the package `<clone>/packages/memory-chain` to the profile: the Pi tool `memory_find` and its skill. It asks nothing and runs no npm command. See [memory-search](docs/guides/modules.md#memory-search).
  In the full edition, with `agy` too, it gives `agy` the skill, its rule and the allow rule of its command. <!-- edition:full-line -->
- `okknow` adds the package `<clone>/packages/okknow` to the profile, links the CLI to `~/.local/bin/okknow` and runs its setup wizard. Without a terminal, set `OKKNOW_ORIGIN` to the origin of your OpenKnowledge server. See [okknow](docs/guides/modules.md#okknow).
- `servr` adds the package `<clone>/packages/servr` to the profile and links the two CLIs to `~/.local/bin/servr` and `~/.local/bin/artifactr`. It asks nothing, writes no configuration and starts no server. See [servr](docs/guides/modules.md#servr).
  Without the key `appPages` in its configuration file, servr shows the classic pages; `servr status` names them and the reason. See [the app front end](packages/servr/README.md#the-app-front-end).
  In the full edition, the section Chatr needs the program `herdr-chat-bridge` of the Herdr app. See [the Chatr section](packages/servr/README.md#the-chatr-section). <!-- edition:full-line -->
- `heliumpublic` adds the package `<clone>/packages/heliumpublic` to the profile and links the CLI to `~/.local/bin/heliumpublic`. It asks nothing, writes no configuration and makes no SSH connection. See [heliumpublic](docs/guides/modules.md#heliumpublic).
- `confluence` adds the package `<clone>/packages/confluence` to the profile and links the wrapper to `~/.local/bin/confluence-kit`. It asks nothing, installs no `confluence` command, writes no configuration and sends no request. `--with all` leaves it out. See [confluence](docs/guides/modules.md#confluence).
- In the full edition, when `~/.claude` exists and the `claude` command is on `PATH`, the Claude Code plugin of `computer-use` needs a separate yes: `--claude-plugin`, or a yes to its own question. `--yes` does not give it. See [the Claude Code plugin](docs/guides/modules.md#claude-code-plugin). <!-- edition:full-line -->
- The AWS rows add the skills of the [Agent Toolkit for AWS](docs/guides/aws-agent-toolkit.md) from one clone at the pinned commit. With `aws-core`, they also add the server `aws-mcp`, unsigned by default. They need `git` and network access, and `aws-mcp` needs `uv`. The plugin rows need `aws-core`. On an upgrade, the AWS rows follow the selection. A row that the selection leaves out is turned off. The run removes only the parts of the kit: the skills entries that name the kit clone, and the parts that a kit record names. `--adopt-aws` makes an AWS entry of your own the kit's and moves it to the kit pin.
  In the full edition, the Claude Code parts of the AWS rows need their own yes: `--claude-aws`, or a yes to their question. `--yes` does not give it. <!-- edition:full-line -->

`--dummies` turns on DUMMIES reports for the profile: a coordinator session ends each reply with a compact report for a junior developer, and `next-prompt` drafts the next action. It needs its own yes: `--dummies`, or a yes to its question. The question comes after the module question or after [the screen](#choose-on-one-screen). When you use `--with`, add `--dummies` only if you want to turn on these reports. `--yes` does not give it, and a no changes nothing. See [DUMMIES](docs/guides/modules.md#dummies).

The script writes absent templates from `config/`. It refuses the live profile `~/.pi/agent` and each directory inside the clone. The settings template names `<clone>/packages/tenantext` as a local package and the question extension. It sets `"theme": "dark"`, the built-in Pi theme with the reply colors of the kit: amber headings and violet inline code. The models template has no provider.

When the `herdr` command is on `PATH`, the script runs `herdr integration install pi` for the profile. Herdr writes its Pi reporter to `<profile>/extensions/herdr-agent-state.ts`. With it, the watch of a Pi pane gets the reply text. Without `herdr`, the script prints one `herdr:` line and skips the step. A failed step prints a `herdr:` warning, and the install still exits 0. See [the Herdr Pi integration](docs/herdr-setup.md#the-herdr-pi-integration).

`--runtime pi|<absolute path>` selects the Pi executable. An upgrade reuses the choice in the named launcher. The choice `pi` searches `PATH` and skips kit launchers and shims. If that search finds only a kit launcher, the installer checks its recorded executable. Use the absolute path of Pi itself to pin a runtime outside `PATH`:

```sh
./install.sh --upgrade main --runtime /absolute/path/to/pi
```

Missing choices or cancellation exit before writes. `--yes` approves the displayed changes, but not a profile name conflict. Resolve that conflict separately with `--replace-alias` or an interactive yes.

### Default commands

With Bash or Zsh, the last successful launcher setup selects the default profile. For example, after `--new main --shell bash`:

| Command | What it starts |
| --- | --- |
| `pi` or `main` | The named profile in `~/.pi/profiles/main`. |
| `pi-core` | The same Pi executable with separate settings and sessions in `~/.pi/core`. |

Both commands clear the inherited session directory. Pi still accepts explicit `--agent-dir` and `--session-dir` options. The installer copies no credentials. Core does not use `~/.pi/agent` or the profile launcher. It still inherits the shell environment and can load project settings.

The named profile and `~/.pi/core` must use separate directories. Neither directory can contain the other. The installer and command setup refuse shared directories or a shared `settings.json`, even through links. This check also applies to `--shell none`.

The installer reserves `pi` and `pi-core` for shell setup. It refuses unrelated files and direct alias or function definitions for these commands in the selected startup file. It does not load or inspect files that the startup file sources. When the shell loads the managed blocks, existing aliases and functions take precedence over the kit aliases. With `--shell none`, the installer leaves all launchers and aliases alone.

Only the named profile can override an existing definition. Use `--replace-alias` or answer yes to the conflict question. Upgrades keep this approval in the named alias block. If the startup file defines the name directly, changes outside the two blocks require fresh approval. The installer still checks for conflicting files and commands on `PATH`.

Bash uses `~/.bashrc`. Zsh uses `${ZDOTDIR:-$HOME}/.zshrc`. The installer puts the named alias and default command blocks at the end. It backs up the startup file and launchers only when their contents change. After you append startup commands, repeat setup and open a fresh shell. Reloading the file in a running shell can leave old aliases in effect or break new function definitions. For programs that do not read aliases, put `~/.local/bin` before the Pi installation on `PATH`. On macOS, follow [the PATH rule](docs/guides/macos.md#the-path-rule). The installer does not change the global Pi installation.

To keep an existing custom launcher, preview only the default commands with the following command. Use the absolute path of the underlying Pi executable. Add `--apply` to write the links, core wrapper and default alias block without reinstalling the profile or changing its launcher. This preserves the launcher bytes, including any `PATH` changes inside a custom or older launcher. Its child processes can still find raw Pi first.

```sh
python3 scripts/kit_commands.py --name main --shell bash --runtime /absolute/path/to/pi
```

The installer writes absent templates and keeps the selected directory. It preserves authentication, sessions, memory, models and unrelated settings. A missing or moved tenantext package entry gets an exact JSON proposal and a backup before the approved change. The installer keeps filters on existing package entries. See [the macOS desktop replacement](UPDATE.md#replace-the-macos-desktop-package) for filters when the package name changes. An upgrade adds `"theme": "dark"` when the settings have no `theme` key. A `theme` value of the profile stays. When that value is not `dark`, the plan says so in one `theme:` line. Optional modules use the npm specs in `config/manifest.json`; the installer never upgrades Pi itself.

The link `~/.local/bin/pi` selects `~/.local/bin/<name>`. A newly generated launcher records the runtime choice and executable path. It forwards arguments and stores no credentials. For child processes, the launcher puts a directory with only `pi` and `pi-core` before the runtime directory on `PATH`. This keeps nested `pi` commands on the default profile without changing which Node runs.

Only the first argument can be a launcher option. `pi --help` or `<name> -h` prints the profile, kit and runtime before the Pi help. `<name> --setup` runs `install.sh --upgrade <name>` with the remaining arguments. It reuses the installed shell unless you supply `--shell`. Upgrade after moving Pi or Node.

<!-- edition:full -->
When `~/.claude` exists, the installer also links kit skills into `~/.claude/skills`. This includes the first run that creates `~/.claude` through `walkr`. These are the skills that `config/manifest.json` declares for `packages/tenantext`, the skills of the Pi profile. A folder with a `SKILL.md` that the manifest does not declare gets no link. The installer keeps folders and links to other sources. A skill that you turned off on the Configuratr page of `servr` gets no link: the page keeps that choice in `~/.local/share/tenant-pi/skills-off.json`, for Claude Code and for `agy`, and the plan names the skill. See [the Configuratr page](packages/servr/README.md#skills-that-stay-off-after-an-install). These links are the default form of the kit skills in Claude Code. The `tenantext` plugin for Claude Code is for the Simplified English hook, `/ste`, `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator` and `/tenantext:free-review`. If `~/.claude` exists at the start and `claude` is on `PATH`, the installer installs or updates this plugin for your user. The approval of the run covers this step. When you have the links, skip the skill build of the plugin. The plugin skills are for a host that does not keep the kit clone. See [Claude Code](docs/guides/modules.md#claude-code).

Before it installs or updates `tenantext` for Claude Code, the installer turns off usage telemetry and error reports by default. It adds `DISABLE_TELEMETRY` and `DISABLE_ERROR_REPORTING` to `env` in `~/.claude/settings.json`, each with the value `"1"`. It keeps existing values and backs up the file before a change. To turn both services back on, remove both keys from `env`. The next Claude Code setup adds missing keys again.
<!-- /edition:full -->

The installer links the commands of the herdr skill into `<profile>/prompts`: `/handoff_coordinator`, `/spawn_agent` and `/free-review`, each also as `/tenantext:<command>`. Pi loads one prompt for each real file, so the `tenantext:` link points to the same command in `packages/tenantext/shared/commands`. It replaces a link into the clone and keeps each other file or link. See [the commands of the herdr skill](docs/herdr-setup.md#the-commands-of-the-herdr-skill).
`/tenantext:<command>` is also the name of the command in the Claude Code plugin. <!-- edition:full-line -->

### Choose on one screen

The profile name is your choice, for example `xyz-pi`, and the launcher command takes the same name. Without `--new` or `--upgrade`, a first screen lists the profiles in `~/.pi/profiles` for an upgrade and has one row for a new name.

In a terminal, `install.sh` shows one screen (`--tui`). The screen replaces the module question and the runtime question. It reads the state of the profile with `scripts/kit_inventory.py` and the descriptions in `config/catalog.json`. The left pane lists each resource of the kit by group, with its state in the profile and the plan of this run. The right pane describes the selected row. It starts with the effect when the row is on and when it is off, then says what the row does. It also shows what the row needs and the files that show its state. The top line shows the runtime, its installed version and the pin of the kit. The selected row has reverse video. The drawing shows the first view of a new test profile, with `ops-footer` turned off in its settings file:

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

- `Inst` is `yes`, `part` (partly installed) or `no`. `Act` is `on`, `off` or `-` (no switch). `Plan` is `+install`, `^upgrade`, `=keep`, `-remove` or `off` (the run leaves the item absent or off).
- `[x]` is on and `[ ]` is off. `[?]` is on and waits for your consent. `[!]` needs another platform and stays off. `(x)` and `( )` are set by the installer, not a choice of this run.
- Colors repeat the glyphs. With `NO_COLOR` set, or on a terminal without color, the glyphs and bold, dim and underlined text remain.
- Up and Down move one row, and PgUp and PgDn move one page. Space turns a module on or off. `a` turns on each module, except a module that needs your consent or another platform. `n` turns off each module. `?` shows the help with the installed version and the pin of Pi, Node and Python.
- The plan comes from `scripts/kit_inventory.py` with the selection of the screen, as in the dry run. It includes each resource that a module brings, for example `artifactr` and `servr-prompt` with `servr`. The screen asks for it when you stop for a moment after a change, and before it shows the plan table. When the planner fails, the screen shows its error, and Enter in the plan table asks it again instead of a confirmation.
- `r` switches the runtime. The screen then reads the state of the profile again for that runtime, and the state and the plan of each row change. Your module selection stays. An upgrade keeps the runtime that its launcher records, so the screen offers no other runtime for a profile with a launcher. To switch, run the upgrade with `--runtime`.
- When the details do not fit, the mark `d more 1/2` shows in the border of the right pane. `d` shows the next page.
- `p` and Enter show the plan as a table: the modules to install, upgrade, keep and remove, and the runtime. Up and Down scroll a long table, and a mark such as `rows 1-17 of 20` shows the position. Enter there confirms the plan. `q` aborts, and the script writes nothing.
- An AWS plugin row needs `aws-core`: Space on the row turns `aws-core` on too, and Space on `aws-core` turns the plugin rows off.
  In the full edition, the Claude Code question of the AWS rows follows the screen. <!-- edition:full-line -->

A row starts on only when the item is active in the profile (`Act` is `on`). The plan never turns a row on. An installed item with its own switch off starts off, also when its plan is `^upgrade`. Then the run repairs the item and leaves its switch off. In the drawing, `ops-footer` is installed with its switch off, so its row starts off and the run leaves it off.

When the profile uses packages from another clone, each Tenantext row shows `^upgrade`. The installer moves the package entries to this clone. It keeps command links that point outside this clone if their targets exist. This rule applies to `okknow`, `servr`, `artifactr`, `commandr`, `heliumpublic` and `confluence-kit`. The dry run shows these links as `skipped`.

The consent rule: a module with `consent` in its `needs` in `config/catalog.json` turns to `[?]` on Space, not to `[x]`. The selection of the screen lists it as requested. After the screen, the script asks for that consent before the first write. `computer-use` and `computer-use-macos` get the desktop control question, as after the module question. The other requested modules get one question together. A no cancels the run. A module that is on at the start shows `[x]`. It gets no new consent question, except the desktop control question.

DUMMIES is not a choice on the screen. Its mark shows the state of the profile: on only when the profile has the autostart block and the switch is on for Pi. The switch is shared by all your profiles, so a profile without the block shows off. With `--dummies`, the plan of the row shows that the run turns DUMMIES on or keeps it on. The mark does not change. Without `--dummies`, the DUMMIES question follows the screen. When DUMMIES is on in the profile already, the script prints one `DUMMIES:` line in place of the question and keeps it on. Then the selection takes the path of `--with`.

An upgrade keeps installed modules that you turn off, except for AWS rows. Every upgrade converts an installed adapter to [native MCP](docs/guides/modules.md#mcp-with-codemode). An AWS row that the kit installed and that you turn off shows `-remove`: the run takes out only the entries that the kit wrote, and the clone stays. To remove another module, see [the optional modules](#optional-modules).

`--plain` keeps the questions. `--yes`, `--with` or no terminal skip the screen, also with `--tui`. Without `scripts/kit_inventory.py` or `config/catalog.json`, the script prints one `tui:` line and asks the questions. When the inventory fails, or the screen stops with an error, the script prints the error and one `tui:` line. Then it asks the questions. An unknown terminal type and an unexpected error in the screen take this path. An abort on the screen with `q` or Ctrl-C cancels the run. On a terminal smaller than 80x24, the screen asks you to make the terminal larger, or to press `q` to abort.

To see the state and the plan without the screen, use `--inventory`. It shows each resource of the kit for one profile, then exits 0. It asks no choice question and writes no file in the profile or in your home. The version check of Pi makes an empty temporary directory and removes it.

```sh
./install.sh --inventory --upgrade main
```

The table has one box for each group of `config/catalog.json`. A row shows whether the item is installed, whether it is active in the profile, the installed version against the kit pin, and the plan of a run. `●` means yes, `◐` partial, `○` no and `–` not applicable or unknown. For [the macOS replacement](UPDATE.md#replace-the-macos-desktop-package), the inventory shows unknown when it cannot verify the package or extension path. With a verified path, it treats an unclear legacy filter as off. The About column shows the start of the description; `config/catalog.json` has the full text and the effects of on and off. The last box counts the plan. Keep means that the item is on and the run leaves it; skip means that the run leaves the item absent or off. Upgrade means that the run repairs or updates the item; an item that is off stays off, so an upgrade row can show active `○`. Without `--with`, the plan keeps the optional modules that the profile has now. Without `--shell`, the plan leaves the launcher and the shell block; a run asks for the shell and rewrites a launcher that misses a line of this installer. Add `--with`, `--shell`, `--dummies`, `--adopt-aws` or `--runtime` to see the plan of other choices.
In the full edition, `--claude-plugin` and `--claude-aws` change the plan too. <!-- edition:full-line -->
Without `--runtime`, the runtime is the one of the launcher, else `pi`. The table has color only in a terminal, and `NO_COLOR` turns the color off.

`--dry-run` asks the choice questions that a normal run asks before its first write. These are the screen or the module question, the consent questions and the DUMMIES question.
In the full edition, they include the Claude Code plugin questions. <!-- edition:full-line -->
The setup wizard of okknow comes after the first write. So a dry run does not ask its questions; it says when the wizard asks for the origin. It prints the proposed changes and the plan table of your choices, then exits 0 before the conflict question, the approval and the first write. After the screen, the plan table shows the selection of the screen.

```sh
./install.sh --upgrade main --shell bash --dry-run
./install.sh --upgrade main --shell bash --with wiki,mcp-codemode --dry-run
```

Both flags work without a terminal when the flags give each choice. `python3 scripts/kit_inventory.py --kit <clone> --profile <profile>` prints the same state as JSON. The top of the script describes the JSON form.

## Optional modules

The examples assume that `main` is the default profile or that `pi` is the raw executable. A kit launcher overrides an inherited `PI_CODING_AGENT_DIR`. To select another profile, use `~/.local/bin/<name> install <spec>`. Run only the lines of the modules that you want.

```sh
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" pi install npm:pi-hermes-memory@0.11.0
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" pi install npm:@zosmaai/pi-llm-wiki@0.13.1
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" pi install npm:@agent-sh/computer-use-linux@0.7.64
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" pi install "$HOME/tenant-pi/packages/openviking-pi/index.ts"
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" pi install "$HOME/tenant-pi/packages/agentcore-pi/index.ts"
```

After an `npm:` line, correct the host-provided peers of the installed manifests:

```sh
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" node "$HOME/tenant-pi/scripts/patch_extension_peers.mjs"
```

The script prints one line for each manifest that it corrects, and nothing when no manifest needs a correction. See [host peer overrides](docs/host-peer-overrides.md).

| Module | Before the line | What it does |
| --- | --- | --- |
| `mcp-codemode` | Use `--with mcp-codemode` or `--with all`. See [MCP with codemode](docs/guides/modules.md#mcp-with-codemode). | Enables the built-in MCP client and keeps `codemode` active even without a server. |
| `hermes` | Write [the Hermes config file](docs/memory-modules.md#the-hermes-config-file); without it, the package defaults make model calls of their own. | Stores memory of the sessions in `<profile>/pi-hermes-memory/`. |
| `wiki` | Read [an existing vault](docs/memory-modules.md#an-existing-vault). | Uses the personal vault `~/.llm-wiki` of the account, or `$WIKI_HOME/.llm-wiki`. An existing vault stays as it is. With the default settings, text of the vault goes into each prompt and so to the model provider. |
| `computer-use` | Read [computer use](docs/guides/modules.md#computer-use). The module needs Linux, a graphical session with AT-SPI accessibility, and network access for its binary download. | The official computer-use module of the kit for Linux. Its tools read the accessibility tree, take screenshots and send input to your desktop. Screen content goes into the conversation and so to the model provider. |
| `computer-use-macos` | Read [computer use on macOS](docs/guides/modules.md#computer-use-on-macos). Use `install.sh --with computer-use-macos` on macOS 14 or later. | Installs a Swift helper for desktop control. The extension also registers browser tools. Not verified on a Mac: grants, input or screenshots. |
| `okknow` | An OpenKnowledge server of your own, and `OPENKNOWLEDGE_USERNAME` and `OPENKNOWLEDGE_PASSWORD` in your shell. Install it with `install.sh --with okknow`; it has no `pi install` line. See [okknow](docs/guides/modules.md#okknow). | The skill and the CLI `okknow` for that one server, over MCP first, then the CLI. The kit skills `dummies`, `research`, `to-spec`, `to-tickets`, `wayfinder`, `retro` and `catch-up` use it. |
| `servr` | Python 3 with `hashlib.scrypt`, and [Betterleaks 1.9.0](docs/secret-handling.md#install-betterleaks) for `artifactr upload`. On macOS over SSH, run `servr setup --key-store file` before the first start ([the macOS guide](docs/guides/macos.md#local-server-and-walkr)). Install it with `install.sh --with servr`; it has no `pi install` line. See [servr](docs/guides/modules.md#servr). | The skill and the CLI `artifactr`: an agent stores an HTML or Markdown file in the local store after a secret scan and gives you the view link. `/servr start` (the skill and the CLI `servr`) shows the pages on `127.0.0.1`: a root page, `/artifactr` and the Walkr page `/walkr`. |
| `heliumpublic` | Python 3.11 or later, `ssh` and a remote Helium browser seat (a remote computer you provide) configured in `~/.config/heliumpublic/config.json`. Install it with `install.sh --with heliumpublic`; it has no `pi install` line. See [heliumpublic](docs/guides/modules.md#heliumpublic). | The skill and the CLI `heliumpublic`: drives `agent-browser` over CDP (the Chrome DevTools Protocol) in the seat, copies screenshots back to the caller and runs seat Pi `screen-task` prompts over key-only SSH. |
| `confluence` | The `confluence` command of confluence-cli, which you install: `npm install -g confluence-cli@2.31.6` (Node.js 20 or later). A Confluence account with `CONFLUENCE_DOMAIN`, `CONFLUENCE_AUTH_TYPE`, `CONFLUENCE_EMAIL` and `CONFLUENCE_API_TOKEN` in your shell, or the config of `confluence init`. Install it with `install.sh --with confluence`; it has no `pi install` line. `--with all` leaves it out. See [confluence](docs/guides/modules.md#confluence). | The skill and the wrapper `confluence-kit`: the agent reads and searches Confluence pages. The wrapper runs `confluence` read-only and refuses each change and delete unless its environment holds `TENANT_CONFLUENCE_WRITES=1`. The skill tells the agent never to set that variable and never to call `confluence` directly; this guards against mistakes and is not a security boundary. For a hard limit, give the session a Confluence account or API token that can only read. The read commands `export`, `attachments --download`, `convert -o` and `edit -o` write local files, also over an existing file. Pages go into the conversation and so to the model provider. |
| `memory` | The `servr` module, Node 24 and the `npm` command. Install it with `install.sh --with servr,memory`; it has no `pi install` line. See [memory](docs/guides/modules.md#memory). | The memory viewer: a read-only page for the memories of your memory systems, as the section `/memory/` of servr, the local server. With a settings file it shows private memory behind the login of servr. |
| `memory-search` | Keep the clone in place with `packages/openviking-pi` beside the package. For stores, the `openviking`, `hermes` or `wiki` module, or the personal wiki `~/.llm-wiki/wiki/`; optional, a decision model on loopback with `DECISION_API_KEY`. Install it with `install.sh --with memory-search`; it has no `pi install` line. `--with all` leaves it out. See [memory-search](docs/guides/modules.md#memory-search). | The Pi tool `memory_find` and its skill: one search of the memory stores of the profile for a question about earlier work. The query goes to the OpenViking server through `openviking_find` and to the decision model; the tool guidelines go into each system prompt of the profile. |
| `commandr` | Node 24 and the Herdr app question files. Use `install.sh --with commandr`, not `pi install`. See [Commandr](docs/guides/modules.md#commandr). | A manual pass stores questions and shows what Commandr would do. It sends no answers. |
| `agent-mail` | Python 3.11 or later, a private Forgejo development tracker of the repository (`TRACKER_API` or `git config tracker.api`), `GITEA_TOKEN` of the member, and the five labels of `agent_mail.py init` on that repository; `init` needs the owner's word. Install it with `install.sh --with agent-mail`; it has no `pi install` line. `--with all` leaves it out. See [agent-mail](docs/guides/modules.md#agent-mail). | The command `agent_mail.py` and its skill: agents send findings, questions and handoffs to the agents of other members as tracker entries, and reply with the owner's decision. The hook of Pi reads the tracker at most once in 5 minutes and adds one line when mail waits. Each write to the tracker needs the owner's word. |
| `walkr` | The `node` command, and a browser on the same computer or a reviewed network setting. Install it with `install.sh --with walkr`; it has no `pi install` line. See [walkr](docs/guides/modules.md#walkr). | Compare lets you pick one of 2 to 4 options. Feedback lets you review a component or answer a set of decisions. Both use the same browser page on a local server (`127.0.0.1` by default). |
| `agy` | Full edition only. The `agy` command of Antigravity CLI: run it one time and sign in, so that `~/.gemini/config` exists. Install it with `install.sh --with agy`. It has no `pi install` line. `--with all` leaves it out. See [agy](docs/guides/modules.md#agy). | Links the kit rules and skills into `~/.gemini/config` and sets the kit command rules for `agy`. With the skills `herdr`, `dummies`, `okknow`, `heliumpublic`, `memory-search` and `agent-mail`, it adds sandbox rules: these let the Herdr pane scripts, `page.py`, three read-only `okknow` commands, the five allowed command prefixes of `heliumpublic` (`tab`, `get`, `snapshot`, `screenshot` and `open`) the `memory-search` command and the mail check `python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check` leave the `agy` terminal sandbox with no question. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file. With the OpenViking Claude Code plugin, it adds the OpenViking memory hooks. These hooks send the conversation to your OpenViking server. The kit never installs `agy` and never reads its login. | <!-- edition:full-line -->
| `openviking` | `npm ci --ignore-scripts` in `<clone>/packages/openviking-pi`, and an OpenViking server that you set up. | Sends session content to that server and recalls it. See [OpenViking](docs/memory-modules.md#openviking-what-the-vendored-source-does). |
| `agentcore` | `npm ci --ignore-scripts` in `<clone>/packages/agentcore-memory-core`, and the AWS resources of the owner. | Recalls and proposes memories in AWS AgentCore Memory. Start Pi with `AGENTCORE_MEMORY_CONFIG_FILE`; see [start and setup](docs/memory-modules.md#start-and-setup). |
| `aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor`, `aws-emulator` | `git`, network access, and `uv` for the server `aws-mcp`. AWS access for real AWS work. Install them with `install.sh --with`; they have no `pi install` line. `--with all` leaves them out. See [Agent Toolkit for AWS](docs/guides/aws-agent-toolkit.md). | The skills of the five plugins of the Agent Toolkit for AWS and the `aws-emulator` skill, from one clone at the pinned commit. `aws-core` adds the AWS MCP server `aws-mcp`, unsigned unless AWS credentials are found. The skills guide the agent to run AWS commands with your access. |

- Each `npm:` line has the exact version that the kit reviewed, the `source.spec` of the module in `config/manifest.json`. The question extension of the core install has an exact version too. `pi update --extensions` does not move an exact version; see [the module versions](UPDATE.md#the-module-versions).
- The `computer-use` line can print an `npm warn install-scripts` line that names `npm/install.js`. Observed with version 0.7.24: the script still ran and downloaded the binary.
- `install.sh --with computer-use` installs the same spec, from `config/manifest.json`. Do not run the line on a platform other than Linux.
- Use the installer for `@injaneity/pi-computer-use@0.5.1`. A direct `pi install` keeps the previous desktop package and skips the kit's more restrictive defaults.
- A `pi install` line loads each resource that the package declares. The `wiki` package declares a skill, prompt commands and an MCP server too; see [the wiki facts](docs/memory-modules.md#wiki-what-the-pinned-source-does) for a filter.
- The `wiki` line prints an `npm warn install-scripts` line. Observed with Pi 1.9.1: `pi install` runs npm with `--no-audit` and prints no audit summary. Do not run `npm audit fix` in the profile: it changes the installed packages, and it can undo the peer correction.
- Observed with Pi 1.3.0: `pi install` of a local path writes the path relative to `<profile>` into `settings.json`. Keep the clone and the profile in their places.
- To remove a module, run `pi remove` with the same source.

## First start

After loading the aliases, run `pi`. For a manual start without a launcher, use the raw Pi executable in the following command:

```sh
env -u PI_CODING_AGENT_SESSION_DIR PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" /absolute/path/to/pi
```

- `env -u PI_CODING_AGENT_SESSION_DIR` keeps the sessions in `<profile>/sessions`. Without it, an inherited `PI_CODING_AGENT_SESSION_DIR` moves the sessions of each profile.
- `install.sh` installed the question extension, so the first start does not install it.
- Pi can download `fd` and `ripgrep` into `<profile>/bin/` when they are not on `PATH`.
- Log in with `/login` and select a model with `/model`. Pi stores the login in `<profile>/auth.json`. The kit writes no credential.
- For the Tenantext gateway, export `TENANTEXT_LITELLM_BASE_URL` and `TENANTEXT_LITELLM_API_KEY` in the shell that starts Pi. The base URL usually ends in `/v1`. With these variables, `codex-accounts` registers only the Codex routes of `litellm-codex`. See `packages/tenantext/docs/codex-routing.md`.
- For a non-Codex gateway model, [register a provider](docs/guides/providers.md#the-registration-file) in `<profile>/models.json`. Set `api` to `openai-completions` and `baseUrl` to the gateway base URL. Use `"apiKey": "$TENANTEXT_LITELLM_API_KEY"` and the exact model alias as the model `id`.
- For a direct provider, such as llama-swap or vLLM, add it to `<profile>/models.json`. See [the provider guide](docs/guides/providers.md).
- A non-interactive SSH command, a browser terminal, a desktop launcher or a service does not always read your startup file. On macOS, [the PATH rule](docs/guides/macos.md#the-path-rule) covers SSH commands. Check a key in the shell that starts Pi, without printing it: `test -n "${TENANTEXT_LITELLM_API_KEY:-}" && echo set || echo unset`.
- In Claude Code, start a new session to load the linked skills. <!-- edition:full-line -->

The install is complete when Pi starts without an extension error and the chosen model replies to a prompt.

With `-p --mode json`, exit status 0 does not prove that the model replied. For example, run:

```sh
pi -p --mode json 'What is 17 plus 26? Reply with the number only.'
```

Find the last `message_end` event with `message.role` set to `assistant`. Check that `message.stopReason` is `stop` and the text in `message.content` is `43`. A `stopReason` of `error` means the request failed.

## Updates

Run `git pull` in the clone. [Refresh installed copies](UPDATE.md#refresh-installed-copies), including the Walkr skills, before `/reload` in each Pi session. When the Pi version changed, quit each open Pi session and start it again instead of `/reload`. See [UPDATE.md](UPDATE.md) and [POST_INSTALL.md](POST_INSTALL.md).
In the full edition, the refresh also covers the Claude Code plugins. <!-- edition:full-line -->
