# Claude Code

Full edition only. This guide is the Claude Code part of [the module guide](modules.md): the Claude Code form of the kit and the Claude Code plugin of `computer-use`.

## The Claude Code form of the kit

The Pi profile is the reference. The Claude Code form of the kit carries each component that has a Claude Code form, and nothing else.

| Component | Claude Code form | Source of the form |
| --- | --- | --- |
| `tenantext` | The `SessionStart` and `SubagentStart` hooks of the plain language rules, `/plain`, and the panel above the prompt: the handoff row of a coordinator, the watch row of the herdr skill and the effort switch (alt+e). In a terminal of herdr-core, the hooks of [the session record](../../packages/tenantext/docs/claude-code.md#session-record) | The `tenantext` plugin. The keys of the panel: the opt-in installer `install-statusline.mjs apply`; see [Claude Code panel](../../packages/tenantext/docs/claude-code.md#claude-code-panel) |
| `ops-footer`, `context-meter`, `codex-accounts`, `copilot-usage`, `anthropic-usage` | The `ops-footer` status line `packages/tenantext/claude-code/scripts/statusline-pi-footer.mjs` | Opt-in installer `node packages/tenantext/claude-code/install-statusline.mjs apply`; see [Claude Code status line](../../packages/tenantext/docs/claude-code.md#claude-code-status-line) |
| `herdr` | The skill, `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator` and `/tenantext:free-review` | The skill: a link of `install.sh`, or the plugin. The commands: the plugin; without the plugin, the installer of the skill links `/spawn_agent`, `/handoff_coordinator` and `/free-review`. See [the commands of the herdr skill](../herdr-setup.md#the-commands-of-the-herdr-skill) |
| `coordinator-skills`, `knowledge-skills`, `tracker-site` | The skills | The links of `install.sh`, or the plugin |
| `okknow` | The skill; the MCP server is a step of the user | The link of `install.sh --with okknow` |
| `servr`, `artifactr` | The skills `servr` and `artifactr` | The links of `install.sh --with servr` |
| `heliumpublic` | The skill `heliumpublic` | The link of `install.sh --with heliumpublic` |
| `confluence` | The skill `confluence` | The link of `install.sh --with confluence` |
| `agent-mail` | The skill `agent-mail`, and the `SessionStart` and `UserPromptSubmit` hooks of the mail check | The skill: the link of `install.sh --with agent-mail`. The hooks: the plugin `agent-mail@agent-mail` that the same run installs from the folder marketplace `packages/agent-mail` |
| `walkr` | The skills `walkr`, `walkr-compare`, `walkr-feedback`, `walkr-wayfinder` and `walkr-grill-me` | The files that the Walkr setup of `install.sh --with walkr` writes; they are not links |
| `agentcore` | The plugin `packages/agentcore-claude` | `claude --plugin-dir`; see [in-tree packages](../packages.md) |
| `computer-use` | The plugin of the package | [The Claude Code plugin](#the-computer-use-plugin) |
| `aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor` | The upstream plugin of the row, with its skills, MCP servers and hooks. The kit server `aws-mcp` replaces the `aws-mcp` servers of the plugins | `install.sh --claude-aws`: a folder marketplace at the kit clone; see [the Claude Code AWS plugins](aws-agent-toolkit.md#claude-code) |
| `aws-emulator` | The skill; with `aws-core`, the plugin carries it | The link `~/.claude/skills/aws-emulator` of `install.sh --claude-aws` |

The skill links of `install.sh` are the default form of the kit skills. A pull of the kit updates them at once.
The `tenantext` plugin is for the `SessionStart` and `SubagentStart` hooks, `/plain`, `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator`, `/tenantext:free-review` and the panel.
When you have the links, skip the skill build of the plugin: with both forms, Claude Code lists each skill twice, as `<name>` and as `tenantext:<name>`.
The plugin skills are for a host that does not keep the kit clone, because the links point into the clone.
[The package README](../../packages/tenantext/docs/claude-code.md) gives the build and the install of the plugin.

The Claude Code form has these gaps today:

- The plain language rules do not reach a session with `--bare`, a session in which the `tenantext` plugin is disabled, or the built-in `web-fetch` subagent.
- The `ops-footer` status line for Claude Code and the keys of the panel are standalone and opt-in (`install-statusline.mjs`), not installed by `install.sh` or the plugin.
- `agentcore` is not in the marketplace file. Its plugin `packages/agentcore-claude` loads in place with `claude --plugin-dir`.
- The memory chain `packages/memory-chain` is the Pi module `memory-search`; its Claude Code plugin is not part of the module. The plugin loads in place with `claude --plugin-dir`. Its on-demand search has a Pi form (the tool `memory_find`, which calls the native store tools of OpenViking and Hermes and reads the personal wiki `~/.llm-wiki` itself, with `wiki_recall` and its layered vault only as the fallback, and the skill `memory-search`) and a Claude Code form (the command `scripts/search.mjs` and the plugin skill `memory-search`); see [in-tree packages](../packages.md#memory-chain-packagesmemory-chain).

The other components have no Claude Code form in the kit:

- Claude Code has its own model selection, MCP client and question tool: `model-routing`, `mcp-codemode` and `questions`.
- `doctor`, `resources` and `herdr-watch` act on the Pi profile or on Pi sessions.
- `hermes`, `wiki` and `openviking` are Pi packages. The kit has no Claude Code form of them.
- `agy` is the form of the kit for Antigravity CLI; see [the agy guide](agy.md).

## The computer-use plugin

Claude Code uses the same package as a plugin, `computer-use-linux@computer-use-linux`. When `~/.claude` exists and the `claude` command is on `PATH`, `install.sh --with computer-use` offers the plugin after a separate yes:

- `--claude-plugin` on the command line is that yes. `--yes` does not give it.
- In a terminal without `--claude-plugin`, the installer asks one question before it changes the profile.
- Without a terminal and without `--claude-plugin`, the installer prints one line and installs no plugin.

With the yes, the installer runs the two commands of the README of the package:

```sh
claude plugin marketplace add agent-sh/computer-use-linux
claude plugin install computer-use-linux@computer-use-linux
```

When the marketplace exists from an earlier run, the add can fail. The installer then continues with the plugin install when `claude plugin marketplace list` names the marketplace.

Then it reads the plugin version from `claude plugin list --json` and compares it with the kit pin. It prints a difference; it does not hide one. A failed plugin step ends the installer with exit 1 after the profile and the alias are in place.

The kit does not pin the plugin version. Decision of this release:

- The marketplace gives its newest release, so a later install or update can give a version after the kit pin. The installer reports that difference.
- The plugin launcher downloads the release binaries of its own version into `~/.cache/computer-use-linux/plugin/` at the first start. It needs `curl` or `wget`.
- To run the binary of the kit pin from the plugin, set `COMPUTER_USE_LINUX_BIN`. Its value is the absolute path of that binary.
  - Set it in the environment that starts Claude Code. The plugin launcher then starts that binary and downloads nothing (source reading of the launcher of version 0.7.24).
  - The binary of a Pi profile is `<profile>/npm/node_modules/@agent-sh/computer-use-linux/npm/bin/computer-use-linux-linux-<arch>`. `<arch>` is `x64` or `arm64`.
  - The skill text of the plugin still comes from the plugin version.
  - The Pi extension reads the same variable first. Pi panes started from that environment use the same binary.
- Not verified: a marketplace source fixed to a release tag. The kit does not use one.

Start a new Claude Code session after the install. Each new session then has the desktop tools.
