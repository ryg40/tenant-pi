# Owner-task rail (owner-popup)

When a Claude Code coordinator in a Herdr terminal ends a turn with a dummies report that has `Owner` or `Owner decides` actions (the `Do` and `Decide` lines of the `## Owner` section in detailed report syntax 2), the owner-task producer streams those tasks as one A2UI v1.0 surface for each coordinator terminal (`owner-tasks:<address>`, for example `owner-tasks:t11y`) over a local WebSocket. The old shared surface ID `owner-tasks` is not sent. Each surface holds only the rows of its coordinator, with its own header naming the coordinator, its own status line, its own `Send N answers` button, and its own `Close` button. A locked surface has no `Send N answers` button, and the pending form of a send has no button.

The title of the header (`hdr_title`) is the space name of the coordinator terminal: the text of its `hc get` label `where` before the last ` / `, for example `tenant-comfy` for `tenant-comfy / 1`. When the terminal has no such label, the title is `Owner tasks`. The caption `hdr_coord` holds the name and the address of the terminal, for example `tenant-comfy-coordinator-1 · t1s8`, or the address alone.

In both syntax 2 forms, a card shows up to the first two context bullets below the row text. The `open_text_<label>` component carries the lines together, also after the owner answers. The phone inbox reads this same text. Web Push sends the pane name and kind, not the row text. The bullets do not enter the choices, the model requests or the `[Owner popup]` answer.

The surface has two columns:

- The left column shows all open rows of the coordinator, stacked in report order. An open row has no answer yet, or it is a risky row whose answer waits for its Confirm. Each open row has its label, tags and text, one button for each answer side by side (at most three), and one "Other answer" field with a "Use text" button beside it. A risky row with a chosen answer also has a "Confirm" row. A writer row that is still writing shows its text only. When every row has an answer, the left column holds one line that says so.
- The right column lists only the answered rows, in report order. Each answered row has a check box, its label and full text, and its answer.

A click on an answer answers that row and checks it. The row leaves the left column, and the rows below it move up. A click on "Use text" makes the text in the field of that row the answer of that row, by the same rule; with an empty field no answer changes, and the status line says why. A risky row stays in the left column after its answer, with a "Confirm" row that names the whole answer; it moves to the right column at its Confirm. No component of a risky row shows a check mark before its Confirm: its chosen answer button has the variant `primary` and the prefix `Chosen: `. The Confirm button approves only the answer that its surface shows. When the answer changed after that surface (a new answer, a new "Use text" or a cleared check box) and the row shows a Confirm button again, the producer refuses the press, draws the surface again, and the status line says that the answer changed. When the row shows no Confirm button now, for example after a cleared check box and no new answer, the press of the old Confirm stays silent. A Confirm is never kept for a later answer. When the decider marks an answered row risky later, the row goes back to the left column with its answer and a "Confirm" row, and it leaves the header count and the send line until its Confirm; a send that has already started keeps its list. A click on the check box of an answered row clears the answer and custom answer text of that row, and the row goes back to its place in the left column. Unsent text typed in the field of a row is no answer until "Use text"; renderers keep it locally by `(surfaceId, walkr_draftKey)` while the producer always draws `""` in `/rows/<label>/other`. When the owner clicks "Send N answers", the producer sends one `[Owner popup]` line back to that coordinator terminal at once. The line holds only the answered rows, so a risky row only after its Confirm.

The layout is the contract with the owner-rail mod of the Herdr app. The `root` Column carries the extension `owner_rail_layout: "two-column"` in `@metadata.extensions`. Its children are `header`, optional lines such as `status_line`, and `body`, a Row of the Columns `left` and `right`; `body` is the last child. The surface uses only standard components (`Text`, `Row`, `Column`, `Button`, `TextField`), so a mod that does not know the contract draws it stacked, and its buttons still work. The ids, with `<label>` the row label, `<slot>` the 1-based slot among open rows with options (or among pending Confirm rows), and `<i>` the 1-based answer button position (`1` to `3`; the option ID `o1` to `o5` goes in `action.event.context.optionId`):

| Place | Ids |
| --- | --- |
| Header | `header`, `hdr_title`, `hdr_coord`, `hdr_status`, `hdr_count`, `btn_send`, `btn_close` |
| Root lines | `status_line` |
| `left`, for each open row, as direct children of `left` | `open_text_<label>` (Text), `answers_<slot>` (Row of the Buttons `answer_<slot>_<i>`), `confirm_row_<slot>` (Row of `confirm_msg_<slot>` and the Button `confirm_<slot>`, only for a risky row with an answer), `row_<label>` (Row of the TextField `other_<label>` and the Button `use_text_<label>`) |
| `left`, other lines | `pending_text` (the pending forms), `more_rows_note` (folded tail open rows past the stream limit), `all_answered_text` (no open row) |
| `right`, for each answered row | `row_<label>`, a Row of the check box Button `use_text_<label>`, the Text `open_text_<label>` (the row text) and the Text `other_<label>` (the answer); `more_answered_note` if tail answered rows fold |

The label Text of a variable-label Button has the id of the Button with `_lbl` added; repeated constant Buttons share `lbl_use_text` (`"Use text"`), `lbl_confirm` (`"Confirm"`), and `lbl_checked` (`"[x]"`). Each row reuses its four stable IDs (`row_<label>`, `open_text_<label>`, `other_<label>`, `use_text_<label>`) across `left` and `right`, and option/confirm rows reuse slot IDs (`answers_<slot>`, `answer_<slot>_<i>`, `confirm_row_<slot>`, `confirm_<slot>`), keeping every drawn view within the stream limits (200 components, 65,536-byte frame), including 15 open rows with pending Confirms. When a state still exceeds either limit, folding always leaves room for at least one open row while any open row remains: tail open rows fold behind `more_rows_note`, and when answered rows leave no room for an open row (or exceed the limit on their own), tail answered rows fold behind `more_answered_note` while `hdr_count` keeps the total answered count visible. Send carries only the visible answered rows in `right` (never folded answers), and `btn_send` notes how many answered rows wait; each fold note names a way forward that exists (answering a visible open row, or sending or unchecking visible answers). The card removes paired `**` marks from each context bullet and shows at most 400 characters per bullet. It shortens the action text only on byte overflow. A check box Button has the extensions `owner_rail_role: "check"` and `owner_rail_checked`; the answered row text `open_text_<label>` has `owner_rail_role: "row-text"`. Each `other_<label>` TextField carries `walkr_maxLength` (`1000`) and `walkr_draftKey` (1 to 128 visible ASCII characters): the identity of the question whose free text the field holds, equal across redraws, replacements, and report revisions where `takeOverRows` carries the row, and different whenever it does not.

