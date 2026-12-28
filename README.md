# tenant-pi

tenant-pi is a kit for Pi, a coding agent that runs in the terminal. It adds extensions, skills and optional modules to a Pi profile: a directory of your own that holds the settings, logins and sessions of Pi.

`install.sh` writes a settings template and a models template into that directory. Pi then loads `packages/tenantext` from your clone as a local package. The installer never writes into `~/.pi/agent`, the default directory of Pi, and stores no credential.

## Install

1. Choose [the edition](#editions). Clone the core edition from its repository `tenant-pi-core`. `<account>` is the GitHub account that publishes the kit, as in the address of this page:

   ```sh
   git clone https://github.com/<account>/tenant-pi-core.git ~/tenant-pi && cd ~/tenant-pi
   ```

<!-- edition:full -->
   For the full edition, clone `tenant-pi` of the same account instead:

   ```sh
   git clone https://github.com/<account>/tenant-pi.git ~/tenant-pi && cd ~/tenant-pi
   ```
<!-- /edition:full -->

2. Install Python and Node when they are missing ([the prerequisites](INSTALL.md#prerequisites)). Then, from the clone, [install Pi](INSTALL.md#install-pi).
3. Run the installer. For this example, name the profile `main` and select Bash or zsh. Then start the profile:

   ```sh
   ./install.sh
   "$HOME/.local/bin/main"
   ```

[INSTALL.md](INSTALL.md) has every step: the prerequisites, the clone, `install.sh`, the optional `pi install` lines and the first start.

An agent that installs the kit for a user reads [INSTALL.md](INSTALL.md) and `skills/tenant-pi-install/SKILL.md`, a short question list that points to the install steps.

To update, do [Get the changes](UPDATE.md#get-the-changes) once, from start to end. Do not run `git pull` before it: some cases need steps first.

## Editions

Two editions publish from one source tree:

- **Core edition** (the repository `tenant-pi-core`, tags `core/<yyyymmdd>-<source sha>`): the kit for Pi alone. It leaves out the support of other agent programs and the phone and Chatr parts of `servr`; `scripts/editions/core.txt` lists the files.
- **Full edition** (the repository `tenant-pi` of the same account, tags `portable/<yyyymmdd>-<source sha>`): every kit package, with the parts that the core leaves out.
  The other agent programs are Claude Code and Antigravity CLI (`agy`). <!-- edition:full-line -->

Steps marked "Full edition only" apply only to the full edition.

## Status

This is a portable release candidate.

- Linux is the first target. The offline stages are tested. Not verified: a complete live run on a clean client, with authentication and a model reply.
- No optional module is `ready` in this release. A source pin does not prove that a clean client can use a module. See [the status labels](docs/guides/modules.md#status-labels).
- macOS, Windows, browser-hosted Pi and Pi inside Herdr are not qualified. See [the release checklist](docs/guides/release-checklist.md#platforms-that-are-not-qualified).

## Guides

| Guide | For |
| --- | --- |
| [Install](INSTALL.md) | The install steps with exact commands. Start here. |
| [macOS on Apple silicon](docs/guides/macos.md) | What differs on a Mac: Homebrew arm64, the Betterleaks binary and `PATH`. macOS stays not qualified. |
| [After the install](POST_INSTALL.md) | The commands for each later change: a module, the npm modules, the model, a second profile, the removal. |
| [Update](UPDATE.md) | Pull the changes, refresh installed copies, reload Pi and run the checks. See where the Pi version lives and how to move it. |
| [Troubleshooting](docs/guides/troubleshooting.md) | Each diagnostic and its fix. |
| [Providers](docs/guides/providers.md) | GitHub Copilot, Google AI Ultra and Codex logins, and llama-swap and vLLM as direct providers in `models.json` of the profile. |
| [Modules](docs/guides/modules.md) | Each component: source, credentials, state and status. |
| [Privacy](docs/guides/privacy.md) | What the kit separates, what it never does, what each component reads and sends, what the scanner checks. |
| [Architecture](docs/architecture.md) | The installed environment: terminal, selected Pi profile, runtime modules, state and optional services. Build `docs/architecture.html` with `python3 scripts/architecture_build.py`, then open it from disk. |

For the maintainer of the kit or of a fork:

| Guide | For |
| --- | --- |
| [Pi update checks](docs/pi-update.md) | Detect npm releases, read breaking changes, move the pin and qualify a Pi version in isolation. |
| [Release checklist](docs/guides/release-checklist.md) | The gates and steps of a portable release, also after a pin move. |
| [Full check on another machine](docs/guides/remote-check.md) | Run the full check of a commit on a second Linux over ssh: setup, use, limits and the way back. |
| [Continuous integration](docs/publishing.md#continuous-integration) | GitHub offline checks of the published snapshot. |

## The scripts

| Script | What it is for | Reference |
| --- | --- | --- |
| `install.sh` | Writes the absent templates into the profile of `PI_CODING_AGENT_DIR` and links the skills of the kit. | [INSTALL.md](INSTALL.md#run-installsh) |
| `scripts/check_runtime.py` | Compares the installed Pi, Node and Python with the pins. | [INSTALL.md](INSTALL.md#prerequisites) |
| `scripts/installed_versions.py` | Prints the installed versions of the kit, the Pi runtime and the Herdr app on each of your machines. | [Update](UPDATE.md#check-all-machines) |
| `scripts/pi_update.py` | Detects new Pi releases, qualifies one in isolation, reads its notes and moves the pin. | [Pi update checks](docs/pi-update.md) |
| `scripts/check.py` | Runs the offline checks of the kit. | [Update](UPDATE.md#checks) |
| `scripts/core_test_vm.py` | Tests the downstream Linux stack on an Apple silicon Mac (full edition only). | [Release trial](docs/guides/release-checklist.md#downstream-vm-trial) | <!-- edition:full-line -->
| `scripts/codeql_scan.py` | Scans the publish set of a commit with a local CodeQL bundle before a push. | [Publish steps](docs/guides/release-checklist.md#publish-steps) |
| `scripts/publish_portable.py` | Publishes the reviewed publish set as a portable snapshot branch. | [Publishing](docs/publishing.md) |
| `scripts/doc_check.py` | Checks the links, the JSON examples and the environment names of the published documents. The unit tests run the same check. | [The documentation check](docs/guides/troubleshooting.md#the-documentation-check-fails) |

The Python scripts of the table print their options with `--help`, except `scripts/doc_check.py`.

## Facts about this release

- `config/manifest.json` holds the Pi pin, the accepted Pi range and the source of each module. `scripts/validate.py` checks it offline.
- The core install is `packages/tenantext` and the question extension at an exact version. The models template has no provider: a provider in `models.json` needs a literal base URL.
- Some [optional modules](INSTALL.md#optional-modules), including `servr` and `walkr`, use `install.sh` instead of `pi install`. Nothing is captured until you install a memory module.
- No pi-subagents module exists. Agent fan-out uses the Herdr skill of `packages/tenantext`. The Herdr application is a host tool that the kit does not install.
- The computer-use module for Linux is `computer-use`: agent-sh `computer-use-linux` 0.7.64. See [computer use](docs/guides/modules.md#computer-use).
- The computer-use module for macOS 14 or later is `computer-use-macos`: `@injaneity/pi-computer-use` 0.5.1. Pi can request desktop permissions at startup in terminal UI and RPC modes. Not verified on a Mac: grants, input or screenshots. See [computer use on macOS](docs/guides/modules.md#computer-use-on-macos).
- Pi warns about extension packages that list host-provided modules under `dependencies`. `scripts/patch_extension_peers.mjs` corrects the installed manifests. Run it again after each extension update; [host peer overrides](docs/host-peer-overrides.md) names the packages and the command.

Warning: `.local/` may contain private client state. Its Git ignore rule is not a security or publication control.

## Releases

The published copy is a snapshot mirror: the maintainer updates it with a reviewed snapshot of the kit. It takes no issues.

Each snapshot has a tag, in the form that [Editions](#editions) shows. A tag can have a release entry on the release page of the publication service. The entry holds [the release notes](docs/guides/release-checklist.md#release-notes) of that snapshot: the result of each gate of the release checklist and the open gaps. A tag with no release entry has no release notes.

Removed parts:

- Promptr and slopscore, on 2026-10-21. Their last state is in the tag `kit-legacy/20261021`. Restore with `git checkout kit-legacy/20261021 -- packages/promptr`.
- The profile generator, the private overlay and the candidate lifecycle, on 2026-10-22. Their last state is in the tag `kit-legacy/20261022`.

## Reference documents

- [In-tree packages](docs/packages.md): the packages in `packages/`.
- [Memory modules](docs/memory-modules.md), [host peer overrides](docs/host-peer-overrides.md), [secret handling](docs/secret-handling.md) and [publishing](docs/publishing.md).

The kit uses the MIT license in [LICENSE](LICENSE).
