# Supported harnesses

This file is the single source of truth for harness support in `skill-doctor`. Reference it instead of repeating harness lists in `SKILL.md`.

## Startup gate

| Harness | Collector ID | Local conversation source |
| --- | --- | --- |
| Warp | `warp` | Read-only Warp conversation databases |
| Claude Code | `claude` | Project-history JSONL | <!-- edition:full-line -->
| Codex | `codex` | Rollout JSONL |
| Pi | `pi` | Pi agent JSONL (`~/.pi/agent/sessions`) |
| Grok Build | `grok` | Grok Build chat_history JSONL (`~/.grok/sessions`) |
| ZCode | `zcode` | ZCode model-io rollout (`~/.zcode/cli/rollout`) |
| Hermes | `hermes` | Hermes Agent state.db (SQLite: `sessions` + `messages`) |
| agy (Antigravity CLI) | `agy` | agy transcript JSONL (`~/.gemini/antigravity-cli/brain`) | <!-- edition:full-line -->

At startup, identify the harness executing the skill from the runtime context. Do not infer it from conversation files found on disk.

If the executing harness is not listed above, or cannot be identified confidently, stop before creating a report directory or reading conversation history. Tell the user:

> skill-doctor currently supports Warp, Codex, Pi, Grok Build, ZCode and Hermes.
> It also supports Claude Code and agy. <!-- edition:full-line -->
> This run appears to be using an unsupported harness, so no conversations were read.

## Collector source selection

- `--harness auto` scans every locally available supported source and is the default.
- `--harness all` also requests every supported source.
- `--harness <collector-id>` restricts collection to one source from the table.
- A report containing one source uses its collector ID in `inventory.json`; a report containing multiple sources uses `mixed`.

Harness-specific source overrides:

- `--claude-home PATH`: nonstandard Claude Code configuration directory. <!-- edition:full-line -->
- `--codex-home PATH`: nonstandard Codex home.
- `--warp-db PATH`: explicit Warp database; repeatable.
- `--warp-data-dir PATH`: nonstandard Warp channel-data directory.
- `--pi-home PATH`: nonstandard Pi agent home (default `~/.pi/agent`).
- `--grok-home PATH`: nonstandard Grok Build home (default `~/.grok`).
- `--zcode-home PATH`: nonstandard ZCode home (default `~/.zcode`).
- `--hermes-home PATH`: Hermes Agent home containing `state.db` (default discovery checks `HERMES_HOME`, `~/.hermes`, then `~`).
- `--agy-home PATH`: nonstandard agy home (default `~/.gemini/antigravity-cli`). It also moves the global agy skill folder; see "Skill locations". <!-- edition:full-line -->

## Session sources

`--source` decides where the collector reads the sessions:

