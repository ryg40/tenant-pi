# In-tree packages

`packages/tenantext` holds the source of the optional Pi package. `packages/openviking-pi` holds a vendored copy of the OpenViking extension for Pi; it is the `openviking` memory module. `packages/agentcore-pi` holds the AgentCore Memory extension for Pi on the shared memory core: recall before each typed prompt and the confirmed propose tool `agentcore_propose`; it is the optional `agentcore` memory module. `packages/agentcore-memory-core` holds the shared memory core for several people: the contract, its implementation and the review CLI.
`packages/agentcore-claude` holds the Claude Code plugin of the shared memory: a recall hook and an MCP server with the propose and review tools. <!-- edition:full-line -->
`packages/agentcore-memory-admin` holds the registry script of the shared memory, an owner tool. `packages/memory-chain` holds the memory chain in shadow: one scoped memory search before each Pi prompt, which measures and adds nothing to the prompt.
The memory chain does the same for Claude Code. <!-- edition:full-line -->
`packages/walkr` holds Walkr Compare and Feedback with its skills and prompts for Pi and other agents; it is the optional `walkr` module.
Each package has its own license metadata, tests and documentation. Each package names its Node range in the `engines` field of its `package.json`. Tenantext pins `@types/node` to a version of the Node line of that range.

## Kit components

Each extension and each skill of the packages is one component in `config/manifest.json`. The components `coordinator-skills` and `knowledge-skills` each hold several skills. The source kind is `tree`: `{"kind": "tree", "path": "packages/<name>"}`. The core install loads every component of `packages/tenantext`: `install.sh` names the package directory in the profile settings. The qualification of the kit resolves and loads each extension and skill of that package in a profile of `install.sh`, with no session and no `node_modules` of the package. Observed with Pi 0.99.1: a profile with the extension and skill components tested on that version starts and loads the extensions after `npm ci --ignore-scripts` in `packages/tenantext`; without that step the load fails on the missing `yaml` module. Not verified: the same on the kit pin in `config/manifest.json`, key `runtime.piVersion`, or on a clean client. This observation does not cover `resources`. Not verified: a profile with `resources` starts and loads the extension.

`config/manifest.json` holds the path, the resource paths, the requirements, the status and the gaps of each component, and each folder under `packages/` holds the code of one package.

Facts of the components:

- `herdr-watch` starts a task session in a Herdr pane, or prompts a pane, and delivers the reply as a task notification. In Pi with the component, the watch is the default way to start a task session and to prompt a pane. The `herdr` command, Python 3 and the herdr skill scripts are host tools that the kit does not install. [The extension document](../packages/tenantext/docs/herdr-watch.md) names its tools. Not verified: a load of the component with the kit pin, and a live session with a Herdr pane.
- An `unverified` component names its gaps in the manifest: the facts that no test proves.
- `openviking` is a memory module and one `pi install` line: its local-file source is `packages/openviking-pi/index.ts`. See [the memory modules](memory-modules.md).
- `herdr` holds the skill only. The Herdr application is a host tool: the kit does not install it. See [Herdr and the question tool](herdr-setup.md).
- `questions` is not an in-tree package. Its source is the npm package of its `source.spec` in `config/manifest.json`, at an exact version. Its entry names its gaps. The settings template of the core install declares it.
- A profile declares each package one time in `settings.packages`. The `source` of Tenantext is the absolute package directory path; OpenViking and AgentCore use their `index.ts` files. A package entry with filters loads only the named resources; see [the package README](../packages/tenantext/README.md#one-extension).
- The profile depends on the location of the kit. If you move the kit, change the paths of `settings.packages`.
- The `env` list of each component in `config/manifest.json` names the environment variables that it reads. `coordinator-skills` sends its token to the API of the issue tracker; see [the issue tracker document](agents/issue-tracker.md).
- `ops-footer` and `doctor` import files of other extensions of the package. The import of a file does not need the other component to be enabled. The only runtime import of `ops-footer` is a file import of `context-meter/service.ts`. `ops-footer` and `context-meter` exchange ownership events. The manifest keeps `context-meter` as a requirement of `ops-footer`: this is a safe choice, not a proven need. Not verified: the behaviour of `ops-footer` and `doctor` when the other extensions are off.
- `end-turn-dialog` reminds a coordinator to open the question tool for ready dummies actions. [The module guide](guides/modules.md) gives the limits and the off switch.
- `goal` adds `/goal <text>`: at each turn end, Pi sends the goal back to the model until a `GOAL-MET:` line. [The module guide](guides/modules.md) gives the limits and the record file.
- `report-colors` fades the context text below Owner and Agent actions in Pi. Each bullet mark lines up with the first letter after the label. Only the display changes.
  agy sets its own indent. <!-- edition:full-line -->
- `next-prompt` shows one faint next-action suggestion in the empty Pi editor, read from the final dummies report, with no model call. [The extension document](../packages/tenantext/docs/next-prompt.md) names its conditions and its setting. Not verified: the suggestion with the editor of another extension.
- `command-rules` blocks a shell command that matches a deny rule, with the reason as the tool result. The rules are in `packages/tenantext/shared/command-rules.mjs`.
  The Claude Code plugin applies the same rules with a `PreToolUse` hook. <!-- edition:full-line -->
- `context-window`: At session start and on model selection, `TENANTEXT_CONTEXT_WINDOW` can lower the window only for `TENANTEXT_LIMITS_MODEL` (`provider/model`). Other models keep their configured windows. Switching back restores the pane limits. Neither setting changes the profile.
- `settled-compact`: The default is 400,000 tokens after a run settles, except in print and JSON modes. `TENANTEXT_COMPACT_AT_TOKENS` changes this default. `0` or `off` disables it. For `TENANTEXT_LIMITS_MODEL` only, `TENANTEXT_PANE_COMPACT_AT_TOKENS` instead triggers a summary at a completed turn, even during a run.
- `hide-huggingface` hides Pi's built-in Hugging Face provider from `/login`, `/model`, `/scoped-models`, and `pi --list-models` by registering a native replacement with no auth methods and no models. It makes no network request.
- `bench-meter` shows speed bars below the editor for Pi benchmark runs: decode, prefill and draft acceptance of the last request, the session maximum and token-weighted average of decode and prefill, and the run time. It is off unless Pi's command line loads it with `-e` or `TENANTEXT_BENCH_METER` is `on`. It only reads events and writes one `bench-meter` session entry for each model request. The catalog default is off. [The extension document](../packages/tenantext/docs/bench-meter.md) lists the files that a benchmark VM copies.
- `cross-session-recall` stores each interactive input in one SQLite store of the user and seeds the Up/Down history of the editor from it. [The extension document](../packages/tenantext/docs/cross-session-recall.md) names the store, its variable `CROSS_SESSION_RECALL_DIR` and the commands. The package test composes it with `next-prompt` on a fake editor. Not verified: a load of the component with the kit pin.
- `resources` adds the `/resources` command. The command shows the extensions, skills, prompts and MCP servers of the agent directory, turns each one on or off, and saves named profiles. `docs/resources.md` has the command and the settings syntax. The component declares no environment variable. It follows the reviewed resource settings syntax. Not verified: a load of the component with the kit pin.
- The extensions of `packages/tenantext` need no `node_modules/` at load time. OpenViking and AgentCore need `npm ci --ignore-scripts` before their first start; see [the memory modules](memory-modules.md).
- `memory` is the memory viewer: a read-only web app for the memories of several memory systems. It was a separate container app with its own sign-in; in the kit it is a local module with no container, no proxy and no separate sign-in. servr protects the viewer with its login. It is no Pi package: servr, the local server of the `servr` module, starts it as its section `/memory/`. It needs Node 24 and `npm ci --ignore-scripts --omit=dev` (the AWS SDK of its AgentCore source); `install.sh --with memory` runs that step. `npm test` in the package runs its unit tests, which need no network; 2 live checks are skipped. See [memory](guides/modules.md#memory).
- `walkr` provides Compare and Feedback, from a fork of Human Review 0.8.2 that moved into the kit on 2026-11-10. The release tag `portable/20261122-548259a` is the last release with the retired modes. It keeps its own license file, change log, glossary and tests in `packages/walkr`. It needs Node 20.19 or later and has no runtime dependency; `npm ci --ignore-scripts` installs the two packages that its tests need. The planning skills `walkr-wayfinder` and `walkr-grill-me` use Feedback. Its skills and prompts are templates: `install.sh --with walkr` runs the Walkr setup, which writes them for Codex, the shared agents folder and the Pi profile.
  The setup also writes them for Claude Code. <!-- edition:full-line -->
  See [walkr](guides/modules.md#walkr). `npm test` in the package runs its tests; 2 of them need `HUMAN_REVIEW_TEST_PI_PACKAGE` and are skipped without it.
- `agy-codemode` (full edition only) is the codemode MCP server of the kit for `agy`: the tools `codemode_read` and `codemode` run a script in the QuickJS sandbox of `@earendil-works/pi-codemode` that calls the MCP tools of the servers of a Pi profile, with the MCP client `@earendil-works/pi-mcp`. It is no Pi package and no manifest component: `scripts/kit_agy.py` writes its `agy` entry with the modules `agy` and `mcp-codemode`. It needs Node 22.19 or later and `npm ci --ignore-scripts --omit=dev`; `install.sh --with agy,mcp-codemode,<your other modules and AWS rows>` runs that step. `npm ci --ignore-scripts` and `npm test` in the package run its tests, with no network. See `packages/agy-codemode/README.md` and [codemode in agy](guides/modules.md#codemode-in-agy). <!-- edition:full-line -->
- `heliumpublic` (`packages/heliumpublic`) holds the skill `heliumpublic` and the Python 3.11+ standard-library CLI `scripts/heliumpublic` for a configured remote Helium browser seat over SSH. `install.sh --with heliumpublic` adds it to the profile and links `~/.local/bin/heliumpublic`.
  It also links the skill for Claude Code (and for `agy` with `--with agy`). <!-- edition:full-line -->
  See [the package README](../packages/heliumpublic/README.md) and [heliumpublic](guides/modules.md#heliumpublic).
- `confluence` (`packages/confluence`) holds the skill `confluence` and the Python 3 standard-library wrapper `scripts/confluence-kit` for the `confluence` command of confluence-cli, which the user installs; the kit ships no code of confluence-cli. The wrapper runs `confluence` read-only and refuses each change and delete unless its environment holds `TENANT_CONFLUENCE_WRITES=1`; the skill tells the agent never to set that variable and never to call `confluence` directly. This guards against mistakes and is not a security boundary: for a hard limit, give the session a Confluence account or API token that can only read. The read commands `export`, `attachments --download`, `convert -o` and `edit -o` write local files, also over an existing file. `install.sh --with confluence` adds the package to the profile and links `~/.local/bin/confluence-kit`.
  When `~/.claude` exists, it also links the skill. <!-- edition:full-line -->
  See [confluence](guides/modules.md#confluence).
- [Commandr](../packages/commandr/README.md) (`packages/commandr`) is a standalone Node 24 command, not a Pi package. The manifest lists the command under `resources.commands`. The [installer](guides/modules.md#commandr) links the command without starting a mode. The package needs no npm dependencies. Run `npm test` in its directory for the offline TypeScript tests, which also cover `commandr export`, and `python3 -B -m unittest discover -s heavy/tests` for the tests of `commandr heavy`. The same with `watch/tests` tests `commandr watch` and `commandr fleet`, and with `copy/tests` it tests `commandr copy`.
- `agent-mail` (`packages/agent-mail`) holds the Python 3.11+ standard-library command `agent_mail.py` (agent mail as entries of the private development tracker), the skill `agent-mail`, and the Pi extension `extensions/agent-mail`.
  It also holds the Claude Code plugin of the check hooks in `claude-code/` with its folder marketplace `.claude-plugin/marketplace.json`, and the `agy` rule `agy-rules/agent-mail.md`. <!-- edition:full-line -->
  `install.sh --with agent-mail` adds it to the profile, writes a copy of the command beside the kit `.gitleaks.toml` and links `~/.local/bin/agent_mail.py`.
  With Claude Code, it also links the skill and installs the plugin. <!-- edition:full-line -->
  `--with all` leaves it out. It has no dependency: `npm test` in the package runs the hook tests with `node --test`, and `python3 -m unittest discover -s tests` runs the command tests. See [the package README](../packages/agent-mail/README.md) and [agent-mail](guides/modules.md#agent-mail).
- `servr` (`packages/servr`) also holds an optional static SvelteKit front-end app in `packages/servr/app/` (SvelteKit 3.5, Svelte 5, Vite 8, Effect Schema 4.2, exact pins in `package.json` and `package-lock.json`). `servr build` builds it with Node 24 into `~/.local/share/tenant-servr/app/<source hash>/` and switches `current` in one rename; no build output stays in the checkout. `install.sh --with servr` runs `servr build --if-needed` when Node 24 and `npm` are available, and keeps the classic pages otherwise. `npm ci --ignore-scripts`, `npm test` and `npm run typecheck` in `packages/servr/app` run its offline unit and build tests. See [the package README](../packages/servr/README.md).

## Decision-server credential

`context-meter` reads the variable named by `nextMoveKeyEnv`; its default is `TENANTEXT_NEXT_MOVE_KEY` (source reading).
The key goes in the Bearer header of a POST to `nextMoveUrl`, when that URL is set.
The default URL is empty.
The component also sends session counters and the last 300 characters of the last user message, after whitespace normalization (source reading).

Not verified: these requests in a Pi profile.

## Tenantext (`packages/tenantext`)

Tenantext is a Pi extension suite.
It has a Claude Code plugin under `claude-code/`. <!-- edition:full-line -->
The package README is `packages/tenantext/README.md`.

| Item | Value |
| --- | --- |
| Source | `packages/tenantext` |
| Claude Code plugin | `claude-code/`; `build-skills.py` builds each skill that `config/manifest.json` declares for the package, from the package sources | <!-- edition:full-line -->
| License | MIT, `packages/tenantext/LICENSE`; third-party notices in `packages/tenantext/THIRD_PARTY_NOTICES.md` and `packages/tenantext/licenses/` |

<!-- edition:full -->
### Claude permission profile

Tenantext's Claude plugin ships the user-only `/claude-mode` command and the shared controller for the optional `tenant-claude` launcher.
The selections are Default, Auto and YOLO. Auto uses Claude's classifier; YOLO requests `bypassPermissions`.
The saved selection affects future launcher sessions only, not the active conversation, ordinary `claude`, or Herdr.
The controller writes a dedicated `permission-profile.json`, not global Claude settings or credentials.

The launcher has a standalone opt-in installer. From the kit root:

```sh
node packages/tenantext/claude-code/install-launcher.mjs
```

It preserves unrelated `~/.local/bin/tenant-claude` entries and selects no mode.
The main `install.sh` remains unchanged. The plugin directory already belongs to the package's shipped file set.
See [the command interface and safety boundaries](../packages/tenantext/docs/claude-code.md#tenant-claude-permission-profile) before selecting a mode.
<!-- /edition:full -->

### Accounts

The profile launcher includes [`tenant-pi account`](../packages/tenantext/docs/accounts.md). It selects a Codex account for this host and updates Herdr Role models. With `--sync` at the end, `login` and `use` also run on each connected herdr-core machine.
It also selects a Claude account. `tenant-pi account login antigravity` signs in on this host and refreshes the quota rail. <!-- edition:full-line -->

<!-- edition:full -->
### Claude accounts

`claude-account` keeps the logins of up to three Claude subscription accounts and switches the live login of Claude Code. It changes only the login data, so all accounts share one set of memory, settings and sessions. Install its link from the kit root:

```sh
node packages/tenantext/claude-code/install-launcher.mjs --account
```

`claude1`, `claude2` and `claude3` start Claude Code with the login of slot 1, slot 2 or slot 3, so saved accounts can run at the same time with the same setup. Install their links from the kit root:

```sh
node packages/tenantext/claude-code/install-launcher.mjs --slots
```

See [Claude accounts](../packages/tenantext/docs/claude-accounts.md) for the commands, the store, the slot launchers and the quota rows.

### Claude status line

`packages/tenantext/claude-code/scripts/statusline-pi-footer.mjs` renders the Pi operations footer as the Claude Code status line and saves the session context window metadata in `~/.cache/claude-pi-footer/session-<id>.json`. Install or remove it with the standalone opt-in script from the kit root:

```sh
node packages/tenantext/claude-code/install-statusline.mjs plan
node packages/tenantext/claude-code/install-statusline.mjs apply
node packages/tenantext/claude-code/install-statusline.mjs remove
```

It backs up an existing `settings.json`, records ownership in `tenantext/tenant-kit-statusline.json`, and keeps any user-owned `statusLine` unless `--replace` is passed. The main `install.sh` remains unchanged. See [Claude Code status line](../packages/tenantext/docs/claude-code.md#claude-code-status-line).

The same script adds the keys of the Claude Code panel of the `tenantext` plugin to `<claude-dir>/keybindings.json`: `meta+e` (alt+e) and `ctrl+x e` for the effort switch. It keeps each binding of the user, adds no binding for a key that is bound to another action, and records its own bindings in `tenantext/tenant-kit-keybindings.json`; `remove` deletes only those. The panel shows the waits of the herdr skill above the prompt; the Claude status line has no watch row. See [Claude Code panel](../packages/tenantext/docs/claude-code.md#claude-code-panel).
<!-- /edition:full -->

### Publish set

`PUBLISH_DIRS` in `scripts/publish_check.py` publishes tracked package files except installed dependencies and build output.
A maintainer can keep reviewed private-copy exclusions in an optional list; see [publishing](publishing.md#adding-a-file-to-the-portable-set).
The list and the excluded files are absent from a portable copy. No list is necessary there.

`docs/publishing.md` describes the rule format.

`PATTERN_ALLOW` in `scripts/publish_check.py` holds the exact text of reviewed package lines that match a token pattern of the publish check and hold no secret, for example a line that names an environment variable. An exception is the exact line text in one file, not a line number. A changed line is a new finding.

### Tests

Run the tests from the package directory. `npm ci` reads the committed `package-lock.json`.

```sh
cd packages/tenantext
npm ci --ignore-scripts
npm test
npm run typecheck
```

The three Pi packages (`@earendil-works/pi-coding-agent`, `@earendil-works/pi-ai`, `@earendil-works/pi-tui`) are optional peer dependencies. The lock file does not install them. Test files and the typecheck import them, so link them from the host Pi installation first. `G` is the `@earendil-works` directory of the global Node modules:

```sh
mkdir -p node_modules/@earendil-works
ln -sfn "$G/pi-coding-agent" node_modules/@earendil-works/pi-coding-agent
ln -sfn "$G/pi-coding-agent/node_modules/@earendil-works/pi-ai" node_modules/@earendil-works/pi-ai
ln -sfn "$G/pi-coding-agent/node_modules/@earendil-works/pi-tui" node_modules/@earendil-works/pi-tui
```

`python3 scripts/check.py` runs these suites when a file of the package changes, and `--all` runs them always. Without the dependencies or the links, it fails with a line that points to this step.

A host can have more than one global Node modules directory, with a different Pi version in each. The links decide which Pi the tests use, so read the version of the linked package before a run:

```sh
node -p "require('./node_modules/@earendil-works/pi-coding-agent/package.json').version"
```

Two tests need Pi `1.0.1` or later, because they compare the project MCP override with the code of Pi. One is in `test/resources-inventory.test.ts`; its name ends with `agrees with the Pi loader`. One is in `test/resources-writers.test.ts`; its name ends with `as Pi does`. Observed: with links to a Pi `0.99.1`, these two tests fail while the remaining package tests pass. Pi `0.99.1` has no project override, and its `updateMcpServerConfig()` has no fourth parameter. With links to Pi `1.0.2` and with links to Pi `1.0.3`, the package tests pass. The fix is new links to a Pi `1.0.1` or later. It is not a change of the tests.

A Pi from `npm install --prefix <dir>` without `--global` has the three packages side by side in `<dir>/node_modules/@earendil-works`. Link each one from there.

`scripts/publish_check.py` ignores each `node_modules/` directory, so `packages/tenantext/node_modules/` can stay. A tracked file under `node_modules/` fails the check with `tracked_in_node_modules`.

## AgentCore Memory extension (`packages/agentcore-pi`)

This package connects Pi to the shared AgentCore Memory of several people. It changes no local memory store.
OpenViking stays the primary memory. AgentCore is an optional module: one `pi install` line, and `AGENTCORE_MEMORY_CONFIG_FILE` at the start of Pi.
The extension recalls before each typed prompt and adds the tool `agentcore_propose`, which writes only after the person confirms.
See [the memory guide](memory-modules.md#agentcore-memory), [the security document](shared-memory-security.md) and [the package README](../packages/agentcore-pi/README.md).

| Item | Value |
| --- | --- |
| Source | Own code at `packages/agentcore-pi/index.ts`, loaded after OpenViking as a local-file source. |
| License | The repository MIT license covers this code. |
| Dependency | None of its own. It imports the core `packages/agentcore-memory-core` by a relative path; the lock file of the core installs `@aws-sdk/client-bedrock-agentcore`. |
| Configuration | The person config file. The start line names it in process-local `AGENTCORE_MEMORY_CONFIG_FILE` and removes an inherited `AGENTCORE_MEMORY_CONFIG`. No credential is rendered. |
| Credentials | The AWS profile that the person config names, else the default AWS SDK credential chain. |
| Capture | None. The capture switch of the prototype is removed. |

After approval, install the dependencies of the core from the kit root:

```sh
npm --prefix packages/agentcore-memory-core ci --ignore-scripts
```

The package tests need no AWS credential, SDK installation, or network. They use a fake core:

```sh
node --test packages/agentcore-pi/tests/
```

One test loads `index.ts` with the real core in a separate process. It runs only when `packages/agentcore-memory-core/src/index.mjs` exists, and it sends no AWS request.

Not verified: live AWS calls, IAM enforcement, clean-client installation, or loading this package in a Pi session.

## AgentCore memory core (`packages/agentcore-memory-core`)

The core of the shared AgentCore Memory for several people. It is a library, not a kit component: no manifest entry names it. The Pi extension and the registry script import it by a relative path.
The Claude Code plugin imports it the same way. <!-- edition:full-line -->
The review CLI is part of the package.
The contract is `src/types.ts`; `src/index.mjs` implements it. The package also holds the review CLI `bin/agentcore-memory.mjs` and offline tests with fake clients.
The design and its security review are in [the shared memory security document](shared-memory-security.md). The package README is `packages/agentcore-memory-core/README.md`.

| Item | Value |
| --- | --- |
| Source | `packages/agentcore-memory-core`, own code. |
| License | The repository MIT license covers this code. |
| Dependency | `@aws-sdk/client-bedrock-agentcore` at the exact version of `package.json`, with a lock file. The packages that import the core get the SDK through it. |
| AWS actions | `RetrieveMemoryRecords`, `ListMemoryRecords`, `BatchCreateMemoryRecords` and `BatchUpdateMemoryRecords`. No delete action. |
| Tests | `npm --prefix packages/agentcore-memory-core ci --ignore-scripts`, then `node --test packages/agentcore-memory-core/tests/`. No AWS credential, no network. |

Not verified: the core against a live store, until the live proof of the shared memory.

<!-- edition:full -->
## AgentCore memory Claude Code plugin (`packages/agentcore-claude`)

A Claude Code plugin for the shared AgentCore Memory of several people. A `UserPromptSubmit` hook recalls records for each prompt. A stdio MCP server `agentcore-memory` has the propose and review tools; the package README names them. Both import the core package; the plugin holds no AWS logic. It is not a kit component: no manifest entry names it.
The package README is `packages/agentcore-claude/README.md`. The security review is in [the shared memory security document](shared-memory-security.md).

| Item | Value |
| --- | --- |
| Source | `packages/agentcore-claude`, own code. |
| License | The repository MIT license covers this code. |
| Dependencies | `@modelcontextprotocol/server` and `zod` at the exact versions of `package.json`, with a lock file. The core package brings `@aws-sdk/client-bedrock-agentcore`. |
| Core | Imported by the relative path `../agentcore-memory-core/src/index.mjs`. The plugin works only when Claude Code loads it in place, for example with `--plugin-dir`. |
| Confirmation | The permission dialog of Claude Code. Each tool that writes carries `anthropic/requiresUserInteraction`. The plugin ships no permission allow entry. |
| Kill switch | `AGENTCORE_MEMORY_DISABLE=1`. |

Install the core and the plugin from the kit root, then load the plugin for one session:

```sh
npm --prefix packages/agentcore-memory-core ci --ignore-scripts
npm --prefix packages/agentcore-claude ci --ignore-scripts
claude --plugin-dir packages/agentcore-claude
```

The package tests use a fake core and need no AWS credential and no network:

```sh
node --test packages/agentcore-claude/tests/
```

Not verified: the plugin with the real core, and every live AWS call.
<!-- /edition:full -->

## Memory chain (`packages/memory-chain`)

One fixed, read-only memory search before each eligible user prompt of Pi.
Claude Code gets the same search. <!-- edition:full-line -->
It runs in shadow only: it writes one record line for each prompt and adds nothing to the prompt. The package is the optional module `memory-search` (default off): `install.sh --with memory-search` adds the package to the profile.
With `agy`, it also gives `agy` the skill and the rule of the package. <!-- edition:full-line -->
See [memory-search](guides/modules.md#memory-search).
The package README is `packages/memory-chain/README.md`. It gives the switch file, the stores and their scope, the time budget, the block limits and the shadow record.
The package also holds an on-demand search for Pi: the tool `memory_find` calls the native store tools `openviking_find` and `memory_search` and reads the personal wiki `~/.llm-wiki` with the reader of the command, in parallel (`wiki_recall` only as the fallback when the vault cannot be used; that fallback searches its layered vault, which can hold a project page), ranks all their hits (the decider takes up to 32 candidates) with one question to the local decision model on loopback, and returns at most 4 excerpts and 6 pointers in at most 3,000 characters. The short skill `memory-search` points the model at the tool. The tool registers in each mode of the switch; a profile loads the package only with the module `memory-search`.
For any shell, the on-demand command `node <clone>/packages/memory-chain/scripts/search.mjs -- '<query>'` (an absolute clone path from another folder; the query is one single-quoted Bash word) searches all OpenViking memories of the user, all Hermes facts and the personal wiki `~/.llm-wiki`, ranks the hits with the same decider module and prints one block of at most 1,600 characters.
Claude Code uses the same command; the plugin skill `memory-search` names it. <!-- edition:full-line -->
The Pi tool reads the same personal wiki, not the layered project vault of `wiki_recall` (only its fallback does), and reads OpenViking and Hermes through the active native store tools, so it sends what they send (the query to the OpenViking server). The wiki reader sends nothing; only the fallback `wiki_recall` can send the query to a remote embedder of the wiki. Both read more than the automatic shadow search; the project scope rule covers only the automatic run.
The owner command `node packages/memory-chain/scripts/usage-report.mjs` prints the usage ledger: one row for each memory system or harness and day, with five separate token numbers. `packages/memory-chain/scripts/extraction-alarm.mjs` is the hourly check of failed and waiting OpenViking extractions; its user units are in `packages/memory-chain/systemd/`, and the operations footer shows its alarm.
The owner command `node packages/memory-chain/scripts/replay.mjs --sample <file> [--out <file>]` shows the chain block beside the current recall for each prompt of a sample file. The current recall there is the vendored OpenViking recall with the Pi peer options and no session id.
It is not the recall of the Claude Code plugin. <!-- edition:full-line -->

| Item | Value |
| --- | --- |
| Source | `packages/memory-chain`, own code. |
| License | The repository MIT license covers this code. |
| Dependencies | None. It imports the OpenViking helpers of `packages/openviking-pi/shared/` by relative path. |
| Load | Only in place from the kit clone: the package folder in the `packages` list of a profile (`install.sh --with memory-search` adds it; its `pi` key names the extension and the Pi skill folder `pi-skills`), or the Pi file `packages/memory-chain/index.ts` with `pi -e` for one session. |
| Load (Claude Code) | `claude --plugin-dir packages/memory-chain`: the hook and the skill of `skills` | <!-- edition:full-line -->
| Switch | `${XDG_CONFIG_HOME:-~/.config}/tenant-pi/memory-chain/settings.json` with `mode` `off` or `shadow`. No file means `off`. The optional key `agentDir` names the Pi agent folder of the on-demand command. |

The package tests use isolated stores and a fake OpenViking server on loopback:

```sh
cd packages/memory-chain && npm test
```

Not verified: a live Pi session with the switch on.
Not verified either: a live Claude Code session with the switch on. <!-- edition:full-line -->

## AgentCore memory admin (`packages/agentcore-memory-admin`)

The registry script of the shared AgentCore Memory. It is an owner tool, not a kit component: no manifest entry names it, and no profile loads it. It renders, from the private registry of the owner, one IAM user and one inline policy per person, the person config, the two service policies, the offboarding plan, the purge of rejected records and the one-time migration of the old owner namespace.
A dry run is the default and changes nothing. Only the coordinator runs the apply step, with the owner's admin login, after a dry run and the owner's word.
The design and its security review are in [the shared memory security document](shared-memory-security.md). The package README is `packages/agentcore-memory-admin/README.md`.

| Item | Value |
| --- | --- |
| Source | `packages/agentcore-memory-admin`, own code. The script is `bin/registry.mjs`. |
| License | The repository MIT license covers this code. |
| Dependency | `@aws-sdk/client-iam`, `@aws-sdk/client-sts` and `@aws-sdk/client-bedrock-agentcore` at the exact versions of `package.json`, with a lock file. |
| Core | Imported by the relative path `../../agentcore-memory-core/src/index.mjs`, for the shared rules of ids, namespaces, the registry and the person config. |
| Registry | The tracked `registry.example.json` holds example people only. The private registry stays outside every repository. |
| Credentials | The admin profile with `--apply --profile <admin>`; a dry run without `--profile` makes no AWS call. |

Install the dependencies and run the tests from the kit root:

```sh
npm --prefix packages/agentcore-memory-admin ci --ignore-scripts
node --test packages/agentcore-memory-admin/tests/
```

The tests use fake IAM, STS and memory clients. They need no AWS credential and no network.

Not verified: every apply step against IAM and the live store, until the live proof of the shared memory.

## OpenViking extension (`packages/openviking-pi`)

A vendored copy of the OpenViking memory extension for Pi. It sends session turns to an OpenViking server and adds memories from that server to each prompt. The package README is `packages/openviking-pi/README.md`; `DESIGN.md` beside it describes the modules.

| Item | Value |
| --- | --- |
| Source | `packages/openviking-pi`, vendored from a fork of OpenViking's `examples/pi-coding-agent-extension`. The banner of [the package README](../packages/openviking-pi/README.md) records the fork commit, the upstream merge base, the package version, the changed files and the behaviour changes. |
| License | Apache-2.0 covers upstream `examples/`; its `examples/LICENSE` is vendored as `packages/openviking-pi/LICENSE`. The OpenViking repository root uses AGPL-3.0. |
| Node | The `engines` range of the package is wider than the kit range. |
| Dependency | `@modelcontextprotocol/client` at the exact version of `package.json`, from the committed `package-lock.json` |
| `shared/` | Committed source: `examples/memory-plugin-shared/sync.mjs` copies `examples/agent-hook-plugin/lib/`, including `flow/`, at the same commit. It is not build output, and no rule of `scripts/publish_check.py` treats it as build output. |
| Kit module | `openviking`; fields, consent, outputs and the refresh steps are in [the memory modules](memory-modules.md#openviking-what-the-vendored-source-does) |

The banner also separates the fork changes from the kit changes, the vendored licence and the generated shared files.

### Install step and tests

A profile loads the package by its path. Install its one dependency in the clone before the first start:

```sh
cd packages/openviking-pi
npm ci --ignore-scripts
```

The package has a test suite under `tests/`; `package.json` has no `test` script.
Use `scripts/pi_update.py qualify` from the kit root to install isolated candidate dependencies and run every package test.
The lifecycle tests need the candidate Pi SDK, beyond the one runtime dependency installed above.
The qualifier selects candidate session and transcript helpers explicitly. It excludes no test file.
The tests use local copies of the fork’s temporary home helpers. They need no external checkout.

The files under `scripts/` are not repository checks: `e2e-live.mjs` and `e2e-live.sh` need a live server, a Pi and a model.
`setup.mjs` writes credentials to `~/.openviking/`.

Historical evidence from Pi 1.1.0: the local-file `packages` entry resolves and loads the OpenViking extension.
At that version, the kit test checks the installed resolver and rejects the former directory form. A no-model start confirms `/viking` registration.
With the Pi pin from `runtime.piVersion` in `config/manifest.json`, the package tests pass in isolated qualification.
A network-blocked resolver and factory-load check also passes.
It checks the selected file source, rejects the directory source, and confirms registration without starting a live session.
The package stays at its kit path for dependency resolution. The profile needs no wrapper or extra file.
Full strict OpenViking typing still reports baseline diagnostics: missing JavaScript declarations, recall-option typing, and MCP schema typing.
The lifecycle callback passes strict typing against Pi 1.2.0; the unchanged baseline diagnostics remain outside that proof.
Capture, recall and tools against a live server remain unverified.

Not verified: a profile connected to a live server, and `npm ci` on a clean client.
