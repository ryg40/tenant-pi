# Memory modules

A memory module stores or sends text of your sessions. Install one only after you agree to that.

| Module | Stores | Sends | Model calls of its own |
| --- | --- | --- | --- |
| `hermes` | Session index and memory files under `<profile>` | Nothing | Yes with the package defaults; see [the Hermes config file](#the-hermes-config-file) |
| `wiki` | Pages and metadata in the personal vault `~/.llm-wiki/`, or `$WIKI_HOME/.llm-wiki/` | Recall text in each prompt to the model provider; with embeddings, page text to the embedding endpoint | Only for an ingest task, with the session model or `taskModel` |
| `openviking` | A pending queue and a recall ledger under `~/.openviking/` | Each turn to the OpenViking server; tool results only with `captureToolResults` | No |
| `agentcore` | Nothing | Each typed prompt to AWS for recall, and each proposal that the person confirms | No |
| `memory-search` | Nothing | The query of a `memory_find` call to the OpenViking server through `openviking_find`, and to the decision model when one is set up | No |

**Before the first start with a module**, do its step:

- `hermes`: write [the Hermes config file](#the-hermes-config-file).
- `wiki`: read [an existing vault](#an-existing-vault), then choose [the wiki settings](#the-wiki-settings).
- `openviking`: read [what it captures and which server gets it](#before-you-start-openviking).
- `agentcore`: do [start and setup](#start-and-setup), which includes the install.

**To install one**, do [the modules with pi install](../INSTALL.md#modules-with-pi-install) for your profile: it has the preparation and the `pi install` line. For `hermes` and `wiki`, `install.sh --with` does the same. For `memory-search`, see [memory search](#memory-search).

**To remove one**, run `remove` with the same source and [the launcher of your profile](../POST_INSTALL.md#after-the-install). It changes only that profile and deletes no stored memory. For the clone in `~/tenant-pi` and the profile `main`, use only the line of your module:

```sh
"$HOME/.local/bin/main" remove "$HOME/tenant-pi/packages/openviking-pi/index.ts"
"$HOME/.local/bin/main" remove "$HOME/tenant-pi/packages/agentcore-pi/index.ts"
```

The kit writes no setting of a memory module: it starts with the defaults of its package, and you change them in the profile. Not verified: live capture behaviour.

**The packages.** The npm packages are `pi-hermes-memory` and `@zosmaai/pi-llm-wiki`. Their `pi install` lines have the exact version that the kit reviewed, the `source.spec` of `config/manifest.json`. `pi update --extensions` does not move an exact version; see [the module versions](../UPDATE.md#the-module-versions). Pi loads the in-tree packages `packages/openviking-pi` and `packages/agentcore-pi` from their `index.ts` in the clone, so keep the clone in place.

## Hermes: what the pinned source does

Installing Hermes at all is local capture: no config switch disables all capture. The background reviews make model calls, and you can turn them off.

### The Hermes config file

Without `<profile>/hermes-memory-config.json`, the package defaults turn on review every 10 turns or 15 tool calls, correction detection, the flush on compaction and on shutdown, and auto-consolidation. Each of them makes model calls. This file keeps local capture only. Write it with mode 600 before the first start with the module:

```json
{"reviewEnabled": false, "correctionDetection": false, "flushOnCompact": false, "flushOnShutdown": false, "memoryOverflowStrategy": "reject", "autoConsolidate": false}
```

Set a switch to `true` only when you accept the model calls.

Warning: in a profile that is not the default of `pi`, a review can write its memory into the default profile. See the subprocess review in [the source facts](#hermes-source-facts) first.

The file leaves these settings at their defaults:

- `usageHitTrackingEnabled` is on. It counts in the SQLite store how often the `memory_search` tool of the model recalled each entry.
- `skillsEnabled` is on. With `false`, the package registers no `skill_manage` tool, contributes no skill directories and drops the skill guidance from the memory policy.
- `sessionIndexExclude` is `[]`. It excludes first-level session directories by exact name or `*` pattern during bulk discovery, and ignores invalid entries with a warning. It is not a privacy boundary: it does not exclude explicit-project scans, active-session indexing or rows that are indexed already.

Unknown keys are ignored, and absent keys take the defaults (`loadConfig()`).

### What Hermes costs with review on

Each review trigger, detected correction, compaction or shutdown flush, and consolidation run costs one completion. A subprocess adds a separate Pi start each time.

- **Choose the review model** with `llmModelOverride` (an exact `provider/id`) and `llmThinkingOverride`. When the registry cannot resolve it, review goes on with the active session model and its cost (`review-memory-ops.ts`, `resolveReviewModels`).
- **Review off** disables every automatic path. The commands `/memory-consolidate`, `/memory-interview`, `/learn-memory-tool`, and `/memory-index-sessions` stay registered and can still call a model when you run them.

### Hermes source facts

Source: `pi-hermes-memory@0.11.0`, `src/config.ts`, `src/paths.ts`, `src/index.ts`, `src/handlers/pi-child-process.ts`, `src/tools/memory-search-tool.ts`.

| Behaviour | Source fact | Note |
| --- | --- | --- |
| Local capture | `message_end` schedules live session indexing into `<agent dir>/pi-hermes-memory/sessions.db`; `session_shutdown` indexes the finished session; `session_start` schedules a backfill under `<agent dir>/sessions`, and `/memory-index-sessions` reads `PI_CODING_AGENT_SESSION_DIR` when set. Bulk discovery skips files without a session header. Memory tools write `MEMORY.md`, `USER.md`, and `projects-memory/<project>/` under the agent directory. | A new profile has no sessions to backfill. |
| Storage scope | `AGENT_ROOT` is `PI_CODING_AGENT_DIR` or `~/.pi/agent`. Memory, skills, the SQLite store, and project memory all live under it. Legacy migration only moves `<agent dir>/memory`, which a new profile does not have. | The stores belong to one profile. `projectsMemoryDir` must stay a single segment under the agent directory. |
| Memory context | At start, the markdown sync reads only the global files and the current project. On Pi 0.86 and later, the memory context goes into `appendSystemPrompt`. | |
| Direct review | `reviewTransport: "direct"`, the default, uses `ctx.modelRegistry` and the parent's auth. | When it fails, the subprocess review runs. |
| Subprocess review | The child runs `pi -p --no-session --model <override> --thinking <level> --no-extensions -e <own index.ts> -e <childExtensionPaths...> -e <detected auth adapters>`. On Linux and macOS, it calls plain `pi`. A kit launcher puts the default `pi` first on `PATH`, and that launcher sets its own `PI_CODING_AGENT_DIR`. So the child can use the default profile and its memory, not yours. With the switches of the config file off, no automatic child starts. It gets only the three memory write tools (`--tools memory_add,memory_replace,memory_remove`) and no MCP tool (`--exclude-tools 'mcp__*'`). | Observed with Pi 0.99.1: `--no-extensions` also drops built-in extensions (Pi `docs/settings.md`, Resources). A `llama.cpp` memory model needs `builtin:llama.cpp` in `childExtensionPaths`; a `litellm-codex`, gateway, or `openai-codex-2` model needs an absolute path, which the user points at the Tenantext `codex-accounts` extension of the clone. The kit does not check what the path names. |

**The native addon.** The package uses the native module `better-sqlite3`. Observed with version 13.0.3 and npm 11.19.0 on Linux x64: the module loads from its prebuilt binary `prebuilds/linux-x64.node`; npm runs no install script and compiles nothing. Only when no prebuilt binary fits the platform and the Node version, a build from source needs a compiler toolchain. npm 11 does not start that build on its own. The kit does not check that it loads on the host. Not verified: a prebuilt binary for macOS and for other platforms, and a build from source in a profile.

**The peers.** 0.9.9 lists `@earendil-works/pi-tui` under `dependencies`; 0.10.0 lists it under `peerDependencies`, and the override script makes no change (observed). After a `pi install` line, run `scripts/patch_extension_peers.mjs` for the folder of the same profile, as in [the modules with pi install](../INSTALL.md#modules-with-pi-install); see [host peer overrides](host-peer-overrides.md).

### Hermes version changes

- **0.9.10** adds four keys: `consolidationChunking` (off), `consolidationChunkChars`, `usageHitTrackingEnabled` (on) and `consolidationUsageSignals`.
- **0.9.11** changes `src/index.ts` and the store files, not `config.ts`: the tool limits of the subprocess, the markdown sync at start, and two store columns for the recall counts.
- **0.10.0** adds the key `skillsEnabled`, but no subprocess tool, model call, telemetry or download; `package.json` changes only its version. Also new: a Windows path of the SQLite migration and a refusal of a `memory_replace` that would duplicate an entry.
- **0.11.0** adds `sessionIndexExclude`. Against 0.10.0, the verified tarball changes no dependency (`better-sqlite3 ^13.0.3`, `strip-ansi 7.2.0`), install script, storage path, database schema or switch for background model calls, and needs no settings migration. Non-session JSONL files are skipped after a bounded header read, and BOM-prefixed sessions now parse correctly. Shutdown stops new live-index timers and suppresses only the intentional database-close warning.

Isolated Linux x64 probes load 0.11.0 in Node Pi 1.5.2 on Node 24.21.0 and in compiled Pi-Bolt 1.2.1 (Bun 1.4.3, Node compatibility 26.3.0). Both write and search a synthetic memory through the package tools, with background model calls off and network calls blocked. The fresh install, with lifecycle scripts disabled, resolves `better-sqlite3` to 13.1.1 and `strip-ansi` to 7.2.0. The SQLite package requires Node 22 or later and includes Node-API prebuilds; both runtimes load the Linux x64 binary. The Hermes pin does not freeze its dependency ranges. Not verified: existing-store upgrades, live background review, other platforms or compiled-in extensions.

## Wiki: what the pinned source does

### The wiki settings

The wiki reads the `llm-wiki` section of `<profile>/settings.json`. First do [the vault check](#the-vault-check): each start, also a quiet one, moves a doubled vault one level up.

A quiet start for an existing vault:

```json
{"llm-wiki": {"ambientPersonalVault": false, "trajectories": false}}
```

With `ambientPersonalVault: true`, the package default, the first session start creates the personal vault, and each prompt gets recall from it, in each working directory.

With `ambientPersonalVault: false`, no `WIKI_HOME`, no project vault and no doubled vault, nothing in the wiki writes without an agent tool call. Recall injection, the session notice, and the periodic reminder pass the same ambient gate. A project vault or a trusted project settings file opens it again.

| Key | Effect |
| --- | --- |
| `taskModel` | Selects the model for ingest and synthesis; unset means the session model. Set it only when you accept background model calls. |
| `trajectories` | Off unless `true`; the capture tools are not registered when off. |
| `autoRecall` | With `false`, the extension injects no recall before a prompt. Without the key, recall is on when the ambient gate is open. |
| `verificationStaleDays` (from 0.13.1) | The age in days after which `wiki_lint` reports a page as not verified; default 90. Lint only reports it. |
| `taskThinkingLevel` | None: the reviewed package version does not read it. |
| `taskModelApiKey`, `embeddingApiKey` and their base URLs | Credentials. Write no key value into the settings. For embeddings, use an environment reference or a fixed non-secret placeholder; see [wiki embeddings](#wiki-embeddings). |

Other keys of the section: `notices`, `semanticWeight`, `recallLinksThreshold`, `recallSkillInlineMax`, `synthesisLanguage`, `synthesisMaxTokens`, `wikilinkValidation`, `customTypes`, `taskModelBaseUrl` and `taskModelApiKeyEnv`.

**The project file wins.** `loadTaskConfig` reads `<agent dir>/settings.json`, then the project `.pi/settings.json`. A trusted project can set `ambientPersonalVault`, `trajectories`, or a task model above your profile; project trust is a start-time choice, and `--no-approve` does not grant it.

### An existing vault

An existing vault is a `.llm-wiki` directory with a `config.json`. A new profile of the same account uses an existing `~/.llm-wiki/` with no extra setting: each profile of the account shares the vault.

**Which vault a session uses.** The first match wins:

1. The directory where you start Pi, when it has a `.llm-wiki/` (or the older `.wiki/`), also with `WIKI_HOME` set.
2. `WIKI_HOME`, when it is set and not empty.
3. The nearest parent directory with a vault, except the personal vault.
4. The personal vault in the home directory.

Warning: in another directory, the same profile can read, write or send the pages of another vault. Do [the vault check](#the-vault-check) there before you start Pi.

Warning: when `WIKI_HOME` decides and has no vault, the first session start makes a second vault there, with each value of `ambientPersonalVault`. The existing vault stays unchanged and unused. When the shell exports the variable and you want the vault of the home directory, start Pi without it in a directory with no project vault in it or above it, for example `env -u WIKI_HOME "$HOME/.local/bin/main"` for the profile `main`.

Warning: embeddings with a model label other than the label in `meta/embeddings.json` make the next write tool send each page to the endpoint again and overwrite each stored vector. The write of the store is not atomic. To keep a store, leave the embedding settings off, or give the exact model label of the store.

Warning: the tool `wiki_bootstrap` with no `root` makes a project vault in the working directory. On an existing vault it rewrites `config.json` and `WIKI_SCHEMA.md`. Not verified: no run; the code only (`lib/tools.ts`, `lib/bootstrap.ts`).

#### The vault check

Before the first start with the module, find the vault. Run the commands in the shell and the directory where you will start Pi. They open no file:

```sh
w="$(printenv WIKI_HOME)"
d="$(pwd -P)"
if [ -e "$d/.llm-wiki" ] || [ -e "$d/.wiki" ]; then root="$d"
elif [ -n "$w" ]; then root="$w"
else
  root="$HOME"
  while [ "$d" != / ]; do
    d="$(dirname "$d")"
    if [ "$d" -ef "$HOME" ]; then continue; fi
    if [ -e "$d/.llm-wiki" ] || [ -e "$d/.wiki" ]; then root="$d"; break; fi
  done
fi
echo "vault root: $root"
ls -d "$root/.llm-wiki" "$root/.wiki"
ls -d "${w:-$HOME}/.llm-wiki/.llm-wiki/config.json"
```

- **The vault root** is the directory of the active vault of a session here. When both paths of the first `ls` are missing, it has no vault yet. The tool `wiki_recall` also searches the personal vault.
- **A doubled vault.** When the last path exists, the personal vault is doubled. Back it up before you start Pi: each start, in any directory and with each setting, moves the inner vault one level up (`lib/utils.ts`, `migrateDoubledPersonalVault`; the code only).

After an install or an update of the package, check what the first start changed. In the shell of the check, list the vault before and after the start and compare the two lists. On Linux: `find -L "$root/.llm-wiki" -printf '%p %s %T@\n' | sort`. For an older `.wiki/` vault, list `$root` instead.

#### A quiet setup for an existing vault

The setup with the smallest number of writes has `"ambientPersonalVault": false`, no `taskModel`, no `WIKI_HOME` and no embedding settings; see [the wiki settings](#the-wiki-settings). Then a session start with no doubled or project vault writes nothing, and the wiki tools use the vault. The switch stops only the start notice, the reminder and the recall injection.

#### What a session start does to a vault

A doubled vault moves first, as [the vault check](#the-vault-check) says. Then:

| Vault | `ambientPersonalVault: true` | `false`, no project vault and no `WIKI_HOME` |
| --- | --- | --- |
| No vault | Makes the vault | Makes nothing; only `wiki_bootstrap` makes a vault |
| `meta/registry.json` exists, and no page under `wiki/` is newer | Changes no existing file. Makes `meta/qmd/` when that directory is absent, and makes and removes a lock below it | Writes nothing |
| From 0.13.1: a page is newer than `meta/registry.json`, for example after a hand edit or a `git pull`, or the file does not exist, for example in a vault made by hand or by a sync tool | Rebuilds the metadata and starts a reindex. The check runs again before each prompt | Writes nothing |

With embeddings off, the extension reads `meta/embeddings.json` and never writes it.

#### Files that the extension writes in an existing vault

The extension, not the kit, writes these at the given trigger. Paths are relative to `.llm-wiki/`. "Stub" means tool runs with a stub model. "Code" means not verified: the code only.

| Path | Action | Trigger | Setting | Proof |
| --- | --- | --- | --- | --- |
| `meta/qmd/`, `meta/qmd/index.lock/owner.json` | Make the directory; make and remove the lock | Session start | The ambient gate is open: `ambientPersonalVault: true`, a project vault, or `WIKI_HOME` | Start runs |
| `meta/qmd/current`, `previous`, `staging-*`, `swap.json` | Rename, remove | A session start with a swap journal; each reindex | The ambient gate is open; each write tool | Code (`lib/qmd-indexing.ts`) |
| Inner `.llm-wiki/*` | Move one level up, remove the inner directory | Session start | Each | Code (`lib/utils.ts`) |
| `wiki/sources/obs-<date>-<slug>.md` | Make a new page | `wiki_observe` | Each | Stub |
| Other new pages, `raw/sources/SRC-*/` | Make | `wiki_retro`, `wiki_ensure_page`, `wiki_ingest`, `wiki_capture_source` | Each; `taskModel` selects the ingest model | Code (`lib/retro.ts`, `lib/tools.ts`, `lib/source-packet.ts`) |
| `meta/events.jsonl` | Add one line | Each write tool, `wiki_log_event` | Each | Stub |
| `meta/registry.json`, `meta/backlinks.json`, `meta/index.md`, `meta/log.md` | Write the whole file again (temporary file, then rename) | The reindex after each write tool or page edit; `wiki_rebuild_meta`; `wiki_lint`; from 0.13.1 a session start or a prompt when a page is newer than `meta/registry.json` or when `meta/registry.json` does not exist | Each; the start and prompt trigger only with the ambient gate open | Stub; a start run at 0.13.1 |
| `wiki/index.md`, `wiki/log.md`, `wiki/<folder>/index.md` | Write again or make; remove the `index.md` of a folder with no page | The same reindex | Only a vault with `knowledge_format: "okf-0.2"` | Stub |
| `config.json` | Write again one time, to add `vault_id` | The first reindex of a vault with no `vault_id` | Each | Stub |
| `config.json`, `WIKI_SCHEMA.md` | Write again | `wiki_bootstrap` on the vault | Each | Code (`lib/bootstrap.ts`) |
| `meta/qmd/manifest.json`, `meta/qmd/current/index.sqlite`, `index-state.json`, `meta/qmd/documents/**` | Make, update | The same reindex | Each | Stub |
| `meta/embeddings.json` | Write the whole file again; the write is not atomic | The reindex after a write tool; `wiki_ingest`; `wiki_reindex_embeddings` | Only with `embeddingProvider` and a key | Stub |
| `.discoveries/gaps.json`, a report in `outputs/`, repaired pages with backups | Make, write again | `wiki_lint`; a repair only with `auto_fix=true` | Each | Code (`lib/lint.ts`, `lib/legacy-repair.ts`) |
| `raw/trajectories/**`, `wiki/skills`, `wiki/cases` | Make | The trajectory tools | Only `trajectories: true`; off by default | Code |
| `meta/background-reports.md` | Add a section | Each report of a background action (from 0.13.1) | Each | Code (`lib/runtime.ts`, `persistReport`) |
| The topic map page, `meta/map-plan.json` | Make, write again | `wiki_topics_generate`; an ingest that adds pages to a vault with a topic map (from 0.13.1) | Each | Code (`lib/topic-map.ts`) |

A session end, a compaction and the read tools `wiki_recall`, `wiki_search` and `wiki_status` write nothing; the first two wait for pending background tasks. Each prompt with an open ambient gate reads `meta/registry.json`, the pages and the whole `meta/embeddings.json`.

Outside the vault: `/wiki-model` and `/wiki-trajectories` write `.pi/settings.json` of the working directory, and `/wiki-settings` can write the `settings.json` of the agent directory again. Not verified: no run; the code only (`lib/task-config.ts`).

#### How the vault facts were checked

The runs used `@zosmaai/pi-llm-wiki@0.12.5` with Pi 1.1.0; the start runs were repeated with 0.13.1 and Pi 1.9.1, in RPC mode with no provider key, so no model call was possible.

- **The place of the vault** (`lib/utils.ts`, `getPersonalWikiRoot`, `resolveProjectVaultRoot`): start runs with a fixture vault, with an empty home directory and with a `WIKI_HOME`. `PI_CODING_AGENT_DIR` selects the settings files only (`lib/host.ts`).
- **A start with a current registry**: two fixture vaults, one with `knowledge_format: "okf-0.2"`, one without `knowledge_format` and `vault_id` in `config.json`. With `true`, each file kept its SHA-256 and modification time; only `meta/qmd/` was new, and only the time of `meta/` changed. With `false`, nothing changed. 0.13.1 gave the same, with `true` in a vault that the extension made, and with `false` also with a page newer than `meta/registry.json`.
- **A start that rebuilds** (`lib/staleness.ts`, `rebuildIfStale`), at 0.13.1 in an `okf-0.2` vault: once after a new page in `wiki/concepts/`, once without `meta/registry.json`. Each wrote `meta/registry.json`, `meta/backlinks.json`, `meta/index.md`, `meta/log.md`, `wiki/index.md`, `wiki/log.md` and `wiki/concepts/index.md`. The second gave the status "Wiki metadata rebuilt".
- **Embeddings** (`lib/recall.ts`, `lib/embeddings.ts`, `reindexEmbeddings`): tool runs with a stub model. With embeddings off, the store kept its bytes and time, and no embedding request left.

Not verified: a start in interactive mode (the same handler), a tool run from a Pi profile, and a vault that two operating system accounts share, that is a symbolic link or that the account cannot write.

### Switch wiki embeddings off

Wiki embeddings can compete with OpenViking for the same local embedding listener. The doctor warns when both use the same host and port, or when wiki embeddings run beside the enabled `openviking` module. Different URL paths can be one service.

Do not delete the vault or its metadata. The vector store `.llm-wiki/meta/embeddings.json` can stay for later.

1. Back up the profile's `settings.json` and the project's `.pi/settings.json` before editing them.
2. Remove these four settings from the `llm-wiki` section in both files. A blank or `null` project value does not erase a nonempty global value:

   - `embeddingProvider`
   - `embeddingBaseUrl`
   - `embeddingModel`
   - `embeddingApiKey` or `embeddingApiKeyEnv`; remove both if both exist.

3. Keep the other `llm-wiki` settings unchanged.
4. Restart running Pi sessions. The edit alone does not stop current requests: until the restart, sessions can keep old settings and in-flight work. The 0.12.5 and 0.13.1 packages also reload settings at some operation boundaries (source reading).
5. Run `/tenantext-doctor` in the restarted session. Both `wiki_embeddings_on` and `wiki_embeddings_shared_endpoint` should be absent.

Without `embeddingProvider`, the wiki uses keyword search, also with stored vectors, and makes no embedding requests (source reading of 0.12.5 and 0.13.1). Trusted project settings can enable embeddings again; review those settings before a start. The kit never opens or deletes wiki pages or `meta/embeddings.json`.

**What the doctor can tell.** It only reads configuration: no credential field, no authentication test, no embedding request, no fix. An info line means a provider is configured, not that it works. The doctor compares every readable OV endpoint, including the server URL and `embedding.dense.api_base` when available. A client without readable server configuration cannot prove that the services use separate embedding endpoints.

### Wiki embeddings

Warning: HTTP sends page content, queries, and the bearer header without transport encryption. Trust the selected service before you set an endpoint, and check [which vault](#the-vault-check) the session uses: its pages go there. A local endpoint can still forward content to another service. Trusted project settings can override the endpoint and other wiki settings at a start.

Set the provider, the exact model, the base URL, and exactly one authentication key. Use the model name exactly as the gateway names its route, not the upstream model name. An example `llm-wiki` section for a gateway embedding route:

```json
{
  "llm-wiki": {
    "ambientPersonalVault": false,
    "trajectories": false,
    "embeddingProvider": "openai-compatible",
    "embeddingBaseUrl": "https://embeddings.example.invalid/v1",
    "embeddingModel": "example-embedding-route",
    "embeddingApiKeyEnv": "EXAMPLE_EMBEDDING_KEY"
  }
}
```

For a local listener that runs already, for example Qwen3 on llama-swap, use these keys. Replace `8080` with the listener port and `qwen3-embedding` with its configured Qwen3 route name. Use `no-auth-required` only when the listener accepts this fixed bearer placeholder:

```json
{
  "embeddingProvider": "openai-compatible",
  "embeddingBaseUrl": "http://127.0.0.1:8080/v1",
  "embeddingModel": "qwen3-embedding",
  "embeddingApiKey": "no-auth-required"
}
```

**What the wiki then sends:**

- Write-time requests can send page titles, metadata, and up to 8000 body characters (`lib/embeddings.ts`, `buildEmbeddingText`).
- Query-time requests can send search queries when stored vectors exist (`lib/recall.ts`, `searchWikiHybrid`). Repeated queries use a cache. Without vectors or authentication, or after a failure, keyword search stays.
- Backfill needs a call of the upstream tool `wiki_reindex_embeddings`. It can send all existing pages and cost money.

**The keys.** Read from the installed 0.12.5 package and compared with the source of 0.13.1. There, only `embedPages` changes: it sends the pages in batches and writes the store after each batch. Paths are relative to `extensions/llm-wiki/`.

| Source | Verified fact | Note |
| --- | --- | --- |
| `lib/task-config.ts`, `readNamespacedConfig` | The five keys are `embeddingProvider`, `embeddingModel`, `embeddingBaseUrl`, `embeddingApiKey`, and `embeddingApiKeyEnv`. The reader accepts trimmed nonempty strings under `llm-wiki`. Project settings override global settings. | |
| `lib/embeddings.ts`, `resolveEmbedder` | Only `openai` and `openai-compatible` resolve. An absent provider disables embeddings despite ambient credentials. | Use `openai-compatible` for a local or gateway endpoint. |
| The same | Direct key wins, then the named variable, defaulting to `OPENAI_API_KEY`. An empty result silently disables embeddings. | Prefer `embeddingApiKeyEnv` with the name of a variable. Write no key value into the settings. |
| The same | Missing model defaults to `text-embedding-3-small`. Missing base URL uses `OPENAI_BASE_URL`, then `https://api.openai.com`. | Set both keys to avoid these fallbacks. |
| `lib/embeddings.ts`, `createOpenAIEmbedFn` | Every request sends `Authorization: Bearer <key>`. | For an endpoint with no authentication, `embeddingApiKey: "no-auth-required"` is a fixed value, not a secret. It does not remove the header. |
| `lib/embeddings.ts`, `embeddingsRequestPath` | Root becomes `/v1/embeddings`. A path ending in `/v1` gains `/embeddings`; other prefixes gain `/v1/embeddings`. One trailing slash is removed first. | You need not append `/v1`. Query parameters are not forwarded by this upstream request builder. |
| `lib/embeddings.ts`, `embeddingStorePath` | The function fixes storage at `meta/embeddings.json`. Requests contain only `model` and `input`. | No store path, request path, or dimension setting exists. |

Not verified: endpoint compatibility, dimensions, input limits, backfill and retrieval quality.

### Wiki source facts

Source: `@zosmaai/pi-llm-wiki`, `extensions/llm-wiki/index.ts`, `lib/task-config.ts`, `lib/utils.ts`. From 0.13.1, `index.ts` loads the handlers from `extension.ts`. The settings and the facts of this part were read in the source of 0.12.4 and compared with 0.12.5 and 0.13.1. Not verified: a newer version.

- **0.12.5** adds the key `autoRecall` and changes the system prompt of the subagent (`lib/subagent.ts`).
- **0.13.1** changes none of these facts: `lib/task-config.ts` adds only the key `verificationStaleDays`, and `lib/utils.ts` only makes the parent directory in `writeJson`. It adds the metadata rebuild of [a session start](#what-a-session-start-does-to-a-vault), writes the embedding store after each batch, and adds `meta/background-reports.md`. The vault resolution, the bootstrap and the embedding store path are equal.

**The vault root.** `resolveVaultRoot(cwd)` and `resolveProjectVaultRoot(cwd)` give the order in [an existing vault](#an-existing-vault) (read in 0.13.1).

**The resources of the package.** A plain `pi install` line loads each resource that the package declares: the extension, the skill, the `/wiki-*` prompt commands and the MCP server declaration. To load only `extensions/llm-wiki/index.ts`, replace the package entry of `settings.json` with an object that has the filters `"extensions": ["extensions/llm-wiki/index.ts"]`, `"skills": []` and `"prompts": []`. With the reviewed Pi 1.1.0, a filter entry that names the directory `extensions` loads no extension of this package. From 0.13.1 the package also has `extensions/llm-wiki/omp.ts`, the entry of oh-my-pi (`omp.extensions` of its `package.json`); Pi 1.9.1 loads `index.ts`, not `omp.ts` (observed).

**The peers.** 0.12.4 lists `@earendil-works/pi-tui` and `typebox` under `dependencies`; 0.12.5 and 0.13.1 list them under `peerDependencies`, and the override script makes no change (observed). Run the same script as for [Hermes](#hermes-source-facts).

**Known vulnerabilities.** The dependency tree of the package has them. The kit reviewed the package, not its dependency tree.

Warning: do not run `npm audit fix` in the profile; see [the modules with pi install](../INSTALL.md#modules-with-pi-install).

- Observed with 0.13.1, Pi 1.9.1 and npm 11.19.0: `pi install` runs npm with `--no-audit` and prints no audit summary; `npm audit` in `<profile>/npm` reports 6 vulnerabilities, 1 high and 5 moderate. With 0.12.5 and an older Pi: 8 vulnerabilities, 3 high and 5 critical. The count changes with the versions in the registry.
- The `npm warn install-scripts` line names the packages whose install scripts npm did not run, also `better-sqlite3`: 6 packages with `wiki` alone (0.12.5 and 0.13.1), and 7 packages when `hermes` is in the same profile (0.12.5). Not verified: a function of the package that needs one of these install scripts.

## OpenViking: what the vendored source does

Warning: installing the module at all is capture to a remote store. Keep `captureToolResults` off unless you accept the transfer of tool output.

### Before you start OpenViking

- **A server.** The extension needs an OpenViking server with `viking://~` home alias support. The kit starts none.
- **The address.** Check it first, because each turn goes there. Run this in the shell that will start Pi, with the same variables. It sends nothing:

  ```sh
  node -e 'import(process.argv[1]).then(m => { const c = m.resolveConnection("pi"); console.log("turns: " + c.baseUrl + "\ntools: " + c.mcpUrl) })' "<clone>/packages/openviking-pi/shared/credentials.mjs"
  ```

  When it prints another server than yours, do not start Pi. The row Credentials of [the source facts](#openviking-source-facts) says which variable or file decides.
- **The dependency.** The preparation in [the modules with pi install](../INSTALL.md#modules-with-pi-install) runs `npm ci --ignore-scripts` in `<clone>/packages/openviking-pi`; do not repeat it. `package.json` lists `@modelcontextprotocol/client` at an exact version, with a committed lock file. `node_modules/` is not in the tree.
- **The connection.** Use a user or admin key, not a root key, or no tool appears. The kit writes no settings and no credential for the module.

This version does not read a `config.json` that an older version kept beside an installed copy. To keep a choice from it, move the value to the `plugin.pi` section of `~/.openviking/ovcli.conf`.

With `captureToolResults: true`, each tool part goes to the server, capped at `captureToolMaxChars` characters (default 1000000), and the server stores larger output outside the session. Not measured (gap `capture_cost_unmeasured`): the growth of session storage and the effect on memory extraction.

### OpenViking source facts

Source: `packages/openviking-pi`, vendored from a fork of OpenViking's `examples/pi-coding-agent-extension`. The banner of [the package README](../packages/openviking-pi/README.md) records the fork commit, merge base, version, changes and licence scope. The kit copies nothing from outside `examples/`.

| Behaviour | Source fact | Note |
| --- | --- | --- |
| Settings | `loadConfig()` reads no file beside the extension. `shared/config-schema.mjs` declares each setting and resolves it in this order: an `OPENVIKING_*` variable, the workspace file `.openviking/config.json`, the `plugin.pi` section of `~/.openviking/ovcli.conf`, its `plugin` section, the default. | A variable is the first layer, so it wins over each file. For one start, put it in front of the start line, for example `OPENVIKING_CAPTURE_TOOL_RESULTS=true` or `OPENVIKING_RECALL_CONTEXT_TIMEOUT_MS=<n>`. |
| Capture | With `autoCapture` (default on), the extension sends each turn to the server session. Tool result output is sent only when `captureToolResults` is `true` (default `false`). Credential fields and bearer values in tool inputs and outputs are redacted in both states (`lib/capture-utils-local.mjs`). An `s` rule of `captureFilters` also rewrites tool inputs and outputs. The default mode also sends short confirmations, slash commands and long text without the old `captureMaxLength` limit. |  |
| Commits | With takeover off, the plugin commits on compaction and session end. It sends the auto-commit policy to the server with `PATCH /api/v1/sessions/<id>/config` (server v0.4.14 or later). | The defaults are `commitTokenThreshold` 100000 and `commitIdleSeconds` 1800. Idle commits require server support and activation. The schema no longer has `commitKeepRecentCount` or `commitTurnThreshold`. |
| Recall | Before each user prompt the extension asks the server for memories of the caller through `viking://~/memories` and `viking://~/skills` and adds the result to the prompt. | `recallContextTimeoutMs` is an integer from 0 to 600000; 0 keeps the built-in default. `recallEventsDecayProtection` defaults to `30d`. |
| Resume | `loadLocalConfig()` keeps `resumeArchiveInject` on unless a settings layer or `OPENVIKING_RESUME_ARCHIVE_INJECT` sets it. With takeover off, the newest archive overview is added to the prompt after a resume or a compaction. | The fork default is off. `sessionHistoryPointer` also adds a note about the session history by default when capture and MCP are on. |
| Context takeover | `loadLocalConfig()` keeps takeover off unless a settings layer or `OPENVIKING_TAKEOVER` turns it on. Takeover trims history only when the server confirms Working Memory for the commit (`effective_enable_working_memory`). | The kit sets nothing for it. OpenViking server v0.5.0 and later send the confirmation; with an older server, Pi compaction stays. |
| Credentials | The address comes from `OPENVIKING_URL`, then `OPENVIKING_BASE_URL`, then `url` in `~/.openviking/ovcli.conf`, then `server.url` in `~/.openviking/ov.conf`, then `server.host` and `server.port` there, by default `http://127.0.0.1:1933`. `OPENVIKING_MCP_URL` moves only the tools. The key and the identity also come from variables first, then from the files. `OPENVIKING_CREDENTIAL_SOURCE=env` ignores the addresses and credentials of the files. `cli` ignores the connection variables, but not `OPENVIKING_AUTH_MODE`. `OPENVIKING_CLI_CONFIG_FILE` and `OPENVIKING_CONFIG_FILE` move the two files (`shared/credentials.mjs`). | To connect without `ovcli.conf`, export `OPENVIKING_URL` and `OPENVIKING_API_KEY` in the shell that starts Pi. |
| Local state | The pending queue (`~/.openviking/pending/`), the recall ledger (`~/.openviking/pi-recall-ledger/`), the workspace registry and the logs are under `~/.openviking/`. | Not under the agent directory. Each profile of one user shares this state. |
| Tools | The extension registers the MCP tools of the server as `openviking_*` tools after a handshake. A failed handshake does not stop the start. OpenViking rejects root keys on `/mcp` (HTTP 403 since v0.5.2). | A pane that the kit starts has only some of the tools on purpose: see [smaller session starts](../packages/tenantext/skills/herdr/SPAWN.md#smaller-session-starts). Do not add the same server to `mcp.json`: the tools would appear twice. |
| Sealing | `sealSecrets` and `enrollToolSecrets` default to off. Sealing sends input and tool text to the server to replace detected secrets with references. | Sealing needs server v0.5.7 or later. See [secret sealing](../packages/openviking-pi/README.md#secret-sealing) before enabling it. |

The kit installer runs no file of `packages/openviking-pi/scripts/`. `e2e-live.mjs` and `e2e-live.sh` need a live server, a Pi and a model. The wizard `setup.mjs` writes credentials to `~/.openviking/`. The fork doctor expects a standalone extension, so its install check does not detect the kit file source.

### The load path

The `pi install` line declares `<clone>/packages/openviking-pi/index.ts` as a local-file source in `settings.json` `packages`.
Pi 1.1.0 resolves a file source directly as one extension, without directory resource discovery or filters.
The package stays at its kit path, so `npm ci` installs its dependencies beside the extension. No wrapper, copy, extra file or symbolic link is needed.

`DefaultPackageManager.resolve()` in Pi 1.1.0 gave these results with isolated profiles:

| Form | Result | Choice |
| --- | --- | --- |
| Package directory `<clone>/packages/openviking-pi` | No extension. The package has neither a `pi` manifest nor an `extensions/` directory. | Rejected. Filters only narrow discovered resources. |
| Top-level `settings.json` `extensions` with the kit `index.ts` path | One enabled kit `index.ts`. | Rejected. It shares the top-level `extensions` list with built-in extension switches such as `-builtin:mcp`. |
| `<agentDir>/extensions/openviking.ts` linked to the kit `index.ts` | One enabled `extensions/openviking.ts`. | Rejected. It needs a link. |
| `packages` entry whose `source` is the kit `index.ts` file | One enabled kit `index.ts`. | Selected. `pi install` writes it, and the dependency location stays. |

A manifest in the vendored package would break byte equality with the fork.
The extension still adds its bundled skills through `resources_discover` at run time.

### Refresh the vendored copy

This manual step is for the maintainer of the kit: `install.sh --upgrade` and [the kit update pipeline](pi-update.md) do not change `packages/openviking-pi`.

The fork's `sync.mjs` also writes files for other plugins. Keep both trees in the archive. `<openviking checkout>` is a clone of the OpenViking repository and `<commit>` is the reviewed commit:

```sh
work="$(mktemp -d)"
git -C '<openviking checkout>' archive '<commit>' examples agent-plugins | tar -x -C "$work"
(cd "$work" && node examples/memory-plugin-shared/sync.mjs)
```

Then:

1. Copy `examples/pi-coding-agent-extension/` over `packages/openviking-pi/` without `node_modules/`. Remove obsolete fork files. Include all of `shared/`, including `flow/`, and all of `skills/`. Pi imports those files in place.
2. Copy `examples/LICENSE` to `packages/openviking-pi/LICENSE`.
3. Copy `examples/memory-plugin-shared/{test-home.mjs,testing/temp-home.mjs}` under `tests/` with the same relative paths. Point the imported tests at `./testing/temp-home.mjs`.
4. Restore the kit changes in the [README banner](../packages/openviking-pi/README.md), and the change notice in each listed file that allows comments. Keep the exact client pin and lock file, the tool filter, the archive default, user-only recall and their test coverage:

   - **The skills.** Reapply the stop rule in `skills/ov-experience-memory/SKILL.md` and the text on the tools of a kit pane in the three other skills that the banner names.
   - **`shared/doctor-core.mjs`, the HTTP 403 check.** Use `String(msg).toLowerCase().includes("root")` for the check of the file listing. The fork's regular expression matches a local path on the public reader's deny list.
   - **`shared/doctor-core.mjs`, the files.** Keep the same file descriptor for metadata and content in `inspectJsonFile` and `readStateFiles`. Close it in `finally`. Keep missing files distinct from unreadable files. Use the descriptor's modification time when state has no timestamp.
   - **The `--json` report.** Keep `resolved.credentialPresent` and `resolved.credentialFormat` instead of `resolved.apiKey` and `resolved.apiKeyFormat`. Keep key fragments out of the configuration, connection and environment findings too. Keep the text report unchanged. Restore the marker check in `tests/doctor.test.mjs`.
   - **The MCP tool-call timeout.** Keep `mcpToolCallTimeoutMs` and its environment name in `shared/config-schema.mjs`, its type in `config.ts`, and its runtime and declaration in `shared/mcp-proxy-config.mjs` and `shared/mcp-proxy-config.d.mts`. Pass it to `lib/mcp-bridge.mjs`, which uses a 60-second default. The user can set `plugin.pi.mcpToolCallTimeoutMs` or `OPENVIKING_MCP_TOOL_CALL_TIMEOUT_MS`. Keep the timeout tests.
   - **`shared/setup-wizard.mjs`.** Restore the private backup and atomic replacement. Keep the check for concurrent edits and its test in `tests/config.test.mjs`.
   - **`shared/workspace-config.mjs`.** Check that the resolved workspace path still names the open file. Limit the read through that same file descriptor.
5. Update the banner from the fork tag, `scripts/upstream-base` and `package.json`. Replace fork account links with paths in the fork. Keep the kit links, licence scope and shortened fork section. Compare the settings on this page with `shared/config-schema.mjs`. Review the exact lines in `scripts/publish_check.py` (`PATTERN_ALLOW`) against the new source.
6. Run `npm ci --ignore-scripts` in the package directory of each clone. See [the package tests](packages.md#install-step-and-tests) for the Pi dependencies.

## AgentCore Memory

`agentcore` connects Pi to the shared AgentCore Memory of several people. OpenViking stays the primary memory, and neither local store changes. The design, the IAM rules and the security review are in [the shared memory security document](shared-memory-security.md).

Warning: recall sends each typed prompt to AWS for semantic search, and the propose tool sends the text of each proposal that the person confirms. Keep sensitive material out unless the owner approves its transfer.

The owner first does [the owner steps](#owner-steps) and hands over two things: the person config file and the key. For a deployment with one memory for each stage, read [one memory for each stage](#one-memory-for-each-stage) too.

### Start and setup

1. Save the config file at a path outside every repository, and the key in the AWS profile that the config names.
2. When the profile does not have the module, install it once with [the modules with pi install](../INSTALL.md#modules-with-pi-install). Its preparation, `npm ci --ignore-scripts` in `<clone>/packages/agentcore-memory-core`, installs `@aws-sdk/client-bedrock-agentcore` at the exact version of the `package.json` there; the extension package has none. The install line declares `<clone>/packages/agentcore-pi/index.ts`. The extension imports the shared core by a relative path, so keep the clone in place.
3. Start Pi of the same profile with the config file. For the profile `main`:

   ```sh
   env -u AGENTCORE_MEMORY_CONFIG AGENTCORE_MEMORY_CONFIG_FILE="$HOME/.config/agentcore-memory/config.json" "$HOME/.local/bin/main"
   ```

For another profile, change the launcher path. Without a launcher, put `-u AGENTCORE_MEMORY_CONFIG` and `AGENTCORE_MEMORY_CONFIG_FILE=...` into the command of [start without a launcher](../INSTALL.md#start-without-a-launcher).

| Variable | Use |
| --- | --- |
| `AGENTCORE_MEMORY_CONFIG_FILE` | The person config file. Give an absolute path: a relative path resolves against the directory where Pi starts, so a checkout could supply its own file. |
| `AGENTCORE_MEMORY_CONFIG` | An inline value that the core reads before the file. The start line removes it, because an old shell export could replace the file. |
| `AGENTCORE_MEMORY_DISABLE` | The kill switch: with the value `1`, the extension registers nothing. It passes through the start line. |
| `AGENTCORE_PROJECT` | Overrides the project of the working directory. It passes through the start line. |

**The person config file** holds the memory id, the region, the AWS profile, the actor id and the projects of one person. It holds no key. Its fields are `MemoryConfig` in `packages/agentcore-memory-core/src/types.ts`. The registry script renders the file.

**The credentials.** No key goes into a file of the kit. The SDK uses the AWS profile that the person config names, else its default credential chain.

### Recall and propose

**Recall** runs in `before_agent_start`, for a typed user prompt only. A custom-message start and an empty prompt send nothing.

- The extension resolves the project of the Pi working directory: `AGENTCORE_PROJECT`, then the `origin` remote, then the configured directories. An `AGENTCORE_PROJECT` outside the memberships logs one static line per session, and recall runs without a project.
- The core sends one retrieval per namespace: `/shared/`, `/actor/<actorId>/` and, with a project, `/project/<projectId>/shared/`. Recall never reads a proposals namespace or a rejected namespace.
- The records form one hidden context message (`display: false`) with the heading `AgentCore Memory recall`.
- A failed or timed-out call logs one static line and does not block the turn.

**Propose** is the tool `agentcore_propose`. It takes `text` and an optional `projectId`. Without `projectId`, it resolves the project of the working directory.

- The core writes one record into `/project/<projectId>/proposals/<actorId>/` only after the person confirms. The dialog shows the target namespace as its title and the text as its message. Without a dialog, for example in `pi -p`, nothing is written.
- A refusal returns a static code, for example `project_none`, `not_member`, `text_too_long` or `not_confirmed`.
- Only a maintainer of the project moves the proposal into the shared namespace, after a review with the review CLI of the core.

The extension has no capture path: it sends no answer, tool output or turn text. `session_shutdown` closes the core.

### One memory for each stage

A deployment with one memory for each stage, for example `dev` and `prod`, writes one config file for each person and stage, each with its own memory and AWS profile.

- Give the file of one stage in `AGENTCORE_MEMORY_CONFIG_FILE`. A second stage is a second start line with the file of that stage, or a second profile; see [add a second profile](../POST_INSTALL.md#add-a-second-profile).
- Store the key under the profile name of the config file, in the shared credentials file.
- The deployment owns the IAM users; the registry script does not provision them.

When such a config lists projects without `remotes` and `directories`, only by `projectId` and `role`, the working directory gives no project: recall skips the shared records of the project, and a proposal without `projectId` returns `project_none`. Set `AGENTCORE_PROJECT` in the shell that starts Pi, or add `remotes` or `directories` to the projects of the private config file.

### Owner steps

1. Provision the person with the registry script. See [provisioning a person](shared-memory-security.md#provisioning-a-person). The result is one IAM user, one inline policy and one person config file.
2. Hand over the key and the config file. See [key handoff](shared-memory-security.md#key-handoff).

The person saves the file at the `configFile` path and does [start and setup](#start-and-setup).

References: [AgentCore service authorization](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonbedrockagentcore.html)
and [Memory API reference](https://docs.aws.amazon.com/bedrock-agentcore/latest/APIReference/Welcome.html).

Not verified: live recall or propose, IAM enforcement, a Pi session with this package, and a clean-client installation of the core. The entry `agentcore` of `config/manifest.json` names the gaps of the module.

## Memory search

The tool `memory_find` of the module `memory-search` stores nothing. It searches the stores of the other memory modules in parallel: OpenViking through `openviking_find`, Hermes through `memory_search`, and the personal wiki `~/.llm-wiki/wiki/` with its own reader (`wiki_recall` of the `wiki` module is the fallback). For its install, needs and limits, see [memory-search](guides/modules.md#memory-search) in the module guide.

## Distill, review and submit

`scripts/memory_submit.py` sends reviewed records to AgentCore Memory. It does not touch the local stores.

Warning: the owner review is a required gate, and `--send` records the operator's decision to cross it. Remove anything that the owner does not approve for AWS storage.

Warning: dry-run output includes the start of each record. Pending ledger entries contain the full pending text.

### Submit reviewed records

Run the commands in the clone. You need an AWS CLI version with `batch-create-memory-records` and `batch-update-memory-records`. The script uses the AWS login of your shell. It needs no boto3.

1. Distill only the facts needed for recall into a private [candidate file](#the-candidate-file).
2. Have the owner review every source, namespace, and text.
3. Choose the values of both commands: the memory identifier, the region, one `--namespace-allow` for each namespace of the file, [the ledger](#the-ledger-of-sent-records) of this memory and region, and `--update` when the text of a recorded source changed.
   - The submit identity writes only `/shared/` and `/actor/{actorId}/`; see [the global submit by the owner](shared-memory-security.md#global-submit-by-the-owner). For private records of the example person `alice`, add `--namespace-allow /actor/alice/`.
4. Preview the reviewed file with these values. It sends nothing and writes nothing. It prints one JSON line for each batch: with `--update`, creates and updates are separate lines. Check the operation, namespaces, count, sizes and text previews of **every** line: `--send` sends them all. Without a mode flag, the script also only previews:

   ```sh
   python3 scripts/memory_submit.py --dry-run --memory-id mem-EXAMPLE --region us-east-1 --namespace-allow /shared/ --ledger .local/memory-submit-ledger.json .local/reviewed-candidates.md
   ```

5. Only after the owner approves the file and its destination, send it: the same command with `--send` in place of `--dry-run`. After a change, do steps 2 to 4 again:

   ```sh
   python3 scripts/memory_submit.py --send --memory-id mem-EXAMPLE --region us-east-1 --namespace-allow /shared/ --ledger .local/memory-submit-ledger.json .local/reviewed-candidates.md
   ```

6. Keep the private ledger for later skips and updates.

To see the output for synthetic records, preview the sample `config/memory-candidates.example.md`.

**Records of the old namespace.** The one-time migration of the registry script moves the old records of `/owner/{actorId}/` to `/actor/{actorId}/` and deletes the test records. A submit ledger entry of a moved record still names `/owner/{actorId}/`. The script refuses that source with the namespace `/actor/{actorId}/`; use a new source URI.

### The candidate file

JSON input is a list of objects with exactly `source`, `namespace`, and `text`. Markdown input uses one `## ` section per record, with this exact header order:

```markdown
# Reviewed candidates

## Example title
source: wiki://example/notes/convention
namespace: /shared/

The reviewed text starts after the blank line.

Another paragraph belongs to the same record.
```

- A `## ` heading starts a new record, including inside quoted or fenced text. Do not use that form inside record text. The optional preamble is only a `# ` title. The section title is not sent.
- Each source must be a URI without credentials or whitespace, and occurs once in a candidate file.
- The namespace must match an explicit `--namespace-allow` value exactly. Namespace templates are not allowed here.
- A long record splits at paragraph borders into `<source>#part-<n>` ledger entries. A single oversized paragraph is refused. Split it first.

### The ledger of sent records

The default ledger is `.local/memory-submit-ledger.json`, relative to the working directory. It binds each source and part to its memory record, memory resource, region and namespace.

- **Place.** Use a separate ledger per resource and region. The script refuses paths in this repository outside `.local/`. The ledger and request files have mode `0600`. Keep an external ledger private and untracked too. Only one sender may use a ledger at once.
- **A repeated run** skips recorded parts. A recorded source keeps its identity when its text changes: `--update` updates recorded parts and creates new parts. A changed namespace or reduced part count stops for owner review. No old record is deleted automatically.
- **Expiry.** New records do not expire. Updates keep the expiry state.
- **After a failure.** Partial failures save successful IDs and return exit code 2. The next run skips those successes. The ledger journals each batch before sending. An uncertain response needs the same file, order and update mode for an exact retry. Do not edit pending batches by hand. A stale `.lock` needs owner inspection before removal.

Not verified: live AWS CLI output, service idempotency duration, record listing, or record updates. The offline tests never invoke AWS.

## Test coverage

The offline tests of `packages/openviking-pi` and `packages/agentcore-pi` run in the package folders; see [the in-tree packages](packages.md). `scripts/pi_update.py qualify` runs the OpenViking tests and a resolver and factory-load check with the Pi of the qualification.

With Pi 1.1.0, a no-model start of a core and OpenViking profile loaded the extension and handled `/viking`.
The check used an isolated HOME, `PI_OFFLINE=1`, an unreachable local endpoint and a 60-second limit, typed `/viking` after the start and quit with exit code 0. The terminal printed these lines:

```text
[Extensions] user <kit>/packages/openviking-pi
Warning: OpenViking: server not reachable
Warning: No models available. Use /login to log into a provider via OAuth or
Warning: OpenViking: not connected
```

The last warning is the response to `/viking`: it proves command registration without a server connection.

On 2026-12-16, `npm ci --ignore-scripts` passed in `packages/openviking-pi` on a clean macOS client with Pi 1.10.0 and Node 24.

The offline Python suite does not run the vendored package tests. The qualifier uses `runtime.piVersion` in `config/manifest.json`; with its dependencies the package tests pass, including offline SDK lifecycle tests. Its network-blocked resolver and factory-load check confirms registration without a live session.

Not verified:

- For `openviking`: a profile start against a live server, automatic capture and the effect of `captureToolResults` on storage.
- The published `dependencies` of the two npm packages before peer overrides; see [host peer overrides](host-peer-overrides.md).
- Not run: any Pi start with the Hermes package, a wiki tool call from a Pi profile, the `direct` or `subprocess` review against a fixture provider, and the peer override on a fresh install. For the wiki start runs, see [how the vault facts were checked](#how-the-vault-facts-were-checked).