![The owner-task rail of the Herdr app with four cards of one example report. The focused card B asks "How the footer shows the quota: as a percent, or as a bar." and shows the answers "As a percent", "As a bar" and "Not now: ask me again later" and the field "Other answer". The compact cards C and D have the mark "risk", card E has the mark "owner step", and each has a Focus button. The header shows "Owner tasks", the coordinator name, "no decider", "0 of 4 answered", Send answers and Close.](images/owner-rail-suggestion.png)

The picture shows the old layout of one row of cards, before the two-column surface and its stacked rows. It is from the Herdr app, with the demo report of the kit (`owner-popup/fixtures/mockup-report.md`) and no decider in reach.

## When a row shows, and when Send works

A row shows only when it has no condition. A row with a condition (the text between the actor and the colon, for example `Owner decides, after the review: ...`, or the italic text after the label, for example `*After the review:* Decide: ...`) gets no row on the surface. A report whose owner rows all have a condition gives no surface. The header count and the send line count only the rows on the surface. The coordinator repeats the row with no condition in a later report when it is ready for the answer.

Send works only while the coordinator sits at its prompt and can receive. The hook events give this state: from its Stop event (the end of a turn with a report) to its next turn-start event. A delivered send starts a turn, and a line that the owner types in the terminal starts one too. From a delivered send that leaves rows, or from a turn-start, to the next report, the surface is locked:

- The rows that were not sent stay on the surface.
- The status line says that the coordinator works and that Send is possible again after its next report.
- The header has no Send button, and the producer refuses a `send` action.
- Answers, "Use text", Confirm, the check boxes and typed text still work, so the owner can prepare answers.

The next Stop report of the coordinator replaces the rows. The producer matches rows by the whole text after the actor, not the label. The text must occur once among the old rows and once among the new rows. Without a match, the row starts with no answer and a fresh `walkr_draftKey`. A match keeps the `walkr_draftKey` and the text from "Use text". It keeps the chosen option and check mark only if all context bullets match in order. An old row in the line of a send that still runs, or in the line of a send with an unknown result since the last report, gives nothing to a new row, because its answer can have arrived. This holds also when a turn-start came after the unknown send, or when the unknown result came on a locked surface. A later delivered send of the same surface ends these possibly-sent marks, so a row of the unknown line that is still on the surface can give its answer again. The exception is a row that a press unchecked because the old receipt of its line was already gone (see the retry rules below): its mark stays until the next report, unless a delivered send holds that row itself. A retry whose line is unchanged reuses the line and its receipt only while the receipt is young enough and still present. A receipt verifies at most one time, so at most one copy of the line verifies; this is not a promise that one copy verifies. When the young receipt of the first line is already gone at a later press, the first line arrived: the rail removes the rows of that line, sends nothing in that press, and locks the surface until the next report. When an old receipt is already gone, the rail cannot tell whether the line arrived: the rows stay and are unchecked, nothing is sent, and the surface does not lock. If a chosen option carries over but no longer has a matching button, its text becomes the typed answer. A risky row needs a new Confirm, because the report revision is new. A taken-over answer of a row that was risky in the old report, by its words or by the decider, also needs a new Confirm: it stays in the left column, out of the header count and out of the send line, until its Confirm or until the decider of the new report says that the row is not risky. An old row with no equal new row ends. A report with no owner rows ends the surface. With no next report, the locked surface stays until `Close`, or until herdr-core says that the terminal of the coordinator does not exist or is not live.

The status that `hc get` reports does not decide this state. A Claude Code coordinator that holds background waits (for example `ask.py` with its `hc send --wait` child, or a shell loop) sits at its prompt, but the core can report it as `working`. A press for a coordinator whose surface is not locked therefore sends at once, whatever the status.

The `UserPromptSubmit` hook runs for each prompt that starts a turn: a line that a person types, a `<hc from=...>` message of another agent, and the notification of a background task. It also runs when a message arrives while a turn runs; the surface is already locked then. These cases can make the events differ from the real state, and each one locks the surface rather than unlocks it:

- The Stop hook writes no event when the turn ends with no text. The Claude Code hook documentation says that the Stop hook does not run when a person stops the turn. In both cases the surface stays locked until the next report.
- A prompt that starts no model turn still writes a turn-start event: the surface stays locked until the next report.

The kit's Stop hook can ask once for missing Owner bullets, a missing `Only you: ` reason, or a `Do` row with a step that the agent can do, in its dialog reminder. In that case the rail receives the final report, even if the row is still not corrected.

A Stop hook of another plugin that blocks the end of a turn would let the turn go on after the Stop event. Pi coordinators write no events, so the rail shows no surface of a Pi coordinator.

The feature is opt-in and runs from the kit checkout. Without its settings file, the hooks do nothing.

## How options are built

