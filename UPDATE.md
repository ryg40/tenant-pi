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

## The Pi version

The tested Pi version has one home: `runtime.piVersion` in `config/manifest.json`. `runtime.piAcceptedRange` beside it is the range of an installed Pi that the checks accept.

To move to a new Pi version, for example `1.4.0`:

1. Move the pin from the repository root. The command changes only `config/manifest.json`. A pin that no Pi-Bolt release carries keeps [`--range`](#with-pi-bolt-as-the-runtime): without it, `pin` resets the range and the tested Pi-Bolt release becomes a `mismatch`.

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

### With Pi-Bolt as the runtime

One Pi-Bolt release carries one Pi version. `pi_update.py pin` does not change `runtime.piBoltVersion`. The Pi-Bolt pin can lag behind the Pi pin: a new Pi version can have no Pi-Bolt release yet.

When plain Pi moves ahead of Pi-Bolt's embedded Pi, supply `pin --range` with a reviewed range that includes both Pi versions.

The current pins are Pi 1.8.0 and Pi-Bolt 1.4.0, which carries Pi 1.7.0. The reviewed range is `>=1.7.0 <1.9`. The embedded Pi 1.7.0 is below the tested pin and inside the range, so `check_runtime.py` reports Pi-Bolt 1.4.0 as `untested_in_range`. Older 1.6.x runtimes are outside the range. When only Pi-Bolt changes, edit `runtime.piBoltVersion` directly and qualify the unchanged Pi pin. Review Pi-Bolt separately: plain Pi qualification does not execute the compiled runtime. When a Pi-Bolt release carries a new Pi pin:

1. Find the Pi-Bolt release that carries the new pin. Its `--version` line starts with the pin. The Pi-Bolt releases on GitHub and the npm package `pi-bolt` list the releases.
2. Install that release. The Pi-Bolt installer reads a release tag from `PIBOLT_VERSION`, for example `bolt-v1.4.0`. After an update, run `pi-bolt compile` again if the host uses compiled-in extensions. `pi-bolt update` installs the latest release, which can carry another Pi version.
3. Set `runtime.piBoltVersion` in `config/manifest.json` to that release, in the same commit as the pin.
4. Check the runtime of the profile. The report shows the Pi version and the Pi-Bolt release.

   ```sh
   python3 scripts/check_runtime.py --launcher "$HOME/.local/bin/<name>"
   ```

The qualification of step 2 above runs plain Pi, not Pi-Bolt.

The [Pi-Bolt 1.2.0 release notes](https://github.com/opensec-git/Pi-Bolt/releases/tag/bolt-v1.2.0) name these update effects:

- Remote control defaults to off. A paired phone stays paired, but needs `pi-bolt remote-control enable` after the update. This sets `remoteControl.enabled` in global settings; project settings cannot enable it. The kit does not enable it.
- The upstream installer and `pi-bolt update` restart an existing background service, but do not start an absent service. Other update paths can leave the old service running; follow the upstream restart and enable steps before using remote control again.
- The `pibolt-mobile-ui` skill no longer ships in Pi-Bolt. It is available separately in the upstream repository. The kit neither installs nor depends on it.
- Startup, streaming, session resume and Codex request processing change internally. No kit API or settings migration is identified from the release notes. Compiled Pi-Bolt execution, remote control and its service update are not verified by plain Pi qualification.

The [Pi-Bolt 1.2.1 release notes](https://github.com/opensec-git/Pi-Bolt/releases/tag/bolt-v1.2.1) add these effects:

- The embedded Pi moves from 1.5.0 to 1.5.2. Pi-Bolt keeps `cacheWarming: "streaming"`, unlike plain Pi's new `"idle"` default. Idle warming can make billed requests between turns; the kit sets neither value.
- Updates install the release build without recompiling extensions. Previously compiled extensions load from files until you run `pi-bolt compile` again.
- An npm installation checks npm for updates before GitHub. Release downloads retry interrupted transfers; Windows updates tolerate locked leftover files.
- Built-in grep fixes path-relative globs and overlapping context. Markdown links show their destination and support local-file clicks.

The verified npm wrapper tarballs add only the version and a more accurate compiled-extension notice. Their dependencies, signature checks and service-restart behavior are unchanged. No kit settings migration is identified. Remote control, service updates, recompilation and desktop interaction still need separate checks.

Pi 1.5.2 adds a fork choice when a session's folder no longer exists, including extension-driven session switches. It also fixes failed imports leaving copies and updates the Anthropic OAuth client version. No kit installer, settings, extension or skill migration is identified from these changes. Interactive session recovery and native-provider authentication remain outside the offline qualification.

Pi 1.6.0 has one breaking change: `render()` of an extension component returns `readonly string[]`, and `Container` returns a cached array. No kit extension changes render output in place; the Tenantext typecheck passes. Pi 1.6.0 adds GPT-6.2 Sol (500K context on Codex) and GPT-6.2 Astra (272K) to the Pi catalog. The Codex gateway routes now take the exact catalog prices and limits and still cap each route at 272,000 tokens. RPC session replacement runs `session_start` handlers once, and `--mode json` keeps the events of `session_start` handlers. `pi.exec` reports 128 plus the signal number for a command that a signal ends. The `find` tool takes path patterns relative to the search directory. No kit installer, settings, extension or skill migration is identified from these changes. Interactive TUI behavior and live provider requests remain outside the offline qualification.

Pi 1.6.1 has one breaking change: the setting `showCacheMissNotices` becomes four settings under `notices` (`cacheMisses`, `cacheWarming`, `compactionCosts` and `reasoningDrops`), and `SettingsManager.getShowCacheMissNotices()` and `setShowCacheMissNotices()` are removed. No kit settings template, installer, extension or test names the old setting or the removed methods. `after_provider_response` now also fires for HTTP error responses and for each retried attempt of the OpenAI, Azure OpenAI, Anthropic and Google APIs. The gateway provider `litellm-codex` of the Tenantext `codex-accounts` extension uses the OpenAI completions API and needed a fix: its substitute response for a gateway HTTP error had no account header, so the second event of an error cleared the selected account. The substitute response now carries each valid account header of the real response. The fix also works with Pi 1.6.0, the Pi of Pi-Bolt 1.3.1, which fires the event only from the wrapper of the extension. The handler ignores each other provider. First-time setup now asks only about analytics, and it reports the blocked program status `kind=permission`. The settings template sets `enableAnalytics` and `theme`, and no kit file depends on the setup screen or on a program status kind. No kit file uses the new `blockedKind` option or the `fullOutputError` and `full_output_error` fields. Pi 1.6.1 fixes `setEditorText()` and `pasteToEditor()`, which did not repaint the editor when a command handler called them after an `await`; the `/recall` command of the Tenantext `cross-session-recall` extension calls `setEditorText()` after it awaits `select()`, so it gets the fix and needs no change. Interactive first-time setup, the Herdr display of the blocked kind, the editor repaint of `/recall` and live gateway requests with errors and retries remain outside the offline qualification.

The [Pi-Bolt 1.3.0 release notes](https://github.com/opensec-git/Pi-Bolt/releases/tag/bolt-v1.3.0) add these effects:

- The embedded Pi moves from 1.5.2 to 1.6.0, and the engine is new. Pi-Bolt keeps two defaults from before Pi 1.6.0: GPT-6.1 Sol stays the default model of the `openai`, `azure` and `openai-codex` providers, and Anthropic message threads stay on for the `anthropic` provider only. `cacheWarming` stays `"streaming"`, and remote control stays off. The kit sets none of these values.
- For the default Linux x86-64 build, the installer writes the start script `<install>/pi-bolt-linux-x64.start` and links `pi-bolt` to it. The other builds, for example the baseline and JIT builds, keep their link to the release file. The script starts the read-ahead helper `pi-start`, and the helper replaces itself with the release file `pi`, so the process name stays `pi`. The kit launcher records the link, because the resolved name is not `pi`. `pi-bolt doctor` reports that link as another Pi-Bolt.
- Automatic updates are new and off by default. When you turn them on in `/settings`, Pi-Bolt installs a new release in the background at most once a day, and the runtime can then move away from the kit pin. The kit does not turn them on.
- `pi-bolt --herdr-pi` is new: in a Herdr pane, Pi-Bolt reports as the Pi integration of Herdr. The kit does not use the option.

Observed on Linux x86-64 with a kit profile: Pi-Bolt 1.3.0 starts in RPC mode, lists the kit commands and keeps the default model and thinking level of the profile. No kit installer, settings, extension or skill migration is identified. Not verified: the interactive screen, a live model reply, remote control, `pi-bolt compile`, macOS and Windows.

The [Pi-Bolt 1.3.1 release notes](https://github.com/opensec-git/Pi-Bolt/releases/tag/bolt-v1.3.1) add these effects. The embedded Pi stays 1.6.0, and the engine is that of 1.3.0.

- Two defaults now follow Pi 1.6.0: GPT-6.2 Sol is the default model of the `openai`, `azure` and `openai-codex` providers, and Anthropic message threads are on for each provider whose `baseUrl` is on `api.anthropic.com`. A profile that sets its own default model keeps it. `cacheWarming` stays `"streaming"`, and remote control stays off.
- The fixes: a `grep` pattern that can backtrack for a long time goes to ripgrep; a session file with a damaged line keeps its history; extensions that draw tool rows get the members of Pi 1.6.0 again; each module of an extension gets the packages of Pi-Bolt; the Herdr reporter asks again after 10 minutes when Herdr refuses its session.
- The installer can add Pi-Bolt as a Paseo provider. `PIBOLT_PASEO=no` skips the step. The installer still links `pi-bolt` to the start script on the default Linux x86-64 build.

Observed on Linux x86-64 with a kit profile: Pi-Bolt 1.3.1 starts in RPC mode, lists the kit commands and keeps the default model and thinking level of the profile. No kit installer, settings, extension or skill migration is identified. Not verified: the interactive screen, a live model reply, remote control, `pi-bolt compile`, macOS and Windows.

Pi 1.7.0 removes install reports, `enableInstallTelemetry`, its settings methods and `PI_TELEMETRY`. The kit drops the obsolete setting from new profiles and keeps `enableAnalytics: false`. An upgrade need not delete the old key from an existing profile. The qualification tool keeps the environment override for candidates older than 1.7.0. Terminal resume can now preserve the kit profile through `--agent-dir` and repeat tool restrictions. No launcher change is needed. The new codemode image options, provider defaults, cache changes and TUI fixes need no kit migration.

The [Pi-Bolt 1.3.2 release notes](https://github.com/opensec-git/Pi-Bolt/releases/tag/bolt-v1.3.2) describe a new engine for Pi 1.7.0. It fixes crashes with many workers. Cache warming stays `"streaming"`, and remote control stays off by default. The tagged installer scripts are unchanged from 1.3.1. Plain Pi qualification does not test the compiled engine, installer or service.

The [Pi-Bolt 1.4.0 release notes](https://github.com/opensec-git/Pi-Bolt/releases/tag/bolt-v1.4.0) keep Pi 1.7.0 and bring a new engine again, so the runtimes are new. Three changes matter for a kit profile. `pi -p "prompt"` with a pipe on standard input reads the pipe only when data arrives within `PI_STDIN_TIMEOUT_MS` (2 seconds by default; `0` waits for the end of the input), so a script that sends its input late sets that variable. The tools bash, write and edit of one message run in order. grep and find give the results of ripgrep and fd. No kit installer, settings, extension or skill migration is identified. Not verified: the interactive screen, remote control, `pi-bolt compile`, macOS and Windows.

Pi 1.8.0 has three breaking changes. On Windows, `getShellConfig()` gives `commandTransport: "env"` for `bash.exe`, and the command goes in the variable that `SHELL_COMMAND_ENV_VAR` names. `SessionManager.open(path)` without `sessionDir` creates the sessions of `/new`, `/fork` and `/clone` in the default folder of the cwd, not in the folder of the opened file. The OpenRouter image API of chat completions is now `openrouter-chat-images`, and `openrouter-images` is the `POST /images` endpoint. No kit file calls `getShellConfig()` or `SessionManager.open()`, and no kit template sets an OpenRouter API. The Tenantext extensions start each program with `execFile` or `spawn` and a fixed program name. The Herdr scripts read Pi sessions in `<agent dir>/sessions/<folder of the cwd>`, the default folder, and no kit launcher opens a session with `--session <path>`. Pi now creates a session folder only at the first write of a session file; the Herdr search of a missing folder finds no file. No kit installer, settings, extension or skill migration is identified. Not verified: Windows, an interactive session and live MCP servers with the new MCP revision 2026-07-28.

Full edition only. `packages/agy-codemode` moves `@earendil-works/pi-codemode` and `@earendil-works/pi-mcp` to 1.8.0. `install.sh` keeps installed 1.7.0 packages, so after this update run `npm ci --ignore-scripts --omit=dev` in `packages/agy-codemode` on a host that uses `agy` with `mcp-codemode`.

## The module versions

Each npm module of the kit has an exact version in `source.spec` of `config/manifest.json`: `mcp`, `hermes`, `wiki`, `questions`, `computer-use` and `computer-use-macos`. `pi update --extensions` does not move an exact `npm:` spec. After a kit update that moves a version, run `install.sh --upgrade <name> --with <modules>`. It installs each spec of the manifest, and npm replaces an older range of the profile, also one major behind. To move a module, the maintainer reviews the new version, edits its `source.spec` in `config/manifest.json` and changes each doc line that names the old version. The steps below for `computer-use` add the Claude Code plugin.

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
