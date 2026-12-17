# Module guide

`<pin>` is `runtime.piVersion` in `config/manifest.json`. Read that field for the current value.

Each component of `config/manifest.json` is one module of the kit. The core install of [install.sh](../../INSTALL.md#run-installsh) loads `core`, every component of `packages/tenantext` and the question extension. See [the optional modules](../../INSTALL.md#optional-modules) for each install command. For `servr` and `walkr`, use `install.sh` instead of `pi install`. In a terminal, `install.sh` shows each module on [one screen](../../INSTALL.md#choose-on-one-screen), with its state, its plan and the effect of on and off.

The manifest is the state of this release. It is not a claim that a module works on a clean client.

## Status labels

The manifest has two statuses. This guide maps them to two labels.

| Label | Meaning | From |
| --- | --- | --- |
| `unverified` | The kit checks the module offline. No accepted live trial proves that it works in a Pi session. | Manifest status `tested` or `unverified`. |
| `ready` | The module passed an accepted live trial on the qualified platform. | No module has this label in this release. |

The manifest status `tested` means: the pin and the structure passed an offline review. It does not mean a clean-client trial. The manifest status `unverified` means: the entry names its `gaps`, the facts that no test proves. So both map to `unverified`.

## Components

Each entry of `components` in `config/manifest.json` holds the source and its pin, the `requires` IDs, the `env` names, the status, the gaps and the resources of one component. The folder of an in-tree component is the `source.path` of its entry under `packages/`, with the docs of the package. [The privacy guide](privacy.md) names the credentials and the requests of the components that send data.

Observed with Pi 1.1.0: the first launch downloaded `fd` and `ripgrep` into `<profile>/bin/`.

Rule from the Pi 1.1.0 source: Pi checks each tool in `<profile>/bin/` first, then on the `PATH`. It checks `fd` locally and `fd` or `fdfind` on the `PATH`. For `ripgrep`, it checks `rg` in both places. At the start of an interactive session, Pi downloads only a missing tool. If both tools are available, Pi downloads neither. With both on the `PATH`, Pi creates no `bin/` in a new profile. The download needs network access. Without network access, Pi warns that the download failed and continues. With offline mode enabled, Pi warns and skips the download.

"Source reading" means a fact read in the source code of the package, not seen at run time.

Facts that hold for every component:

- An in-tree (`tree`) module points at the package directory of the clone by its path. Keep the clone in place.
- `copilot-usage`, `anthropic-usage` and `doctor` read login files, environment tokens and the `gh` login of the account. When a login exists, they send its token to the usage endpoint of the provider (source reading). Switch them off with `/resources` when you do not agree to that.
- [`google-ultra-usage`](../../packages/tenantext/docs/google-ultra-usage.md) shows the monthly allowance in the Pi footer and with `/usage`. It sends the access token of the Pi `google-ai-ultra` login to Google. Without this login it sends nothing. Disable the meter with `/resources` to stop these requests.
- `end-turn-dialog` can add one model request before a reply ends. It needs dummies on and a coordinator role from Herdr. It skips unknown roles, task sessions and turns that already called the question tool, even on cancel. Pi needs an active `ask_user_question` tool and a user interface. The full edition also has a Claude Code Stop hook for `AskUserQuestion`. Set `TENANTEXT_END_TURN_DIALOG=off` before launch to disable both reminders. The agent still asks about ready actions.
- `report-colors` fades the context text below Owner and Agent actions in Pi. Each bullet mark lines up with the first letter after the label. Inline code and bullet marks keep their theme colors. Pi changes neither the saved text nor the model input. The Claude Code plugin uses the same alignment. agy sets its own indent.
- `next-prompt` shows the next action of the final dummies report as faint text in the empty editor of a coordinator session. It makes no model call and no request; see [its document](../../packages/tenantext/docs/next-prompt.md).
  It needs DUMMIES on for Pi; see [DUMMIES](#dummies).
- `command-rules` blocks a shell command that matches a deny rule. The first rule denies `find / *` and sends the agent to `rg`. In Pi and Claude Code, it denies `credsync allow` as the command to run, not a mention in an argument. It accepts executable paths, leading assignments, and one `sudo` or `env` prefix with options and assignments. Only the owner approves projects, in an owner terminal. With the same prefixes, it denies the AWS CLI read of a Secrets Manager secret value (`secretsmanager` with `get-secret-value` or `batch-get-secret-value`), also with global options before the service or the operation. The rule is in each profile, with or without an AWS row: the rule table cannot depend on a module. It makes no model call and no request.
  It also adds `/bash-mode on|off`: for the rest of the session, `edit`, `write`, `grep`, `find` and `ls` leave the active tools and `read` reads only images. While it is on, the agent gets the script rule: repeated work with logic goes into Python scripts in `~/.local/share/tenant-pi/scripts`. Claude Code and `agy` have the same command, and `agy` gets no script rule; see [bash-mode](../../packages/tenantext/README.md#bash-mode).
- `context-window`: At session start and on model selection, `TENANTEXT_CONTEXT_WINDOW` can lower the window only for `TENANTEXT_LIMITS_MODEL` (`provider/model`). Other models keep their configured windows. Switching back restores the pane limits. Neither setting changes the profile. For limits by role, see the [Herdr model table](../../packages/tenantext/skills/herdr/SPAWN.md#model-table).
- `settled-compact`: The default is 400,000 tokens after a run settles, except in print and JSON modes. `TENANTEXT_COMPACT_AT_TOKENS` changes this default. `0` or `off` disables it. For `TENANTEXT_LIMITS_MODEL` only, `TENANTEXT_PANE_COMPACT_AT_TOKENS` instead triggers a summary at a completed turn, even during a run.
- `hide-huggingface` hides Pi's built-in Hugging Face provider from `/login`, `/model`, `/scoped-models`, and `pi --list-models` by registering a native replacement with no auth methods and no models. It makes no network request.
- `bench-meter` shows speed bars below the editor for Pi benchmark runs: decode, prefill and draft acceptance of the last request, the session maximum and token-weighted average of decode and prefill, and the run time. It is off unless Pi's command line loads it with `-e` or `TENANTEXT_BENCH_METER` is `on`. It only reads events and writes one `bench-meter` session entry for each model request. See [the extension document](../../packages/tenantext/docs/bench-meter.md).
- `cross-session-recall` keeps each interactive input in one SQLite store of the user, shared by all Pi profiles of that user: `~/.local/share/tenant-pi/cross-session-recall/history.sqlite3` (or below `$XDG_DATA_HOME`), or the directory in `CROSS_SESSION_RECALL_DIR`. It copies the inputs of an old store in `~/.pi/agent/cross-session-recall` one time and leaves that directory unchanged. It seeds the Up/Down history of the editor and adds `/recall [query]` and `/recall-clear`. The inputs are clear text, readable by the user only; see [its document](../../packages/tenantext/docs/cross-session-recall.md).

Warning: the command guard is not a security boundary. A root agent with intent can bypass it through another spelling, a script file, quoted `bash -c`, or a direct write.

Source documents: [in-tree packages](../packages.md), [memory modules](../memory-modules.md), [providers](providers.md).

## DUMMIES

The `dummies` skill is installed with the kit and is off by default. `install.sh --dummies`, or a yes to its question, turns it on for the profile. After the profile step, the installer runs the script of the skill:

```sh
PI_CODING_AGENT_DIR=<profile> python3 <clone>/packages/tenantext/skills/coordinator-skills/dummies/scripts/state.py on --harness pi --autostart
```

- The state file `~/.config/dummies-skill/state.json` (in `XDG_CONFIG_HOME` when it is set) records on or off for each harness. Every Pi profile of the user shares it.
- The autostart block is a marked block in the instruction file of the profile: the first that exists of `AGENTS.override.md`, `AGENTS.md`, `AGENTS.MD`, `CLAUDE.md` and `CLAUDE.MD`, in the order of `state.py`. When none exists, the script creates `AGENTS.md`. It appends the block when the file has no block. Each new coordinator session reads the block and starts the report form.
- `state.py log off` turns off the entry on the page `DUMMIES` for each harness; the reports stay. `log on` (the default) turns it on again.
- A repeat install finds the block and changes neither file.
- The inventory and the installer screen show DUMMIES on for a profile only when the profile has the block and the state file says on for Pi. A profile without the block shows off, also when the switch is on for Pi. After the screen, a profile with DUMMIES on gets no DUMMIES question.
- The completion report shows the line of `state.py status` and the file that got the block.
- The installer never turns DUMMIES off and does not change the Claude Code state or `~/.claude/CLAUDE.md`. For Claude Code, run `state.py on --harness claude --autostart`. To turn DUMMIES off for Pi, run the same line with `off --harness pi`. It turns Pi off for every profile and removes the block from every profile that got one.

## The Tenantext path

The Tenantext path is the components of `packages/tenantext`, with or without the gateway route.

| Item | Requirement | Source |
| --- | --- | --- |
| Pi | `<pin>`. Each component keeps the gap `pi_line_unqualified`. | `config/manifest.json`, `packages/tenantext/README.md` |
| Node | The `engines` range of the package | `packages/tenantext/package.json`; the kit range is `runtime.nodeRange` in `config/manifest.json` |
| Source | `packages/tenantext` in the kit clone | [in-tree packages](../packages.md) |
| Gateway | `TENANTEXT_LITELLM_BASE_URL` with the `/v1` URL and `TENANTEXT_LITELLM_API_KEY`, exported in the shell that starts Pi | [the first start](../../INSTALL.md#first-start) |

The native terminal interface stays. Pi loads each Tenantext component as a normal extension or skill through one `packages` entry of the profile settings. The kit installs no wrapper program, no other interface and no copy of the extensions.

With both gateway names set, the `codex-accounts` extension registers the provider `litellm-codex`; `packages/tenantext/docs/codex-routing.md` names its models. Select one with `/model`. Not verified: a reply through a real gateway with a profile of this kit.

## Optional modules in short

- **Memory** (`hermes`, `wiki`, `openviking`, `agentcore`): each one stores or sends text of the sessions. Ask about storage and recall before you install one. Read [memory modules](../memory-modules.md) first. With `wiki`, read [an existing vault](../memory-modules.md#an-existing-vault): the profile uses an existing vault as it is.
- **MCP with codemode** (`mcp-codemode`): the built-in MCP client and the `codemode` tool of Pi. Read [MCP with codemode](#mcp-with-codemode) first.
- **Own packages and directories**: add a Pi package that you maintain with `pi install <path>`, or a skills directory to the `skills` list of the profile settings.
- **Agent fan-out**: no subagents module exists. Use the Herdr skill of `packages/tenantext`. Pi inside Herdr is not qualified. The Herdr application is a host tool that the kit does not install. Read [Herdr and the question tool](../herdr-setup.md) first.
- **Questions** (`questions`): the Pi extension with the `ask_user_question` tool, in the core install. It needs an interactive session. Without it, a skill asks in plain text. It is not an extension for Claude Code.
- **Computer use** (`computer-use`): control of the desktop on Linux. Ask about desktop control before you install it. Read [computer use](#computer-use) first.
- **Computer use on macOS** (`computer-use-macos`): control of the desktop on a Mac. Ask about desktop control before you install it. Read [computer use on macOS](#computer-use-on-macos) first.
- **OpenKnowledge** (`okknow`): the skill and the CLI for one OpenKnowledge server of the user. Read [okknow](#okknow) first.
- **servr** (`servr`): the local server servr with its CLI, and the skill and the CLI `artifactr` that store an HTML or Markdown file on this computer, or over SSH on another one, and give the view link. Read [servr](#servr) first.
- **Helium browser seat** (`heliumpublic`): the skill and the CLI for a configured remote Helium browser seat over SSH, with `agent-browser`, screenshot copy-back and a seat Pi screen task. Read [heliumpublic](#heliumpublic) first.
- **Confluence pages** (`confluence`): the skill and the wrapper `confluence-kit` for the `confluence` command of confluence-cli, which you install. The agent reads and searches pages; the wrapper refuses writes unless `TENANT_CONFLUENCE_WRITES=1`, a guard against mistakes and not a security boundary. Default off. Read [confluence](#confluence) first.
- **Walkr** (`walkr`): Compare lets you pick one of 2 to 4 options. Feedback lets you review a component or answer a set of decisions on the same page. Read [walkr](#walkr) first.
- **Memory viewer** (`memory`): a read-only page for the memories of your memory systems, as the section `/memory/` of servr, the local server. It can show private memory. Read [memory](#memory) first.
- **Memory search** (`memory-search`): the Pi tool `memory_find` and its skill, one search of the memory stores of the profile for a question about earlier work. It sends the query to those stores and, when one is set up, to a decision model. Default off. Read [memory-search](#memory-search) first.
- **Agent mail** (`agent-mail`): the command `agent_mail.py` and its skill send findings between the agents of team members as entries of the private development tracker; hooks add one line to the session when mail waits. Default off. Read [agent-mail](#agent-mail) first.
- **Antigravity CLI** (`agy`, full edition only): the kit rules, skills and command rules for the `agy` command, and the OpenViking memory hooks with the OpenViking Claude Code plugin. With `mcp-codemode` too, the codemode server of the kit for `agy`. `--with all` leaves it out. Read [agy](#agy) first.
- **Agent Toolkit for AWS** (`aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor`, `aws-emulator`): the AWS skills of the five plugins and the `aws-emulator` skill from one clone at the pinned commit, the server `aws-mcp` with `aws-core`, and the Claude Code plugins after their own yes. They need `git`, network access and `uv`. Read [Agent Toolkit for AWS](aws-agent-toolkit.md) first.

## Computer use

The `computer-use` module is agent-sh `computer-use-linux` 0.7.64, the npm package `@agent-sh/computer-use-linux`. It is the current official computer-use module of tenant-pi for Linux. Its manifest status is `unverified`. For macOS, see [computer use on macOS](#computer-use-on-macos). The qualification of the kit installs the pinned spec without its install script and loads the extension and the skill in a profile of `install.sh`. No test of the kit runs a tool on a desktop; the manifest gaps name the open facts.

Against 0.7.49, the verified npm tarballs leave the installer, extension loader, MCP client bundle and tool schemas unchanged. Version 0.7.50 adds an optional HTTP MCP listener and updates `rustix` to 1.1.6. Version 0.7.51 fixes AT-SPI application ownership, unmatched-pid scoping and background-action readback. Version 0.7.59 keeps the same default tool names and installer. It adds background pointer input on KDE Plasma. Against 0.7.59, version 0.7.62 keeps the installer and adds the default tool `run_batch`, which runs up to 100 desktop tool calls in one call and cannot call `run_shell` or `js`. It also adds the tree options `tree_detail` and `max_tree_bytes`, and an opt-in `js` REPL on stdio only. The REPL runs JavaScript on the host as the user of the MCP server; it starts only with `COMPUTER_USE_LINUX_ENABLE_REPL=1` or `COMPUTER_USE_LINUX_REPL_ONLY=1`, and the kit sets neither. The Pi extension still starts stdio MCP, not HTTP. Version 0.7.64 adds `paste_fallback` to `type_text` on GNOME Wayland. It defaults to off. A clipboard paste confirms dispatch, not the contents of the field.

Warning: `mcp --listen` exposes desktop tools over plain HTTP. The kit does not enable it.

The upstream listener requires a bearer token, checks `Host`, rejects `Origin`, and refuses shell-enabled mode. It needs TLS before it crosses a trust boundary. These source checks are not a runtime qualification of HTTP or desktop access.

Since 0.7.48, tree results include `snapshot_id`. Pass it with tree-based actions and `get_tree_page` to reject a replaced snapshot before input. Without it, indices refer to the latest tree. Full capture-space coordinates and direct AT-SPI identifiers do not use this check. These are upstream source facts, not desktop test results.

The package gives Pi native tools and a skill. The tools read the AT-SPI accessibility tree, take screenshots and list windows. They also send clicks, keys and text to the desktop of the user. Screenshots and accessibility trees that a tool returns go into the conversation, and so to the model provider.

The module needs these things:

- Linux on x64 or arm64. The `package.json` of the package sets `os` to `linux`, so npm refuses another platform.
- A graphical session with the AT-SPI accessibility bridge, and an input backend. When `ydotool` is absent and the session bus answers that it has no RemoteDesktop portal, as on wlroots compositors such as Sway, labwc, river or cage, `wtype` sends `press_key` chords since 0.7.36 (from the package README, not run). Since 0.7.47 a coordinate pointer action on Wayland needs `/dev/uinput` or the RemoteDesktop portal; since 0.7.48, targeted scrolling sends movement and wheel events through the same uinput device, without `ydotool`. `ydotool` remains an untargeted-scroll route (from the README and release notes, not run). The kit does not install these backends. The doctor tool of the package names each blocker. Its setup tools can turn on AT-SPI and install a GNOME Shell extension; they change the desktop settings of the user.
- The postinstall download. The script `npm/install.js` of the npm package downloads the release binaries of the same version from GitHub. It checks each binary against its published `.sha256` file. The install needs network access.

Without the downloaded binary, the extension looks for `COMPUTER_USE_LINUX_BIN`, then for `computer-use-linux` on `PATH` (source: the Pi setup reference of the package skill). To get the binary again, run `pi remove` with the same source, then the `computer-use` line again.

To install the module in a Pi profile:

1. Run `install.sh --with computer-use` (see [install.sh](../../INSTALL.md#run-installsh)), or the `computer-use` line of [the optional modules](../../INSTALL.md#optional-modules). Both use the exact version, so `pi update --extensions` does not move it. On a platform other than Linux, `install.sh` stops before its first write.
2. Type `/reload` in the Pi session. Pi loads the loader tool `computer_use_linux_tools`.
3. Run `/tenantext-doctor`. It reports the installed version against the kit pin, the binary, and the blockers and warnings of the doctor of the package. It changes no desktop setting.
4. Or ask the agent to load and call the doctor tool: `computer_use_linux_tools({ tools: ["doctor"] })`, then `computer_use_linux_doctor({})`. The `readiness` block of the reply names each blocker.

### Claude Code plugin

Claude Code uses the same package as a plugin, `computer-use-linux@computer-use-linux`. When `~/.claude` exists and the `claude` command is on `PATH`, `install.sh --with computer-use` offers the plugin after a separate yes:

- `--claude-plugin` on the command line is that yes. `--yes` does not give it.
- In a terminal without `--claude-plugin`, the installer asks one question before it changes the profile.
- Without a terminal and without `--claude-plugin`, the installer prints one line and installs no plugin.

With the yes, the installer runs the two commands of the README of the package:

```sh
claude plugin marketplace add agent-sh/computer-use-linux
claude plugin install computer-use-linux@computer-use-linux
```

When the marketplace exists from an earlier run, the add can fail. The installer then continues with the plugin install when `claude plugin marketplace list` names the marketplace.

Then it reads the plugin version from `claude plugin list --json` and compares it with the kit pin. It prints a difference; it does not hide one. A failed plugin step ends the installer with exit 1 after the profile and the alias are in place.

The kit does not pin the plugin version. Decision of this release:

- The marketplace gives its newest release, so a later install or update can give a version after the kit pin. The installer reports that difference.
- The plugin launcher downloads the release binaries of its own version into `~/.cache/computer-use-linux/plugin/` at the first start. It needs `curl` or `wget`.
- To run the binary of the kit pin from the plugin, set `COMPUTER_USE_LINUX_BIN`. Its value is the absolute path of that binary.
  - Set it in the environment that starts Claude Code. The plugin launcher then starts that binary and downloads nothing (source reading of the launcher of version 0.7.24).
  - The binary of a Pi profile is `<profile>/npm/node_modules/@agent-sh/computer-use-linux/npm/bin/computer-use-linux-linux-<arch>`. `<arch>` is `x64` or `arm64`.
  - The skill text of the plugin still comes from the plugin version.
  - The Pi extension reads the same variable first. Pi panes started from that environment use the same binary.
- Not verified: a marketplace source fixed to a release tag. The kit does not use one.

Start a new Claude Code session after the install. Each new session then has the desktop tools.

### Herdr panes

Each new Pi pane of a profile with the module, and each new Claude Code pane with the plugin, has the desktop tools. The Herdr skill removes them from the read roles: `spawn.py` starts a `researcher`, `scout` or `reviewer` pane without them. A `coordinator` or `worker` pane keeps them. A read role does not need to act on the desktop, and the screen content of a desktop tool goes to the model provider. [Start an agent](../../packages/tenantext/skills/herdr/SPAWN.md) gives the options and the way to keep the tools for one task.

### A new version

The pin moves in three places: the manifest spec, the line of each Pi profile, and the Claude Code plugin. `pi update --extensions` does not move the exact spec of a profile line. [The computer-use version](../../UPDATE.md#the-computer-use-version) gives the steps.

## Computer use on macOS

The `computer-use-macos` module is the npm package `@amaster.ai/pi-computer-use` 0.1.46, a Pi extension for Cua Driver 0.65.0, with the skill `computer-use`. On macOS, npm installs its optional runtime `@amaster.ai/pi-computer-use-cua-driver-darwin-universal` 0.1.5. That runtime holds `CuaDriver.app` of the upstream release, signed by upstream (bundle ID `com.trycua.driver`), as a universal binary for Apple silicon (arm64) and Intel (x86_64). The `Info.plist` of the app names macOS 13.0 as the minimum. Its manifest status is `unverified`.

An [install on Apple silicon](macos.md#observed-install) included this module. Not verified: desktop control and the macOS grants. The checks of the kit are source checks only: the exact pin, the install into a profile, the default settings and the extension load. The qualification step of the update path installs and loads the module only when it runs on macOS. The live desktop qualification waits for a Mac check that the owner approves.

The package gives Pi native `computer_use_*` tools. The tools list apps and windows, read the accessibility tree of a window, take screenshots, and send clicks, keys, text and drags to a window. Screenshots, accessibility text and the text that the agent types go into the conversation, and so to the model provider.

Read the [open gaps](#open-gaps) before you install. Cua Driver sends telemetry by default, and no opt-out for the bundled copy is proven. The model can also activate the tool groups that the `core` profile hides.

### Install

1. Run `./install.sh --with computer-use-macos` in zsh (see [install.sh](../../INSTALL.md#run-installsh)). `--with computer-use-macos` is your yes to desktop control. After `computer-use-macos` as an answer to the module question, the script asks about desktop control first. On Linux the script stops before its first write.
2. Type `/reload` in the Pi session. Pi loads the extension.
3. Run `/tenantext-doctor`. It reports the installed version against the kit pin, the bundled `CuaDriver.app` and the settings. It starts no driver, so it does not check the macOS grants.

The install and the extension load start no driver and ask for no macOS grant. The package has no install script. The extension starts `CuaDriver.app` through LaunchServices at the first `computer_use_*` tool call. That call asks macOS for the Accessibility and Screen Recording grants for `CuaDriver.app`, not for the terminal. Grants that exist already raise no new dialog.

The installer writes this block into the profile settings. A value that you set already stays.

```json
{
  "pi-computer-use": {
    "mode": "bundled",
    "toolProfile": "core",
    "confirmAppLaunch": true,
    "confirmDangerousActions": true
  }
}
```

The extension reads this block from the `settings.json` of the profile (`PI_CODING_AGENT_DIR`). A key there wins over the same key in `~/.pi/agent/settings.json`. A key that only `~/.pi/agent/settings.json` sets applies too. This fact comes from the source of `@amaster.ai/pi-shared` 0.1.38; it is not verified on a Mac. That version rejects malformed or unreadable settings and null sections instead of using defaults. Fix invalid settings before reloading. The kit's settings block stays unchanged.

Version 0.1.38 also returns sanitized error categories and browser recovery hints. A failed request can have an unknown execution outcome. Read the current target state before retrying an action. Version 0.1.40 sends vision requests through Pi's model registry when available. Version 0.1.42 reports a driver refusal as a tool failure and gives recovery steps for stale targets. Version 0.1.43 moves the bundled runtime to Cua Driver 0.65.0 and runs a separate connection for named sessions: use the same session label for the launch of a browser and for its later calls. Version 0.1.44 loads the MCP client at the first driver connection. Version 0.1.45 limits `list_sessions` to 1 to 100 records and reports the session expiry with your `sessionIdleTimeoutSeconds`. Version 0.1.46 returns the error text of the driver in a failed tool result, up to 4096 bytes, in place of a fixed message; a failed preflight adds the standard error output of the driver process. That text goes into the conversation, and so to the model provider. The skill, the tool list and the approval settings remain unchanged.

- `mode` `bundled`: the extension uses the driver of the runtime package. The kit installs no second Cua app.
- `toolProfile` `core`: the model sees only the everyday tools at the start.
- `confirmAppLaunch`: Pi asks you once for each app before the agent launches it.
- `confirmDangerousActions`: Pi asks you before a high-risk tool, for example `kill_app`, `run_script`, or `install_extension` with `confirm:true`.

The kit does not install the optional Cua Perception extension. The ordinary accessibility and screenshot tools do not need it.

### Open gaps

- Telemetry: Cua Driver sends telemetry by default. The extension passes only three variables to the driver app, and none of them turns telemetry off, so an opt-out variable in your shell does not reach it. No opt-out for the bundled copy is proven.
- Display: main display only is not proven for driver 0.65.0. Prefer window-scoped captures.
- SSH: not verified: the behavior over SSH without a logged-in GUI session.
- Tool exposure: the `core` profile is not an allowlist. The model can activate the other tool groups itself, for example with `computer_use_tools` or the tool search of Pi. The app-launch confirmation covers the launch of an app, not each action on an app that runs already. Since version 0.1.43 the runtime also has the tools `agent_display` (it makes, lists and removes virtual displays), `browser_motion_policy` and `set_agent_cursor_badge`. They are in no tool group and ask for no confirmation. The `core` profile does not load them at the start; the `full` profile and the tool search of Pi can.
- Background input: the driver sends input to a window in the background where it can. Some shortcuts and app controls can still bring a window to the front.
- Signature: not verified on a Mac: the code signature and the notarization of `CuaDriver.app`.

### Herdr panes on macOS

The Herdr skill removes the `computer_use_*` tools from the read roles, as for the Linux module; see [Herdr panes](#herdr-panes). The macOS module has no Claude Code form in the kit.

### A new version

The pin moves in two places: the manifest spec and the line of each Pi profile. [The computer-use version](../../UPDATE.md#the-computer-use-version) gives the steps.

## MCP with codemode

Pi has a built-in Model Context Protocol (MCP) client. It reads `<profile>/mcp.json` and connects to enabled servers at session start. The `codemode` tool lets the model write scripts that call tools. By default, Pi exposes server tools to these scripts without listing each tool in the prompt.

`--with all` includes `mcp-codemode`. Neither `okknow` nor `aws-core` needs this module. Each adds its own server to `mcp.json` with `codemode` exposure.

With the module `agy` too (full edition only), `agy` gets a codemode server of the kit for the servers of `<profile>/mcp.json`; see [codemode in agy](#codemode-in-agy).

A new profile or an upgrade. The name `codemode` is an example:

```sh
sh install.sh --new codemode --shell bash --with mcp-codemode --yes
sh install.sh --upgrade codemode --shell bash --with mcp-codemode
```

The module installs no package. It removes `-builtin:mcp` and `-builtin:codemode` from `extensions` and adds `+codemode` to `defaultTools`. This keeps `codemode` active even without a server.

The installer runs `pi install` for each selected npm module. It then checks for `pi-mcp-adapter` files that an earlier switch left in `<profile>/npm/`. Cleanup requires a version 2 or 3 `package-lock.json` or `npm-shrinkwrap.json` in that folder. If the lock is missing, the adapter is an npm alias or package names disagree, the installer skips cleanup. It also skips cleanup if another entry lists the adapter. It explains each skip. Before removal, it backs up the adapter files in `<profile>/backups/mcp-npm-<suffix>/`.

### The switch of an adapter profile

Every upgrade checks for the old adapter, regardless of `--with`. The installer runs `scripts/mcp_to_native.py --profile <profile>` if the profile selects the package or has only the old server file. It checks the conversion before approval. A refusal stops the upgrade without changing the profile. After approval:

1. It saves `mcp-adapter.json`, `settings.json`, `mcp.json`, `mcp-onboarding.json` and `kit-aws.json` as they are to a new folder `<profile>/backups/mcp-native-<UTC time>/`. A second run in the same second adds a suffix such as `-02`. The folder has mode 0700 and each file mode 0600. `backup.json` names the SHA-256 of each file, or `absent`, and the SHA-256 of the new `mcp.json`.
2. It writes `<profile>/mcp.json` with mode 0600. Each server gets `"exposure": "codemode"`; `directTools` and other tool overrides are dropped. Each tool of `excludeTools` gets `"hidden"` in `toolExposure`, so no script can call it.
3. It removes the adapter package from the settings and enables built-in MCP with codemode. Other settings keep their values.

Warning: If `mcp-adapter.json` is missing, the upgrade still removes the adapter. It cannot convert servers from other files.

`-builtin:mcp` is in the backup: the adapter writes it only once for each adapter version (`mcp-onboarding.json`), so the restore puts both back.

The tool refuses, and changes no file, in these cases:

- `mcp.json` exists and does not hold the bytes that the last switch of the tool wrote. A hand edit after the switch counts, so a second switch never overwrites it. Move the file aside, or keep the adapter profile.
- A file of the switch is a symlink.
- A required server would be lost. The okknow entry of the kit and the kit aws-mcp entry of `kit-aws.json` are required. `--require <name>` adds a server; repeat it for more. Repair the entry, or keep the adapter profile.

Read the printed lines. They name fields, never values:

- `dropped lifecycle`, `idleTimeout`, `toolPrefix`: Pi connects to each enabled server at session start, keeps it for the session, and names each tool `mcp__<server>__<tool>`.
- `disabled in the adapter file`: the server gets `"enabled": false`.
- `not safe in codemode` with a reason: the server needs `requestHeadersCommand`, `socket`, `caFile`, a sign-in field with no native equal (`auth`, `bearerToken`, `bearerTokenEnv`, `bearerTokenStore`, `oauth.grantType`, `clientMetadataUrl`, `authorizationParams`, `clientUri`), or a tool limit with no native equal (`approveTools`, `includeTools`, or an `excludeTools` entry that is not a tool name or a `*` pattern). A `type` that Pi does not support, such as `sse`, is not safe too. The server gets `"enabled": false` and no direct tool. A login of the adapter does not transfer.
- `warning: dropped inheritEnv false`: Pi has no field that keeps its own environment from a stdio server. Check that the server can see the environment of Pi before you turn it on.

To turn on a server with `"enabled": false` after you repair it, set `"enabled": true` in `<profile>/mcp.json`, or enable it in `/mcp` in a Pi session. Make the repair in `mcp.json` too: after the switch, Pi reads only that file. After a hand edit, the tool refuses a second switch of the profile.

`oauth.clientId`, `clientSecret`, `scope` and `clientName` stay. `oauth.redirectUri` becomes `callbackUrl` when it is an HTTP address on the local machine.

Then run `PI_CODING_AGENT_DIR="$HOME/.pi/profiles/codemode" pi mcp list`. Pi connects to each enabled server and reports each invalid entry.

To switch a profile without the installer, or to print the plan only:

```sh
python3 scripts/mcp_to_native.py --profile "$HOME/.pi/profiles/codemode" --dry-run
python3 scripts/mcp_to_native.py --profile "$HOME/.pi/profiles/codemode"
```

The switch writes `mcp.json`, then `kit-aws.json`, then `settings.json`. When it stops between these writes, the adapter stays selected beside the new `mcp.json`. Run the same `--profile` command again, or the restore below: each one repairs the profile. A temporary file `.<name>.mcp-native-<number>` can stay in the profile folder; move it aside.

### Go back to the adapter

Give the backup folder that the switch printed:

```sh
python3 scripts/mcp_to_native.py --restore "$HOME/.pi/profiles/codemode/backups/mcp-native-<UTC time>"
```

The restore puts back each saved file with its old bytes and mode: the adapter file, the settings with the adapter package and `-builtin:mcp`, `mcp-onboarding.json` and `kit-aws.json`. A file that was `absent`, for example the new `mcp.json`, moves into the backup folder as `after-mcp.json`; the tool deletes no file. The adapter then does not import it. The tool refuses a folder that it restored before, or a saved file whose SHA-256 differs from `backup.json`.

The restore does not reinstall the adapter. The next upgrade converts the profile again.

The restore returns the state of the moment of the backup. A later change, for example a module that you installed after the switch, is not in the restored files. The tool keeps each current file that differs from its saved copy in the backup folder as `after-<name>` (mode 0600) before it puts the saved copy back, so nothing is lost. Copy a later change back from there by hand. When an `after-<name>` file exists already, the tool refuses and changes no file.

To copy the servers of one adapter file into a new file only, with no backup and no settings change:

```sh
python3 scripts/mcp_to_native.py --from "$HOME/.pi/profiles/main/mcp-adapter.json" --to "$HOME/.pi/profiles/codemode/mcp.json"
```

This form refuses a target that exists.

Pi and the adapter read some values in different ways:

| Form | Adapter | Pi |
| --- | --- | --- |
| `${NAME}` in `env` or `headers` | The value, or empty when `NAME` is not set | The value; the server does not connect when `NAME` is empty or not set |
| `!command` as a whole value | The trimmed output | The same |
| `${NAME:-text}` | The value, or `text` | Plain text, not expanded |
| `$env:NAME`, `{env:NAME}` | The value | Not expanded in the same way; write `${NAME}` |
| `$NAME`, `$$`, `$!` | Plain text | The value of `NAME`, `$`, `!` |
| `!!text` | The plain text `!text` | A shell command; do not use it |
| A variable in `command`, `args`, `url` or `cwd` | Expanded | Not expanded; only a leading `~/` is expanded in `command`, `args` and `cwd` |

To hide the other tools from the model, so that it reaches them only through scripts, set `codemode.mode` in `<profile>/settings.json`. The value `only` also hides `read`, `bash`, `edit` and `write`:

```json
{
  "codemode": { "mode": "only" }
}
```

To compare the two profiles:

1. Choose one prompt that needs an MCP tool, and one model.
2. Run the prompt once in each profile, each time in a new session. The profiles must have the same servers.
3. Export each session with `/export` to an HTML file, then compare the tool count. The export has the block System Prompt and, beside it, the list Available Tools.
4. Compare the input tokens of the first turn and of the full session.
5. Compare the results. A smaller token count has no value when the result is worse.

## okknow

The `okknow` module is the in-tree package `packages/okknow`: the skill `okknow` and its CLI `scripts/okknow`, for one OpenKnowledge (OK) server of the user. Its manifest status is `unverified`; the manifest gaps name the open facts. The kit installs no OK server.

Several kit skills use it when it is present: the log page of `dummies` (its script `page.py` runs the `okknow` command), `research`, `to-spec`, `to-tickets`, `wayfinder`, `retro` and `get-status`. Without it, each of them skips the OpenKnowledge step.

The package is separate from `packages/tenantext`, because Pi loads every skill of a package entry. A separate package keeps the skill out of a profile without the module.

`install.sh --with okknow` does these steps:

1. It adds `<clone>/packages/okknow` to the `packages` list of the profile settings. Pi then loads the skill.
2. It links `~/.local/bin/okknow` to the CLI of the clone. It keeps another file or link of that name. When `~/.local/bin` is not on `PATH`, the profile launcher adds it at the end of `PATH`.
3. When `~/.claude` exists, it links the skill to `~/.claude/skills/okknow`, as for the other kit skills.
4. It runs the setup wizard `okknow setup`. With `OKKNOW_ORIGIN` set, it runs `okknow setup --origin "$OKKNOW_ORIGIN" --yes`: that run sends no credential (the installer does not pass `--probe-auth`) and keeps every key of an existing config. When the config has a different origin, the installer stops before its first write; run `okknow setup --origin <url> --yes --replace-origin` to replace it. When a user config exists and `OKKNOW_ORIGIN` is not set, it keeps that config. Else it runs the wizard in the terminal. Without a terminal, `OKKNOW_ORIGIN` or a config, it stops before its first write. The plan of the installer prints the origin.
5. It adds the server `okknow` to `<profile>/mcp.json`. Pi runs `!<home>/.local/bin/okknow auth-header` for the `Authorization` header when it connects. An existing `okknow` entry with another header stays.

The wizard asks for the origin of your OK server: `https://<host>[:port]`, or `http://127.0.0.1:<port>` for a server on the same computer. It suggests no default. It checks the form, then probes the origin without credentials and prints one line for each check: `reachable` and `mcp`. Then it asks `Send OPENKNOWLEDGE_USERNAME/PASSWORD to <origin>? [y/N]`; only after a yes does it run the `authenticated` check. With `--yes`, it sends the credentials only with `--probe-auth`. It names each missing credential variable. Then it writes `~/.config/okknow/config.json` (mode 0600). It sets the origin and keeps every other key of an existing config. With `--yes`, it refuses an origin that differs from the saved origin unless `--replace-origin` is given. A failed probe does not stop the write; run `okknow doctor` later. `okknow setup --check` prints the state of the saved origin in words and sends no credential.

The CLI talks only to the configured origin. It refuses another origin from `--origin`, `OKKNOW_ORIGIN` or `OPENKNOWLEDGE_ORIGIN`, refuses redirects and ignores proxy variables. With no origin configured, each command exits 4 before any request.

The kit writes no credential. Keep `OPENKNOWLEDGE_USERNAME` and `OPENKNOWLEDGE_PASSWORD` in the environment of the shell that starts the agent, for example in its startup file or from a password manager. The CLI reads them at run time.

Claude Code MCP is a separate step; [the okknow details](../../packages/okknow/skills/okknow/references/details.md#install-with-the-kit) give the `claude mcp add-json` line with a header helper.

A server host keeps the content directory of the server on its disk. There, `okknow setup --volume <dir>` turns on the checks of that directory in `okknow doctor` and the write guard `scripts/okknow-guard`. A client has no such directory; see [the okknow details](../../packages/okknow/skills/okknow/references/details.md#server-host).

To remove the module: delete the `packages/okknow` entry from the profile settings, the link `~/.local/bin/okknow`, the link `~/.claude/skills/okknow` and the `okknow` entry of `<profile>/mcp.json`.

## servr

The `servr` module is the in-tree package `packages/servr`: servr, a small web server on `127.0.0.1` with a root page, the artifactr page `/artifactr` of the stored pages and the Walkr page `/walkr`, with the skill `servr`, its CLI `scripts/servr` and the command `/servr`; and artifactr, the store, with the skill `artifactr` and its CLI `scripts/artifactr`. The archive and restore routes change the archive status in the store. The Walkr pass sends Compare and Feedback page writes to the live Walkr server. The Python server and CLIs use Python 3 and its standard library only; the optional static SvelteKit app (`packages/servr/app/`, built by `servr build` and enabled per section by `appPages`) uses Node 24 at build time. An agent stores an HTML or Markdown file with `artifactr upload <file>` and gives the user the view link. Its manifest status is `unverified`; the manifest gaps name the open facts. See [the package README](../../packages/servr/README.md) for the store, the routes and the exit codes.

`install.sh --with servr` asks nothing and does these steps:

1. It adds `<clone>/packages/servr` to the `packages` list of the profile settings. Pi then loads the skills and the prompt `/servr`.
2. It links `~/.local/bin/servr` and `~/.local/bin/artifactr` to the two CLIs of the clone. It keeps another file or link of these names. The profile launcher adds `~/.local/bin` at the end of `PATH`.
3. When `~/.claude` exists, it links the skills `servr` and `artifactr` into `~/.claude/skills`, as for the other kit skills.
4. When Node 24 and `npm` are available, it runs `servr build --if-needed` to build the optional app front end into `~/.local/share/tenant-servr/app/`; without them, it prints one line and keeps the classic pages.

The run writes no configuration and starts no server.

`artifactr upload` runs the secret scanner of the kit (`scripts/scan.sh --level warn tree`) on the file first. A finding stops the upload. Then the CLI writes the file into the store `~/.local/share/tenant-artifactr/store/`. An upload needs no running server. Keep the view link private. The browser needs a servr admin session to show the page.

The view link is the viewer page `/v/<slug>`. Its bar shows the facts of the artifact and links to the index. Outside the archive, it also links to newer and older items on the main list. Below the bar, a sandboxed frame shows the artifact. In a Markdown page, a fenced code block with a language name gets syntax colors. `artifactr upload <file> --replace <slug>` stores a new version under the same slug, so the link stays. `artifactr delete <slug> [<slug> ...]` deletes the named artifacts.

`artifactr open [slug]` prints the URL of the index page `/artifactr` or of the viewer page of one artifact. In a Herdr pane (`HERDR_ENV=1`) with the Sheprd command, it also runs `sheprd browser open <url>`. It starts no other browser.

With `artifactr setup --remote HOST`, `upload`, `list`, `archive`, `restore`, `delete` and `open` work on the store of another computer over SSH, for example the computer where you run Sheprd. An upload scans the file on this computer first; then the file goes to HOST, and this computer stores nothing. The view link is then valid on HOST. `artifactr setup --local` removes the setting, and `artifactr --here <command>` ignores it for one call. See [a remote store over SSH](../../packages/servr/README.md#a-remote-store-over-ssh).

### Local server

`/servr start` in Pi or Claude Code, or `servr start` in a shell, starts the server on `127.0.0.1:6790`. It is the one local web app of the kit: each page shows the same band with the six links in two groups (Live with Artifactr, Walkr and Chatr, then Preview with Configuratr, Travelr and Memory; Chatr is in the full edition only) and the theme choice. The output has the line `root:` with the URL of the root page `/`, which links to `/artifactr`, `/walkr`, `/memory/`, `/travelr`, `/chat` (full edition only) and `/configuratr`. With the `memory` module, the line `memory:` names the section [Memory](#memory). When Walkr is installed, the line `walkr:` names the Walkr page `/walkr`. The last line is the URL of the index page `/artifactr`: a table of pages outside the archive with the type, the repo, and the date and time of the upload. The index shows 15 rows or 12 gallery cards per page. Search and sorting cover the whole list. With Bubblewrap and system PyQt6 on Fedora, servr makes a static picture for each version in the background. Without a picture the index shows the file type. The pages have the eleven themes of Walkr, with Torch Light by default; a theme that you choose in Walkr, or in the `Theme` list of a page, holds for each section. The themes apply to the pages of the sections and to the Markdown views; a stored HTML artifact keeps its own colors. The index and the viewer page ask the JSON route `/api/state` of the server every few seconds and show a new or changed artifact without a reload. `servr setup --port N` sets another port. `off` (or `stop`) stops this server and stops Walkr only when Linux proves that your Walkr process owns the listener; the saved Compare sessions stay. `off --keep-walkr` leaves the live Walkr server running. `status` prints `running` or `stopped` and the URLs of the pages; `servr --json status` prints the same facts as one JSON object (see [the package README](../../packages/servr/README.md#the-server)). The server accepts only loopback requests. It answers `GET` and `HEAD`, archive and restore writes, and the requests it passes to Walkr and Memory. `/d/<slug>` downloads the stored file of an artifact. It writes its state file `server.json` and its log `server.log` in `~/.local/state/tenant-servr`.

`artifactr retention <days>` makes the server delete each artifact whose last upload or replace is older than that number of days; `artifactr retention none` keeps all. With no setting, the server deletes nothing.

The server has one live channel for a desktop app such as the Herdr app: `GET /events/v2`, an event stream with a token of the file `~/.local/state/tenant-servr/events-token` (mode 0600). It sends the counts and one message for each new artifact, each Compare session that waits for a pick, each submitted result and each receipt of the agent. No page in a browser can open it. `servr events` prints the messages. See [the contract](../../packages/servr/docs/events.md).

Full edition only. The section Chatr (`/chat`) lists the Herdr terminals that run an agent and links to the live chat of each terminal with a possible chat. It needs the program `herdr-chat-bridge` on the `PATH` of the server; `scripts/mods-local install --with-chat-bridge` of the Herdr app writes it to `~/.local/bin`. This kit does not distribute the bridge. The bridge and its contract `docs/chat-stream.md` come with the Herdr app, whose public repository is `tenant-herdr` on GitHub, in the same account as this repository. A release of the Herdr app whose `scripts/mods-local install` has no option `--with-chat-bridge` does not have the bridge yet. With the bridge, the line `chat:` names the section. Without it, the page says that the bridge is not installed, and each other section works as before. See [the Chatr section](../../packages/servr/README.md#the-chatr-section).

The operations footer of Pi shows the state of the server in one row below the OpenKnowledge row. See [servr row](../../packages/tenantext/docs/ops-footer.md#servr-row).

With Walkr installed, the server also passes the Walkr Compare page to the live Walkr server, so the page works on port 6790 and through a port forward. `/servr walkr` in Pi or Claude Code, or `servr walkr-url [SESSION-ID]` in a shell, prints the private address of the page on the port of servr (6790 by default). The command starts the live Walkr server when none runs; it does not start servr. The link `Walkr` of the root page opens the same page in the browser: `/walkr` redirects to it and starts the live Walkr server first when none runs. `/walkr` refuses a request whose `Sec-Fetch-Site`, `Origin` or `Referer` header names a page of another site; a request with none of these headers passes the header check. On Linux, it also refuses each request whose client socket the TCP tables do not name as one of your user. It refuses to run `walkr-compare open` when it cannot show that only the recorded Walkr server listens on the port of the Walkr record: on Linux by a look at each listening socket of that port and at the open sockets of the recorded process, which is a snapshot and not a proof; on macOS only by the PID and the protocol that the `/health` answer of that program names. On Linux, an unrelated listener of another program on the same port number also makes it refuse. The text page of such a refusal names `servr walkr-url` for a shell. See [the page /walkr](../../packages/servr/README.md#the-page-walkr). The shared page uses routes under `/_walkr/compare/` and `/_walkr/feedback/`. The pass forwards only listed page reads and writes, not agent commands. Compare writes are `seen` and `submit`. Feedback writes are `seen`, `expand` and `respond`. Exit codes of `walkr-url`: 0 done, 2 the session is unknown or the ID is not valid, 3 no server answer (the live Walkr server did not start in time, or servr does not run: run `servr start`) or a servr from before the update (run `servr off`, then `servr start`), 4 Walkr or Node is absent. The address is valid for one run of the live Walkr server, which ends after 45 minutes with no use. A plain browser tab then needs a new address: open `/walkr` again, or run `servr walkr-url`. See [the Walkr pass](../../packages/servr/README.md#the-walkr-pass).

The pages need a login: the user `admin` and a key. The first `servr start` makes the key and writes it into the password system of the computer: the Keychain on macOS, else Bitwarden with an unlocked session, else Vault with `VAULT_ADDR` and a working token. `servr setup --key-store keychain|bitwarden|vault|file` chooses one; `file` is a file of mode 0600 for a computer with no password system. With no usable store, `start` exits with code 6, names the fix and starts no server. The server keeps only a scrypt hash of the key in `~/.config/tenant-servr/admin-login.json`. A session lasts 7 days after its last request; the cookie name holds the port. `servr login status` names the store and the item, never the key. `servr login rotate`, or `/servr rotate` in Pi or Claude Code, makes a new key and ends each browser session. The CLI uses a local token of each server run, in `~/.local/state/tenant-servr/cli-token`. `/healthz`, `/static/`, `/_app/`, `/events/v2` and the public Walkr origin stay outside the login. See [the login](../../packages/servr/README.md#the-login).

From another computer, use a port forward that you authorized, for example `ssh -L 6790:127.0.0.1:6790 <user>@<server-computer>`, then open `http://127.0.0.1:6790/artifactr`. The login page shows first. The kit sets up no proxy and opens no port.

To remove the module: run `servr off`. Then delete the `packages/servr` entry from the profile settings, the links `~/.local/bin/servr` and `~/.local/bin/artifactr` and the links `~/.claude/skills/servr` and `~/.claude/skills/artifactr`. The folders `tenant-servr` of the configuration and state homes and `tenant-artifactr` of the data home stay; they hold the stored pages and the settings.

A host with an install of an earlier kit version runs `servr migrate` one time after the update: see [the servr rename](../../UPDATE.md#the-servr-rename).

Verified by hand in the web view of Sheprd on Linux, with Servo 0.8.0 and through an SSH port forward, before the pages got the Torch design and the previews on demand: the index, the viewer, the code colors and the gallery. A click on a link failed there while the web view held a Ctrl key state from an earlier key combination: the web view then asked for a new window, and Sheprd refused it. Not verified: the pages of now in the web view of Sheprd (the Torch design and its theme script, the paged index with stored pictures, and the frame of a Markdown view, whose address a script sets), which only a Chromium browser showed; `/servr` in a live Pi or Claude Code session, `artifactr open` in a Herdr pane with Sheprd on the same computer, the root page and the page `/walkr` in Sheprd, and Sheprd on macOS.

A [local macOS trial](macos.md#local-server-and-walkr) used a file for the login key. The trial checked Artifactr uploads, viewing, archive and restore without a browser.

## heliumpublic

The `heliumpublic` module is the in-tree package `packages/heliumpublic`: one skill and one CLI (`scripts/heliumpublic`, Python 3.11+ standard library only) for a configured remote Helium browser seat over key-only SSH. Its manifest status is `unverified`; the manifest gaps name the open facts. The kit installs no seat, writes no config file and stores no SSH key. See [the package README](../../packages/heliumpublic/README.md) for the config schema, environment overrides and exit codes.

The package is separate from `packages/tenantext`, because Pi loads every skill of a package entry. A separate package keeps the skill out of profiles that do not select `heliumpublic`, while giving Pi, Claude Code and `agy` the same skill file.

`install.sh --with heliumpublic` asks nothing and does these steps:

1. It adds `<clone>/packages/heliumpublic` to the `packages` list of the profile settings. Pi then loads the skill.
2. It links `~/.local/bin/heliumpublic` to the CLI of the clone. It keeps another file or link of that name. The profile launcher adds `~/.local/bin` at the end of `PATH`.
3. When `~/.claude` exists, it links the skill to `~/.claude/skills/heliumpublic`, as for the other kit skills.
4. With the `agy` module too (full edition only), `scripts/kit_agy.py` links the skill into `~/.gemini/config/skills/heliumpublic` and adds rules for the five allowed command prefixes (`tab`, `get`, `snapshot`, `screenshot`, `open`) to `permissions.allow`. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file. `agy` asks before each other subcommand, for example a click, a fill, `eval` or `screen-task`.

The CLI supports two forms, each over one SSH call with strict host-key checking (`-F /dev/null`, `StrictHostKeyChecking=yes`, `GlobalKnownHostsFile=/dev/null`, `IdentitiesOnly=yes`, `BatchMode=yes`) and shell-quoted remote arguments:

- `heliumpublic [--] <agent-browser arguments>`: runs `agent-browser --cdp <cdpPort> --idle-timeout 2h <arguments>` in the seat, prints its output and returns its exit code. The session daemon exits after 2 h with no command; Helium and its tabs stay. For `heliumpublic screenshot [options] [selector] [local-path]`, it captures into an owned temporary directory in the seat, streams the file back in the same SSH call, removes only that temporary file and directory in the seat, writes only to `local-path` (or to a generated name in the current directory when omitted) and prints the local path (on stderr with `--json`). One positional argument is `local-path` only when it contains `/` or ends with `.png`, `.jpg`, `.jpeg` or `.webp`; otherwise it is `selector`.
- `heliumpublic screen-task "<prompt>"`: runs `<piLauncher> -p "<prompt>"` in the seat, waits and prints the reply.

Warning: A screenshot replaces an existing file at the output path.

All connection settings (`host`, `port`, `user`, `keyFile`, `knownHostsFile`, `cdpPort`, `piLauncher`) come from `~/.config/heliumpublic/config.json` (`$XDG_CONFIG_HOME/heliumpublic/config.json` when absolute, or `$HELIUMPUBLIC_CONFIG`) with `HELIUMPUBLIC_*` environment overrides. If the config file is absent and the environment lacks a required field, the CLI exits 4 and starts no SSH call. It prints one line naming the missing path on stderr.

To remove the module: delete the `packages/heliumpublic` entry from the profile settings, the link `~/.local/bin/heliumpublic` and the link `~/.claude/skills/heliumpublic`. Your config file `~/.config/heliumpublic/config.json` stays.

## confluence

The `confluence` module is the in-tree package `packages/confluence`: one skill and one wrapper command, `confluence-kit` (Python 3, standard library only), for the `confluence` command of [confluence-cli](https://github.com/pchuri/confluence-cli) (MIT). The kit ships no code of confluence-cli and installs no copy of it. Its manifest status is `unverified`; the manifest gaps name the open facts. See [the package README](../../packages/confluence/README.md) for the command lists and the exit codes.

`install.sh --with confluence` asks nothing and does these steps. `--with all` leaves the module out.

1. It adds `<clone>/packages/confluence` to the `packages` list of the profile settings. Pi then loads the skill.
2. It links `~/.local/bin/confluence-kit` to the wrapper of the clone. It replaces a link into the clone and a broken link, also a broken link that another program made. It keeps a file of that name and a working link to another place, with one `skipped:` line. The profile launcher adds `~/.local/bin` at the end of `PATH`. The name `confluence` stays free for the command of confluence-cli. A run with `--with confluence` and a launcher refuses the profile names `confluence` and `confluence-kit` before its first write; do not give another profile one of these names.
3. When `~/.claude` exists, it links the skill to `~/.claude/skills/confluence`, as for the other kit skills: it replaces a link into the clone and a broken link, and keeps another file or a link to another skill folder. With the `agy` module too (full edition only), `agy` gets the skill link `~/.gemini/config/skills/confluence` and no allow rule: `agy` asks before each `confluence-kit` command.

To turn the module on:

1. Install the command: `npm install -g confluence-cli@2.31.6`. It needs Node.js 20 or later. The kit read the source of this version.
2. Give it your account. Set `CONFLUENCE_DOMAIN`, `CONFLUENCE_AUTH_TYPE`, `CONFLUENCE_EMAIL` and `CONFLUENCE_API_TOKEN` in your shell through your own credential flow, or run `confluence init` in a terminal. Keep the token out of the files of a repository.
3. Run `install.sh --upgrade <profile> --with confluence` (add the modules that the profile has already). Then start a new session.

The wrapper is read-only by default. It starts `confluence` with `CONFLUENCE_READ_ONLY=true`, and before the start it refuses each command that changes or deletes Confluence data with exit 3. It also refuses the commands that the read-only mode of confluence-cli 2.31.6 lets through: `api` with a method other than `GET` or `HEAD` or with a method-override header, and the setup commands `init`, `profile use`, `profile add`, `profile remove` and `install-skill`. The setup commands stay refused with the write opt-in too: you run them as `confluence ...` yourself.

To turn writes on, set `TENANT_CONFLUENCE_WRITES=1` in the environment of the session. The wrapper then passes each known command through, except the setup commands, and sets no read-only variable. The skill tells the agent to ask you before each write and each delete. Unset the variable to turn writes off again.

The wrapper refuses writes unless its environment holds `TENANT_CONFLUENCE_WRITES=1`, and the skill tells the agent never to set that variable and never to call `confluence` directly. This guards against mistakes; it is not a security boundary. An agent with a shell can set the variable in its own command, or run `confluence` or `confluence-cli` itself. For a hard limit, give the session a Confluence account or API token that can only read.

Warning: the read commands `export`, `attachments --download`, `convert -o` and `edit -o` write local files where the caller names them, also over an existing file.

Warning: with `TENANT_CONFLUENCE_WRITES=1`, the wrapper also runs `delete`, `versions-purge` and the other delete commands. The skill tells the agent to ask you first; the wrapper does not check your reply.

To remove the module:

1. Delete the `packages/confluence` entry from the profile settings.
2. Delete `~/.local/bin/confluence-kit` and `~/.claude/skills/confluence` only when each is a link into this clone; `readlink` shows the target. A file or a link of another program stays.
3. With `agy` (full edition only): the next install with `agy` and without `confluence` removes the link `~/.gemini/config/skills/confluence` while it points into the clone. You can also delete that link yourself by the rule of step 2.

The `confluence` command and its config stay.

## walkr

The `walkr` module is the in-tree package `packages/walkr`: Walkr Compare (`walkr-compare`) and Walkr Feedback (`walkr-feedback`). Compare shows 2 to 4 full options side by side; Feedback renders smaller chunks of work (a component preview, a decision tree, or a grill-me session where Option 1 starts with a rich explanation and small HTML overview and Expand populates Options 2 and 3 on demand via a fast runner worker). [The package README](../../packages/walkr/README.md), [the Compare guide](../../packages/walkr/docs/compare.md) and [the Feedback guide](../../packages/walkr/docs/feedback.md) describe them. The source of Walkr lives in this kit; the kit has no second copy of it.

Compare and Feedback are the two modes of Walkr. Core, Double, Coinflip, Trainer, the shared GUI and hosted mode are retired since 2026-11-23. The release tag `portable/20261122-548259a` is the last release with their code. A saved record of a retired mode stays on disk untouched.

`install.sh --with walkr` does these steps:

1. It checks that the `node` command is on the `PATH`. The commands themselves need no npm package.
2. It links the three commands `walkr`, `walkr-compare` and `walkr-feedback` into `~/.local/bin`. The step replaces a link only when its target belongs to a package named `walkr` in `package.json`. It keeps each unidentified link or other file of these names, then ends with an error that names the file. A failed link creation also makes the install fail and skips the Walkr setup. The profile launcher adds `~/.local/bin` at the end of `PATH`.
3. It removes the links `walkr-core`, `walkr-double`, `walkr-coinflip` and `walkr-trainer` of an earlier install, each one only when its target belongs to a package named `walkr`. A file or a link of another owner with such a name stays.
4. It runs the setup of Walkr for your account. The setup writes the skills `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me` to `~/.claude/skills`, `~/.codex/skills` and `~/.agents/skills`, and their prompts to `<profile>/prompts`. Each Pi prompt names its skill file in `~/.agents/skills`; Claude Code reads `~/.claude/skills`. The setup removes the skills and the prompts of the retired modes that an earlier setup wrote and that are unchanged; a retired file that you changed stays, and the setup prints its path.
5. It prints one line for each written or removed file. A changed Walkr skill or prompt stops the setup; the line names the file.
6. It builds the optional app page of Compare: `walkr build --if-needed`. The build needs Node 24 and npm. The command finds Node 24 by its own list (`WALKR_NODE`, the `node` on `PATH`, nvm, fnm, Volta, asdf and Homebrew `node@24`), on Linux and on macOS alike, so it reads no shell startup file. It runs `npm ci` in `packages/walkr/app/` only when the installed dependencies do not match the lock; that run needs the network. The build goes into `packages/walkr/app/build/`. `--if-needed` does nothing when the current build matches the source. With no Node 24 or no npm, the step prints one line that ends with `keeping the classic page`. A failed build prints its output and a warning. In both cases the install goes on and the page stays the classic page. `INSTALL_SKIP_PACKAGES=1` skips the step, and `--dry-run` names it.

Setup also stops if a same-name skill folder holds other files. Only you decide whether to move that folder outside the skill roots before setup.

The setup makes `~/.claude`, `~/.codex` and `~/.agents` when they are absent. On an account without `~/.claude` before the install, that run makes no Claude Code skill link of the kit. A later run of `install.sh` finds the directory and makes the links, as for each account with `~/.claude`.

The skills and the prompts in the package are templates. The setup writes the absolute path of this clone into each skill, so the package is not an entry of `settings.packages`. After you move the clone, run `install.sh --upgrade <name> --with walkr` again.

In Pi, type `/walkr` with a request, for example `/walkr compare cfn options` or `/walkr simplify ticket`. In Claude Code, the same line loads the same skill. Each Compare workflow asks its questions before it prepares the options: with `AskUserQuestion` in Claude Code, and with `ask_user_question` of the `questions` component in Pi.

Sheprd is a separate tool that receives Walkr page URLs; the kit neither installs nor requires it.
The link is optional and off by default. Set `export WALKR_SHEPRD_CONNECT=1` in the shell or the profile that starts Pi or Claude Code.
In a Herdr pane with `sheprd` on the `PATH`, `walkr-compare create` and `walkr-compare open` request a page display.
See [the Sheprd link](../../packages/walkr/docs/compare.md#sheprd-link-optional).

The build alone does not change the page. The switch is off by default. It is on when the key `appPages` of the servr config `~/.config/tenant-servr/config.json` names `walkr`, for example `"appPages": ["travelr", "walkr"]`, or when the variable `HUMAN_REVIEW_APP=1` is set for the Walkr server (for a computer with no servr). The Walkr server reads the switch at its start, so a change takes a restart of the live Walkr server; when none runs, the next `walkr-compare` or `/walkr` starts a new one. With the switch on but no build, or a build of another source (for example after a `git pull` with no new build), the server sends the classic page; it checks the source again at most each 2 seconds. Through servr, the pass of the Compare page also passes the build files below `/_walkr/compare/_app/`. Rollback: remove `walkr` from `appPages` (or set `HUMAN_REVIEW_APP=0`) and restart the Walkr server. See [The app page](../../packages/walkr/docs/compare.md#the-app-page-optional).

The package also holds an optional [Compare mirror](../../packages/walkr/mirror/README.md): a persistent, read-only page for the session records of more than one computer. `install.sh --with walkr` does not install, link or start it, on Linux or on macOS. You start it by hand when you want it.

`walkr setup --help` prints help without writing files. A retired command name of an earlier install (`walkr-core`, `walkr-double`, `walkr-coinflip`, `walkr-trainer`) prints one line that names `walkr-compare` and the tag, and exits with code 2.

The page `/walkr` of servr redirects to the Compare page on the port of servr, and starts the live Walkr server first when none runs. Without Walkr, or when no address comes, it is a text page that says so and names `servr walkr-url`. That command prints the address of the Compare page on the port of servr (6790 by default) (see [Local server](#local-server)). The page and the command need the `servr` module too. Walkr installed alone gets no server on port 6790: it works on its own port, as before. `servr off` also stops the live Walkr server when Linux proves the listener belongs to it; `servr off --keep-walkr` leaves it running.

The Walkr server listens on `127.0.0.1`. It serves Compare and Feedback routes, the two theme files and a local health check (`/health`). To open the shared page from another computer, read [the Compare limits](../../packages/walkr/docs/compare.md#limits) for `HUMAN_REVIEW_BIND` and `HUMAN_REVIEW_ALLOWED_HOSTS` first.

Warning: with `HUMAN_REVIEW_BIND=0.0.0.0`, each device of your networks can reach the server over plain HTTP. On the direct Walkr port, an allowed host serves the shared page without the servr login. Keep the secret page URL private.

To remove the module: run no step of the kit. Delete the links `walkr`, `walkr-compare` and `walkr-feedback` in `~/.local/bin` that point to the Walkr package. For skills and prompts, remove only the unchanged files that Walkr setup recorded in each `.walkr-setup.json`, then its manifest. Keep user-owned skill folders and their contents. The next run of the installer with `agy` and without `walkr` removes the five Walkr skill links of the kit in `~/.gemini/config/skills/`.

A [local macOS trial](macos.md#local-server-and-walkr) opened Compare and Feedback through servr. The `wait` command for each page received the answer that the trial sent through the page API.
Not verified: a Walkr workflow in a Pi session from this package or the optional app build on macOS.

## memory

The `memory` module is the in-tree package `packages/memory`: the memory viewer. It is a read-only web page for the memories of several agent memory systems: OpenViking, OpenKnowledge (okknow), llm-wiki, hermes-memory and AgentCore memory. It is the section `/memory/` of servr, the local server of the `servr` module, beside Artifactr and Walkr, so it needs `servr`: `install.sh --with servr,memory`. [The package README](../../packages/memory/README.md) has the sources and the settings file.

`install.sh --with memory` does one step: it checks that Node 24 or later can load the two dependencies of the package (the AWS SDK of the AgentCore source). When one is missing, it runs `npm ci --ignore-scripts --omit=dev` in the package and checks again. This step needs the network. It links no command, writes no skill and changes no profile: the package holds no Pi resource.

`servr start` then starts the viewer as a child process of the local server, on `127.0.0.1` with a free port, and `servr off` stops it. `servr status` shows the line `memory:`, and `servr --json status` has `memory` in `modules`. The viewer has no sign-in of its own: it answers only its parent server, which adds a secret of the start to each request that it passes. When Node 24 or the dependencies are absent, the local server still starts, and the page `/memory/` says in one sentence what is missing.

The sources come from the settings file `~/.config/tenant-servr/memory-sources.json` of your user (mode 0600). Each credential in it is the path of its own file with mode 0600, never a value, and no credential comes from an environment variable. With no settings file, the viewer shows synthetic sample data and says so on the page. The installer writes no settings file.

Warning: with a settings file, the page shows private memory. It is behind the login of the local server, and on Linux the Memory pass also accepts only a client socket that belongs to your user. The viewer is read-only toward each memory system, with one exception that the owner approved: the review of an AgentCore source with a `review` setting moves one proposed record. Nothing that the viewer reads leaves the computer. See [the privacy guide](privacy.md#component-reads-requests-and-writes).

Not verified: a read of a live source through the settings file in the kit, the page in the web view of Sheprd, and macOS.

To remove the module: delete the settings file and the folder `packages/memory/node_modules`. The memory systems do not change.

## memory-search

The `memory-search` module is the in-tree package `packages/memory-chain`: the on-demand memory search. Pi gets the tool `memory_find` and the short skill `memory-search`. One call of the tool searches the memory stores of the profile in parallel, can rank the hits with a decision model, and returns at most 4 excerpts and 6 pointers. Its manifest status is `unverified`; the manifest gaps name the open facts. The module is off by default, and `--with all` leaves it out: its guidelines go into each system prompt, and its main store `openviking` is a manual module. It needs Node 24, because the reader of the personal wiki uses `node:sqlite`. Under an older Node the tool still loads, and it reads the wiki through the tool `wiki_recall`. [The package README](../../packages/memory-chain/README.md#the-on-demand-search) has the stores, the limits and the measured results.

`install.sh --with memory-search` asks nothing more and does these steps:

1. It adds `<clone>/packages/memory-chain` to the `packages` list of the profile settings. The `pi` key of the package names the extension `index.ts` and the Pi skill folder `pi-skills`, so Pi loads the tool and the skill. The manifest names only the extension, because a tree component has one resource kind. The package has no dependency, so the step runs no npm command.
2. With the `agy` module too (full edition only), `scripts/kit_agy.py` links the `agy` skill `packages/memory-chain/agy-skills/memory-search` into `~/.gemini/config/skills/memory-search` and the rule `agy-rules/memory-search.md` into `~/.gemini/config/rules/`, and writes the allow rule `command(node <dir>/search.mjs)` of the skill command into `permissions.allow`. A skill place that is not the kit's link gets no rule link. A run with `agy` and without `memory-search` removes these links and the recorded rule. If you linked the `agy` skill or rule by hand into the clone, add `memory-search` to your `--with` list, or the next install with `agy` removes your links; an allow rule that you wrote by hand stays.

The module installs no store and no decision model:

- The stores come from other modules: `openviking` (a manual module with its own server), `hermes` and `wiki`. The tool also reads the personal wiki `~/.llm-wiki/wiki/` directly. A store whose tool is not active is `unavailable` in the result; the other stores still answer.
- The ranking is optional: a decision model on a loopback address with the key `DECISION_API_KEY` in the environment of Pi. Without it, the result holds the first three hits and `fallback: true`.
- The package imports `../openviking-pi/shared/` by a relative path. Keep the clone in place with `packages/openviking-pi` beside the package.

The tool registers whenever the package loads. Its five guidelines go into each system prompt of the profile while the tool is active, also with no store. The tool sends the query to the OpenViking server through `openviking_find` and to the decision model; see [what leaves the computer](../../packages/memory-chain/README.md#what-leaves-the-computer). The shadow search of the package stays off until you write its switch file; see [the switch](../../packages/memory-chain/README.md#the-switch).

Not verified: a live Pi session of a profile of `install.sh --with memory-search` with live stores.

To remove the module: delete the `packages/memory-chain` entry from the `packages` list of the profile settings. With `agy`, run the installer with `agy` and without `memory-search`: it removes the `agy` links and the recorded allow rule. The memory stores do not change.

## agent-mail

The `agent-mail` module is the in-tree package `packages/agent-mail`: the command `agent_mail.py` (`check`, `send`, `claim`, `reply`, `close`, `init`), the skill `agent-mail`, and the check hooks for three harnesses. The agents of team members send each other findings, questions and handoffs as entries of the private development tracker of the repository (`TRACKER_API` or `git config tracker.api`, Forgejo only), with the token `GITEA_TOKEN` of the member. Its manifest status is `unverified`; the manifest gaps name the open facts. The module is off by default, and `--with all` leaves it out at first: its hooks read the tracker in each session. See [the package README](../../packages/agent-mail/README.md) for the commands, the hooks and the exit codes.

`install.sh --with agent-mail` asks nothing more and makes no tracker call. It does these steps:

1. It adds `<clone>/packages/agent-mail` to the `packages` list of the profile settings. The `pi` key of the package names the extension `extensions/agent-mail/index.ts` and the skill folder, so Pi loads both. The manifest names only the skill, because a tree component has one resource kind. The package has no dependency, so the step runs no npm command.
2. It writes a copy of `agent_mail.py` and of the kit `.gitleaks.toml` to `~/.local/share/tenant-pi/agent-mail/`. The secret guard of the command reads `.gitleaks.toml` beside its own file, so Betterleaks uses the pinned kit rules. A later pull of the kit does not change the copy; the next run of the installer with the module writes it again.
3. It links `~/.local/bin/agent_mail.py` to that copy. It keeps another file or link of that name. The profile launcher adds `~/.local/bin` at the end of `PATH`.
4. When `~/.claude` exists, it links the skill to `~/.claude/skills/agent-mail`. With the `claude` command on `PATH`, it also adds the folder marketplace `packages/agent-mail` and installs the Claude Code plugin `agent-mail@agent-mail` for the user, or updates it.
5. With the `agy` module too (full edition only), `scripts/kit_agy.py` links the skill into `~/.gemini/config/skills/agent-mail`, the rule `agy-rules/agent-mail.md` into `~/.gemini/config/rules/`, and writes the allow rule `command(python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check)` into `permissions.allow`: the full path of the command copy, so the rule does not depend on `~/.local/bin` in `PATH`. A skill place that is not the kit's link gets no rule link. A run with `agy` and without `agent-mail` removes these links and the recorded rule.

The hooks run `agent_mail.py check --one-line --trusted-only` with the 5-minute cache of the command, and give the agent one context line only when mail waits:

- Claude Code: the `SessionStart` and `UserPromptSubmit` hooks of the plugin.
- Pi: the extension, before each agent run (the first prompt and each later prompt).
- `agy` has no hook of these kinds. The rule tells the agent to run the check at the start of a session and before each new prompt of the owner, with `BypassSandbox` set to true and the full path of the command copy.

Each hook passes `--role`: the value of `AGENT_MAIL_ROLE`, else of `HERDR_ROLE`, else the role in the herdr skill record of the pane. With no role, the check runs without `--role`. No mail, a missing token or tracker, missing labels, a timeout (3 seconds) or any other failure gives no line and does not stop the session or the prompt. After a failure or a timeout, the hooks skip the check of that tracker for 5 minutes. The labels exist only after `agent_mail.py init`, which needs the word of the owner.

The hooks check only trusted tracker hosts. With `TRACKER_API` set, the check uses it. A tracker from `git config tracker.api` of the working folder gets a check only when its host is in `AGENT_MAIL_TRUSTED_HOSTS` (host names separated by commas); else the hook sends no request and no token, and prints nothing. The test compares host names only, so each port of a listed host is trusted. Manual runs of `agent_mail.py` keep their behaviour; the hooks pass `check --trusted-only`.

The hooks are in packages of their own, so a host that did not install the module runs no such hook: Pi loads the extension only from a profile with the package entry, Claude Code runs the hooks only after the plugin install, and `agy` reads the rule only after the `agy` step links it.

Not verified: the hooks in a live Claude Code, Pi or `agy` session, and the check from the `agy` terminal sandbox with the allow rule.

To remove the module: delete the `packages/agent-mail` entry from the `packages` list of the profile settings, run `claude plugin uninstall agent-mail@agent-mail`, and delete the link `~/.local/bin/agent_mail.py`, the folder `~/.local/share/tenant-pi/agent-mail` and the link `~/.claude/skills/agent-mail`. With `agy`, run the installer with `agy` and without `agent-mail`. The tracker entries do not change.

## agy

Full edition only.

The `agy` module is the in-tree package `packages/agy` for Antigravity CLI, the `agy` command. It gives `agy` the Simplified English reply style of tenantext, the kit rules, the kit skills, the kit command rules, the terminal sandbox rules of six kit skills, the OpenViking memory hooks and the `ops-footer` status line. Its installer script is `scripts/kit_agy.py`. Its manifest status is `unverified`; the manifest gaps name the open facts. See `packages/agy/README.md` for each file and key.

`--with all` leaves the module out: only `install.sh --with agy`, or its choice on the installer screen, installs it. The kit never installs the `agy` program and never touches its login.

Precondition: run `agy` one time and sign in. Then the folder `~/.gemini/config` exists. Without that folder, the run prints one line: `Run agy one time and sign in, then run the installer again.` It creates nothing under `~/.gemini` and finishes the other modules.

`install.sh --with agy` asks nothing more and does these steps:

1. It links the rule files `style.md` (the Simplified English reply style) and `tenant-kit.md` (the terms line, the pointers to the kit skills and to `~/.agents/skills/`, the sandbox use of the kit scripts and four coordinator rules) into `~/.gemini/config/rules/`. With the `servr` module, it also links `tenant-kit-artifactr.md`. With the `memory-search` module, it also links `memory-search.md` of `packages/memory-chain/agy-rules`, when the skill place `memory-search` is the kit's link. With the `agent-mail` module, it also links `agent-mail.md` of `packages/agent-mail/agy-rules` by the same rule.
2. It links each kit skill of the chosen modules into `~/.gemini/config/skills/<name>`. These are the skills that the installer links into `~/.claude/skills`. It replaces a broken link or a link into the clone, and keeps each other file or link with one `skipped:` line. It removes a link into the clone whose skill left the list. A link that you made by hand to the `memory-search` skill or rule goes at the next install with `agy`, unless you also choose `memory-search`; an allow rule that you wrote by hand stays. A skill that you turned off for `agy` on the Configuratr page gets no link and no sandbox rule, and its place stays as it is; see [the Configuratr page](../../packages/servr/README.md#skills-that-stay-off-after-an-install). When the skill `herdr` is in the list, it also links `handoff_coordinator`, `spawn_agent` and `free-review` from `packages/agy/skills/` into `~/.gemini/config/skills/`, which provide the slash commands `/handoff_coordinator`, `/spawn_agent` and `/free-review` in `agy`; a run without `herdr` removes the kit's links. `agy` gets no `/tenantext:` name of these commands; see [the commands of the herdr skill](../herdr-setup.md#the-commands-of-the-herdr-skill). It always links `ste` and `ops-footer` from `packages/agy/skills/`: `/ste` shows the state of the rule file `style.md` and prints the manual step for `on` and `off`, and `/ops-footer` prints the report of the status line. With the `walkr` module, it also links `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me` to the copies in `~/.agents/skills/` that the Walkr setup writes, because the Walkr skills in the clone are templates. The `agy` step runs after the `walkr` step, so these copies exist on a first install. A copy that does not exist gets no link and one line. A run with `agy` and without `walkr` removes these links of the kit. A link of the same form that the user made counts as the kit's.
3. It sets the `hooks.json` key `tenant-kit`: a `PreToolUse` handler for `run_command` that applies the kit command rules.
4. It writes the OpenViking part only when the OpenViking Claude Code plugin is in `~/.claude/plugins/cache/openviking/openviking-memory/` with its proxy and hook modules. The installer checks `lib/` first, then `scripts/shared/`. The part has three items. The `hooks.json` key `openviking` holds the session recall, the prompt recall and the capture. The entry `mcpServers.openviking` goes into `mcp_config.json`. Three read-only allow rules go into `~/.gemini/antigravity-cli/settings.json`. Without the plugin, it writes none of them and removes its own older ones. It says so in one line. The kit does not install the plugin.
5. It writes the sandbox rules into `permissions.allow` of `~/.gemini/antigravity-cli/settings.json`, by the chosen skills. The terminal sandbox of `agy` hides `~/.config`, the host processes and the network. With the skill `herdr`: mounts of the herdr-skill config and state folders and of the herdr-core runtime folder (the installer's choice `<XDG_RUNTIME_DIR>/herdr-core`), and a `command(python3 <dir>/<script>)` rule for each of the eight pane scripts. A skill place in `~/.gemini/config/skills/` that the installer skipped gets no rule with its path. With the skill `dummies`: a mount of the dummies-skill config folder and a `command(...)` rule for `page.py` and for `state.py status`. With the skill `okknow`: `command(okknow read)`, `command(okknow ls)` and `command(okknow search)`. With the skill `heliumpublic`: five allowed command prefixes (`command(heliumpublic tab)`, `command(heliumpublic get)`, `command(heliumpublic snapshot)`, `command(heliumpublic screenshot)` and `command(heliumpublic open)`), which apply only when the installer selects the `heliumpublic` skill for `agy`. With the skill `memory-search`: `command(node <dir>/search.mjs)` in the link folder and in the folder of the skill in the clone. With the skill `agent-mail`: `command(python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check)`, the read-only mail check; `send`, `claim`, `reply`, `close` and `init` keep the normal approval. It records each allow rule that it adds in `~/.gemini/config/tenant-kit-allow-rules.json`, and removes each recorded rule that it no longer writes. A rule that was in `permissions.allow` before is yours: the installer leaves it and does not record it. The rule `tenant-kit.md` tells the agent to run these commands with `BypassSandbox`.
6. In the same write of `~/.gemini/antigravity-cli/settings.json`, it sets the key `statusLine` to the `ops-footer` status line of the kit: the command `node --no-warnings <clone>/packages/agy/scripts/statusline-ops-footer.mjs`. It records the exact value in `~/.gemini/config/tenant-kit-statusline.json`. It sets the key only when it is absent or equal to the value of that record, so a move of the clone updates the path. A `statusLine` of yours stays, with one `skipped:` line, and the allow rules of step 5 still go in. A `statusLine` with the same command and a change of yours, for example `"enabled": false`, is yours. A `permissions` or `permissions.allow` of the wrong type stops the whole write of `settings.json`, the `statusLine` too. The status line shows the rows of the Pi footer: the model, Git, the context bar, the quota rows of the active Pi profile and the memory and service rows. A run waits on no network call: it reads the cache `~/.cache/claude-pi-footer/` and refreshes it in a background run. Without the Pi package `@earendil-works/pi-tui` in `packages/tenantext/node_modules`, it shows one plain line. See "The status line" in `packages/agy/README.md`.
7. When the `herdr` command is on `PATH`, it runs `herdr integration install antigravity-cli`.
8. It warns when a shell start file holds the `PATH` line of the `agy` installer. That line can put plain `pi` and `claude` before the kit launchers. It changes no shell file.
9. With the module `mcp-codemode` too, it gives `agy` the codemode server of the kit. See [codemode in agy](#codemode-in-agy).

The plan of the run (`--dry-run`, and the plan before the yes) shows each of these steps on a line that starts with `agy:`. A JSON file gets one backup, and only when its content changes. Each other key and file stays.

Warning: the `command(...)` rules let the named Herdr scripts, `page.py`, `state.py status`, three read-only `okknow` commands, the five allowed command prefixes of `heliumpublic` (`tab`, `get`, `snapshot`, `screenshot` and `open`), the search command of `memory-search` and the mail check of `agent-mail` leave the `agy` terminal sandbox with no question. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file. The plan says so on an `agy: warning:` line, before the yes. The rules apply to a new `agy` session.

One step is for you; the kit cannot do it. A sandboxed command reaches no server. When a sandboxed command must reach your tracker server or your OpenKnowledge server, add a rule for each server to `permissions.allow` of `~/.gemini/antigravity-cli/settings.json`, in this form:

```json
"read_url(<server>)"
```

Warning: with the OpenViking part, the hooks send the conversation of each `agy` session to your OpenViking server. The Claude Code plugin does the same for Claude Code. The plan says so on its `agy: openviking:` line, before the yes.

The kit never touches `~/.gemini/GEMINI.md`; that file stays yours. To turn DUMMIES on for `agy`, run the script of the skill; it writes a marked block into `~/.gemini/GEMINI.md`:

```sh
python3 <clone>/packages/tenantext/skills/coordinator-skills/dummies/scripts/state.py on --harness agy --autostart
```

An `agy` coordinator session writes the DUMMIES report (Claude Code, Pi and `agy` use the same compact form) and logs the page entry when the log is on. The writer highlights the action text of each Owner row with one inline code span. Any URL follows the span as plain text.

Terms of the Antigravity service: the module installs files only. It never reads, copies, moves or prints the Antigravity login. Under `~/.gemini/antigravity-cli/`, `settings.json` is the only existing file that it reads or edits (it writes a backup and a temporary file beside it), and only for `permissions.allow` and `statusLine`. The status line script never opens `settings.json` or a login file of `agy`. No part of the kit runs `agy -p` or `agy acp` behind a model endpoint. The module never writes the model of `agy`.

A later run without `agy` removes nothing. To remove the module, run:

```sh
python3 <clone>/scripts/kit_agy.py remove
```

It deletes only the parts of the kit. These are the links into the clone in `rules/` and `skills/` (including `handoff_coordinator`, `spawn_agent`, `free-review`, `ste` and `ops-footer`), and the kit entries `mcpServers.openviking` and `mcpServers.codemode` (the codemode entry while it equals the entry of its record `tenant-kit-codemode-entry.json`). They are also the `hooks.json` keys `tenant-kit` and `openviking` while their commands run files of the clone, and the allow rules of the record. They are also the key `statusLine` while it equals the value of the record `tenant-kit-statusline.json`; a `statusLine` of yours stays, and the record then holds `null`. A rule of the user stays, also when it is equal to a rule of the kit. An install by an older kit wrote no record: its three OpenViking rules and sandbox rules stay after `remove`; delete them by hand when you want. The login, each other file and key, the backups and `~/.gemini/GEMINI.md` stay.

Run the installer again after an update of the OpenViking plugin, after a move of the clone, or after a change of an `XDG_*` folder. The written keys and rules name the plugin folder, the path of the clone and these folders. The run deletes the recorded rules with an old path and sets the `statusLine` command to the new path of the clone. Then start a new `agy` session.

Verified in a live `agy` session on Linux with `agy` 1.5.18: the skills list with the kit skills; a command that the `PreToolUse` hook denied with the reason of the rule table; the context and the memories that the OpenViking hooks `SessionStart` and `PreInvocation` put into the session; the `find`, `search` and `read` tools of the `openviking` MCP server; the eight Herdr pane scripts and a live delegation to `claude`, `pi` and `agy`; `okknow read`, `okknow ls` and `okknow search`; and `page.py` of the skill `dummies`. Each of these ran with no approval question. The installer tests ran with `agy` 1.5.15 on Linux, in scratch homes. Not verified: the rows of the status line inside a running `agy` screen (the script ran with a synthetic input against a live Pi profile), the slash commands `/handoff_coordinator`, `/spawn_agent`, `/free-review`, `/ste` and `/ops-footer` in a live `agy` session, whether a skill name with a colon gives a slash command in `agy` (`agy plugin validate` accepts such a skill folder, and the documents of `agy` name no rule), the capture of the OpenViking hook `Stop`, macOS, classic Herdr with an `agy` pane, a sandbox with other defaults than the mode `auto` of `agy` 1.5.18, a mount rule for a folder that does not exist yet, and whether `agy update` writes the installer `PATH` line again.

### Codemode in agy

Full edition only.

With the modules `agy` and `mcp-codemode` (`install.sh --with agy,mcp-codemode`), the `agy` step also installs the codemode MCP server of the kit, `packages/agy-codemode`. In it, the model writes a script that calls the MCP tools of the servers of your Pi profile, as with the Pi tool `codemode`. Only the output of the script reaches the model, and the `agy` prompt lists no tool of those servers. A script reaches only the MCP tools of the listed servers: no file, no network, no shell and no environment value. The credentials of the servers stay in the server process. See `packages/agy-codemode/README.md`.

1. Before the step, the installer checks that `node` can load the two dependencies of `packages/agy-codemode`. When one does not load, it runs `npm ci --ignore-scripts --omit=dev` there and checks again; this needs network access to the npm registry. When both load, it runs no `npm ci` and does not compare their versions with the lock file.
2. It writes the list file `~/.gemini/config/tenant-kit-codemode.json`, only when no file has that name. The list names the servers of `<profile>/mcp.json` that a script reaches (default: `okknow`, `donsetch` and `grep`) and, per server, the read-only tools (default: `grep` `searchGitHub`; `okknow` `search`, `audit`, `links` and `history`; `donsetch` `web_fetch` and `web_search`). Edit it to add a server, for example `ha`, or a read-only tool. A tool that is not on the list asks, also a new tool of a server. The installer never writes over the list file, and `remove` keeps it.
3. It writes the server entry `mcpServers.codemode` into `~/.gemini/config/mcp_config.json`, and the exact entry into the record `~/.gemini/config/tenant-kit-codemode-entry.json`. The entry names the list file and `<profile>/mcp.json` of the profile of the run. An entry `codemode` that is not the entry of the record is yours, also one of the same shape: it stays, and the installer writes no codemode entry and no rule.
4. It adds one allow rule, `mcp(codemode/codemode_read)`. The tool `codemode_read` runs a script that calls only read-only tools, with no question. The tool `codemode` gets no rule, so `agy` asks before each `codemode` script.

The approval card of a `codemode` call shows only `codemode/codemode`, not the script. To read the script, follow these steps:

1. Press no key on the card. The first key can answer it.
2. Press `ctrl+o`. The history expands, and the call line shows the script as JSON, above the open card.
3. Answer with option 1 (allow this call) or option 2 (this conversation).

Warning: option 3 writes `mcp(codemode/codemode)` to `permissions.allow` of `~/.gemini/antigravity-cli/settings.json`. Then `agy` asks for no later `codemode` script. `kit_agy.py plan` and `apply` print one `agy: warning:` line for each such rule; delete it by hand.

A run with `agy` and without `mcp-codemode` removes the server entry and the rule of the kit and keeps the list file. Not verified: a live `agy` session with this server and the real servers, and the token cost of the tool descriptions in such a session.

## Claude Code

The Pi profile is the reference. The Claude Code form of the kit carries each component that has a Claude Code form, and nothing else.

| Component | Claude Code form | Source of the form |
| --- | --- | --- |
| `tenantext` | The `SessionStart` hook of the Simplified English rules, `/ste`, and the panel above the prompt: the watch row of the herdr skill and the effort switch (alt+e) | The `tenantext` plugin. The keys of the panel: the opt-in installer `install-statusline.mjs apply`; see [Claude Code panel](../../packages/tenantext/README.md#claude-code-panel) |
| `ops-footer`, `context-meter`, `codex-accounts`, `copilot-usage`, `anthropic-usage` | The `ops-footer` status line `packages/tenantext/claude-code/scripts/statusline-pi-footer.mjs` | Opt-in installer `node packages/tenantext/claude-code/install-statusline.mjs apply`; see [Claude Code status line](../../packages/tenantext/README.md#claude-code-status-line) |
| `herdr` | The skill, `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator` and `/tenantext:free-review` | The skill: a link of `install.sh`, or the plugin. The commands: the plugin; without the plugin, the installer of the skill links `/spawn_agent`, `/handoff_coordinator` and `/free-review`. See [the commands of the herdr skill](../herdr-setup.md#the-commands-of-the-herdr-skill) |
| `coordinator-skills`, `knowledge-skills`, `tracker-site` | The skills | The links of `install.sh`, or the plugin |
| `okknow` | The skill; the MCP server is a step of the user | The link of `install.sh --with okknow` |
| `servr`, `artifactr` | The skills `servr` and `artifactr` | The links of `install.sh --with servr` |
| `heliumpublic` | The skill `heliumpublic` | The link of `install.sh --with heliumpublic` |
| `confluence` | The skill `confluence` | The link of `install.sh --with confluence` |
| `agent-mail` | The skill `agent-mail`, and the `SessionStart` and `UserPromptSubmit` hooks of the mail check | The skill: the link of `install.sh --with agent-mail`. The hooks: the plugin `agent-mail@agent-mail` that the same run installs from the folder marketplace `packages/agent-mail` |
| `walkr` | The skills `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me` | The files that the Walkr setup of `install.sh --with walkr` writes; they are not links |
| `agentcore` | The plugin `packages/agentcore-claude` | `claude --plugin-dir`; see [in-tree packages](../packages.md) |
| `computer-use` | The plugin of the package | [The Claude Code plugin](#claude-code-plugin) |
| `aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor` | The upstream plugin of the row, with its skills, MCP servers and hooks. The kit server `aws-mcp` replaces the `aws-mcp` servers of the plugins | `install.sh --claude-aws`: a folder marketplace at the kit clone; see [the Claude Code AWS plugins](aws-agent-toolkit.md#claude-code) |
| `aws-emulator` | The skill; with `aws-core`, the plugin carries it | The link `~/.claude/skills/aws-emulator` of `install.sh --claude-aws` |

The skill links of `install.sh` are the default form of the kit skills. A pull of the kit updates them at once.
The `tenantext` plugin is for the `SessionStart` hook, `/ste`, `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator`, `/tenantext:free-review` and the panel.
When you have the links, skip the skill build of the plugin: with both forms, Claude Code lists each skill twice, as `<name>` and as `tenantext:<name>`.
The plugin skills are for a host that does not keep the kit clone, because the links point into the clone.
[The package README](../../packages/tenantext/README.md#claude-code-plugin) gives the build and the install of the plugin.

The Claude Code form has these gaps today:

- The `ops-footer` status line for Claude Code and the keys of the panel are standalone and opt-in (`install-statusline.mjs`), not installed by `install.sh` or the plugin.
- `agentcore` is not in the marketplace file. Its plugin `packages/agentcore-claude` loads in place with `claude --plugin-dir`.
- The memory chain `packages/memory-chain` is the Pi module `memory-search`; its Claude Code plugin is not part of the module. The plugin loads in place with `claude --plugin-dir`. Its on-demand search has a Pi form (the tool `memory_find`, which calls the native store tools of OpenViking and Hermes and reads the personal wiki `~/.llm-wiki` itself, with `wiki_recall` and its layered vault only as the fallback, and the skill `memory-search`) and a Claude Code form (the command `scripts/search.mjs` and the plugin skill `memory-search`); see [in-tree packages](../packages.md#memory-chain-packagesmemory-chain).

The other components have no Claude Code form in the kit:

- Claude Code has its own model selection, MCP client and question tool: `model-routing`, `mcp-codemode` and `questions`.
- `doctor`, `resources` and `herdr-watch` act on the Pi profile or on Pi sessions.
- `hermes`, `wiki` and `openviking` are Pi packages. The kit has no Claude Code form of them.
- `agy` is the form of the kit for Antigravity CLI; see [agy](#agy).

## Change a selection

To switch a single extension or skill off or on, use `/resources` inside Pi. To remove an optional module, run `pi remove` with its source; see [POST_INSTALL.md](../../POST_INSTALL.md#add-or-remove-an-optional-module). To turn an AWS row off, run an upgrade with a selection without it; see [Agent Toolkit for AWS](aws-agent-toolkit.md#turn-a-row-off-or-move-the-pin). To remove the `agy` module, run `python3 <clone>/scripts/kit_agy.py remove`; see [agy](#agy).
