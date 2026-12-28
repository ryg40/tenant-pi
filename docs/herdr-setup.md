# Herdr and the question tool

This page covers two parts of a coordination setup: the Herdr application with the skill of the kit, and the Pi extension that asks you questions. The install steps are in [`INSTALL.md`](../INSTALL.md) and in the install skill.

The two parts have offline checks only. They are not qualified as a running setup; see [what is proven](#what-is-proven).

## The parts

| Part | What it is | How the kit handles it |
| --- | --- | --- |
| Herdr application | A host tool: the `herdr` command and its server. It is not an npm package and not a package of a profile. | The kit does not install, update or start it. |
| Herdr Pi integration | The Pi extension `herdr-agent-state.ts` of Herdr. It reports the state and the transcript path of a Pi pane to Herdr. | When `herdr` is on `PATH`, `install.sh` writes it into `<profile>/extensions`; see [the Herdr Pi integration](#the-herdr-pi-integration). |
| Desktop Chat session extension | The file `mods/chat-pane/pi-session.js` of the Herdr app. It reports the Pi session to Desktop Chat. | The managed launcher adds the file from `$HERDR_APP_HOME` (default: `~/.config/herdr-app`) when it is readable and the arguments do not already load it. It does so only with a nonempty `HC_TERMINAL_ID`, because the extension writes a terminal control sequence for the Herdr app. |
| Herdr skill | The folder `packages/tenantext/skills/herdr` of this kit. | The core install loads it in the profile, and `install.sh` links [its commands](#the-commands-of-the-herdr-skill) into `<profile>/prompts`. The separate installer `packages/tenantext/skills/herdr/install.sh` is optional and also makes `~/.agents/skills/herdr`. |
| `herdr-watch` | A Pi extension of this kit. It waits on a Herdr pane in the background and delivers the reply as a task notification; see [its document](../packages/tenantext/docs/herdr-watch.md). | The core install loads it in the profile. |
| Question extension | The npm package `@juicesharp/rpiv-ask-user-question`. It gives Pi the `ask_user_question` tool. | `install.sh` installs it; see [the question extension](#the-question-extension). |

The third-party package `@ogulcancelik/pi-herdr` is not a part of this kit.

Claude Code has its own question tool. The kit installs no Pi extension into Claude Code. `install.sh` links the Herdr skill into `~/.claude/skills`. <!-- edition:full-line -->

`herdr-watch` and the doctor look for the scripts of the Herdr skill. In the core edition, they use only the copy of the kit.
In the full edition, they use only the folder that `HERDR_SKILL_DIR` names. When that variable is not set, they use `~/.agents/skills/herdr` first, then the copy of the kit. <!-- edition:full-line -->

## The commands of the herdr skill

| Command | What it does |
| --- | --- |
| `handoff_coordinator` | Hands the work of a coordinator to a new coordinator pane. |
| `spawn_agent` | Starts a new agent pane. |
| `free-review` | Turns the advisory free reviewer beside the main reviewer on or off for a coordinator session; see `packages/tenantext/skills/herdr/SPAWN.md`, section "Free review". |

The text of each command is in `packages/tenantext/skills/herdr/commands/<command>.md`.

| Harness | Command names | Source | Install step |
| --- | --- | --- | --- |
| Claude Code | `/tenantext:handoff_coordinator`, `/tenantext:spawn_agent`, `/tenantext:free-review` | The commands of the `tenantext` plugin. A test keeps them equal to the files of the skill. | The install of the plugin; see [the package README](../packages/tenantext/README.md#claude-code-plugin) | <!-- edition:full-line -->
| Pi | `/handoff_coordinator`, `/tenantext:handoff_coordinator`, `/spawn_agent`, `/tenantext:spawn_agent`, `/free-review`, `/tenantext:free-review` | Links in `<profile>/prompts`. Pi names a prompt after its file and loads one prompt for each real file. So the plain name links to the file of the skill, and the `tenantext:` name links to the copy in `packages/tenantext/shared/commands`. A test keeps the two files equal. | `install.sh`, at each new install and each upgrade |
| `agy` | `/handoff_coordinator`, `/spawn_agent`, `/free-review` | The skills `handoff_coordinator`, `spawn_agent` and `free-review` of `packages/agy`. Each one reads the file of the skill. | `install.sh --with agy,<your other modules>`: the run removes the `agy` links of a module that you leave out; see [agy](guides/modules.md#agy) | <!-- edition:full-line -->

The `tenantext:` name is the name of the command in the Claude Code plugin. <!-- edition:full-line -->
`agy` gets no `tenantext:` name: its documents and `agy plugin validate` do not show that a skill name with a colon gives a slash command. <!-- edition:full-line -->
Without the plugin, `packages/tenantext/skills/herdr/install.sh` links `/spawn_agent`, `/handoff_coordinator` and `/free-review` into `~/.claude/commands`. <!-- edition:full-line -->

### The Pi links

- `install.sh` replaces a link into the clone. It keeps each other file or link and prints one `skipped:` line for it.
- When `<profile>/prompts` is not a folder inside the profile, it makes no Pi command link and prints one `skipped:` line.
- Pi loads a new link at the start of a session or after `/reload`. It skips a link whose target is gone.

After you move the clone, the links still point to the old path. An upgrade keeps them as links of another place. To repair them:

1. Move the stale links out of `<profile>/prompts`.
2. When the profile still has the old MCP adapter, follow [Review the servers first](guides/modules.md#review-the-servers-first).
3. Run an upgrade of the profile. In `--with`, name each AWS row that you want to keep: [an upgrade turns off the others](guides/aws-agent-toolkit.md#turn-a-row-off-or-move-the-pin).

### A handoff in the Herdr app

On Linux and macOS, a new coordinator can collect task replies after a [handoff](../packages/tenantext/skills/herdr/SPAWN.md#coordinator-handoff). On macOS, the handoff waits for possible jobs. It skips verified stdio tool servers and `/usr/bin/caffeinate` without a command. It stops if it cannot check for jobs. Read the instructions before a retry.

## The Herdr check

Run the doctor of the suite: `/tenantext-doctor` in Pi, or `npm run doctor` in `packages/tenantext`. It shows three rows for Herdr:

| Row | What it reports |
| --- | --- |
| `herdr` | The version line of `herdr` (Herdr 1) and of `hc` (herdr-core). With neither on the `PATH`, this is the only Herdr row, with the status `info`. |
| `herdr-pi-integration` | The `pi:` line of `herdr integration status` for the agent directory of the doctor. `outdated` is a warning with the install command. `not installed` and `unknown` are `info`. |
| `herdr-skill` | The folder of `ask.py` and `spawn.py` under the search rules in [The parts](#the-parts). A missing script is a warning with the searched paths. |

The rows run only `--version` and `herdr integration status`, each with a limit of 3 seconds. They install nothing.

To check by hand, run this command. It prints the path and the version of the installed Herdr, or nothing:

```sh
command -v herdr && herdr --version
```

Do not install a second copy, and do not run `herdr update` as a part of the setup. The manifest names no required Herdr version.

## The Herdr Pi integration

The scripts of the Herdr skill read the reply of a Pi pane from its transcript. Herdr knows the path of the transcript only when the Pi session reports it, and this integration does that.

When you run a command of this section yourself, replace `<name>` with the name of the profile and keep `PI_CODING_AGENT_DIR`. Without that variable, Herdr writes into `~/.pi/agent/extensions`. A profile of the kit is its own agent directory and does not load that file: Pi loads each file of `<agent directory>/extensions` beside the packages of `settings.json`.

When `herdr` is on `PATH`, `install.sh` runs this command for the selected profile, at each new install and each upgrade:

```sh
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/<name>" herdr integration install pi
```

Herdr writes the file of its own version and replaces an older one. Without `herdr` on `PATH`, `install.sh` prints one `herdr:` line and skips the step. When the command fails, `install.sh` prints a `herdr:` warning and still exits 0, because the profile and the alias are in place.

After an update of Herdr:

1. Run the command above for each profile. A later upgrade of the profile runs it too.
2. Check the result. The line must say `current`:

   ```sh
   PI_CODING_AGENT_DIR="$HOME/.pi/profiles/<name>" herdr integration status | grep '^pi:'
   ```

3. Restart the Pi sessions of the profile, because Pi loads extensions at the start.
4. In a running pane, `herdr agent get <pane>` must show an `agent_session` that is not null.

### When the transcript path is missing

`ask.py` prints `NO TRANSCRIPT PATH from Herdr for this pane` and the screen tail. The `herdr-watch` status is `no transcript path, read the screen`. Possible causes:

- The integration is missing.
- The pane runs without `HERDR_SOCKET_PATH`.
- The transcript file does not exist yet.

## The question extension

`install.sh` installs the package under `<profile>/npm/`. The settings template declares it at the exact version of the entry `questions` in `config/manifest.json`, and `config/settings.example.json` names the same version. If the package is absent, Pi installs it at the next start with network access.

- **Without the tool:** the agent asks in plain text. A setup step must not depend on the question tool.
- **Version:** `pi update --extensions` does not move an exact version. `scripts/pi_update.py detect` compares it with the registry; see [the Pi update checks](pi-update.md#pin) for a move of the version.
- **Peers:** the package lists `typebox` under `peerDependencies` with the range `*`, so the peer correction changes nothing for this version; see [host peer overrides](host-peer-overrides.md).
- **Guidance file:** the extension reads it below the configuration directory of the user. The kit does not write or check that file, and it writes no other file for the extension.
- **Answers from other extensions:** the pinned version accepts the inbound event `rpiv:ask-user:answer`, so another extension in the same Pi process can answer an open question dialog.

The review covered the registry metadata (the name, the license, the one extension entry `./index.ts` and the dependency lists) and the changes from the version before, not the full package. The gaps of `questions` in `config/manifest.json` name the versions.

## What is proven

One result does not prove another. A present command does not prove a running server, a working session or a loaded skill. A loaded skill does not prove a working session or a working question tool.

These two results need no live session:

| Result | How to get it | Values |
| --- | --- | --- |
| Herdr command | `herdr --version` | the version, or no command |
| Herdr skill in the profile | `scripts/pi_update.py qualify`, step `profile-load`, with the Pi of the qualification | passed, failed |

### Live checks that the owner approves

The kit does not run these checks, and they are not qualified. Get the approval of the owner first. Record each as passed, failed, blocked or not run. Never record a check that did not run as passed.

Warning: in the check of the Herdr session, do not stop or delete a session that the check did not create, and do not run `herdr server stop`.

| Check | Steps | Status |
| --- | --- | --- |
| The question dialog | This check sends a model request. Start the profile in an interactive terminal. Check that startup prints no extension error. Ask the agent for one question with two options. The dialog shows the options, and the answer reaches the agent. | Not run |
| The plain-text fallback | Run a session without the extension, or a session without a terminal. The agent asks in plain text with numbered options. | Not run |
| The temporary Herdr session | Send no prompt to an agent, so that no model request starts. Choose an unused name: `herdr session list` shows the names in use. Start a test session, read its state, then stop and delete only the session you created. | Not run |

`herdr --help` at version 0.9.5 gives these commands for the session check:

| Command | What it does |
| --- | --- |
| `herdr session list` | Lists the sessions. |
| `herdr --session <name>` | Uses or creates a named persistent session. |
| `herdr session stop <name>` | Stops one session. |
| `herdr session delete <name>` | Deletes a stopped session. |

A missing terminal blocks this check; it is not a pass. Not verified: the exact command sequence on a machine without a terminal.
