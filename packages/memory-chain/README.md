# Memory chain

Two parts:

- The shadow chain: one fixed, read-only memory search before each eligible user prompt. It runs in shadow only: it measures what the chain would return and writes one record line. It adds nothing to the prompt. The current recall of OpenViking and the LLM Wiki still supplies the prompt. Beside the search it asks an optional decider whether the prompt needs a memory search, and writes the answer into the line only (see [the gate trial](#the-gate-trial)).
- The on-demand search: for Pi, the tool `memory_find` and the skill `memory-search`; for any shell, the command `scripts/search.mjs`.
  For Claude Code, the MCP tool `memory_find` of the plugin, and the plugin skill `memory-search`, which runs the command. For Antigravity CLI (`agy`), the skill `agy-skills/memory-search`, which runs the same command. <!-- edition:full-line -->
  The model runs it only for a question about earlier work. See [the on-demand search](#the-on-demand-search).

The kit module `memory-search` (default off) loads the package into a Pi profile: `install.sh --with memory-search` adds the package folder to the `packages` list of the profile.
With the `agy` module too, the installer also links the `agy` skill and rule and writes the allow rule of the skill command. The Claude Code plugin is not part of the module. <!-- edition:full-line -->
See [memory-search](../../docs/guides/modules.md#memory-search).

## Parts

| File | Job |
| --- | --- |
| `src/core.mjs` | The chain: one clock, stores in parallel, the scope rule, the ranking step, one block. No import of a harness. |
| `src/stores.mjs` | The stores: OpenViking, the Hermes facts of the project, the approved Hermes global facts, the project wiki. |
| `src/shadow.mjs` | The eligibility rules, the store set of each harness and one run of the chain (`runPrompt`), for the shadow run and the replay. |
| `src/record.mjs` | The shadow record writer. It imports nothing from `packages/openviking-pi`. |
| `src/gate.mjs` | The gate question of the shadow run: one yes-or-no question to the decider for one prompt. See [the gate trial](#the-gate-trial). |
| `scripts/gate-report.mjs`, `src/gate-report.mjs` | The report command of the gate trial. |
| `scripts/replay.mjs`, `src/replay.mjs` | The replay command. |
| `scripts/usage-report.mjs`, `src/usage-report.mjs`, `src/usage-scan.mjs` | The usage ledger and its readers. See [the usage ledger](#the-usage-ledger). |
| `scripts/extraction-alarm.mjs`, `src/extraction-alarm.mjs`, `systemd/` | The hourly check of failed and waiting OpenViking extractions, with its user units. See [the extraction alarm](#the-extraction-alarm). |
| `src/decider-key.mjs`, `src/decider-key.d.mts` | The shared decider key reader: explicit option, private key file, then environment fallback. Used by the ranker, the gate and `packages/tenantext/owner-popup/decider.ts`. |
| `src/decider-rank.mjs` | The decider ranker: `rankWithDecider` and the chain ranker `createDeciderRanker`; also `askNoul`, one yes-or-no question for the gate. No import of a harness or of `packages/tenantext`. |
| `runtime.mjs`, `index.ts` | The Pi extension: a `before_agent_start` handler and the tool `memory_find`. |
| `src/find.mjs` | The search of `memory_find`: the store calls, the parsers, the merge, the ranking step and the fitted result. No import of Pi. |
| `pi-skills/memory-search/SKILL.md` | The short Pi skill that points the model at `memory_find`. Only the `pi` key of `package.json` names this folder. |
| `scripts/search.mjs`, `src/ondemand.mjs`, `src/stores-ondemand.mjs` | The on-demand command, its run and block, and its store readers. |
| `.mcp.json`, `scripts/mcp-server.mjs` | The MCP server of the Claude Code plugin: one tool, `memory_find`, over the on-demand command. See [the MCP tool](#the-mcp-tool-memory_find-claude-code). | <!-- edition:full-line -->
| `skills/memory-search/SKILL.md` | The Claude Code skill of the plugin. Pi does not load it: the `pi` key names `pi-skills` only. | <!-- edition:full-line -->
| `agy-skills/memory-search/`, `agy-rules/memory-search.md` | The `agy` skill with its command wrapper `scripts/search.mjs`, and the always-on rule that says when to use the skill. `install.sh --with agy,memory-search` links them; see [the skill for `agy`](#the-skill-for-agy). | <!-- edition:full-line -->
| `hooks/hooks.json`, `scripts/shadow-hook.mjs`, `scripts/shadow-run.mjs`, `src/hook.mjs` | The Claude Code plugin: one `UserPromptSubmit` hook and its detached child. | <!-- edition:full-line -->
| `src/switch.mjs` | The switch and the folders. It imports nothing from `packages/openviking-pi`. |

The package imports the OpenViking helpers of `../openviking-pi/shared/` by relative path. The Pi extension works only when it loads in place from the kit clone.
The Claude Code plugin has the same limit, for example with `claude --plugin-dir packages/memory-chain`. <!-- edition:full-line -->

The Pi extension loads the helpers only after the switch says `shadow`. In `off`, a missing or renamed helper leaves the Pi extension loaded.
The Claude Code hook does the same: in `off`, a missing or renamed helper leaves the hook silent with exit 0. <!-- edition:full-line -->

The Claude Code hook does not hold the prompt. In `shadow` it hands the hook input to a detached child process (`scripts/shadow-run.mjs`) through a pipe and exits at once. It hands at most 256 KiB (262,144 bytes). It reads a larger input to its end but keeps no more than the cap in memory, starts no child and writes one `skipped` record line. The child runs the chain and the gate question side by side and writes the record line about 2 seconds later at most: the gate stops at 700 ms, inside the 2-second budget of the chain. <!-- edition:full-line -->
The Pi handler does not wait for the shadow run or the gate.

## The switch

`${XDG_CONFIG_HOME:-~/.config}/tenant-pi/memory-chain/settings.json`:

```json
{ "mode": "shadow" }
```

`mode` is `off` or `shadow`. No file, a broken file or another value means `off`. In `off` the chain reads no store and writes nothing. Pi reads the file for each prompt.
Claude Code reads the same file. <!-- edition:full-line -->

The optional key `agentDir` names the Pi agent folder for the on-demand command only, for example `{ "mode": "off", "agentDir": "~/.pi/profiles/<profile>" }`. The shadow run does not read it.

## Eligible prompts

- A user prompt of a primary session. A session with `OPENVIKING_RECALL_COMPRESS=off` is a task session (`spawn.py` sets it) and is skipped.
- On Pi, only a prompt with `messageType` `user`.
- The bypass rules of OpenViking skip a prompt: `bypassSession`, `bypassSessionPatterns`, the drop rules of `recallQueryFilters` and `minQueryLength`.

## Stores and scope

This section is the scope of the automatic shadow run. The on-demand search (the Pi tool and the command) has a wider scope; see [the on-demand search](#the-on-demand-search).

| Store | Pi | Scope |
| --- | --- | --- |
| OpenViking | yes | `peer_scope: "actor"` with the project peer of `workspace-peer.mjs` (git remote, else git root). The chain also asks the legacy peer of the same folder (the path-derived peer of earlier sessions), as the live recall does. A hit under another peer is dropped, also the legacy peer of another folder. A hit outside any peer is a global fact. A refused scope skips the store; the chain never retries without the scope. An explicit peer (`OPENVIKING_PEER_ID`, `actor_peer_id` or `peerId`) is account-wide: the store is left out with the reason `account-wide peer` and sends no request. |
| Hermes project facts | yes | `<agent dir>/projects-memory/<project>/MEMORY.md`. `<project>` is the folder name of the git root, as in Hermes. Repositories with the same root folder name share one store of Hermes project facts; use distinct folder names when you need separate stores. |
| Project wiki | yes | `<project>/.llm-wiki/` or `<project>/.wiki/`. Never `~/.llm-wiki`. Symbolic links are not followed. |
| Hermes global facts | yes | Only the entries in the owner list. |
| OpenKnowledge | no | No read path with access limits exists. The omission line names it. |

In Claude Code, the chain reads only the OpenViking store. <!-- edition:full-line -->

The owner list of global facts is `${XDG_CONFIG_HOME:-~/.config}/tenant-pi/memory-chain/approved-facts.json`:

```json
{ "facts": ["viking://user/<user>/memories/<path>.md", "hermes-global:<16 hex>"] }
```

A file over 128 KB is left out with the reason `file over 128 KB`; in the wiki, only when no other page gives a hit.

The OpenViking request sends `score_threshold` as the live recall does and the headers of `OPENVIKING_EXTRA_HEADERS`. It sends no `session_id`: with a `session_id` the server starts a query expansion with a 5-second limit, which does not fit the 2-second clock.

An OpenViking fact is its URI. A Hermes global fact is `hermes-global:` and the first 16 hex characters of the SHA-256 of the trimmed entry (`hermesGlobalId` in `src/stores.mjs`). No file means no approved fact. The same limits apply to the ranking input, the links and the block.

## The clock and the block

- The clock starts at prompt arrival. The stores run in parallel until 2 seconds minus the time that the ranker declares (`reserveMs` on the ranker function). `testRanker` declares 0, so the stores get the full 2 seconds. A ranker with no valid declaration counts as failed, and the run gives links.
- Late replies are dropped. Duplicate sources are merged.
- With a ranking answer: ranked excerpts, at most 4, with their sources. Without one: links to the ready hits, no excerpts.
- One line names the stores that were left out, and why.
- Nothing ready because a store was late or failed: only `memory search timed out`.
- A store answered with no permitted hit while another store was late or failed: the kind is `partial`, and the block is the omission line.
- At most 3,000 characters, with the header, the labels, the sources, the separators and the omission line counted.

`runChain` applies the scope rule unless its option `scope` is `"on-demand"`. Only the on-demand command sets it; `runPrompt` never does.

The ranker is one function: it takes the permitted candidates and returns their identifiers in rank order. The shadow run and the replay use `testRanker` (score order). `createDeciderRanker({ query })` of `src/decider-rank.mjs` is a decider ranker for this slot: it declares `reserveMs` 900 (two health attempts and the question), sends the candidate text only, and throws on a fallback, so the run gives links.

## The shadow record

One JSON line for each eligible prompt in `${XDG_STATE_HOME:-~/.local/state}/tenant-pi/memory-chain/shadow-<UTC date>.jsonl`. The folder has mode 0700 and the files 0600. The chain removes no record file.

A line holds the time, the harness, the result kind (`full`, `partial`, `links`, `timeout`, or `empty` when every store answered or was left out by rule and no hit is permitted), the status, time and hit count of each store, the ranker status and time, the build time, the total time, the store deadline of the run (`storeDeadlineMs`), the omitted stores, the character count of the block, the selected items as `c<n>` with their scores and lengths, the session id (`session`) and the answer of [the gate](#the-gate-trial) (`gate`). It never holds a prompt, a memory text, a source address, a digest or a key.

- `session`: the session id of the harness: the id of the Pi session manager.
  In Claude Code it is `session_id` of the hook input. <!-- edition:full-line -->
  It is set only when the value is an opaque id of at most 128 letters, digits, `.`, `_` and `-`. In Pi it goes into the line only, not into the bypass rules. The report command links a line to its session file through it.
- `gate`: `{ "p": <probability of yes, 4 decimals>, "ms": <call time> }`, or on a fallback `{ "ms": <call time>, "fallback": "<reason>" }` with no probability.

A line of a version before the gate has no `session` and no `gate`.

<!-- edition:full -->
A sample line (a scratch run; the store found no hit of its project):

```json
{"v":1,"at":"2026-12-09T06:10:45.325Z","harness":"pi","session":"cmp-owner-1","kind":"empty","totalMs":161,"storeDeadlineMs":2000,"steps":{"stores":{"openviking":{"status":"ready","ms":160,"hits":10}},"storesMs":161,"rank":{"status":"none","ms":null},"buildMs":0},"omitted":[{"store":"openknowledge","reason":"no scoped read path"}],"chars":0,"selected":[],"gate":{"p":0.9539,"ms":135}}
```

A hook input over 256 KiB gives a line with only `v`, `at`, `harness`, the kind `skipped` and a fixed `reason` (`input over cap`). It holds no part of the input.
<!-- /edition:full -->

## The gate trial

The gate trial measures whether the decider can tell from the prompt alone that a memory search should run. It changes no prompt and starts or skips no search: the answer goes into the record line only. The text of the tool `memory_find` stays the path to a search, also on a host with no decider.

- When: for each prompt that gets a record line (see [Eligible prompts](#eligible-prompts)). A task session (`OPENVIKING_RECALL_COMPRESS=off`) gets no gate call and no line. The replay asks no gate.
- Question: `askGate` of `src/gate.mjs` sends one `noul` question (a yes-or-no question; the answer is the probability of yes) through `askNoul` of `src/decider-rank.mjs`: "Must an agent search the owner's memory of earlier work, decisions, preferences, hosts, projects and tools before it answers this prompt? Say no when general knowledge, a calculation, new code or the files of the working folder answer it."
- Input: the bare user prompt after the bypass filters, with no task wrapper text and without the OpenViking privacy placeholders, then cut to its last 2,000 characters. The placeholders go first, so a cut never leaves a part of one. In a measurement a wrapper text around the prompt made the answers worse, and a prompt of about 20,000 characters gave HTTP 500.
- Address, key and transport: those of [the decider ranker](#the-decider-ranker): loopback only, default `http://127.0.0.1:9301`, same key sources and order.
- Limit: 150 ms for each health attempt, one retry after a timeout, then 400 ms for the question: 700 ms at most. The gate runs beside the stores of the chain and ends inside their 2-second budget, so the record line still comes about 2 seconds after the prompt at most. The prompt does not wait for the gate.
- Fallback: no key, an address that is not on loopback, a decider that is down, slow or busy, an HTTP error, a bad answer and a prompt with no text after the placeholders are removed give no probability. The line holds the reason instead: `no key`, `not loopback`, `decider down`, `decider slow`, `busy`, `decider http <status>`, `bad answer`, `no query` or `decider error`.
- One decider call at a time in each process: the gate and `rankWithDecider` share the flag `busy`. In Pi the gate runs in the Pi process: a `memory_find` ranking that starts while the gate runs (at most 700 ms after the prompt) takes the fallback `busy`, and a gate that starts during a ranking does too.
  In Claude Code the gate runs in the detached child of the hook and the ranking in the MCP server: each process has its own flag, and the decider server answers the two calls one after the other. <!-- edition:full-line -->

### The report command

```sh
node packages/memory-chain/scripts/gate-report.mjs [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--sessions <folder>]...
```

The command reads the day files of the shadow record from `--from` to `--to` (UTC dates, both included; no option means all). It prints a Markdown table with one row for each cutoff, 0.30 and 0.50: the lines with a probability, the lines that the gate would have searched (a probability at or above the cutoff), the fallbacks, and the lines with a probability split by whether the session called `memory_find` for that prompt. It reads only and writes nothing. It prints counts only: no prompt and no session id. A bad argument prints the usage and exits with 2.

The link to `memory_find`:

- The command finds the session file by the `session` of a line, under the session folders: each `--sessions` folder, else `~/.pi/agent/sessions`, `$PI_CODING_AGENT_DIR/sessions` and each `~/.pi/profiles/<profile>/sessions`, two folder levels deep. A Pi file name is `<time>_<id>.jsonl`.
  With no `--sessions` folder, the command also reads `~/.claude/projects` of Claude Code when that folder exists. The core edition of the kit does not read it. <!-- edition:full-line -->
  A Claude Code file name there is `<id>.jsonl`. <!-- edition:full-line -->
- The prompt of a line is the user prompt of the session file nearest to the arrival time of the line, before or after it, at most 10 seconds away. The arrival time is the time of the line `at` (the end of the run) less its run time `totalMs`. Pi writes the user entry after its `before_agent_start` handlers end, so the entry can come after the arrival and after `at`.
  Claude Code writes it before the hook ends. <!-- edition:full-line -->
- The session called `memory_find` for that prompt when, before the next user prompt, a tool call has a name that ends with `memory_find` (the Pi tool), or a codemode tool call names it in its script.
  The MCP tool of Claude Code counts too. <!-- edition:full-line -->
  A run of the command `scripts/search.mjs` in a shell does not count.
- A line with no session id, no session file or no matching prompt counts as not linked.

The cutoff 0.30 came from 46 test prompts and is not checked on other prompts; the trial gives that check on real prompts.

## The replay

The replay is an owner command. It runs the chain on a sample file and shows, for each prompt, the chain block beside the current recall of OpenViking.

```sh
node packages/memory-chain/scripts/replay.mjs --sample <file> [--out <file>]
```

The sample file is JSON. A ranker comparison can use the same format:

```json
{ "prompts": [ { "harness": "pi", "cwd": "/abs/project/folder", "prompt": "..." } ] }
```

- `harness` is `pi`.
  It can also be `claude-code`. <!-- edition:full-line -->
  `cwd` is the absolute project folder of the prompt.
- The command opens the sample file read-only. It never writes, copies, renames or moves it.
- The chain uses the same stores, scope rules, clock and ranker (`testRanker`) as the shadow run, through `runPrompt`. It runs when the switch says `off` too.
- The prompt rules of the sample harness apply. The task-session marker `OPENVIKING_RECALL_COMPRESS=off` of the replay process does not: a sample prompt stands for a prompt of a primary session. A skipped prompt shows its reason and runs no store and no recall.
- The current recall is the vendored OpenViking recall `buildRecallBlockDetailed` with the OpenViking config of the sample harness and the peer options of the Pi extension, with no session id.
  For a `claude-code` prompt it is not the recall of the Claude Code plugin: that plugin resolves the peer by session and folder, can skip a prompt by session, sends a session id for query expansion, and has its own fallback and rendering. The output says this for each prompt. The command does not call the plugin of the host. <!-- edition:full-line -->
  The chain and the recall of one prompt run one after the other.
- The current recall runs with a fresh memo state: a private state folder (mode 0700, below `TMPDIR`) that the command removes at its end, also after an error and after `SIGINT`, `SIGTERM` or `SIGHUP`. A kill with `SIGKILL` or a crash can leave the folder. At its end the command gives `OPENVIKING_STATE_DIR` back its earlier value.

The output is Markdown. Without `--out` it goes to standard output. `--out` names a new file outside every git repository; the command creates it with mode 0600. Its folder must exist. The command resolves the folder to its real path once, and checks the real folder and each real ancestor: a git work tree, a `.git` folder or a bare repository is refused. It asks `git rev-parse` and also looks for a `.git` entry or the files of a bare repository; when git cannot run, the output says so. An existing path, a symbolic link at the file, a missing folder or a path inside a git repository is refused: the command writes nothing and exits with a code other than 0. The command makes the file after it checks the sample and before the first request. When a run fails after that, the file keeps what was written and a last line that says that the run failed.

For each prompt the output shows its number, harness, project folder and text, the chain result (kind, omission line, the proposed block unchanged as the model would see it, then the items) and the current recall block with its label and item counts. Each chain item has a local label such as `P1.L1` with its `c<n>` id, score, store, source and excerpt. The label maps the `c<n>` id of this run to its source only in this output. Each item has empty marks `Useful` and `Unrelated`, and each prompt has one empty line `Missing facts:`. The command does not read the marks back.

The command writes no record line, no log line, no persistent cache and no file outside its private state folder, except the `--out` file. A prompt, a memory text, a source address or a digest appears only on standard output or in the `--out` file.

## The on-demand search

A search that the model starts for one question. It is independent of the switch: the tool registers in `off` and in `shadow`, and the `before_agent_start` handler and its scope rule stay as they are.

The on-demand search reads more than the automatic run. The command reads all memories of the user in OpenViking, all Hermes facts and the personal wiki `~/.llm-wiki` (see [the command](#the-command-scriptssearchmjs-any-shell)). The Pi tool reads the same personal wiki `~/.llm-wiki` with the reader of the command, not the layered project vault of `wiki_recall`, and reads OpenViking and Hermes through their active native store tools. Only when the personal vault cannot be read does it fall back to `wiki_recall`, whose layered vault can hold a project page. The scope rule of [Stores and scope](#stores-and-scope) covers only the automatic run.

### The decider ranker

`rankWithDecider(query, candidates, options)` in `src/decider-rank.mjs` returns `{ ranked, fallback, reason }`.

- Input: `candidates` is `{ id, text }[]`. It takes the first 20 with a unique id and cuts each text to 200 characters. `options.maxCandidates` sets another count from 1 to 32 (`candidateLimit`); the on-demand searches send up to 32 candidates, so all their hits reach the decider. The automatic run keeps 20. The text is the whole candidate, so the cap is 200 characters in total, title included. It removes the OpenViking privacy placeholders (`{{ov_privacy:...}}` and the path form `{{ov_privacy_..._}}`) from each text and from the query. It resolves no placeholder.
- Request: one `POST /v1/systemone` with one `choice` question over all candidates plus a `none` option, model `pplx-decider-flash-v1.3-Q4_K_M`. The criteria keys are `c1` to `cN`: no candidate id leaves the process. The default address is `http://127.0.0.1:9301`; `options.baseUrl` overrides it only when it passes the loopback check `assertLoopbackUrl` of `src/decider-rank.mjs`.
- Transport: both requests use `node:http` with no agent, to a numeric loopback address (`localhost` maps to `127.0.0.1`). No proxy setting of the process applies. A redirect is not followed: an answer other than 200 is a failure. `checkDeciderHealth` checks its own base URL and returns false for one that is not on loopback.
- Limits: `GET /health` with 150 ms for each attempt and one retry after a timeout (up to 300 ms), then 600 ms for the question. An option can only make a limit shorter; `deciderLimits(options)` gives the two limits and the `reserveMs` of a ranker. One call at a time in each process: a second call while one runs takes the fallback at once (`reason` `busy`). The gate question of the shadow run (`askNoul`) shares the flag.
- Keep rule: a candidate stays when its probability is 0.10 or more, or when it is in the top 2; at most 4 stay. `ranked` holds `{ id, p, rank }` in rank order. A ranked answer also holds `order`, every sent id from the highest probability down; both on-demand searches take their pointers in that order.
- Fallback: decider down, slow, not on loopback, no key, an HTTP error or a bad answer give `fallback: true`, a short `reason`, and the first 3 candidates in the given order with `p: null`. It never throws for these cases.

For each question, the ranker and the gate check these key sources in order:

1. `options.apiKey`, if set. An explicit empty string means no key.
2. The private key file shared with the owner popup. This file takes priority over a stale session environment.
3. `DECISION_API_KEY` in `options.env` (by default, the process environment). Without a key, the client sends no request.

The optional file is `~/.config/owner-popup/decider.key`. An absolute `XDG_CONFIG_HOME` replaces `~/.config`.
The current user must own the `owner-popup` folder and the file. Neither can be a symbolic link.
The folder must not allow group or other writes. The file must be a regular file with no group or other access (for example, mode `0600`).
Use one nonempty line of printable ASCII, at most 4,096 bytes including any final LF or CRLF.
The reader trims surrounding whitespace. A missing file causes no warning.
For an invalid or unreadable file, the reader writes one short reason to standard error without the key, once while the rejected file, folder and reason stay unchanged. It then tries the environment.
On Linux, the reader opens the file through `/proc/self/fd/<fd>/decider.key`; without accessible `/proc/self/fd`, that open gets `ENOENT` and falls back silently to the environment even with a valid file.
On macOS, the reader keeps the folder descriptor open and compares the named folder against it before reading; that check is not atomic against a swap-and-restore before the recheck, though the file descriptor still enforces owner, type and mode checks.
Rotate the file atomically (write a mode `0600` temporary file in `owner-popup` and rename it over `decider.key`) to avoid a partial read. The next request uses the replacement without a restart.

### The tool `memory_find` (Pi)

Input: `{ query: string }`. Output: one text block, the compact JSON of `{ excerpts, pointers, unavailable, partial, fallback, next }`, at most 3,000 characters: at most 4 excerpts of 300 characters, the next 6 hits as pointers (store, id, title; in the decider order, or in the merged order on a fallback), the stores that failed, and `next`, one line of fixed text that says what to do with this result. `src/next.mjs` builds it from the result: with excerpts, answer from them; with only pointers, read the one whose title fits; with no hit and a failed, late or cut store (`unavailable` or `partial`), search one more time with other words, then say that the memory search is not complete (not "nothing known"); with no hit and no failed or cut store, search one more time with other words, then say that the memory holds no answer.
The MCP tool of Claude Code builds its `Next:` line the same way. <!-- edition:full-line -->
The read hint comes only with a hit or a pointer. An empty query returns a text that shows the call form. `src/find.mjs` holds the logic; `runtime.mjs` registers the tool in each mode of the switch.

- It calls two native store tools in parallel through `ctx.executeTool`, so the ranking and the limits of each store stay: `openviking_find` with `{ query, limit: 8, context_type: ["memory"] }` (no `target_uri`) and `memory_search` with `{ query, limit: 8 }`. At the same time it reads the personal wiki `~/.llm-wiki/wiki/` with `personalWikiStore` of `src/stores-ondemand.mjs`, the reader of the command, with the same bounds: the scan can list up to 10,000 page paths, a page read is 128 KB plus one byte, and the reader returns up to eight wiki hits. The owner's vault root can resolve through a link; it resolves one time, the reads stay below the resolved root, and a link below it is skipped. The limit on a replaced file or folder (see [Limits](#limits)) applies to the Pi tool too. The module loads on the first call. Then it calls `rankWithDecider` directly, in the same process, with all hits (up to 24).
- The wiki reader stops reading new pages after 3 seconds (`WIKI_READ_MS`) and keeps the pages that it scored; `partial` then names `wiki`. The limit is cooperative: the reader checks it before each batch of 64 pages and gives the event loop a turn after each batch, so a batch in progress and the excerpts of the top pages still finish. It scores with the first 32 distinct query terms (`MAX_WIKI_QUERY_TERMS`), so a long pasted text cannot make the excerpt choice slow. A page that the reader lists but cannot open or read also makes `wiki` partial.
- A wiki hit id is the page path in the `~/` form, which `read` opens. A page whose file or folder name below the vault root holds a character of `UNSAFE_WIKI_NAME` gets no id and is left out, never cut or rewritten: a control character (line breaks included), a format character (zero-width and bidirectional marks), a surrogate, a line or paragraph separator, a space other than U+0020 (Pi before 1.11.0 changes U+00A0, U+2000 to U+200A, U+202F, U+205F and U+3000 to a plain space in `read`, so the id would name another file), or U+FFFD (a name that is not valid UTF-8). Pi expands a leading `~`, and Pi before 1.11.0 strips a leading `@`, only at the start of the whole path, which is `~/` or `/` here. The command uses the same reader and the same rule.
- Only when the vault cannot be used (no vault folder, a root that cannot be listed, a reader that throws, a module that does not load, or a reply of a bad form: a hit that is not an object with string `source`, `title` and `text`) does the tool call `wiki_recall` with `{ query, max_results: 5 }`; its hit ids are `wiki:<page id>`. A readable vault with no hit, a partial read, or pages that the reader refuses (over 128 KB, a link, an unsafe name) stays local with no `wiki_recall` call: that tool can search its layered vault, another scope, and can send the query to a remote embedder. With `wiki_recall` not active, the wiki store is `unavailable`. The reader and its fallback share one 15-second store deadline: a reader that misses it is `unavailable`, and the fallback gets only the time that is left. The three tool names are literals in `src/find.mjs`; no tool name comes from a hit, a title or the ranker reply.
- Each store call has a deadline of 15 seconds, and the call also stops when the caller aborts. Its signal aborts then, and the tool stops the wait also when the store ignores the abort.
- A store is `unavailable` when its tool is not active in the session (no call then), returns `isError`, has text of an unknown form, claims hits (`Found N ...`) of which none parse, misses its deadline, or its parser throws. The hits that a parser read before a throw stay. An explicit empty reply is an available store with no hit.
- The ranker gets all hits with local ids (`c1` ...) and at most 200 characters of cleaned text for each hit; the lookup ids stay in the process. Only reply entries with a known local id count, each one time. With no usable entry, the excerpts are the first 3 hits of the merged list (the stores in turn) and `fallback` is true.
- A title is cut to 120 characters. A hit with an id over 300 characters is left out; an id is never cut. When the JSON is longer than 3,000 characters, pointers go first, then the excerpts get shorter, then the last excerpt goes.
- A store string over 6,000 characters is cut before the parse. An OpenViking string ends before the last hit header that starts inside the limit, so no half record is parsed. One exception: when the first OpenViking record has a complete header line and a very long body, that record stays, and its excerpt is shorter than the record. `partial` names each store whose string was cut, also when the cut string gives no hit; that store is then in `unavailable` too. `memory_search` of Hermes updates its usage counters for the hits; it changes no memory text.
- A Pi with no `ctx.executeTool` gets a short error text from the tool, not a throw.

Nested calls pass the `tool_call` handlers of other extensions like model calls, so a permission extension can block one store; that store is then `unavailable`.

The skill `pi-skills/memory-search/SKILL.md` names the tool and says how to read the result. `package.json` names its folder under `pi.skills`. The tool also has five prompt guidelines (`promptGuidelines`), which Pi adds to the rules of the system prompt while the tool is active. They hold the core text: call `memory_find` before an answer to a question about the owner's own work, decisions, preferences, hosts, projects, tools or setup; call it also when the prompt already shows recalled memories or wiki links; ask for it as the first tool call, alone in its turn; answer from its excerpts; do not call it when the question needs no stored fact or when the files of the working folder answer it.
The MCP server instructions, the two skills and the `agy` rule share the core text. <!-- edition:full-line -->
Observed with Pi 1.8.0, 17 recall questions and 4 unrelated questions, one session each, no hint in the prompt (the earlier text in brackets): a lower-tier fast model (DeepSeek V4.1 Flash) at thinking `high` called `memory_find` in 8 of 17 sessions (2) and gave 13 right answers (13); a lower-tier model (GPT-6 Luna) at `xhigh` called it in 11 of 17 (4) with 9 right (9). No unrelated question started a search. Of 5 questions that the files of the working folder answer, none started `memory_find`; Luna called `wiki_recall` in 3 of them (4). The text asks for the first call alone in its turn but does not force it: in 3 of the 8 DeepSeek sessions with a `memory_find` call, another tool ran in the same turn. On 5 harder questions that name the owner or a decision and that the files of a small project in the working folder answer (one session each), `memory_find` ran for 1 of them with DeepSeek (1) and for 3 with Luna (1). A Codex model at thinking `high` is not measured with the core text: its gateway refused each try with HTTP 429. With the earlier two guidelines it called `memory_find` in 15 of 17 sessions (3 with no guideline) and gave 13 right answers (9). One search with the tool used about 3,700 characters of context (the skill, the arguments and the result); three direct calls of the store tools used about 11,400.

For a memory question the guidelines ask to run `memory_find` before the start rule of `@zosmaai/pi-llm-wiki` ("Use wiki_recall at the START of every task") and before the other memory tools. That rule stays in the system prompt; `memory_find` calls the wiki store itself. Not every model follows the guidelines each time: in some measured sessions DeepSeek and Luna read the links of the automatic wiki recall, searched the host files or answered from the recalled text. The core text also starts more memory searches for the harder working-folder questions than the earlier text.
Over the six measured models in Pi, Claude Code and `agy`, it started 13 against 8. <!-- edition:full-line -->
A model can then answer from the memory and not from the files of the folder.

`install.sh --with memory-search` adds the package folder to the `packages` list of the Pi settings of the profile, so each session of the profile loads the tool and the skill. For one session, `pi -e <clone>/packages/memory-chain/index.ts` loads the tool without the skill.

### The command `scripts/search.mjs` (any shell)

```sh
node /abs/path/of/the/clone/packages/memory-chain/scripts/search.mjs [--json] [--no-personal-wiki] [--pi-agent-dir <dir> | --pi-agent-dir=<dir>] -- '<query>'
```

It works from any folder when the path names the clone absolutely. It works only in place from the clone, because it imports `../openviking-pi/shared/`.
A copied plugin fails at that import. <!-- edition:full-line -->
The options go first; `--` ends them, and the query is one single-quoted Bash word in which each single quote is written as `'\''`.

<!-- edition:full -->
The plugin skill `skills/memory-search/SKILL.md` runs it in this form, for example:

```sh
node "${CLAUDE_PLUGIN_ROOT}/scripts/search.mjs" -- 'Why does $PATH differ in the owner'\''s profile?'
```
<!-- /edition:full -->

The on-demand scope is wider than the automatic scope. A search that a person or an agent starts on request reads:

| Store | Read | Hit id |
| --- | --- | --- |
| `openviking` | The request of the shadow run without `peer_scope` and without the actor header (one in `OPENVIKING_EXTRA_HEADERS` is dropped, in any letter case): all memories of the user, every peer. Resources and skills are dropped. A redirect is not followed; a redirect or a reply with no result array is `not available`. | The `viking://` URI |
| `personal-wiki` | The pages under `~/.llm-wiki/wiki/` as plain files (up to 10,000 page paths), ranked by the share of the first 32 query terms; the text is the best 200 characters around the terms. The vault root resolves one time (a root that is itself a link is valid), and the reads stay below it. A symbolic link inside the vault is not followed. A page is read up to 128 KB plus one byte and skipped when it is larger. A page with an unsafe name (the rule of [the tool](#the-tool-memory_find-pi)) is skipped. A root that cannot be listed is `not available`. `--no-personal-wiki` leaves it out. | `~/.llm-wiki/wiki/<page>.md` |
| `hermes-facts` | `<agent dir>/pi-hermes-memory/MEMORY.md` and every `<agent dir>/projects-memory/<project>/MEMORY.md`, approved or not. | `hermes:<file>#<n>` |
| `hermes-db` | The table `memories` through its FTS5 index `memory_fts` in `<agent dir>/pi-hermes-memory/sessions.db`, opened read-only. It writes no usage counter, and a search leaves no new file beside `sessions.db`: with no `-wal` file it opens with `immutable=1`; with `-wal` and `-shm` it opens read-only and sees the committed rows of the WAL; any other set of sidecar files is `not available`. | `hermes-db:memories.id=<n>` |

The agent folder is, in this order: `--pi-agent-dir`, `PI_CODING_AGENT_DIR`, the key `agentDir` of the switch file, then `~/.pi/agent`. A missing folder, file or database is `not available`, not an error. The automatic run keeps its scope: `runPrompt` builds its own store set and never uses these readers.

- One run: the stores in parallel for up to 6 seconds (`ON_DEMAND_STORE_MS`; the automatic run keeps 2 seconds), then the decider (`reserveMs` 900). The run goes on as soon as each store has answered. Measured with no model on 17 questions: with 2 seconds at a host load of 80, the personal wiki was late in each search and 12 marked items were found; with 6 seconds at a load of 48, no store was late, 17 were found, and a search took 1.6 to 3.4 seconds. The worst case is one store that never answers: about 6.9 seconds for one search (6 seconds and the decider reserve), and the skill text allows a second search with other words. A slow or failed store goes into the `Not available` line and never stops the run. Each reader cuts the text of a hit to 600 characters.
- Merge: duplicate sources and duplicate texts go (a Hermes fact sits in `MEMORY.md` and in `sessions.db`). Two texts are the same only when the whole text that the reader kept is the same. The list takes the stores in turn: OpenViking, the personal wiki, the Hermes facts, the Hermes database. All of it (up to 32 hits) goes to the decider, so a hit at rank 8 of one store can still rank first. 32 candidates in place of 20 took about 100 ms more decider time in a probe (about 290 ms against 190 ms); the question limit stays 600 ms.
- Rank: `rankWithDecider` with the keep rule above. When the decider is down, slow or has no key, the block holds the first 3 hits of the merged list and the line `Ranking fell back (<reason>)`.
- Block: at most 4 excerpts of 300 characters (store, id, title, text), then at most 6 pointers (store, id, title; the next hits in the decider order, or in the merged order on a fallback), the `Not available` line and the fallback line; at most 1,600 characters. The two notice lines take their room first and always stay. A title is cut to 120 characters; an id is never cut: a hit with an id over 300 characters prints `(id too long)` in its place. When the block is longer, the excerpts get shorter first (to 80 characters), then pointers go, then excerpts. `--json` prints the same fitted fields as one object with `excerpts`, `pointers`, `unavailable`, `fallback`, `reason` and `stats` (times, hit counts and sizes for each store; no text); an id that is too long is `null` there. The JSON envelope and `stats` are extra to the 1,600 characters.
- Exit 0 also when every store or the decider is down. Exit 2 only for a wrong call: no query, an unknown option, `--pi-agent-dir` with no folder or followed by a word that starts with `--` (the form `--pi-agent-dir=<path>` takes any path). The error text is fixed text, the usage line and one example call; it never repeats an argument.
- "Read-only" means the search data: the command changes no memory text, no usage counter and no file of a store, and adds no file beside `sessions.db`.
- It uses the key sources of [the decider ranker](#the-decider-ranker) and the OpenViking settings (`loadOvConfig`) from the environment and the config, and prints no key.
  The OpenViking settings are those of the Claude Code harness. The core edition of the kit reads those of the Pi harness. <!-- edition:full-line -->

<!-- edition:full -->
### The MCP tool `memory_find` (Claude Code)

The plugin file `.mcp.json` starts `scripts/mcp-server.mjs` over standard input and output. The server has one tool, `memory_find` with `{ query: string }`, and server instructions that say when to call it. A call runs the search of [the command](#the-command-scriptssearchmjs-any-shell) in the server process and returns its block (at most 1,600 characters) and one line `Next: ...`, built by `src/next.mjs` from the result, as the field `next` of [the Pi tool](#the-tool-memory_find-pi). An empty query, another tool name or a search that throws give a tool error with fixed text; no error text repeats an argument. The server answers one call at a time, keeps no state and writes no file. It answers `initialize` with the protocol version of the request when it speaks that version, else with the latest one that it speaks. It takes the agent folder as the command does, from `PI_CODING_AGENT_DIR` or the key `agentDir` of the switch file.

Two conditions for the server:

- `node` on the `PATH` of Claude Code must be Node 24: the search needs `node:sqlite`. Under an older Node the server prints one line to stderr at start and one at the first call (the MCP log of Claude Code shows them), and each call is a tool error.
- The plugin works only in place in a clone, as the command does: the server imports `../openviking-pi/shared/`. A plugin folder that is a link to the clone, or a path with a space, works. A copy without that sibling folder prints one line to stderr with the error code, and each call is a tool error.

The skill `memory-search` stays for a shell and for a session with no MCP tools. Observed with a mid-tier model (Claude Sonnet 5.5) at effort `high`, one session for each question; "right" means that the answer holds two thirds of the mark words of the question (a word match):

- Prompt "Search the memory before you answer" (5 questions): with no plugin 3 of 5 answers were right (median 11,824 characters of tool results); with the skill alone the model called the tools of OpenViking and not the skill (2 of 5 right, median 10,031 characters); with the tool it called `memory_find` first in 5 of 5 sessions (5 of 5 right, median 2,923 characters). This measures the choice between tools when the prompt asks for a search.
- No hint in the prompt (17 recall questions and 4 unrelated questions, the server instructions of the core text; the earlier text in brackets): a small model (Claude Haiku 5.5) at effort `xhigh` called `memory_find` in 17 of 17 sessions (5) with 13 right answers (12); a large model (Claude Opus 5.5) at `low` in 10 of 17 (5) with 15 right (13). Opus answered the other 7 from the automatic OpenViking recall. No unrelated question started a search. Sonnet at `medium` called it in 7 of 17 (4) with 12 right (12); a second run of the 17 recall questions gave 8 calls and 13 right. Of 5 questions that the files of the working folder answer, none started `memory_find` with the three models. On the 5 harder questions of the Pi measure, `memory_find` ran for 3 of them with Sonnet (3), 2 with Haiku (1) and 2 with Opus (1). Claude Code loads the deferred MCP tool with `ToolSearch` first, so the text asks for `memory_find` as the first call, but there it is mostly the second call.

### The skill for `agy`

Full edition only.

`agy-skills/memory-search/SKILL.md` tells the model to run `node <skill folder>/scripts/search.mjs -- '<question>'` with `run_command` and `BypassSandbox`: the terminal sandbox of `agy` hides the network and `~/.config`. The wrapper `agy-skills/memory-search/scripts/search.mjs` imports the command of the package, so the result is the block of [the command](#the-command-scriptssearchmjs-any-shell).

The always-on rule `agy-rules/memory-search.md` (five lines) holds the core text of [the Pi guidelines](#the-tool-memory_find-pi) with the skill in place of the tool. Without the rule and the skill, a lower-tier model (Gemini 4 Neon at its low setting) used the OpenViking tools, `okknow` and file reads one by one. Measured with no hint in the prompt (17 recall questions, one session each): with the skill and the rule it ran the command in 17 of 17 sessions; 15 answers were right with the earlier text, and 16 with the core text (that run loaded the new rule from a scratch workspace beside the earlier rule and skill of `~/.gemini/config`); before, 8 of the 15 sessions that gave an answer were right, and 2 sessions ended at a permission prompt for an MCP tool with no answer. With the rule, 5 questions that the files of a small project in the working folder answer (a function, the test command, the port, an environment variable, the start command) started no memory search, with the earlier and with the core text; the model read the files and answered 5 of 5. On the 5 harder questions of the Pi measure, the command ran for 2 of them with the core text and for 1 with the earlier text.

`install.sh --with agy,memory-search,<your other modules and AWS rows>` installs both: `scripts/kit_agy.py` gets the skill folder with `--skill <clone>/packages/memory-chain/agy-skills/memory-search` and then

- links the skill to `~/.gemini/config/skills/memory-search`;
- links the rule to `~/.gemini/config/rules/memory-search.md`, only when the skill place is the kit's link;
- writes the allow rule `command(node <dir>/search.mjs)` into `permissions.allow` of `~/.gemini/antigravity-cli/settings.json`, with `<dir>` the `scripts` folder of the link and of the skill in the clone, and records it in `~/.gemini/config/tenant-kit-allow-rules.json`.

A run with `agy` and without `memory-search` removes the two links and the recorded rule. A skill that the off record turns off for `agy` gets no new link, and the run removes the kit's rule link and allow rule. The Configuratr page does not list the `agy` skill folder, so this off state needs a record that you write by hand in `~/.local/share/tenant-pi/skills-off.json`.

A folder `.agents/skills/memory-search` and a file `.agents/rules/memory-search.md` in a workspace, or in a folder above it up to the root of its repository, also load the skill and the rule for that workspace. The command reads the Hermes facts of the agent folder of [the command](#the-command-scriptssearchmjs-any-shell): set the key `agentDir` of the switch file to a profile that holds `pi-hermes-memory`.
<!-- /edition:full -->

### What leaves the computer

The request to the decider holds the query, the candidates (each at most 200 characters in total, title included, without privacy placeholders; a short hit can fit whole) and the bearer key from [the decider ranker](#the-decider-ranker). It has no candidate id field and no whole file, but a title, an excerpt or the query can still name an id or a source address.

The gate request of the shadow run holds the prompt (its last 2,000 characters, without privacy placeholders), the question text and the same bearer key. It goes to the same loopback address. Without a key it sends nothing.

The client connects only to a loopback address. That address can be a forward on the computer that carries the request in plain HTTP to another host that runs the decision model. The command `scripts/search.mjs` sends the same request; its OpenViking request goes to the configured OpenViking server, as the shadow run does. The tool `memory_find` sends the same ranking request. Its other data transfer is that of the two active native store tools: `openviking_find` sends the query to the OpenViking server of the profile. Its wiki reader reads local files and sends nothing. Only the fallback `wiki_recall` can send the query to an embedder for its embedding when the wiki config names a remote one.

### Limits

- The checks of the personal wiki do not guard against a file or a folder that is replaced after its check, in the command and in the Pi tool. That race is outside the threat model: the same user owns the vault.
- A writer that starts during an `immutable=1` read of `sessions.db` can give that read wrong rows or an error. The search adds no file then too.
- On Linux, `src/decider-key.mjs` requires accessible `/proc/self/fd` to open `decider.key` relative to the checked `owner-popup` folder; without procfs, `ENOENT` falls back silently to `DECISION_API_KEY`.
- On macOS, `src/decider-key.mjs` rechecks `owner-popup` against the open folder descriptor before reading `decider.key`. That check is not atomic against a swap that reverses before the recheck, though the opened file descriptor still checks owner, type and mode.

## The usage ledger

The ledger shows what each memory system and each harness uses. It prints one row for each system and UTC day. It reads only.

```sh
node packages/memory-chain/scripts/usage-report.mjs [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--store <folder>]
  [--litellm-container <name>] [--hindsight-url <url>] [--out <file>]
```

Without dates, the command reports today. `--out` writes the rows as JSON lines to a file with mode 0600. The output holds numbers only: no prompt, no memory text, no session id.

| System | Source | Option |
| --- | --- | --- |
| `claude-code` | `~/.claude/projects`, with the subagents | none | <!-- edition:full-line -->
| `pi` | `~/.pi/agent/sessions` and the sessions of each profile; the recall ledger of the OpenViking extension | none |
| `agy` | `transcript_full.jsonl` of each conversation | none | <!-- edition:full-line -->
| `openviking` | `.meta.json` of each session: the extraction tokens of the server; `Calls` counts sessions | `--store`: the folder that holds the accounts |
| `litellm`, `litellm-embeddings` | The table `LiteLLM_DailyUserSpend`, rows with a successful call only, in a read-only database session | `--litellm-container`: the database container for `docker exec` |
| `hindsight` | `/llm-requests/stats` of each bank | `--hindsight-url`, and the key in `HINDSIGHT_API_KEY` |

- Each row has five separate numbers: uncached input, cache write, cache read, visible output and reasoning. Do not add them into one number: their prices differ.
- `Calls` of `openviking` counts sessions with extraction tokens, not model calls (`†` in the table), because the store has one sum for each session. Do not compute a cost for each call from it.
- `unknown` means that the source does not report the number, or that it was not read. It never means 0. A `*` marks a number that only some calls of the row report; `partial` in the file has the count of these calls.
- A session folder that is absent or not readable gives `unknown`. A line below the table counts files and folders that were not read; the numbers of that system can then be too low. `-` in the recall columns of `pi` means that its recall ledger was not found.
- Hindsight and LiteLLM write 0 for a detail that the model provider does not report. A 0 for cached or reasoning tokens therefore shows as `unknown`, with the sum in the columns without a split.
- `Input, no split` and `Output, no split` hold tokens that a source reports without the split. No token stands in two columns.
- One message id counts one time, also when a resumed session copies it.
- The rows of two systems can hold the same call. For example, a Pi call through the LiteLLM gateway stands in `pi` and in `litellm`. Do not add the systems.
- `Recalls` counts the recall blocks at a prompt. `On notices` counts the blocks for a message that a harness sent: a text that starts with `<task-notification>` or `<herdr-task-notification>`. `Resources` counts the recalled entries with the type `resources`.

Limits: OpenViking keeps one sum for each session, so the whole session counts on the day of its last commit, and the row of a past day can change when a session goes on. A row of the LiteLLM table can hold failed calls beside successful ones; `rowsWithFailedCalls` counts these rows. Hindsight deletes its call records after some days and reports 30 days at most; an older day is `unknown`.

## The extraction alarm

OpenViking writes a marker into each finished archive of a session: `.done`, or `.failed.json` when the archive ended as failed, for example after a failed memory extraction or a cancelled task. The check counts the markers of the last 24 hours. It sets the alarm in four cases:

- More than 2% failed, and at least 2 archives.
- The last 5 archives in a row failed.
- An archive has no marker 2 hours after its messages were written or its retry started. Then the archive waits: see below. An archive whose folder did not change for 30 days does not count: as a rule, it stays from an old crash.
- OpenViking pauses its extraction: its file `session_extraction_pause.json` beside the store folder names an account. A short pause can show until the next hourly check.

In the state file, `alarm` is the verdict on all four cases. `failing` covers the first two, `waiting` is the number of archives of the third, and `paused` is the number of paused accounts.

A waiting archive has no memories yet, and it holds back the later archives of its session. These later archives count as waiting too. The known causes are:

- A pause lasts long. The archive continues after the pause; do not cancel it.
- The model fails for this archive, but it answers other calls. The error decides how long the archive waits:
  - 429, 5xx or a connection error: OpenViking tries for at least 24 hours, then it marks the archive as failed. The wait has no end when fewer than 10 other archives call the model in 24 hours, or when more than 20% of the others have a failed call each day. With few archives, many restarts have the same effect.
  - A timeout, an unknown provider error, 403 or 404: OpenViking marks the archive as failed after 5 counted failures. A failure counts only when the model answered another call after the failure before it.
  - No quota left or a refused sign-in (401): these start a pause at once, see above. They never mark an archive as failed.
  - An error that a retry cannot solve, for example an input that is too large: the archive fails at once and does not wait.

  To end the wait, cancel the `session_commit` task of the archive: `POST /api/v1/tasks/<task_id>/cancel`. The archive then counts as failed, and its messages stay on disk.
- An earlier archive of the same session waits. Find the cause of the oldest waiting archive of the session. If a cancel is necessary, cancel only that archive: a cancel of a later one does not end the wait, and the later one becomes failed.
- The queue is long, for example after a pause or after many retries. OpenViking works on a limited number of archives at a time. Do not cancel them.
- The worker of OpenViking stands still.

An OpenViking image without the pause never changes the pause file. After a change to such an image, delete `session_extraction_pause.json`; if not, the sign `extraction paused` stays.

The check writes one state file, `${XDG_STATE_HOME:-~/.local/state}/tenant-pi/memory-chain/extraction-alarm.json` (mode 0600). It writes nothing into the store. The OpenViking row of the operations footer shows the alarm; see [the footer signals](../tenantext/docs/ops-footer.md#memory-status-stack).

A store that the check cannot read, a store without an archive, a damaged pause file, a damaged state file, and a state older than 2.5 hours show as `extraction not checked`. Without a state file the row shows no sign.

Install the hourly timer as user units:

1. Write the settings file with the kit clone and the folder of the OpenViking accounts. Add a `PATH` line when `node` is not in `~/.local/bin`, `/usr/local/bin`, `/usr/bin` or `/bin`.

   ```sh
   install -d -m 700 ~/.config/tenant-pi/memory-chain
   printf 'KIT=%s\nSTORE=%s\n' "$PWD" "<store>" > ~/.config/tenant-pi/memory-chain/extraction-alarm.env
   ```

2. Install and start the units.

   ```sh
   install -D -m 644 -t ~/.config/systemd/user packages/memory-chain/systemd/tenant-extraction-alarm.service packages/memory-chain/systemd/tenant-extraction-alarm.timer
   systemctl --user daemon-reload
   systemctl --user enable --now tenant-extraction-alarm.timer
   systemctl --user start tenant-extraction-alarm.service
   ```

3. Read the state file. `alarm` is `false` for a healthy store.

A timer with no login needs `loginctl enable-linger $USER`. To remove the check, disable the timer, delete the two units and delete the state file. The state file must go too: an old one shows as `extraction not checked`.

## Tests

```sh
cd packages/memory-chain && npm test
```

The tests use isolated stores in a temporary home, a fake OpenViking server and a fake decider on loopback. They need no npm dependency and no network.

Not verified: a live Pi session with the switch on; a Codex model with the core text; a live Pi session of a profile of `install.sh --with memory-search`; a second session for each question (one session gives about one call and one right answer more or less); the wiki preview form of the `memory_find` parser against a real result; the framing of wiki replies in that parser (a `---` line inside a preview ends the page text there, and a ` — ` inside a wiki path is read as the path and snippet separator); `createDeciderRanker` inside `runChain` against the live decider; the decider under load from the owner-task rail at the same moment; the gate in a live Pi session with the switch in `shadow`; a `busy` collision of the gate and a `memory_find` ranking in a live Pi session; the report link on the session files of a full trial (it was checked on one Pi session file).
Not verified either: a live Claude Code session with the switch on; the gate in a live Claude Code session with the switch in `shadow` (a scratch run of `scripts/shadow-run.mjs` against the live decider gave a probability); the `agy` core text without the earlier rule and skill beside it; a control run of `agy` without the working-folder clause, so the 0 of 5 near-miss searches is not credited to the clause; the MCP tool, the `agy` skill and the `agy` rule with a model stronger than the three lower-tier models of the measurement; the MCP tool from a plugin that Claude Code installs (not `--plugin-dir`); the `agy` skill and rule from `~/.gemini/config` (the measurement loaded them from a scratch workspace); the command from an installed plugin copy (it imports `../openviking-pi/shared/` by relative path, so it works only in place). <!-- edition:full-line -->
The report link was also checked on one Claude Code session file. <!-- edition:full-line -->
