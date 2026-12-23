# Travelr records and page data

Travelr tracks workstreams, initiatives and session outcomes across repositories for the local server `servr`. The module `packages/servr/server/travelr_records.py` owns three parts:

1. The append-only record store under `<state folder of servr>/travelr/`.
2. The strict schema and content check (`check_record`) of one session record against its job input.
3. The deterministic fold (`page_data` and `write_page`) that turns stored records into `page.json`.

Code owns every fact (times, hosts, repository names, git references, links, counts, stage proofs). A model record supplies only the bounded judgments (outcome line, workstream link or creation, stage claim with evidence ids, milestone, initiative choice, proposed issue links, next step). Records are append-only: folding reads `records.jsonl` and never rewrites it.

## Store layout

All Travelr files live below `<state folder of servr>/travelr/`, where the state folder is `XDG_STATE_HOME/tenant-servr` (default `~/.local/state/tenant-servr`). The folder has mode `0700` and every file inside it has mode `0600`. Symlinks at the store directory or its files are refused.

| File or folder | Purpose | Write mode |
| --- | --- | --- |
| `records.jsonl` | One JSON object per line for each accepted session record, plus code-owned facts: `sessionKey`, `repo`, `host`, `endedAt`, `record`, `evidenceEvents` (the subset of job events named by the record), `issueMentions` (code-extracted issue numbers from `commit`, `merge`, and `report` events), and `writtenAt`. | Append one complete UTF-8 line under the store lock. Earlier lines are never modified. |
| `failed.jsonl` | One JSON object per line for each rejected session: `sessionKey`, `repo`, `host`, `endedAt`, `rules`, and `writtenAt`. | Append for a new failed session; atomic temp-file + `os.replace` when updating or removing a retried session. |
| `initiatives.json` | Owner-configured initiatives (`[{"id", "name", "goal"}]`). Seeded from `packages/servr/server/travelr_initiatives.default.json` when absent. | Atomic temp-file + `os.replace`. Existing files are never overwritten by code. |
| `issues.json` | Cached tracker issues per configured repository (`schemaVersion` 1), with `readAt` (last good read), `lastAttemptAt`, `lastError`, `lastErrorAt`, and cleaned `issues` (`number`, `title`, `bodyExcerpt`, `state`, `labels`, `updatedAt`, `comments`, `href`, `repo`). `bodyExcerpt` lives only here and never enters `page.json` or session jobs. | Atomic temp-file + `os.replace` under the store lock. Failed reads preserve existing `readAt` and `issues`. |
| `issue-jobs.json` | Cached drift check answers, read-only stale-issue drafts, 24-hour failed-key cooldowns, and UTC daily call counts (`schemaVersion` 1). A missing or broken regular file counts as an empty cache. | Atomic temp-file + `os.replace` under the store lock; symlinks and non-regular files refused before model calls. |
| `prompt-known.json` | The saved workstream list and initiatives (`schemaVersion` 1) of the repeated prompt part. The runner writes a new one when it is missing or broken, when it names an unknown workstream, when the initiatives differ, or when 20 recent workstreams are new or different. It only saves tokens and is safe to delete. | Atomic temp-file + `os.replace` under the store lock. |
| `page.json` | Folded page data (schema version 3) read by the Travelr page. | Atomic temp-file + `os.replace`. |
| `jobs/<name>.json` | Session job queue on the `servr` host. `<name>` is a safe slug plus a 12-character SHA-256 hex digest of `sessionKey`. | Atomic temp-file + `os.replace` under the store lock; unlinked after the runner stores the record. Folder `0700`, files `0600`. |
| `jobs/failed/<name>.json` | Session jobs whose model answer broke validation rules on both attempts (or on the first attempt followed by a failed retry call), kept for `servr travelr retry <sessionKey>`. | Moved with `os.replace` under the store lock. Folder `0700`, files `0600`. |
| `jobs/bad/<name>.json` | Corrupt, oversized, symlinked, or schema-invalid job files moved aside by the runner so one broken file never stops the queue. | Moved with `os.replace` under the store lock. Folder `0700`. |
| `outbox/<name>.json` | Unsent session jobs on a host with `remote` configured, waiting to be sent over SSH to `servr --here travelr put -`. | Atomic temp-file + `os.replace` under the store lock; unlinked after a successful send. Folder `0700`, files `0600`. |
| `outbox/rejected/<name>.json` | Session jobs refused by the remote `servr --here travelr put -` (exit `4`), and session jobs of a harness outside this edition of the kit, which the flush refuses locally before any send, with the reason in `outbox/rejected/<name>.reason.txt`. Both move out of `outbox/` so later starts do not resend them. | Moved with `os.replace` under the store lock. Folder `0700`, files `0600`. |
| `seen/<name>` | Empty marker file on the session host recording that the session already produced a job or was skipped as a task or short session. | Atomic temp-file + `os.replace` under the store lock. Folder `0700`, files `0600`. |
| `lock` | Exclusive `flock` file guarding short store writes and consistent folds (`store_lock`). | Created with mode `0600`. |
| `runner.lock` | Non-blocking exclusive `flock` file held for the duration of one `servr travelr run`, `retry`, or `issues` call so only one runner calls the model or refreshes the tracker at a time while `put` never blocks. | Created with mode `0600` (`O_CLOEXEC`). |

### Default initiatives

When `initiatives.json` is absent, the store writes the default list from `packages/servr/server/travelr_initiatives.default.json`:

| `id` | `name` | `goal` |
| --- | --- | --- |
| `local-server` | Local server and its pages | servr, artifactr, Walkr, Memory, Travelr |
| `herdr-workflow` | Herdr coordinator workflow | roles, handoff, rail, dummies |
| `portable-releases` | Portable kit releases | installer, pins, CI |
| `memory-knowledge` | Memory and knowledge | OpenViking, memory chain, OpenKnowledge |
| `secrets-security` | Secrets and host security | credsync, Vault, scans |

