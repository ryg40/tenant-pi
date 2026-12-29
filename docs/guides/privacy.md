# Privacy guide

The kit keeps the configuration of one Pi profile apart from another. It does not isolate the profiles from each other: any process of your OS user can read every profile.

- To see what separates profiles, read [separation is not isolation](#configuration-separation-is-not-isolation).
- To see what the installer reads, writes and sends, read [what the kit does and does not do](#what-the-kit-does-and-does-not-do).
- To see what one component reads, sends and stores, find it in [the component list](#component-reads-requests-and-writes).

The core install loads `copilot-usage`, `google-ultra-usage`, `anthropic-usage` and `doctor`. They read logins, and they send token requests. They need the user's agreement: without it, switch them off with `/resources`.

## Configuration separation is not isolation

| | Configuration separation | OS or remote-account isolation |
| --- | --- | --- |
| What it is | Each profile has its own directory. `PI_CODING_AGENT_DIR` selects it for one Pi process. | A separate OS user, container, virtual machine or remote account. The OS or the service enforces the boundary. |
| What the kit gives | Yes. `install.sh` creates a new profile directory with mode `0700`, and the template files with mode `0600`. | No. The kit creates no user, container, sandbox or account. |
| What it stops | Choices of one profile leaking into the `settings.json` of another. An accidental write into the live profile by the kit. | A process of one profile reading the files of another. |
| What it does not stop | Any process of the same OS user can read every profile and HOME. | Depends on the isolation that you choose. |

Every profile of one OS user shares these things:

- `HOME` and every file under it, for example `~/.llm-wiki/` of the wiki module and `~/.copilot` that `copilot-usage` reads.
  In the full edition, `anthropic-usage` also reads `~/.claude/.credentials.json`. <!-- edition:full-line -->
- The environment of the launching shell, for example `TENANTEXT_LITELLM_API_KEY`.
- The working directory and its project files. A trusted project `.pi/settings.json` can change Pi settings at launch.
- `$TMPDIR`.
- A remote account. Two profiles that log in to the same provider or the same memory service see the same account data. A peer ID or a profile name is not an account boundary.

For a real boundary, run each profile as a separate OS user, in a container, or in a virtual machine, with separate remote accounts. Not verified: any container or sandbox setup with this kit.

## What each location holds

| Location | Holds | Tracked by Git |
| --- | --- | --- |
| The kit clone | Reviewed source, the manifest, the templates, the in-tree packages. No user value. | Yes |
| `.local/` in the clone | Optional. The optional local deny list of the scanner. It can hold private state. | No. The Git ignore rule is not a security control. |
| The profile directory of `install.sh` | `settings.json` and `models.json` from the templates. After the first start, Pi adds `auth.json`, `models-store.json`, `sessions/`, `bin/` (only for a tool download), `npm/` for the npm modules, and module state. | No |
| The live profile `~/.pi/agent` | Your existing Pi setup. | `install.sh` refuses it and never writes it. |
| `~/.claude/settings.json` | Claude Code settings for this user. The kit sets defaults for telemetry and error reports before it installs or updates `tenantext@tenantext`. | No | <!-- edition:full-line -->
| `~/.claude/skills` | The links of `install.sh` to the skills of `packages/tenantext`, when `~/.claude` exists. | No | <!-- edition:full-line -->

### Memory modules

The core install has no memory module. Install one only after you agree to its storage and recall.

- Hermes stores text of the sessions below the profile.
- The wiki stores text in the vault. The extension itself writes there when the agent uses a wiki tool; see [an existing vault](../memory-modules.md#an-existing-vault). [The vault check](../memory-modules.md#the-vault-check) opens no file.

Warning: with `ambientPersonalVault: true`, the package default, the wiki also adds text from the vault to each prompt in each directory. That text goes to the model provider of the session.

## What the kit does and does not do

The setup and runtime check scripts are `install.sh`, `scripts/check_runtime.py` and `scripts/patch_extension_peers.mjs`. None of them:

- starts, stops or configures a service, a timer or a daemon;
- opens a network connection itself or makes a model call. The runtime downloads the modules that `install.sh` installs, through `npm`;
- reads `auth.json`, a session or a memory store;
- copies auth, sessions, memory, queues, keyring state or installed packages between profiles;
- writes, prints or resolves a secret value.

[Some modules are exceptions](#exceptions-of-single-modules).

### What the scripts do after your choice

- **Startup file.** `install.sh` edits one startup file only after the approval, an interactive yes or `--yes`. It backs up the file and writes a named alias block and a shared block for `pi` and `pi-core`. Bash uses `~/.bashrc`; Zsh uses `${ZDOTDIR:-$HOME}/.zshrc`. With `--shell none`, it edits no startup file. No script edits `~/.profile`.
- **`PATH`.** No script changes the path of your shell. The launcher and `pi-core` put `~/.local/share/tenant-pi/profile-bin` and the runtime directory first for child processes. The first directory contains only links to the `pi` and `pi-core` commands in `~/.local/bin`.
- **Commands.** The link `~/.local/bin/pi` selects the named launcher. The wrapper `~/.local/bin/pi-core` runs the executable directly with `~/.pi/core`. It clears inherited session metadata but keeps other environment variables. The installer copies no profile files into this directory. The command-only helper `scripts/kit_commands.py --apply` writes the default commands and their alias block without changing the named launcher.
- **Packages.** After the approval, `install.sh` installs the question module and the optional modules of `--with`. It runs `<runtime> install <spec>` for each npm module, with the profile directory. For the [macOS desktop upgrade](../../UPDATE.md#the-computer-use-version), it also runs `<runtime> remove` for the old package. No script runs `pip`, `git` or a system package manager, except `git` for the AWS rows (below).
- **Runtime.** `install.sh` runs the selected runtime (`pi` or the path of `--runtime`) only for these package changes. `scripts/check_runtime.py` runs `pi --version` with an empty temporary `PI_CODING_AGENT_DIR`. With `--pi` or `--launcher`, the check runs that runtime the same way.
- **Settings.** `install.sh` changes an existing settings file only after an approved proposal, and it backs up the file first. `scripts/patch_extension_peers.mjs` rewrites only the `package.json` files of installed npm modules of the profile; see [host peer overrides](../host-peer-overrides.md).

### Exceptions of single modules

#### macOS desktop

The [macOS desktop module](modules.md#computer-use-on-macos) installs a shared helper outside the profile. Its setup can fetch release files from GitHub if prebuilt files are missing. Pi can request Accessibility and Screen Recording at startup in terminal UI and RPC modes. The installer requests neither grant.

Warning: Setup can replace the entire `pi-computer-use.app` at the selected path.

Warning: The macOS tools can send screenshots, interface text, typed text and browser results to the model provider without per-action confirmation.

The browser tools use local HTTP and WebSockets and can open remote pages. They can run JavaScript in the managed browser even with `browser_use: false`. The reviewed source shows no telemetry sender. Not verified: runtime network traffic, grants, input or screenshots on macOS.

#### AWS rows

With an AWS row (`aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor`, `aws-emulator`), `install.sh` runs `git clone` and `git fetch` of the Agent Toolkit for AWS from GitHub when the kit clone is absent or not at the pin.

The server `aws-mcp` runs only in a session. It downloads the proxy with `uvx` and sends tool calls to the AWS MCP endpoint. The calls are unsigned unless `AWS_MCP_PROXY_PROFILES` names a profile. See [Agent Toolkit for AWS](aws-agent-toolkit.md#signing).

Only after the separate yes `--claude-aws`, it runs the `claude plugin` and `claude mcp` commands of the AWS rows. The plugin commands read the plugins from the kit clone. Not verified: whether Claude Code sends a request of its own during them. <!-- edition:full-line -->

#### okknow setup

With `--with okknow`, `install.sh` runs `okknow setup`. The wizard probes the chosen origin once: a GET of `/` and a POST to `/mcp` without credentials.

It sends an MCP `initialize` and `tools/list` with HTTP Basic authentication only after the user answers yes to `Send OPENKNOWLEDGE_USERNAME/PASSWORD to <origin>?`. With `--yes`, it does so only with `--probe-auth`, which `install.sh` does not pass. It sends nothing to another host and writes no credential.

<!-- edition:full -->
#### Claude Code

When `~/.claude` already exists and `claude` is on `PATH`, approval of the run covers the Claude Code settings and `tenantext@tenantext`.

- Before the plugin commands, `install.sh` adds missing keys to `env` in `~/.claude/settings.json`. It sets `DISABLE_TELEMETRY` to `"1"` to stop usage telemetry and feature flag requests. It sets `DISABLE_ERROR_REPORTING` to `"1"` to stop error reports. It keeps existing values and backs up the file before a change. To turn both services back on, remove both keys from `env`. The next Claude Code setup adds missing keys again.
- The `claude plugin` commands read `tenantext@tenantext` from the kit clone and write in `~/.claude/plugins` and `~/.claude/settings.json`. Not verified: whether Claude Code sends a request of its own during them.
- Only after a separate yes, `install.sh` also runs the `claude plugin` commands of the Linux computer-use module. Two of them, the marketplace add and the plugin install, use the network.

#### agy and OpenViking

With `--with agy` and the OpenViking Claude Code plugin, the hooks of `agy` send the conversation of each session to your OpenViking server. This happens in each later `agy` session, not during the run of `install.sh`.
<!-- /edition:full -->

### Files that the installer writes

A run that you approve writes the absent files of the profile directory. With Bash or Zsh, it also writes the launcher, and the default commands and alias blocks above; with `--shell none`, it writes none of these.
When `~/.claude` exists, it also writes the links in `~/.claude/skills`. <!-- edition:full-line -->

| With | It also writes |
| --- | --- |
| `okknow` | The link `~/.local/bin/okknow`, the user config `~/.config/okknow/config.json` (the origin only) and the `okknow` entry (a header command, not a credential) of `<profile>/mcp.json`. Pi stores MCP logins in `<profile>/mcp-auth.json`. |
| `servr` | The links `~/.local/bin/servr` and `~/.local/bin/artifactr`. No configuration. |
| `heliumpublic` | The link `~/.local/bin/heliumpublic`. No configuration. |
| `confluence` | The package entry `packages/confluence` of the profile settings and the link `~/.local/bin/confluence-kit`. It installs no `confluence` command, writes no configuration and sends no request. |
| `confluence`, when `~/.claude` exists | The link `~/.claude/skills/confluence` | <!-- edition:full-line -->
| `agent-mail` | The package entry `packages/agent-mail` of the profile settings, a copy of `agent_mail.py` and of the kit `.gitleaks.toml` in `~/.local/share/tenant-pi/agent-mail/` and the link `~/.local/bin/agent_mail.py`. The install makes no tracker call. |
| `agent-mail`, when `~/.claude` exists | The link `~/.claude/skills/agent-mail`. With the `claude` command on `PATH`, it runs the `claude plugin` commands of the plugin `agent-mail@agent-mail` under the approval of the run, as for `tenantext@tenantext`. | <!-- edition:full-line -->
| An AWS row | The kit clone in `~/.local/share/tenant-pi/git` and the skills entries of the profile settings |
| `aws-core` | The `aws-mcp` entry in `<profile>/mcp.json` (no credential and no profile name) and its record `<profile>/kit-aws.json` |
| `--claude-aws` | The `deniedMcpServers` entries of the kit in `~/.claude/settings.json`, the user-scope server `aws-mcp` with `claude mcp add-json`, and the record `~/.local/share/tenant-pi/kit-aws-claude.json`. Without `aws-core`, `--claude-aws` and `aws-emulator` write the link `~/.claude/skills/aws-emulator`. | <!-- edition:full-line -->

For the AWS rows, the run removes or replaces a skills entry only when it names the kit clone, and another part only when a kit record names it and the part equals the record.
For both telemetry and AWS changes, the installer preserves the indentation of `~/.claude/settings.json`. It replaces the file only if the contents still match what it read. <!-- edition:full-line -->

<!-- edition:full -->
With `--with agy`, it writes:

- Links in `~/.gemini/config/rules/` and `~/.gemini/config/skills/`, and the kit keys of `~/.gemini/config/hooks.json`.
- The record `~/.gemini/config/tenant-kit-allow-rules.json` of the allow rules that it added.
- The key `statusLine` of `~/.gemini/antigravity-cli/settings.json` (see [the agy status line](#agy-status-line)) and the record `~/.gemini/config/tenant-kit-statusline.json` of the exact `statusLine` value that it wrote.
- With the OpenViking Claude Code plugin: the `openviking` entry of `~/.gemini/config/mcp_config.json` and three allow rules in `~/.gemini/antigravity-cli/settings.json`.
- With the skills `herdr`, `dummies`, `okknow` and `heliumpublic`: sandbox rules in that file. These are read-only mounts of the config folders `herdr-skill` and `dummies-skill`, read-write mounts of the state folder `herdr-skill` and of the herdr-core runtime folder, and `command(...)` rules. The rules let the Herdr pane scripts, `page.py`, three read-only `okknow` commands and five allowed command prefixes of `heliumpublic` (`tab`, `get`, `snapshot`, `screenshot` and `open`) run outside the sandbox. The five `heliumpublic` prefixes apply only when the installer selects the `heliumpublic` skill for `agy`; `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file.
- With `agent-mail` too: the skill and rule links of `agent-mail` and the allow rule `command(python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check)`.

Before it changes the content of an existing `hooks.json`, `mcp_config.json` or `settings.json` of `agy`, it makes one backup of that file. Its own record files get no backup.

With the `herdr` command on `PATH`, it also runs `herdr integration install antigravity-cli`.
<!-- /edition:full -->

### Scripts that start other programs

- `scripts/check_runtime.py` starts child processes with the full environment of the caller. It replaces `PI_CODING_AGENT_DIR` for `pi --version`, and it reads `PATH` to find tools. Not verified: the behaviour of an arbitrary executable that the version checks start.
- `scripts/installed_versions.py` sends its own text to `python3` on each SSH host that you name, and writes no file there. It runs `git` and `--version` of the installed programs. It reads the launcher of Pi and the links of the skills, and prints versions, commits, dates and counts.
  It also runs `agy --version`, and it reads the plugin records of Claude Code and the skill links of `agy`. <!-- edition:full-line -->

## Credentials

- No template of the kit has a field for a secret value. In `models.json`, write a key as a `$NAME` reference.
- No credential store is required. Export the name in the launching shell, or read it from a store that you already use. A password manager is one example.
- `TENANTEXT_LITELLM_BASE_URL` is public configuration of the start line. `TENANTEXT_LITELLM_API_KEY` is a secret and never enters a file of the kit.
- Pi native `/login` writes `<profile>/auth.json`. That file belongs to Pi.
- [`tenant-pi account`](../../packages/tenantext/docs/accounts.md) runs separately from setup. It reads local Pi logins. Only `login` needs the network. Pi writes Codex logins in the profile. The command can update profile settings, meter preferences and the Herdr model table.
  It also reads local Claude logins. Claude Code writes its login in the slot folder. The command can also update the live Claude login and the slot store. With `/proc`, `use claude` checks `CLAUDE_CONFIG_DIR` for your Claude processes. It reports only process numbers. <!-- edition:full-line -->

## Component reads, requests and writes

The kit limits above do not apply to components after launch. The [module table](modules.md) gives their sources and conditions. These facts come from source reading, not runtime checks.

In each entry, "Reads and sends" covers credentials and requests, and "Writes" covers files and other changes. Most state files are below the profile directory `<profile>` or below HOME.

| Group | Components |
| --- | --- |
| [Quota meters and the footer](#quota-meters-and-the-footer) | `copilot-usage`, `google-ultra-usage`, `anthropic-usage`, `context-meter`, `ops-footer` |
| [Checks of the profile](#checks-of-the-profile) | `doctor` |
| [Herdr and coordinators](#herdr-and-coordinators) | `herdr-watch`, notes of typed texts, `commandr`, goal, context limit |
| [Memory and knowledge](#memory-and-knowledge) | `memory`, `memory-search`, `okknow`, `confluence`, `tracker-site` |
| [Skills that read your sessions](#skills-that-read-your-sessions) | `skill-doctor`, `bash-to-skills`, `workflow-from-chats` |
| [Other services](#other-services) | `servr`, `heliumpublic`, `agent-mail`, `loop-on-ci` and `fix-ci` |

### Quota meters and the footer

#### copilot-usage

Reads and sends:

- Reads the Pi login, `COPILOT_GITHUB_TOKEN`, `GH_TOKEN`, `GITHUB_TOKEN`, editor `apps.json` and `hosts.json`, Copilot CLI `config.json`, and `gh auth token`. Reads `COPILOT_HOME`, `GH_HOST`, `XDG_CONFIG_HOME` and Windows `LOCALAPPDATA` for discovery. Reads profile and shared HOME state.
- Sends candidate tokens in GET headers to `https://api.<domain>/copilot_internal/user` until one succeeds. Only an HTTP 401, 403 or 404 answer tries the next token.
- Mode `auto` needs a Copilot provider in Pi. Mode `on` probes regardless. Mode `off` sends nothing.

Writes: refreshes and writes no credential.

#### google-ultra-usage

Reads and sends:

- Each GET to `https://generativelanguage.googleapis.com/v1alpha:getUsagePerUserQuota` sends the access token in the Authorization header. It sends no prompt or conversation.
- Pi sessions with the same `google-ai-ultra` login share a footer request at most once every five minutes. Without a writable cache, this limit applies per session. `/usage` requests a reading on demand.

Writes: Pi can refresh the login under its lock and save it in the profile. The meter saves only times, the remaining percentage and model shares in [a private cache file](../../packages/tenantext/docs/google-ultra-usage.md#requests).

To disable it, set `enabled` to `false` in `<profile>/google-ultra-usage/settings.json` before startup.

#### anthropic-usage

Reads and sends: reads the Pi `anthropic` OAuth login, and profile and shared HOME state. Sends an active token as Bearer authentication in GET requests to `https://api.anthropic.com/api/oauth/usage`. Mode `off` sends nothing.
In the full edition without an account store, it reads the Claude Code login under `~/.claude` or `CLAUDE_CONFIG_DIR` first, then the Pi login. An authentication refusal tries the other active login, when available. With a store, the slot meters use only Claude Code logins, and a poll can send the active token of each enabled slot. With a `claude-account` store, each refresh also reads the store files and the `.claude.json` files, whose account IDs show the live slot. For the mark `login expired`, it reads the saved `.credentials.json` of each enabled slot that is not live and checks its access token and expiry time. These reads are local, with no network request. On macOS with the normal home folder, only a poll reads the Claude Code logins, at most once for each enabled slot. It reads the Keychain first, and the file only when the Keychain item is absent. With a different `HOME` on macOS, it checks the files as on Linux. <!-- edition:full-line -->
Between polls, the meter can hold the last token that it tried in memory. It writes no token to a file.

Writes: refreshes and writes no credential.

#### context-meter

Reads and sends:

- With `nextMoveUrl` set, sends at most one POST after each agent run. It holds session counters and the last 300 characters of the last user message, after whitespace normalization.
- Reads the variable named by `nextMoveKeyEnv` for a Bearer header; [the credential reference](../packages.md#decision-server-credential) names the default key.
- An empty URL, disabled decisions, unknown context usage, active requests and failure cooldown prevent calls.

Writes: reads and writes `<profile>/context-meter/settings.json`.

#### ops-footer

Reads and sends:

- **Health.** Sends unauthenticated GET requests to configured health URLs from `OPS_FOOTER_OK_HEALTH_URL`, `OPS_FOOTER_OV_HEALTH_URL` or its settings. Empty URLs disable requests.
- **okknow.** When the `okknow` CLI is present, runs `okknow --json doctor` at most once in 5 minutes. The CLI sends the credentials to its configured origin only, and the footer keeps only the state word.
- **OpenRouter.** The `openrouterUsage` setting defaults to `off` in `tenant-pi-core` and `auto` in `tenant-pi`. When it is `auto` and a key exists (`OPENROUTER_API_KEY`, then the key of the Pi `openrouter` provider through the model registry), sends `GET https://openrouter.ai/api/v1/key` and `GET https://openrouter.ai/api/v1/credits` with that key. It does so at most once in 5 minutes for all Pi sessions of the computer.
- Receives usage readings from other components, not their login files.
- With OpenViking, reads the state file of [the extraction alarm](../../packages/memory-chain/README.md#the-extraction-alarm), when it exists.

Writes:

- `<profile>/ops-footer/settings.json` and `settings.example.jsonc`.
- The shared OpenRouter reading `~/.cache/claude-pi-footer/openrouter-usage.json`: times, a 16-digit SHA-256 prefix of the key, limit, spend, reset interval and time, balance. Never the key.

<!-- edition:full -->
Antigravity quota, full edition only:

- When `agy` is on the `PATH` and the setting `antigravityUsage` is not `off`, runs `agy -p "/usage" --output-format json` at most once in 5 minutes for all Pi sessions of the computer. `agy` sends its own sign-in to its provider and also checks for its own updates.
- With `auto`, the footer first checks that the `agy` sign-in file `~/.gemini/antigravity-cli/antigravity-oauth-token` exists, with `stat` only. It never opens that file or any other `agy` file.
- Without a sign-in, `agy` itself can open a browser for the sign-in. The footer then stops it and runs no `agy` for 6 hours.
- Writes the shared Antigravity reading `~/.cache/claude-pi-footer/antigravity-usage.json`: times, group names, percents and reset times; no account name or address.

#### agy status line

Full edition only. `packages/agy/scripts/statusline-ops-footer.mjs`, the `statusLine` command that `--with agy` writes.

Reads:

- The status line input of `agy` on stdin and the `agy` transcript that the input names: only a regular file that is not a link, and below `~/.gemini/antigravity-cli/` only `brain/<id>/.system_generated/logs/transcript.jsonl`, by the path and by its real path.
- The quota settings and the credentials of the active Pi profile (`auth.json`, the Codex token files, the Copilot sources, the Claude Code login) with the existing helpers of `packages/tenantext`.
- With a `claude-account` store, each refresh also reads the store files and the `.claude.json` files, whose account IDs show the live slot. For the mark `login expired`, it reads the saved `.credentials.json` of each enabled slot that is not live and checks its access token and expiry time. These reads are local, with no network request. On macOS with the normal home folder, only a background poll reads the Claude Code logins, at most once for each enabled slot. It reads the Keychain first, and the file only when the Keychain item is absent. With a different `HOME` on macOS, it checks the files as on Linux. The poll saves the usage limits, their times, a short hash of the account ID and a mark for an expired or unreadable login in `usage-<slot>.json`. It does not save the login.
- The key `openviking` of `~/.gemini/config/hooks.json` and the OpenViking cursors.
- The watch records of the `herdr` skill for its own pane (`~/.local/state/herdr-skill/watches/`, or under `XDG_STATE_HOME`; see [the herdr-watch guide](../../packages/tenantext/docs/herdr-watch.md#the-watch-row)): pane IDs, pane names, times and process IDs. Not verified in a live `agy` session.
- The `agy` sign-in file with `stat` only, through `antigravitySignInMtime` of `antigravity.ts`. It never opens `~/.gemini/antigravity-cli/settings.json`, the sign-in file or another login file of `agy`.

Sends, only in a detached background run under a lock file (a `python3` child holds a kernel `flock` lock on it):

- The usage requests of these credentials.
- The unauthenticated health GET requests to the `healthUrls` of `~/.pi/agent/ops-footer/settings.json` and `<profile>/ops-footer/settings.json`.
- `okknow --json doctor`, the `servr` check and `agy -p "/usage"`, as `ops-footer` does.

Writes:

- Removes a watch record whose process is gone or whose start is more than its timeout plus 10 minutes ago.
- Shares `~/.cache/claude-pi-footer/` with `ops-footer`: writes `agy-session-<id>.json` (the transcript path and offset, token counts, alert times, input fields such as the session ID and name, folder, model and cost, the printed rows of the last full run with folder, branch and the other values shown, their width, theme, folder, agent state and terminal address, and a SHA-256 of the input with the size and time of the transcript; no message text), `agy-session-<id>.run` (the process ID and start time of the run at work; removed when the run has saved its rows), `okknow.json`, `servr.json`, `health.json`, `codex-usage.json`, `copilot-usage.json`, `antigravity-usage.json`, `usage*.json` and empty `.lock` files (mode `0600`) that stay.
- Before the first prompt, `<id>` is the terminal address. Deletes `agy-session-*` files of both kinds older than 14 days.

The names of the Codex and Copilot files depend on the profile:

- Only the real folder of the default profile has the plain names `codex-usage.json` and `copilot-usage.json`. That is `~/.pi/profiles/tenant-pi`, else `~/.pi/profiles/tenant-pi-full` of an older install, else `~/.pi/profiles/main`.
- Each other profile, also a separate `tenant-pi-full` folder next to `tenant-pi`, gets `codex-usage-<key>.json` and `copilot-usage-<key>.json`. `<key>` is 8 hex digits of the SHA-256 of the real profile path. A link `tenant-pi-full -> tenant-pi` shares the plain cache.
- `PI_CODING_AGENT_DIR` selects a profile only when it names an existing folder. A reading is shown only when its stored `profileKey` equals the key of the profile.

#### claude status line

Full edition only. `packages/tenantext/claude-code/scripts/statusline-pi-footer.mjs`, the `statusLine` command that `packages/tenantext/claude-code/install-statusline.mjs` writes.

Reads:

- The status line input of Claude Code on stdin, the session transcript at `transcript_path`, `~/.claude/settings.json` (or under `CLAUDE_CONFIG_DIR`) and `~/.claude.json`.
- OpenViking state files under `~/.openviking/state/` (or `OPENVIKING_HOME`), and settings of `~/.pi/agent` (or `PI_CODING_AGENT_DIR`).
- The Pi profile of the quota rows: the profile variable of the script when set (see [the package README](../../packages/tenantext/docs/claude-code.md#claude-code-status-line)), else `~/.pi/profiles/tenant-pi` when it is a folder, else `~/.pi/profiles/tenant-pi-full` of an older install, else `~/.pi/profiles/main`. `PI_CODING_AGENT_DIR` does not select it.
- Only `dpopKey.x` and `dpopKey.y` of the `google-ai-ultra` key of the profile's `auth.json`, to find the shared Google AI Ultra reading `google-ultra-<id>.json` of that login. It never contacts Google.
- With a `claude-account` store, each refresh also reads the store files and the `.claude.json` files, whose account IDs show the live slot. For the mark `login expired`, it reads the saved `.credentials.json` of each enabled slot that is not live and checks its access token and expiry time. These reads are local, with no network request. On macOS with the normal home folder, only a background poll reads the Claude Code logins, at most once for each enabled slot. It reads the Keychain first, and the file only when the Keychain item is absent. With a different `HOME` on macOS, it checks the files as on Linux. The poll saves the usage limits, their times, a short hash of the account ID and a mark for an expired or unreadable login in `usage-<slot>.json`. It does not save the login.

Sends:

- Unauthenticated GET requests to configured `OK` and `OV` `healthUrls` from the footer settings.
- In detached background runs under exclusive `.lock` files, it reads the credentials of that Pi profile (`auth.json`, Codex token files, Copilot sources) and the Claude Code login (or `claude-account` slot folders), and sends their usage GET requests (`https://api.anthropic.com/api/oauth/usage`, Codex, Copilot).
- In such a run, it runs `agy -p "/usage"` for Antigravity quota when configured (checking the `agy` sign-in file with `stat` only), and sends the two OpenRouter budget GET requests only when `openrouterUsage` is `auto` and the environment supplies `OPENROUTER_API_KEY`.
- On error, it runs `~/.claude/statusline.sh` (or under `CLAUDE_CONFIG_DIR`) with `bash`.

Writes:

- Shares `~/.cache/claude-pi-footer/` (or under `XDG_CACHE_HOME`) with `ops-footer` and the `agy` status line. It writes `session-<id>.json` (transcript offset, token totals, context estimates, alert times, and `input.context_window` with `context_window_size`, computed `used_tokens` and `inputAt`; no message text), `rate-limits*.json`, `usage*.json`, `health.json`, `codex-usage.json`, `copilot-usage.json`, `antigravity-usage.json`, `openrouter-usage.json` and `.lock` files (mode `0600`).
- Deletes `session-*.json` files older than 14 days.
- The standalone installer `packages/tenantext/claude-code/install-statusline.mjs` writes only the `statusLine` key of `<claude-dir>/settings.json` (after a `.bak-<UTC time>` backup when changing an existing file), its ownership record `<claude-dir>/tenantext/tenant-kit-statusline.json` (mode `0600`, no backup), and the keys of [the claude panel](#claude-panel).

#### claude panel

Full edition only. `packages/tenantext/claude-code/hooks/panel.tsx`, a module of the `tenantext` Claude Code plugin, drawn above the prompt.

Reads and sends:

- In a Herdr pane, reads the watch records of the `herdr` skill for its own pane every 10 seconds (`~/.local/state/herdr-skill/watches/`, or under `XDG_STATE_HOME`; see [the herdr-watch guide](../../packages/tenantext/docs/herdr-watch.md#the-watch-row)): pane IDs, pane names, times and process IDs. Checks a process with `/proc/<pid>` on Linux, else runs `kill -0 <pid>`.
- Reads the variables `HC_TERMINAL_ID`, `HERDR_PANE_ID`, `HERDR_SKILL_STATE_DIR`, `XDG_STATE_HOME` and `HOME`, and the settings keys `modelSettings` and `effortLevel`.
- Sends no request.

Writes:

- Removes a watch record whose process is gone or whose start is more than its timeout plus 10 minutes ago.
- Each press of the effort switch runs `/effort <level>`. Claude Code then saves the level as the default of the model in `settings.json`, except `max`, which holds for the session only.
- `install-statusline.mjs` writes the keys of the panel to `<claude-dir>/keybindings.json` (after a `.bak-<UTC time>` backup when changing an existing file) and its record `<claude-dir>/tenantext/tenant-kit-keybindings.json` (mode `0600`, no backup).
<!-- /edition:full -->

### Checks of the profile

#### doctor

Reads and sends: reads profile `auth.json`, configured Codex token files and the credential sources of the Copilot and Anthropic meters. Uses their usage endpoints, token headers, authentication fallback and mode conditions. Checks the Google AI Ultra login locally without contacting Google. Reads profile and project settings, plus OpenViking configuration when wiki embeddings are configured.

Writes: `fix` writes extension settings and copies existing files to `.bak`. The shell fix can add the package to `settings.json` and replace package peer entries under `node_modules/@earendil-works` with links. Without `PI_CODING_AGENT_DIR`, the shell form uses the live `~/.pi/agent`.

### Herdr and coordinators

#### herdr-watch row in Pi

Reads: in the terminal interface, Pi reads the [watch records](../../packages/tenantext/docs/herdr-watch.md#the-watch-row) of its own Herdr pane at session start and every 10 seconds. The records contain pane IDs, pane names, times and process IDs. Pi checks each process with signal zero. Drawing the row makes no model request. The coordinator also checks the task ledger. An uncollected outcome can start a model turn with the task key and status.

Writes: Pi removes a record if its process is gone or its age exceeds the timeout by more than 10 minutes.

#### Notes of typed texts

In a coordinator pane of the Herdr app, `duty.py` of the `herdr` skill gets each text that comes in at the prompt and each answer in a question dialog.

Warning: a secret that the owner types goes in clear text into the task ledger.

Reads and sends:

- It leaves out an input that is one message of another agent. In doubt it keeps the whole input, also with text of other agents.
- No request is sent, but an agent that runs `duty.py list` sends the text to its model provider. Each agent pane of the space can run it, also a task pane with another provider.

Writes:

- Up to 4,000 characters of each text go in clear text into the task ledger `spaces/core-<space>/tasks.json` (mode `0600`) in `HERDR_SKILL_STATE_DIR`, else in `herdr-skill` under `XDG_STATE_HOME`, else in `~/.local/state/herdr-skill`. `duty.py sort` without `--text` copies the text into a second row.
- A closed row leaves the file at the first ledger write after 14 days; an open one stays.
- The row of a dialog answer holds the question, the choices that the owner picked, the owner's own text and the note. The row of a cut text also holds its original length and the path of the transcript.
- A text that gets no row leaves a missed note without the text in `missed-words/` beside the ledger: the time, the pane, the cause and the path of the transcript. `duty.py close` removes it.

<!-- edition:full -->
Claude Code and `agy`, full edition only. These reads stay on this computer:

- For a typed text in Claude Code, `duty.py` reads the last 1 MiB of the transcript of that session, for at most 5 seconds, to find out whether the text is a scheduled prompt.
- The hook of `agy` reads the command line of its parent process, to leave out an `agy -p` run. For a text from `agy`, `duty.py` also reads the last 8 MiB of the transcript of that conversation, to find the turn that the text started.
- The row of a text from `agy` also holds the ID of the `agy` conversation and the step count of the turn.
<!-- /edition:full -->

#### commandr

Reads and sends: `commandr pass` reads the Herdr app question files in `~/.local/state/herdr-app/chat-requests/`, with question, option and permission text. It runs `hc get` for the space of a pane. For each other machine that you configure, it runs a read-only reader through `hc exec`, which brings the question text of that machine here. It reads no credential, makes no model request and sends no answer. `queue`, `status` and `doctor` send nothing.

Writes: of these commands, only `pass` writes: question text, options, permission details and simulated decisions in `~/.local/state/commandr/` (or `COMMANDR_STATE_ROOT`), files with mode `0600`. The text has no time limit: it stays until you [remove it](../../packages/commandr/README.md#remove).

#### commandr dryrun, headstart and record

None of these commands starts by itself, answers a question or sends anything to a pane.

Reads and sends:

- `commandr dryrun` reads the question files of this machine, as `pass` does, and of the machines in `COMMANDR_MACHINES` or in the `settings.json` of its own state folder (`--state`). These can be other machines than those of `pass`. For each question that its rules do not decide, it sends the header, the question, the options with their descriptions and its policy text to the judge server of `GLIDE_BASE_URL`, with the key of `GLIDE_API_KEY`. Without an address or a key it sends nothing.
- `commandr headstart` sends the question, the recommended option and its description to the address of `COMMANDR_HEADSTART_URL`, also with `GLIDE_API_KEY` when it is set. Without an address it sends nothing.
- `commandr dryrun-report` and `commandr record pass` or `loop` read the Claude Code and Pi session files, `dryrun-report` on each machine that the log of the dry run names, and `record` on this machine or on those that you name with `--on`. On this machine these are `~/.claude/projects`, `~/.local/state/claude-accounts/*/projects`, `~/.pi/agent/sessions` and `~/.pi/profiles/*/sessions`. For another machine, a read-only reader runs there through `hc exec` and brings the dialogs with your answers here. They make no model request.
- `commandr record compare` reads only the record. It prints the start of the question and of your answer for each row where the rules would have chosen another option.

The rules keep back a question that holds the form of a key, but they cannot know each secret. Give an address only to a model that may read your questions.

Writes: files with mode `0600` in the state folder of Commandr. The text has no time limit: it stays until you [remove it](../../packages/commandr/README.md#remove).

- `dryrun/` (or the folder of `--state`) holds question text, options, permission details, simulated decisions, and for each judge request a line before it and a line after its reply. These lines hold no question text and no key.
- `headstart.jsonl` holds scores and question ids, with no question text.
- `record/` (or `COMMANDR_RECORD_ROOT`, or its old name `PICOMMANDR_RECORD_ROOT`) holds question text, options, your answers and notes, and the paths of the session files.

#### commandr heavy

Reads: `commandr heavy status` reads the process table of this computer in `/proc`: which of your processes have the lock file open, and the folder, command line, pane ID and CPU use of the holder. It prints them and sends nothing.

Writes: `commandr heavy run` writes one line beside the lock (default `~/.cache/heavy-jobs/heavy.holder`, mode `0600`): the folder, the command with its arguments, the process ID, the pane ID, the start and the limit. It removes the line at the end of the run.

#### commandr watch and fleet

Reads: both run `hc ls` and `hc get` for the live agent panes: address, name, folder, labels, status and the time of the status. The answer of `hc get` also holds the text of an open question; the commands do not use it. They read the session records of Claude Code in `~/.claude/sessions` and `~/.local/state/claude-accounts/*/sessions`, two values of the environment of these processes in `/proc` (the pane ID and the account folder), the token counts at the end of each session file, the quota files in `~/.cache/claude-pi-footer/` and the free disk space. They read no login file.

For each other machine in `watch.machines` of `settings.json`, they send the reader through `hc exec`. It gives back the pane ID, the account slot and the token count of each session, and `df` gives the free space. They send nothing else, and nothing to a model or a provider.

Shows: the names and keys of the spaces, pane addresses, roles, status, accounts, sizes, percentages and times. No question text and no text of a session.

Writes: only `watch` writes, to `watch.json` in the state folder of Commandr (or the file of `--state`), with mode `0600`: the last look at each pane, the sizes, the quota readings, and the address and time of each open question. A pane that ended leaves these parts at the next look. Its address can stay longer: as the last coordinator of a space until the loss of it is told, and in the list of changed coordinators until the next output. The quota readings stay until newer ones replace them. Beside the file, `watch` makes an empty lock file with the suffix `.lock`, also `0600`, which stays. An error of another program is stored and shown only as a short cause and its exit code, never with its text.

#### commandr tell and order-space

Reads: `hc ls`, `hc get` and `hc read` for the pane that gets the text, to find it and to see that its input is empty. For `order-space`, `duty.py newest` of the `herdr` skill reads the duty book and the missed notes of the space, here or through `hc exec` on the machine of that space. It gives only times and counts, never a text. `tell list` reads the record file of each other machine to which a request went, through `hc exec`.

Sends: `hc send` gives the text to one coordinator, also on another machine. That coordinator sends it to its model provider.

Writes: `requests.json` in the state folder of Commandr on the sending machine, with mode `0600`: the text of each request and each space order, its source, its times, the space key, the pane address, the state, and the answer of Commandr. An answer to a request from another machine is in the file of the machine of Commandr. A row leaves the file at the next write after 30 days. A write that was killed can leave a copy `requests.json.tmp.<number>` with the same texts until the next write. Without a later write a row stays until you [remove it](../../packages/commandr/README.md#remove).

#### commandr copy

Reads and sends: `commandr copy run` reads the folders in `copy.folders` of `settings.json` on the machine in `copy.machine`, over SSH with `rsync`. It writes nothing there and sends nothing else. `status` and `restore` use only this computer.

Writes: in the folder of `copy.to`, a private copy (each folder `0700`) of all that these folders hold: texts, records, and also keys, passwords and login files that lie there. Leave a file out with `copy.exclude`. A file that you delete on the other machine stays in the older copies until `keep` newer ones exist. The target has a small file with the name of the machine, the paths of the folders, and the time and cause of the last failure, without a file name. Each copy has one with the same name and paths, the times and the counts, and a list with the name, size and SHA-256 of each file. `restore` writes the same content into the folder that you name. The messages of `rsync` go to the terminal, or to the journal of the service, and can hold file names.

Nothing starts a copy by itself until you turn on the timer.

#### commandr order

Reads and sends: runs `hc ls`, `hc get` and `hc read` for the live agent panes, to find the coordinators and to see that an input is empty. `hc send` gives each coordinator the ID of the order and the path of the file. A coordinator that reads the file sends the text of the open orders to its model provider.

Writes: `add`, `replace` and `end` add lines to `~/.config/herdr-skill/orders.jsonl` (mode `0600`): the text, the scope, the state and the times. The history stays until you delete the file. With `--machine`, and later with `replace`, `end` and `send`, it sends the order and the name of this machine over SSH to `commandr` on each named machine, which writes them to the same file there.

#### commandr export, done and digest

None of these starts by itself. A user service for `export` is in the package as a file, and only you turn it on.

Reads: `commandr export run` reads what `watch` and `fleet` read, except the free disk space, and sends the same reader to the other machines of `watch.machines`. It also reads the store of Commandr: the questions, `watch.json`, the two record files and `settings.json`. It runs `commandr tell list`, which reads `requests.json` here and, for an open request, on the machine to which it went, and `commandr copy status`, which reads only this computer. `commandr done` runs `hc get` for its own pane, to find the space. Nothing goes to a model or a provider.

Writes: `export run` writes six files to `export/` in the state folder of Commandr, the folder with mode `0700` and the files with `0600`, so only your account and the administrator of the computer can read them. They hold names and keys of spaces, names of machines, pane addresses, roles, status, IDs of accounts, sizes, percentages, times, the class and state of each question and request, and the state and size of the last daily copy. They hold no text of a question, a request, an answer or a session, no alias of an account, no path and no error text. Each run replaces them, and the last ones stay.

`commandr done` and `commandr digest add` add your text to `deliverables.jsonl` and `digest.jsonl` in the state folder (mode `0600`), and the next export copies all of these lines. They have no time limit. Put no secret into them. A program that you let read the export folder sees all of this.

#### Coordinators before a handoff

In a terminal of herdr-core, `handoff.py` of the `herdr` skill writes the label `skill.before` on the new coordinator terminal: it holds the session IDs and the paths of the session files of up to 20 earlier coordinators, and each program that can use `hc` on this computer can read it. No request is sent.

<!-- edition:full -->
#### Session record of Claude Code

Full edition only. In a terminal of herdr-core, a hook of the `tenantext` plugin writes the session ID and the path of the session file into the record `desktop-chat` of that terminal. Each program that can use `hc` on this computer can read it; the chat page of Pi Roam does. The end of the session clears the record. No request is sent.

The hook also keeps one small file per terminal, with a time and the last event and session ID, in `herdr-chat-pane-<uid>/` under `XDG_RUNTIME_DIR` or the temp folder. The folder has mode `0700`.
<!-- /edition:full -->

#### Goal of the owner

Reads and sends: the text of a `/goal` is in one file per space or session, `~/.local/state/commandr/goals/` (or under `XDG_STATE_HOME`). `space-<space>.json` is the goal of a coordinator space: the text, its state and times, the session and the terminal of its holder. The Pi module `goal` and `handoff.py` of the `herdr` skill read it. It goes into the prompts of the holder, and thus to its model provider.

Writes: `goal` and `handoff.py` write the file (mode `0600`). `handoff.py` prints a goal that stays behind or that another one replaces, in the old pane only. The handoff journal and the report of `--reconcile` hold no goal text.

<!-- edition:full -->
Claude Code and `agy`, full edition only. The `Stop` hooks `goal-carry.mjs` read the space record. They and `handoff.py` read the `/goal` rows of the transcript of their own session; for `agy` also the full log beside it. The `claude` panel and the `agy` status line read the record for the goal row. No request is sent. The hooks change the state, the holder and the hold count of the record.
<!-- /edition:full -->

#### Context limit of a coordinator

Reads and sends: the Pi module `goal` reads `~/.config/herdr-skill/handoff.json`, the context size of the session and the labels of its terminal (`hc get`), for the handoff row and the order. At the limit, it also reads the attempt records of `handoff.py`. No request is sent of its own; its message starts one more model turn.

Writes: one file per session with a token count, `~/.local/state/herdr-skill/handoff-limit/` (mode `0600`), removed at a turn end below the limit.

<!-- edition:full -->
Claude Code and `agy`, full edition only. The `Stop` hooks read the same files and the token counts in the transcript of their own session, in Claude Code from its last 8 MiB. The Claude Code panel and the `agy` status line read the limit, the labels of the terminal and these counts for the handoff row. No request is sent. They write the same file.
<!-- /edition:full -->

### Memory and knowledge

#### memory

The memory viewer of the local server.

Reads and sends:

- With no settings file it reads only its synthetic sample data and sends no request.
- With `~/.config/tenant-servr/memory-sources.json` (mode 0600) it reads the private memory that the file names and shows it on the page `/memory/` of the local server, behind its login:
  - an OpenViking key and an OpenKnowledge user name and password from credential files of mode 0600, sent only to the server address of that source;
  - the files of an llm-wiki vault and of hermes-memory;
  - AgentCore memory records through the named sign-in profile of your AWS configuration.
- It reads no credential from an environment variable. Nothing that it reads goes to another computer or into a log line.

Writes: no file, and nothing toward a memory system, with one exception: the review of an AgentCore source with a `review` setting moves one proposed record.

#### memory-search

The Pi tool `memory_find` of `packages/memory-chain`.

Reads and sends:

- Sends the query to the OpenViking server through the tool `openviking_find` of the `openviking` module, and calls `memory_search` of the `hermes` module.
- Reads the personal wiki `~/.llm-wiki/wiki/` as local files. `wiki_recall` of the `wiki` module is the fallback; it can send the query to a remote embedder of the wiki.
- Reads the optional private key file `~/.config/owner-popup/decider.key` (under `XDG_CONFIG_HOME` when it is absolute), then `DECISION_API_KEY`.
- When that file is valid or `DECISION_API_KEY` is set, sends the query and the hit texts (at most 200 characters each, without the hit ids), with the selected key, to a decision model on a loopback address only. See [the decider ranker](../../packages/memory-chain/README.md#the-decider-ranker).

Writes: no file, and it changes no memory text. `memory_search` of Hermes updates its usage counters for the hits.

The `agy` skill (full edition only) runs the same search as a command, which reads `~/.config` and the Hermes files of the Pi agent folder. It writes no file and changes no memory text. <!-- edition:full-line -->

#### okknow

Reads and sends: reads `OPENKNOWLEDGE_USERNAME` and `OPENKNOWLEDGE_PASSWORD` and sends them as HTTP Basic authentication to the configured origin only: MCP requests to `/mcp` and GET requests to `/api/document`. Refuses another origin, redirects and proxies. `auth-header` prints the header only to a pipe, for the MCP header command.

Writes: `~/.config/okknow/config.json` with `okknow setup`, and a copy of a page under `~/.cache/okknow/backups/` before a replace.

#### confluence

The wrapper `confluence-kit` starts the `confluence` command of confluence-cli, which the user installs. Page text goes into the conversation and so to the model provider.

Reads and sends, the wrapper:

- Reads `TENANT_CONFLUENCE_WRITES`, `CONFLUENCE_CLI_ANALYTICS` and `PATH`. It reads no credential, no config file and no `~/.netrc`, prints no argument and makes no request.
- Passes its whole environment to `confluence`, `CONFLUENCE_API_TOKEN` included, and adds only `CONFLUENCE_READ_ONLY=true` while writes are off and `CONFLUENCE_CLI_ANALYTICS=false` when that variable is unset.

Reads and sends, the command `confluence`:

- Reads `CONFLUENCE_DOMAIN`, `CONFLUENCE_AUTH_TYPE`, `CONFLUENCE_EMAIL`, `CONFLUENCE_API_TOKEN` and the other `CONFLUENCE_*` variables, else its config file `config.json` in `$CONFLUENCE_CONFIG_DIR`, `~/.confluence-cli` or `~/.config/confluence-cli`. For a profile with no token it reads the macOS Keychain, then `~/.netrc` or `$NETRC`.
- Sends the credentials and the requests of the command to the configured Confluence site only. confluence-cli refuses a full URL of `api` to another origin.
- Its usage statistics (`CONFLUENCE_CLI_ANALYTICS`) send nothing: they count each command in a local `stats.json`.

Writes:

- By default the wrapper refuses each command that changes or deletes Confluence data before the start. The wrapper writes no file.
- With `TENANT_CONFLUENCE_WRITES=1`, `confluence` creates, changes and deletes pages, comments, attachments, properties and versions. The skill asks the user before each one.
- `export`, `attachments --download`, `edit -o` and `convert -o` write local files where the caller names them, also over an existing file.

#### tracker-site

Reads and sends:

- Reads `GITEA_TOKEN`, the configured token variable or token file for GET headers to `issues.api` or `TRACKER_ISSUES_API`.
- Publication reads a credential file for Bearer-authenticated HTML POST or PUT requests. Updates also send the receipt edit token; a GET checks the share URL.
- OpenKnowledge detection reads `~/.pi/agent/mcp.json`; the store adapter makes no remote writes.
  In the full edition, the detection also reads `~/.claude.json`. <!-- edition:full-line -->

Writes: the repository brief and, by default, `~/.pi/agent/tracker-state/<repo-slug>/`. Writes publication receipts with edit tokens under `~/.pi/agent/tracker-publications/`. Both defaults are in the live profile, not the profile of `PI_CODING_AGENT_DIR`.

### Skills that read your sessions

#### skill-doctor

Reads and sends:

- By default, reads the sessions of your agents from the OpenViking server that the OpenViking configuration names (`OPENVIKING_*` variables, `~/.openviking/ovcli.conf`, `~/.openviking/ov.conf`; with `OPENVIKING_CREDENTIAL_SOURCE=env` the variables only), and the sessions of your other agent harnesses from their local files.
- Sends GET requests only, with the API key of that configuration in the `Authorization` header and the account and user of that configuration in the identity headers. Uses no proxy and no redirect.
- Reads the local session files of all your agent harnesses instead in these cases: no configured server, a server that does not answer (a connection error, a timeout, HTTP 5xx, a health reply with `healthy: false`), or `--source local`. A refused credential ends the run without a local read.
- Reads the installed skill files, read-only, and runs `git` to find the repositories and their `origin` remote. `--open` starts the default browser on the report file.

Writes: the collected sessions, `report.json` and `report.html` to a new temporary directory from `mktemp -d`, never into a repository. The report holds excerpts of transcripts: share it only on purpose.

#### bash-to-skills

Reads and sends: reads the local session files of Pi (`PI_CODING_AGENT_DIR`, `~/.pi/agent` and each folder of `~/.pi/profiles`), read-only, and the file names of the script folder `~/.local/share/tenant-pi/scripts` (or under `XDG_DATA_HOME`). Sends no request and reads no OpenViking server.
In the full edition, it also reads the local session files of Claude Code (`~/.claude/projects`, or under `CLAUDE_CONFIG_DIR`), read-only, and the report can hold their session file paths. <!-- edition:full-line -->

Writes: `report.md` and `report.json` to a new temporary directory, or to the folder of `--out`. The report holds command shapes, counts, folder names and session file paths. A shape leaves out the argument values, a credential-shaped part becomes `<redacted>`, and a shape that names a secret with a value becomes `<line left out: may hold a secret>`.

Warning: the redaction can miss a secret. It does not see a value with no password word before it, for example `mysql -pX` or `curl -u me:X`, or a name and its value apart, for example in a table. Keep the report local.

#### workflow-from-chats

Reads and sends: reads the local session files of Pi (`PI_CODING_AGENT_DIR`, `~/.pi/agent` and each folder of `~/.pi/profiles`), read-only. Its script sends no request. The agent that runs the skill reads the result, the rules and the memories, so they go to its model provider. It opens no session file.
In the full edition, it also reads the local session files of Claude Code (`~/.claude/projects`, `CLAUDE_CONFIG_DIR` and each folder of `${XDG_STATE_HOME:-~/.local/state}/claude-accounts`) and of `agy` (`~/.gemini/antigravity-cli/brain`), read-only. <!-- edition:full-line -->

Writes: `words.jsonl` (mode `0600`) to a new private temporary directory. The file holds the full text of what you typed and chose, and session file paths. A credential-shaped part, also of a path, becomes `<redacted>`, and a line that names a password, a token or another secret with a value becomes `<line left out: may hold a secret>`. The file stays until you delete it.

Warning: the redaction can miss a secret, of the same kinds as for `bash-to-skills`.

### Other services

#### servr

The local server and the CLI `artifactr`. The server listens on `127.0.0.1` and answers requests from a loopback address only. Its pages need a login with the admin key; the server reads only the hash of the key.

**The admin key.** `servr start` (with no verifier file) and `servr login rotate` write the new admin key into one password system and read it back. No other command reads a password system.

| Password system | How servr reaches it |
| --- | --- |
| The macOS Keychain | `security` |
| Bitwarden | `bw` with `BW_SESSION` or, if it is blank or unset, the [optional read-only session cache](../../packages/servr/README.md#the-login) while it is younger than 12 hours. `bw` can contact its Bitwarden server. |
| Vault | `vault` with `VAULT_ADDR` and its token. `vault` can contact the server of `VAULT_ADDR`. |
| A file, when you choose it | `~/.config/tenant-servr/admin-key` of mode 0600 |

The key goes to these programs only on standard input. Each program gets only the environment variables of its allow list: `vault` and `security` get no `BW_SESSION`, and `bw` gets no `VAULT_TOKEN`.

**A remote store.** Without the key `remote`, the artifact commands and pages send no request to another computer. With `artifactr setup --remote HOST`:

- An upload sends the file, the title, the file name, the repo name and the picture of `--thumb` to HOST over SSH, after the local scan and only then. `thumb` sends the slug and the picture. `list`, `delete`, `open` and `doctor` send the command and the slugs.
- `ssh` uses the SSH configuration and keys of the user.

**The scan.** The secret scanner of the kit runs on the file before an upload. The upload writes into the local store, or into the store of HOST.

**Thumbnails.** At startup and after changes, servr checks for missing Artifactr thumbnails.

- It can run `server/artifactr_thumbnail.py` with Bubblewrap, system Python and PyQt6, one child at a time.
- For a screenshot of a page, it first runs a Chromium of this computer in its own Bubblewrap sandbox: the script of the page runs there, with no network, user files, store, session, cookies or browser profile, and nothing goes to another computer. The key `artifactrBrowser` with the value `false` turns this browser off.
- To the isolated child, only document bytes, a screenshot, or the bytes of a picture that `artifactr upload --thumb` or `artifactr thumb` gives, go through standard input. The child has no host network, user files, store, session or cookies. It reads system libraries and fonts and runs no document script.

**Local requests.** The CLI sends `GET /healthz` to the port of the server, and with the local token of the server run its status requests. `open` asks Sheprd to show the page in a Herdr pane.

Writes:

- The store `~/.local/share/tenant-artifactr/store/`, including a private versioned JPEG beside the source when rendering succeeds.
- The state file, the log, the event token and the local CLI token in `~/.local/state/tenant-servr/`.
- `~/.config/tenant-servr/config.json` with `artifactr setup` or `artifactr retention`, and the verifier file `~/.config/tenant-servr/admin-login.json` with the hash of the admin key.
- One item in the chosen password system: a Keychain internet password, a Bitwarden Login item in no folder, the Vault KV field `kv/tenant-servr/<host>/admin`, or the file `admin-key`.
- A scratch copy of the file for the scan in the temporary directory. With the key `remote`, an upload writes only this copy on this computer.

Deletes: `artifactr delete` deletes the named artifacts of the store. With a retention setting, the server deletes the older artifacts of the store.

<!-- edition:full -->
#### The Chatr section of servr

Full edition only. The section Chatr runs the program `herdr-chat-bridge` of the Herdr app from the `PATH` of the server as a child process. With no `herdr-chat-bridge` on the `PATH`, the server runs no program for the section, and its pages say that the bridge is missing. `packages/servr/docs/chat-websocket.md` has the details and lists each check of the socket.

**Who can open it.** The Chatr pages accept a live admin session or the local CLI token. The WebSocket `/chat/ws/<address>` needs a live admin session (the local CLI token alone does not pass) and a same-origin request: one `Origin` header that names the `Host` of the request, and no `Sec-Fetch-Site` header or one that says `same-origin`. The socket needs no earlier request of the thread page `/chat/t/<address>`.

**What the bridge gets.** The server runs `list` as needed for the list page `/chat`. It starts `stream <address>` for each WebSocket that it admits, when the bridge is installed. The child gets only these environment variables, when they are set: `PATH`, `HOME`, the `XDG_*` and `LC_*` variables, `LANG`, `LANGUAGE`, `CLAUDE_CONFIG_DIR`, `PI_CODING_AGENT_DIR`, `HC_SOCKET` and `HERDR_APP_HOME`. `servr start` gives the server the same variables.

**What the pages show.**

- The list page shows the agent terminals that the bridge lists: the name, the address, the agent, the state, the folder and the chat state.
- servr passes each line that the bridge gives for its terminal, with the chat text of the agent session, to the signed-in thread page of that WebSocket. The bridge reads that chat text from the session files of the agent.
- A thread that the page loaded stays visible in the browser tab after the login session ends or the socket closes. Close the tab to remove it.

**What the page can send.** The composer of the thread page sends a prompt or a stop command. servr passes these two commands of the signed-in page to the bridge, and the bridge decides each one. The agent handles a sent prompt as a prompt typed in its terminal: its own storage and its own requests to its model provider apply.

Writes:

- The server saves no list and no chat text to disk. It keeps the last list in memory until the next list replaces it or the server stops, and it uses that list again for up to 2 seconds. It sends the lines of a bridge only to the page of that bridge.
- The log of the server gets the request line and the status of each plain HTTP answer, so it holds the terminal addresses of the thread pages and of the refused sockets. A socket that opens gets no request line.
- The log also gets the start and the stop of each `stream` bridge (the address, the process ID, the way it stopped and the exit code) and the name of an error type. It never gets a line of the bridge, a frame of the page or an environment value.
<!-- /edition:full -->

#### heliumpublic

Reads and sends: reads `~/.config/heliumpublic/config.json` (or `HELIUMPUBLIC_*` overrides) and connects over key-only SSH (`StrictHostKeyChecking=yes`, `GlobalKnownHostsFile=/dev/null`, `UserKnownHostsFile=<knownHostsFile>`) to the configured seat. Runs `agent-browser` over CDP or the configured Pi launcher in the seat. Browser text, screenshots and seat replies enter the conversation and go to the model provider.

Writes: only a copied screenshot file to the caller-named path or to the current directory (mode `0600`). It deletes the temporary screenshot file and directory in the seat. Writes no config file or credential.

Warning: A screenshot replaces an existing file at the output path.

#### agent-mail

Reads and sends:

- Reads `GITEA_TOKEN`, `TRACKER_API`, else `git config tracker.api` of the working folder, `AGENT_MAIL_TRUSTED_HOSTS`, the role variables (`AGENT_MAIL_ROLE`, `HERDR_ROLE`) and the `role` of the herdr skill record of the pane.
- The hook of Pi (before each agent run) runs `agent_mail.py check --trusted-only` at most once in 5 minutes. The hook also skips it for 5 minutes after a failed or timed-out check.
- The check sends `GITEA_TOKEN` in `Authorization: token` GET requests to the tracker of `TRACKER_API`, or to the tracker of `git config tracker.api` only when its host is in `AGENT_MAIL_TRUSTED_HOSTS`. Else it sends no request and no token. The test compares host names only, so each port of a listed host is trusted.
- The command refuses plain HTTP to a host that is not loopback, a public mirror and a redirect.
- `send --post`, `claim`, `reply --post`, `close` and `init` write issues, comments and labels on the tracker. The skill runs them only after the owner's word.

Writes: the check cache `check-<key>.json` and the failure stamp `hook-failed-<key>` in `AGENT_MAIL_CACHE_DIR`, else `agent-mail` in `XDG_CACHE_HOME` or `~/.cache`. The install writes the command copy and the link ([above](#files-that-the-installer-writes)).

In the full edition, the hooks of Claude Code (`SessionStart` and each `UserPromptSubmit`) and the `agy` rule run the same check with the same limits. The Claude Code hooks also skip it for 5 minutes after a failed or timed-out check. The install also writes the plugin and the `agy` allow rule. <!-- edition:full-line -->

#### loop-on-ci and fix-ci

Reads and sends:

- `ci.py` reads the checks and job logs of one commit: from GitHub with the sign-in of `gh`, or from Forgejo with `GITEA_TOKEN`, which goes only to the server of `TRACKER_API` or `tracker.api`. When neither is set, the script sends no token. It stops when that address names another server than the remote, or another port than a remote with `http` or `https`.
- It starts and changes nothing on the host. The agent reads the logs, so their text goes to its model provider.
- A call that asks for a repair allows commits and normal pushes to the named branch.

Writes: `logs` writes the job logs in clear text to a new temporary directory that only you can read. Nothing removes it.

For the tool download into `<profile>/bin/`, see [the module guide](modules.md#components).

## What the scanner checks

`scripts/scan.sh` checks the tracked files before they leave the host: secrets, host values and files that hide content from the scan. It runs offline. See [secret handling](../secret-handling.md).

The scanner does not check untracked files, a profile directory, a secret that is split over lines or encrypted, or commit author names.

`scripts/publish_check.py` also scans each file of the publish set for private-key and token patterns, and for the content classes of [the public reader rules](../publishing.md#public-reader-rules). Neither check is a full secret audit.
