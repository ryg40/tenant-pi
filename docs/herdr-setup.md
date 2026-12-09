# Herdr and the question tool

Status: offline implementation, not a qualified runtime. This document gives the facts of two parts of a coordination setup: the Herdr application with its bundled skill, and the Pi question extension. The install steps are in [`INSTALL.md`](../INSTALL.md) and in the install skill.

## The parts

| Part | What it is | How the kit handles it |
| --- | --- | --- |
| Herdr application | A host tool: the `herdr` command and its server. It is not an npm package and not a package of a profile. | The kit does not install, update or start it. |
| Herdr Pi integration | The Pi extension `herdr-agent-state.ts` of Herdr. It reports the state and the transcript path of a Pi pane to Herdr. | When `herdr` is on `PATH` and the runtime is not Pi-Bolt, `install.sh` writes it into `<profile>/extensions`; see [the Herdr Pi integration](#the-herdr-pi-integration). |
| Desktop Chat session extension | The Herdr app's `mods/chat-pane/pi-session.js` reports the Pi session to Desktop Chat. | The managed launcher adds the readable extension from `$HERDR_APP_HOME` (default: `~/.config/herdr-app`) if the arguments do not already load it. It requires a nonempty `HC_TERMINAL_ID` because the extension writes a terminal control sequence for the Herdr app. |
| Herdr skill | The skill directory `packages/tenantext/skills/herdr` of this kit. | The core install loads it in the profile, and `install.sh` links it into `~/.claude/skills`. `install.sh` also links its commands into `<profile>/prompts`; see [the commands of the herdr skill](#the-commands-of-the-herdr-skill). The installer of the skill, `packages/tenantext/skills/herdr/install.sh`, is the separate option that also makes `~/.agents/skills/herdr`. |
| Side-browser skill | The skill directory `packages/tenantext/skills/side-browser` of this kit. It teaches the `side-browser` command of the Herdr app: a web page or a local HTML file in the browser block beside the terminal of the agent. The command is `mods/browser/side-browser` in the app home; it needs a Herdr app built with the `servo` feature on Linux and its browser mod. | The core install loads it in the profile, and `install.sh` links it into `~/.claude/skills`. The kit does not install the Herdr app, its browser mod or the command. |
| Question extension | The npm package `@juicesharp/rpiv-ask-user-question`. It gives Pi the `ask_user_question` tool. | The settings template declares it at the exact version of `config/manifest.json`. Pi installs it at the first start. |

The question extension is a Pi extension. Claude Code has its own question tool. The kit installs no Pi extension into Claude Code.

## The commands of the herdr skill

The skill has three commands: `handoff_coordinator` hands the work of a coordinator to a new coordinator pane, `spawn_agent` starts a new agent pane, and `free-review` turns the advisory free reviewer beside the main reviewer on or off for a coordinator session (`packages/tenantext/skills/herdr/SPAWN.md`, section "Free review"). One file holds the text of each command: `packages/tenantext/skills/herdr/commands/<command>.md`.

| Harness | Command names | Source | Install step |
| --- | --- | --- | --- |
| Claude Code | `/tenantext:handoff_coordinator`, `/tenantext:spawn_agent`, `/tenantext:free-review` | The commands of the `tenantext` plugin. A test keeps them equal to the files of the skill. | The install of the plugin; see [the package README](../packages/tenantext/README.md#claude-code-plugin) |
| Pi | `/handoff_coordinator`, `/tenantext:handoff_coordinator`, `/spawn_agent`, `/tenantext:spawn_agent`, `/free-review`, `/tenantext:free-review` | Links in `<profile>/prompts`. Pi names a prompt after its file and loads one prompt for each real file. So the plain name links to the file of the skill, and the `tenantext:` name links to the command file of the plugin. A test keeps the two files equal. | `install.sh`, at each new install and each upgrade |
| `agy` | `/handoff_coordinator`, `/spawn_agent`, `/free-review` | The skills `handoff_coordinator`, `spawn_agent` and `free-review` of `packages/agy`. Each one reads the file of the skill. | `install.sh --with agy`; see [agy](guides/modules.md#agy) |

The Pi links replace a link into the clone and keep each other file or link, with one `skipped:` line. When `<profile>/prompts` is not a folder inside the profile, the step makes no Pi command link and prints one `skipped:` line. After a move of the clone, the links point into the old path, and an upgrade does not repair them: it keeps them as links of another place. Move those stale links aside first, then run an upgrade of the profile. Pi loads a new link at the start of a session or after `/reload`. When the target of a link is gone, Pi skips the link. `agy` gets no `tenantext:` name: its documents and `agy plugin validate` do not show that a skill name with a colon gives a slash command. Without the plugin, `packages/tenantext/skills/herdr/install.sh` links `/spawn_agent`, `/handoff_coordinator` and `/free-review` into `~/.claude/commands`.

The third-party package `@ogulcancelik/pi-herdr` is not a part of this kit.

The component `herdr-watch` is a Pi extension of this kit. It waits on a Herdr pane in the background and delivers the reply as a task notification; see [its document](../packages/tenantext/docs/herdr-watch.md).

The extension `herdr-watch` finds the scripts of the Herdr skill at `~/.agents/skills/herdr` first. `HERDR_SKILL_DIR` names another folder. Without that folder, the watch falls back to the copy of the kit.

## The Herdr check

The doctor of the suite (`/tenantext-doctor` in Pi, `npm run doctor` in `packages/tenantext`) does this check first. It shows three rows:

| Row | What it reports |
| --- | --- |
| `herdr` | The version line of `herdr` (Herdr 1) and of `hc` (herdr-core). With neither on the `PATH`, this is the only Herdr row, with the status `info`. |
| `herdr-pi-integration` | The `pi:` line of `herdr integration status` for the agent directory of the doctor. `outdated` is a warning with the install command. `not installed` and `unknown` are `info`. |
| `herdr-skill` | The folder of `ask.py` and `spawn.py`: the installed skill, the folder of `HERDR_SKILL_DIR` or the copy of the kit. A missing script is a warning with the searched paths. |

The rows run only `--version` and `herdr integration status`, each with a limit of 3 seconds. They install nothing. The manual commands follow.

```sh
command -v herdr && herdr --version
```

The command prints the path and the version of the installed Herdr, or nothing. Do not install a second copy, and do not run `herdr update` as a part of the setup. A present command does not prove a running server, a working session or a loaded skill. The manifest names no required Herdr version.

## The Herdr Pi integration

The scripts of the Herdr skill read the reply of a Pi pane from its transcript. Herdr knows the path of that transcript only when the Pi session reports it. The Herdr Pi integration does that report. Without a transcript path, `ask.py` prints `NO TRANSCRIPT PATH from Herdr for this pane` and the screen tail, and the `herdr-watch` status is `no transcript path, read the screen`. The cause can be a missing integration, a pane that runs without `HERDR_SOCKET_PATH` (Pi-Bolt), or a transcript file that does not exist yet.

`herdr integration install pi` writes the integration into `$PI_CODING_AGENT_DIR/extensions`, else into `~/.pi/agent/extensions`. Pi loads each file of `<agent directory>/extensions` beside the packages of `settings.json`. A profile of the kit is its own agent directory, so the file of `~/.pi/agent` does not reach it.

When `herdr` is on `PATH`, `install.sh` runs this for the selected profile, at each new install and each upgrade:

```sh
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/<name>" herdr integration install pi
```

Herdr writes the file of its own version and replaces an older one. Without `herdr` on `PATH`, `install.sh` prints one `herdr:` line and skips the step. When the profile runtime is Pi-Bolt, `install.sh` also skips the step with one `herdr:` line: Pi-Bolt has its own Herdr reporter, and a second reporter could disagree with it on the agent name. When the command fails, `install.sh` prints a `herdr:` warning and still exits 0, because the profile and the alias are in place. After an update of Herdr, run an upgrade of the profile, or the command above. Check the result:

```sh
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/<name>" herdr integration status | grep '^pi:'
```

The line must say `current`. In a running pane, `herdr agent get <pane>` must show an `agent_session` that is not null. Restart the Pi sessions of the profile after the step: Pi loads extensions at the start.

Pi-Bolt panes are an exception. `spawn.py` starts them without `HERDR_SOCKET_PATH`, because Herdr 0.9.5 refuses the agent name `pi-bolt` of the built-in reporter of Pi-Bolt (see [the herdr skill](../packages/tenantext/skills/herdr/SPAWN.md)). The Herdr Pi integration also needs that variable, so these panes report no transcript path. The watch then gives `no transcript path, read the screen`.

## Verification results

Four results are separate. One result does not prove another. A present command and a loaded skill do not prove a working session or a working question tool.

| Result | How to get it | Values | Offline |
| --- | --- | --- | --- |
| Herdr command | `herdr --version` | the version, or no command | Runs one command. |
| Herdr skill in the profile | `scripts/pi_update.py qualify`, step `profile-load` | passed, failed | yes, with the Pi of the qualification |
| Interactive question dialog | An interactive Pi session of the profile, with the approval of the owner | passed, failed, not run | no: always `unverified` |
| Temporary Herdr session | A named test session, with the approval of the owner | passed, failed, blocked, not run | no: always `not_run` |

### Live checks that the owner approves

These checks are not run by the kit and are not qualified. Record each as passed, failed, blocked or not run. Never record a check that did not run as passed.

| Check | Steps | Status |
| --- | --- | --- |
| The question dialog | Start the profile in an interactive terminal. Check that startup prints no extension error. Ask the agent for one question with two options. The dialog shows the options, and the answer reaches the agent. This check sends a model request. | Not run |
| The plain-text fallback | Run a session without the extension, or a session without a terminal. The agent asks in plain text with numbered options. | Not run |
| The temporary Herdr session | With the approval of the owner, start a named test session, read its state, stop it and delete it. Send no prompt to an agent, so that no model request starts. Remove only the session that the check created. | Not run |

Facts for the temporary session, from `herdr --help` at version 0.9.5: `herdr --session <name>` uses or creates a named persistent session; `herdr session list` lists the sessions; `herdr session stop <name>` stops one; `herdr session delete <name>` deletes a stopped session. Not verified: the exact command sequence of a session check on a machine without a terminal. A missing terminal is a blocker for this check, not a pass. Do not stop or delete a session that the check did not create, and do not run `herdr server stop`.

## The question extension component

The entry `questions` of `config/manifest.json` describes the component, with its gaps. `config/settings.example.json` names the same spec.

The registry metadata of the pinned version was read: the name, the license, the one extension entry `./index.ts`, and the dependency lists. The source files of that version were not reviewed. The gap facts of `questions` in `config/manifest.json` name that version.

- Pi installs the package under `<profile>/npm/` at the first start that has network access. `pi update --extensions` does not move it, because the source has an exact version.
- The registry manifest of the pinned version lists `typebox` under `peerDependencies` with the range `*`, so the peer correction makes no change for this version; see [host peer overrides](host-peer-overrides.md).
- The kit writes no other file for it. The extension reads its guidance file below the configuration directory of the user. The kit does not write or check that file.

No session loaded the package from a profile of the kit. The pinned version accepts the inbound event `rpiv:ask-user:answer`, so another extension in the same Pi process can answer an open question dialog.

A setup step must not depend on the question tool. When no question tool is loaded, the agent asks in plain text.

The version is exact. `scripts/pi_update.py detect` compares it with the registry; see [the Pi update checks](pi-update.md#pin) for a move of the version.