A session record cannot add an initiative.

## Job input

The full job input passed to `check_record(record, job)` and `add_record(record, job)` is built in two stages:

1. **Session job file** (`packages/servr/server/travelr_job.py`, written into `jobs/<name>.json` at the start of the next session): holds only the facts that live on the session host — `schemaVersion`, `sessionKey`, `repo`, `host`, `endedAt`, `outcome`, `events`, `harness`, and `createdAt`.
2. **Store context** (added by the runner on the `servr` host when it processes a queued job): reads the local Travelr store and attaches `workstreams`, `initiatives`, and `openIssues` before calling the model and `add_record`.

### Session job file

`servr travelr job` scans finished coordinator sessions of the same harness and repository (unchanged for at least 5 minutes, at most 3 days old, excluding the starting session and any session marked in `seen/`), writes at most 3 jobs per run, scrubs credential-shaped text before writing, and stores each job into `jobs/` locally or into `outbox/` and pushes over SSH (`servr --here travelr put -`) when `remote` is configured.

```json
{
  "schemaVersion": 1,
  "sessionKey": "workstation:pi:8061bbb8",
  "repo": "example-repo",
  "host": "workstation",
  "endedAt": "2026-11-28T20:00:00Z",
  "outcome": "**OUTCOME** Rename fix merged after review",
  "events": [
    {
      "id": "E1",
      "type": "owner",
      "text": "Merge the rename branch and verify the checks."
    },
    {
      "id": "E2",
      "type": "merge",
      "text": "Merged topic/rename into main",
      "integration": true,
      "ref": "a1b2c3d"
    }
  ],
  "harness": "pi",
  "createdAt": "2026-11-28T20:10:00Z"
}
```

| Session job field | Type | Rules |
| --- | --- | --- |
| `schemaVersion` | `integer` | Always `1`. |
| `sessionKey` | `string` | Non-empty single-line `<host>:<harness>:<session id>`. |
| `repo` | `string` | Last path part of the main checkout (a worktree resolves to its main checkout). |
| `host` | `string` | Short host name. |
| `endedAt` | `string` | ISO 8601 UTC timestamp of the last transcript entry. |
| `outcome` | `string \| null` | Last assistant message when it is a dummies report or outcome (up to 1,500 characters), else `null`. |
| `events` | `array<object>` | Chronological trace digest: at most 200 events, each `text` one line of at most 300 characters, total `text` length at most 32,000 characters. Allowed types: `owner`, `report`, `commit`, `merge`, `push`, `tag`, `check-failed`, `pane`. No raw tool output enters an event. |
| `harness` | `string` | A harness of this edition of the kit (`server/edition.py`). Each edition takes `pi`. |
| `harness` | `string` | Full edition only. One of `claude`, `pi` and `agy`. | <!-- edition:full-line -->
| `createdAt` | `string` | ISO 8601 UTC timestamp when the job file was created. |

`servr travelr put -` accepts at most 256 KiB of UTF-8 JSON, validates the exact key set and event rules above, prints `known` (exit `0`) when `sessionKey` already exists in `jobs/`, `records.jsonl`, or `failed.jsonl`, or stores `jobs/<name>.json`, starts `servr travelr run` detached, and prints `stored` (exit `0`). Content validation errors print `refused` with the reason on stderr, write nothing, and exit `4`. Store or lock errors exit `2`.

### Full job input (after the runner adds store context)

Code builds one full job input dict by combining a queued session job with `workstreams`, `initiatives`, and `openIssues` on the `servr` host and passes it to `check_record(record, job)` and `add_record(record, job)`.

```json
{
  "sessionKey": "workstation:pi:8061bbb8",
  "repo": "example-repo",
  "host": "workstation",
  "endedAt": "2026-11-28T20:00:00Z",
  "outcome": "Rename fix merged after review",
  "events": [
    {
      "id": "E41",
      "type": "merge",
      "text": "Merged topic/rename into main",
      "integration": true,
      "ref": "merge !42",
      "href": "https://tracker.example/org/example-repo/pulls/42"
    }
  ],
  "workstreams": [
    {
      "id": "rename-servr",
      "title": "Rename local server",
      "purpose": "Move the server and store to their final names",
      "stage": "in progress",
      "initiative": "local-server"
    }
  ],
  "initiatives": [
    {"id": "local-server", "name": "Local server and its pages"}
  ],
  "openIssues": [
    {"number": 42, "title": "Finish local server rename"}
  ]
}
```

| Field | Type | Rules |
| --- | --- | --- |
| `sessionKey` | `string` | Non-empty session key (`<host>:<harness>:<session id>`). |
| `repo` | `string` | Non-empty repository name. |
| `host` | `string` | Non-empty host name. |
| `endedAt` | `string` | ISO 8601 UTC timestamp with timezone (for example `2026-11-28T20:00:00Z`). |
| `outcome` | `string \| null` | Final coordinator outcome text, or `null`. |
| `events` | `array<object>` | Trace digest events. Each has a unique non-empty `id`, `type`, and string `text`. Allowed types: `owner`, `report`, `commit`, `merge`, `push`, `tag`, `check-failed`, `pane`. A `merge` event requires boolean `integration`. `commit`, `merge`, and `tag` events may carry optional string `ref` and `href`. |
| `workstreams` | `array<object>` | Known workstreams visible to the session, each with a non-empty string `id`. |
| `initiatives` | `array<object>` | Configured initiatives visible to the session, each with a non-empty string `id`. |
| `openIssues` | `array<object>` | Open issues of the repository, each with an integer `number`. |

