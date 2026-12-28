# macOS guide for Apple silicon

This guide says what differs from [INSTALL.md](../../INSTALL.md) on a Mac with Apple silicon (arm64). macOS stays **Not qualified**.

Follow the steps of INSTALL.md in order, and use the differences here at the named step:

1. [Git, Node and Python](#git-node-and-python): route 1 with Homebrew, or route 2 for one user without administrator rights.
2. [Clone the kit and install Pi](#clone-the-kit-and-install-pi).
3. [Run install.sh](#run-installsh), and check the order of `PATH`.
4. [Optional modules](#optional-modules), then [the first start](#first-start).

To maintain the kit, see [the Mac check of a commit](#mac-check-of-a-commit-before-its-merge).

## Status labels

No live stage or module is `ready`. Use the setup labels:

| Label | Meaning here |
| --- | --- |
| `unverified` | The instructions have no accepted live macOS trial. |
| `blocked` | A required tool, version or service is missing. |
| `skipped` | You did not install the module or run the step. |

An offline check that passes is recorded as passed, not as platform qualification.

## Before you start

macOS uses zsh as its login shell. Each PATH and variable line of the guides follows [the PATH rule](#the-path-rule).

An update needs no macOS adaptation: run [Get a new version of the kit](../../POST_INSTALL.md#get-a-new-version-of-the-kit) in zsh.

The examples keep the kit at `~/tenant-pi` and the profile at `~/.pi/profiles/main`.
Use `"$HOME/..."` in commands. In JSON, use the expanded absolute path, not `~` or `$HOME`.
A kit path under `/tmp` or `$TMPDIR` must be the resolved `/private/...` form; the tests handle this on their own.

The kit Node and Python ranges are `runtime.nodeRange` and `runtime.pythonRange` in `config/manifest.json`. [Route 1](#route-1-homebrew) selects the Homebrew formulas `node@24` and `python@3.12`. [Route 2](#route-2-one-user-without-homebrew) selects Node 24 with nvm and Python 3.12 with uv, for one user without administrator rights.
Use a native terminal. Route 1 uses the [Apple silicon Homebrew prefix](https://docs.brew.sh/Installation), `/opt/homebrew`.
Rosetta is not needed for the native tools listed here.

### The PATH rule

zsh reads these startup files:

| File | Read by |
| --- | --- |
| `~/.zshenv` | Each zsh, also `zsh -c`, `ssh <host> <command>` and a terminal of hc |
| `/etc/zprofile`, then `~/.zprofile` | A login shell, for example a new Terminal window or `ssh <host>` with no command |
| `~/.zshrc` | An interactive shell |

`/etc/zprofile` of macOS runs `path_helper`. It puts the folders of `/etc/paths` and `/etc/paths.d` before the folders that `~/.zshenv` added. There, `/usr/bin/python3` is Python 3.9, too old for the kit. A file in `/etc/paths.d` can also put `/opt/homebrew/bin`, with a `node` of another version, on the PATH of each user.

The rule has three parts:

1. `~/.zshenv` holds each PATH and variable line of this guide. The lines that select Node and Python come first. The last PATH line is:

   ```sh
   export PATH="$HOME/.local/bin:$PATH"
   ```

2. The last line of `~/.zprofile` reads `~/.zshenv` again, after `/etc/zprofile`:

   ```sh
   . "$HOME/.zshenv"
   ```

3. `~/.zshrc` holds no PATH line and no nvm line. Move such lines to `~/.zshenv`. The installer of the kit writes only its alias blocks into `~/.zshrc`.

Then `~/.local/bin` comes first in each kind of shell. It holds the kit launcher `pi` and the commands of the kit modules, and on route 2 also `uv` and `python3`. So the kit launcher starts for a typed `pi`, for a program that starts `pi` by `PATH`, and for `ssh <host> pi`. [The PATH lines and the checks](#the-path-lines-and-the-checks) write the lines, and [Run install.sh](#run-installsh) checks the order.

### Package architecture

A bottle is a prebuilt Homebrew package. On 2026-12-16, all three linked formulas listed `arm64_golden_gate` for macOS 27 (Golden Gate).
Check the formula for your macOS version before installing. A bottle listing does not prove that the kit runs.

| Suggested package or tool | arm64 status | Use |
| --- | --- | --- |
| [git](https://formulae.brew.sh/api/formula/git.json) 2.56.1 | Native bottles: macOS 15, 26 and 27; none for 14 | Clone and scan history. |
| [python@3.12](https://formulae.brew.sh/api/formula/python@3.12.json) 3.12.16 | Native bottles: macOS 15, 26 and 27; none for 14 | Run the kit. |
| [node@24](https://formulae.brew.sh/api/formula/node@24.json) 24.24.0 | Native bottles: macOS 15, 26 and 27; none for 14 | Run Pi and build optional packages. |
| [Betterleaks](https://github.com/betterleaks/betterleaks/releases/tag/v1.9.0) 1.9.0 | The release has a `darwin_arm64` archive. The Homebrew cask `betterleaks/tap/betterleaks@1` installs the command `betterleaks-v1`. | The scanner of the scan hook. See [the scanner section](#scanner-the-betterleaks-binary). |
| nvm with Node 24 | nvm is a shell version manager, not a native bottle. Node 24 of nodejs.org has a `darwin-arm64` archive. | Route 2: Node for one user. `~/.zshenv` loads nvm. |
| [uv](https://github.com/astral-sh/uv/releases/tag/0.14.0) 0.14.0 with Python 3.12 | The release has an `aarch64-apple-darwin` archive. | Route 2: Python for one user. |
| Xcode Command Line Tools | Not verified here; Apple supplies the toolchain, not a Homebrew bottle | Compile native addons when needed. |
| Pi and the npm modules | Pi loaded [a profile on arm64](#observed-install). This did not test each module. | Install only the modules that you want. |

## Prerequisites

On a Mac, do the steps below in place of the Debian steps of [the prerequisites](../../INSTALL.md#prerequisites). Clone the kit and install Pi only [where this section says so](#clone-the-kit-and-install-pi).

Warning: installation commands change the machine. Review each command before running it.

### Git, Node and Python

Choose one route. Route 1 needs Homebrew. Route 2 is for a standard user without administrator rights, also over SSH only. Both routes end with [the PATH lines and the checks](#the-path-lines-and-the-checks).

#### Route 1: Homebrew

Use Homebrew's installation instructions first if `brew` is missing. Then install Git, Python and Node 24, and add their PATH line to `~/.zshenv`:

```sh
brew install git python@3.12 node@24
echo 'export PATH="/opt/homebrew/opt/node@24/bin:/opt/homebrew/opt/python@3.12/libexec/bin:/opt/homebrew/bin:$PATH"' >> "$HOME/.zshenv"
```

The Python path makes `python3` select this formula rather than the system Python.
`node@24` is keg-only, so its explicit `PATH` line matters.

#### Route 2: one user without Homebrew

Each tool goes into your home folder. Each download has a pinned checksum or a checksum of its publisher.

1. Check Git. The Git of the Apple developer tools, `/usr/bin/git`, must print a version:

   ```sh
   git --version
   ```

   If it prints no version, install the Command Line Tools of Apple with `xcode-select --install`, or ask the administrator of the Mac.

2. Make the folder of your commands, and go into a new empty folder for the downloads:

   ```sh
   mkdir -p "$HOME/.local/bin"
   cd "$(mktemp -d)"
   ```

3. Install uv 0.14.0 of Astral from its GitHub release. The pinned line is the line of the archive in the file `sha256.sum` of the release. Route 2 uses its own uv, also when another user has one.

   Run the lines one at a time. The second line must print `uv-aarch64-apple-darwin.tar.gz: OK`. Stop at any other output.

   ```sh
   curl -fsSLO https://github.com/astral-sh/uv/releases/download/0.14.0/uv-aarch64-apple-darwin.tar.gz
   echo '9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1  uv-aarch64-apple-darwin.tar.gz' | shasum -a 256 -c
   tar -xzf uv-aarch64-apple-darwin.tar.gz
   install -m 755 uv-aarch64-apple-darwin/uv uv-aarch64-apple-darwin/uvx "$HOME/.local/bin/"
   ```

4. Install Python 3.12 with uv:

   ```sh
   "$HOME/.local/bin/uv" python install 3.12 --default
   ```

   uv downloads CPython of the `python-build-standalone` project of Astral. It checks each archive against the SHA-256 of its own download list. It puts `python3.12`, `python3` and `python` into `~/.local/bin`. uv 0.14.0 warns that `--default` is experimental, and that `~/.local/bin` is not on your PATH yet; the PATH lines come in a later step.

5. Install nvm 0.40.8 of the `nvm-sh` project from its GitHub tag. The pinned line is the SHA-256 of `install.sh` at the tag `v0.40.8`.

   Run the lines one at a time. The second line must print `install.sh: OK`. Stop at any other output.

   ```sh
   curl -fsSLO https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.8/install.sh
   echo '48a0eee9a60e07422dce0eb5774754c83889570ca1ee2566c516acbe8af03a9e  install.sh' | shasum -a 256 -c
   PROFILE=/dev/null bash install.sh
   ```

   The script installs nvm into `~/.nvm` from the same tag. With `PROFILE=/dev/null`, it edits no startup file; step 7 writes the lines.

6. Install Node 24 with nvm:

   ```sh
   . "$HOME/.nvm/nvm.sh"
   nvm install 24
   ```

   nvm downloads Node from nodejs.org and checks it against the `SHASUMS256.txt` of that release: the output has `Checksums matched!`. The first Node that nvm installs becomes its default.

7. Add the nvm lines to `~/.zshenv`:

   ```sh
   printf '%s\n' 'export NVM_DIR="$HOME/.nvm"' '[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh"' >> "$HOME/.zshenv"
   ```

   Each zsh then loads nvm and its default Node, also `zsh -c` and `ssh <host> <command>`. Observed on Apple silicon: each zsh start then takes about 0.3 seconds longer.

#### The PATH lines and the checks

1. Add the last lines of [the PATH rule](#the-path-rule):

   ```sh
   echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.zshenv"
   echo '. "$HOME/.zshenv"' >> "$HOME/.zprofile"
   ```

2. Open a new Terminal window, or run `exec zsh -l`. The new shell reads the files.

3. Check the tools:

   ```sh
   git --version
   python3 --version
   node --version
   file "$(command -v node)"
   node -p 'process.arch'
   ```

   Python must report a 3.12 version, and Node a 24.x version. The `file` output should show `arm64`; `process.arch` must print `arm64`.
   If `file` reports a symbolic link, inspect its target with `file -L "$(command -v node)"`.
   Stop on `x86_64` or `x64`; correct the terminal and tool paths rather than adding Rosetta.

### Clone the kit and install Pi

[Clone the kit](../../INSTALL.md#clone) before you install Pi. The install command reads the Pi version from `config/manifest.json` in the clone.

Warning: a global install can replace the `pi` command that other profiles use.

For a separate install, put `--prefix "$HOME/.npm-tenant-pi"` before the `--` of the npm command. The folder must not hold a Pi yet, because the install replaces it; else choose another name.
Do not run npm with `sudo`.
Run the npm command of [Install Pi](../../INSTALL.md#install-pi) from `"$HOME/tenant-pi"`.
If you use a prefix, put the line `export PATH="$HOME/.npm-tenant-pi/bin:$PATH"`, with your prefix, into `~/.zshenv` above its `~/.local/bin` line, and open a new shell before the version check.
Then run `python3 scripts/check_runtime.py`.

## Run install.sh

Follow [the installer instructions](../../INSTALL.md#run-installsh). Run `./install.sh` from zsh. macOS runs the script with `/bin/sh`.
It resolves `/tmp` and `/var` links on its own, so a profile under `/tmp` is checked in its `/private/...` form.

The kit edits the selected shell startup file after approval.
With `--shell none`, it leaves that file alone. It also leaves all launchers and aliases alone.
With `--shell zsh`, the kit manages [aliases](../../INSTALL.md#default-commands) for `pi`, `pi-core` and the profile name.
The installer links the kit launcher and the commands of the modules, such as `servr` and `okknow`, into `~/.local/bin`. Open a new shell to load the aliases.
Then, with `--shell zsh`, check the order of [the PATH rule](#the-path-rule). Each command must print the path `~/.local/bin/pi` of your home:

```sh
whence -p pi
zsh -c 'whence -p pi'
zsh -lc 'whence -p pi'
```

From another computer, `ssh <host> 'whence -p pi'` must print the same path.

## Optional modules

Run only the lines for the [optional modules](../../INSTALL.md#optional-modules) that you want.

For `aws-core`, run `brew install uv` first. The [AWS MCP server](aws-agent-toolkit.md) starts with `uvx`, which `uv` provides.

Use `computer-use-macos` instead of the Linux-only `computer-use`. On macOS, `install.sh --with computer-use` stops before its first write. Read [computer use on macOS](modules.md#computer-use-on-macos) first.

Warning: Screenshots, interface text and typed text can reach the model provider. The tools do not ask before each action.

The module needs macOS 14 or later. The installer starts no helper and asks for no grant.

Warning: Setup can replace `pi-computer-use.app`. In terminal UI and RPC modes, Pi can request Accessibility and Screen Recording before any tool call.

The installation and the loading of the extension in Pi were checked on a Mac with version 0.5.1. Not verified on a Mac: grants, input or screenshots.

Warning: The upgrade examples below turn off AWS modules that the kit installed. Include each AWS module you want to keep in `--with`. Keep `aws-core` for the AWS MCP server.

When the profile still has the old MCP adapter, first follow [Review the servers first](modules.md#review-the-servers-first). Then install the module into an existing profile in zsh:

```zsh
./install.sh --upgrade main --shell zsh --with computer-use-macos
```

For OpenKnowledge, install the `okknow` module into an existing profile. Set the origin of your own OpenKnowledge server and the two credential variables in `~/.zshenv` first ([the PATH rule](#the-path-rule)), then start a new shell:

```sh
export OKKNOW_ORIGIN='https://ok.example.com'
export OPENKNOWLEDGE_USERNAME='<user>'
export OPENKNOWLEDGE_PASSWORD='<password>'
```

When the profile still has the old MCP adapter, first follow [Review the servers first](modules.md#review-the-servers-first).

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

Before the first `servr start` over SSH, or for a user who never logged in at the screen of the Mac, choose the file key store:

```sh
servr setup --key-store file
```

The default store on macOS is the login Keychain. Without an unlocked login Keychain, `servr start` exits with code 6 and starts no server. The file store keeps the key in `~/.config/tenant-servr/admin-key` with mode 0600. See [the login](modules.md#local-server).

`artifactr upload` scans each file with Betterleaks 1.9.0 first. Install it by [the scanner section](#scanner-the-betterleaks-binary) before the first upload. Without it, the upload exits with code 5 and stores nothing.

Run `servr start` by hand after each login.
`servr off` also stops the live Walkr server of the same clone. When it cannot prove that the process is that server, it sends no signal and prints the process ID and the next command. By default, the Walkr server also stops by itself after 45 minutes without use.

### Scanner: the Betterleaks binary

The scan hook uses [scripts/scan.sh](../../scripts/scan.sh); see [secret handling](../secret-handling.md#scanner).
The script runs only the Betterleaks binary at the version that it pins.
The scan starts no container and no virtual machine.

Choose one of two routes: the release archive or the Homebrew cask. Route 1 checks the pinned checksum; the cask has no pinned checksum in this kit. Run each step in zsh.

#### Route 1: the release archive

Follow [Install Betterleaks](../secret-handling.md#install-betterleaks) with its macOS differences: the `darwin_arm64` archive, `shasum -a 256 -c` and no check of the extracted binary. Then use these differences in zsh:

- Install the binary into a directory of your own: `mkdir -p "$HOME/.local/bin"`, then `install -m 755 betterleaks "$HOME/.local/bin/betterleaks"`.
- [The PATH rule](#the-path-rule) puts `~/.local/bin` on `PATH`. In a new shell, `command -v betterleaks` must print the path of the binary.

Check the version with `betterleaks version`. The [macOS trial](#trial-with-a-temporary-home-directory) used this route.
The archive supplied Betterleaks 1.9.0. The tree scan passed.
Not verified: macOS Gatekeeper accepts the binary without a prompt.

#### Route 2: the Homebrew cask

1. Install the cask.

   ```sh
   brew install --cask betterleaks/tap/betterleaks@1
   ```

   The cask installs the command `betterleaks-v1`, not `betterleaks`.

2. Name the command for the scan. Add this line to `~/.zshenv` ([the PATH rule](#the-path-rule)):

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

#### Check the scan

Run the scan in the kit:

```sh
cd "$HOME/tenant-pi"
scripts/scan.sh --level fail tree
```

The command must end with exit code 0. Exit code 2 shows a missing binary or another version.
Keep `PATH` or `BETTERLEAKS_BIN` in the zsh that runs Git hooks: [the PATH rule](#the-path-rule) gives them to each zsh.
Not verified: a complete scan-hook run on macOS.
A failure leaves the scan `blocked`; do not skip the hook.

## First start

Start Pi from a terminal. An app that you open from Finder or the Dock does not read the zsh startup files.
If you use the [Tenantext gateway](../../INSTALL.md#first-start), export its URL and key in the zsh that starts Pi.

For the default profile, run `pi`. For another profile, run its named launcher.
In the shell that is already open, use the full launcher path, for example `"$HOME/.local/bin/main"`.

A launcher on `PATH` overrides `PI_CODING_AGENT_DIR`.
For a start without a launcher, such as after `--shell none`, use the Pi executable itself.
Replace `/absolute/path/to/pi` with its path:

```sh
env -u PI_CODING_AGENT_SESSION_DIR PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" /absolute/path/to/pi
```

<!-- edition:full -->
### Claude Code

The kit supports a [Claude Code login in the macOS Keychain](../../packages/tenantext/docs/claude-accounts.md). Use your normal macOS home directory.
<!-- /edition:full -->

### Herdr

In a terminal of the Herdr app, the Herdr skill supports [coordinator handoff](../../packages/tenantext/skills/herdr/SPAWN.md#coordinator-handoff) and the task ledger.
The new coordinator uses the ledger to collect replies to earlier tasks.
A running job in the coordinator's terminal blocks the handoff until the job ends.
Without the app, start the coordinator in a terminal of hc with the labels of a space: see [section 3a of the Herdr skill](../../packages/tenantext/skills/herdr/SPAWN.md#3a-in-a-pane-of-the-herdr-app).

Warning: To proceed sooner, name the job and agree to let it stop when the terminal closes.

<!-- edition:full -->
With the Herdr skill in agy, the kit adds a sandbox rule that lets `hc` reach herdr-core.
On macOS, herdr-core keeps its sockets in its state folder, `<state home>/herdr-core`.
So on macOS the rule opens the whole state folder of herdr-core: `machines.json`, the exec records and the files.
On Linux the rule opens only the runtime folder of herdr-core, which holds the sockets.
<!-- /edition:full -->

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

`git config kit.macHost <ssh host of the Mac>` stores the host for this clone, so that you can leave out `--host`.
The command copies the commit to a new folder under `~/.cache/tenant-pi/ci/` on the Mac and runs the steps there under `caffeinate -i`. It prints the result, the time and the test counts of each step.
Exit code 1 means that a step failed; the line `mac-check: job … is red` names it. Exit code 2 means a wrong commit or another bad input, and nothing ran. Exit code 3 means that no check result came back: the host did not answer, the connection broke, or the host did not confirm the end of the run.
The steps stop at the `timeout-minutes` of the macOS job, or after 60 minutes when the job has none. The command then exits with code 124.
The log is `check.log` in the `--out` folder, or in a new temporary folder that the command names. A passed run removes its folder on the Mac unless you give `--keep`. When only this removal fails, the exit code stays 0, because the code is the proof of the check.

A failed or broken run also keeps its run folder on the Mac. A run folder of the kit holds about 1 GB, one of the app about 8 GB.
When a run folder stays, the last line of the output names it after `run folder kept:`. To remove it, run this command on the Mac with the name from that line.

Warning: Check the folder name before you run the command.

```sh
rm -rf ~/.cache/tenant-pi/ci/<run folder>
```

If `rm` reports a permission error, run `chmod -R u+w` on the folder, then run `rm` again.

### The GitHub macOS jobs before a public push

The same command runs the macOS job of a GitHub workflow for a commit that is not public yet. `--job` selects the job, and `--repo` names the checkout that holds the commit.

The Mac needs Apple silicon, the Xcode command line tools, and `git` and `uv` from Homebrew. The app also needs Xcode. The computer that starts the command needs PyYAML for the app.

| `--job` | Commit | Workflow file at the commit |
| --- | --- | --- |
| `full` | The snapshot of the full edition of the kit | `.github/workflows/checks.yml` |
| `core` | The snapshot of the core edition of the kit | `.github/workflows/checks.yml` |
| `app` | The snapshot of the Herdr app | `.github/workflows/portable-checks.yml` |

```sh
python3 scripts/mac_check.py --job <job> --repo <checkout> --ref <commit>
```

The command runs each `run` step of the macOS job word for word. Stand-ins in the run folder replace the setup actions and the Node, Python and Git of the GitHub image. It stops with exit code 2 at an action, a run default or a condition that it does not know. It does not evaluate a job condition on the repository or the push event.
The output lists the differences to GitHub. For example, the native form of the screenshot test of the app takes the focus of the desktop, so it runs without a window.

### Trial with a temporary home directory

A scratch-home trial on Apple silicon with macOS 27.3 reached the Pi prompt without a login.
The trial used Homebrew Node 24.24.0, Python 3.12.16 and Pi 1.10.0.
It ran `./install.sh` from zsh, not `zsh install.sh`.
Pi installed `fd` and `rg` in the profile. The temporary home had no `~/.pi/agent` directory before or after the trial.

Not verified in this trial: a clean macOS user, a model reply, optional services or desktop control.
The trial did not cover a new Homebrew install, nvm, the Betterleaks cask or the publish check.

### Trial of route 2

A standard user without administrator rights on macOS 27.3 followed [route 2](#route-2-one-user-without-homebrew), the clone of the core edition tag `core/20261220-30f1ec3` and the Pi install in a scratch home. It did so one time in new login shells, and one time with `zsh -c` only.
The user got uv 0.14.0, Python 3.12.16, nvm 0.40.8, Node 24.24.0 and Pi 1.10.0. `scripts/check_runtime.py` reported `match` for each.
After `./install.sh --shell zsh`, each order check of [Run install.sh](#run-installsh) printed `~/.local/bin/pi`. A `zsh -c` with the environment of an SSH command started the kit launcher.
Without the line of `~/.zprofile`, a login shell found `/usr/bin/python3` (Python 3.9.6) and a Node 26 in `/opt/homebrew/bin`.

Not verified in this trial: a real `ssh <host> <command>` into the scratch home, a model reply, and a Mac without the Command Line Tools.

### Observed install

Observed on Apple silicon with the versions below. This was not Gate 6. The trial used the previous macOS desktop package, not the current pin.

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