| Value | Source |
| --- | --- |
| `auto` (default) | The harnesses that OpenViking holds (see [OpenViking](#openviking)) from the OpenViking server when its configuration names a server and the server answers; the other harnesses from their local files when those exist. When no server is configured or the server does not answer (a connection error, a timeout, HTTP 5xx, a health reply with `healthy: false`), the local files of every harness, with one `note:` line on stderr that gives the reason. |
| `openviking` | The OpenViking server only, for the harnesses that it holds. The collector exits with code 1 and one `error:` line when the server cannot serve the sessions, or when `--harness` names a harness that OpenViking does not hold. |
| `local` | The local files of the table above only. |

Every other OpenViking failure ends the run with one `error:` line and exit code 1, with `auto` too: HTTP 401 or 403 or another HTTP status (a redirect too), also when the body of that reply is slow or incomplete; a certificate that fails the TLS check; a server address that is not an http or https URL; a key, an account or a user with a character that an HTTP header cannot carry; a body that is not JSON; an application error; or a missing identity. The `error:` line holds no value of the configuration.

The health check as a whole ends within a deadline of 5 s: the name lookup, the connection, the request and the reply. Each later request ends by a deadline of 30 s, also when the server sends its bytes slowly. Two waits of a later request are outside its deadline: a name lookup that stalls ends only by the timeout of the system resolver, and each address of the server name gets the full timeout for its connection attempt. After a failure, the other reads stop.

`inventory.json` records the source of each harness in `sources.<harness>.source` (`openviking` or `local`), the summary in `session_source` (`openviking`, `local` or `mixed`), and the fallback reason in `session_source_note`. The `session source` output line gives the same split. The collector exits with code 3 when it sampled no session.

### OpenViking

OpenViking holds the sessions that its clients capture.
The collector reads the sessions of the Pi package (session IDs `pi-<id>`).
It also reads the sessions of the Claude Code plugin `openviking-memory` (session IDs `cc-<id>`): with `--harness auto` or `all` it reads both, and `--harness claude` or `pi` reads one. A child session of Claude Code is a separate OpenViking session; the child-session flag of Step 1 includes it. <!-- edition:full-line -->
The collector gives each message of a session once, in order: the archives in the order of their numbers, then the live messages.

The collector reads the shared connection chain of the OpenViking clients, in this order:

1. `OPENVIKING_CREDENTIAL_SOURCE`: `env` reads the variables and no file, `cli` takes the connection values from the files only, any other value is `auto`. In `cli`, `OPENVIKING_AUTH_MODE` and the file-path variables of items 3 and 4 still apply.
2. The variables `OPENVIKING_URL` or `OPENVIKING_BASE_URL`, `OPENVIKING_BEARER_TOKEN` or `OPENVIKING_API_KEY`, `OPENVIKING_ACCOUNT`, `OPENVIKING_USER`, and `OPENVIKING_AUTH_MODE`.
3. `ovcli.conf` (`OPENVIKING_CLI_CONFIG_FILE`, default `~/.openviking/ovcli.conf`): `url`, `api_key`, `account` or `account_id`, `user` or `user_id`.
4. `ov.conf` (`OPENVIKING_CONFIG_FILE`, default `~/.openviking/ov.conf`): `server.url` or `server.host` and `server.port`, `server.root_api_key`, `server.auth_mode`.

In `auto`, an `ovcli.conf` with connection values pins the chain when no connection variable is set: as in `cli`, `server.root_api_key` then does not apply.

The harness clients read identity layers of their own too: the `plugin`, `plugin.claude_code` and `plugin.pi` keys of `ovcli.conf` and the `claude_code` and `pi` sections of `ov.conf`. The collector reads none of them. The run fails with one `error:` line when the server runs in trusted mode and the chain does not give both an account and a user, or when only a harness layer names the account or the user. Name the identity with `OPENVIKING_ACCOUNT` and `OPENVIKING_USER`, or with `account` and `user` in `ovcli.conf`. In `api_key` mode the key decides the user.

The collector sends GET requests only, with the key in the `Authorization` header, and uses no proxy and no redirect. The key stays out of argv, the output and `inventory.json`.

OpenViking keeps no working directory. Each message carries the peer ID of its repository: the `origin` remote in its peer form (for `git@host:owner/repo.git` the peer is `host-owner-repo`), or the repository path with each character that is not a letter or a digit as `-`. `--repo` matches these peer IDs exactly, so a worktree with the same remote matches too. The transcript gives the `--repo` path as `cwd`. With `--all-conversations` there is no path, so the collector finds only the global skills and `--skills-dir`.

The Pi package sends no tool results by default (`captureToolResults`). A Pi transcript from OpenViking then has the tool calls without tool output: its header says `tool output: not available`, and its `inventory.json` stats give `tool_output_available: false` and `error_outputs: null`, because the error count is unknown.

<!-- edition:full -->
## agy storage

agy keeps one folder for each conversation in `brain/` of its home. The collector reads the file `brain/<conversation ID>/.system_generated/logs/transcript_full.jsonl`. Each line of it is one step of the conversation.

- `USER_INPUT` is a user turn. The collector keeps the text inside `<USER_REQUEST>` up to the last closing tag before the trailing blocks of agy (`<ADDITIONAL_METADATA>`, `<USER_SETTINGS_CHANGE>`), so a prompt that holds `</USER_REQUEST>` stays whole.
- `PLANNER_RESPONSE` is an assistant turn: its text and its `tool_calls`.
- `GENERIC` is the output of a tool call, without the time lines that agy puts at its start. An error output is a result with the status `ERROR`, an `error` field, or the text hints of the other collectors (`error`, `failed`, `traceback`) in the first 2,000 characters of a finished result. A `RUNNING` result does not count by text, because its later result counts.
- `SYSTEM_MESSAGE` is a system entry, without the wrapper sentence of agy. The collector skips a message that starts with the efficiency reminder of agy or with the context of a hook.
- `CHECKPOINT` is the summary of a context compaction.

The collector does not decode media. A user turn or a tool output with a nonempty `media` field gets the marker `[media omitted]`.

The transcript holds no working directory. The collector takes it from `history.jsonl` in the agy home: the first nonempty `workspace` of the lines with the `conversationId` of the session. A conversation without such a line has no working directory. Then `--repo` does not match it, and `--all-conversations` includes it.

The transcript holds no link to a parent session. So the child-session flag of Step 1 does not change the agy sessions.

The transcript schema of agy is not documented. The collector follows the files of agy 1.5.18. A later agy version can change the schema.
<!-- /edition:full -->

## Herdr roles

`--role ROLE` keeps only the sessions of one Herdr role. The values are `coordinator`, `worker`, `reviewer`, `researcher` and `scout`. The flag is repeatable. Without the flag, each session stays. The collector applies the flag after the parse and before the sample, together with the repository filter, so the counts in scope give only the selected sessions.

Herdr gives each pane that it starts a role prompt file, `prompts/<workspace>-<role>-<n>.md` (`spawn.py` of the `herdr` skill). The role of a session is the role in the name of that file. A session with no role prompt file counts as a coordinator session, because the owner talks to it directly. This rule holds for each harness.

| Harness | Where the collector finds the role |
| --- | --- |
| agy | The request text of the first user turn, when it is the launch message of `spawn.py`: "Read the file <role prompt file>. It gives your role ...". The older form "First read the file ..." matches too. A role prompt path in another text, or in a later turn, sets no role. | <!-- edition:full-line -->
| Pi (local files) | The first `system` message of the session file: a line `# Role: <role>` in `sections.addendum`, where Pi keeps the role prompt. The collector reads `content` only when the message has no `sections`. A later `system` message sets no role. The collector keeps only the role, not the text of the message. |
| Pi (OpenViking) | Nowhere. OpenViking holds no `system` message. So with `--role`, the collector does not read Pi sessions from OpenViking (see the source rule below). |
| Claude Code | Nowhere, in the local files and in OpenViking. Herdr gives the file with `--append-system-prompt-file`, and the transcript does not hold the system prompt. | <!-- edition:full-line -->
| Codex, Warp, Grok Build, ZCode, Hermes | Nowhere. Herdr does not start these harnesses with a role prompt. |

Source rule with `--role`:

- `--source auto` (the default): the collector reads the Pi sessions from the local files, and prints one `note:` line that says so. The Pi sessions of other machines are left out.
  The Claude Code sessions still come from OpenViking, and each of them counts as a coordinator session. <!-- edition:full-line -->
- `--source openviking`: with `--harness pi`, the run ends with an `error:` line and exit code 1.
  With `--harness auto` or `all`, the collector leaves out the Pi sessions, prints one `warning:` line, and reads the Claude Code sessions. <!-- edition:full-line -->
- `--source local`: each harness comes from its local files.
- Without `--role`, the sources stay as the section "Collector source selection" gives.

Known limits:

- Each Claude Code session, also a Claude Code worker, counts as a coordinator session. This limit stays until Herdr records the role of a Claude Code session. <!-- edition:full-line -->
- Older Pi session files hold no `system` message, so each of them counts as a coordinator session. On one host, 1381 of 2340 local Pi files had no `system` message: all files from April to August 2026, and most from September. Task sessions are among them. Use a short `--days` window to grade by role.

## Skill locations

Project skills are discovered from:

- `.agents/skills`
- `.claude/skills` <!-- edition:full-line -->
- `.codex/skills`

Global skills are discovered from the corresponding directories under the user's home and configured harness homes when `--include-global-skills` is set: `~/.agents/skills`, `~/.codex/skills`, Pi's skill directory under its agent home (default `~/.pi/agent/skills`), Grok Build's `~/.grok/skills` and ZCode's `~/.zcode/skills`.
They also include `~/.claude/skills` and the folder `config/skills` beside the agy home (default `~/.gemini/config/skills`). <!-- edition:full-line -->

<!-- edition:full -->
The agy skill folder follows `--agy-home`: the collector takes `config/skills` beside the agy home, as in a Gemini folder that holds `antigravity-cli` and `config/skills`. For an export that holds only transcripts, add the global agy skills with `--skills-dir ~/.gemini/config/skills`.
<!-- /edition:full -->
