# Update

This page is for a user who keeps this repository as the Pi configuration of a profile.

## From an older core or the full edition

Read this section before the pull when this computer had the full edition, or a core of 2026-12-20 or earlier. That kit set up parts for Claude Code and `agy`. This core does not call, change or remove them. The update deletes nothing.
In the full edition, this section is only for a move to the core: the full edition keeps these parts. <!-- edition:full-line -->

Before the pull, the old kit is still in the clone:

1. When Claude Code is still installed, list its plugins and marketplaces: `claude plugin list` and `claude plugin marketplace list`. An older core and the full edition can both have installed the kit plugins `tenantext@tenantext` and `agent-mail@agent-mail`, with the marketplaces `tenantext` and `agent-mail`. Remove each one that the list shows: `claude plugin uninstall tenantext@tenantext --scope user`, `claude plugin uninstall agent-mail@agent-mail`, `claude plugin marketplace remove tenantext` and `claude plugin marketplace remove agent-mail`. Keep each plugin and marketplace of another source. The pull removes the plugin files from the clone.
2. After the full edition with `agy`, run `python3 scripts/kit_agy.py remove`. The core does not have that script.
3. When you installed the Claude Code status line or its key bindings, run `node packages/tenantext/claude-code/install-statusline.mjs remove`. The pull removes that script and the status line itself.
4. When you installed the launchers of Claude Code, remove their links in `~/.local/bin`: `claude`, `tenant-claude`, `claude1`, `claude2`, `claude3`, `claude-account` and `codex-account`. With account slots, first run `claude-account use <slot>` for the login that `claude` must keep. Look at each link with `ls -l`. Remove only a link into this clone: `claude` can also be the program itself.

After the pull, find the rest from the kit root and remove it by hand:

| What stays | How to find it | How to remove it |
| --- | --- | --- |
| The skill links of the kit in `~/.claude/skills`, also a link through another link (for example `~/.claude/skills/herdr` to `~/.agents/skills/herdr`) | `find ~/.claude/skills -maxdepth 1 -type l -exec sh -c 'case "$(readlink -f "$1")" in "$PWD"/*) echo "$1";; esac' sh {} \;` lists each link whose last target is in this clone. | Remove each listed link with `rm`. Keep `~/.agents/skills/herdr`: Pi uses it. |
| The Walkr skill copies in `~/.claude/skills` | `~/.claude/.walkr-setup.json` names each copy. | Remove each copy that you did not change, then the manifest. |
| The settings of the kit in `~/.claude/settings.json` | The `env` entries `DISABLE_TELEMETRY` and `DISABLE_ERROR_REPORTING`, the `deniedMcpServers` entries of `--claude-aws`, and the backups `settings.json.backup-*` | Edit the file. Remove the backups. |
| What the removal of the status line leaves in `~/.claude` | The backups `settings.json.bak-*` and `keybindings.json.bak-*`, and the records `tenant-kit-statusline.json` and `tenant-kit-keybindings.json` in the folder `tenantext` | Remove them when you do not need the backups. Without Claude Code, also remove an empty `skills` folder, a `settings.json` that holds only `{}` and a `keybindings.json` with no binding. |
| The status line and the launchers, when you pulled before you removed them | The `statusLine` entry of `~/.claude/settings.json` that names `statusline-pi-footer.mjs`, the bindings that `~/.claude/tenantext/tenant-kit-keybindings.json` names, and the links of step 4 above that point into this clone | Edit the two files. Remove the links. |
| The entries of Claude Code and `agy` for the herdr skill | Find them by harness, not by a word in the model ID: a Pi model ID can hold `claude`. In `~/.config/herdr-skill/models.json`, an entry under the key `claude` or `agy` of a role, and a reviewer slot with `"harness": "claude"` or `"harness": "agy"`. In `model-table.json`, a row with that `harness` value. | Remove the entry, the slot or the row. Keep each entry and row of the harness `pi`. |

When `~/.claude` is empty after these steps and you do not use Claude Code, remove the folder with `rmdir ~/.claude`.

What the core refuses now, and where it stays:

