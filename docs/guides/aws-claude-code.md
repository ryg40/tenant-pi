# Agent Toolkit for AWS in Claude Code

Full edition only. This guide is the Claude Code part of [the Agent Toolkit for AWS guide](aws-agent-toolkit.md).

## What the rows give

| Row | Claude Code, after the yes |
| --- | --- |
| `aws-core` | The plugin `aws-core`: the skills and its hook `secret-safety.py`. The kit server `aws-mcp` replaces the server of the plugin. |
| `aws-agents` | The plugin, with its MCP server `awsknowledge`. |
| `aws-data-analytics` | The plugin. The kit turns off its own server `aws-mcp`. |
| `aws-agents-for-devsecops` | The plugin, with its MCP server `aws-devops-agent`. That server needs a token in `DEVOPS_AGENT_TOKEN`; the kit sets no token. |
| `aws-startup-advisor` | The plugin, with a hook, commands and agents. The kit turns off its own server `aws-mcp`. |
| `aws-emulator` | The plugin `aws-core` carries the skill. Without `aws-core`, the kit links the skill to `~/.claude/skills/aws-emulator`. |

## The Claude Code step

The Claude Code parts of the AWS rows need their own yes: `--claude-aws`, or a yes to the question after the module choice. One yes covers the plugins of all chosen AWS rows. `--yes` does not give it. Without a terminal and without `--claude-aws`, the run changes no AWS part in Claude Code. Other kit steps, for example the kit skill links in `~/.claude/skills`, do not need this yes. Without `~/.claude` or the `claude` command, the run skips the step.

Before you give the yes:

- Name every AWS row that you want to keep in `--with`. The run turns off the other rows of the kit in the Pi profile and uninstalls their kit plugins from Claude Code for your user.
- Check your own MCP servers. A server of yours with the same command as the `aws-mcp` server of a kit plugin goes off too; see step 2 below.
- When the profile still has the old MCP adapter, first follow [Review the servers first](modules.md#review-the-servers-first).

For example, this keeps or adds two rows and turns off the others:

```sh
./install.sh --upgrade <name> --with aws-core,aws-agents --claude-aws
```

After the yes, the run:

1. Adds the folder marketplace `agent-toolkit-for-aws` at the clone, when it is absent.
2. Adds an entry to `deniedMcpServers` in `~/.claude/settings.json` for the `aws-mcp` server of each kit plugin that has one (`aws-core`, `aws-data-analytics`, `aws-startup-advisor`). The entry names the exact command of that server, so Claude Code does not start it. A deny entry matches a server command from any source. So while the row is on, a server of yours with the identical command is off too.
3. Adds the user-scope server `aws-mcp` with `claude mcp add-json --scope user`. It is the kit launcher of Pi, unsigned by default.
4. Installs the plugin of each chosen row with `claude plugin install <row>@agent-toolkit-for-aws --scope user`.
5. Updates a kit plugin whose recorded commit differs from the pin. The run fails when a kit plugin is absent or off the pin after this step.
6. Uninstalls the kit plugin of a row that is off.

The plugins are for your user, not for one Pi profile: each Claude Code session gets them. The plugin files in the clone stay as upstream wrote them, and the hook `secret-safety.py` of `aws-core` stays on. Its matcher `mcp__aws.*` also covers the tools of the kit server.

## The record of the kit

The record `~/.local/share/tenant-pi/kit-aws-claude.json` holds what the kit made: the plugin ids with their scope, the server, the `deniedMcpServers` entries and the `aws-emulator` link. The run uninstalls, updates or removes only a part that the record names, and only while it equals the record. A plugin is the kit's only in the recorded scope. The same plugin in another scope is yours, and it stays.

The record names a part before the kit makes it, and keeps a part until its removal is confirmed. So a run that stops halfway does not forget a kit part. The `deniedMcpServers` entries and the kit server stay until the run confirms the removal of each kit plugin, or its move to the pin. After a failed uninstall or a failed update, they stay, and the next run that succeeds takes them out.

The record files `kit-aws.json` and `kit-aws-claude.json` are trusted data of your user account. The kit cannot tell an entry that equals a recorded one from its own: an entry equal to the recorded one counts as the kit's.

## Your own parts

These parts of your own stay, with one line each. `--adopt-aws` makes them the kit's and moves them to the kit pin:

- A marketplace named `agent-toolkit-for-aws` with another source. With it, the run makes no plugin change.
- An installed AWS plugin from another marketplace, for example `aws-core@claude-plugins-official`.
- An installed plugin of the kit marketplace that the record does not name. Without `--adopt-aws`, the run does not update it and does not uninstall it.
- A user-scope server `aws-mcp` that the record does not name.
- A Pi skills entry for the same plugin folder of another clone.

A `deniedMcpServers` entry that equals a kit entry stays when the row goes off, if it was there before the kit wrote its entry. If you write an equal entry while the record names one, it counts as the kit's, and it goes when the row goes off.

## How the kit writes settings.json

The kit does not write a `~/.claude/settings.json` that is a symlink or that it cannot read. Then the run installs and updates no plugin with an `aws-mcp` server, and the Claude Code step fails with one line.

The kit writes `~/.claude/settings.json` as a whole, with the indent that it found. It writes the file only while the file holds what the kit read. After a change by another program, it reads the file again and applies its edit to the new content. After three changes, the step fails with one line and no write. When the rows go off, the kit takes out its own entries. It also takes out the key `deniedMcpServers` when the kit made the key and it is empty again, and the file when the kit made the file and it is empty again.

## Differences from upstream

Claude Code lists the server as `aws-mcp`, not as `plugin:aws-core:aws-mcp`. The kit server starts the proxy from PyPI (`mcp-proxy-for-aws-cli==1.8.0`), not from the git source of the plugin entry.
