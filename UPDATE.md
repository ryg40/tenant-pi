# Update

This page is for a user who keeps this repository as the Pi configuration of a profile.

## Get the changes

1. Pull the changes. Git merges them with your own commits and stops at a conflict.

   ```sh
   git pull
   ```

2. Read the update block of each snapshot that the pull brought. The command prints the message of each new commit, the newest first.

   ```sh
   git log ORIG_HEAD..HEAD
   ```

   Each snapshot commit and its tag carry one update block. The block names the Pi pin, the package folders that need `npm ci --ignore-scripts`, and the install templates that changed. A pull over more than one snapshot brings more than one block, and `git log -1` shows only the last one. When the tag of a snapshot has a release entry on the release page of the repository, that entry holds the full release notes.

3. In each open Pi session, type `/reload`. Pi loads the changed extensions, skills and prompts of `packages/tenantext` again.

2026-12-16: After the pull, run this command from the kit root. It removes only broken `side-browser` links to this clone. An upgrade with `--with agy` (full edition only) already removes the agy link.

```sh
python3 - <<'PY'
from pathlib import Path
target = Path.cwd() / "packages/tenantext/skills/side-browser"
try:
    target.lstat()
except FileNotFoundError:
    for folder in (".claude/skills", ".gemini/config/skills"):
        link = Path.home() / folder / target.name
        if link.is_symlink() and link.readlink() == target:
            link.unlink()
PY
```