- `herdr-role-set` refuses a role set with a Claude Code or `agy` label: exit 2, no pane. The choice stays in the Herdr app. Choose a Pi label in its Role models window.
- The Models section of Configuratr does not show the entries of Claude Code and `agy`. It saves nothing in a reviewer slot that holds one of them: choose another slot.
- `servr travelr run` moves a queued Travelr job of Claude Code or `agy` to `~/.local/state/tenant-servr/travelr/jobs/bad/` and prints the reason. `servr travelr jobs` lists the file with the reason. A job of the outbox moves to `outbox/rejected/`, beside a file `<name>.reason.txt`. Remove these files when you do not need them.
- The Anthropic meter is off when its saved source list holds only `claude-code`. To read the Pi login, set `"sources": ["pi"]` in `<profile>/anthropic-usage/settings.json`.
- A Herdr pane that runs Claude Code or `agy` stays as it is. The core does not make it the coordinator and does not read its transcript.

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

3. The line `Pi pin:` of each update block shows if the Pi version changed. When it did, [install the tested version](INSTALL.md#install-pi) first.
4. [Refresh installed copies](#refresh-installed-copies) before you reload Pi. A pull changes files in the clone, not the copies in your home folder.
5. Load the update in each open Pi session.
   - When no block shows a new version, type `/reload`. Pi loads the changed extensions, skills and prompts again.
   - When a block shows a new version, quit each open Pi session and start it again. `/reload` keeps the old Pi version.

## Refresh installed copies

Run `git diff --name-only ORIG_HEAD HEAD` to see what changed in the pull. Refresh only the parts that changed and that you use. Links into the clone need no copy step.

When an update block names a package folder on the line `npm ci --ignore-scripts needed in:`, run `npm ci --ignore-scripts` in that folder. Return to the kit root after each run.

2026-12-24: Plain language by ISO 24495-1:2023 replaces Simplified English in the rule block. Running sessions keep the old block: run `/reload` in Pi. Then run `/tenantext-doctor`. The row `rules-pi` says whether the block is current and on.
The rows `rules-claude` and `rules-agy` say the same for Claude Code and `agy`. Start a new Claude Code session after the [plugin update](#claude-code-plugins). <!-- edition:full-line -->

<!-- edition:full -->
If you use `CLAUDE_CONFIG_DIR`, note its value first. Run upgrades outside a Claude Code account slot, with `CLAUDE_CONFIG_DIR` unset. Manual `claude plugin` and `claude mcp` commands use that variable to select the configuration.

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

2026-12-24: The command `/ste` is now `/plain`. An upgrade with `--with agy` removes the old `agy` link. In Claude Code, the new command comes with the [plugin update](#claude-code-plugins). Your saved choice for the rules stays in Claude Code only: in `agy`, an old `/ste off` is lost at the upgrade, so type `/plain off` again and do its steps.

Before you rebuild the [plugin skills](packages/tenantext/README.md#claude-code-plugin), delete `packages/tenantext/claude-code/skills/side-browser` if it exists. The old build created this folder. Git ignores it.

If you bundle plugin skills, run `python3 packages/tenantext/claude-code/build-skills.py` before any installer or plugin update.

For a non-slot folder other than `~/.claude`, prefix each manual plugin command with `CLAUDE_CONFIG_DIR` set to that folder. For an installed `tenantext` or `agent-mail` plugin, check the source with `claude plugin marketplace list`. It must point to the package in the clone you pulled.
<!-- /edition:full -->

Warning: An upgrade turns off omitted kit AWS rows in this Pi profile. `--with all` omits AWS, `computer-use-macos`, `agent-mail`, `commandr`, `confluence` and `memory-search`.
In the full edition, an upgrade removes omitted kit AWS plugins from Claude Code only with `--claude-aws` or your approval at the prompt, and `--with all` also omits `agy`. <!-- edition:full-line -->

For the rows below, run `./install.sh --upgrade <name>` from the kit root for each affected profile. Select your shell and all the modules you use in one run. For example, for `main` with only Walkr and agent mail, run `./install.sh --upgrade main --with walkr,agent-mail`.

| What changed | What the upgrade refreshes |
| --- | --- |
| Launcher or shell setup | Select `bash` or `zsh` for the named launcher, `pi-core` and the aliases. This adds [`account`](packages/tenantext/docs/accounts.md) to older launchers. Open a new shell in the kit root. The last profile you set up becomes the default. |
| Profile templates | The installer adds missing files and updates individual settings. Compare existing `settings.json` and `models.json` with [the templates](POST_INSTALL.md#a-template-of-the-kit-changed) by hand. |
| Module versions or server entries | Select the [npm and AWS modules](#the-module-versions), `mcp-codemode` and `okknow` that you use. The installer keeps your saved `okknow` origin. After npm changes, [apply the peer overrides](POST_INSTALL.md#update-the-npm-modules) again. See also [computer-use](#the-computer-use-version). |
| Walkr skills or prompts | Select `walkr` for the copies of the Walkr setup: the skills in your home folders and the prompts in `<profile>/prompts`. For the home folders alone, run `walkr setup --global` instead. It does not update Pi prompts. |
| App pages | Select `servr` or `walkr` for the corresponding build. For the pages alone, run `servr build --if-needed` or `walkr build --if-needed` with Node 24 and npm. Both commands reuse a current build. |
| Agent mail or the kit `.gitleaks.toml` | Select `agent-mail` for `agent_mail.py` and `.gitleaks.toml` in `~/.local/share/tenant-pi/agent-mail/`. |
| DUMMIES autostart text | Add `--dummies` to turn on the switch and refresh the block in the profile instruction file. All Pi profiles share the switch. Reports start automatically only in profiles with the block. |
| Herdr integration | With `herdr` on `PATH`, the installer runs `herdr integration install pi` for the profile. Check for a `herdr:` warning. |
| `agy` (full edition only) | With `~/.gemini/config` in place, select `agy` for the hooks, allow rules and status line. Herdr integration needs `herdr` on `PATH`. Include `mcp-codemode` for its server entry. The [server list](docs/guides/agy.md#codemode-in-agy) stays yours. Start a new `agy` session. | <!-- edition:full-line -->

If you installed Walkr in a project, run `walkr setup` again from that project's root. This updates the project skills, `.pi/prompts` and the standard Walkr block in `AGENTS.md`. Then return to the kit root.

<!-- edition:full -->
### Claude Code plugins

Claude Code keeps plugin copies by version, for example in `<config folder>/plugins/cache/tenantext/tenantext/<version>/`. A pull and `/reload` in Pi do not refresh them. A new version refreshes the versioned cache. Claude Code can also load plugins directly from the marketplace folder.

Before you update, follow the [steps for bundled skills and the marketplace](#refresh-installed-copies).

When `~/.claude` already exists and `claude` is on `PATH`, `./install.sh --upgrade <name>` installs or updates `tenantext` there. It adds missing telemetry defaults. If you select `agent-mail`, it also installs or updates that plugin. To update only an installed `tenantext` plugin, run:

```sh
claude plugin marketplace update tenantext
claude plugin update tenantext@tenantext --scope user
```

For `agent-mail`, run `claude plugin marketplace update agent-mail`, then `claude plugin update agent-mail@agent-mail --scope user`.

If you installed the standalone status line or panel keys, run `node packages/tenantext/claude-code/install-statusline.mjs apply` again when their settings change. If you selected another non-slot folder with `CLAUDE_CONFIG_DIR` or `--claude-dir DIR`, pass `--claude-dir DIR` for that folder.

After an update that adds a slot, run `node packages/tenantext/claude-code/install-launcher.mjs --slots` again. Use the checkout that the `claude1` link points into.

With [account slots](packages/tenantext/docs/claude-accounts.md#claude1-claude2-and-claude3), run `claude-account status` to find entries that the slots do not share. Check `plugins` in each `${XDG_STATE_HOME:-$HOME/.local/state}/claude-accounts/<slot>/` folder. The active launcher uses `~/.claude` directly. Other launchers normally link `plugins` to `~/.claude/plugins` at startup. Those slots need no separate update.

The installer skips a slot's own `plugins` folder. For each such folder, repeat the marketplace check and the manual updates for the plugins installed there. Prefix each command with `CLAUDE_CONFIG_DIR` for that slot. For example, after the check, update `tenantext` in slot 2:

```sh
slot="${XDG_STATE_HOME:-$HOME/.local/state}/claude-accounts/2"
CLAUDE_CONFIG_DIR="$slot" claude plugin marketplace update tenantext
CLAUDE_CONFIG_DIR="$slot" claude plugin update tenantext@tenantext --scope user
```

From the root of the clone you pulled, check `claude plugin list` in each configuration. Use the same `CLAUDE_CONFIG_DIR` prefix as for the update. For `tenantext` and `agent-mail`, each installed version must match `packages/<plugin>/claude-code/.claude-plugin/plugin.json`. Start new Claude Code sessions to load the changes.
<!-- /edition:full -->

## Commandr

1. Run `./install.sh --upgrade <name>` on each machine where you want the dry-run command.
2. Select `commandr` with your other modules. The option `--with all` leaves it out.
3. Run `~/.local/bin/commandr doctor`. A missing question folder is normal before the first Herdr app request.

The link uses the files of the clone, so later pulls update the command. No service or mode starts. See [Commandr](docs/guides/modules.md#commandr).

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

Full edition only. `packages/agy-codemode` moves `@earendil-works/pi-codemode` and `@earendil-works/pi-mcp` to 1.8.0. `install.sh` keeps installed 1.7.0 packages, so after this update run `npm ci --ignore-scripts --omit=dev` in `packages/agy-codemode` on a host that uses `agy` with `mcp-codemode`. <!-- edition:full-line -->

Pi 1.9.1 has no breaking change. It adds radius memberships and a `model` section in the system prompt, fixes the usage in the export header, and stops waiting for the close of an MCP stdio server after about 2.5 s. No kit installer, settings, extension or skill migration is identified. The `wiki` module moves to 0.13.1 in the same update; see [the wiki facts](docs/memory-modules.md#wiki-what-the-pinned-source-does). Not verified: an interactive session and live MCP servers.

Pi 1.10.0 has one breaking change: the `reachesTools` of the `codemode` tool returns no tools. Codemode scripts now wait for the tools of a pending namespace, and an extension declares such a namespace with `pi.registerPendingNamespace()`. No kit extension reads `reachesTools` or registers a tool from a `tool_call` handler. The four `herdr-watch` tools are registered when the extension loads. `openviking-pi` registers its `openviking_*` tools after the handshake, and `before_agent_start` waits for the handshake, so the tools are there before the first turn. Pi now shows a connecting MCP server as a pending namespace. Pi 1.10.0 adds GPT-6.3 Astra. The kit moves `codex/astra` of `role_set.py` and the alias `astra` of the `codex-auto/astra` gateway route to `gpt-6.3-astra`. The catalog entry has no `off` level and maps `minimal` to `low`, because the model refuses the efforts `none` and `minimal`, so `codex/astra` offers `low` to `max`. Its prices equal those of GPT-6.2 Astra. The kit removes the older Astra versions: the `codex-accounts` extension replaces the built-in `openai-codex` provider with the same provider without `gpt-6-astra` and `gpt-6.2-astra`, the account providers leave them out, and `herdr-role-set --models` leaves them out of the Copilot list. The `model` section of the system prompt now follows a model switch in `before_agent_start`. The `before_agent_start` handlers of `command-rules` and `agent-mail` do not read the model and had no workaround. AGENTS.md through a symlink or Windows path casing is no longer added twice, a symlinked extension file loads once, and Windows file edits in different casing share one queue: no kit change, because no kit file has a workaround and the kit targets Linux and macOS. The new thinking levels from the llama.cpp chat template apply only to the `llama.cpp` provider of Pi. The kit profiles reach llama-swap models through LiteLLM with `openai-completions`, so they are not affected unless a profile uses the `llama.cpp` provider. The removed Radius startup intro, faster long-transcript rendering, faster non-ASCII text layout and fixed cache-miss notices after cache warming need no kit change, because no kit file configures or works around those internal Pi behaviors. The Qwen Token Plan thinking fixes need no kit change, because no kit profile or extension configures that provider. Not verified: an interactive session, live MCP servers, and a live request to `gpt-6.3-astra` or to the gateway route.
In the full edition, `packages/agy-codemode` stays at `@earendil-works/pi-codemode` and `@earendil-works/pi-mcp` 1.8.0; 1.10.0 of both exists, and its pending namespaces are an optional addition. <!-- edition:full-line -->

Pi 1.11.0 has no breaking change section, but some defaults and tool texts change. It adds Claude Opus 5.6 and Claude Sonnet 5.6 to the provider `anthropic`, with the efforts `low` to `max`; their prices and limits equal those of 5.5. The Copilot catalog has no 5.6 model. It adds `gpt-6.3-astra`, so the role set can offer `copilot/gpt-6.3-astra`. `gemini-helium` is new in the provider `google-ai-ultra` and is its default. The key `google/helium` of the role set needs this model; the catalog of Pi 1.10.0 did not have it. No kit settings template names a default model.

A provider now lists the APIs that it implements in `chatApis`. The `codex-accounts` extension copies each member of the built-in `openai-codex` provider, so the list stays. Its account providers and its gateway provider name their `api`, and `hide-huggingface` has no models. `ModelRuntime.dispose()` stops the old runtime after `/new`, `/resume` or `/fork`. `google-ultra-usage` and `ops-footer` take the model registry from the context of the current session, and `tenant-pi account` makes its own runtime, so no kit code uses a retired one.

The file tools keep a leading `@` and Unicode spaces in a path, and the `@` completion inserts plain paths. No kit extension wraps the completion or removes an `@`. The wiki reader of `memory-chain` still leaves out a page whose name holds a Unicode space other than U+0020, because an older Pi opens another file for it. No kit code reads the new `read` text of an image or the text "Tool X is not available as a direct tool call". No kit template uses `type`, `imageModelOverrides` or `classifierModelOverrides` in `models.json`; an older Pi reads an entry with `type` as a chat model, so remove such entries before a rollback.

The Radius default model and its billing label need no kit change, because no kit profile configures Radius. The footer of the kit does not show that label. The setting `markdown.showLinkUrls`, the box after a compaction, faster rendering, theme colors, the Windows shell lookup, the llama.cpp routing, the Gemini fixes of the providers `google` and `google-vertex`, and the retry of a Claude 5.6 request without strict tool schemas also need none, because no kit file configures or works around them. No kit installer, settings, extension or skill migration is identified. Not verified: an interactive session, live MCP servers, and a live request to a 5.6 model or to `gemini-helium`.
In the full edition, `packages/agy-codemode` stays at 1.8.0 of both packages, and the `agy/opus` and `agy/sonnet` keys stay at Claude 5.5, because `agy` lists no 5.6 model. <!-- edition:full-line -->

## The module versions

Each npm module of the kit has an exact version in `source.spec` of `config/manifest.json`: `hermes`, `wiki`, `questions`, `computer-use` and `computer-use-macos`. `pi update --extensions` does not move an exact `npm:` spec. When a kit update moves a version, [refresh installed copies](#refresh-installed-copies). The installer uses the manifest versions for the selected npm modules and `questions`. The npm install replaces an older range in the profile, even one major version behind. To move a module, the maintainer reviews the new version, edits its `source.spec` in `config/manifest.json` and changes each doc line that names the old version.
In the full edition, the steps below for `computer-use` add the Claude Code plugin. <!-- edition:full-line -->

The AWS rows (`aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor`, `aws-emulator`) have a `git` source. It is one URL and one full commit in `source.commit`, the same for the six rows. To move them, the maintainer does these steps:

1. Read the upstream diff from the old commit: the skill lists, the hooks, the MCP entries and the proxy version.
2. Set the new commit in the six rows.
3. Change each gap fact and doc line that names the old commit or the old proxy version.

Then `install.sh --upgrade <name> --with <the AWS rows>` checks out the new commit in the clone. See [Agent Toolkit for AWS](docs/guides/aws-agent-toolkit.md#turn-a-row-off-or-move-the-pin).
In the full edition, with `--claude-aws`, it also updates the Claude Code plugins that the kit installed. The run fails when a kit plugin is not at the new commit after the update. <!-- edition:full-line -->

## The computer-use version

A new version of `computer-use` needs these moves (`pi update --extensions` skips a pinned npm version, from a source reading of the Pi package manager).

1. The kit: change `source.spec` of `computer-use` in `config/manifest.json` to the new exact version. Change each gap fact and each doc line that names the old version. Then run the qualification of the kit pin, as in step 2 of [the Pi version](#the-pi-version). The `profile-load` step installs the new spec and loads its extension and skill.
2. Each Pi profile: run the `computer-use` line of [the optional modules](INSTALL.md#optional-modules) with the new version, then type `/reload`. Pi replaces the old line of the profile settings, because the package name is the same. The postinstall script downloads the binary of the new version. `install.sh --upgrade <name> --with computer-use` does the same with the spec of the manifest.
3. Claude Code: run `claude plugin marketplace update computer-use-linux`, then `claude plugin update computer-use-linux@computer-use-linux`, and start a new session. The marketplace gives its newest release, which can differ from the kit pin; see [the Claude Code plugin](docs/guides/modules.md#claude-code-plugin). <!-- edition:full-line -->

### Replace the macOS desktop package

The module `computer-use-macos` now uses `@injaneity/pi-computer-use@0.5.1` on macOS 14 or later. A direct `pi install` of the new name does not remove the old package.
It has no Claude Code plugin. <!-- edition:full-line -->

Warning: The new tools do not ask before each action. Screenshots, interface text and typed text can reach the model provider.

Warning: Setup can replace the helper app. In terminal UI and RPC modes, Pi can request new grants before any tool call.

1. Read [computer use on macOS](docs/guides/modules.md#computer-use-on-macos). Check the helper path and project settings before upgrading.
2. Close the Pi sessions of that profile.
3. Run `./install.sh --upgrade <name> --with computer-use-macos` in zsh. Include any installed AWS rows you want to keep in `--with`.
4. Check the profile's package list before restarting Pi. It should contain only the new desktop package. If removal failed, correct the error and repeat the upgrade.
5. Revoke unused grants for `CuaDriver.app` in System Settings after checking other profiles. The installer does not stop a running driver or remove a separate app.
6. Start Pi when you are ready to review the grants for `pi-computer-use.app`. Check the new settings with `/computer-use`.

The installer backs up `settings.json`. After installing the new package it runs `pi remove npm:@amaster.ai/pi-computer-use` in that profile. npm normally removes the old bundled driver with the unused runtime dependency. It can keep dependencies that another package uses.

The old `pi-computer-use` block in `settings.json` stays untouched. The new extension ignores it. The installer backs up an existing `extensions/pi-computer-use.json` before setting missing or invalid `browser_use` and `headless` values.

The installer stops before writing if it cannot identify a desktop package safely. Check the indicated `packages` entry in `settings.json`. Pi needs `npm:` at the start of the source, without a leading space. Neither desktop name can be an npm alias for a different package.

The installer checks the package and its extension file under the profile's `npm/node_modules`. It refuses links, unreadable manifests, and a `package.json` larger than 1 MiB. It needs a real package directory, because a package manager such as pnpm can create a link again on each install. For an unexpected layout, restore the original files of the pinned package without changing the filter in `settings.json`. Then retry the upgrade.

Without a profile copy, Pi can use a global installation. An exclusion for its absolute path can miss the profile copy after the upgrade. In this case, the installer requires the old pin (`0.1.46`) or the new kit pin. It refuses a filter that might enable the extension after the upgrade.

To keep the extension off, set `"extensions": []` on the package entry before retrying. This empty list also works with other versions and layouts. It does not bypass the checks for links, unreadable manifests or aliases.

If the profile already lists the replacement, its own filter stays. The inventory reports an unknown state for an unclear filter on that entry.

Otherwise, the installer sets `"extensions": []` on the replacement if a package filter disables the old extension. The installer also treats unclear legacy filters as disabled. The inventory reports an unknown state when it cannot verify the package or extension path. The installer and inventory recognize simple file names and patterns with `*` or `?` up to one directory deep. They do not interpret extended patterns such as `!dist/*.@(js|ts)`. Review the replacement entry before enabling it.

For a later pin change, review the npm archive, including the helper, settings and tool names. Update the manifest, the Herdr read-role exclusions and the documentation together. The `profile-load` check loads this extension only on macOS, without a session.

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
2. Pull the changes. When you [refresh installed copies](#refresh-installed-copies), select `servr` in place of `artifacts` in `--with`. The run adds `<clone>/packages/servr` to the profile and links `servr`, `artifactr` and their two skills.
3. Run `servr migrate --dry-run`, then `servr migrate`. It copies the configuration files of the server and the store into the new folders, keeps their modes, and deletes nothing. A second run says `already migrated`.
4. Do what each `owner:` line of the migration says: rename the Bitwarden item, or move the Vault secret, to the new name. The key stays the same.
5. Remove the old entries that the `stale:` lines name, for example the entry `<clone>/packages/artifacts` in the `packages` list of the profile settings and `~/.local/bin/artifacts`. The installer leaves them.
   In the full edition, they can also be the links `~/.claude/skills/artifacts` and `~/.claude/skills/artifacts-server`, and the agy rule link `~/.gemini/config/rules/tenant-kit-artifacts.md`. <!-- edition:full-line -->
6. Start the server: `servr start`. Log in again in the browser with the same key: the session cookie has a new name.
7. In each `ops-footer/settings.json` with the key `showArtifactServer`, rename the key to `showServr`.

When the old folders hold nothing that you need any more, you can remove them by hand. `servr migrate` never removes them.
