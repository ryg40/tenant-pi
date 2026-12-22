# After the install

This page is for the time after [the install](INSTALL.md). Each task below is one change to the profile directory `<profile>`, or one command in the clone `<clone>`. The examples use `main` as the [default profile](INSTALL.md#default-commands). A kit launcher overrides `PI_CODING_AGENT_DIR`. To select another profile, replace `pi` with its launcher name.

## Get a new version of the kit

Start [the update steps](UPDATE.md#get-the-changes) with `git pull` in the clone. [Refresh installed copies](UPDATE.md#refresh-installed-copies), including the Walkr skills. Then type `/reload` in each open Pi session. When the Pi version changed, quit each open Pi session and start it again instead: `/reload` keeps the old Pi version.
In the full edition, the refresh also covers the Claude Code plugins. <!-- edition:full-line -->

## Add or remove an optional module

Run `./install.sh --upgrade <name> --shell bash --with wiki --yes` to add Wiki in the same profile and refresh its alias. Choose the shell and modules you use. Other module commands appear in [the optional modules](INSTALL.md#optional-modules). Then run `/reload`. To remove a module, run `pi remove` with the same source:

```sh
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" pi remove npm:pi-hermes-memory
```

## Update the npm modules

```sh
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" pi update --extensions
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" node "$HOME/tenant-pi/scripts/patch_extension_peers.mjs"
```

The first line moves each module without a version, such as a package that you added yourself, to the newest version of the registry. It does not change a module with an exact version: each npm module of the kit has one. After a kit update, `install.sh --upgrade <name> --with <modules>` installs the versions of `config/manifest.json`; see [the module versions](UPDATE.md#the-module-versions). The second line corrects the host-provided peers again; see [host peer overrides](docs/host-peer-overrides.md).

## Change the model or the login

Use `/login`, `/model` and `/scoped-models` inside Pi. Press `Ctrl+S` in `/model` to save a model as the default. Pi writes these choices into `<profile>`; the kit does not read them.

## A template of the kit changed

`install.sh` copies the whole `settings.json` and `models.json` templates only when the files are absent, so a profile keeps the copy of its install. An upgrade can still add or change single settings. An upgrade adds `"theme": "dark"` when the profile has no `theme` key: the reply colors of the kit, amber headings and violet inline code. A `theme` of your own stays. Compare the files by hand, and copy a change that you want.

Warning: The differences can show credentials. Keep the output private.

```sh
diff "$HOME/tenant-pi/config/settings.example.json" "$HOME/.pi/profiles/main/settings.json"
diff "$HOME/tenant-pi/config/models.example.json" "$HOME/.pi/profiles/main/models.json"
```

## Add a second profile

Run `./install.sh --new <name> --shell bash --with none --yes`, or answer its prompts. Choose `zsh` for Zsh. The name selects both `~/.pi/profiles/<name>` and its managed alias. A Bash or Zsh install also makes this profile the default for `pi`. Use `--shell none` to leave the commands alone. Existing names are refused. Profiles share the clone, but not login or session files. A memory module can use shared storage.

## Remove the kit

This list removes the kit completely, in the order of the install steps. Skip a step for a path that does not exist. A file or a link of another owner with the same name stays.

1. Stop the programs of the kit: each Pi session, and `servr off`. `servr off` also stops the live Walkr server of this clone, on Linux and on macOS. When it cannot prove that the process is that server, it leaves the process running and prints the process ID and the next command. Stop that process only when its command is `node <clone>/packages/walkr/src/server-entry.js`, with no other argument.
2. Remove the kit blocks from the startup file, `~/.bashrc` or `~/.zshrc`: each block from a `# >>> tenant-pi` line to its `# <<< tenant-pi` line. Remove the backups that the installer made: `~/.bashrc.backup-*` or `~/.zshrc.backup-*`, and `~/.local/bin/*.backup-*`. When the installer made the startup file and it is empty now, remove it too.
3. Remove the kit commands in `~/.local/bin`: the named launcher of each profile and the `pi-core` wrapper, whose second line starts with `# tenant-pi`; the `pi` link to a launcher; and the links `herdr-role-set`, `servr`, `artifactr`, `walkr`, `walkr-compare`, `walkr-feedback`, `agent_mail.py`, `okknow`, `heliumpublic` and `confluence-kit` that point into `<clone>` or into `~/.local/share/tenant-pi`.
   In the full edition, or after an update from the full edition or an older core, also remove the Claude Code plugins and marketplaces of the kit that `claude plugin list` and `claude plugin marketplace list` show: `claude plugin uninstall tenantext@tenantext --scope user`, `claude plugin uninstall agent-mail@agent-mail`, `claude plugin marketplace remove tenantext` and `claude plugin marketplace remove agent-mail`. Remove the Claude Code status line and the launchers of Claude Code too: [UPDATE.md](UPDATE.md#from-an-older-core-or-the-full-edition) gives the steps, also for a clone that no longer has their files.
4. Remove the folder `~/.local/share/tenant-pi`. It holds the links of `profile-bin`, the input store `cross-session-recall`, the command copy of agent-mail and the skill choices of the Configuratr page (`skills-off.json`).
5. Remove the profile directory `~/.pi/profiles/<name>` of each profile, then `~/.pi/profiles` and `~/.pi` when they are empty. To keep a profile without the kit, remove `<clone>/packages/tenantext` from the `packages` list of its `settings.json` instead.
6. Remove the files of the Walkr setup. In `~/.codex/skills` and `~/.agents/skills`, remove the unchanged files that `.walkr-setup.json` names, then that manifest. Then remove `~/.codex` and `~/.agents` only when they are empty. Remove the Walkr state `~/.human-review` and the saved Compare and Feedback sessions in `~/.local/.walkr` (or in the folders of `HUMAN_REVIEW_COMPARE_ROOT` and `HUMAN_REVIEW_FEEDBACK_ROOT` when you set them).
   In the full edition, or after an update from the full edition or an older core ([UPDATE.md](UPDATE.md#from-an-older-core-or-the-full-edition)), also remove the links of the kit in `~/.claude/skills`, each of which points into a `skills` folder of `<clone>/packages`, directly or through another link (the table of UPDATE.md gives a command that finds both), and the Walkr skills there in the same way. Then remove `~/.claude` only when it is empty.
7. Remove the state of the herdr skill, `~/.local/state/herdr-skill`, the cache of agent-mail, `~/.cache/agent-mail`, and the cache of the operations footer, `~/.cache/claude-pi-footer`.
8. Remove the files of servr: the app build `~/.local/share/tenant-servr`, the settings and the login `~/.config/tenant-servr`, the state `~/.local/state/tenant-servr`, and the stored pages of Artifactr, `~/.local/share/tenant-artifactr`.
9. Remove the settings of the modules that you set up: `~/.config/okknow` and `~/.config/heliumpublic`. Then remove `~/.config` when it is empty.
   In the full edition with `agy`, run `python3 <clone>/scripts/kit_agy.py remove` too. <!-- edition:full-line -->
10. Remove the clone `<clone>`.

Warning: the profile directory holds the login (`auth.json`), the sessions and the memory of its modules. Removing it deletes them.

The list keeps these on purpose:

- Pi, Node, Python, Git, uv, nvm and Betterleaks, and their PATH lines in your startup files. Other programs can use them.
- `~/.pi/core`, the separate settings and sessions of `pi-core`. It can hold a login of your own. Remove it when you used it only with the kit.
- Your memory: the vault `~/.llm-wiki` and the data on your memory servers.
- The tracker entries of agent-mail.