## Session record schema

One session record is a JSON object with schema version `1`:

```json
{
  "schemaVersion": 1,
  "sessionKey": "workstation:pi:8061bbb8",
  "kind": "work",
  "outcome": "Rename fix merged after three review rounds",
  "workstreams": [
    {
      "ref": "rename-servr",
      "newTitle": null,
      "newPurpose": null,
      "stage": "merged",
      "stageEvidence": ["E41"],
      "milestone": "Rename merged into main",
      "milestoneEvidence": ["E41"],
      "initiative": "unchanged",
      "issueLinks": []
    }
  ],
  "nextStep": "Cut over both hosts to servr"
}
```

### Validation rules (`check_record`)

A record that breaks any rule is rejected as a whole. No field has a default, and every unknown key is a broken rule. Each broken rule string names the failing field.

| Field | Rule |
| --- | --- |
| `schemaVersion` | Integer `1` (booleans rejected). |
| `sessionKey` | String equal to `job["sessionKey"]`. |
| `kind` | `"work"` or `"no-change"`. When `"no-change"`, `workstreams` must be `[]`. |
| `outcome` | String of 1 to 12 words. |
| `workstreams` | List of 0 to 4 objects. No two entries may share the same `ref` or resolve to the same workstream id. At most 2 entries may have `ref: null`. |
| `workstreams[].ref` | An `id` from `job["workstreams"]`, or `null` for a new workstream. |
| `workstreams[].newTitle` | Required string of 2 to 6 words (with at least one ASCII letter or digit) when `ref` is `null`; must be `null` when `ref` is set. |
| `workstreams[].newPurpose` | Required string of 4 to 20 words when `ref` is `null`; must be `null` when `ref` is set. |
| `workstreams[].stage` | One of `idea`, `planned`, `in progress`, `merged`, `released`, `parked`, `dropped`, `unchanged`. |
| `workstreams[].stageEvidence` | List of event ids present in `job["events"]`: 1 to 3 ids when `stage` is not `unchanged`, 0 to 3 ids (normally `[]`) when `stage` is `unchanged`. |
| `workstreams[].milestone`, `workstreams[].milestoneEvidence` | Both `null`, or a string of 3 to 14 words paired with 1 to 3 event ids present in `job["events"]`. |
| `workstreams[].initiative` | An `id` from `job["initiatives"]`, `"unsorted"`, or `"unchanged"`. |
| `workstreams[].issueLinks` | List of 0 to 5 objects `{"number", "evidence"}`. `number` is an integer present in `job["openIssues"]`; `evidence` is one event id present in `job["events"]`. |
| `nextStep` | String of 2 to 16 words, or the exact word `"unknown"`. |
| Every string in the record | Must not contain `http` (any case), `<`, any line break, or any control character. |

### Write and retry rules (`add_record`, `mark_failed`)

- `add_record(record, job)` runs `check_record`. If any rule fails, it changes nothing on disk and returns the broken rule list so the caller can decide on a retry.
- A second accepted record for an existing `sessionKey` in `records.jsonl` is refused and changes nothing.
- When a previously failed session (`failed.jsonl`) later succeeds through `add_record`, the accepted record is appended to `records.jsonl` and the session's line is removed from `failed.jsonl` via atomic rewrite.
- `mark_failed(job, rules)` writes or updates one line per rejected `sessionKey` in `failed.jsonl`. It refuses if `sessionKey` already has an accepted record in `records.jsonl`.

## Fold rules (`page_data` and `write_page`)

`page_data()` reads `records.jsonl` in ascending order of `endedAt` (append order breaks ties), reads `failed.jsonl`, `initiatives.json`, `issues.json`, and `issue-jobs.json`, and builds one JSON object matching the Travelr page contract (schema version `3`):

```json
{
  "schemaVersion": 3,
  "generatedAt": "2026-11-28T21:00:00Z",
  "staleIssueDays": 14,
  "sessions": [
    {
      "sessionKey": "workstation:pi:8061bbb8",
      "endedAt": "2026-11-28T20:00:00Z",
      "repo": "example-repo",
      "host": "workstation",
      "outcome": "Rename fix merged after three review rounds",
      "state": "ok",
      "source": {"kind": "merge", "label": "merge !42", "href": "https://tracker.example/org/example-repo/pulls/42"}
    }
  ],
  "initiatives": [{"id": "local-server", "name": "Local server and its pages", "goal": "servr, artifactr, Walkr, Memory, Travelr"}],
  "workstreams": [
    {
      "id": "rename-servr",
      "title": "Rename local server",
      "purpose": "Move the server and store to their final names",
      "stage": "merged",
      "stageNote": null,
      "initiative": "local-server",
      "repos": ["example-repo"],
      "milestone": "Rename merged into main",
      "milestoneDate": "2026-11-28T20:00:00Z",
      "milestoneSource": {"kind": "merge", "label": "merge !42", "href": "https://tracker.example/org/example-repo/pulls/42"},
      "nextStep": "Cut over both hosts to servr",
      "updatedAt": "2026-11-28T20:00:00Z",
      "issues": []
    }
  ],
  "repos": [{"name": "example-repo", "lastSessionAt": "2026-11-28T20:00:00Z", "unsortedIssues": [], "issuesReadAt": null, "issuesState": "no-tracker", "issuesError": null, "issuesErrorAt": null}],
  "proposedUpdates": []
}
```

### Workstream rules