Before you rebuild the [plugin skills](packages/tenantext/README.md#claude-code-plugin), delete `packages/tenantext/claude-code/skills/side-browser` if it exists. The old build created this folder. Git ignores it. After the rebuild, update the plugin if you installed it.

Run `./install.sh --upgrade <name>` once on each host to add [`account`](packages/tenantext/docs/accounts.md) to the profile launcher. Select the shell that you use.

A pull changes no file of the profile directory. The profile keeps its `settings.json` and `models.json`; see [A template of the kit changed](POST_INSTALL.md#a-template-of-the-kit-changed).

When an update block names a package folder on the line `npm ci --ignore-scripts needed in:`, run `npm ci --ignore-scripts` in that folder.

With `claude-account` slots (`claude1`, `claude2`, `claude3`), run upgrades outside a slot session, because manual `claude plugin ...` and `claude mcp ...` commands follow `CLAUDE_CONFIG_DIR`. An upgrade reaches each account at its next start, and running sessions keep the old config until they restart. After an update that adds a slot, run `node packages/tenantext/claude-code/install-launcher.mjs --slots` again from the checkout that the `claude1` link points into.

## Checks

A clean clone of a release tag needs no test run. For a clone with your own changes, run the checks. Each command must exit with 0.

```sh
python3 scripts/check.py --tier fast
cd packages/tenantext && npm ci && npm test && npm run typecheck
```

The Tenantext tests and the type check need the Pi packages linked into `packages/tenantext/node_modules`; see [package tests](docs/packages.md#tests).

## Native MCP in both editions

The kit now uses the built-in Pi MCP client. `--with all` includes `mcp-codemode`.
For one release, `--with mcp` selects `mcp-codemode` and prints a notice. Update saved commands now.
`okknow` and `aws-core` add their servers to `mcp.json` without a separate MCP module.

Every upgrade of an adapter profile backs up the settings and server files under `<profile>/backups/mcp-native-<UTC time>/`.
It converts `mcp-adapter.json` to `mcp.json`, removes the adapter package from the settings and enables native MCP with codemode.
An unrecognized `mcp.json` or loss of a required kit server stops the upgrade before any change.
Read [the conversion and restore instructions](docs/guides/modules.md#the-switch-of-an-adapter-profile) before you retry.

Warning: Without `mcp-adapter.json`, the upgrade removes the adapter but cannot convert servers from other files.

Check `/mcp` after the upgrade. Sign in again where necessary. Pi disables servers with unsupported settings.
Herdr now keeps native Pi MCP settings even with `--strict`.

## The Pi version

The tested Pi version has one home: `runtime.piVersion` in `config/manifest.json`. `runtime.piAcceptedRange` beside it is the range of an installed Pi that the checks accept.

To move to a new Pi version, for example `1.4.0`:

1. Move the pin from the repository root. The command changes only `config/manifest.json`.

   ```sh
   PYTHONDONTWRITEBYTECODE=1 python3 scripts/pi_update.py pin --version 1.4.0
   ```

2. Qualify the version in an isolated work directory with a short path. The JSON has `passed: true` when each step passed. See [Pi update checks](docs/pi-update.md) for the range rule and the report.

   ```sh
   Q=$(mktemp -d /tmp/qpin.XXXXXX)
   PYTHONDONTWRITEBYTECODE=1 python3 scripts/pi_update.py qualify --version 1.4.0 --workdir "$Q/run" > "$Q/qualify.json"
   ```

3. Install that Pi version, then run the checks. `git diff --stat` shows the one changed file.
4. Commit the file.

### Release notes of Pi for the kit

Pi 1.5.2 adds a fork choice when a session's folder no longer exists, including extension-driven session switches. It also fixes failed imports leaving copies and updates the Anthropic OAuth client version. No kit installer, settings, extension or skill migration is identified from these changes. Interactive session recovery and native-provider authentication remain outside the offline qualification.

Pi 1.6.0 has one breaking change: `render()` of an extension component returns `readonly string[]`, and `Container` returns a cached array. No kit extension changes render output in place; the Tenantext typecheck passes. Pi 1.6.0 adds GPT-6.2 Sol (500K context on Codex) and GPT-6.2 Astra (272K) to the Pi catalog. The Codex gateway routes now take the exact catalog prices and limits and still cap each route at 272,000 tokens. RPC session replacement runs `session_start` handlers once, and `--mode json` keeps the events of `session_start` handlers. `pi.exec` reports 128 plus the signal number for a command that a signal ends. The `find` tool takes path patterns relative to the search directory. No kit installer, settings, extension or skill migration is identified from these changes. Interactive TUI behavior and live provider requests remain outside the offline qualification.

Pi 1.6.1 has one breaking change: the setting `showCacheMissNotices` becomes four settings under `notices` (`cacheMisses`, `cacheWarming`, `compactionCosts` and `reasoningDrops`), and `SettingsManager.getShowCacheMissNotices()` and `setShowCacheMissNotices()` are removed. No kit settings template, installer, extension or test names the old setting or the removed methods. `after_provider_response` now also fires for HTTP error responses and for each retried attempt of the OpenAI, Azure OpenAI, Anthropic and Google APIs. The gateway provider `litellm-codex` of the Tenantext `codex-accounts` extension uses the OpenAI completions API and needed a fix: its substitute response for a gateway HTTP error had no account header, so the second event of an error cleared the selected account. The substitute response now carries each valid account header of the real response. The fix also works with Pi 1.6.0, which fires the event only from the wrapper of the extension. The handler ignores each other provider. First-time setup now asks only about analytics, and it reports the blocked program status `kind=permission`. The settings template sets `enableAnalytics` and `theme`, and no kit file depends on the setup screen or on a program status kind. No kit file uses the new `blockedKind` option or the `fullOutputError` and `full_output_error` fields. Pi 1.6.1 fixes `setEditorText()` and `pasteToEditor()`, which did not repaint the editor when a command handler called them after an `await`; the `/recall` command of the Tenantext `cross-session-recall` extension calls `setEditorText()` after it awaits `select()`, so it gets the fix and needs no change. Interactive first-time setup, the Herdr display of the blocked kind, the editor repaint of `/recall` and live gateway requests with errors and retries remain outside the offline qualification.

Pi 1.7.0 removes install reports, `enableInstallTelemetry`, its settings methods and `PI_TELEMETRY`. The kit drops the obsolete setting from new profiles and keeps `enableAnalytics: false`. An upgrade need not delete the old key from an existing profile. The qualification tool keeps the environment override for candidates older than 1.7.0. Terminal resume can now preserve the kit profile through `--agent-dir` and repeat tool restrictions. No launcher change is needed. The new codemode image options, provider defaults, cache changes and TUI fixes need no kit migration.

Pi 1.8.0 has three breaking changes. On Windows, `getShellConfig()` gives `commandTransport: "env"` for `bash.exe`, and the command goes in the variable that `SHELL_COMMAND_ENV_VAR` names. `SessionManager.open(path)` without `sessionDir` creates the sessions of `/new`, `/fork` and `/clone` in the default folder of the cwd, not in the folder of the opened file. The OpenRouter image API of chat completions is now `openrouter-chat-images`, and `openrouter-images` is the `POST /images` endpoint. No kit file calls `getShellConfig()` or `SessionManager.open()`, and no kit template sets an OpenRouter API. The Tenantext extensions start each program with `execFile` or `spawn` and a fixed program name. The Herdr scripts read Pi sessions in `<agent dir>/sessions/<folder of the cwd>`, the default folder, and no kit launcher opens a session with `--session <path>`. Pi now creates a session folder only at the first write of a session file; the Herdr search of a missing folder finds no file. No kit installer, settings, extension or skill migration is identified. Not verified: Windows, an interactive session and live MCP servers with the new MCP revision 2026-07-28.

Full edition only. `packages/agy-codemode` moves `@earendil-works/pi-codemode` and `@earendil-works/pi-mcp` to 1.8.0. `install.sh` keeps installed 1.7.0 packages, so after this update run `npm ci --ignore-scripts --omit=dev` in `packages/agy-codemode` on a host that uses `agy` with `mcp-codemode`.

Pi 1.9.1 has no breaking change. It adds radius memberships and a `model` section in the system prompt, fixes the usage in the export header, and stops waiting for the close of an MCP stdio server after about 2.5 s. No kit installer, settings, extension or skill migration is identified. The `wiki` module moves to 0.13.1 in the same update; see [the wiki facts](docs/memory-modules.md#wiki-what-the-pinned-source-does). Not verified: an interactive session and live MCP servers.

Pi 1.10.0 has one breaking change: the `reachesTools` of the `codemode` tool returns no tools. Codemode scripts now wait for the tools of a pending namespace, and an extension declares such a namespace with `pi.registerPendingNamespace()`. No kit extension reads `reachesTools` or registers a tool from a `tool_call` handler. The four `herdr-watch` tools are registered when the extension loads. `openviking-pi` registers its `openviking_*` tools after the handshake, and `before_agent_start` waits for the handshake, so the tools are there before the first turn. Pi now shows a connecting MCP server as a pending namespace. `packages/agy-codemode` stays at `@earendil-works/pi-codemode` and `@earendil-works/pi-mcp` 1.8.0; 1.10.0 of both exists, and its pending namespaces are an optional addition. Pi 1.10.0 adds GPT-6.3 Astra. The kit moves `codex/astra` of `role_set.py` and the alias `astra` of the `codex-auto/astra` gateway route to `gpt-6.3-astra`. The catalog entry has no `off` level and maps `minimal` to `low`, because the model refuses the efforts `none` and `minimal`, so `codex/astra` offers `low` to `max`. Its prices equal those of GPT-6.2 Astra. The kit removes the older Astra versions: the `codex-accounts` extension replaces the built-in `openai-codex` provider with the same provider without `gpt-6-astra` and `gpt-6.2-astra`, the account providers leave them out, and `herdr-role-set --models` leaves them out of the Copilot list. The `model` section of the system prompt now follows a model switch in `before_agent_start`. The `before_agent_start` handlers of `command-rules` and `agent-mail` do not read the model and had no workaround. AGENTS.md through a symlink or Windows path casing is no longer added twice, a symlinked extension file loads once, and Windows file edits in different casing share one queue: no kit change, because no kit file has a workaround and the kit targets Linux and macOS. The new thinking levels from the llama.cpp chat template apply only to the `llama.cpp` provider of Pi. The kit profiles reach llama-swap models through LiteLLM with `openai-completions`, so they are not affected unless a profile uses the `llama.cpp` provider. The removed Radius startup intro, faster long-transcript rendering, faster non-ASCII text layout and fixed cache-miss notices after cache warming need no kit change, because no kit file configures or works around those internal Pi behaviors. The Qwen Token Plan thinking fixes need no kit change, because no kit profile or extension configures that provider. Not verified: an interactive session, live MCP servers, and a live request to `gpt-6.3-astra` or to the gateway route.

## The module versions

Each npm module of the kit has an exact version in `source.spec` of `config/manifest.json`: `hermes`, `wiki`, `questions`, `computer-use` and `computer-use-macos`. `pi update --extensions` does not move an exact `npm:` spec. After a kit update that moves a version, run `install.sh --upgrade <name> --with <modules>`. It installs each spec of the manifest, and npm replaces an older range of the profile, also one major behind. To move a module, the maintainer reviews the new version, edits its `source.spec` in `config/manifest.json` and changes each doc line that names the old version. The steps below for `computer-use` add the Claude Code plugin.

The AWS rows (`aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor`, `aws-emulator`) have a `git` source. It is one URL and one full commit in `source.commit`, the same for the six rows. To move them, the maintainer does these steps:

1. Read the upstream diff from the old commit: the skill lists, the hooks, the MCP entries and the proxy version.
2. Set the new commit in the six rows.
3. Change each gap fact and doc line that names the old commit or the old proxy version.

Then `install.sh --upgrade <name> --with <the AWS rows>` checks out the new commit in the clone. With `--claude-aws`, it also updates the Claude Code plugins that the kit installed. The run fails when a kit plugin is not at the new commit after the update. See [Agent Toolkit for AWS](docs/guides/aws-agent-toolkit.md#turn-a-row-off-or-move-the-pin).

## The computer-use version

A new version of `computer-use` needs three moves (`pi update --extensions` skips a pinned npm version, from a source reading of the Pi package manager).

1. The kit: change `source.spec` of `computer-use` in `config/manifest.json` to the new exact version. Change each gap fact and each doc line that names the old version. Then run the qualification of the kit pin, as in step 2 of [the Pi version](#the-pi-version). The `profile-load` step installs the new spec and loads its extension and skill.
2. Each Pi profile: run the `computer-use` line of [the optional modules](INSTALL.md#optional-modules) with the new version, then type `/reload`. Pi replaces the old line of the profile settings, because the package name is the same. The postinstall script downloads the binary of the new version. `install.sh --upgrade <name> --with computer-use` does the same with the spec of the manifest.
3. Claude Code: run `claude plugin marketplace update computer-use-linux`, then `claude plugin update computer-use-linux@computer-use-linux`, and start a new session. The marketplace gives its newest release, which can differ from the kit pin; see [the Claude Code plugin](docs/guides/modules.md#claude-code-plugin).

A new version of `computer-use-macos` needs the first two moves only; it has no Claude Code plugin.

1. The kit: change `source.spec` of `computer-use-macos` in `config/manifest.json`. Check the exact version of its optional runtime `@amaster.ai/pi-computer-use-cua-driver-darwin-universal` and of the Cua Driver in it, and change each gap fact and each doc line that names an old version. The `profile-load` step installs and loads the new spec only when the qualification runs on macOS; on Linux it installs the Linux module.
2. Each Pi profile, on the Mac, in zsh: run `install.sh --upgrade <name> --with computer-use-macos`, then type `/reload`. A new driver build can need the macOS grants again at the first tool call.

`/tenantext-doctor` reports the installed version of a profile against the kit pin.

## The servr rename

This change renames the optional module `artifacts`. The server is now servr, and the page and the store of the files are now artifactr. It is a breaking change: no command, route, setting or folder of the old names stays, and the code reads none of them.

| Before | After |
| --- | --- |
| The module `artifacts` (`install.sh --with artifacts`), the package `packages/artifacts` | The module `servr` (`install.sh --with servr`), the package `packages/servr` |
| The CLI `artifacts` | The CLI `servr` for the server (`setup --port`, `start`, `off`, `status`, `events`, `walkr-url`, `login`, `migrate`) and the CLI `artifactr` for the files (`setup --remote`, `upload`, `list`, `open`, `archive`, `restore`, `delete`, `retitle`, `retention`, `doctor`) |
| The skills `artifacts` and `artifacts-server`, the command `/artifacts-server` | The skills `artifactr` and `servr`, the command `/servr` |
| The pages `/artifacts` and `/artifacts/archive` | `/artifactr` and `/artifactr/archive` |
| `~/.config/tenant-artifacts/`, `~/.local/state/tenant-artifacts/` | `~/.config/tenant-servr/`, `~/.local/state/tenant-servr/` |
| `~/.local/share/tenant-artifacts/store` | `~/.local/share/tenant-artifactr/store` |
| The Bitwarden item `tenant-artifacts admin (<host>)`, the Vault path `kv/tenant-artifacts/<host>/admin` | `tenant-servr admin (<host>)`, `kv/tenant-servr/<host>/admin` |
| The footer setting `showArtifactServer` | `showServr` |
| The event channel `/events/v1` | `/events/v2` |

Do these steps one time on each computer with the old module. With a remote store, do them on both computers.

1. Stop the old server before the pull: `artifacts off`. After the pull, the old CLI is gone; then `servr migrate --stop-old` stops it instead on Linux. On macOS it stops nothing and prints the steps to stop the old server by hand.
2. Pull the changes, then run `install.sh --upgrade <name>` with `servr` in place of `artifacts` in `--with`. The run adds `<clone>/packages/servr` to the profile and links `servr`, `artifactr` and their two skills.
3. Run `servr migrate --dry-run`, then `servr migrate`. It copies the configuration files of the server and the store into the new folders, keeps their modes, and deletes nothing. A second run says `already migrated`.
4. Do what each `owner:` line of the migration says: rename the Bitwarden item, or move the Vault secret, to the new name. The key stays the same.
5. Remove the old entries that the `stale:` lines name, for example the entry `<clone>/packages/artifacts` in the `packages` list of the profile settings, `~/.local/bin/artifacts`, the links `~/.claude/skills/artifacts` and `~/.claude/skills/artifacts-server`, and the agy rule link `~/.gemini/config/rules/tenant-kit-artifacts.md` (full edition only). The installer leaves them.
6. Start the server: `servr start`. Log in again in the browser with the same key: the session cookie has a new name.
7. In each `ops-footer/settings.json` with the key `showArtifactServer`, rename the key to `showServr`.

When the old folders hold nothing that you need any more, you can remove them by hand. `servr migrate` never removes them.