| Row kind | Source of options | Model calls |
| --- | --- | --- |
| `Owner decides` with named choices | Strict splitter on the first sentence (after the last `: ` when present, split on `, `, `, or `, or ` or `; 2 to 4 parts of 2 to 120 characters; splits explicit 3- or 4-term uniform-case single-word lists after `: ` such as `JSON, YAML or TOML`, and refuses ambiguous comma + bare `or` mixes such as `Paris, France or London`, two-part comma pairs with no `or`, and fragments with no standalone verb or noun; a comma or `or` inside balanced `( )`, `[ ]` or a backtick code span is not a split point) plus the two fixed answers `"Not now: ask me again later"` and `"Explain the trade-off first"`. | Decider only (loopback) |
| `Owner decides` with no split | Isolated Pi writer (`openai-codex/gpt-6-luna`, thinking `medium`) writes candidate answers; the fixed answers join them. | Writer, then decider |
| `Owner decides` with `"needs a grilling round"` | `"Start a grilling round"` first, then any split choices as text. | None |
| `Owner` (owner step) | Fixed: `"Done"`, `"Not now"`, `"Ask the coordinator for another way"`. Never gets a recommended mark. | None |

The decider combines ranking (`choice`) and a risk gate (`noul`) in one request per row against `http://127.0.0.1:9301/v1/systemone` (loopback only, `redirect: "error"`). No option is ever preselected. A `"recommended"` mark appears only on non-risky `Owner decides` rows when the top probability and margin pass the configured thresholds (start values: top probability 0.55 or more, margin 0.15 or more). A risky row (risk probability 0.30 or more, or a match on the fixed destructive-verb/object word list) never receives a recommended mark and requires clicking `Confirm` before Send includes it. Preflight checks `/health` with a 150 ms per-attempt cap and retries once after a timeout inside the 2 s phase budget (with no retry when the optional lock file is known to be held). When the decider is unreachable, slow (400 ms per row, 2 s phase limit), or blocked by its lock file, the header shows `no decider`, rows keep report or writer order without probabilities, and the fixed word list still enforces the risk gate.

For each row, the producer checks these key sources in order:

1. `DeciderConfig.apiKey`, if set. An explicit empty string disables authentication.
2. The private key file shared with the memory ranker. This file takes priority over a stale session environment.
3. `DECISION_API_KEY` (or the variable named by `DeciderConfig.keyEnv`). Without a key, the producer sends no authorization header.

The optional file is `~/.config/owner-popup/decider.key`. An absolute `XDG_CONFIG_HOME` replaces `~/.config`.
The current user must own the `owner-popup` folder and the file. Neither can be a symbolic link.
The folder must not allow group or other writes. The file must be a regular file with no group or other access (for example, mode `0600`).
Use one nonempty line of printable ASCII, at most 4,096 bytes including any final LF or CRLF.
The reader trims surrounding whitespace. A missing file causes no warning.
For an invalid or unreadable file, the reader writes one short reason to standard error without the key, once while the rejected file, folder and reason stay unchanged. It then tries the environment.
On Linux, the reader opens the file through `/proc/self/fd/<fd>/decider.key`; without accessible `/proc/self/fd`, that open gets `ENOENT` and falls back silently to the environment even with a valid file.
On macOS, the reader keeps the folder descriptor open and compares the named folder against it before reading; that check is not atomic against a swap-and-restore before the recheck, though the file descriptor still enforces owner, type and mode checks.
Rotate the file atomically (write a mode `0600` temporary file in `owner-popup` and rename it over `decider.key`) to avoid a partial read. The next request uses the replacement without a restart.
The hook starts the detached producer with standard error disabled.

The default model ID of the decider, `pplx-decider-flash-v1.3-Q4_K_M`, names the model of the reference setup. Set the model ID to one that your local decision endpoint serves. The `model` field of the decider settings (`DeciderConfig.model`) sets it for a program that starts the producer, and `measure-decider.ts --model` sets it for a measurement. The producer command has no option or environment variable for the model: it always sends the default.

The producer accepts only a loopback decider address. When the decision model runs on another computer, a local forward gives it a loopback address, for example this command as a kept systemd user unit:

```sh
socat TCP-LISTEN:9301,bind=127.0.0.1,reuseaddr,fork TCP:<model host>:<port>
```

Warning: through this forward, the report excerpts cross the network in plain HTTP. Use it only in a trusted network.

## What leaves the session

| Path | Text | Where it goes |
| --- | --- | --- |
| Decider | Bounded excerpt (at most 800 characters; see exact rule below) and one task text per request; never `## Checks` or any other `## ` section, code fence, `>` quote line other than a warning, or transcript | Loopback (`http://127.0.0.1:9301`), local container, no gateway |
| Writer | The same bounded excerpt and the task texts of unsplit `Owner decides` rows only | The native `openai-codex` provider (`openai-codex/gpt-6-luna`) by default; or the LiteLLM gateway (`TENANTEXT_LITELLM_BASE_URL`, `TENANTEXT_LITELLM_API_KEY`) when configured with a `litellm-codex/*` model |

How the bounded excerpt is extracted (`rows.ts:extractExcerpt`):

- Code fences and `>` quote lines are stripped first.
- Compact format (`**REPORT ...**` or `**OUTCOME**`) is recognized only at the report's legal start (the first non-empty readable line, or the first non-empty line after an `added:` line), never by searching later text; for a compact report, the excerpt holds that header line and any `**Warning:**` lines before `**Next:**` or any `## ` heading.
- Any other report is read as detailed format: the excerpt holds only the first paragraph and any `**Warning:**` lines appearing before the first `## ` heading. A quote warning `> **Warning:** ` enters the excerpt as a plain `**Warning:**` line. A warning line after the first heading stays out of the excerpt, but it still stops the next-prompt draft. A `**REPORT ...**` or `**OUTCOME**` line inside `## Checks` never enters the excerpt.

A report whose `Owner decides` rows all split never invokes the writer, so no text leaves the computer.

## Producer socket, actions, and remote SSH forward

The producer listens on `127.0.0.1` only:

- Default port: `18766` (override with `--port <port>`).
- Single-instance lock: the bound loopback TCP port (`127.0.0.1:<port>`) is the OS-released lock (no `producer.lock` PID file). A second daemon whose bind fails with `EADDRINUSE` retries the bind a few times over about 3 seconds before exiting 0 without touching event files, so a Stop event during an idle shutdown takes over once the old listener closes. Another program on the port turns the rail off until the port is free; the event files of that time stay in the private `events/` folder until the next producer start, which drops Stop events older than 10 minutes without a surface.
- WebSocket path: `/a2ui`.
- Local gate: refuses any non-loopback peer, any `Host` other than loopback on the bound port, any `Origin` header, any query or fragment, and any plain HTTP route. No client message or HTTP request can add a task.
- Limits: at most 4 connected clients, 16 KiB pre-payload client frame cap, 1 MiB send queue cap, at most 8 queued actions per client (newest dropped while `hc` is slow), 2-minute idle timeout (periodic WebSocket ping; clients that send nothing and answer no ping for 2 minutes are closed), and `checkA2uiMessages` validation on every outgoing frame.
- Per-coordinator surfaces: each coordinator terminal has its own surface ID `owner-tasks:<address>`. A client that connects gets one `createSurface` batch for each live surface. A new report of a coordinator creates or replaces only its own surface, and a send of the last rows, `Close`, a report with no owner rows, or the end of its terminal (see Auto-exit, and the press checks below) deletes only its own surface; other coordinators' surfaces stay unchanged and are not re-sent. A client gets `createSurface` for a surface ID only when it does not already have that surface; every redraw sends `updateComponents` and the whole data model (`updateDataModel` with path `""`) to every client, or `deleteSurface` followed by `createSurface` in one batch when replacing it. Generation invalidation is kept separate from wire deletion: an accepted report revision sends one `[deleteSurface, createSurface]` batch to each client that already holds the surface (so renderers keep `walkr_draftKey` drafts for carried questions), and sends a stand-alone `deleteSurface` only when no replacement follows. Same-revision redraws (including the pending form of a Send and the rows left after a send) draw in place where `checkA2uiMessages` accepts them and fall back to a replacement otherwise. At report intake, the producer refuses any report whose surface ID (`owner-tasks:<address>`) cannot pass `checkA2uiMessages` (for example an address too long for the 64-character ID limit), logging one `report-refused` event (`invalid-surface-id`) instead of accepting an undrawable surface. If a draw or redraw ever fails `checkA2uiMessages`, the producer keeps the last usable view on connected clients, logs one `draw-refused` event line, serves only a validated fallback (or none, refusing an undrawable initial report), and refuses every action from the retained view except `Close` (logging one `action-refused` event with `draw-refused`) until a valid redraw succeeds or the surface ends.
- Actions: `choose` (an answer button, `answer_<slot>_<i>`), `other` ("Use text", `use_text_<label>` in `left`), `confirm` (`confirm_<slot>`), `toggle` (a check box, `use_text_<label>` in `right`), `send` (`btn_send`) and `close` (`btn_close`). Each `choose`, `other`, `confirm` and `toggle` context names its own target row (`targetLabel`); a `choose` context also names its `optionId`.
- Action validation: each coordinator report carries a fresh revision bound as a literal in every rendered `Button` context, with the coordinator (`targetCoordinator`, `targetRevision`). A `confirm` context also binds `answerVersion`, a decimal string on the wire (for example `"2"`) that changes each time the answer of its row is set, replaced or cleared. A `send` context binds `answerVersion` to the exact version list of the currently checked (sendable) answers (for example `"B:2,C:5"`), so a stale Send from a draw whose checked answers changed before the press ran is refused. When a Send is accepted, the producer captures the accepted set of checked row labels and answer versions before running `hc get`; at launch, a row that became risky during the lookup may drop out, but no row outside the accepted set (for example a row whose `riskHold` cleared during `hc get`) may be added to that Send. Buttons carry only what they need: `use_text_<label>` (`other`) binds only its own `other_<label>` to `/rows/<label>/other`; `send`, `choose`, `toggle`, `confirm`, and `close` bind no draft field. The producer stores no unsent typed text and always draws `""` in `/rows/<label>/other` (a committed custom answer shows as the row's answer, as before). Renderers keep unsent typed text per `(surfaceId, walkr_draftKey)` while the surface lives (also while a pending form hides inputs) and restore it only into a `TextField` with the same `walkr_draftKey`. The producer keeps `walkr_draftKey` equal across redraws, replacements, and report revisions where `takeOverRows` carries the row, and assigns a new key whenever it does not (such as a different question under the same label, duplicate row text, or a `maybeSent` row). Extra `other_<label>` keys from older client builds are accepted and ignored (non-string, non-null values are still refused as `invalid-other`). Before any state changes, the producer validates `surfaceId` (must name a live surface matching the coordinator in the context), `sourceComponentId`, action name, and bound coordinator/row/revision/option/version literals against that coordinator's currently rendered surface, never against a row index from the client. The target row of `choose`, `other` and `confirm` must be drawn in `left`, and the target row of `toggle` in `right`. Actions for a surface that does not exist, or with a mismatched `surfaceId`, stale revision, unknown source component, a target row that is not drawn where the action needs it, an unknown coordinator/row/option, or a wrong target change nothing and send nothing. A `send` for a locked surface changes nothing and sends nothing. Only two kinds of refusal are visible. First, a press of a drawn `confirm` or `btn_send` of the current revision whose `answerVersion` is another string: it changes nothing and draws the surface again with a status line. A `confirm` or `send` with a missing or non-string `answerVersion` stays silent. Second, a press of a Button of a replaced view: it names the coordinator of a live surface and one of the last eight replaced revisions of that surface. The client that pressed gets the current surface again, with the status line "The view changed. Check the rows and press again."; the press changes no answer and withdraws no press of Send. The list of replaced revisions lives only across successful replacements of an active surface: Close, a send with no row left, the removal for a terminal that does not exist or is not live and a new report that does not replace the surface end it. So a stale revision that is not in that list (a forged revision, or one of a surface that ended) stays silent. Every other refused action stays silent. A client context value never becomes an `hc` destination unless that address currently holds a surface from an event.
- Auto-exit: drains pending events and ends itself after 10 minutes with no open surface and no connected client. At each idle check (every 30 seconds with the default idle time), for each surface, locked or open, with no pending form and no send in flight, the producer runs `hc get <address> --json`. When herdr-core says that the terminal does not exist (an error of the kind `not_found`) or is not live (a record whose `state` is not `live`, for example `finished` after `hc kill` with no `hc rm`), the producer ends the surface and deletes it: a terminal that ended writes no later report, so its surface would stay until a restart of the producer. A failed or slow `hc get` removes nothing.

When the Herdr app runs on another computer (for example a laptop connecting to a build host), forward the loopback port over SSH so the producer stays bound to `127.0.0.1`:

```sh
ssh -N -L 18766:127.0.0.1:18766 <host>
```

To keep the forward open, run it as a systemd user unit on the computer of the Herdr app. An example unit, `~/.config/systemd/user/owner-popup-forward.service`:

```ini
[Unit]
Description=SSH forward of the owner-task producer port
After=network-online.target

[Service]
ExecStart=/usr/bin/ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -L 18766:127.0.0.1:18766 <build host>
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
```

Start it with `systemctl --user enable --now owner-popup-forward.service`. `BatchMode=yes` needs a key that SSH can use without a prompt. `ExitOnForwardFailure=yes` ends the unit when the local port is in use, and `Restart=always` starts it again.

## Opt-in settings, hooks, and child environments

The Claude Code plugin registers two hooks in `claude-code/hooks/hooks.json` backed by `claude-code/scripts/owner-popup-hook.mjs`:

- `Stop`: outside Herdr, the shell skips Node. Inside Herdr, the launcher checks the rail settings before reading the input. It allows up to 1 MiB and 2 seconds for the input. Invalid, oversized or late input gives no reminder and no event. The optional dialog check runs separately, even without the rail. A missing check, an error or the 1.5-second deadline allows the stop. A block sends nothing to the rail. If the continuation ends with `Interrupt` or `StopFailure` instead of another `Stop`, the rail gets no report for that turn.
  For each allowed stop with nonempty text, including after a dialog, the enabled launcher writes `last_assistant_message` once. It uses a temporary file and an atomic rename to publish `stop-<16-digit ms>-<8 lowercase hex>.json` in `~/.local/state/owner-popup/events/`. The folder mode is `0700` and the file mode is `0600`. The event has a sub-millisecond timestamp. The launcher then starts the detached producer.
- `UserPromptSubmit`: writes at most one file per terminal (`turn-start-<address>.json`, allowing only letters, digits, `.`, `_`, and `-` in `<address>`, never starting with `-`, and writing nothing for another address) with a sub-millisecond timestamp via temporary file + atomic rename over any earlier file whenever the feature is enabled.

Both hooks write nothing when `CLAUDE_CODE_ENTRYPOINT` starts with `sdk-`. A `claude -p` or SDK run that a hook or a tool of the coordinator starts (for example the memory recall of a `UserPromptSubmit` hook) inherits `HC_TERMINAL_ID`. Its turns are not turns of the coordinator, and its Stop would end the receipt of an answer that the coordinator did not verify yet.

Neither hook writes a rail event unless `~/.config/owner-popup/settings.json` and its parent folder belong to the current user, are not symlinks, and are not writable by group or others (`mode & 0o022 === 0`), with `"enabled": true` and an absolute `kitRoot` whose directory path to `producer.ts` passes `isTrustedEntry` (each entry belongs to the current user or `root`, is not a symlink, and is not writable by group or others, `mode & 0o022 === 0`). A kit checkout with group-writable folders is refused silently by the `isTrustedEntry` check:

```json
{
  "enabled": true,
  "kitRoot": "/path/to/tenant-pi",
  "piAgentDir": "/path/to/pi-profile"
}
```

Optional keys in `~/.config/owner-popup/settings.json` (forwarded to `producer.ts` by the hook; JSON path values must be literal absolute paths and do not expand `~`):

- `port`: integer TCP port on `127.0.0.1` (`--port`, default `18766`).
- `lockFile`: absolute path to an optional decider GPU lock file (`--lock-file`).
- `piBin`: absolute path to the Pi binary for the writer (`--pi-bin`, `WriterConfig.piBin`, default `pi`). Set this to the raw Pi runtime (for example `/home/user/.local/share/tenant-pi/pi-1.9/bin/pi`) on a host where `pi` on `PATH` is a profile launcher wrapper that overrides `PI_CODING_AGENT_DIR` or requires gateway variables.
- `piAgentDir`: absolute path to the Pi profile agent directory used by the writer (`--pi-agent-dir`, `WriterConfig.piAgentDir`). When omitted, the writer uses the producer's `PI_CODING_AGENT_DIR` (forwarded from the hook when set), else `<HOME>/.pi/agent`.
- `writerModel`: explicit model route for the writer (`--writer-model`, `WriterConfig.model`, default `openai-codex/gpt-6-luna`).

When `piBin`, `piAgentDir`, or `writerModel` is present in `settings.json` with an invalid value (such as a relative path, a `~` path, a non-string, or `null`), the hook does not start the writer on default settings: it passes `--no-writer` to `producer.ts` and appends one `writer` event naming only the invalid setting key(s) (never their values) to `<state dir>/producer-events.jsonl`. The model and path values of valid settings (`piBin`, `piAgentDir`, `writerModel`) are printed in writer diagnostics and must hold no secret. A running producer keeps the settings it was started with until it exits (after 10 minutes idle, or when stopped).

The writer runs Pi with extensions (`-ne`), skills, prompt templates, context files, tools, MCP, and themes off, plus `--no-session`, `--offline`, and `--no-approve`. It uses the profile agent directory directly: no credential file is copied or linked, and the writer writes nothing into that directory itself (no session file, no settings change). Pi itself can create its auth file in an existing empty agent directory, as well as refresh its OAuth login token there, as each Pi session of the profile does. For the default native model (`openai-codex/gpt-6-luna`), the writer loads no extension and does not forward `TENANTEXT_LITELLM_BASE_URL` or `TENANTEXT_LITELLM_API_KEY`.

On a host with no native `openai-codex` login, choose one of two setups:

1. Sign in to `openai-codex` in the profile agent directory that the writer uses (`/login` in Pi), and point `piAgentDir` (or `PI_CODING_AGENT_DIR`) at that directory.
2. Configure an explicit gateway model such as `"writerModel": "litellm-codex/codex-auto/luna"` in `~/.config/owner-popup/settings.json` (or `--writer-model` / `WriterConfig.model`) with `TENANTEXT_LITELLM_BASE_URL` and `TENANTEXT_LITELLM_API_KEY` in the environment. When the configured model starts with `litellm-codex/`, the writer loads the `codex-accounts` extension (`-e`, overrideable via `WriterConfig.codexExtensionPath`) and forwards those two gateway variables. The gateway route still requires an existing Pi agent directory (`piAgentDir`, `PI_CODING_AGENT_DIR`, or `<HOME>/.pi/agent`).

When the agent directory is missing, Pi reports that the provider has no login, or Pi reports an authentication failure (login failed or expired, or no network), the writer returns no suggestions with a clear reason naming the agent directory and the model (never printing or logging raw stderr, token, or secret text). The producer logs a `writer` event in `producer-events.jsonl` and shows only the fixed answers.

The producer takes only files matching the two hook event file name forms or its own reader-taken form (`reading-<pid>-<12 lowercase hex>.json`, left behind if an earlier producer crashed) in `events/` (never opening, renaming, or removing temporary files or unrelated files such as `notes.json`), renaming each matched file to a fresh private reader name before reading and removing it. It drains pending events on startup and directly before each send decision ordered by event time rather than by filename. The time of an event is its `timeMs` value, else its `at` value, else the modification time of its file. For each coordinator address, the producer tracks the time of the latest applied event (Stop or turn-start) and ignores any older event before removing receipts or changing rows; a newer Stop always replaces any previous rows for its address before eligibility checks (dropping Stop events older than 10 minutes without a surface), checks that `dummies` is `on` for `claude`, and checks that `hc get <address> --json` reports the coordinator role (`skill.role=coordinator`, a `-coordinator-<n>` name, or, with neither a role label nor a role name, a `where` label that ends in ` / coordinator` or ` / 1`, the first tab of a Herdr app space). Task sessions and unknown roles get no surface.

Child processes receive minimal allowlisted environments:

- Hook -> producer: `PATH`, `HOME`, locale/temp/XDG/CA paths, herdr-core routing variables (`HC_SOCKET`, `HC_SCOPE`, `HC_RUNTIME_DIR`, `HC_DRAFT_MS`), `PI_CODING_AGENT_DIR`, and `DECISION_API_KEY` (never `HC_TERMINAL_ID`, `HC_TERMINAL_SOCKET`, or unrelated session credentials); `TENANTEXT_LITELLM_BASE_URL` and `TENANTEXT_LITELLM_API_KEY` are forwarded only when the validated `writerModel` starts with `litellm-codex/`.
- Producer -> `hc`: `PATH`, `HOME`, locale/temp/XDG paths, and herdr-core routing variables only (never `HC_TERMINAL_ID`, `DECISION_API_KEY`, or `TENANTEXT_LITELLM_*`).
- Producer -> `pi` writer: `PATH`, `HOME`, locale/temp/XDG/CA paths, and the profile's `PI_CODING_AGENT_DIR` (never `DECISION_API_KEY` or `HC_*`); `TENANTEXT_LITELLM_BASE_URL` and `TENANTEXT_LITELLM_API_KEY` are forwarded only when the configured writer model starts with `litellm-codex/`.
- Producer -> `flock`: `PATH`, `HOME`, locale/temp paths only.

## Demo mode and CLI client

Run the producer on a free port with a synthetic fixture and `--print` (prints the `[Owner popup]` line with no receipt and no suffix instead of calling `hc send`):

```sh
node packages/tenantext/owner-popup/producer.ts \
  --demo packages/tenantext/owner-popup/fixtures/mockup-report.md \
  --parent t11y \
  --port 18776 \
  --print
```

In a second terminal, use the built-in `--client` command to inspect the surface and send actions without the Herdr app:

```sh
# Print the initial surface and live updates
node packages/tenantext/owner-popup/producer.ts --client --port 18776

# Choose option o1 for row B (row B moves to the right column)
node packages/tenantext/owner-popup/producer.ts --client --port 18776 --action choose --row B --pick o1

# Choose option o1 for risky row C, then confirm it
node packages/tenantext/owner-popup/producer.ts --client --port 18776 --action choose --row C --pick o1
node packages/tenantext/owner-popup/producer.ts --client --port 18776 --action confirm --row C

# Use a typed text as the answer of row D (--other is the text in the field of that row)
node packages/tenantext/owner-popup/producer.ts --client --port 18776 --action other --row D --other "Only the fixes"

# Uncheck row B (its answer ends, and it goes back to the left column)
node packages/tenantext/owner-popup/producer.ts --client --port 18776 --action toggle --row B

# Send the checked answers (prints one [Owner popup] line under --print)
node packages/tenantext/owner-popup/producer.ts --client --port 18776 --action send
```

After a send that leaves rows, the demo surface is not locked: no turn follows a print, so the rows left stay usable, with Send.

## Answer delivery, private receipts, and privacy log

Before building the `[Owner popup]` line, control characters, format characters, and line breaks are collapsed to spaces in every field (label, subject, selected option, and custom text), and `;`, `[`, and `]` inside field values are replaced with `,`, `(`, and `)` so no custom answer or field can imitate another row boundary.

The send line holds only the answered rows (checked, with an answer), in report order. A risky row needs its `Confirm` press before Send includes it. A press with no such row sends nothing and shows a status line.

When Send runs without `--print`, the surface changes at once to a small pending form: the header with no button, the line `Receipt pending for <coordinator>` in the left column, and no rows, so no second press can send. The producer also refuses a second Send of that coordinator from its arrival until the first one has its result; the refused press does not withdraw the first one. Only while `hc send` runs, a second line says that unsent text in the prompt of the coordinator may be the cause of a long wait. The form stays while `hc send` runs. After a good send, the producer removes only the sent rows:

- With no row left, the form ends (surface delete) at the turn-start event of that coordinator, or at the good send result when the turn-start came first. With no turn-start, it ends 20 seconds after the good send result.
- With rows left, the surface comes back locked. The left column shows `Receipt pending for <coordinator>: [B], [C]` with the sent labels until the same moment. When the turn-start came before the send result, this line does not show.

Each case below where no answer goes out brings the surface back in place of the form, with its status line and the answers unchanged, except a terminal that is not live: that surface ends. The producer drains pending events first, then reads `hc get <address> --json` (and drains pending events again). Then it checks, with no wait before the receipt:

- The surface is still the surface of the press (a new report or a `Close` ends it), and it is not locked (a turn-start locks it).
- No valid action for that coordinator arrived after the press. An arriving press counts toward withdrawal only after its envelope, surface, rendered Button, bound literals, and the action-specific checks of `processAction` pass (checked against the cards shown before the pending form while Send awaits `hc get`). A valid `Close` or row action withdraws the waiting Send, shows one status line, and keeps the rows; an unknown Button, mismatched literal, stale `answerVersion`, malformed frame, blank `Use text`, or draw-refused action does not withdraw it.
- `hc get` found the terminal, and its state is `live`. With another state (for example `finished`), the producer sends nothing and ends the surface, as the idle check does. When `hc get` gives no record, the producer sends nothing, keeps the rows, shows one status line, and runs the idle check of that surface at once: a failed `hc get` also gives no record, so only an error of the kind `not_found` ends the surface.
- The terminal is still the one of the report: `hc get` gives the same `address`, `pid` and `created_ms` as at the report, and the role is still `coordinator`. When one of them differs or is missing, the producer sends nothing, keeps the rows, and the status line says why. A reload of the agent in the same process, a new agent status, a new name and a move to another space pass this check.
- No panel is open in the terminal. A send ends with Enter, and an open panel of Claude Code would take that Enter as its answer. When Claude Code is in front and `hc read` shows such a panel, the producer sends nothing, keeps the rows, and the status line says that a panel is open in that terminal. A screen that cannot be read does not stop the send. <!-- edition:full-line -->

Then, with no wait, it builds one list of the rows to send from the rows at that moment: checked, with an answer, and for a risky row confirmed. The line, the receipt, the pick log and the removal after the delivery all use this list. A row that the decider marked risky during the lookup is not in the list and stays on the surface. With an empty list, the producer sends nothing and shows a status line. Then it writes a single-use receipt, appends ` (receipt <id>)`, and runs `hc send --json <address> "<line>"`. The producer never passes `--force` or `--if`: a coordinator at its prompt reports `idle`, `done`, or `working`, and `--if idle` refuses `done` and `working`. `hc send` itself refuses a `blocked` terminal. In `--print` mode the producer writes no receipt.

The producer never passes `--no-draft-wait`, because that option submits the unsent text of the owner together with the answer. So herdr-core holds the send while a person's unsent text sits in the prompt of the terminal, and for a quiet pause of a few seconds after a key. When the owner sends or clears the text, the answer goes out after that at once or after the quiet pause.

Warning: the hold has an end. It counts from the last key of the person, not from the press of Send, and lasts `draft_wait` seconds (60 by default, set in `~/.config/herdr-core/config.toml`). After it, herdr-core submits the text that is still in the prompt together with the answer. Text that is already older than `draft_wait` at the press gets no hold. `hc send` has no option and no exit code that refuses in this case (exit 12, `draft_held`, covers only text from `hc type`), so the producer cannot prevent it.

The setting belongs to the core: an `HC_DRAFT_MS` value in the environment of the `hc` client changes nothing, and `--force` does not skip the hold. The limit of one `hc send` is 75 seconds, above the default hold. A person who keeps typing extends the hold, so the limit can pass. When `hc send` stops at its limit during the hold, herdr-core types nothing. After the hold, herdr-core can already have submitted the answer while `hc send` waits for the start of the turn. The producer cannot tell these apart, so the surface says that the result is unknown.

When a new Stop report of the coordinator arrives while its `hc send` waits, the producer aborts that send: the `hc` client ends. During the hold, herdr-core then types nothing; after it, the line may already be in the terminal. The producer counts the aborted send as not sent. The producer removes its receipt and writes a `delivery` event with the result `aborted-new-report`. The new rows get no status line from it. A turn-start event does not abort a send, because the delivered line itself starts a turn; it locks the surface, and the pending form stays until the send result.

On a definite refusal from `hc send` (a non-zero exit that is not a timeout), the producer removes a new receipt and the rows stay. When the result of `hc send` is unknown (a timeout, a killed process, or `"started": false`: the line was typed and no turn started, so an open panel can have taken it), the producer keeps the receipt so a line that did arrive can still verify, and the surface says that the result is unknown and the rows stay. A new press of Send on the same surface sends the line of the first try with the same receipt only when its list gives exactly the same line (the same rows with the same answers). When both lines arrive, the receipt verifies one time, so the coordinator applies the answer once. When the line differs, the producer first removes the receipt of the first try, so a late first copy cannot verify, and then sends the new line with a new receipt. It sends the new line only when this press removed the old receipt file; when the removal fails, it sends nothing, keeps the retry, and the status line says to press Send again. An old receipt file that is already gone before the press removes it was consumed by a first copy that verified. While the receipt is younger than the reuse limit, no sweep can remove it, so only a verify explains a missing file: the first line arrived. The producer then sends nothing in that press, removes the rows of the first line, and locks the surface as a turn-start does, until the next report. The status line says that the first answer for these rows reached the coordinator, that the rows are removed and that nothing was sent now; the locked text says that Send is possible again after the next report. A press with the unchanged line makes the same check before it sends. These status lines are not a proof of delivery. A turn-start locks the surface and ends this retry, because no press can send until the next report; the rows of that line still give nothing to the next report. On a definite refusal of a press that reuses the first receipt, the producer keeps that receipt, because the first try can still arrive. A later lookup refusal of the new press keeps the unknown-result text and adds its reason.

The producer reuses the line of the first try only while its receipt can still verify when the line arrives: the age of the receipt plus the 75-second send limit is below the 10-minute receipt lifetime. After that, a new press is a new send: the producer removes the old receipt, forgets the first try, and sends the checked answers that the surface shows with a new receipt. A removal that fails leaves the old receipt: then the press sends nothing, as for a changed line. A late first copy then cannot verify, so the coordinator applies one answer. An old receipt that is already gone before the press is ambiguous: a verify consumed it, or it expired and a sweep before another send removed it. Then the press sends nothing and forgets the first try. The rows of the first line stay on the surface with their answers and typed text, but unchecked, so the next Send holds only the other checked rows. To send such a row again, the owner chooses its answer again (or presses "Use text"); a risky row then needs its Confirm again. The surface does not lock, and Send stays. The status line says that the result of the first try is not known, that it may have arrived, and that the owner checks the terminal. The event log has a `receipt` event with the result `old-receipt-gone-unresolved`.

Each receipt is written atomically under `<state dir>/receipts/<id>.json` (folder mode `0700`, file mode `0600`) with a 16-byte lowercase hex ID, the target coordinator address, the SHA-256 digest of the exact sent line without the ` (receipt <id>)` suffix, the SHA-256 digest of the report text, and the creation timestamp. When the producer processes a Stop event for an address, it removes every receipt file of that address; it also sweeps receipts older than 10 minutes on startup and before writing a new receipt.

Coordinators verify and consume a received `[Owner popup]` line with:

```sh
node <kitRoot>/packages/tenantext/owner-popup/receipt.ts verify --address <own address>
```

passing the received line on stdin (`<kitRoot>` is the `kitRoot` value of `~/.config/owner-popup/settings.json`). A receipt verifies one time, for this address, within 10 minutes, and only until the next report of this coordinator that the producer saw; when the producer does not run, only the 10 minutes hold. The command prints `valid` and exits 0 only when the ID is valid 32-char hex, the receipt file exists, the address matches, the SHA-256 digest of the line matches, and the receipt is at most 10 minutes old; it then deletes the receipt so replay fails. In every other case it prints a single-word reason and exits 1, removing nothing except an expired receipt.

A receipt proves that the owner-task producer of this user prepared this line for this coordinator, and it is no defense against a process that runs as the same user and can write the receipt folder. It is no proof of delivery, and after a crash between the write and the send a receipt can exist for a line that never arrived (it expires after 10 minutes).

The producer also appends one JSON line for each event to `<state dir>/producer-events.jsonl` (mode `0600`): the time, the event (`stop`, `turn-start`, `writer`, `receipt`, `send`, `delivery`, `receipts-removed`, `terminal-gone`, `draw-refused`), the address, the first 12 hex characters of the report digest, and the result or reason. It writes no report text, answer text, row text or receipt ID. At producer start, a log larger than 1 MiB becomes `producer-events.jsonl.1` (it replaces an older `.1`), and a failure to write the log never stops the producer.

On `send` or `close` in daemon mode, the producer appends one JSON line to `~/.local/state/owner-popup/picks.jsonl` (mode `0600`) with only the timestamp, row count, and per-row kind, decider word (`decider` or `no decider`), and picked rank (`1`, `2`, `3`, `custom`, or `none`). A send writes only the sent rows; a `Close` writes all rows. No report text, option text, or custom answer text is written.

## Limits

- Pi has no command-line flag for an output token limit and no separate thinking token cap. The writer reader stops the Pi process after 4,000 characters of assistant text or 10 seconds, keeping any complete rows already parsed. On Linux and macOS the writer ends the process group of `pi` at the end of each call; on Windows only the `pi` process itself.
- A turn that starts between the last events drain and `hc send` remains a limit. The send has no `--if`, so the line arrives during that turn; Claude Code keeps it as a message for the running turn.
- One press holds the action queue of the producer until `hc send` returns, so actions on other surfaces wait too, up to the 75-second limit of one `hc send`.
- A stop of the producer during a send loses the rows and the outcome of that send: the producer keeps no state on disk.
- The producer stores no unsent typed text: `/rows/<label>/other` is always `""` in the model, and only `use_text_<label>` carries `other_<label>` (bounded by `walkr_maxLength: 1000`). Renderers that implement `walkr_draftKey` keep unsent typed text per `(surfaceId, walkr_draftKey)` across redraws, replacements, and carried report revisions, and drop it when a new question gets a new `walkr_draftKey` or the surface is deleted. A renderer that ignores `walkr_draftKey` loses unsent text on redraws.
- One socket has a budget of eight outstanding actions. While one press waits in the draft hold, a ninth action of that socket is dropped with no notice.
- The shared decider key reader (`packages/memory-chain/src/decider-key.mjs`) requires accessible `/proc/self/fd` on Linux (without procfs, `ENOENT` falls back silently to the environment). On macOS, its before-and-after `owner-popup` check is not atomic against a swap-and-restore before the recheck, though the opened file descriptor still checks owner, type and mode.
- Prototype 1 covers Claude Code coordinators on `herdr-core` with mouse-driven A2UI buttons. Keyboard shortcuts and the bottom rail block live in the Herdr app repository.