- **Workstream id**: `ref`, or for a new workstream a slug of `newTitle` (lower-case ASCII letters and digits with single `-` between words). A new title whose slug already exists folds into that existing workstream without replacing its stored title or purpose.
- **New workstream initial stage**: starts as `idea` when `stage` is `unchanged` or when the claimed initial stage fails the stage guard.
- **Stage guard**: a stage claim takes effect only when at least one event in `stageEvidence` proves it:

| Claimed stage | Required evidence event |
| --- | --- |
| `idea`, `planned` | `owner` or `report` |
| `in progress` | `commit` or `pane` |
| `merged` | `merge` with `integration: true` |
| `released` | `tag`, or a `push` whose text names a tag (`tag`, `tags`, or `refs/tags/`) |
| `parked`, `dropped` | `owner` |

  If no evidence event proves the claim, the workstream keeps its stage and sets `stageNote` to `"stage claim not proven"`. The next accepted stage claim clears `stageNote` to `null`.
- **Stage progression and backward moves**: the progression order is `idea`, `planned`, `in progress`, `merged`, `released`. A stage moves backward only:
  - to `parked` or `dropped` (with an `owner` event), or
  - from `merged` or `released` to `in progress` when `stageEvidence` includes a `commit` event.
  Every other backward claim is ignored and sets `stageNote` to `"stage claim not proven"`.
