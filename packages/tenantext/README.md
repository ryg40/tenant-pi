# tenantext

Tenantext provides Pi extensions, skills and a Claude Code plugin.

The Pi extensions that `pi.extensions` of `package.json` lists form the installable suite. Each extension can also load alone. A Claude Code plugin lives under `claude-code/`.

- **tenantext**: Simplified English output rules, a startup guard, and a context report.
- **codex-accounts**: Isolated Codex OAuth accounts, subscription limits, and optional LiteLLM automatic routing.
- **context-window**: At session start and on model selection, `TENANTEXT_CONTEXT_WINDOW` can lower the window only for `TENANTEXT_LIMITS_MODEL` (`provider/model`). Other models keep their configured windows. Switching back restores the pane limits. Neither setting changes the profile.
- **context-meter**: Full-width context-source visualization, transition guidance, and system-prompt warnings.
- **ops-footer**: A multi-row session dashboard with context, quotas, Git worktrees, and integration health. It runs `agy -p "/usage"` for an `Antigravity` quota row when `agy` is on the `PATH` (setting `antigravityUsage`). `openrouterUsage` defaults to `"off"` in `tenant-pi-core` and `"auto"` in `tenant-pi`. With `"auto"`, the footer asks OpenRouter for the balance when `OPENROUTER_API_KEY` or the Pi `openrouter` provider has a key. The row shows the balance on a $25 scale. The setting `timeZone` sets the zone of every shown time.
- **copilot-usage**: A GitHub Copilot quota meter that finds a local credential by itself and feeds the footer.
- **google-ultra-usage**: A monthly allowance meter for the Google AI Ultra login in Pi.
- **anthropic-usage**: An Anthropic subscription quota meter that reads an active Claude Code or Pi login and feeds the footer.
- **doctor**: `/tenantext-doctor` checks what this machine has and writes the matching settings.
- **resources**: `/resources` lists extensions, skills, prompts and MCP servers, with enable controls and saved profiles.
- **herdr-watch**: `herdr_spawn` starts a task session in a new Herdr pane and sends its task; `herdr_watch_start` prompts a pane that exists. Both wait on the pane in the background and deliver its reply as a task notification. See [docs/herdr-watch.md](docs/herdr-watch.md).
- **end-turn-dialog**: One reminder to ask about ready dummies actions in a coordinator session. It gives one line per question. It requests one rewrite if an Owner row has no context bullets. Pi and Claude Code read `TENANTEXT_END_TURN_DIALOG=off` at launch. `dummies off` stops reports and reminders for that harness at the next stop. See [the module guide](../../docs/guides/modules.md).
- **report-colors**: Pi fades the context text below Owner and Agent actions. Each bullet mark lines up with the first letter after the action label. The saved reply and the model input stay unchanged.
- **next-prompt**: One faint next-action suggestion in the empty editor, read from the final dummies report; Tab takes it as a draft. See [docs/next-prompt.md](docs/next-prompt.md).
- **command-rules**: Blocks a shell command that matches a deny rule of `shared/command-rules.mjs`. The first rule sends `find / ...` to `rg`. Two rules deny a bare `env` or `printenv`, alone or before a pipe, because they print every secret; `printenv NAME`, `env NAME=value command` and `env -i ...` pass. One rule denies the AWS CLI read of a Secrets Manager secret value, also with global options of the AWS CLI. The Claude Code plugin applies the same rules. The extension also adds `/bash-mode`; see [bash-mode](#bash-mode).
- **settled-compact**: The default is 400,000 tokens after a run settles, except in print and JSON modes. `TENANTEXT_COMPACT_AT_TOKENS` changes this default. `0` or `off` disables it. For `TENANTEXT_LIMITS_MODEL` only, `TENANTEXT_PANE_COMPACT_AT_TOKENS` instead triggers a summary at a completed turn, even during a run.
- **bench-meter**: Speed bars below the editor for Pi benchmark runs: decode, prefill and draft acceptance of the last request, the session maximum and token-weighted average of decode and prefill, and the run time. It is off unless Pi's command line loads it with `-e` or `TENANTEXT_BENCH_METER` is `on`. It only reads events and writes one `bench-meter` session entry for each model request. See [the bench-meter guide](docs/bench-meter.md).
- **cross-session-recall**: Every interactive input in one SQLite store of the user; the newest distinct inputs seed Up/Down, `/recall [query]` searches all of them. See [docs/cross-session-recall.md](docs/cross-session-recall.md).
- **hide-huggingface**: Hides Pi's built-in Hugging Face provider from `/login`, `/model`, `/scoped-models`, and `pi --list-models` by registering a native replacement with no auth methods and no models.

The suite also ships the **tracker-site** skill: restart briefs that tell you where a repository stands after a long session or days away. It is a Python package in `tracker/`, not a Pi extension.

The suite also ships the **herdr** skill: one skill for Claude Code and Pi that controls [Herdr](https://herdr.dev) panes. It uses an agent pane that exists, or starts a new agent from four inputs: harness, role, model and thinking level. See [Herdr skill](#herdr-skill).

The tenantext extension has three functions:

1. **Simplified English output.** Prepends an adapted ASD-STE001 rule block to the system prompt on every turn. The model writes one idea per sentence, active voice, present tense, one meaning per word, no greetings, apologies, closings or filler, and Markdown that pastes cleanly into notes.
2. **Startup guard.** Pi never calls the model before the first prompt. The guard keeps it that way when other extensions inject prompts, and it flags any provider request that happens before a human prompt.
3. **Context report.** `/tenantext context` shows where the first request's tokens come from: core prompt, skills listing, context files, other extensions, and tenantext itself.

## Requirements

| Piece | Version |
| --- | --- |
| Node | `>=24.0.0 <25` |
| Pi (`@earendil-works/pi-coding-agent`) | `runtime.piVersion` in `../../config/manifest.json`; runtime qualification remains incomplete |

No build step. Pi loads the TypeScript resource entry points directly.

## Install

### Load the package

This package lives at `packages/tenantext` inside the tenant-pi kit, not in a separate repository.
The `install.sh` of the kit writes the absolute path of this folder into the `packages` list of the profile settings; see the [kit installation guide](../../INSTALL.md).
Pi then loads each extension and each skill of the package with no copy.
Keep the kit checkout in place; if you move it, change the path in the settings of the profile.

The extensions need no runtime dependency. The tests and the type check need the development dependencies:

```sh
cd packages/tenantext
npm ci --ignore-scripts
```

The qualification of the kit (`scripts/pi_update.py qualify`) resolves and loads each extension and skill of the package in a profile of `install.sh`, with no session.
Not verified: a session on a clean client.
See [package tests and qualification limits](../../docs/packages.md#tenantext-packagestenantext).
No direct Git-subdirectory `pi install` command is verified for this kit.

Unless stated otherwise, paths and shell commands below are relative to `packages/tenantext`.

The suite loads these stable resources:

| Extension | Resource path |
| --- | --- |
| tenantext | `extensions/tenantext/index.ts` |
| codex-accounts | `extensions/codex-accounts/index.ts` |
| context-window | `extensions/context-window/index.ts` |
| context-meter | `extensions/context-meter/index.ts` |
| ops-footer | `extensions/ops-footer/index.ts` |
| copilot-usage | `extensions/copilot-usage/index.ts` |
| google-ultra-usage | `extensions/google-ultra-usage/index.ts` |
| anthropic-usage | `extensions/anthropic-usage/index.ts` |
| doctor | `extensions/doctor/index.ts` |
| resources | `extensions/resources/index.ts` |
| herdr-watch | `extensions/herdr-watch/index.ts` |
| next-prompt | `extensions/next-prompt/index.ts` |
| report-colors | `extensions/report-colors/index.ts` |
| end-turn-dialog | `extensions/end-turn-dialog/index.ts` |
| cross-session-recall | `extensions/cross-session-recall/index.ts` |
| command-rules | `extensions/command-rules/index.ts` |
| settled-compact | `extensions/settled-compact/index.ts` |
| bench-meter | `extensions/bench-meter/index.ts` |
| hide-huggingface | `extensions/hide-huggingface/index.ts` |
| herdr skill | `skills/herdr/SKILL.md` |
| coordinator skills (the table in [skills/coordinator-skills/README.md](skills/coordinator-skills/README.md)) | `skills/coordinator-skills/<skill>/SKILL.md` |
| knowledge skills (the table in [skills/knowledge-skills/README.md](skills/knowledge-skills/README.md)) | `skills/knowledge-skills/<skill>/SKILL.md` |

When the enabled extension loads, its status shows `STE on · guard armed` until the first prompt.

### First run on a new machine

Every default is generic. Nothing names a host, an account, or a service. Meters appear only for what the machine has:

| Meter | Shown when |
| --- | --- |
| Codex | An `openai-codex` or `openai-codex-N` login exists in Pi's `auth.json` |
| Copilot | Pi has a Copilot provider: a `github-copilot` login, `COPILOT_GITHUB_TOKEN`, or a `github-copilot` default provider or enabled model (see [Copilot usage](docs/copilot-usage.md)) |
| Google | Pi has a `google-ai-ultra` login (see [Google AI Ultra usage](docs/google-ultra-usage.md)) |
| Claude | An active Anthropic subscription login exists: the Claude Code login file or a Pi `anthropic` OAuth login (see [Anthropic usage](docs/anthropic-usage.md)) |
| Health (OK, OV) | A health URL is set in the footer settings or the environment |
| Codex automatic routing | `TENANTEXT_LITELLM_BASE_URL` is set |

Then run the doctor:

```sh
npm run doctor            # from packages/tenantext: check packages, peers, logins, meters
npm run doctor -- --fix   # write the detected settings (existing files are copied to .bak first)
```

Inside Pi, `/tenantext-doctor` runs the same checks and `/tenantext-doctor fix` applies them. Run `/reload` after a fix.

### One extension

To load only some extensions or skills, replace the path string in the `packages` list of the profile settings with an object that has filters, as in the Pi package documentation:

```json
{"source": "/path/to/tenant-pi/packages/tenantext", "extensions": ["extensions/codex-accounts/index.ts"], "skills": []}
```

Keep the full package directory: entry points can import shared files.
Do not also register a second copy of the package in the same profile.
`/resources` inside Pi switches single resources on and off without an edit by hand. It groups the items by kind, one line per item; Space turns an item on or off, `/` filters, and `s` saves the changes to `settings.json` and reloads. See [the resources page](../../docs/resources.md#menu).
Tenantext uses `tenantext/settings.json` relative to the profile's Pi agent directory.

## Commands

| Command | Effect |
| --- | --- |
| `/tenantext` | Status: rules, guard, flagged events, request count, settings path |
| `/tenantext on`, `/tenantext off` | Language rules for this session |
| `/tenantext guard on`, `/tenantext guard off` | Startup guard for this session |
| `/tenantext settings` | Interactive TUI menu for main and footer settings; changes save and apply now |
| `/tenantext-decisions on`, `off`, `status` | Allow or block calls to a decision server that answers a `choice` question at `nextMoveUrl`; saved and applied immediately |
| `/tenantext save` | Store the current on/off states as defaults for new sessions |
| `/tenantext context` | Startup context report by source (Markdown table) |
| `/tenantext rules` | Print the rule block sent to the model |
| `/tenantext help` | Command table |

Defaults: rules on, guard on.

## Prompts

The package also ships these Pi prompts, outside the `tenantext` extension.

| Command | Effect |
| --- | --- |
| `/council [what to review] [members]` | The Pi prompt `prompts/council.md`: loads the `council` skill of `coordinator-skills` for the request |
| `/bash-to-skills [scope]` | The Pi prompt `prompts/bash-to-skills.md`: loads the `bash-to-skills` skill of `coordinator-skills` for the request |
| `/context-swarm <words>` | The Pi prompt `prompts/context-swarm.md`: loads `context-swarm` to gather facts in Herdr panes and check them in one digest |
| `/context-swarm-review [pi\|claude\|claude1\|claude2\|claude3\|agy] [<model>] [<thinking>] [<n>d] [<map number>] [no-walkr]` | The Pi prompt `prompts/context-swarm-review.md`: starts the `context-swarm-review` skill of `coordinator-skills` for the request |
| `/catch-up [[<runner>] with <scout model> <level> context-swarm] [-<n>h \| -<n>hrs \| -<n>d \| ticket or branch] [full] [question]` | The Pi prompt `prompts/catch-up.md`: a named worker or the coordinator checks project changes and answers your question in Walkr |

## The language rules

The block lives in `src/rules.ts` and costs about 450 tokens per turn. The text is stable, so provider prompt caching absorbs it after the first request.

The block goes at the start of the system prompt, before Pi's own prompt and the skills listing. It ends with a short answer template to show the requested layout. Not verified: consistent adherence across models and prompt lengths.

Changes from ASD-STE001:

| STE rule | tenantext adaptation | Reason |
| --- | --- | --- |
| Approved dictionary of about 900 words | "Use the simplest common word. One meaning per word." | A fixed dictionary does not fit non-technical subjects |
| Technical names allowed as-is | Code identifiers, paths, commands, product names and quotes stay verbatim | Same principle, wider scope |
| 20 words procedural, 25 descriptive | Kept | |
| Active voice, present tense | Kept | |
| One instruction per sentence, warning before the step | Kept | |
| No rule on pleasantries | No greetings, thanks, apologies, praise, closings, offers of help, process commentary | The token and attention cost the extension exists to remove |
| No rule on layout | Markdown: `##` headings for explanation and steps, ordered lists for steps with one reason sentence each, tables for comparisons, fenced code for commands and errors, a `Warning:` line for risks | Copy-paste into notes and documents |

Print the current block with `/tenantext rules`.

## The guard

Observed with Pi 0.85.1: the guard relies on these lifecycle behaviors. Not verified on the kit pin: these lifecycle behaviors.

- Pi's lifecycle sends no provider request before the first prompt. The footer figure at startup is a local estimate of context size, not spend.
- Extensions can start a run with `pi.sendUserMessage` (goes through the `input` event with `source: "extension"`) or `pi.sendMessage({triggerTurn: true})`.

Behaviour:

| Event | Guard action |
| --- | --- |
| `input` with source `interactive` or `rpc` | Marks the session as human-initiated |
| `input` with source `extension` before that | Blocked with `{ action: "handled" }`, a warning, and a session note |
| `agent_start` with no prior human input | Counted as an unverified run and warned. This is the only signal for `pi.sendMessage({ triggerTurn: true })`, which bypasses the `input` event, so that path is detect-only |
| `before_provider_request` before a human prompt | Counted and warned |

Flagged counts show in the footer status and in `/tenantext`. Nothing is blocked after the first human prompt. A resumed session with a user message in its branch starts as passed. A CLI argument prompt and print mode arrive as `interactive` input.

`/tenantext guard off` stops both blocking and counting for the session. An RPC host that drives Pi only through an extension's `sendUserMessage`, with no `rpc` prompt first, is blocked until it turns the guard off.

## The context report

`/tenantext context` prints a Markdown table:

| Row | Source |
| --- | --- |
| Core prompt + tool guidance | Pi's built-in prompt minus the parts below |
| Skills listing | Every skill visible to the model: name, description, path |
| Context files | `AGENTS.md` and other loaded context files, with per-file sizes |
| Prompt guidelines, `--append-system-prompt` | As configured |
| Other extensions (last turn) | System prompt additions by earlier-loaded extensions, measured on the last turn |
| tenantext rules | This extension's block |
| First request, actual input | Provider-reported input tokens of the first reply in the session |

Estimates use 4 characters per token, the same heuristic Pi uses. The skills row uses Pi's own formatter, so it is exact in characters. The base prompt is captured before the first turn; run `/reload` after changing skills or tools to refresh it. The report also lists the five longest skill descriptions, the usual first thing to trim.

## Codex accounts

The profile launcher includes [`tenant-pi account`](docs/accounts.md) for Claude and Codex sign-in, new session defaults and Herdr Role models. `tenant-pi account login antigravity` signs in on this host and refreshes the quota rail.

`codex-accounts` keeps the primary Codex login on Pi's built-in `openai-codex` provider. It registers each additional account as a separate provider.

The default accounts are:

| Account | Provider |
| --- | --- |
| Codex 1 | `openai-codex` |
| Codex 2 | `openai-codex-2` |
| Codex 3 | `openai-codex-3` |

Secondary providers copy Pi's current built-in Codex model catalog during startup. A Pi model-catalog update therefore adds models such as Astra without a second hand-maintained list. The older Astra versions `gpt-6-astra` and `gpt-6.2-astra` are left out of each Codex provider, also of the built-in `openai-codex` provider; only `gpt-6.3-astra` stays.

Commands:

| Command | Effect |
| --- | --- |
| `/codex-accounts` | Fetch and display all configured Codex limits |
| `/codex-accounts limits` | Same limit report |
| `/codex-accounts providers` | Show provider IDs and authentication state |
| `/codex-accounts routing` | Show gateway configuration and the last reported route |
| `/codex-accounts help` | Show command help |

Each account shows only the windows that its usage response reports. The window label comes from the reported duration, not from the account or the response slot. A weekly-only Pro account shows one `7d` chip. A Plus account reports `5h` and `7d`; the footer shows only `7d`. Two weekly-only Pro accounts therefore show one `7d` chip on each account row. The limits report adds a Plan column from an allowlist. An unlisted plan shows `unrecognized`; a missing plan shows `not reported`.

Limit requests run on command, or when the enabled operations footer requests a refresh.
The shared collector coalesces requests and caches results. It never refreshes OAuth credentials.
Expired credentials need provider-owned refresh or login. Reports show no token or account ID.

Automatic routes use the optional `litellm-codex` provider. Set `TENANTEXT_LITELLM_BASE_URL` outside Git.
Supply `TENANTEXT_LITELLM_API_KEY`, or save a separate gateway API key in Pi's credential storage.
The supported model IDs are `codex-auto/luna`, `codex-auto/sol`, `codex-auto/astra`, and `codex-auto/terra`.
Terra targets `gpt-6.1-terra`, not the older unavailable `gpt-6-terra` ID.
Each request sends complete active history. The gateway applies its own account policy; its default routes fall back to the other accounts, up to three in all.
Fallback cannot succeed when all accounts are exhausted.
See [Codex routing](docs/codex-routing.md) for configuration, explicit account routes, and verification limits.

To change the account list, create `codex-accounts/settings.json` in the profile's Pi agent directory.
This example adds a fourth account:

```json
{
  "accounts": [
    { "provider": "openai-codex", "label": "Codex 1" },
    { "provider": "openai-codex-2", "label": "Codex 2" },
    { "provider": "openai-codex-3", "label": "Codex 3" },
    { "provider": "openai-codex-4", "label": "Codex 4" }
  ]
}
```

Run `/reload`, then use `/login` for the new provider. Complete browser logins serially because Codex OAuth uses one local callback port.

Use a private browser profile for each additional login. The extension rejects a login or refresh that resolves to another configured account.

Warning: Remove any separate `extensions/openai-codex-2.ts` package entry before enabling `codex-accounts`. Both extensions register the same provider ID.

When a gateway such as LiteLLM owns the Codex logins, Pi does not need its own login for the meter.
Set `tokenFile` on each account to the gateway's auth file for that account:

```json
{
  "accounts": [
    { "provider": "openai-codex", "label": "Codex 1", "tokenFile": "/path/to/gateway/state/codex1/auth.json" },
    { "provider": "openai-codex-2", "label": "Codex 2", "tokenFile": "/path/to/gateway/state/codex2/auth.json" }
  ]
}
```

The meter reads the access token and account ID from that file and ignores the Pi login for that account.
It accepts the LiteLLM layout (`access_token`, `account_id`) and the Codex CLI layout (`tokens.access_token`, `tokens.account_id`).
The file is read-only for Pi; the gateway refreshes and rewrites it.
A missing file hides that account's meter.
A gateway refreshes its token only when a request goes through, so an idle gateway's token can expire.
Then the meter keeps the last good reading, without an error chip, for up to 24 hours or until a window resets.
After that, or for an unreadable file with no earlier reading, the meter shows an error chip.

Warning: A `tokenFile` gives Pi read access to a live OAuth access token. Keep the file mode `0600` and owned by the Pi user.

The footer shows only accounts that have a token file or a stored login on this machine. A default account that was never logged in stays hidden instead of showing an error chip.
An account that you list in the settings file is different. When it has no login, the footer shows its label and `no login` in the dim style, with no alert. The same text shows when the `tokenFile` of an account exists but its `access_token` or `account_id` is empty or null. An expired token is not `no login`: the rules above apply to it. `/tenantext-doctor fix` writes the settings file when it finds more logins than the file lists.

The quota code is a Codex-only hard fork of `@latentminds/pi-quotas`. See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

## Copilot usage

`copilot-usage` reads GitHub Copilot quota from `GET https://api.github.com/copilot_internal/user` and publishes it to the footer as a `Copilot` account after the Codex accounts. It needs no settings.

It turns on only when Pi has a Copilot provider configured: a `github-copilot` login (`/login github-copilot`), Pi's `COPILOT_GITHUB_TOKEN` variable, or a `github-copilot` default provider or enabled model in Pi's `settings.json`. A general GitHub token (`GH_TOKEN`, `GITHUB_TOKEN`, `gh`) never turns it on by itself, because every GitHub account carries free-tier Copilot. Without a provider, the meter sends no request.

With a provider configured, it tries local credentials in this order and keeps the first one the endpoint accepts:

1. Pi's own `github-copilot` login (`/login github-copilot`), including GitHub Enterprise domains.
2. `COPILOT_GITHUB_TOKEN`, `GH_TOKEN`, or `GITHUB_TOKEN`.
3. Copilot editor plugin files: `~/.config/github-copilot/apps.json` or `hosts.json` (Vim, Neovim, JetBrains, Xcode).
4. The Copilot CLI fallback file `~/.copilot/config.json`.
5. `gh auth token` (the macOS keychain login of the GitHub CLI).

Paid plans show `premium 83%`. The free plan shows `chat` and `compl`. Unlimited quotas stay hidden. A low premium quota turns amber with its reset time, like a Codex window.

| Command | Effect |
| --- | --- |
| `/copilot-usage` | Probe the sources and show quota, plan, and the source in use |
| `/copilot-usage refresh` | Same, and update the footer |

Tokens never leave the request header. Reports name the source, not the value. See [Copilot usage](docs/copilot-usage.md) for settings and failure rules.

## Google AI Ultra usage

After `/login google-ai-ultra`, run `/reload`. The `Google` footer row shows the monthly allowance left and the time until reset.
Run `/usage` for the used and remaining percentages, local reset time and each model's share of usage.
See [Google AI Ultra usage](docs/google-ultra-usage.md) for the request schedule and the off switch.

## Anthropic usage

`anthropic-usage` reads the Anthropic subscription quota from `GET https://api.anthropic.com/api/oauth/usage` and publishes it to the footer as a `Claude` account after the Codex accounts and before Copilot. It needs no settings.

It uses the first active login from these sources:

1. The Claude Code login file `~/.claude/.credentials.json` (or under `CLAUDE_CONFIG_DIR`).
2. Pi's own `anthropic` OAuth login.

The extension only reads. It never refreshes a token and never writes a file. An expired login, an absent login and an API key give no row.

The row shows `7d`, and `opus` and `sonnet` when the response has them. The footer leaves out the `5h` window. Each chip is the remaining percent.

| Command | Effect |
| --- | --- |
| `/anthropic-usage` | Probe the sources and show the windows, the plan, and the source in use |
| `/anthropic-usage refresh` | Same, and update the footer |

The token never leaves the request header. Reports name the source, not the value. Not verified: a live request from this extension inside Pi. See [Anthropic usage](docs/anthropic-usage.md) for settings, failure rules and the verification state.

## Doctor

`/tenantext-doctor` (or `npm run doctor` from `packages/tenantext`) reports checks with `✓`, `·`, `⚠`, or `✗`. The shell doctor also checks package wiring, duplicate local Tenantext copies, and peer packages. `fix` writes only what it detected: the Pi package entry, peer package links, the Codex account list, and the Copilot source order. It copies an existing file to `<file>.bak` first and never prints a credential.

The wiki checks read global `settings.json` and project `.pi/settings.json`. Nonempty project embedding settings win.
They read only endpoint fields from `OPENVIKING_URL`, `OPENVIKING_BASE_URL`, `OPENVIKING_MCP_URL`, and OV configuration files.
The file paths come from `OPENVIKING_CLI_CONFIG_FILE`, `OPENVIKING_CONFIG_FILE`, and `~/.openviking/{ovcli.conf,ov.conf}`.
They compare host and effective port, not URL paths. Missing or unreadable OV files contribute no endpoint.
The module check uses the profile's OpenViking package declarations and extension filters, including project overrides.

The computer-use checks run only when the profile settings list `npm:@agent-sh/computer-use-linux`. They report three things:

- `computer-use-version`: the installed version in `<profile>/npm` against the pin in `config/manifest.json` of the kit clone. Without that file, the version of the profile line is the reference.
- `computer-use-binary`: the binary that the extension starts, in the order of the extension: `COMPUTER_USE_LINUX_BIN`, the package binary, then `computer-use-linux` on `PATH`.
- `computer-use-readiness`: the blockers and warnings of the `readiness` block from `computer-use-linux doctor`. That command reads the desktop state.

The checks never run the setup commands of the package, so they change no desktop setting. On a platform other than Linux, one warning replaces the three checks.

The macOS computer-use checks run only when the profile settings list `npm:@amaster.ai/pi-computer-use`. They report four things:

- `computer-use-macos-version`: the installed version in `<profile>/npm` against the pin of `computer-use-macos` in `config/manifest.json`.
- `computer-use-macos-driver`: the bundled `CuaDriver.app` of the optional runtime package. The check looks for the file and does not start it.
- `computer-use-macos-settings`: a warning when the `pi-computer-use` settings change `mode`, `toolProfile`, `confirmAppLaunch` or `confirmDangerousActions` from the values that `install.sh` writes.
- `computer-use-macos-readiness`: an info line. The checks start no driver, so they ask for no macOS grant and do not report one.

On a platform other than macOS, one warning replaces the four checks.
These checks make no network request, access no credential field, and supply no automatic fix.

| Diagnostic | Level | Meaning |
| --- | --- | --- |
| `wiki_embeddings_on` | info | `embeddingProvider` is set. Reports model and host only, not authentication or endpoint health. |
| `wiki_embeddings_shared_endpoint` | warn | Wiki embeddings share a host and port with a readable OV endpoint, or the `openviking` module is enabled. |

See [Switch wiki embeddings off](../../docs/memory-modules.md#switch-wiki-embeddings-off) for the keys to remove and the restart check.
Neither diagnostic appears when `embeddingProvider` is absent. An independent endpoint without the module gives only the info line.

## Operations dashboard and context meter

The complete suite enables the operations dashboard. It embeds the context meter and hides the standalone context widget.
Disabling the dashboard restores Pi's default footer and the enabled standalone widget.

Warning: Only one extension can own `ctx.ui.setFooter()`. Disable `pi-powerline-footer` before using `ops-footer`.

Settings paths below are relative to the profile's Pi agent directory.

| Resource | Commands | Settings |
| --- | --- | --- |
| Context meter | `/context-meter`, `on`, `off`, `save`, `help` | `context-meter/settings.json` |
| Operations footer | `/ops-footer`, `on`, `off`, `refresh`, `settings`, `save`, `help` | `ops-footer/settings.json` |

The suite fills missing or blank main and footer settings files with valid JSON. Each folder also receives `settings.example.jsonc` with commented option names, allowed values, and examples. Existing nonempty files stay unchanged. `/tenantext settings` edits both sets of options in the TUI. The menu validates row limits, poll times, and health URLs before saving. Environment health URLs remain overrides and never enter the saved file.

The footer follows the nano-context visual language. This text sample uses layout v4, with all footer rows below the editor:

```text
> (prompt editor)
example-provider/example-model · high                   ↑72.5k ↓5.8k R228k $0.478
demo main · pwd ~/git/demo                                          idle · 27m
sys pr as th   tools          free       ▏          ▏          ▏      72.5k/272k 27%
Codex1 [7d 80%] ↺ 6d 22h   OpenViking ✓ connected · idle
Codex2 [7d 60%] ◂ routed   LLM Wiki · example-model · suggest wiki_retro
```

The directory name is bold; the branch, worktree count, and path are dim. The row shows the directory where Pi opened, even without a repository, and `cwd` when the current directory changes. A machine with only Copilot shows one `Copilot` row. `◂ routed` marks the account that served the last gateway response.

OpenViking shows connectivity and observed tool activity. LLM Wiki shows its published assigned model and manual capture advice after edits. Successful `wiki_observe` or `wiki_retro` clears the advice; the footer never starts tasks. Missing model labels show `model unknown`. Narrow screens put memory on separate rows within the row budget. `/ops-footer report` retains hidden details.

The bar divides the active model window into system, prompt, assistant, thinking, tool-result, and free blocks.
Block width encodes share. Thin markers sit at 60%, 75%, and 90%. Totals sit inside the bar.
Source sizes are estimates. Pi's current context usage sets the total used size.

| Threshold | Bar | Action |
| --- | --- | --- |
| Below 60% | Muted totals `72.5k/272k 27%` | Continue normally |
| 60% | `PLAN 62%`, free block tinted blue | Finish the current unit and prepare a handoff |
| 75% | `WARN 78%`, free block tinted amber | Start a new session or compact |
| 90% | `CRIT 91%`, free block tinted red | Stop adding large context and transition |
| System prompt at 10,000 estimated tokens | `sys!` label and ` · sys 20.8k!` | Reduce startup prompt size |

Information hierarchy, from loudest to quietest:

1. Input requests, model failures, blocked work, and failed services: bright text with a glyph, such as `⌨ input needed` or `OV ✗ unavailable`.
2. Context and quota pressure: stage words in the bar; amber `⚠ 7d 20%` and red `✗ 7d 2%` quota chips.
3. Repository changes: accent words such as `2 staged · 4 modified · ahead 3`, and `3 worktrees`.
4. Model, branch, and work state: muted text.
5. Healthy memory services: visible in the right-hand stack. Other healthy services and diagnostics stay in `/ops-footer report`.

Alert rules: no `!N` counter and no warning color for steady state. Every alert carries a word or glyph, so color is never the only signal.
An unchanged alert fades to the muted color after ten minutes. Accounts keep identity order; a low window changes its chip, never the order.
Reset times use relative and friendly local forms, never raw UTC timestamps.

The language extension still owns `STE` and guard status. `/tenantext context` still reports startup sources.
The context meter owns context thresholds and visualization. The operations footer owns dashboard presentation.
Unavailable sources remain unknown; tool presence does not prove service health.

The context meter can also show a suggested next move, such as `next: compact 0.99`, from a local decision server. It is off by default; see "Next-move chip" in the context meter guide.

`/tenantext-decisions off` blocks every Tenantext decision-server call and clears the chip. `on` restores them.
The profile's `tenantext/settings.json` stores this switch.
The switch is the `decisions` key; the `/tenantext settings` menu lists it as "Decision-server calls".
A failing endpoint is called at most once per cooldown: 30 s after the first failure, doubling to 10 minutes.
One good answer clears the cooldown.

See the [context meter guide](docs/context-meter.md), [operations footer guide](docs/ops-footer.md), and [Codex routing guide](docs/codex-routing.md).

## Restart briefs

A restart brief answers four questions when you come back to a repository: where you left off, what changed, what matters now, and what you can safely do next.
One structured Markdown file per repository holds the brief (`tracker-brief/1`, see [tracker/schema.md](tracker/schema.md)).
The HTML page is a view that you can regenerate. Git, issues and the linked sources stay the source of truth.

| Part | Path | Job |
| --- | --- | --- |
| Parser, validator, renderer | `tracker/brief.py`, `tracker/render.py` | Strict Markdown subset, line-numbered diagnostics, deterministic self-contained HTML |
| Agent packets | `tracker/paths.py` | Follow-up paths with their evidence for a fresh agent; never executes anything |
| Next-session prompt | `tracker/handoff.py` | Stores a copy/paste prompt for the recommended path as a `handoff` record |
| Refresh pipeline | `tracker/refresh.py` | Resumable stages: checkpoint, collect, prepare, apply, validate, render, store, publish |
| Skill | `skills/tracker-site/SKILL.md` | Stored brief, wrap-up, near-context-limit handoff and incremental refresh |

Common commands (Python 3.11, standard library only):

```sh
python3 -m tracker validate tracker-brief.md   # diagnostics; exit 1 on errors
python3 -m tracker render tracker-brief.md out.html
python3 -m tracker handoff tracker-brief.md    # print the stored next-session prompt
python3 -m tracker.refresh status              # where the brief is and what is unfinished; no network, no model
python3 -m unittest discover -s tracker/tests -t .
```

The refresh pipeline never calls a model by itself. `prepare` writes a bounded input packet (at most 32 KiB) for a model step in a fresh context, and `apply --synthesis FILE` takes its output.
When the model step fails, `minimal` builds a brief from scripted facts and labels it as minimal.
The backend, not the renderer, writes the next-session prompt. A prompt that you edit (`source: requester`) survives refreshes.
Publication is opt-in. It sends the page to an artifact service with an idempotency key and keeps the edit-token receipt with mode 0600 outside Git.
A suggested path is a proposal. It never gives permission to deploy, publish or pass an approval gate.

Not verified: writing through the OpenKnowledge project API. The adapter only detects the `ok` CLI; briefs go to a local file or the pending queue.

## Claude Code plugin

`claude-code/` holds a Claude Code plugin. It applies the same rule block and ships `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator`, `/tenantext:free-review` and [the panel above the prompt](#claude-code-panel). After a build, it also carries the skills that `config/manifest.json` of the kit declares for this package. Claude Code has no per-turn system prompt hook, so the delivery of the rules differs:

| Pi extension | Claude Code plugin |
| --- | --- |
| Rules prepended to the system prompt every turn | Rules injected as additional context by a `SessionStart` hook: at startup and again after resume, `/clear` and compaction, so they survive context loss |
| `/tenantext on`, `off`, `save` | `/ste on`, `/ste off` set the default. Rules already in the current context stay until `/clear` |
| `/tenantext context` | Built-in `/context` and `/cost` |
| Startup guard | None. Claude Code exposes no hook before a provider request. It sends nothing before the first prompt on its own |
| `tenantext/settings.json` in the profile's Pi agent directory | `~/.claude/tenantext/settings.json` plus `last-injection.json` |

The marketplace manifest is `packages/tenantext/.claude-plugin/marketplace.json` from the kit root.
Its plugin source is the sibling `claude-code/` directory inside this package.

The skill links that the kit `install.sh` writes into `~/.claude/skills` are the default form of these skills in Claude Code.
The plugin is for the `SessionStart` hook, the full edition's `Stop` reminder, `/ste`, `/bash-mode`, `/claude-mode`, `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator`, `/tenantext:free-review` and the panel.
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
Not verified: a marketplace installation from this kit layout.
The package tests cover rule-block consistency and hook behavior, not that installation path.

Commands:

| Command | Effect |
| --- | --- |
| `/ste` | Status: default, block size, last hook run, settings path |
| `/ste on`, `/ste off` | Default for new sessions and for the next resume, `/clear` or compaction |
| `/ste rules` | Print the rule block |
| `/ste help` | Command table |
| `/claude-mode [status\|default\|auto\|yolo\|reset\|help]` | User-only selection for future `tenant-claude` launches; no change to the active conversation |
| `/bash-mode [status\|on\|off\|help]` | User-only switch of this session; see [bash-mode](#bash-mode). Claude Code may list it as `/tenantext:bash-mode` |

### bash-mode

`/bash-mode on` leaves the agent its shell tool and image reads for the rest of the session. `/bash-mode off` brings all tools back. `/bash-mode` shows the state. A new session starts with bash-mode off.

| Harness | Off while on | Read tool while on | Where the switch lives |
| --- | --- | --- | --- |
| Claude Code | `Edit`, `MultiEdit`, `Write`, `NotebookEdit`, `Glob`, `Grep`, `LS`, `WebFetch`, `WebSearch`: the hook denies each call | `Read` of a `.png`, `.jpg`, `.jpeg`, `.gif` or `.webp` file only | `~/.claude/tenantext/bash-mode/<session id>.json`; the hook reads `session_id` of its input. `/clear` starts a new session id, so bash-mode is off after it |
| Pi | `edit`, `write`, `grep`, `find`, `ls` leave the active tool set; `off` restores the set of before `on` | `read` of an image file only | A custom entry `bash-mode` in the session; a reload or a resume keeps the switch |
| agy | Full edition only. See "bash-mode" in `packages/agy/README.md`. | | |

The shell tool, skills, subagents and MCP tools stay. Claude Code still declares the denied tools to the model; Pi removes them from the declared set. The refusal text tells the agent to use the shell tool. The image rule checks the file name, not the content. bash-mode is a working mode, not a security boundary: the shell can still write each file.

While bash-mode is on, the agent also gets the script rule (`scriptRule` in `shared/bash-mode-rules.mjs`, one text for Claude Code and Pi):

- One command or a short pipe runs directly, and a one-time file edit stays inline.
- Work with a loop, a condition or parsing that can occur again goes into a Python script in the script folder of the user: `<XDG_DATA_HOME>/tenant-pi/scripts`, by default `~/.local/share/tenant-pi/scripts`. A relative `XDG_DATA_HOME` is not used.
- The agent lists the folder first and extends a script that fits. A new script has the name `<verb>_<object>.py`, a first docstring line that says what it does, and `argparse` arguments. It holds no project path and no secret value.

| Harness | How the rule reaches the agent |
| --- | --- |
| Claude Code | `/bash-mode on`, and `/bash-mode` while on, print the rule after the status table. A `SessionStart` hook (`bash-mode.mjs session-start`) gives it again while bash-mode is on for the session id, so it is back after a compaction or a resume |
| Pi | A `before_agent_start` handler sets the system prompt section `bash-mode` for each run while the switch is on. After `off` the section is gone. The `/bash-mode` reply names the script folder |
| agy | Full edition only. The rule does not reach the agent: the agy command and hook apply the tool rules only |

The rule is text for the model: no hook checks that the agent follows it, and bash-mode creates no folder and no file. The skill [`bash-to-skills`](skills/coordinator-skills/README.md) counts the use of these scripts in the session files and recommends which ones to make a skill or a tool. Not verified: the rule in a live session of either harness. The hook was run by hand with hook input, and the Pi handler with a stand-in for the Pi API.

### Tenant Claude permission profile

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

`/ste` is a slash command backed by a script, so Claude Code sends its output through the model once. The command tells the model to print it verbatim.

### Claude Code panel

The plugin also holds a mod of Claude Code: the module `claude-code/hooks/panel.tsx`, named under `modules` in `hooks/hooks.json`. It draws one panel above the prompt, with these rows in this order:

1. The watch row, only while `ask.py` or `watch.py` of the herdr skill waits on another pane for this pane, for example `watch: tenant-pi/worker1 12m`. With more than three waits, it gives the count and the longest time. In a Herdr pane, the panel reads the record folder of the pane when the session starts and then every 10 seconds. Outside a Herdr pane, it reads nothing. See [the watch row](docs/herdr-watch.md#the-watch-row-of-claude-code-and-agy).
2. The effort switch, `effort: <level> (alt+e)`. alt+e or `ctrl+x e` sets the next level of `low`, `medium`, `high`, `xhigh` and `max`, then `low` again. Each press runs `/effort <level>`. Claude Code saves `low` to `xhigh` as the default of the model for new sessions, and keeps `max` for this session only.

The rules of the watch row are in `claude-code/hooks/watch-row.ts`, a module without `$` and without Node. A test gives it the records of a folder and compares its text with `watchLine()` of the `agy` status line.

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

### Claude Code reply colors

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

### Claude Code status line

`claude-code/scripts/statusline-pi-footer.mjs` renders the Pi operations footer (layout v4) as the Claude Code status line. It reads the Claude Code status line JSON on standard input, the session transcript, Git state, configured health URLs and the quota meters of one Pi profile, and passes them to `extensions/ops-footer` of this package.

By default, the script locates `packages/tenantext` relative to its own real path (`import.meta.url`). Setting `PI_FOOTER_TENANTEXT` overrides that path.

The quota rows are the rows of the Pi footer of that profile. The `OpenRouter` row needs `openrouterUsage` set to `"auto"` and `OPENROUTER_API_KEY` in the environment of Claude Code. The script reads no login file for it. The shown times use `timeZone` of the profile's footer settings, else of `~/.pi/agent/ops-footer/settings.json`, else the system zone. An unknown name in the file that sets it gives the system zone, as in Pi.

The script keeps one cache file per session at `<XDG_CACHE_HOME or ~/.cache>/claude-pi-footer/session-<id>.json` with `version` (`1`), `scan` and `alerts`. When finite positive numbers are available, it also writes `input.context_window` (`context_window_size` and the computed `used_tokens`) with `inputAt` (epoch milliseconds), matching the `agy` status line shape so external readers can draw a context meter. Older version-1 cache files without `input` or `inputAt` continue to load.

Environment variables:

| Variable | Effect |
| --- | --- |
| `PI_FOOTER_TENANTEXT` | Tenantext package root (default: `../..` from the real path of the script) |
| `PI_FOOTER_PROFILE` | Pi profile folder for quota rows (default: `~/.pi/profiles/tenant-pi` when it is a folder, else `~/.pi/profiles/tenant-pi-full` of an older install). `PI_CODING_AGENT_DIR` does not select it |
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
| `claude-code/hooks/hooks.json` | `modules`: the panel module `panel.tsx`. `SessionStart` hooks, matcher `startup\|resume\|clear\|compact` (Simplified English injection, detached Travelr session job launcher, and the script rule of bash-mode while it is on); `PreToolUse` hooks for `Bash` (command rules) and for the tools of bash-mode; one synchronous `Stop` hook for the optional dummies reminder and the opt-in owner-task rail; `UserPromptSubmit` for the rail |
| `claude-code/scripts/end-turn-dialog.mjs` | Passes the action lines without context bullets to the coordinator for `AskUserQuestion`. The same reminder asks for missing Owner bullets once. `TENANTEXT_END_TURN_DIALOG=off` disables the reminder. |
| `claude-code/scripts/owner-popup-hook.mjs` | Checks the optional reminder before sending an allowed stop to the rail (`owner-popup/`). `~/.config/owner-popup/settings.json` enables the rail. |
| `claude-code/scripts/session-start.mjs` | Emits the rule block as `additionalContext`, records the run, exits 0 on every path |
| `claude-code/scripts/travelr-job.mjs` | `SessionStart` launcher for Travelr (`startup` and `clear` only): starts `servr travelr job` detached when `servr` is on `PATH`, prints nothing, exits 0 on every path |
| `claude-code/scripts/ste.mjs` | Backs `/ste` |
| `claude-code/scripts/permission-profile.mjs` | Shared mode state and launch validation |
| `claude-code/scripts/claude-mode.mjs` | Controller used by the user-only `/claude-mode` command |
| `claude-code/bin/tenant-claude.mjs` | Separate shell selection and launch actions |
| `claude-code/install-launcher.mjs` | Standalone, collision-preserving launcher installation. `--account` links `claude-account` and `codex-account`. `--slots` links `claude1`, `claude2` and `claude3` |
| `claude-code/hooks/panel.tsx` | The panel above the prompt: the watch row and the effort switch |
| `claude-code/hooks/watch-row.ts` | The rules of the watch row, without `$` and without Node |
| `claude-code/install-statusline.mjs` | Standalone opt-in installer (`plan`, `apply`, `remove`) for the Claude Code `statusLine` key in `settings.json` and the panel keys in `keybindings.json`, each with backup and ownership record |
| `claude-code/scripts/statusline-pi-footer.mjs` | Claude Code `statusLine` script rendering `extensions/ops-footer` and caching context window metadata in `session-<id>.json` |
| `claude-code/bin/claude-slot.sh` | The `claude1`, `claude2` and `claude3` launchers: Claude Code with the login of one account slot and the shared setup of `~/.claude`. See [Claude accounts](docs/claude-accounts.md#claude1-claude2-and-claude3) |
| `claude-code/bin/claude-slot.mjs` | The checks and the mirror of `claude1`, `claude2` and `claude3`, before `claude-slot.sh` starts `claude` |
| `claude-code/bin/claude-account.mjs` | The `claude-account` command: log in Claude accounts and switch the live login. See [Claude accounts](docs/claude-accounts.md) |
| `claude-code/scripts/claude-accounts.mjs` | Copy of `shared/claude-accounts.mjs`, for the launchers and installers of the plugin. A test asserts the two are identical |
| `claude-code/scripts/pre-tool-use.mjs` | `PreToolUse` hook for `Bash`. Denies a command that matches a rule, and allows the call on every failure |
| `claude-code/scripts/bash-mode.mjs` | Backs `/bash-mode`, its `PreToolUse` hook (`bash-mode.mjs hook`) and its `SessionStart` hook (`bash-mode.mjs session-start`). A hook prints `{}` on every failure |
| `claude-code/scripts/bash-mode-rules.mjs` | Copy of `shared/bash-mode-rules.mjs`, for the cached plugin. A test asserts the two are identical |
| `claude-code/scripts/command-rules.mjs` | Copy of `shared/command-rules.mjs`, for the cached plugin. A test asserts the two are identical |
| `claude-code/scripts/rules.mjs` | Copy of `src/rules.ts`. A test asserts the two blocks are identical |
| `claude-code/commands/spawn_agent.md` | Backs `/tenantext:spawn_agent` in Claude Code. Copy of `shared/commands/spawn_agent.md`; a test asserts the two are identical |
| `claude-code/commands/handoff_coordinator.md` | Backs `/tenantext:handoff_coordinator` in Claude Code. Copy of `shared/commands/handoff_coordinator.md`; a test asserts the two are identical |
| `claude-code/commands/free-review.md` | Backs `/tenantext:free-review` in Claude Code. Copy of `shared/commands/free-review.md`; a test asserts the two are identical |
| `claude-code/build-skills.py` | Builds the generated `claude-code/skills/` from the skills that the kit manifest declares, with the licence texts |

## Develop

From the kit root, install dependencies and link the three optional Pi peers as described in [package tests](../../docs/packages.md#tests).
Then run from `packages/tenantext`:

```sh
npm test
npm run typecheck
```

The tests and typecheck require the linked Pi packages; they are not dependency-free.

Layout:

| Path | Content |
| --- | --- |
| `extensions/` | Stable suite entry points, Codex routing, context meter, and operations footer |
| `owner-popup/` | Opt-in owner-task rail producer, row parser, loopback decider client, isolated writer, and A2UI surface builder. See [Owner-task rail](docs/owner-popup.md) |
| `src/index.ts` | Tenantext implementation: events, command, and status |
| `src/rules.ts` | Rule block and version |
| `src/guard.ts` | Guard state machine, pure |
| `src/report.ts` | Context report builder, pure |
| `src/settings.ts` | Settings defaults, load and save for `tenantext/settings.json` |
| `test/` | Unit tests for tenantext, codex-accounts, and Claude Code hooks |
| `skills/` | Pi skill resources included with the suite |
| `tracker/` | Restart brief parser, renderer, refresh pipeline, tests and fixtures |
| `claude-code/` | Claude Code plugin, see above |
| `shared/` | Files that Pi, the Claude Code plugin and the `agy` hooks share. `claude-accounts.mjs` is the account store of `claude-account`. `command-rules.mjs` holds the command rules and their matcher. `bash-mode-rules.mjs` holds the tools of bash-mode for Claude Code, Pi and agy, the image rule, the script rule with the script folder, and the state files. Each module has its `.d.mts` types. The Pi extensions, the agy hooks and the two status lines import these modules. The Claude Code plugin keeps byte-equal copies in `claude-code/scripts/`, because the plugin cache of Claude Code holds only the `claude-code/` folder. `commands/` holds the Pi prompts `tenantext:<command>` that the kit `install.sh` links, copies of `skills/herdr/commands/`; a test asserts that they are identical |
| `licenses/` | Third-party license texts: the Codex quota fork and the adapted coordinator skills |

## Herdr skill

The `herdr` skill in [`skills/herdr/`](skills/herdr/SKILL.md) lets an agent control [Herdr](https://herdr.dev), the terminal multiplexer for coding agents. The same text and the same scripts serve Claude Code and Pi. The scripts are Python 3 with the standard library only.

| Function | Script | What it does |
| --- | --- | --- |
| Prepare | `init.py` | Prints who you are. On the first use in a workspace, your tab becomes the `coordinator` tab at position 1. |
| Find | `panes.py` | One compact table of the panes in a workspace |
| Use a pane that exists | `ask.py` | Sends one prompt, waits until the agent settles, prints the full reply from the transcript |
| Read | `last-reply.py` | The last complete reply of an agent, not cut by the terminal size |
| Start a new agent | `spawn.py` | Inputs: `--harness pi\|claude`, `--role`, `--model`, `--thinking` |
| Close | `close.py` | Closes subagent panes that the skill started. Refuses all others. |
| Look up | `resources.py` | The catalog of tools and skills with the location that is present on the machine |

In Pi, use the tools of the `herdr-watch` extension in place of the blocking `ask.py`: `herdr_spawn` starts a new agent and sends its task, and `herdr_watch_start` prompts a pane that exists. Both return at once and deliver the reply later as a task notification, so the session stays interactive. In Claude Code, run `ask.py` in a `Bash` call with `run_in_background: true`. See [docs/herdr-watch.md](docs/herdr-watch.md).

The helper `herdr-role-set` starts the agents of a role set: one harness, model and thinking level for each role of a Herdr space. See [docs/role-set.md](docs/role-set.md).

| Role | Focus | Usual file access | Session |
| --- | --- | --- | --- |
| `coordinator` | Plans, delegates, checks results | write | primary |
| `researcher` | Context gatherer, the web first | read | subagent |
| `scout` | Context gatherer, local files and repositories first | read | subagent |
| `worker` | One bounded change, verified | write | subagent |
| `reviewer` | Review of a plan, a diff or code | read | subagent |

Layout and names ([`LAYOUT.md`](skills/herdr/LAYOUT.md)):

- Each role has its own tab. The tab label is the role word. The `coordinator` tab is tab 1.
- A coordinator handoff starts the next coordinator below the active coordinator pane.
- An agent name is `<project>-<role>-<n>`, for example `tenantext-scout-2`. The pane label starts with that name.

A role is an order of preference with fallbacks, not a set of limits. Each role prompt starts with "The task has priority". The researcher and the scout are both context gatherers with the same tools; the researcher starts with the web and the scout starts with the local machine. For the web, both use the web tools of the harness. A machine file can put optional entries before them, for example a search MCP server or a desktop browser skill; `skills/herdr/SPAWN.md` explains the entries. `spawn.py` removes no tool unless `--strict` is given, except the desktop tools of the computer-use module for the read roles, and starts each Claude Code session in the `auto` permission mode.

The skill ships no model choice. Optional `~/.config/herdr-skill/models.json` supplies defaults per role and harness; `models.example.json` shows the shape.
Optional `~/.config/herdr-skill/model-table.json` maps short names such as `opus5.5xhigh` to a harness, an account and a model ID (an exact model ID is never looked up); `model-table.example.json` shows the shape, and `skills/herdr/SPAWN.md`, "Model table", gives the rules.
`XDG_CONFIG_HOME` replaces `~/.config` when set. A named model skips the file, except for the level of a table name with no level; a requested thinking level wins.
With no model from these, `spawn.py` starts no Pi or Claude pane (exit 2); only agy starts with its own default model.

The Claude Code plugin ships the skill, `/tenantext:spawn_agent`, `/tenantext:handoff_coordinator` and `/tenantext:free-review`; plugin users do not need the installer. A Pi profile of the kit `install.sh` gets the commands under both names; see [the commands of the herdr skill](../../docs/herdr-setup.md#the-commands-of-the-herdr-skill).
Install at user level for Pi or Claude Code without the plugin:

```bash
skills/herdr/install.sh
```

The installer makes `~/.agents/skills/herdr` a link to `skills/herdr` of the checkout, links it into `~/.claude/skills/` and `~/.pi/agent/skills/`, and links the commands `/spawn_agent`, `/handoff_coordinator` and `/free-review` to `commands/` of the skill: into `~/.pi/agent/prompts/`, and into `~/.claude/commands/` unless an installed `tenantext` plugin ships the command and `enabledPlugins` of `~/.claude/settings.json` does not turn it off. A real directory at `~/.agents/skills/herdr`, or a real file at the path of a command link, moves to a backup name beside it first. Another link or entry at the path of a command link stays, with one `skipped:` line. A pull of the checkout updates the installed skill at once. Pi can find the skill in more than one place; its user directory has priority, so Pi loads the linked folder. The tools and skills of the roles are a catalog in `skills/herdr/resources.json`. Each entry has an ordered list of locations; the launch uses the first one that is present and leaves out an entry that is absent. A machine file at `~/.config/herdr-skill/resources.json` adds or replaces entries for one machine; `resources.local.example.json` shows the format. No entry is required: an entry that is absent does not stop a launch.

Tests need no Herdr server:

```bash
python3 -m unittest discover -s skills/herdr/tests
```

## License

MIT
