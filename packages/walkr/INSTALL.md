# Install Walkr

Walkr is a local tool with two modes: Compare (2 to 4 prepared options side by side) and Feedback (component previews, decision trees, and grill-me sessions with expandable options). Core, Double, Coinflip, Trainer, the shared GUI and hosted mode are retired since 2026-11-23; the release tag `portable/20261122-548259a` is the last release with their code.

This page installs Walkr from a clone of this repository. The [question list](skills/walkr-install/SKILL.md) is for an agent that installs Walkr for a user.

Words used below:

- `<clone>`: the directory of this repository, for example `~/walkr`.
- `<bin>`: the directory for the command links. The default is `~/.local/bin`.

## Prerequisites

- Node.js 20.19.0 or newer. The `engines` field of `package.json` holds the minimum.
- Node.js 24 and npm, only for `walkr build`: the build of the optional app page. The server does not need them. Without them the install goes on and the classic page stays.
- Git, any current version.
- A browser on the same computer.
- Linux or macOS. Windows is not supported.

Check the version:

```sh
node --version
```

Run `install.sh`, or follow [the manual steps](#manual-install).

## Clone

Walkr is the package `packages/walkr` of the tenant-pi kit. Clone the kit, then go to the package. `<kit clone>` is the directory of your kit clone:

```sh
cd <kit clone>/packages/walkr
```

`install.sh --with walkr` of the kit links the commands and installs the skills for you; see the module guide of the kit, `docs/guides/modules.md`, section walkr. The steps below are the install of Walkr by itself.

Keep the clone in its place. The command links point into it.

## Run install.sh

```sh
./install.sh
```

The script does these steps, in this order:

1. It checks Node.js. It stops when Node.js is too old.
2. It links three commands into `<bin>`: `walkr`, `walkr-compare` and `walkr-feedback`.
3. It removes a link of this clone for a retired command (`walkr-core`, `walkr-double`, `walkr-coinflip`, `walkr-trainer`). A file or a link of another owner with such a name stays.
4. It installs the Walkr agent skills with `walkr setup`.
5. It builds the app page with `walkr build --if-needed`. This step is optional; see [The app page](#the-app-page-optional).

The script asks where the skills go, then asks for approval. It never uses `sudo`. It writes only into your home directory, `<bin>` and the clone. It stops before the first write when a link name is occupied by another target.

### Options

| Option | Effect |
| --- | --- |
| `--bin-dir <dir>` | Link the commands into `<dir>` in place of `~/.local/bin`. |
| `--project <dir>` | Install the skills into the project `<dir>`. The directory must be inside your home directory or inside the clone. |
| `--global` | Install the skills for your user. See [Where the skills go](#where-the-skills-go). |
| `--skip-setup` | Link the commands only. Install no skills. |
| `--skip-build` | Do not build the app page. The classic page stays. |
| `--dry-run` | Print each action. Change nothing. |
| `--uninstall` | Remove the command links that the script made. See [Uninstall](#uninstall). |
| `--yes` | Do not ask. Without `--project` or `--global`, the skills go into the current directory. |
| `--help` | Show the options. |

Without a terminal, give `--yes` and one of `--project`, `--global` or `--skip-setup`.

The script refuses a home, clone, bin or project path that contains a newline or another control character. This includes a path that gets such a character through a symbolic link.

Examples:

```sh
./install.sh --dry-run --global
./install.sh --global --yes
./install.sh --project ~/code/my-site --bin-dir ~/bin
```

### Where the skills go

`walkr setup` installs five skills: `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me`. It removes the skills and the Pi prompts of the retired modes that an earlier setup wrote and that are unchanged; see [Commands and skills](docs/modes.md#conflicts-and-updates).

- Project: `<project>/.agents/skills`, Pi prompt aliases in `<project>/.pi/prompts`, and a short block in `<project>/AGENTS.md`.
- Global: `~/.codex/skills` and `~/.agents/skills`. Global setup installs no Pi prompt aliases.
- Claude Code: `<project>/.claude/skills`, or `~/.claude/skills` with `--global`. In a clone of the tenant-pi kit, setup writes them only when the kit edition has Claude Code. <!-- edition:full-line -->

Setup stops with a conflict message when a target file is a link or was changed by hand. It changes no file in that case. Setup also stops if a same-name skill folder holds other files. Only you decide whether to move that folder outside the skill roots before running setup again.

### The app page (optional)

`install.sh` runs `walkr build --if-needed` as its last step. The command finds Node.js 24 by its own list (`WALKR_NODE`, the `node` on `PATH`, nvm, fnm, volta, asdf and Homebrew `node@24`), so it reads no shell startup file. It runs `npm ci` in `app/` only when the installed dependencies do not match the lock, and writes the build to `app/build/`. `--if-needed` does nothing when the current build matches the source.

The step never fails the install:

| Result of `walkr build` | What the installer does |
| --- | --- |
| Exit 0 | Prints the build folder, or `up to date`. |
| Exit 4: no Node.js 24 or no npm | Prints one line that ends with `keeping the classic page`. |
| Another exit | Prints the output of the build and a warning. |

In each case the server serves the classic page until the switch is on and a valid build exists. To build again later, run:

```sh
walkr build
```

The build alone does not change the page. The switch of the app page and the fallback to the classic page are in [The app page](docs/compare.md#the-app-page-optional).

## First comparison

Make sure that `<bin>` is on `PATH`. In an agent with the skills, ask for a comparison, or type `/walkr compare cfn options`.
The agent prepares the options and gives you the private URL of the page. `walkr-compare --help` lists the commands; [Compare](docs/compare.md) explains the page and the request format.

## Uninstall

```sh
./install.sh --uninstall
```

Give the same `--bin-dir` as for the install. The script removes each link in `<bin>` that points into this clone. It keeps every other file in `<bin>`.

The script does not remove the skills. Remove only unchanged files that Walkr setup wrote in [Where the skills go](#where-the-skills-go):

- the `SKILL.md` recorded in `.walkr-setup.json` for `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me`; keep any user-owned folder and its contents,
- the `.walkr-setup.json` file in each skill folder root of [Where the skills go](#where-the-skills-go) and in `.pi`,
- the files `walkr.md`, `walkr-compare.md`, `walkr-feedback.md`, `walkr-wayfinder.md` and `walkr-grill-me.md` in `.pi/prompts` of a project,
- the block between `<!-- walkr:start -->` and `<!-- walkr:end -->` in `AGENTS.md` of a project.

Then delete the clone.

## Manual install

Use these steps when `install.sh` cannot run.

```sh
cd ~/walkr
ln -s "$PWD/src/cli.js" ~/.local/bin/walkr
ln -s "$PWD/src/walkr-compare.js" ~/.local/bin/walkr-compare
ln -s "$PWD/src/walkr-feedback.js" ~/.local/bin/walkr-feedback
node src/cli.js setup --global
node src/cli.js build --if-needed   # optional: the app page, needs Node.js 24
```

## Troubleshooting

### Node.js is too old

`install.sh` prints `Node.js 20.19.0 or newer is required`. Install a newer Node.js, for example with your version manager. Then run `install.sh` again.

### `walkr: command not found`

`<bin>` is not on `PATH`. The installer prints a warning in that case. Add the line to your shell startup file, for example `~/.bashrc`. On macOS, use `~/.zshenv`, because each zsh reads it, also `zsh -c` and `ssh <host> <command>`:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

Open a new shell, then run `walkr --help`.

### A link name is already in use

The installer stops with `exists and is not a link to this clone`. Another program uses the name, or an old clone has the link. Move the file away, or choose another directory with `--bin-dir`.

### The port is in use

Walkr chooses a free port by default. You can set a fixed port with `HUMAN_REVIEW_PORT`. When another program uses that port, the server prints `could not listen on port` and stops. Choose another port:

```sh
HUMAN_REVIEW_PORT=4802 walkr-compare open
```

### Setup reports a conflict

A skill file exists and differs from the Walkr copy, or it is a link. Setup changes nothing in that case. Move the named file away, then run `install.sh` again.
