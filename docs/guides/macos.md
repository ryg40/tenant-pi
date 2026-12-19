# macOS guide for Apple silicon

Scope: Apple silicon (arm64). macOS stays **Not qualified**.
This is an adaptation of [INSTALL.md](../../INSTALL.md), not a second procedure.
Follow its steps in order. Use the differences here at the named step.

No live stage or module is `ready`. Use the setup labels:

| Label | Meaning here |
| --- | --- |
| `unverified` | The instructions have no accepted live macOS trial. |
| `blocked` | A required tool, version or service is missing. |
| `skipped` | You did not install the module or run the step. |

An offline check that passes is recorded as passed, not as platform qualification.

## Before you start

macOS uses zsh as its login shell; put all PATH and variable lines in `~/.zshrc`; reload with `exec zsh`.

An update needs no macOS adaptation: run [Get a new version of the kit](../../POST_INSTALL.md#get-a-new-version-of-the-kit) in zsh.

The examples keep the kit at `~/tenant-pi` and the profile at `~/.pi/profiles/main`.
Use `"$HOME/..."` in commands. In JSON, use the expanded absolute path, not `~` or `$HOME`.
A kit path under `/tmp` or `$TMPDIR` must be the resolved `/private/...` form; the tests handle this on their own.

The kit Node and Python ranges are `runtime.nodeRange` and `runtime.pythonRange` in `config/manifest.json`. This adaptation selects `node@24` and `python@3.12`.
Use a native terminal and the [Apple silicon Homebrew prefix](https://docs.brew.sh/Installation), `/opt/homebrew`.
Rosetta is not needed for the native tools listed here.

### Package architecture

A bottle is a prebuilt Homebrew package. On 2026-12-16, all three linked formulas listed `arm64_golden_gate` for macOS 27 (Golden Gate).
Check the formula for your macOS version before installing. A bottle listing does not prove that the kit runs.

| Suggested package or tool | arm64 status | Use |
| --- | --- | --- |
| [git](https://formulae.brew.sh/api/formula/git.json) 2.56.1 | Native bottles: macOS 15, 26 and 27; none for 14 | Clone and scan history. |
| [python@3.12](https://formulae.brew.sh/api/formula/python@3.12.json) 3.12.16 | Native bottles: macOS 15, 26 and 27; none for 14 | Run the kit. |
| [node@24](https://formulae.brew.sh/api/formula/node@24.json) 24.24.0 | Native bottles: macOS 15, 26 and 27; none for 14 | Run Pi and build optional packages. |
| [Betterleaks](https://github.com/betterleaks/betterleaks/releases/tag/v1.9.0) 1.9.0 | The release has a `darwin_arm64` archive. The Homebrew cask `betterleaks/tap/betterleaks@1` installs the command `betterleaks-v1`. | The scanner of the scan hook. See [the scanner section](#scanner-the-betterleaks-binary). |
| nvm with Node 24 | Not verified here; nvm is a shell version manager, not a native bottle | Optional per-user alternative to Homebrew Node; initialize nvm in `~/.zshrc`. |
| Xcode Command Line Tools | Not verified here; Apple supplies the toolchain, not a Homebrew bottle | Compile native addons when needed. |
| Pi and the npm modules | Pi loaded [a profile on arm64](#observed-install). This did not test each module. | Install only the modules that you want. |

## Prerequisites

Follow [the prerequisites](../../INSTALL.md#prerequisites) with the adaptations below.

Warning: installation commands change the machine. Review each command before running it.

### Node and Python

Select Homebrew Node 24, Git and Python:

```sh
brew install git python@3.12 node@24
export PATH="/opt/homebrew/opt/node@24/bin:/opt/homebrew/opt/python@3.12/libexec/bin:/opt/homebrew/bin:$PATH"
node --version
python3 --version
file "$(command -v node)"
node -p 'process.arch'
```

Use Homebrew's installation instructions first if `brew` is missing.
The Python path makes `python3` select this formula rather than the system Python.
Node must report a 24.x version. The `file` output should show `arm64`; `process.arch` must print `arm64`.
If `file` reports a symbolic link, inspect its target with `file -L "$(command -v node)"`.
Stop on `x86_64` or `x64`; correct the terminal and tool paths rather than adding Rosetta.
`node@24` is keg-only, so its explicit `PATH` line matters.
The export changes this zsh only. Review adding the export line to `~/.zshrc` yourself.

Alternatively, use a per-user nvm installation instead of Homebrew Node. For a home that has no nvm:

```sh
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.8/install.sh | PROFILE=/dev/null bash
. "$HOME/.nvm/nvm.sh"
nvm install 24 && nvm use 24
```

The first line installs nvm `v0.40.8` into `~/.nvm`. Before you run it, read the release page <https://github.com/nvm-sh/nvm/releases/tag/v0.40.8> and the script at the URL of the first line. The kit gives no checksum for the script.
When `nvm` is already a command in your zsh, run the third line only.

Choose how zsh loads nvm:

- Option one: run the first line without `PROFILE=/dev/null`. The nvm install script then adds the nvm lines to `~/.zshrc`, never `~/.bashrc`. Run `touch ~/.zshrc` first when the file is absent. Run `exec zsh` after the install to reload the file.
- Option two: keep `PROFILE=/dev/null`. The script prints `Profile not found` and edits no file. Run `. "$HOME/.nvm/nvm.sh"` in each zsh that runs a kit command or starts Pi.

Repeat the Node version and architecture checks after selecting it.
Not verified: this nvm route on macOS with the kit.

### Clone the kit and install Pi

[Clone the kit](../../INSTALL.md#clone) before you install Pi. The install command reads the Pi version from `config/manifest.json` in the clone.

Warning: a global install can replace the `pi` command that other profiles use.

Use the npm command in [the prerequisites](../../INSTALL.md#prerequisites).
Put `--prefix "$HOME/.npm-global"` before `--` for a separate install.
Run the command from `"$HOME/tenant-pi"`.
If you use that prefix, run `export PATH="$HOME/.npm-global/bin:$PATH"` before the version check.
Do not run npm with `sudo`.
Then run `python3 scripts/check_runtime.py`.

## Run install.sh

Follow [the installer instructions](../../INSTALL.md#run-installsh). Run `./install.sh` from zsh. macOS runs the script with `/bin/sh`.
It resolves `/tmp` and `/var` links on its own, so a profile under `/tmp` is checked in its `/private/...` form.

The kit edits the selected shell startup file after approval.
With `--shell none`, it leaves that file alone. It also leaves all launchers and aliases alone.
With `--shell zsh`, the kit manages [aliases](../../INSTALL.md#default-commands) for `pi`, `pi-core` and the profile name.
For optional commands such as `servr` and `okknow`, add `export PATH="$PATH:$HOME/.local/bin"` to `~/.zshrc`. Open a new interactive shell to load the aliases and the updated `PATH`.

## Optional modules

Run only the lines for the [optional modules](../../INSTALL.md#optional-modules) that you want.

For `aws-core`, run `brew install uv` first. The [AWS MCP server](aws-agent-toolkit.md) starts with `uvx`, which `uv` provides.

Use `computer-use-macos` instead of the Linux-only `computer-use`. On macOS, `install.sh --with computer-use` stops before its first write. Read [computer use on macOS](modules.md#computer-use-on-macos) first.

Warning: the model provider receives screenshots, accessibility text and typed text. Cua Driver sends telemetry by default.

The install asks for no macOS grant. The first desktop tool call can prompt for Accessibility and Screen Recording for `CuaDriver.app`.
Not verified: the desktop tools and the macOS grants.

Warning: The upgrade examples below turn off AWS modules that the kit installed. Include each AWS module you want to keep in `--with`. Keep `aws-core` for the AWS MCP server.

Install the module into an existing profile in zsh:

```zsh
./install.sh --upgrade main --shell zsh --with computer-use-macos
```

For OpenKnowledge, install the `okknow` module into an existing profile. Set the origin of your own OpenKnowledge server and the two credential variables in `~/.zshrc` first, then start a new shell:

```sh
export OKKNOW_ORIGIN='https://ok.example.com'
export OPENKNOWLEDGE_USERNAME='<user>'
export OPENKNOWLEDGE_PASSWORD='<password>'
```

```sh
./install.sh --upgrade main --with okknow
```

`--with okknow` adds the `okknow` server to the profile file `mcp.json`. The installer links `~/.local/bin/okknow` and runs `okknow setup`, which probes the origin and writes `~/.config/okknow/config.json`. Without `OKKNOW_ORIGIN`, the wizard asks for the origin in the terminal. Then run `okknow doctor`; its last line must be `doctor: PASS`. See [okknow](modules.md#okknow). Not verified on macOS: the interactive wizard and the `okknow` CLI with credentials.

The packages `pi-hermes-memory` and `wiki` use the native module `better-sqlite3`. Observed with `better-sqlite3` 13.0.3 and npm 11.19.0 on Linux x64: the package holds prebuilt binaries for `darwin-arm64`, `darwin-x64`, Linux and Windows. It has no install script, so npm compiles nothing. The binaries use Node-API, so one binary loads in Node 24 (`NODE_MODULE_VERSION` 137) and in the Node 26 of Pi-Bolt 1.0.4 to 1.0.6 (147). Not verified on macOS: the `darwin-arm64` binary of 13.0.3.

The [trial with a temporary home directory](#trial-with-a-temporary-home-directory) loaded `better-sqlite3` 13.2.0 on arm64 despite npm install-script warnings.

The `wiki` package indexes and searches with `@tobilu/qmd`. The `pi` runtime with Node 24 uses `better-sqlite3` and needs no Homebrew SQLite.

Only when no prebuilt binary fits the platform, a build from source needs a compiler toolchain. With npm 11, npm does not start that build on its own. For a build from source, install the Apple toolchain when absent:

```sh
xcode-select --install
```

Not verified: the native addon build with this toolchain and Node 24 on macOS.

Warning: do not run `npm audit fix` in the profile.

### Local server and Walkr

The local server [servr](../../packages/servr/README.md) provides Artifactr on macOS. With `walkr` installed, both the Walkr Compare and Feedback pages work through servr.

Warning: Do not set a public origin on a shared Mac. Other local users could read Walkr sessions, submit answers and delete archived sessions without signing in.

Run `servr start` by hand after each login.
On macOS, `servr off` leaves the live Walkr server running. By default, that server stops by itself after 45 minutes without use.

### Scanner: the Betterleaks binary

The scan hook uses [scripts/scan.sh](../../scripts/scan.sh); see [secret handling](../secret-handling.md#scanner).
The script runs only the Betterleaks binary at the version that it pins.
The scan starts no container and no virtual machine.

Choose one of two routes: the release archive or the Homebrew cask. Run each step in zsh.

#### Route 1: the release archive

Follow [Install Betterleaks](../secret-handling.md#install-betterleaks) with its macOS differences: the `darwin_arm64` archive, `shasum -a 256 -c` and no check of the extracted binary. Then use these differences in zsh:

- Install the binary into a directory of your own: `mkdir -p "$HOME/.local/bin"`, then `install -m 755 betterleaks "$HOME/.local/bin/betterleaks"`.
- Add `export PATH="$HOME/.local/bin:$PATH"` to `~/.zshrc`, and run `exec zsh`. Then `command -v betterleaks` must print the path of the binary.

Check the version with `betterleaks version`. The [macOS trial](#trial-with-a-temporary-home-directory) used this route.
The archive supplied Betterleaks 1.9.0. The tree scan passed.
Not verified: macOS Gatekeeper accepts the binary without a prompt.

#### Route 2: the Homebrew cask

1. Install the cask.

   ```sh
   brew install --cask betterleaks/tap/betterleaks@1
   ```

   The cask installs the command `betterleaks-v1`, not `betterleaks`.

2. Name the command for the scan. Add this line to `~/.zshrc`:

   ```sh
   export BETTERLEAKS_BIN=betterleaks-v1
   ```

   Run `exec zsh`. Then `echo "$BETTERLEAKS_BIN"` must print `betterleaks-v1`.

3. Check the version.

   ```sh
   betterleaks-v1 version
   ```

   The command must print `1.9.0`. Another version stops the scan. Then use route 1.

Not verified: the version that the cask installs, and the output of `betterleaks-v1 version`.
The cask has no pinned checksum in this kit. Route 1 checks the pinned checksum.

#### Check the scan

Run the scan in the kit:

```sh
cd "$HOME/tenant-pi"
scripts/scan.sh --level fail tree
```

The command must end with exit code 0. Exit code 2 shows a missing binary or another version.
Keep `PATH` or `BETTERLEAKS_BIN` in the zsh that runs Git hooks. In kitty on macOS, this is the zsh of the window.
Not verified: a complete scan-hook run on macOS.
A failure leaves the scan `blocked`; do not skip the hook.

## First start

Start Pi from a terminal. An app that you open from Finder or the Dock does not read `~/.zshrc`.
If you use the [Tenantext gateway](../../INSTALL.md#first-start), export its URL and key in the zsh that starts Pi.

For the default profile, run `pi`. For another profile, run its named launcher.
In the shell that is already open, use the full launcher path, for example `"$HOME/.local/bin/main"`.

A launcher on `PATH` overrides `PI_CODING_AGENT_DIR`.
For a start without a launcher, such as after `--shell none`, use the Pi executable itself.
Replace `/absolute/path/to/pi` with its path:

```sh
env -u PI_CODING_AGENT_SESSION_DIR PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" /absolute/path/to/pi
```

### Claude Code

The kit supports a [Claude Code login in the macOS Keychain](../../packages/tenantext/docs/claude-accounts.md). Use your normal macOS home directory.

### Herdr

In a terminal of the Herdr app, the Herdr skill supports [coordinator handoff](../../packages/tenantext/skills/herdr/SPAWN.md#coordinator-handoff) and the task ledger.
The new coordinator uses the ledger to collect replies to earlier tasks.
A running job in the coordinator's terminal blocks the handoff until the job ends.

Warning: To proceed sooner, name the job and agree to let it stop when the terminal closes.

With the Herdr skill in agy, the kit adds a sandbox rule that lets `hc` reach herdr-core.
On macOS, herdr-core keeps its sockets in its state folder, `<state home>/herdr-core`.
So on macOS the rule opens the whole state folder of herdr-core: `machines.json`, the exec records and the files.
On Linux the rule opens only the runtime folder of herdr-core, which holds the sockets.

## Test

Follow the check of [the first start](../../INSTALL.md#first-start), including the explicit model choice.
Record checks as passed, failed, blocked or not run. A skipped command is not evidence.
Not verified: a complete macOS run of these steps.

### Mac check of a commit before its merge

The workflow "Offline checks (macOS)" runs only after a push to `main`. Before a merge, run its steps for a topic commit on a Mac with `scripts/mac_check.py`. Only the development checkout has the script and the workflow file.

Warning: The check runs the commands and the tests of the chosen commit as your Mac user. They can read and change your real home folder and use your Keychain. Run only commits that you trust.

```sh
python3 scripts/mac_check.py --ref <commit> --host <ssh host of the Mac>
```

The command copies the committed tree to a new folder under `~/.cache/tenant-pi/mac-check/` on the Mac and runs the steps there under `caffeinate -i`. It prints the last line of the check and exits with its code.
Exit code 3 means that no check result came back: the host did not answer, the connection broke, or the host did not confirm the end of the run.
The steps stop at the `timeout-minutes` of the macOS job, or after 60 minutes when the job has none. The command then exits with code 124.
The log is `check.log` in the `--out` folder, or in a new temporary folder that the command names. A passed run removes its folder on the Mac unless you give `--keep`.

A failed or broken run keeps its run folder on the Mac. A run folder holds about 1 GB.
The line `mac-check: run folder kept` names the folder. To remove a kept folder, run this command on the Mac with the name from that line:

```sh
rm -rf ~/.cache/tenant-pi/mac-check/<run folder>
```

If `rm` reports a permission error, run `chmod -R u+w` on the folder, then run `rm` again.

Warning: Check the folder name before you run the command.

### Trial with a temporary home directory

A scratch-home trial on Apple silicon with macOS 27.3 reached the Pi prompt without a login.
The trial used Homebrew Node 24.24.0, Python 3.12.16 and Pi 1.10.0.
It ran `./install.sh` from zsh, not `zsh install.sh`.
Pi installed `fd` and `rg` in the profile. The temporary home had no `~/.pi/agent` directory before or after the trial.

Not verified in this trial: a clean macOS user, a model reply, optional services or desktop control.
The trial did not cover a new Homebrew install, nvm, the Betterleaks cask or the publish check.

### Observed install

Observed on Apple silicon with the versions below. This was not Gate 6.

| Item | Observation |
| --- | --- |
| Versions | macOS 27.3, Pi 1.10.0, Node 24.24.0, Python 3.12.16, `uv` 0.13.15 |
| Install | `./install.sh --new <profile> --shell zsh` exited with code 0. |
| Selected modules | `hermes`, `wiki`, `memory`, `okknow`, `servr`, `walkr`, `mcp-codemode`, `aws-core`, `computer-use-macos` |
| Checks | `scripts/check_runtime.py` reported `match`. Pi loaded the profile. `/tenantext-doctor` reported no errors. |
| Model reply | After sign-in, `pi -p` returned `READY`. |

## Evidence that would change the status

The [release checklist](release-checklist.md#platforms-that-are-not-qualified) requires Gate 6 on a clean macOS user with Homebrew or nvm Node.
It also requires the tests and publish check on that machine.
Record exact commands, versions, and each check as passed, failed, blocked or not run.
Record the model reply separately.
The release maintainer must accept the record before macOS changes from **Not qualified**.
