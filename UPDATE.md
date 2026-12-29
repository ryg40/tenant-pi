# Update

This page moves an installed kit to a new version. The usual update is one procedure, [Get the changes](#get-the-changes). It pulls, sends you to [Refresh installed copies](#refresh-installed-copies) for the files in your home folder, and ends when each open Pi session has loaded the update.

Read each of these sections first when it applies to you. The update itself runs only once, also when a section names it:

| Your case | Section |
| --- | --- |
| You use the core edition now, and this computer had the full edition or a core of 2026-12-20 or earlier. Read it **before the pull**. | [From an older core or the full edition](#from-an-older-core-or-the-full-edition) |
| The profile still has the module `artifacts`. Read it **before the pull**. | [The servr rename](#the-servr-rename) |
| The profile still uses an MCP adapter package (`mcp-adapter.json`). Read it **after the pull and before the upgrade**. | [Native MCP in both editions](#native-mcp-in-both-editions) |
| The profile uses the old macOS desktop package. | [Replace the macOS desktop package](#replace-the-macos-desktop-package) |

The rest of the page is reference: the checks, and for a maintainer how to move [the Pi version](#the-pi-version), [the module versions](#the-module-versions) and [the computer-use version](#the-computer-use-version).

## Get the changes

Before the pull, check [the cases at the top of this page](#update). For two of them, the pull removes files that you need first. Start here with a clone that you did not pull yet: a second `git pull` hides what the first one brought.

1. Pull the changes in the clone. Git merges them with your own commits and stops at a conflict.

   ```sh
   git pull
   ```

2. Read the update block of each snapshot that the pull brought. The command prints the message of each new commit, the newest first.

   ```sh
   git log ORIG_HEAD..HEAD
   ```

   Each snapshot commit and its tag carry one update block. The block names the Pi pin, the package folders that need `npm ci --ignore-scripts`, and the install templates that changed. A pull over more than one snapshot brings more than one block, and `git log -1` shows only the last one. When the tag of a snapshot has a release entry on the release page of the repository, that entry holds the full release notes.

3. Look at the line `Pi pin:` of each update block. When the Pi version changed, install the new version before step 4:
   1. Finish the work in your open Pi sessions and quit them. A session of the old version can fail after the installation.
   2. Run only the install command of [Install Pi](INSTALL.md#install-pi), not the check below it. Update each Pi that your profiles use: with the same `--prefix` as at its install, or without one when you used none. Do not change `PATH`.
   3. Check the Pi of each kit profile, also when you have only one: `python3 scripts/check_runtime.py --launcher ~/.local/bin/<name>`. For a profile without a kit launcher, use `--pi <full path of pi>` in place of `--launcher`. Give such a profile also `--runtime <full path of pi>` on each upgrade in step 4 ([The Pi executable](INSTALL.md#the-pi-executable)).
4. Do [Refresh installed copies](#refresh-installed-copies), then come back for step 5. A pull changes files in the clone, not the copies in your home folder.
5. Load the update in each open Pi session.
   - When no block shows a new Pi version, type `/reload`. Pi loads the changed extensions, skills and prompts again.
   - When a block shows a new Pi version, start Pi again. Quit each session that is still open first: `/reload` keeps the old Pi version.

   On herdr-core, `python3 packages/tenantext/skills/herdr/scripts/open_sessions.py` lists the open sessions that loaded the kit before the last change, with the command for each. It changes nothing.

### The way back

After an update with a new Pi version, go back with both parts: the old tag of the kit and the old Pi. Step 3 replaces this page with its old version, so keep a copy open. These steps are not tested.

1. While the new Pi still runs, choose a default model that the old Pi lists too. Before you go back to a Pi older than 1.11.0, also remove the entries with `type` from `models.json`: an older Pi reads such an entry as a chat model. No kit template uses `type` or `classifierModelOverrides`.
2. Quit all Pi sessions.
3. In the clone, run `git switch --detach <old tag>`. `git tag --sort=-creatordate` lists the tags, the newest first. Your own commits stay on your branch. Switch back to that branch before the next update.
4. Run only the install command of [Install Pi](INSTALL.md#install-pi), with the same `--prefix` as before. It reads the old version from the old tag. Then check the Pi of each kit profile as in step 3 of the update.
5. Run `npm ci --ignore-scripts` again in each package folder where the update needed it. See what changed with `git diff --name-only <new tag> HEAD`. `ORIG_HEAD` does not show the changes of this way back, because `git switch` leaves it as it was. Then do [Refresh installed copies](#refresh-installed-copies) from step 4 on, with `--runtime` for each profile without a kit launcher, and start Pi again.

## Refresh installed copies

Refresh only the parts that changed and that you use. Links into the clone need no copy step.

1. See what changed in the pull:

   ```sh
   git diff --name-only ORIG_HEAD HEAD
   ```

2. When an update block names a package folder on the line `npm ci --ignore-scripts needed in:`, run `npm ci --ignore-scripts` in that folder. Return to the kit root after each run.
3. Read the [one-time steps](#one-time-steps) that are newer than your last update. Do each one at the time that it names.
4. Choose the modules of the upgrade: **all** the modules you use, in one run. [The table](#what-the-upgrade-refreshes) says what to select for each change.

   Warning: An upgrade turns off omitted kit AWS rows in this Pi profile. `--with all` omits AWS, `computer-use-macos`, `agent-mail`, `commandr`, `confluence` and `memory-search`.
   In the full edition, an upgrade removes omitted kit AWS plugins from Claude Code only with `--claude-aws` or your approval at the prompt, and `--with all` also omits `agy`. <!-- edition:full-line -->
   With Claude Code, first follow [the steps before the update](#before-the-update). <!-- edition:full-line -->

5. For each affected profile that still has the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first). Then, from the kit root, run the upgrade for each affected profile, with your shell and these modules. With Bash or Zsh, each run makes its profile the default for `pi`, so upgrade your default profile last. For example, for `main` with only Walkr and agent mail:

   ```sh
   ./install.sh --upgrade main --with walkr,agent-mail
   ```

   Give a profile without a kit launcher also `--runtime <full path of pi>` on this upgrade ([The Pi executable](INSTALL.md#the-pi-executable)). Without it, the upgrade can use another Pi, or stop when no Pi is on your `PATH`.

   With Claude Code, then do [Update the plugins](#update-the-plugins) and come back for step 6. <!-- edition:full-line -->

6. If you installed Walkr in a project, run `walkr setup` again from that project's root. This updates the project skills, `.pi/prompts` and the standard Walkr block in `AGENTS.md`. Then return to the kit root.

### What the upgrade refreshes

| What changed | What to select, and what the upgrade refreshes |
| --- | --- |
| Launcher or shell setup | Select `bash` or `zsh` for the named launcher, `pi-core` and the aliases. This adds [`account`](packages/tenantext/docs/accounts.md) to older launchers. Open a new shell in the kit root. The last profile you set up becomes the default. |
| Profile templates | The installer adds missing files and updates individual settings. Compare existing `settings.json` and `models.json` with [the templates](POST_INSTALL.md#a-template-of-the-kit-changed) by hand. |
| Module versions or server entries | Select the [npm and AWS modules](#the-module-versions), `mcp-codemode` and `okknow` that you use. The installer keeps your saved `okknow` origin. After npm changes, apply the peer overrides again: run only the second command of [the npm modules](POST_INSTALL.md#update-the-npm-modules), once for each upgraded profile, with the folder of that profile. |
| Walkr skills or prompts | Select `walkr` for the copies of the Walkr setup: the skills in your home folders and the prompts in `<profile>/prompts`. For the home folders alone, run `walkr setup --global` instead. It does not update Pi prompts. |
| App pages | Select `servr` or `walkr` for the corresponding build. For the pages alone, run `servr build --if-needed` or `walkr build --if-needed` with Node 24 and npm. Both commands reuse a current build. |
| Agent mail or the kit `.gitleaks.toml` | Select `agent-mail` for `agent_mail.py` and `.gitleaks.toml` in `~/.local/share/tenant-pi/agent-mail/`. |
| DUMMIES autostart text | Add `--dummies` to turn on the switch and refresh the block in the profile instruction file. All Pi profiles share the switch. Reports start automatically only in profiles with the block. |
| Herdr integration | With `herdr` on `PATH`, the installer runs `herdr integration install pi` for the profile. Check for a `herdr:` warning. |
| `agy` (full edition only) | With `~/.gemini/config` in place, select `agy` for the hooks, allow rules and status line. Herdr integration needs `herdr` on `PATH`. Include `mcp-codemode` for its server entry. The [server list](docs/guides/agy.md#codemode-in-agy) stays yours. Start a new `agy` session. | <!-- edition:full-line -->

### One-time steps

**2026-12-28, Claude Code names its session to `hc`.** With the [plugin update](#claude-code-plugins), the chat page of Pi Roam can send to a Claude Code session in a terminal of herdr-core. A new session gets this. A session that already runs keeps its old hooks, also after `/clear`: type `/reload-plugins` and then `/clear` in it, or start a new one. `/clear` starts an empty conversation. A hook of the Herdr app for the same record can stay. See [the session record](packages/tenantext/docs/claude-code.md#session-record). <!-- edition:full-line -->

**2026-12-28, the command `herdr-place`.** It proposes a machine for a new Herdr space. An upgrade makes its link `~/.local/bin/herdr-place`. When you run no upgrade, make the link from the kit root:

```sh
mkdir -p ~/.local/bin
ln -s "$PWD/packages/tenantext/skills/herdr/scripts/place.py" ~/.local/bin/herdr-place
```

When `ln` says that the file exists, look at it with `ls -l ~/.local/bin/herdr-place`: the link is there already, or a file of yours has that name.

**2026-12-27, the DUMMIES log is a local file.** The log of a repository is now `.local/DUMMIES.md` of its main checkout, and Git ignores it in each branch. Outside a Git repository it stays in `dummies-skill/logs/<project>/` of `XDG_CONFIG_HOME`, or of `~/.config` when that variable is not set. Nothing moves the older entries: they stay on the OpenKnowledge page `projects/<project>/DUMMIES` or in the old local log. Each computer now has its own log.

**2026-12-24, plain language.** Plain language by ISO 24495-1:2023 replaces Simplified English in the rule block. Running sessions keep the old block until you load the update in Pi. After that, run `/tenantext-doctor`. The row `rules-pi` says whether the block is current and on.
The rows `rules-claude` and `rules-agy` say the same for Claude Code and `agy`. The new Claude Code sessions at the end of the [plugin update](#claude-code-plugins) load the new block. <!-- edition:full-line -->

<!-- edition:full -->
**2026-12-24, `/ste` is now `/plain`.** An upgrade with `--with agy` removes the old `agy` link. In Claude Code, the new command comes with the [plugin update](#claude-code-plugins). Your saved choice for the rules stays in Claude Code only. In `agy`, an old `/ste off` is lost at the upgrade: after it, type `/plain off` again and do its steps.

**2026-12-16, `side-browser` links.** After the pull and before the upgrade, run this command from the kit root. It removes only broken `side-browser` links to this clone. An upgrade with `--with agy` (full edition only) already removes the agy link.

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
<!-- /edition:full -->

<!-- edition:full -->
### Claude Code plugins

Claude Code keeps plugin copies by version, for example in `<config folder>/plugins/cache/tenantext/tenantext/<version>/`. A pull and `/reload` in Pi do not refresh them. A new version refreshes the versioned cache. Claude Code can also load plugins directly from the marketplace folder.

#### Before the update

1. If you use `CLAUDE_CONFIG_DIR`, note its value. Manual `claude plugin` and `claude mcp` commands use that variable to select the configuration. Run upgrades outside a Claude Code account slot, with `CLAUDE_CONFIG_DIR` unset.
2. For a non-slot folder other than `~/.claude`, prefix each manual `claude plugin` command below with `CLAUDE_CONFIG_DIR` set to that folder, also the check of step 3.
3. For an installed `tenantext` or `agent-mail` plugin, check the source with `claude plugin marketplace list`, in each configuration that you update. It must point to the package in the clone you pulled.
4. If you bundle [plugin skills](packages/tenantext/README.md#claude-code-plugin), do this before any installer or plugin update:
   1. Delete `packages/tenantext/claude-code/skills/side-browser` if it exists. The old build created this folder, and Git ignores it.
   2. Run `python3 packages/tenantext/claude-code/build-skills.py`.

#### Update the plugins

The upgrade of [Refresh installed copies](#refresh-installed-copies) covers `~/.claude`; do not run it again here. When `~/.claude` already exists and `claude` is on `PATH`, it installs or updates `tenantext` there. It adds missing telemetry defaults. If you select `agent-mail`, it also installs or updates that plugin. For the plugin of `computer-use`, run only the two commands in step 3 of [its section](#the-computer-use-version). At the end, do [After the update](#after-the-update).

For another folder, or to update only an installed plugin, run the two commands of that plugin, with the prefix of [step 2 above](#before-the-update) for another folder:

```sh
claude plugin marketplace update tenantext
claude plugin update tenantext@tenantext --scope user
```

For `agent-mail`, run `claude plugin marketplace update agent-mail`, then `claude plugin update agent-mail@agent-mail --scope user`.

#### The status line and the panel keys

If you installed the standalone status line or panel keys, run `node packages/tenantext/claude-code/install-statusline.mjs apply` again when their settings change. If you selected another non-slot folder with `CLAUDE_CONFIG_DIR` or `--claude-dir DIR`, pass `--claude-dir DIR` for that folder.

#### Account slots

After an update that adds a slot, go to the checkout that the `claude1` link points into, and run `node packages/tenantext/claude-code/install-launcher.mjs --slots` again.

The active launcher uses `~/.claude` directly. Other launchers normally link `plugins` to `~/.claude/plugins` at startup, and those slots need no separate update. The installer skips a slot that has its own `plugins` folder, so update such a slot by hand:

1. With [account slots](packages/tenantext/docs/claude-accounts.md#claude1-claude2-and-claude3), run `claude-account status` to find entries that the slots do not share.
2. Check `plugins` in each `${XDG_STATE_HOME:-$HOME/.local/state}/claude-accounts/<slot>/` folder.
3. For each slot with its own `plugins` folder, repeat the marketplace check and the manual updates for the plugins installed there. Prefix each command with `CLAUDE_CONFIG_DIR` for that slot. For example, after the check, update `tenantext` in slot 2:

   ```sh
   slot="${XDG_STATE_HOME:-$HOME/.local/state}/claude-accounts/2"
   CLAUDE_CONFIG_DIR="$slot" claude plugin marketplace update tenantext
   CLAUDE_CONFIG_DIR="$slot" claude plugin update tenantext@tenantext --scope user
   ```

#### After the update

1. From the root of the clone you pulled, check `claude plugin list` in each configuration, with the same `CLAUDE_CONFIG_DIR` prefix as for the update. For `tenantext` and `agent-mail`, each installed version must match `packages/<plugin>/claude-code/.claude-plugin/plugin.json`.
2. Start new Claude Code sessions to load the changes.
<!-- /edition:full -->

## Checks

A clean clone of a release tag needs no test run. For a clone with your own changes, run the checks. Each command must exit with 0.

1. In `packages/tenantext`, run `npm ci`. It deletes the links of step 2, so run it first.
2. Link the Pi packages into `packages/tenantext/node_modules`: run only the `mkdir` and `ln` commands of [package tests](docs/packages.md#tests). The tests and the type check need these links.
3. In the same folder, run the tests and the type check:

   ```sh
   npm test && npm run typecheck
   ```

4. Return to the kit root and run:

   ```sh
   python3 scripts/check.py --tier fast
   ```

## Check all machines

`python3 scripts/installed_versions.py local <host>` prints the installed version of each part on this computer and on each SSH host. It only reads. A host with no answer is `not reachable`, and the exit code is then 1.
A machine with the core edition shows `not in its edition` for the parts of Claude Code and `agy`. <!-- edition:full-line -->

To leave out the names, write them to `~/.config/herdr-skill/machines.json`. `commandr order add --machine` reads the same names:

```json
{"machines": ["local", "<host>"]}
```

## From an older core or the full edition

Read this section before the pull when this computer had the full edition, or a core of 2026-12-20 or earlier. That kit set up parts for Claude Code and `agy`. This core does not call, change or remove them, and the update deletes nothing. You remove them by hand.
In the full edition, this section is only for a move to the core: the full edition keeps these parts. <!-- edition:full-line -->

### Before the pull

The old kit is still in the clone, with the scripts that remove its parts:

1. When Claude Code is still installed, list its plugins and marketplaces, and remove each one of the kit that the list shows. An older core and the full edition can both have installed them. Keep each plugin and marketplace of another source. The pull removes the plugin files from the clone.

   | List | Remove |
   | --- | --- |
   | `claude plugin list` | `claude plugin uninstall tenantext@tenantext --scope user` and `claude plugin uninstall agent-mail@agent-mail` |
   | `claude plugin marketplace list` | `claude plugin marketplace remove tenantext` and `claude plugin marketplace remove agent-mail` |

2. After the full edition with `agy`, run `python3 scripts/kit_agy.py remove`. The core does not have that script.
3. When you installed the Claude Code status line or its key bindings, run `node packages/tenantext/claude-code/install-statusline.mjs remove`. The pull removes that script and the status line itself.
4. When you installed the launchers of Claude Code, remove their links:
   - With account slots, first run `claude-account use <slot>` for the login that `claude` must keep.
   - Look at each link with `ls -l`. Remove only a link into this clone: `claude` can also be the program itself.
   - The links in `~/.local/bin` are `claude`, `tenant-claude`, `claude1`, `claude2`, `claude3`, `claude-account` and `codex-account`.

### After the pull

When [the update](#get-the-changes) is done, find the rest from the kit root and remove it by hand:

| What stays | How to find it | How to remove it |
| --- | --- | --- |
| The skill links of the kit in `~/.claude/skills`, also a link through another link (for example `~/.claude/skills/herdr` to `~/.agents/skills/herdr`) | `find ~/.claude/skills -maxdepth 1 -type l -exec sh -c 'case "$(readlink -f "$1")" in "$PWD"/*) echo "$1";; esac' sh {} \;` lists each link whose last target is in this clone. | Remove each listed link with `rm`. Keep `~/.agents/skills/herdr`: Pi uses it. |
| The Walkr skill copies in `~/.claude/skills` | `~/.claude/.walkr-setup.json` names each copy. | Remove each copy that you did not change, then the manifest. |
| The settings of the kit in `~/.claude/settings.json` | The `env` entries `DISABLE_TELEMETRY` and `DISABLE_ERROR_REPORTING`, the `deniedMcpServers` entries of `--claude-aws`, and the backups `settings.json.backup-*` | Edit the file. Remove the backups. |
| What the removal of the status line leaves in `~/.claude` | The backups `settings.json.bak-*` and `keybindings.json.bak-*`, and the records `tenant-kit-statusline.json` and `tenant-kit-keybindings.json` in the folder `tenantext` | Remove them when you do not need the backups. Without Claude Code, also remove an empty `skills` folder, a `settings.json` that holds only `{}` and a `keybindings.json` with no binding. |
| The status line and the launchers, when you pulled before you removed them | The `statusLine` entry of `~/.claude/settings.json` that names `statusline-pi-footer.mjs`, the bindings that `~/.claude/tenantext/tenant-kit-keybindings.json` names, and the links of step 4 above that point into this clone | Edit the two files. Remove the links. |
| The entries of Claude Code and `agy` for the herdr skill | Find them by harness, not by a word in the model ID: a Pi model ID can hold `claude`. In `~/.config/herdr-skill/models.json`, an entry under the key `claude` or `agy` of a role, and a reviewer slot with `"harness": "claude"` or `"harness": "agy"`. In `model-table.json`, a row with that `harness` value. | Remove the entry, the slot or the row. Keep each entry and row of the harness `pi`. |

When `~/.claude` is empty after these steps and you do not use Claude Code, remove the folder with `rmdir ~/.claude`.

### What the core refuses now

- `herdr-role-set` refuses a role set with a Claude Code or `agy` label: exit 2, no pane. The choice stays in the Herdr app. Choose a Pi label in its Role models window.
- The Models section of Configuratr does not show the entries of Claude Code and `agy`. It saves nothing in a reviewer slot that holds one of them: choose another slot.
- `servr travelr run` moves a queued Travelr job of Claude Code or `agy` to `~/.local/state/tenant-servr/travelr/jobs/bad/` and prints the reason. `servr travelr jobs` lists the file with the reason. A job of the outbox moves to `outbox/rejected/`, beside a file `<name>.reason.txt`. Remove these files when you do not need them.
- The Anthropic meter is off when its saved source list holds only `claude-code`. To read the Pi login, set `"sources": ["pi"]` in `<profile>/anthropic-usage/settings.json`.
- A Herdr pane that runs Claude Code or `agy` stays as it is. The core does not make it the coordinator and does not read its transcript.

## Native MCP in both editions

The kit uses the built-in Pi MCP client. `--with all` includes `mcp-codemode`. `okknow` and `aws-core` add their servers to `mcp.json` without a separate MCP module.
For one release, `--with mcp` selects `mcp-codemode` and prints a notice. Update saved commands now.

Before **every** upgrade of a profile with the old adapter, follow [Review the servers first](docs/guides/modules.md#review-the-servers-first).

Warning: without that review, Pi can start a server with your secrets in its environment, or run a header or variable value as a command.

The upgrade then does this:

- It backs up the settings and server files under `<profile>/backups/mcp-native-<UTC time>/`.
- It converts `mcp-adapter.json` to `mcp.json`, removes the adapter package from the settings and enables native MCP with codemode.
- It stops before any change when `mcp.json` is not recognized or a required kit server would be lost. Read [the conversion and restore instructions](docs/guides/modules.md#the-switch-of-an-adapter-profile) before you retry.

Warning: Without `mcp-adapter.json`, the upgrade removes the adapter but cannot convert servers from other files.

After the upgrade, check `/mcp` and sign in again where necessary. Pi disables servers with unsupported settings. Herdr now keeps native Pi MCP settings even with `--strict`.

## Commandr

1. Choose the modules: `commandr`, your other modules and the AWS rows that you want to keep. The option `--with all` leaves `commandr` out.
2. With the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first). Then run `./install.sh --upgrade <name>` with these modules on each machine where you want the command.
3. Run `~/.local/bin/commandr doctor`. A missing question folder is normal before the first Herdr app request.

The link uses the files of the clone, so later pulls update the command. No service or mode starts. See [Commandr](docs/guides/modules.md#commandr).

## The servr rename

Only for a computer that still has the optional module `artifacts`. The server is now servr, and the page and the store of the files are now artifactr. No command, route, setting or folder of the old names stays, and the code reads none of them.

Do these steps one time on each computer with the old module. With a remote store, do them on both computers.

1. Stop the old server before the pull: `artifacts off`. After the pull, the old CLI is gone; then `servr migrate --stop-old` stops it instead on Linux. On macOS it stops nothing and prints the steps to stop the old server by hand.
2. Do [the update](#get-the-changes) now, once, and then go on with step 3. In its upgrade, select `servr` in place of `artifacts` in `--with`. The run adds `<clone>/packages/servr` to the profile and links `servr`, `artifactr` and their two skills.
3. Run `servr migrate --dry-run`, then `servr migrate`. It copies the configuration files of the server and the store into the new folders, keeps their modes, and deletes nothing. A second run says `already migrated`.
4. Do what each `owner:` line of the migration says: rename the Bitwarden item, or move the Vault secret, to the new name. The key stays the same.
5. Remove the old entries that the `stale:` lines name, for example the entry `<clone>/packages/artifacts` in the `packages` list of the profile settings and `~/.local/bin/artifacts`. The installer leaves them.
   In the full edition, they can also be the links `~/.claude/skills/artifacts` and `~/.claude/skills/artifacts-server`, and the agy rule link `~/.gemini/config/rules/tenant-kit-artifacts.md`. <!-- edition:full-line -->
6. Start the server: `servr start`. Log in again in the browser with the same key: the session cookie has a new name.
7. In each `ops-footer/settings.json` with the key `showArtifactServer`, rename the key to `showServr`.

When the old folders hold nothing that you need any more, you can remove them by hand. `servr migrate` never removes them.

The old and the new names:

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

## The module versions

Each npm module of the kit has an exact version in `source.spec` of `config/manifest.json`: `hermes`, `wiki`, `questions`, `computer-use` and `computer-use-macos`. `pi update --extensions` does not move an exact `npm:` spec.

**When a kit update moves a version**, the upgrade of [Refresh installed copies](#refresh-installed-copies) installs it; you run nothing here. The installer uses the manifest versions for the selected npm modules and `questions`. The npm install replaces an older range in the profile, even one major version behind.

**To move a module**, the maintainer reviews the new version, edits its `source.spec` in `config/manifest.json` and changes each doc line that names the old version. `computer-use` has [its own steps](#the-computer-use-version).
In the full edition, those steps add the Claude Code plugin. <!-- edition:full-line -->

**To move the AWS rows** (`aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor`, `aws-emulator`), the maintainer changes their `git` source. It is one URL and one full commit in `source.commit`, the same for the six rows:

1. Read the upstream diff from the old commit: the skill lists, the hooks, the MCP entries and the proxy version.
2. Set the new commit in the six rows.
3. Change each gap fact and doc line that names the old commit or the old proxy version.

With the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first). Then `install.sh --upgrade <name> --with <the AWS rows>` checks out the new commit in the clone. Name each row that you want to keep: the upgrade turns off the others. See [Agent Toolkit for AWS](docs/guides/aws-agent-toolkit.md#turn-a-row-off-or-move-the-pin).
In the full edition, with `--claude-aws`, it also updates the Claude Code plugins that the kit installed. The run fails when a kit plugin is not at the new commit after the update. <!-- edition:full-line -->

## The computer-use version

`/tenantext-doctor` reports the installed version of a profile against the kit pin. A new version of `computer-use` needs these moves. `pi update --extensions` skips a pinned npm version (from a source reading of the Pi package manager).

Warning: `install.sh --upgrade` turns off kit AWS rows that `--with` leaves out. Name the rows that you want to keep.

After a kit update, the upgrade of [Refresh installed copies](#refresh-installed-copies) did step 2 already, when you selected `computer-use`. Steps 1 and 2 are for the maintainer who moves the version.
With the Claude Code plugin, do step 3 after each such update. <!-- edition:full-line -->

1. The kit: change `source.spec` of `computer-use` in `config/manifest.json` to the new exact version. Change each gap fact and each doc line that names the old version. Then run the qualification of the kit pin, as in step 2 of [the Pi version](#the-pi-version). The `profile-load` step installs the new spec and loads its extension and skill.
2. Each Pi profile: with the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first). Then run `install.sh --upgrade <name> --with computer-use`, which uses the spec of the manifest, then type `/reload`. The `computer-use` line of [the optional modules](INSTALL.md#optional-modules) with the new version does the same. Pi replaces the old line of the profile settings, because the package name is the same. The postinstall script downloads the binary of the new version.
3. Claude Code: the marketplace gives its newest release, which can differ from the kit pin; see [the Claude Code plugin](docs/guides/modules.md#claude-code-plugin). Run `claude plugin marketplace update computer-use-linux`, then `claude plugin update computer-use-linux@computer-use-linux`. During a kit update, go back to [Update the plugins](#update-the-plugins) now: its last step starts the new sessions. Otherwise, start a new session. <!-- edition:full-line -->

### Replace the macOS desktop package

The module `computer-use-macos` now uses `@injaneity/pi-computer-use@0.5.1` on macOS 14 or later. Use the installer: a direct `pi install` of the new name does not remove the old package.
It has no Claude Code plugin. <!-- edition:full-line -->

Warning: The new tools do not ask before each action. Screenshots, interface text and typed text can reach the model provider.

Warning: Setup can replace the helper app. In terminal UI and RPC modes, Pi can request new grants before any tool call.

1. Read [computer use on macOS](docs/guides/modules.md#computer-use-on-macos). Check the helper path and project settings before upgrading. To keep the extension off, read [the filters that carry over](#filters-that-carry-over) too.
2. Close the Pi sessions of that profile.
3. Do steps 1 to 4 of [Get the changes](#get-the-changes). Its upgrade is the one that replaces the package: run it in zsh as `./install.sh --upgrade <name> --with computer-use-macos`, and add your other modules and any installed AWS rows you want to keep to `--with`. When you pulled and refreshed already, run only this upgrade. With the old MCP adapter, do the review of step 5 of [Refresh installed copies](#refresh-installed-copies) after the pull and before this upgrade.

   Then do step 5 of [Get the changes](#get-the-changes) for the open sessions of your other profiles. Keep this profile closed until step 6 below.
4. Check the profile's package list before restarting Pi. It should contain only the new desktop package. If removal failed, correct the error and repeat the upgrade.
5. Revoke unused grants for `CuaDriver.app` in System Settings after checking other profiles. The installer does not stop a running driver or remove a separate app.
6. Start Pi when you are ready to review the grants for `pi-computer-use.app`. Check the new settings with `/computer-use`.

#### What the installer changes

- It backs up `settings.json`. After installing the new package it runs `pi remove npm:@amaster.ai/pi-computer-use` in that profile. npm normally removes the old bundled driver with the unused runtime dependency. It can keep dependencies that another package uses.
- The old `pi-computer-use` block in `settings.json` stays untouched. The new extension ignores it.
- It backs up an existing `extensions/pi-computer-use.json` before setting missing or invalid `browser_use` and `headless` values.

#### When the installer stops

The installer stops before writing if it cannot identify a desktop package safely:

- **The entry in `settings.json`.** Check the indicated `packages` entry. Pi needs `npm:` at the start of the source, without a leading space. Neither desktop name can be an npm alias for a different package.
- **The installed files.** The installer checks the package and its extension file under the profile's `npm/node_modules`. It refuses links, unreadable manifests, and a `package.json` larger than 1 MiB. It needs a real package directory, because a package manager such as pnpm can create a link again on each install. For an unexpected layout, restore the original files of the pinned package without changing the filter in `settings.json`. Then retry the upgrade.
- **No copy in the profile.** Pi can then use a global installation. An exclusion for its absolute path can miss the profile copy after the upgrade. In this case, the installer requires the old pin (`0.1.46`) or the new kit pin. It refuses a filter that might enable the extension after the upgrade.

To keep the extension off, set `"extensions": []` on the package entry before retrying. This empty list also works with other versions and layouts. It does not bypass the checks for links, unreadable manifests or aliases.

#### Filters that carry over

- If the profile already lists the replacement, its own filter stays. The inventory reports an unknown state for an unclear filter on that entry.
- Otherwise, the installer sets `"extensions": []` on the replacement if a package filter disables the old extension. It also treats unclear legacy filters as disabled. The inventory reports an unknown state when it cannot verify the package or extension path.
- The installer and inventory recognize simple file names and patterns with `*` or `?` up to one directory deep. They do not interpret extended patterns such as `!dist/*.@(js|ts)`.

Review the replacement entry before enabling it.

#### Move the macOS pin later

Review the npm archive, including the helper, settings and tool names. Update the manifest, the Herdr read-role exclusions and the documentation together. The `profile-load` check loads this extension only on macOS, without a session.

## Release notes of Pi for the kit

What each Pi version changed for the kit, the newest first. For Pi 1.5.2, 1.6.0, 1.8.0, 1.9.1, 1.11.0 and 1.12.0, no kit installer, settings, extension or skill migration is identified.

### Pi 1.12.0

No breaking change section. The model catalogs change too, which the changelog does not say.

Models:

- Claude Opus 5.6 and Claude Sonnet 5.6 are new in the provider `github-copilot`, so the role set of the core edition can offer `copilot/claude-opus-5.6` and `copilot/claude-sonnet-5.6`.
- The provider `amazon-bedrock` has both models with a region prefix. It no longer lists 12 model IDs without a region prefix:
  - `anthropic.claude-fable-5-1`, `anthropic.claude-fable-5-2`, `anthropic.claude-haiku-4-5-20251001-v1:0`, `anthropic.claude-opus-4-1-20250805-v1:0`, `anthropic.claude-opus-4-5-20251101-v1:0` and `anthropic.claude-sonnet-4-5-20250929-v1:0`
  - `amazon.nova-2-lite-v1:0`, `meta.llama4-maverick-17b-instruct-v1:0`, `meta.llama4-scout-17b-instruct-v1:0`, `mistral.pixtral-large-2502-v1:0`, `writer.palmyra-x4-v1:0` and `writer.palmyra-x5-v1:0`
- The providers `huggingface`, `openrouter`, `opencode`, `opencode-go` and `vercel-ai-gateway` also lose some models. In several providers, models are added or the data of a model changes. No kit file names a removed model.
- The catalogs of `anthropic`, `openai-codex` and `google-ai-ultra` are the same as in 1.11.0.

After the update, compare the chat model IDs in your own settings, role sets and scripts with `pi --list-models`. Run it in the profile that uses the provider, with its credential: a login, or a key in the environment. A provider without a credential shows no models; that does not mean that an ID is gone. Replace a chat model ID only when its provider shows models and the ID is not among them. The command lists chat models only, so keep role names, aliases and classifier models: their absence says nothing.

Before you log in to Google AI Ultra, read about [its usage display](docs/guides/providers.md#google-ai-ultra), which is on by default. To return to Pi 1.11.0, follow [the way back](#the-way-back).

Checked, and no kit change needed:

- The sign-in errors of Google AI Ultra now say "Please sign in again" in place of "Run /login to sign in again". No kit code, test or document reads or quotes either text. The command stays `/login google-ai-ultra`.
- The time limit of the `bash` tool and the run time in its timeout message now count from the start of the shell. No kit code reads that message.
- The question before Pi adds the Radius MCP server has a new text, which no longer names the file. A status line after it names the server and the file. No kit profile configures Radius.
- `semver` 7.8.6 fixes a slow version range check. It is a dependency of Pi; the kit does not pin it.
- The internal file `core/preferred-providers.js` moved to the package `pi-ai`. No kit code imports it.
- The columns of `pi --list-models` stay, so the herdr skill reads them as before.

Not verified: an interactive session, live MCP servers, an expired Google AI Ultra login, and a live request to a 5.6 model through Copilot or Bedrock.

In the full edition, `packages/agy-codemode` stays at 1.8.0 of both packages: their code is the same in 1.12.0 as in 1.11.0. The role set leaves out the `claude-` models of Copilot. <!-- edition:full-line -->

### Pi 1.11.0

No breaking change section, but some defaults and tool texts change.

Models:

- Claude Opus 5.6 and Claude Sonnet 5.6 are new in the provider `anthropic`, with the efforts `low` to `max`. Their prices and limits equal those of 5.5. The Copilot catalog has no 5.6 model.
- `gpt-6.3-astra` is new in the Copilot catalog, so the role set can offer `copilot/gpt-6.3-astra`.
- `gemini-helium` is new in the provider `google-ai-ultra` and is its default. The key `google/helium` of the role set needs this model; the catalog of Pi 1.10.0 did not have it. No kit settings template names a default model.

Checked, and no kit change needed:

- A provider now lists the APIs that it implements in `chatApis`. The `codex-accounts` extension copies each member of the built-in `openai-codex` provider, so the list stays. Its account providers and its gateway provider name their `api`, and `hide-huggingface` has no models.
- `ModelRuntime.dispose()` stops the old runtime after `/new`, `/resume` or `/fork`. `google-ultra-usage` and `ops-footer` take the model registry from the context of the current session, and `tenant-pi account` makes its own runtime, so no kit code uses a retired one.
- The file tools keep a leading `@` and Unicode spaces in a path, and the `@` completion inserts plain paths. No kit extension wraps the completion or removes an `@`. The wiki reader of `memory-chain` still leaves out a page whose name holds a Unicode space other than U+0020, because an older Pi opens another file for it.
- No kit code reads the new `read` text of an image or the text "Tool X is not available as a direct tool call".
- No kit profile configures Radius, so its default model and billing label change nothing. The footer of the kit does not show that label.
- No kit file configures or works around these: the setting `markdown.showLinkUrls`, the box after a compaction, faster rendering, theme colors, the Windows shell lookup, the llama.cpp routing, the Gemini fixes of the providers `google` and `google-vertex`, and the retry of a Claude 5.6 request without strict tool schemas.

Not verified: an interactive session, live MCP servers, and a live request to a 5.6 model or to `gemini-helium`.

In the full edition, `packages/agy-codemode` stays at 1.8.0 of both packages, and the `agy/opus` and `agy/sonnet` keys stay at Claude 5.5, because `agy` lists no 5.6 model. <!-- edition:full-line -->

### Pi 1.10.0

One breaking change: the `reachesTools` of the `codemode` tool returns no tools. Codemode scripts now wait for the tools of a pending namespace, and an extension declares such a namespace with `pi.registerPendingNamespace()`.

- No kit extension reads `reachesTools` or registers a tool from a `tool_call` handler. The four `herdr-watch` tools are registered when the extension loads. `openviking-pi` registers its `openviking_*` tools after the handshake, and `before_agent_start` waits for the handshake, so the tools are there before the first turn.
- Pi now shows a connecting MCP server as a pending namespace.

GPT-6.3 Astra is new, and the kit moved to it:

- `codex/astra` of `role_set.py` and the alias `astra` of the `codex-auto/astra` gateway route are now `gpt-6.3-astra`.
- `codex/astra` offers `low` to `max`: the model refuses the efforts `none` and `minimal`, so the catalog entry has no `off` level and maps `minimal` to `low`. Its prices equal those of GPT-6.2 Astra.
- The kit removes the older Astra versions. The `codex-accounts` extension replaces the built-in `openai-codex` provider with the same provider without `gpt-6-astra` and `gpt-6.2-astra`, the account providers leave them out, and `herdr-role-set --models` leaves them out of the Copilot list.

Checked, and no kit change needed:

- The `model` section of the system prompt now follows a model switch in `before_agent_start`. The `before_agent_start` handlers of `command-rules` and `agent-mail` do not read the model and had no workaround.
- AGENTS.md through a symlink or Windows path casing is no longer added twice, a symlinked extension file loads once, and Windows file edits in different casing share one queue. No kit file has a workaround, and the kit targets Linux and macOS.
- The new thinking levels from the llama.cpp chat template apply only to the `llama.cpp` provider of Pi. The kit profiles reach llama-swap models through LiteLLM with `openai-completions`, so they are not affected unless a profile uses the `llama.cpp` provider.
- No kit file configures or works around the removed Radius startup intro, faster long-transcript rendering, faster non-ASCII text layout and fixed cache-miss notices after cache warming.
- No kit profile or extension configures the Qwen Token Plan provider, which got thinking fixes.

Not verified: an interactive session, live MCP servers, and a live request to `gpt-6.3-astra` or to the gateway route.

In the full edition, `packages/agy-codemode` stays at `@earendil-works/pi-codemode` and `@earendil-works/pi-mcp` 1.8.0; 1.10.0 of both exists, and its pending namespaces are an optional addition. <!-- edition:full-line -->

### Pi 1.9.1

No breaking change. It adds radius memberships and a `model` section in the system prompt, fixes the usage in the export header, and stops waiting for the close of an MCP stdio server after about 2.5 s.

The `wiki` module moves to 0.13.1 in the same update; see [the wiki facts](docs/memory-modules.md#wiki-what-the-pinned-source-does).

Not verified: an interactive session and live MCP servers.

### Pi 1.8.0

Pi 1.8.0 has three breaking changes. The third matters only to OpenRouter users with their own entries in `models.json`: see the changelog of Pi 1.8.0. No kit template sets an OpenRouter API. The other two can matter for the kit:

- On Windows, `getShellConfig()` gives `commandTransport: "env"` for `bash.exe`, and the command goes in the variable that `SHELL_COMMAND_ENV_VAR` names. No kit file calls `getShellConfig()`. The Tenantext extensions start each program with `execFile` or `spawn` and a fixed program name.
- `SessionManager.open(path)` without `sessionDir` creates the sessions of `/new`, `/fork` and `/clone` in the default folder of the cwd, not in the folder of the opened file. No kit file calls it. The Herdr scripts read Pi sessions in `<agent dir>/sessions/<folder of the cwd>`, the default folder, and no kit launcher opens a session with `--session <path>`.

Pi now creates a session folder only at the first write of a session file; the Herdr search of a missing folder finds no file.

Not verified: Windows, an interactive session and live MCP servers with the new MCP revision 2026-07-28.

<!-- edition:full -->
Full edition only. `packages/agy-codemode` moves `@earendil-works/pi-codemode` and `@earendil-works/pi-mcp` to 1.8.0. `install.sh` keeps installed 1.7.0 packages. On a host that uses `agy` with `mcp-codemode`, run this in `packages/agy-codemode` after the update: `npm ci --ignore-scripts --omit=dev`.
<!-- /edition:full -->

### Pi 1.7.0

Removes install reports, `enableInstallTelemetry`, its settings methods and `PI_TELEMETRY`.

- The kit drops the obsolete setting from new profiles and keeps `enableAnalytics: false`. An upgrade need not delete the old key from an existing profile.
- The qualification tool keeps the environment override for candidates older than 1.7.0.
- Terminal resume can now preserve the kit profile through `--agent-dir` and repeat tool restrictions. No launcher change is needed.
- The new provider defaults, cache changes and TUI fixes need no kit migration.

### Pi 1.6.1

One breaking change: the setting `showCacheMissNotices` becomes four settings under `notices` (`cacheMisses`, `cacheWarming`, `compactionCosts` and `reasoningDrops`), and `SettingsManager.getShowCacheMissNotices()` and `setShowCacheMissNotices()` are removed. No kit settings template, installer, extension or test names the old setting or the removed methods.

- **One kit fix.** `after_provider_response` now also fires for HTTP error responses and for each retried attempt of the OpenAI, Azure OpenAI, Anthropic and Google APIs. The gateway provider `litellm-codex` of the Tenantext `codex-accounts` extension uses the OpenAI completions API. Its substitute response for a gateway HTTP error had no account header, so the second event of an error cleared the selected account. The substitute response now carries each valid account header of the real response. The fix also works with Pi 1.6.0, which fires the event only from the wrapper of the extension. The handler ignores each other provider.
- **First-time setup** now asks only about analytics, and it reports the blocked program status `kind=permission`. The settings template sets `enableAnalytics` and `theme`, and no kit file depends on the setup screen or on a program status kind.
- **New fields.** No kit file uses the new `blockedKind` option or the `fullOutputError` and `full_output_error` fields.
- **`/recall`.** Pi fixes `setEditorText()` and `pasteToEditor()`, which did not repaint the editor when a command handler called them after an `await`. The `/recall` command of the Tenantext `cross-session-recall` extension calls `setEditorText()` after it awaits `select()`, so it gets the fix and needs no change.

Outside the offline qualification: interactive first-time setup, the Herdr display of the blocked kind, the editor repaint of `/recall` and live gateway requests with errors and retries.

### Pi 1.6.0

One breaking change: `render()` of an extension component returns `readonly string[]`, and `Container` returns a cached array. No kit extension changes render output in place; the Tenantext typecheck passes.

- GPT-6.2 Sol (500K context on Codex) and GPT-6.2 Astra (272K) are new in the Pi catalog. The Codex gateway routes now take the exact catalog prices and limits and still cap each route at 272,000 tokens.
- RPC session replacement runs `session_start` handlers once, and `--mode json` keeps the events of `session_start` handlers.
- `pi.exec` reports 128 plus the signal number for a command that a signal ends.
- The `find` tool takes path patterns relative to the search directory.

Outside the offline qualification: interactive TUI behavior and live provider requests.

### Pi 1.5.2

Adds a fork choice when a session's folder no longer exists, including extension-driven session switches. It also fixes failed imports leaving copies and updates the Anthropic OAuth client version.

Outside the offline qualification: interactive session recovery and native-provider authentication.
