# After the install

This page is for the time after [the install](INSTALL.md). Each task below is one change to the profile directory `<profile>`, or one command in the clone `<clone>`.

The examples use `main` as the [default profile](INSTALL.md#default-commands). Put the name of your profile in place of `main`, in the folder `$HOME/.pi/profiles/main` and in the launcher path `$HOME/.local/bin/main`.

- Do not use plain `pi` in place of the launcher path. `pi` is the launcher of the profile that you set up last with Bash or Zsh, and a kit launcher overrides `PI_CODING_AGENT_DIR`.
- A profile of `--shell none` has no launcher. In place of the launcher path, put `PI_CODING_AGENT_DIR="$HOME/.pi/profiles/<name>"` and then the absolute path of the raw Pi executable.

## Get a new version of the kit

Do [Get the changes](UPDATE.md#get-the-changes) once, from start to end. It covers the cases that need steps before the pull, the pull, a new Pi version, the installed copies with the Walkr skills, and the load in each open Pi session.
In the full edition, it also covers the Claude Code plugins. <!-- edition:full-line -->

## Add or remove an optional module

To add a module, upgrade the same profile. First read what the module needs in [the optional modules](INSTALL.md#optional-modules), which also lists the other commands.

Warning: the upgrade turns off each AWS row of the kit that `--with` leaves out. Name the rows that you want to keep.

When the profile still has the old MCP adapter, first follow [Review the servers first](docs/guides/modules.md#review-the-servers-first).

Name your shell and the modules you use. This example adds Wiki. Then run `/reload` in Pi:

```sh
./install.sh --upgrade <name> --shell bash --with wiki --yes
```

This also refreshes the alias of the profile and makes the profile the default for `pi`.

To remove a module, run `remove` with the same source. For another profile than `main`, change the launcher path as [the top of this page](#after-the-install) says:

```sh
"$HOME/.local/bin/main" remove npm:pi-hermes-memory
```

## Update the npm modules

The first line moves each module without a version, such as a package that you added yourself, to the newest version of the registry. It does not change a module with an exact version, and each npm module of the kit has one. The second line corrects the host-provided peers again; see [host peer overrides](docs/host-peer-overrides.md).

Both lines change only the profile `main`. For another profile, change [the launcher path and the folder](#after-the-install). Run them once for each profile. `--no-approve` keeps the first line out of the packages of a trusted project.

```sh
"$HOME/.local/bin/main" update --extensions --no-approve
PI_CODING_AGENT_DIR="$HOME/.pi/profiles/main" node "$HOME/tenant-pi/scripts/patch_extension_peers.mjs"
```

After a kit update, you do not need the first line for the modules of the kit: the upgrade of [Refresh installed copies](UPDATE.md#refresh-installed-copies) installs the versions of `config/manifest.json`. See [the module versions](UPDATE.md#the-module-versions).

## Change the model or the login

Use `/login`, `/model` and `/scoped-models` inside Pi. Press `Ctrl+S` in `/model` to save a model as the default. Pi writes these choices into `<profile>`; the kit does not read them.

## A template of the kit changed

`install.sh` copies the whole `settings.json` and `models.json` templates only when the files are absent, so a profile keeps the copy of its install. Compare the files by hand, and copy a change that you want. The commands name the folder of `main`: put in the folder of your profile, once for each profile.

Warning: The differences can show credentials. Keep the output private.

```sh
diff "$HOME/tenant-pi/config/settings.example.json" "$HOME/.pi/profiles/main/settings.json"
diff "$HOME/tenant-pi/config/models.example.json" "$HOME/.pi/profiles/main/models.json"
```

An upgrade can still add or change single settings. For example, it adds `"theme": "dark"` when the profile has no `theme` key: the reply colors of the kit, amber headings and violet inline code. A `theme` of your own stays.

## Add a second profile

Before you run the command:

- Choose the name. It selects both `~/.pi/profiles/<name>` and its managed alias. Existing names are refused.
- Choose the shell. A Bash or Zsh install also makes this profile the default for `pi`. Choose `zsh` for Zsh, or `--shell none` to leave the commands alone.

Run this command, or run `./install.sh` and answer its prompts:

```sh
./install.sh --new <name> --shell bash --with none --yes
```

Profiles share the clone, but not login or session files. A memory module can use shared storage.

## Remove the kit

This list removes the kit completely, in the order of the install steps. Skip a step for a path that does not exist. Leave a file or a link of another owner with the same name.

Warning: the profile directory holds the login (`auth.json`), the sessions and the memory of its modules. Step 5 deletes them.

1. **Stop the programs of the kit:** each Pi session, and `servr off`. `servr off` also stops the live Walkr server of this clone, on Linux and on macOS. When it cannot prove that the process is that server, it leaves the process running and prints the process ID and the next command. Stop that process only when its command is `node <clone>/packages/walkr/src/server-entry.js`, with no other argument.
2. **Clean the startup file**, `~/.bashrc` or `~/.zshrc`.
   - Remove each block from a `# >>> tenant-pi` line to its `# <<< tenant-pi` line.
   - Remove the backups that the installer made: `~/.bashrc.backup-*` or `~/.zshrc.backup-*`, and `~/.local/bin/*.backup-*`.
   - When the installer made the startup file and it is empty now, remove it too.
3. **Remove the kit commands in `~/.local/bin`:**
   - The named launcher of each profile and the `pi-core` wrapper, whose second line starts with `# tenant-pi`.
   - The `pi` link to a launcher.
   - The links `herdr-role-set`, `herdr-place`, `servr`, `artifactr`, `walkr`, `walkr-compare`, `walkr-feedback`, `agent_mail.py`, `okknow`, `heliumpublic` and `confluence-kit` that point into `<clone>` or into `~/.local/share/tenant-pi`.
   - In the full edition, or after an update from the full edition or an older core: the Claude Code plugins, marketplaces, status line and launchers of the kit. Do steps 1, 3 and 4 of [Before the pull](UPDATE.md#before-the-pull), and do not pull. When the clone no longer has their files, use the table of [After the pull](UPDATE.md#after-the-pull).
4. **Remove the folder `~/.local/share/tenant-pi`.** It holds the links of `profile-bin`, the input store `cross-session-recall`, the command copy of agent-mail and the skill choices of the Configuratr page (`skills-off.json`).
5. **Remove the profile directory `~/.pi/profiles/<name>` of each profile**, then `~/.pi/profiles` and `~/.pi` when they are empty. To keep a profile without the kit, remove `<clone>/packages/tenantext` from the `packages` list of its `settings.json` instead.
6. **Remove the files of the Walkr setup.**
   - In `~/.codex/skills` and `~/.agents/skills`, remove the unchanged files that `.walkr-setup.json` names, then that manifest. Then remove `~/.codex` and `~/.agents` only when they are empty.
   - Remove the Walkr state `~/.human-review` and the saved Compare and Feedback sessions in `~/.local/.walkr` (or in the folders of `HUMAN_REVIEW_COMPARE_ROOT` and `HUMAN_REVIEW_FEEDBACK_ROOT` when you set them).
   - In the full edition, or after an update from the full edition or an older core: remove the links of the kit in `~/.claude/skills`, each of which points into a `skills` folder of `<clone>/packages`, directly or through another link. The table of [UPDATE.md](UPDATE.md#after-the-pull) gives a command that finds both. Remove the Walkr skills there in the same way. Then remove `~/.claude` only when it is empty.
7. **Remove the state and the caches:** the state of the herdr skill, `~/.local/state/herdr-skill`, the cache of agent-mail, `~/.cache/agent-mail`, and the cache of the operations footer, `~/.cache/claude-pi-footer`.
8. **Remove the files of servr:** the app build `~/.local/share/tenant-servr`, the settings and the login `~/.config/tenant-servr`, the state `~/.local/state/tenant-servr`, and the stored pages of Artifactr, `~/.local/share/tenant-artifactr`.
9. **Remove the settings of the modules that you set up:** `~/.config/okknow` and `~/.config/heliumpublic`. Then remove `~/.config` when it is empty.
   In the full edition with `agy`, run `python3 <clone>/scripts/kit_agy.py remove` too. <!-- edition:full-line -->
10. **Remove the clone `<clone>`.**

The list keeps these on purpose:

- Pi, Node, Python, Git, uv, nvm and Betterleaks, and their PATH lines in your startup files. Other programs can use them.
- `~/.pi/core`, the separate settings and sessions of `pi-core`. It can hold a login of your own. Remove it when you used it only with the kit.
- Your memory: the vault `~/.llm-wiki` and the data on your memory servers.
- The tracker entries of agent-mail.