- **Milestone**: text of the newest record that sets `milestone`, with `milestoneDate` set to that session's `endedAt`. `milestoneSource` comes from the first event in `milestoneEvidence`: when that event is `commit`, `merge`, or `tag` and carries both `ref` and `href`, it becomes `{"kind": "commit"|"merge"|"release", "label": ref, "href": href}`; otherwise `{"kind": "session", "label": sessionKey, "href": ""}`.
- **Initiative**: an `id` present in `initiatives.json`, or `"unsorted"`. `"unchanged"` keeps the workstream's current initiative (default `"unsorted"`). Any unknown id becomes `"unsorted"`.
- **Repositories (`workstreams[].repos`)**: repositories of all sessions that named the workstream, in first-seen order.
- **Next step**: `nextStep` from the newest session that named the workstream (`"unknown"` when none was named).
- **Issues and proposals**: `workstreams[].issues` and `repos[].unsortedIssues` are populated deterministically by code from `issues.json` and `records.jsonl`, with cached drift marks and read-only drafts from `issue-jobs.json` folded into `stale` and `proposedUpdates` (see [Tracker issues, links and stale marks](#tracker-issues-links-and-stale-marks) and [Issue drift checks and read-only drafts](#issue-drift-checks-and-read-only-drafts)). Travelr posts nothing to the tracker.

### Session and repository lists

- `sessions`: all accepted sessions (`state: "ok"`) and all failed sessions from `failed.jsonl` (`state: "update failed"`, `outcome: ""`, `source: null`), sorted newest `endedAt` first. Accepted session `source` uses the first `commit`, `merge`, or `tag` evidence event with `ref` and `href` (checking `milestoneEvidence` then `stageEvidence`), else `{"kind": "session", "label": sessionKey, "href": ""}`.
- `repos`: one entry per repository seen in accepted or failed sessions, with `lastSessionAt` set to its newest `endedAt`, sorted newest first. Each entry carries `unsortedIssues`, `issuesReadAt` (time of the last good read, or `null`), `issuesState` (`"ok"`, `"error"`, `"no-token"`, `"no-tracker"`, or `"not-read"`), `issuesError` (short safe error reason or `null`), and `issuesErrorAt` (time of the failed read or `null`). Older `page.json` files without `issuesState`, `issuesError`, or `issuesErrorAt` remain readable by `travelr_page.py`.

## Tracker issues, links and stale marks

`packages/servr/server/travelr_issues.py` reads tracker issues for repositories that both have a processed session (present in `repos` of the page data) and have an entry under `travelr.trackers` in `config.json`.

### Token file and transport rules

- **Token file**: one read-only tracker token for the server lives in `~/.config/tenant-servr/tracker-token` (or `$XDG_CONFIG_HOME/tenant-servr/tracker-token`), unless `travelr.trackerTokenFile` names another absolute path. The reader reads the file only at request time and never writes the token to logs, store files, or errors. The local web server never reads this file.
- **Permission check**: the token file must be a regular file owned by the current user with mode `0600` or `0400`, and must not be a symlink. Any other mode (including group- or world-readable files), wrong owner, symlink, empty file, or whitespace/control characters is refused with an error naming the path and the fix (`chmod 600 <path>`), never the token value.
- **No token file**: when the token file is absent, the reader makes no requests, and the page data records `issuesState: "no-token"`.
- **GET only, no redirects**: the HTTP helper takes no method argument and sends only `GET` requests with `Authorization: token <value>` to the exact origin (`scheme`, host, and port) of the configured tracker API URL. Redirects (`3xx`) are refused without following.
- **Pagination and closed issues**: the reader fetches all open issues via `GET <api>/issues?state=open&type=issues&limit=50&page=<p>` until a page is empty (capped at 20 pages, 20 seconds per request, 4 MiB per response, and 120 seconds for all requests of one repository). Pull requests are excluded by `type=issues` and by dropping any entry with a non-null `pull_request` field. For issue numbers referenced by accepted session records of that repository that were not returned in the open list, the reader fetches `GET <api>/issues/<n>` (up to 100 lookups, ignoring `404` and pull requests) so linked closed issues stay current without paginating all closed history.
- **Field cleaning**: each stored issue keeps `number`, `title` (one line, no control/format chars, max 200 chars), `bodyExcerpt` (the first 1,200 characters of the tracker `body` cleaned to one line with no control/format chars, or `""` when missing or `null`), `state` (`open` or `closed`), `labels` (cleaned label names, max 20), `updatedAt` (normalized UTC ISO 8601), `comments` (non-negative integer), `href` (the tracker `html_url`, accepted only when `https` or loopback `http` on the host and port of the configured API base, else `""`), and `repo`. `bodyExcerpt` lives only in `issues.json` and never enters `page.json`, `build_full_job` (`openIssues`), or the rendered page. Older `issues.json` files without `bodyExcerpt` remain readable; an issue without that key gets no drift check until the next good read stores it.
- **Error handling**: any tracker error (network, timeout, non-200 status, redirect, invalid JSON, wrong shape) leaves the last stored `issues` and `readAt` of that repository unchanged, records `lastError`, `lastErrorAt`, and `lastAttemptAt` in `issues.json`, and continues with the remaining repositories.

### Link rule and stale marks (code only)

- **Scope**: issues are keyed by `(repo, number)`. A session of repository `X` links only issues of repository `X`. Numbers that do not exist in stored tracker data for `X` produce no link.
- **Number patterns**: at `add_record`, code extracts issue numbers from all `commit`, `merge`, and `report` events of the session into `issueMentions` in `records.jsonl` (older records without `issueMentions` fall back to scanning `evidenceEvents` during fold without rewriting `records.jsonl`).
  - `commit`, `merge`, and `report` events match `#<n>` (`[1-9][0-9]{0,6}`) with no letter or digit directly before `#` or directly after `<n>`: `(?<![^\W_])#([1-9][0-9]{0,6})(?![^\W_])`.
  - `report` events also match whole words `issue <n>` and `ticket <n>` (case-insensitive, one or more spaces or tabs between word and digits, no letter or digit directly after `<n>`): `(?i)(?<![^\W_])(?:issue|ticket)[ \t]+([1-9][0-9]{0,6})(?![^\W_])`.
- **Code link vs multi-workstream sessions**: code links an issue to a workstream (`linkKind: "code"`) only when the accepted session record moved exactly one workstream (`len(record["workstreams"]) == 1`) and a `commit`, `merge`, or `report` event of that session named the number. Multi-workstream records do not assign automatic code links so one issue is not sprayed across unrelated workstreams. When multiple single-workstream sessions name the same issue, the newest session wins.
- **Proposed links**: entries from `workstreams[].issueLinks` (proposed by the model) attach with `linkKind: "proposed"` when no code link exists for the same `(repo, number)`. A code link always wins over a proposed link. A proposed link never makes a stale mark.
- **Unsorted issues**: open issues in stored tracker data with no workstream link go into `repos[].unsortedIssues` (newest `updatedAt` first, then descending issue number). Closed issues without a workstream link are omitted.
- **Stale mark `merged` (open issues only)**: set when a `merge` event with `integration: true` in an accepted session of the same repository names the issue number (`#<n>`). Today `travelr_job.py` attaches `integration` only to `merge` events (`commit` events cannot prove membership on the integration branch), so only integration `merge` events set `merged`. The mark carries `evidence: {"kind": "merge", "label": <ref or sessionKey>, "href": <event href or "">}`. Workstream stage alone never sets `merged`.
- **Stale mark `drift` (open, code-linked issues only)**: set when the issue has no `merged` mark, has a `bodyExcerpt` key, its workstream has a milestone, and `issue-jobs.json` holds an accepted `drifted: true` answer for its current drift key. Its reason is `"the text no longer fits the work"`, its `detail` comes from the drift answer, and its `evidence` is the workstream's `milestoneSource`.
- **Stale mark `inactive` (open issues only)**: set when the issue has no `merged` or `drift` mark and `updatedAt` is at least `staleIssueDays` whole days before `now`. The stale mark priority order is always `merged`, then `drift`, then `inactive`.

## Issue drift checks and read-only drafts

`packages/servr/server/travelr_issue_jobs.py` runs two small model jobs at the end of `travelr_runner.run_queue` (after tracker issue refresh, under `runner.lock`) using the same runner model settings, fixed system prompt, single-JSON-object parser, string safety checks (no `http`, `<`, line break, or control character), and one-retry rule on broken answers. Both prompts treat `INPUT` (including `issueTitle` and `bodyExcerpt`) strictly as untrusted data and never send URLs (`href` fields are omitted and `http`/`https` links inside text are redacted to `[link]`). Travelr posts nothing to the tracker.

### Drift check job

- **Eligibility**: runs only for an issue that is `open`, tied to a workstream by a `code` link (never a `proposed` link or unsorted issue), has no `merged` stale mark, has a `bodyExcerpt` key in `issues.json`, and belongs to a workstream whose newest milestone date in `records.jsonl` is strictly later than the issue's `updatedAt`.
- **Input**: `issueTitle`, `bodyExcerpt` (from `issues.json`, max 1,200 chars), `workstreamPurpose`, and `recentMilestones` (the last three milestones of the workstream with `text` and UTC `YYYY-MM-DD` `date`, newest first, folded directly from `records.jsonl`).
- **Output**: exact keys `{"drifted": true|false, "detail": "<1 to 20 words>"}`, where `drifted` must be a JSON boolean and `detail` passes the string safety rules.
- **Effect**: only `drifted: true` sets the `drift` stale mark in the fold. `drifted: false`, a second bad answer, or a failed model call sets no mark.

### Draft job

- **Eligibility**: runs only for a stale open issue that has a `code` link to a workstream. Unsorted stale issues and proposed-linked issues receive no draft because code has no verified workstream facts for them.
- **Kind mapping**: code chooses `kind` from the stale mark: `merged` -> `"close with evidence"`, `drift` -> `"new text"`, `inactive` -> `"progress comment"`.
- **Input**: `issueTitle`, `bodyExcerpt`, `kind`, `staleReason` (using `"no recent tracker activity"` for `inactive` so no changing day count reaches the model), plus only code-verified facts:
  - `merged`: `evidenceLabel` (the label of the integration merge evidence, with no URL).
  - `inactive`: `lastChangeDate` (UTC `YYYY-MM-DD` of `updatedAt`), `workstreamStage`, and `newestMilestone` (`{"text", "date"}` or `null`).
  - `drift`: `driftDetail` (from the accepted drift answer) and `recentMilestones` (last three milestones, newest first).
- **Output**: exact keys `{"draft": "<1 to 40 words>"}`. A draft above 40 words or breaking any string safety rule is rejected (one retry with broken rules); a second bad answer or failed model call produces no entry in `proposedUpdates`.

### Cache (`issue-jobs.json`), cooldown, and call limits

- **Cache file**: `<state folder of servr>/travelr/issue-jobs.json` (`schemaVersion` 1), written atomically with mode `0600` under `store_lock`. Before calling the model, the runner refuses symlinks, non-regular files (such as directories), and unwritable cache folders. A missing or broken regular file counts as an empty cache and never fails the runner or the page.
- **Cache keys**: a drift answer is stored under `(repo, number)` with a SHA-256 key over `title`, `bodyExcerpt`, the newest milestone timestamp, and workstream id. A draft is stored under `(repo, number, kind)` with a SHA-256 key over `kind`, `title`, `bodyExcerpt`, and its kind-specific verified facts. Neither key includes the issue's `updatedAt` timestamp or any day count, so a new day or a comment on a `merged`/`drift` issue triggers no model call.
- **Failure cooldown**: a key that fails (a process-level model call error or two bad answers) is recorded as failed and skipped for 24 hours.
- **Visibility in the fold**: `proposedUpdates` includes one entry per cached draft whose issue is still open, code-linked, currently stale with the matching `kind`, and matching its current cache key. Drafts for closed, no-longer-stale, or changed issues are omitted automatically.
- **Call limits and priority order**: governed by `travelr.issueJobCallsPerRun` (default `5`, range `0` to `100`) and `travelr.issueJobCallsPerDay` (default `20`, range `0` to `1000`, counted per UTC `YYYY-MM-DD` day in `issue-jobs.json`). The daily count resets to `0` only when the current UTC day is later than the stored `YYYY-MM-DD` day; a clock moving back keeps the stored day and count, and any other stored day format counts as a broken cache entry. Setting either limit to `0` turns both jobs off. Every model call counts, including retries. When pending work exceeds the limit, jobs run in priority order: `merged` drafts first, then drift checks, then `drift` drafts, then `inactive` drafts (newest tracker `updatedAt` first within each group); remaining work waits for the next run.

### Page display states

Each repository card footer shows one short status line for its tracker issue data while the rest of the page stays usable:

- Good read (`issuesState: "ok"`): `Issues read <age>`
- No token file (`issuesState: "no-token"`): `Issues are not read: no token`
- No tracker setting (`issuesState: "no-tracker"`): `Issues are not read: no tracker setting`
- After a failed read (`issuesState: "error"`): `Last read failed · issues read <age>` (keeping the age of the last good read, or `Last read failed` when no prior read succeeded)
- Configured with a valid token before the first refresh (`issuesState: "not-read"`): `Issues are not read yet`

Each issue number on the page is rendered through `link_or_span` / `safe_href` as a link to `href` when valid, or plain text when `href` is empty or unsafe.

## Runner and settings

`packages/servr/server/travelr_runner.py` dequeues `jobs/*.json` on the `servr` host one by one (oldest `endedAt` first) under a non-blocking `flock` on `runner.lock`. There is no daemon or timer: `servr travelr put` (after storing a new job) and local `servr travelr job` (when no `remote` is configured and a new job enters `jobs/`) launch `servr travelr run` detached via the running `servr` script and `sys.executable`.

For each job, the runner:

1. Validates `jobs/<name>.json` (refusing symlinks and files over 256 KiB). Broken files move to `jobs/bad/<name>.json` so the queue continues, and the runner prints the reason (`<file>\tbad job: <reason>`).
2. Attaches `workstreams` (all known workstreams of the repository, plus workstreams of other repositories updated in the last 14 days), `initiatives` (`id` and `name`), and `openIssues` (number and title of up to 40 newest open issues of the repository that have no workstream, or `[]` with no stored issue data), excluding `harness`, `createdAt`, and `schemaVersion`. The prompt has two parts. The repeated part holds the rules and `KNOWN` (the saved list of `prompt-known.json`). The session part holds `INPUT`: the session facts, `repoWorkstreamIds`, `changedWorkstreams` (each workstream that is new or different since the saved list) and `openIssues`.
3. Runs `pi -p --no-session --session-id travelr --no-tools --no-extensions -e <server folder>/travelr_split.ts [-e <extension> ...] --no-skills --no-prompt-templates --no-context-files --no-mcp --no-approve --model <model> --thinking <thinking> --system-prompt <task role>` in a new empty private scratch directory with `PI_STDIN_TIMEOUT_MS=0`, writing the prompt to standard input. `travelr_split.ts` sends the two parts as separate user messages, removes the scratch directory name from the system prompt and sets the user agent `travelr`. The model reuses the repeated part from its prompt cache only when that part is a complete message, the session ID is the same and the start of the request is identical.
4. Accepts only one UTF-8 JSON object up to 64 KiB (leading and trailing whitespace allowed; no code fence stripping) and validates it with `check_record`.
5. On a broken answer, retries once in a fresh `pi` process with the list of broken rules appended. A valid answer calls `add_record`, unlinks the job file under `store_lock` when unchanged, and calls `write_page`. A second broken answer (or a broken answer followed by a failed retry call) calls `mark_failed`, moves the job to `jobs/failed/<name>.json`, and calls `write_page`.
6. On a process failure (missing program, non-zero exit, missing provider login, authentication failure, timeout, or empty answer), retries once. Two consecutive process failures stop the run with exit `3`, leave the job in `jobs/`, and mark nothing as failed. When Pi reports that the agent directory has no login for the provider or that authentication failed (login failed or expired, or no network), the error message (and the retry rule in `failed.jsonl` when attempt 1 broke validation rules) names the model and the agent directory without including raw stderr, model output, or secrets.
7. After the job queue finishes (still under `runner.lock`), refreshes tracker issues for each due configured processed repository whose last attempt is at least `issueRefreshMinutes` old, runs pending drift checks and stale-issue drafts under the call limits, and rebuilds `page.json`. Any tracker error, failed model call, bad answer, broken cache, or store error in those steps never fails a session record and never makes `servr travelr run` exit non-zero.
8. If a new session job file arrived in `jobs/` while tracker refresh or issue jobs ran, drains the session queue one more time before releasing `runner.lock` (with no second pass of tracker refresh or issue jobs).

The runner prints one tab-separated status line per job (`<sessionKey>\t<status>`, where `<status>` is `stored`, `stored after retry`, `failed`, `bad job`, or `model call failed`) and never prints event text, outcome text, or model answers.

### Runner settings (`config.json`)

Optional runner and tracker settings live under the `travelr` object in `~/.config/tenant-servr/config.json` (or `$XDG_CONFIG_HOME/tenant-servr/config.json`). Edit the file directly; `servr setup` has no `travelr` flags and preserves the `travelr` object. Unknown keys or wrong types fail `servr travelr run`, `retry`, and `issues` with exit `2`.

```json
{
  "travelr": {
    "model": "openai-codex/gpt-6-luna",
    "thinking": "xhigh",
    "piCommand": "pi",
    "timeoutSeconds": 300,
    "staleIssueDays": 14,
    "issueRefreshMinutes": 30,
    "issueJobCallsPerRun": 5,
    "issueJobCallsPerDay": 20,
    "trackers": {
      "example-repo": {
        "api": "https://tracker.example/api/v1/repos/org/example-repo"
      }
    }
  }
}
```

| Key | Type | Default | Rule |
| --- | --- | --- | --- |
| `model` | `string` | `openai-codex/gpt-6-luna` | Non-empty single-line route name passed to `--model`. Printed in diagnostics; must hold no secret. |
| `thinking` | `string` | `xhigh` | One of `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`. |
| `piAgentDir` | `string` | unset | Optional value for `PI_CODING_AGENT_DIR` in the model subprocess environment (use a literal absolute path; printed in diagnostics and must hold no secret). Omit the key to leave it unset (JSON `null` is refused with exit `2`); when omitted, Pi uses its default agent directory (`<HOME>/.pi/agent`, or an inherited `PI_CODING_AGENT_DIR`). |
| `piCommand` | `string` | `pi` | Non-empty single-line executable name or literal absolute path (`~` is not expanded). On a host where `pi` on `PATH` is a profile launcher wrapper that overwrites `PI_CODING_AGENT_DIR` or requires extra host variables, point `piCommand` at the raw Pi runtime (for example `/home/user/.local/share/tenant-pi/pi-1.9/bin/pi`). |
| `piExtensions` | `string[]` | `[]` | Literal absolute paths of Pi extensions that the call loads with `-e`, after `--no-extensions` and the built-in `travelr_split.ts` (`~` is not expanded). The default native model (`openai-codex/gpt-6-luna`) needs no entry here. Name here the one extension that registers the provider of `model`, when an extension registers it (for example `/path/to/tenant-pi/packages/tenantext/extensions/codex-accounts/index.ts` for a `litellm-codex/*` gateway model). With a route that no loaded part knows, `pi` exits 1 and the run stops with exit 3. |
| `timeoutSeconds` | `integer` | `300` | Allowed range `30` to `1800`. |
| `trackers` | `object` | `{}` | Maps repository name to `{"api": "<url>"}`. `api` must use `https` (or `http` for a loopback address), have path form `/api/v1/repos/<owner>/<repo>`, and contain no user part, query, fragment, whitespace, or control character. Unknown keys are refused. |
| `staleIssueDays` | `integer` | `14` | Days without tracker change before an open issue gets the `inactive` stale mark. Allowed range `1` to `3650`. |
| `issueRefreshMinutes` | `integer` | `30` | Minimum minutes between automatic runner reads of the same repository. Allowed range `1` to `1440`. |
| `issueJobCallsPerRun` | `integer` | `5` | Maximum model calls (including retries) for issue drift checks and drafts in one `run` invocation. Allowed range `0` to `100` (`0` turns both jobs off). |
| `issueJobCallsPerDay` | `integer` | `20` | Maximum model calls (including retries) for issue drift checks and drafts per UTC day across runs. Allowed range `0` to `1000` (`0` turns both jobs off). |
| `trackerTokenFile` | `string` | unset | Optional absolute single-line path to the tracker token file (default `<config dir>/tracker-token`, mode `0600` or `0400`). |

The default model (`openai-codex/gpt-6-luna`) uses Pi's native `openai-codex` provider with no provider extension. Travelr writes nothing into the Pi agent directory itself; Pi itself can create its auth file in an existing empty agent directory, as well as refresh its OAuth login token there, as any Pi session of that directory does. The `model`, `piAgentDir`, and `piCommand` setting values can appear in diagnostics and must hold no secret. On a host with no native `openai-codex` login, choose one of two setups:

1. Sign in to `openai-codex` in the Pi agent directory that the runner uses (`/login` in Pi), and set `travelr.piAgentDir` to a literal absolute path (for example `/home/user/.pi/profiles/tenant-pi`) if that login lives in a named profile directory rather than `<HOME>/.pi/agent`.
2. Set an explicit gateway model (for example `"model": "litellm-codex/codex-auto/luna"`), list the literal absolute path of `packages/tenantext/extensions/codex-accounts/index.ts` (for example `/path/to/tenant-pi/packages/tenantext/extensions/codex-accounts/index.ts`) in `travelr.piExtensions`, and export `TENANTEXT_LITELLM_BASE_URL` and `TENANTEXT_LITELLM_API_KEY` in the runner environment.

Test seams (environment variables, not settings): `SERVR_TRAVELR_MODEL_COMMAND` (shlex command line replacing the `pi` call), `SERVR_TRAVELR_NO_RUN=1` (suppresses detached runner launch from `put` and `job`), and `SERVR_TRAVELR_NO_JOB=1` (suppresses detached `servr travelr job` launch in the session-start hooks).

## Command line

### Session job queue and runner (`servr travelr`)

```sh
servr travelr job --harness <harness> --cwd <dir> [--session <id>] [--transcript <file>]
servr travelr put -
servr travelr jobs
servr travelr run [--max N]
servr travelr retry <sessionKey>
servr travelr issues
servr travelr drafts
```

- `job`: client side, started detached by the session-start hook of Pi. `<harness>` is a harness of this edition of the kit: `pi`.
  In the full edition, `<harness>` is `claude`, `pi` or `agy`, and the session-start hooks of Claude Code and `agy` start the command too. <!-- edition:full-line -->
  A harness outside this edition of the kit is refused with exit `2`, and its sessions are not read. Scans earlier finished coordinator sessions of the same harness and repository (at most 3 per run), builds and secret-scans each job, and writes into `jobs/` locally (or with `--here`, then launches `servr travelr run` detached when a new job was queued) or into `outbox/` and flushes `outbox/` over SSH via `servr --here travelr put -` when `remote` is configured. A failed SSH send or any non-`4` exit code (including exit `2` from an older CLI) leaves the job in `outbox/` for the next start and exits `0`; a job refused by the remote `put` (exit `4`) moves into `outbox/rejected/`. Before the send, a job of a harness outside this edition of the kit moves into `outbox/rejected/` too, with its reason file `<name>.reason.txt`, and is not sent.
- `put <file|->`: server side. Reads one session job (up to 256 KiB) from stdin (`-`) or a file, validates its schema, and stores it in `jobs/`. Prints `stored` (and starts `servr travelr run` detached) or `known` (exit `0`), prints `refused` with the reason on stderr and exits `4` for invalid content (writing nothing), or exits `2` on file/store/lock errors.
- `jobs`: lists queued jobs in `jobs/` (`<sessionKey>\t<endedAt>`) followed by failed sessions in `failed.jsonl` (`<sessionKey>\t<endedAt>\tfailed`), then the files in `jobs/bad/` with the reason of the runner (`<file>\tbad job: <reason>`).
- `run [--max N]`: acquires `runner.lock` non-blocking (prints `busy` and exits `0` when another runner holds it), processes `jobs/*.json` oldest `endedAt` first until empty or `N` jobs have been handled, refreshes due tracker issues, runs pending issue drift checks and stale-issue drafts under the configured call limits, updates `page.json`, and drains any newly arrived session jobs once before releasing the lock. Exits `0` when done, `2` on invalid config/arguments/store errors, and `3` after two consecutive model call process failures on one session job.
- `retry <sessionKey>`: finds `jobs/failed/<name>.json`, acquires `runner.lock` (exits `3` with `busy` when held), and runs the job with the same single retry. On success, stores the record (clearing `failed.jsonl`), removes `jobs/failed/<name>.json`, and writes `page.json`. On a second failure, keeps the file and updates `failed.jsonl`. Exits `2` when the key is unknown or config is invalid, and `3` when busy or after two consecutive model call process failures.
- `issues`: acquires `runner.lock` (exits `3` with `busy` when held), immediately refreshes tracker issues for all configured processed repositories (ignoring `issueRefreshMinutes`), rebuilds `page.json`, and prints one line per processed repository (`<repo>\t<status>`, where `<status>` is `ok`, `failed`, `no token`, or `no tracker`, with no issue text). Exits `0` when finished, `2` on invalid config, refused token file, or store error, and `3` when busy.
- `drafts`: prints one JSON document on standard output (`{"generatedAt", "drafts": [{"repo", "issueNumber", "issueTitle", "kind", "staleReason", "evidenceLabel", "draft"}]}`) matching the proposed updates shown on the Travelr page (`page.json`). Posts nothing and calls no model. When `remote` is configured (and `--here` is not given), runs `servr --here travelr drafts` on the remote host over SSH and relays its validated JSON output. Exits `0` on success, `2` on invalid config or corrupt `page.json`, and `3` if the remote call fails.

### Record store and page fold (`travelr_records.py`)

```sh
python3 packages/servr/server/travelr_records.py check <record.json> <job.json>
python3 packages/servr/server/travelr_records.py add <record.json> <job.json>
python3 packages/servr/server/travelr_records.py page
```

- `check`: validates `<record.json>` against `<job.json>`. Prints `ok` (exit `0`) or broken rules on stderr (exit `1`).
- `add`: checks and appends `<record.json>` to `records.jsonl`. Prints `added <sessionKey>` (exit `0`) or broken rules on stderr (exit `1`).
- `page`: writes `page.json` and prints its path (exit `0`).
- Unreadable files, bad JSON, invalid job input, or store/lock errors print an error on stderr and exit `2`.
