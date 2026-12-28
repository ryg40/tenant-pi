---
name: tenant-pi-install
description: Guide an agent through installing the tenant-pi kit into a Pi profile directory of the user. Use when a user asks to set up or install a Pi profile with the kit, update the kit to a new release, add an optional module, or add a provider such as GitHub Copilot, Codex, llama-swap or vLLM. Ask questions and follow INSTALL.md; use POST_INSTALL.md after the install.
---

# Install the tenant-pi kit into a Pi profile

Read [INSTALL.md](../../INSTALL.md) first. It holds the order, the commands and the checks. This is a question list, not a second install flow.

Use your question tool, or plain text during bootstrap. Offer two to four concrete options, with the recommended option first. Ask before each change to the machine: an install, a new directory, a link. Name credentials by environment variable, never by value. Never write into `~/.pi/agent`.

## Questions

- "Which Node do you want Pi to use?" Ask when several installs exist. Follow [the prerequisites](../../INSTALL.md#prerequisites).
- "Install Pi globally with this Node, or under your own npm prefix?" Follow [the prerequisites](../../INSTALL.md#prerequisites).
- "Which remote do you want to clone from?" Ask only when unclear. Follow [the clone](../../INSTALL.md#clone).
- "Upgrade an existing profile, or create a new alternate profile?" List the directories in `~/.pi/profiles` for an upgrade.
- "Which existing name?" or "What new name?" The name selects `~/.pi/profiles/<name>` and its alias. An inherited directory is only a suggestion. Follow [install.sh](../../INSTALL.md#run-installsh).
- "Configure Bash, Zsh, or neither?" Show the alias, launcher and startup file before approval. Zsh respects `ZDOTDIR`. Ask separately before replacing a conflicting alias, function or command; `--yes` alone does not approve it.
- "Link the skills of the kit into Claude Code?" `install.sh` links them when `~/.claude` exists. If `claude` is also on `PATH`, explain the `tenantext` plugin and the [telemetry defaults](../../INSTALL.md#claude-code) before approval. To restore telemetry and error reports, remove `DISABLE_TELEMETRY` and `DISABLE_ERROR_REPORTING` from `env` in `~/.claude/settings.json`. <!-- edition:full-line -->
- "Which optional modules do you want?" Ask about memory storage and recall before a memory module, and about desktop control before `computer-use` or `computer-use-macos`. Offer `computer-use` on Linux only and `computer-use-macos` on macOS 14 or later. Before a Mac desktop install, read [computer use on macOS](../../docs/guides/modules.md#computer-use-on-macos). Explain that setup can replace the helper app. Pi can request grants at startup in terminal UI and RPC modes. Explain browser JavaScript and the lack of per-action confirmation. Screen content and typed text can reach the model provider. Not verified on a Mac: grants, input and screenshots. For `okknow`, ask for the origin of the OpenKnowledge server of the user and pass it as `OKKNOW_ORIGIN`; never ask for or write the two credential variables. Explain that `all` includes `mcp-codemode`. Every upgrade converts an installed adapter to native MCP. Follow [the optional modules](../../INSTALL.md#optional-modules).
- "Install the Commandr dry run?" Offer it for Herdr app questions. Explain that only manual commands store questions, and that no model gets them unless the user sets its address. Select `commandr` with the other modules. Check the install with `commandr doctor`. See [Commandr](../../docs/guides/modules.md#commandr).
- "Install the Claude Code plugin of `computer-use` too?" Ask only after a yes to `computer-use` and when `~/.claude` exists. A yes is `--claude-plugin`; `--yes` does not give it. Report the plugin version line of the installer. Follow [the Claude Code plugin](../../docs/guides/modules.md#claude-code-plugin). <!-- edition:full-line -->
- "Turn DUMMIES on for Pi?" All Pi profiles of the user share the switch; the autostart block goes into this profile. A yes is `--dummies`; `--yes` does not give it. Follow [DUMMIES](../../docs/guides/modules.md#dummies).
- "Native provider, the Tenantext gateway, or a direct provider?" "How will the key reach the Pi process?" Follow [the first start](../../INSTALL.md#first-start).

Use `--upgrade` or `--new`, `--shell`, `--with`, `--runtime`, `--yes` and `--dummies` for non-interactive runs. `--with all` omits `computer-use-macos`, `memory-search`, `agent-mail`, `commandr`, `confluence` and the AWS rows.
In the full edition, add `--claude-plugin` for the Claude Code plugin of `computer-use`, and `--with all` also omits `agy`. <!-- edition:full-line -->
On Linux, `--with all` and `--with computer-use` approve desktop control. On macOS, name `computer-use-macos` in `--with` only after explicit approval. Review proposed settings changes; preserve legacy package filters. Use [the macOS replacement steps](../../UPDATE.md#replace-the-macos-desktop-package) instead of a direct `pi install` for that module. An upgrade keeps the directory and adds missing files. Shell setup follows profile success and backs up the startup file before replacing its managed block.

Record each check that did not run as "not run". End with the profile name, path, alias, startup file and command to load the alias.

For a new kit release, follow [UPDATE.md](../../UPDATE.md). For later changes, follow [POST_INSTALL.md](../../POST_INSTALL.md).
