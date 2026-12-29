# Claude Code plugin

Full edition only. This page is the Claude Code part of [the tenantext package](../README.md): its plugin, the `tenant-claude` permission profile, the panel above the prompt, the reply colors and the status line.

`claude-code/` holds a Claude Code plugin. It applies the same rule block and ships `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator`, `/tenantext:free-review`, `/tenantext:carried-goal` and [the panel above the prompt](#claude-code-panel). After a build, it also carries the skills that `config/manifest.json` of the kit declares for this package. Claude Code has no per-turn system prompt hook, so the delivery of the rules differs:

| Pi extension | Claude Code plugin |
| --- | --- |
| Rules in their own section of the system prompt on every turn | Rules injected as additional context by a `SessionStart` hook: at startup and again after resume, `/clear`, compaction and a fork, so they survive context loss. A `SubagentStart` hook injects them in each subagent |
| `/tenantext on`, `off`, `save` | `/plain on`, `/plain off` set the default. Rules already in the current context stay until `/clear` |
| `/tenantext context` | Built-in `/context` and `/cost` |
| Startup guard | None. Claude Code exposes no hook before a provider request. It sends nothing before the first prompt on its own |
| `tenantext/settings.json` in the profile's Pi agent directory | `~/.claude/tenantext/settings.json` plus `last-injection.json` |

The rules do not reach these places:

- A session with `--bare`: Claude Code then skips the hooks of installed plugins.
- A session in which the plugin is disabled.
- The built-in `web-fetch` subagent: Claude Code runs only `SubagentStart` hooks from managed settings for it.

The marketplace manifest is `packages/tenantext/.claude-plugin/marketplace.json` from the kit root.
Its plugin source is the sibling `claude-code/` directory inside this package.

The skill links that the kit `install.sh` writes into `~/.claude/skills` are the default form of these skills in Claude Code.
The plugin is for the `SessionStart` and `SubagentStart` hooks, the full edition's `Stop` reminder, `/plain`, `/bash-mode`, `/claude-mode`, `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator`, `/tenantext:free-review`, the carried goal and the panel.
When you have the links, skip the skill build: with both forms, Claude Code lists each skill twice, as `<name>` and as `tenantext:<name>`.
The plugin skills are for a host that does not keep the kit clone, because the links point into the clone.

The skills under `claude-code/skills/` are generated and Git ignores them.
A remote marketplace clone or published snapshot has no skills until the build runs in the clone, because Git excludes the generated directory.
To build them from `packages/tenantext/skills/`, run with Python 3 from the kit root:

```sh
python3 packages/tenantext/claude-code/build-skills.py
```

The script reads the skill list from `config/manifest.json` of the kit.
It copies each declared skill to a flat folder `skills/<name>/`, preserves file modes, and omits `install.sh`, `tests/`, `__pycache__/` and `*.pyc`.
It copies the shared report reader and reminder into `dummies/scripts/`. Without a build, the cached Stop hook finds them through the kit link `~/.claude/skills/dummies`.
It adds the `tracker` package to the copy of `tracker-site`: the skill runs that package, and the plugin cache of Claude Code holds only the plugin directory.
It copies `LICENSE` and `licenses/` of this package beside the skill folders, so a cached copy of the plugin has the licence texts.
The links in the `CREDITS.md` files of the skills resolve in the in-place form, where Claude Code reads the plugin from `claude-code/` of the clone.
In a cached copy, the links do not resolve; the texts are in `skills/LICENSE` and `skills/licenses/` of the plugin.
An optional directory argument selects another output directory.
The script refuses unexpected destination entries and links before writing any files.
It can replace files at generated output paths, but it deletes nothing.

When `~/.claude` exists and the `claude` command is on `PATH`, the kit `install.sh` installs the plugin for your user.
It adds the marketplace from the clone when it is absent, and it installs the plugin when it is absent.
For an installed plugin, it runs the two update commands below.
To install the plugin for your user without the installer, run from the kit root:

```sh
claude plugin marketplace add ./packages/tenantext
claude plugin install tenantext@tenantext --scope user
```

Claude Code can keep a copy of the plugin directory in its plugin cache, in a folder of the plugin version.
To update the plugin, pull the kit, run the build again if you use the plugin skills, then run `install.sh --upgrade <name>`, or:

```sh
claude plugin marketplace update tenantext
claude plugin update tenantext@tenantext --scope user
```

Start a new Claude Code session after an install or an update.
A change of the plugin contents raises `version` in `claude-code/.claude-plugin/plugin.json`.

`claude plugin validate` passes for the plugin directory and for the marketplace file (observed with Claude Code 2.1.334).
A `claude --plugin-dir packages/tenantext/claude-code` launch from a checkout loads the plugin (observed with Claude Code 2.1.334, see [the Claude Code panel](#claude-code-panel)).
That launch writes `claude-code/tsconfig.json` and `claude-code/.claude-plugin/types/`; Git and `scripts/publish_check.py` ignore both.
In a temporary configuration, Claude Code 2.1.353 installed the plugin from the folder marketplace and updated its cache to match `claude-code/`.
The package tests cover rule-block consistency and hook behavior, not that installation path.

Commands:

| Command | Effect |
| --- | --- |
| `/plain` | Status: default, block size, last hook run of a main session, settings path |
| `/plain on`, `/plain off` | Default for new sessions and subagents, and for the next resume, `/clear`, compaction or fork |
| `/plain rules` | Print the rule block |
| `/plain help` | Command table |
| `/claude-mode [status\|default\|auto\|yolo\|reset\|help]` | User-only selection for future `tenant-claude` launches; no change to the active conversation |
| `/bash-mode [status\|on\|off\|help]` | User-only switch of this session; see [bash-mode](../README.md#bash-mode). Claude Code may list it as `/tenantext:bash-mode` |

`/plain` is a slash command backed by a script, so Claude Code sends its output through the model once. The command tells the model to print it verbatim.

## Session record

In a terminal of herdr-core, the plugin tells `hc` which Claude Code session runs there. A chat page needs this to send a text to the right session. Without the record, the chat of Pi Roam can only be read.

`hc get <address> --json` shows the record as `records.desktop-chat`:

| Field | Content |
| --- | --- |
| `app` | `claude-code` |
| `title` | The session ID |
| `msg` | The path of the session file |

The ID and the path belong to this computer. The hook sends no request. Each program that can use `hc` on this computer can read the record.
The chat page of Pi Roam reads it, and so does the chat of the Herdr app.

The hook `session-record.py` writes the record at a start, a resume, `/clear` and a compaction, and clears it at the end of the session. A subagent and a `claude -p` run write nothing.
After the plugin update, a new session gets the record. A session that already runs keeps its old hooks, also after `/clear`. Type `/reload-plugins` and then `/clear` in it, or start a new session. `/reload-plugins` alone writes no record, and `/clear` starts an empty conversation.

The hook needs `python3`. Without it, there is no record and no error message. The hook prints nothing and stops waiting after 2 seconds.
When it cannot find out whether an older record is still right, it clears the record. The chat then sends nothing until the next of these events.
The Herdr app can bring its own hook for the same record. Both can stay: they take turns and write the same record.

Pi and `agy` do not get this hook:

- Pi: an extension of the chat writes the same record.
- `agy`: the chat of Pi Roam reads only sessions of Pi and Claude Code, so nothing would use the record.

## Tenant Claude permission profile

`tenant-claude` selects a permission mode separately from ordinary `claude` and Herdr launches.
It uses the existing Claude login, integrations and permission rules. It writes no global Claude setting.
The fresh selection is Default, even when global `permissions.defaultMode` is `auto`.

| Selection | Launch flag | Behavior |
| --- | --- | --- |
| Default (`default`) | `--permission-mode default` | Normal permission prompts, subject to existing allow and deny rules; Claude labels this Manual |
| Auto (`auto`) | `--permission-mode auto` | Claude's classifier reviews actions; this is not YOLO |
| YOLO (`yolo`) | `--permission-mode bypassPermissions` | Bypasses routine permission checks; Claude's remaining protections still apply |

Default retains existing allow and deny rules. Already allowed tools may run without another prompt.

Warning: YOLO can run unintended actions without routine permission checks. Use an isolated environment.

The shell and slash command share `permission-profile.json` under `~/.claude/tenantext/`.
They reuse `TENANTEXT_CLAUDE_DIR`, or `CLAUDE_CONFIG_DIR/tenantext` when that override is set, as the existing plugin does.
Directory overrides must be absolute and match in both environments. Pi's `PI_CODING_AGENT_DIR` does not select this state.
The file holds only a version and a mode. Its location does not depend on the plugin cache or worktree.
A malformed file stops a launch; `mode reset` or `mode default` repairs a regular file with Default.
A linked state file is refused rather than replaced.

Install the launcher separately, from the kit root:

```sh
node packages/tenantext/claude-code/install-launcher.mjs
```

This opt-in action links `~/.local/bin/tenant-claude` to this checkout. It selects no mode and starts no session.
The main `install.sh` does not install it. The installer leaves every unrelated file, directory or link unchanged and reports a conflict.
Keep this checkout in place and add `~/.local/bin` to `PATH` yourself if needed.
The launcher requires Node 24 on Linux or macOS and an independently installed `claude` on `PATH`.
The plugin must also be installed for the slash command; use `/tenantext:claude-mode` if Claude lists its namespaced name.

| Action | Shell | Claude slash command |
| --- | --- | --- |
| Show the saved selection | `tenant-claude` or `tenant-claude mode status` | `/claude-mode` |
| Select normal prompts | `tenant-claude mode default` | `/claude-mode default` |
| Select classifier review | `tenant-claude mode auto` | `/claude-mode auto` |
| Explicitly select bypass | `tenant-claude mode yolo` | `/claude-mode yolo` |
| Save Default again | `tenant-claude mode reset` | `/claude-mode reset` |
| Start a new session | `tenant-claude launch --model MODEL` | None; exit and launch from the shell |

Selection and launch are separate actions. An empty selection command only shows status.
Actions use the exact lowercase names in the table. YOLO selection and launch both print a warning.
The slash command is user-invoked only and keeps normal tool approval. Its response passes through Claude's model.
It validates the action before calling the shared controller; it never interpolates raw arguments into a shell preprocessing command.

A saved selection does not change the active conversation. Use Claude's native Shift+Tab mode control and check its mode indicator.
Use `/config` for Claude's own configuration controls; those settings are separate from this saved selection.
The launcher requests a mode; it does not verify the active runtime mode.
Managed `disableAutoMode` and `disableBypassPermissionsMode`, availability restrictions, native confirmations and root refusal remain authoritative.
Unavailable Auto can fall back to Manual. The wrapper never retries with bypass or suppresses a native refusal.
Claude itself may save settings during normal use, including its native bypass acceptance; the controller never writes those settings.

`launch` forwards ordinary arguments without a shell, preserving their order, bytes, empty values, working directory and exit status.
It refuses permission flags, permission-tool rules, prompt delegation, `--settings` and `--setting-sources`.
It also refuses resume/continue and remote-session routing flags, because an attached conversation can keep its own mode.
Known native subcommands from Claude Code 2.1.322 are refused before loading the selection or printing a launch banner:
`agents`, `attach`, `auth`, `auto-mode`, `doctor`, `gateway`, `import`, `install`, `logs`, `mcp`, `plugin`, `plugins`, `purge`,
`respawn`, `rm`, `setup-token`, `stop`, `kill`, `ultrareview`, `update`, and `upgrade`.
This wrapper starts new sessions; it is not an administration proxy.

Use separate short flags (`-p`, not combined or attached short forms), or full long flags.
Single-dash arguments with attached content are refused, including `'- list item'` and `'-1 degree'`, even as prompt values.
Reserved tokens remain refused after `--`, because a preceding value-taking option could consume that delimiter.
The conservative checks also reject exact reserved tokens, including command words such as `attach`, used as prompts or option values.
Ordinary sentences such as `explain attach and logs` still pass unchanged unless an argument matches a guard.
For custom permission settings, existing sessions, Claude administration or refused prompt values, use ordinary `claude` instead.
The command list needs review when Claude updates. Unknown future native subcommands are not covered.

The flag choices follow the official [CLI reference](https://code.claude.com/docs/en/cli-reference) and
[permission modes](https://code.claude.com/docs/en/permission-modes).
[Permission policy](https://code.claude.com/docs/en/permissions) defines the managed restrictions.
[Invocation controls](https://code.claude.com/docs/en/skills#control-who-invokes-a-skill) define the command's user-only flag.
Offline tests use scratch homes and a stub executable. They check shared state, failures, argument delivery and installer conflicts.
Not verified: a live slash invocation, classifier behavior, native bypass acceptance, or policy enforcement in a real session.

## Claude Code panel

The plugin also holds a mod of Claude Code: the module `claude-code/hooks/panel.tsx`, named under `modules` in `hooks/hooks.json`. It draws one panel above the prompt, with these rows in this order:

1. The row of a carried goal, `◎ /goal active (1h)` or `◎ /goal paused (1h)`, only while the record of a space goal names the terminal of this session as its holder: a coordinator handoff gave it the goal (see [the module guide](../../../docs/guides/modules.md)). The time is the time since the owner set the goal. The panel reads the record files at the period of the watch row and runs no `hc`.
2. The handoff row, `handoff 231k / 315k`: the context of the session now and the limit at which the kit orders a coordinator to hand off (see [the module guide](../../../docs/guides/modules.md)). Only a coordinator terminal of the Herdr app with a valid limit file has it. It shows `handoff at 315k` while the count is not known, for example in a new session. It is dim below 90% of the limit and has the warning color from there. At or above the limit, it shows `handoff due 318k / 315k`.
3. The watch row, only while `ask.py` or `watch.py` of the herdr skill waits on another pane for this pane, for example `watch: tenant-pi/worker1 12m`. With more than three waits, it gives the count and the longest time. In a Herdr pane, the panel reads the record folder of the pane when the session starts and then every 10 seconds. Outside a Herdr pane, it reads nothing. See [the watch row](herdr-watch.md#the-watch-row).
4. The effort switch, `effort: <level> (alt+e)`. alt+e or `ctrl+x e` sets the next level of `low`, `medium`, `high`, `xhigh` and `max`, then `low` again. Each press runs `/effort <level>`. Claude Code saves `low` to `xhigh` as the default of the model for new sessions, and keeps `max` for this session only.

The numbers of the handoff row come from `claude-code/scripts/handoff-row.mjs`. It uses the functions of the `Stop` hook that gives the order, so the row and the order have the same limit, role check and count. The panel runs it as a process of its own, so reading the transcript (its last 8 MiB) never stops the input. It runs when the session starts, at each turn end, and every 10 seconds while the transcript of a coordinator changes. Without a change, and in other panes, it runs once a minute: a new limit or role can show a minute late. Without a limit file, no process starts. A fault gives no row and no text.

The rules of the goal row are in `shared/goal-row.ts`, which Pi and the `agy` status line also use. The text of the handoff row is in `shared/handoff-row.ts`, for the same three. The rules of the watch row are in `shared/watch-row.ts`. The plugin keeps a byte-equal copy of each in `claude-code/hooks/`. Each is a module without `$` and without Node. A test gives the watch row the records of a folder and compares its text with `watchLine()` of the `agy` status line.

The effort switch is a button that takes the keys of the engine action `app:toggleDiffPreSession`. That action has no key by default and no handler at the prompt. So the keys work only after a binding in `<claude-dir>/keybindings.json`. The installer of the [status line](#claude-code-status-line) adds the bindings:

| Context | Key | Action |
| --- | --- | --- |
| `Global` | `meta+e` (alt+e) | `app:toggleDiffPreSession` |
| `Global` | `ctrl+x e` | `app:toggleDiffPreSession` |

- Keys compare as Claude Code parses them: `alt+e`, `opt+e` and `meta+e` are one key, and the order and the case of the modifiers do not count.
- `apply` adds a binding only when no block of the file binds the same key, or a prefix of it (`ctrl+x` for `ctrl+x e`), in any context. Claude Code takes the last matching binding of the file over all active contexts, so a kit binding would hide a `Chat` binding of the same key. For such a key, the installer prints one `skipped:` line and adds no binding. A key that the file already binds in `Global` to the same action stays the binding of the user. `apply` never deletes a binding.
- The record `<claude-dir>/tenantext/tenant-kit-keybindings.json` (mode `0600`) lists the bindings that the installer added. It can name only the two keys of the table; a record that names another binding stops this part with exit 1 and no change. `apply` writes the record before the key file, `remove` after it.
- `remove` deletes a recorded binding only when it is the one `Global` binding of its key in the file and holds the action of the table. In each other case, for example a second binding of the same key that the user added, it leaves the file as it is and prints one `skipped:` line. It also deletes a block that it leaves empty.
- A change of an existing `keybindings.json` makes one backup `keybindings.json.bak-<UTC time>` first. A link, a file that is not valid JSON, or a `bindings` key that is not a list stops this part with exit 1, and the status line part still runs.

Observed with Claude Code 2.1.334 in a scratch session with `claude --plugin-dir`: the classic hooks and the module load from one `hooks.json`; the watch row shows a live `watch.py` record and goes away after the wait; alt+e moves the level and goes from `max` to `low`. Not verified: a Claude Code version without modules in `hooks.json`, and the `kill -0` check of the watch row on macOS.

## Claude Code reply colors

The file `claude-code/hooks/reply-colors.tsx` draws a supported completed Claude reply in the terminal with the reply colors of the Pi themes `dark` and `light`. The kit gives new Pi profiles the theme `dark` by default. A plugin names one hooks module, so `panel.tsx` calls `registerReplyColors` of that file. It hooks `ui.render` at the component `AssistantMessage`. `claude-code/hooks/reply-split.ts` splits the Markdown of the reply into lines, and the hook draws them with `Box`, `Text` and `Markdown`.

| Part of the reply | Theme `dark*` | Theme `light*` |
| --- | --- | --- |
| Heading `##` to `######`: bold, without the `#` marks | amber `#cd9a22` | `#8f6802` |
| Inline code, list bullets (bold) and numbers | violet `#a798d7` | `#7459b4` |
| Body text | default foreground of the terminal | default foreground of the terminal |
| Content of a fence without a tag or with the tag `text` | green `#68b78d` | `#337e58` |
| Fence lines, quote bar, quote text (italic), rule | dim default foreground | dim default foreground |
| Context bullet and text below a report action | `#868c98` | `#677176` |

Pi's converter (`colorToHex` of pi-tui 1.6.0) supplies the heading, code and list colors from `mdHeading`, `mdCode`, `mdListBullet` and `mdCodeBlock`. Each light accent has a contrast of at least 4.5 to 1 on white, the green 4.9 to 1. The kit sets the context colors. Bold names stay bold. Inline code stays violet. Pi uses the same context text colors but keeps the theme color for the bullet mark. On 256-color terminals, Pi uses grey 246 for dark themes and grey 242 for light themes.

The module follows the theme of the session, the `theme` row of `/config`. The mod cannot read the background of the terminal. When the theme of Claude Code and the background of the terminal differ, set `TENANTEXT_REPLY_PALETTE` to the background (`dark` or `light`), for example in the `env` block of `~/.claude/settings.json`. The variable applies to a theme `dark*` or `light*` only; another value or no value keeps the choice by the theme.

The mod draws only lines in a small safe set. If the reply includes other lines, the mod looks for the last action rule outside a fence. This is a `---` line after an empty line, with `## Owner`, `## Agent` or `## Next` as the next nonempty line. The engine can draw the text above it, such as a table or a loose list. The mod draws the rule and the rest only if that part is safe. If the split is uncertain, the engine draws the whole reply.

The safe set:

- A paragraph line.
- A heading `##` to `######` with an empty line or the end of the reply below it.
- A quote of `>` lines with text, with an empty line or the end of the reply below it.
- A tight list: items with `-` or `<n>.` and one space after the mark, nested at the text column of the parent item, and indented continuation lines. An ordered item stays at the left edge.
- A context bullet: four spaces and `- ` below the action or its previous bullet. The mark lines up with the first letter after the label. Other four-space bullets under a left-edge dash stay dim and indented. Neither can have nested items.
- A rule `---` with an empty line above it.
- A fence with no tag or the tag `text` that opens with no indent and closes with a line of only the same fence characters, also with no indent.
- Inline `**bold**`, `*italic*` and inline code in one line.

The following cases normally send the whole reply to the engine. The split above can still handle unsupported Markdown before the action rule:

- A theme other than `dark*` or `light*`, for example `auto` or a custom theme. The mod cannot read the background color. To turn the colors off, choose such a theme.
- Another surface than the terminal, or a summary block.
- Link syntax `](` or `]:`, HTML (`<` and a letter, `/`, `!` or `?`), a backslash or a character reference such as `&amp;` outside inline code.
- A `~` next to text outside inline code, a `*` inside a word, `***`, or `*` and backticks that do not pair in their line.
- A `_` next to text outside inline code. A `_` between two letters or digits, as in `snake_case`, stays plain text. A `_` inside a bare `http://` or `https://` URL also stays plain text, unless it is at the end of the URL or after a `(`, `)` or `<`. The mod builds no link.
- A tab; four or more leading spaces outside a fence, a supported list item or an item continuation; an indented fence line; a fence with another tag; a line of `=` or `-` below a text line; a table.
- A `#` heading of level 1, which the engine draws bold and italic, or a heading with text directly below it.
- A list mark `*`, `+` or `1)`, more than one space after a mark, list numbers that do not count up by one, an ordered item inside a list, a line directly below an item that is not an item or an indented continuation, or an empty line between items or inside an item.
- A line directly below a quote that does not start with `>`, or an empty `>` line.
- A line of only white space other than ASCII spaces, for example U+00A0.
- A control character other than tab and newline (also U+0080 to U+009F), more than 60000 characters, or more than 5000 drawn nodes (the engine refuses a tree of more than 20000).
- An error in the hook. Claude Code skips a hook that fails.

The parser tries the whole reply first. It tries at most one split at an action rule.

Limits:

- Text that streams in keeps the colors of Claude Code. The colors of the mod appear when the block is complete. The mod API has no render site for the streaming row.
- A theme file cannot give these colors: Claude Code draws inline code with its theme key `permission` and headings in bold only.
- The terminal sets its own font: the mod changes colors, not the font.
- The mod draws a rule `---` as a line of `─`.
- The mod shows the fence lines of a `text` fence and indents the body in green, as Pi does.
- The engine puts a no-break space between a word and a short number, for example in `exit 1`; the mod keeps the plain space, so a line can wrap at another place.
- A bare URL is plain text without a terminal link. The mod builds no link, and the `Link` and `Markdown` elements of the mod API give no way to keep the engine's own link in a colored line. The engine draws Markdown links.

Try it from a checkout for one session, without a change to `~/.claude/settings.json`:

```sh
claude --plugin-dir packages/tenantext/claude-code --settings '{"theme":"dark"}'
```

Observed with Claude Code 2.1.335. Not verified: copy with the mouse and the click of a link in a real terminal.

## Claude Code status line

`claude-code/scripts/statusline-pi-footer.mjs` renders the Pi operations footer (layout v4) as the Claude Code status line. It reads the Claude Code status line JSON on standard input, the session transcript, Git state, configured health URLs and the quota meters of one Pi profile, and passes them to `extensions/ops-footer` of this package.

By default, the script locates `packages/tenantext` relative to its own real path (`import.meta.url`). Setting `PI_FOOTER_TENANTEXT` overrides that path.

The quota rows are the rows of the Pi footer of that profile. The `OpenRouter` row needs `openrouterUsage` set to `"auto"` and `OPENROUTER_API_KEY` in the environment of Claude Code. The script reads no login file for it. The `Google` row shows the shared reading of the Pi `google-ai-ultra` login of the profile. The script finds that file by the public key of the login (`dpopKey.x` and `dpopKey.y` in `<profile>/auth.json`) and never asks Google: a Pi footer keeps the reading current. A reading older than five minutes shows its age. A reading that no Pi footer renews goes away two poll periods of the profile's footer (`healthPollSeconds`) and 33 seconds later. The shown times use `timeZone` of the profile's footer settings, else of `~/.pi/agent/ops-footer/settings.json`, else the system zone. An unknown name in the file that sets it gives the system zone, as in Pi.

The script keeps one cache file per session at `<XDG_CACHE_HOME or ~/.cache>/claude-pi-footer/session-<id>.json` with `version` (`1`), `scan` and `alerts`. When finite positive numbers are available, it also writes `input.context_window` (`context_window_size` and the computed `used_tokens`) with `inputAt` (epoch milliseconds), matching the `agy` status line shape so external readers can draw a context meter. Older version-1 cache files without `input` or `inputAt` continue to load.

Environment variables:

| Variable | Effect |
| --- | --- |
| `PI_FOOTER_TENANTEXT` | Tenantext package root (default: `../..` from the real path of the script) |
| `PI_FOOTER_PROFILE` | Pi profile folder for quota rows (default: `~/.pi/profiles/tenant-pi` when it is a folder, else `~/.pi/profiles/tenant-pi-full` of an older install, else `~/.pi/profiles/main`). `PI_CODING_AGENT_DIR` does not select it |
| `PI_FOOTER_CODEX_POLL` | Codex poll period in seconds (default: `300`, minimum `60`) |
| `PI_FOOTER_THEME` | `light` or `dark` (default: Claude Code `theme` setting) |
| `PI_FOOTER_WIDTH` | Fixed row width in columns (default: terminal width minus `PI_FOOTER_MARGIN`) |
| `PI_FOOTER_MARGIN` | Columns kept around the status line (default: `4`) |
| `PI_FOOTER_SYS_WARN` | `sys!` threshold in tokens (default: `60000`) |
| `PI_FOOTER_NO_REFRESH` | `1`: start no background refresh child (for offline tests) |
| `PI_FOOTER_DEBUG` | `1`: print errors to stderr before running `~/.claude/statusline.sh` fallback |

Install or remove the `statusLine` key in `<claude-dir>/settings.json` and the keys of [the panel](#claude-code-panel) in `<claude-dir>/keybindings.json` with the standalone opt-in script from the kit root:

```sh
node packages/tenantext/claude-code/install-statusline.mjs plan   [--claude-dir DIR] [--replace]
node packages/tenantext/claude-code/install-statusline.mjs apply  [--claude-dir DIR] [--replace]
node packages/tenantext/claude-code/install-statusline.mjs remove [--claude-dir DIR]
```

- `--claude-dir DIR` selects the Claude Code config folder (default: `CLAUDE_CONFIG_DIR` or `~/.claude`).
- `apply` writes `{"type": "command", "command": "node --no-warnings '<clone>/packages/tenantext/claude-code/scripts/statusline-pi-footer.mjs'", "padding": 0, "refreshInterval": 10}` to `<claude-dir>/settings.json` and records that exact object in `<claude-dir>/tenantext/tenant-kit-statusline.json` (mode `0600`, no backup).
- Before modifying an existing `settings.json`, the installer writes a backup `settings.json.bak-<UTC time>` (`O_EXCL`, never overwrites) and preserves other keys and indentation.
- Ownership follows `scripts/kit_agy.py`: an existing `statusLine` is replaced only when it equals the recorded object as JSON (for example after moving the clone), or when `--replace` is passed. Otherwise `apply` prints a `skipped:` line and changes nothing.
- `remove` deletes `statusLine` only while it equals the record and writes `{"version": 1, "statusLine": null}` to the record. To restore an older `statusLine` replaced with `--replace`, restore from the `.bak-<UTC time>` backup.
- `--replace` applies only to `statusLine`. A refused or skipped `statusLine` does not stop the key bindings. For the key bindings, see [the panel](#claude-code-panel).
- The main `install.sh` does not install it.

Files:

| Path | Content |
| --- | --- |
| `.claude-plugin/marketplace.json` | Marketplace manifest at the package root (`packages/tenantext`) |
| `claude-code/.claude-plugin/plugin.json` | Plugin manifest |
| `claude-code/hooks/hooks.json` | `modules`: the panel module `panel.tsx`. A `SessionStart` and a `SubagentStart` hook without a matcher (plain language injection); `SessionStart` hooks, matcher `startup\|resume\|clear\|compact` (detached Travelr session job launcher, and the script rule of bash-mode while it is on) and matcher `startup\|resume\|clear` (the coordinator of the first tab, `coordinator-start.mjs`); `PreToolUse` hooks for `Bash` (command rules) and for the tools of bash-mode; one synchronous `Stop` hook for the optional dummies reminder and the opt-in owner-task rail; `UserPromptSubmit` for the rail; a `Stop` and a `UserPromptSubmit` hook for the carried goal (`goal-carry.mjs`); a `UserPromptSubmit` and a `PostToolUse` (`AskUserQuestion`) hook for the notes of typed texts (`duty-word.mjs`); a `SessionStart` hook without a matcher and a `SessionEnd` hook for [the session record](#session-record) (`session-record.py`) |
| `claude-code/scripts/end-turn-dialog.mjs` | Passes the action lines without context bullets to the coordinator for `AskUserQuestion`. The same reminder asks once for missing Owner bullets and for the `Only you: ` reason of a `Do` row. It also sends back a `Do` row that is only a command, a push or a message to a pane, when the row names nothing that only a person can do. The agent then does the step when it is permitted and ready, asks `Decide: Allow me to <step>`, or puts a sign-in command into a pane beside its own. After a refusal of the harness it only reports and asks. A row whose condition is not met waits. In doubt the row stays. A malformed report gets its exact cause back once instead, also after a dialog and with an open goal, but not while a handoff at the context limit is due or runs. When each row has a condition that does not start with "Before", it sends only that request. It sends none while the last goal entry in the last 8 MiB of the transcript holds an open `/goal`, and none while the handoff at the context limit is ordered or runs. `TENANTEXT_END_TURN_DIALOG=off` disables the reminder. `strict` sends it for each report with rows, also with conditions or an open goal. |
| `claude-code/scripts/owner-popup-hook.mjs` | Checks the optional reminder before sending an allowed stop to the rail (`owner-popup/`). `~/.config/owner-popup/settings.json` enables the rail. |
| `claude-code/scripts/session-start.mjs` | `SessionStart` and `SubagentStart` hook: emits the rule block as `additionalContext`, then records the run of a main session. A failed record does not remove the rules. Exits 0 on every path |
| `claude-code/scripts/travelr-job.mjs` | `SessionStart` launcher for Travelr (`startup` and `clear` only): starts `servr travelr job` detached when `servr` is on `PATH`, prints nothing, exits 0 on every path |
| `claude-code/scripts/plain.mjs` | Backs `/plain` |
| `claude-code/scripts/permission-profile.mjs` | Shared mode state and launch validation |
| `claude-code/scripts/claude-mode.mjs` | Controller used by the user-only `/claude-mode` command |
| `claude-code/bin/tenant-claude.mjs` | Separate shell selection and launch actions |
| `claude-code/install-launcher.mjs` | Standalone, collision-preserving launcher installation. `--account` links `claude-account` and `codex-account`. `--slots` links `claude1`, `claude2` and `claude3` |
| `claude-code/hooks/panel.tsx` | The panel above the prompt: the row of a carried goal, the handoff row, the watch row and the effort switch |
| `claude-code/hooks/goal-row.ts` | Copy of `shared/goal-row.ts`, the text of the goal row and the row of a carried goal, without `$` and without Node. A test asserts the two are identical |
| `claude-code/hooks/handoff-row.ts` | Copy of `shared/handoff-row.ts`, the text of the handoff row, without `$` and without Node. A test asserts the two are identical |
| `claude-code/hooks/watch-row.ts` | Copy of `shared/watch-row.ts`, the rules of the watch row, without `$` and without Node. A test asserts the two are identical |
| `claude-code/install-statusline.mjs` | Standalone opt-in installer (`plan`, `apply`, `remove`) for the Claude Code `statusLine` key in `settings.json` and the panel keys in `keybindings.json`, each with backup and ownership record |
| `claude-code/scripts/statusline-pi-footer.mjs` | Claude Code `statusLine` script rendering `extensions/ops-footer` and caching context window metadata in `session-<id>.json` |
| `claude-code/bin/claude-slot.sh` | The `claude1`, `claude2` and `claude3` launchers: Claude Code with the login of one account slot and the shared setup of `~/.claude`. See [Claude accounts](claude-accounts.md#claude1-claude2-and-claude3) |
| `claude-code/bin/claude-slot.mjs` | The checks and the mirror of `claude1`, `claude2` and `claude3`, before `claude-slot.sh` starts `claude` |
| `claude-code/bin/claude-account.mjs` | The `claude-account` command: log in Claude accounts and switch the live login. See [Claude accounts](claude-accounts.md) |
| `claude-code/scripts/claude-accounts.mjs` | Copy of `shared/claude-accounts.mjs`, for the launchers and installers of the plugin. A test asserts the two are identical |
| `claude-code/scripts/pre-tool-use.mjs` | `PreToolUse` hook for `Bash`. Denies a command that matches a rule, and allows the call on every failure |
| `claude-code/scripts/bash-mode.mjs` | Backs `/bash-mode`, its `PreToolUse` hook (`bash-mode.mjs hook`) and its `SessionStart` hook (`bash-mode.mjs session-start`). A hook prints `{}` on every failure |
| `claude-code/scripts/goal-carry.mjs` | The carried goal of a coordinator after a handoff. `goal-carry.mjs stop` holds the goal of the space with the rules of `extensions/goal` (`extensions/goal/carry.ts`); `goal-carry.mjs prompt` applies a typed `/tenantext:carried-goal` word and a typed `/goal` line. It finds `carry.ts` in the kit clone through the link `~/.claude/skills/herdr`. A hook prints `{}` on every failure. `stop` first checks the context limit of a coordinator (`extensions/goal/limit.ts`, [the module guide](../../../docs/guides/modules.md)) |
| `claude-code/scripts/context-limit.mjs` | Reads the context size of the session from its transcript and finds the modules of `extensions/goal`. `goal-carry.mjs`, `end-turn-dialog.mjs` and `handoff-row.mjs` use it |
| `claude-code/scripts/handoff-row.mjs` | Prints the limit and the context size for the handoff row of the panel, or `{}` when this terminal cannot get the order |
| `claude-code/scripts/bash-mode-rules.mjs` | Copy of `shared/bash-mode-rules.mjs`, for the cached plugin. A test asserts the two are identical |
| `claude-code/scripts/command-rules.mjs` | Copy of `shared/command-rules.mjs`, for the cached plugin. A test asserts the two are identical |
| `claude-code/scripts/rules.mjs` | Copy of `src/rules.ts`. A test asserts the two blocks are identical |
| `claude-code/commands/spawn_agent.md` | Backs `/tenantext:spawn_agent` in Claude Code. Copy of `shared/commands/spawn_agent.md`; a test asserts the two are identical |
| `claude-code/commands/handoff_coordinator.md` | Backs `/tenantext:handoff_coordinator` in Claude Code. Copy of `shared/commands/handoff_coordinator.md`; a test asserts the two are identical |
| `claude-code/commands/free-review.md` | Backs `/tenantext:free-review` in Claude Code. Copy of `shared/commands/free-review.md`; a test asserts the two are identical |
| `claude-code/scripts/coordinator-start.mjs`, `coordinator-start-run.mjs` | At the start of a session in a pane of the Herdr app, run `init.py --session-start` of the `herdr` skill (`LAYOUT.md`, "Session start"): a session in the first tab becomes the coordinator of its space. A plugin copy without skills takes `init.py` of the kit clone through the link `skills/herdr` of the Claude Code folder. Without that link, or with an older `init.py` that does not have the option, they do nothing: run `init.py` by hand. They skip `claude -p` runs, print nothing, and wait until 0.5 seconds after the start of Node at the latest |
| `claude-code/scripts/duty-word.mjs`, `duty-word-run.mjs` | In a coordinator pane of the Herdr app, give each typed text and each answer of `AskUserQuestion` to `duty.py word` of the `herdr` skill (`SPAWN.md`, "Notes of typed texts"). They skip `claude -p` runs. `duty.py` leaves out subagents, cancelled dialogs, agent messages and the scheduled prompts that the transcript shows within 5 seconds. They print nothing on standard output. They wait until 0.8 seconds after the start of Node at the latest; a fault before that is one line on standard error, a later one is a missed note that `duty.py list` shows. A full disk, or a kill of the script after the hook left, leaves no trace |
| `claude-code/scripts/session-record.py` | In a terminal of herdr-core, tells `hc` which session runs there. See [the session record](#session-record) |
| `claude-code/commands/carried-goal.md` | Backs `/tenantext:carried-goal status\|pause\|resume\|clear` in Claude Code. The prompt hook of `goal-carry.mjs` applies the word; the model changes nothing |
| `claude-code/build-skills.py` | Builds the generated `claude-code/skills/` from the skills that the kit manifest declares, with the licence texts |
