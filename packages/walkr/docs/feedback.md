# Feedback

Walkr Feedback renders smaller chunks of work in the same private Walkr page as [Compare](compare.md), drawn completely from checked [A2UI](compare.md#the-a2ui-module) v1.0 surfaces:

- a single **component** preview (HTML, text, or Markdown) in an item chat thread with a rounded message composer (`Another round` left of `Accept` at the bottom right);
- a **series of decisions** arranged in a deterministic **tree layout** (`parentId` and `branchLabel`, with already-settled branches shown compactly);
- a **grill-me session** where Option 1 (recommended) renders immediately with a thorough explanation and a small sandboxed HTML concept overview, and clicking **Expand** asks the waiting runner worker to populate Options 2 and 3 with the same rich explanation and HTML concept overview on demand without clearing browser drafts.

Feedback starts the same background Walkr server as Compare (server protocol 14; the update step is in `CHANGELOG.md`). Sessions appear in the unified session list beside Compare sessions, with the same search, `Load more`, `Archive`, `Restore` and `Delete` (see [The session list](compare.md#the-session-list); the routes are `POST /_walkr/feedback/api/sessions/<id>/archive`, `restore` and `delete`, for the page credential only), and share the theme switcher (`Torch Light`, `Torch Dark`, `Lavender Light`, `Lavender Dark`), Pickr part-level marking, sandboxing, remote mode, and servr pass.

## A2UI layout and tiles

The Feedback page is one screen. The page itself does not scroll. One region scrolls: the **board**. Above it stay the session head, the alert, the round links, the Pickr bar and the brief (`Brief and answers`; closed while an item is open, open when no item is left). Below it stays the **dock**.

The board shows one **tile** for each item:

| State | Which items | What it shows | A click on the title |
| --- | --- | --- | --- |
| `active` | The first open item (the active unit). | Unfolded: pills (`Now`, kind, `Round n`, `Draft` or `Ready`), the position `N of M`, the title with the zoom row of an HTML preview, the head line (the item `summary`, two lines at most, else the winner line), the body and the foot with the comment box and the buttons. | Folds it. A second click unfolds it. |
| `waiting` | The other open items. | Folded: pills, the title, and the winner line. No frame loads. | Unfolds it in place (state `open`). The active unit stays unfolded. |
| `open` | A waiting item that the owner unfolded, or the top tile of the second column. | As `active`, without `Now`. | Folds it back. The draft stays. |
| `agent` | An item whose answer is `Another round`. | Folded with a dashed border: `With the agent` and `You asked` with the comment. | Unfolds a read-only view of the thread. |
| `done` | An item that is `settled` or `skipped`, or answered with `Accept` or `Submit`. | One row in the **Done stack**: `✓ Accepted`, `✓ Submitted`, `✓ Settled` or `Set aside`, the title, the answer on one line and the time. | Opens the row in place with the read-only thread. |

**The unfold rule.** The active unit starts unfolded. When the wall shows two columns, the top tile of the second column starts unfolded too: the first open tile after the active unit that fits beside it in the top row. The page reads the column spans from its own layout, so a board below 720 px or a full-width active unit has one column, and then only the active unit unfolds. The rule applies again after each answer and after each width change of the board. A tile that the owner folds, at any position, stays folded until the owner unfolds it, the tile gets a new round, or the session changes. It stays folded also when it becomes the active unit or the top of the second column.

**The winner line** of a folded tile is the first that applies: the option of the owner's draft (`Your pick`), the recommended option with its `summary` (`Recommended`), the item `summary`, or a plain default (`HTML preview`, `2 options, no recommendation`). It stops at 160 characters, so keep the option `summary` and the item `summary` short.

**The order.** The wall holds the active unit first, then the other open items in request order (a tree in depth-first order: a parent, then its children), then the items with the agent. The Done stack holds the items that the request created as settled or skipped, then the answered items by the time of the answer, the newest last. After an `Accept` or `Submit` of the active unit, the tile moves to the end of the Done stack, the next open item becomes active and unfolds (unless the owner folded it), the board scrolls to its top, and the focus goes to the new title. After `Another round`, the tile goes to the end of the wall. When the agent adds the next round, the item comes back after the active unit with the pill `New round`. A tile moves only after the server saved the answer. One slide of 240 ms shows each move (none with reduced motion), and a polite live region says where the item went.

**The widths.** A wall tile is `full`, `half` or `third` of the board (see [Tile width](#tile-width)). The wall is a grid of six tracks with 4 px rows; the page gives each tile a row span from its height, so a small tile fills the hole beside a tall one. Below a board width of 1080 px a `third` tile takes half; below 720 px each tile takes the full width.

**Fit to the board.** An unfolded tile fits the board: its head and foot stay in view, and its body scrolls inside. The head shows at most two lines of the item `summary`. When the two lines do not show the whole summary (a long summary, a newline, or a third line in a narrow tile), the toggle `Full summary` under it opens the whole text in a scroll box of at most six lines. When the surface of an item with this toggle and its earlier rounds would be larger than 64 KiB, the tile leaves both out and shows the summary in that scroll box; the title, the comment box and the buttons stay. Limit: an unfolded tile is at least 320 px high. A folded tile can be lower. On a lower board, the board scrolls to show the whole tile. A tile with an HTML preview and no request `height` fills the board height, so the frame takes all free height. A tile whose preview has `fit: "content"` has no height cap and its body does not scroll: the board scrolls (see [Frame heights](#frame-heights)). Under a full-width active unit, about 100 px of the next row stays in view.

**The dock** below the board holds the receipt (left) and, with two or more open items, the batch (right): the session note, the count `N of M open items ready`, `Clear drafts` and `Submit all ready`.

At a window of 900 px or less the page stays one screen, the session list is a drawer over the board (closed at the load of a Feedback session; a pick of a session and `Escape` close it), and the top bar is one row.

Every part is drawn by `createA2uiHost` from checked A2UI messages (one surface per `apply` call, inside `A2UI_LIMITS`):

- **Layout surface** (`fb-layout`): the `board` (outcome, wall, empty line, the Done heading `Done · N of M`, Done stack) and the `dock` (receipt, batch). Each item has one slot `slot-<index>`, in tile order; a wall slot carries the Column extension `walkr_tileWidth`.
- **Item surfaces** (`fb-item-<index>`, one for each item): the folded tile, the unfolded tile or the Done row. Each title is a Button with `walkr_expanded` and the action `toggleTile`; its heading holds the button. An unfolded body starts with one closed fold `Earlier rounds (n)`: an agent turn (`walkr_chatRole: "agent"`) and an owner bubble (`walkr_chatRole: "owner"`) for each archived round. Then follows the current round (explanation, prompt, preview or options, Pickr marks) and the saved answer or the composer (`walkr_composer: true`). Items with many rounds or text previews over 8000 characters spill past rounds and text chunks into child surfaces, so each call stays inside the limits of 200 components and 64 KiB.
- **Batch, outcome and receipt surfaces** (`fb-batch`, `fb-outcome`, `fb-receipt`): the outcome is the first part of the board; the batch and the receipt mount in the dock.

The set of unfolded tiles, the active item, the zoom, the body scroll and the open folds of each tile live in memory for the page load. A poll that changes the order keeps them. A fold and unfold by the owner, a new round of the item and a page reload start the tile again.

See [Extensions](compare.md#extensions) for the A2UI extensions used by Feedback (`walkr_tileWidth`, `walkr_expanded`, `walkr_chatRole`, `walkr_composer`, `walkr_display`, `walkr_optionDetails.content`, `walkr_readOnly`, `walkr_hideLabel`, `walkr_fold`, `walkr_pickr`, `walkr_fitOverview`, and `WalkrFrame`).

## Three item kinds

Each Feedback session holds 1 to 12 deterministic items (`items`). Every item has a `kind`, a `status` (`open`, `settled`, or `skipped`), an `actions` preset, optional tree links (`parentId`, `branchLabel`), and an optional `tileWidth`.

| Kind | Purpose | Visual content | Owner controls |
| --- | --- | --- | --- |
| `component` | Review a single UI chunk, diagram, or code/copy snippet | `preview` (`html`, `text`, or `markdown`) and optional `explanation` | Comment box + `Accept` / `Another round` (or `Accept` only) |
| `decision` | Choose one direction among 2 or 3 options (optionally linked in a tree) | Per-option `summary`, `explanation`, and small `overview` (`html`, `text`, or `markdown`) | Radio choices + Custom option + `Expand` button (when options have `expandable: true`) + comment box + contextual action buttons |
| `grill` | Grill-me question where Option 1 starts expanded with a robust explanation and small HTML concept overview | Same as `decision`, designed for lazy expansion of Options 2 and 3 | Same as `decision` |

### Tile width

The optional item field `tileWidth` (`full`, `half` or `third`) sets the width of the tile of the item. `create` refuses another value with `INVALID_REQUEST` and saves nothing; `round` does not take the field. Without it, the page infers the width from the latest round:

| Item | Width |
| --- | --- |
| `component` with an HTML preview | `full` |
| `component` with a text or Markdown preview that has a line of more than 100 characters, a pipe-table line of more than 72 characters, or more than 4000 characters | `full` |
| Each other `component` | `half` |
| `grill` | `half` |
| `decision` where 2 or more options have an `overview`, `expandable: true` or an expansion | `full` |
| `decision` that is very brief: 2 or 3 options, no item `explanation`, a `prompt` of at most 160 characters, and each option with a `label` of at most 40 characters, a `summary` of at most 80 characters, and no `explanation`, `overview` or `expandable` | `third` |
| Each other `decision` | `half` |

A tile alone on the wall is `full`. A Done row always has the full width. On the one line of a Done row, the title and the answer share the free width in equal parts. A short title or a short answer gives the rest of its part to the other. A cut title or answer ends with an ellipsis, and an open Done row shows its whole title. The options of a `decision` or `grill` item stack in one column at every tile width, with `Custom / another direction` on its own row.

### Frame heights

Each HTML `preview` and `overview` shows in a frame. The frame of a current `component` preview fills the free height of its tile when the request sets neither `height` nor `fit`. An option overview starts at about a quarter of the board height (160 to 480 px) or its request `height` before load, and an archived `component` preview at 320 px; the owner can drag them taller or shorter.

**Fit.** The current-round HTML preview starts at the zoom `Fit`: the largest level up to 100%, at least 25%, at which the width of the document fits the frame. The page measures it after the frame loads and on each width change of the frame, and allows for a classic scrollbar. If the document does not fit at 25%, the frame scrolls sideways. The zoom row in the title row of the tile has `−`, the percent button (100%), `+`, `Fit` and `Full page` (25%); `−` and `+` step from the current level. A fixed level holds until the tile starts again (a fold and unfold, a new round, a reload). An open Done row also starts at `Fit`. This includes the row of a `component` that the request created as settled or skipped: it shows its HTML preview read-only. Archived round frames and option overviews start at 100% with their own zoom row.

**Option overview height.** For an open current-round `decision` or `grill` item, the page measures each loaded HTML option overview after load, on each width change of the frame, and on each zoom change. Each readable overview frame fits its own document at its current zoom with no inner vertical scroll, clamped to 160 to 1200 px (above 1200 px the frame scrolls inside). A request `height` on an overview stays the start height before load (and for a frame that the page cannot read) until the fitted height replaces it. After the owner drags an overview frame (`resize: vertical`), the page stops fitting that frame until the tile starts again (a fold and unfold, a new round, or a reload).

**Preview fit.** A `component` preview with `fit: "content"` shows its whole document with no inner vertical scroll. The page measures the loaded current-round HTML preview after load, on each width change of the frame, and on each zoom change (`Fit`, `−`, `+`, the percent button, `Full page`). The frame takes the height of its document at the current zoom, from 160 px to 20000 px; above 20000 px the frame scrolls inside. The unfolded tile and the open Done row of the item have no height cap, so the board scrolls and the frame does not. The owner cannot drag such a frame. Before the first measure, the frame starts at about the board height. A text or Markdown preview ignores the field.

A request can set the start height of one frame with the optional field `height` on its `preview` or `overview` object: a whole number of pixels from 160 to 1200, for example `{ "format": "html", "content": "...", "height": 560 }`. `create`, `patch` and `round` refuse another value with `INVALID_REQUEST` and save nothing. An archived round keeps the height of its content. The page passes the value through the checked A2UI surface as the Column extension `walkr_frameHeight`; the A2UI check refuses it on another component or outside the range. A text or Markdown block ignores the field.

The optional field `fit` of a `component` preview takes the one value `"content"`, for example `{ "format": "html", "content": "...", "fit": "content" }`. `create`, `patch` and `round` refuse another value, `fit` beside `height`, and `fit` on an option `overview` with `INVALID_REQUEST`, and save nothing. An archived round keeps the field with its content. The field does not pass through A2UI: the page reads it from the session view and measures the same-origin preview frame of Pickr. An older server refuses `fit` as an unknown field (`INVALID_REQUEST`); restart the live Walkr server after an update.

### Action presets

Every open item declares an explicit `actions` preset (default `accept-revise` for `component`, `submit-revise` for `decision` and `grill`):

| Preset | Buttons |
| --- | --- |
| `accept-revise` | `Accept`, `Another round` |
| `submit-revise` | `Submit`, `Another round` |
| `accept-only` | `Accept` |
| `submit-only` | `Submit` |

Validation rules are enforced identically in the browser UI and in the store:

- For `component`: `Accept` works with or without a comment; `Another round` requires a non-empty comment or one or more Pickr marks explaining what to change.
- For `decision` and `grill`: `Accept` or `Submit` requires picking an option, or choosing Custom with a non-empty comment; `Another round` requires either a pick or a comment.
- The first saved response for an item in a given round is final for that round. When that response is `another-round`, the agent can add the next round to the same session with `walkr-feedback round`.

## In-place rounds

When the owner clicks `Another round` on one or more items, the agent updates the **same** session instead of creating a new session:

1. Build a round request with `actionId` and `items` (each entry names an `itemId` whose last response was `another-round`, plus the new `preview` / optional `explanation` for `component`, or new `options` / optional `recommended`, `prompt`, `explanation` for `decision` and `grill`, using the same validation rules as `create`).
2. Run `walkr-feedback round <session-id> <round.json>` (or `-` on stdin).
3. The store archives each updated item's earlier round (content, decision, pick, comment, saved Pickr marks, and timestamps) untouched in `item.rounds`, writes the new round's content into the item's top-level fields, clears `item.response` to `null`, updates `item.roundAt` and `doc.round`, reopens the session status to `open` (or `partial` when other items keep saved responses), and increments `revision`.
4. The open Walkr page checks again 2 seconds after each poll ends. The next successful check updates the session list and shows the new round if you selected that session. Each earlier round appears above it with its round badge, decision and comment. Its saved Pickr marks and folded preview or options are read-only. The new round has open controls and no draft marks. If the owner archived the session, `round` puts it back in the session list. The waiting count and the Walkr badge in servr include it again when it needs the owner's answer.
5. Run `walkr-feedback wait <session-id> --timeout 240 --after-revision <revision>` using the `revision` returned by `round` (or the prior `wait`) to collect the new round's answer.

Rules for `round`:

- Only items whose current response is `another-round` can accept a round (up to 20 rounds per item). Any other item, unknown item, or session with an already recorded final `outcome` is refused without modifying the record.
- Each response built by the page carries `responses[i].round` (the item round shown on the page, starting at `1`). Under its lock, after exact `actionId` replay detection and before writing any item of the batch, the store checks `round` against the item's current round. On a mismatch it refuses the whole single or batch request with `409 STALE_ROUND` and saves nothing; the page reloads the latest round and tells the owner. A response carrying `pickr` must include `round`; a response with neither `round` nor `pickr` stays valid for older pages.
- If the save or the move fails, send the same request again with the same `actionId`. Walkr saves the round before it moves the session. A repeat of a saved round returns `replay: true`. Walkr puts the session back in the list without adding another round. A different request with the same `actionId` fails with `ACTION_CONFLICT`.
- Calling `round` on a session already marked `received` is allowed; if the earlier response had not been marked received yet, `round` marks it received automatically. Record `outcome` only once at the end of the session.
- `previous.sessionId` in `create` remains available when starting a genuinely separate new thread.
- `GET /_walkr/feedback/api/capabilities` advertises `rounds: 1` and `pickr: 1`. If `walkr-feedback round` reaches an older running Walkr server that lacks the `round` capability/route, the CLI exits with an error telling you to restart the server.

## Pickr

Pickr works on the `preview` of open `component` items (`html`, `text`, and `markdown`), reusing the same top-bar toggle (`Pickr on` / `Pickr off`), key `P`, stored on/off preference (`walkr-compare:pickr`, default on), reticle, wheel stepping, comment dialog, mark list, and limits as [Compare](compare.md#pickr).

- **Scope.** Current-round `component` item previews only (`html`, `text`, and `markdown`). Feedback sessions without an open `component` preview hide the toggle and leave `walkr-compare:pickr` unchanged. Pickr does not run on `decision` or `grill` option `overview` frames.
- **Text and Markdown previews.** Rendered with the semantic block tree of `renderTextBlocks` (root `preview`, literal text via A2UI `Text`, never live HTML), keeping the same visible text while letting the wheel step from a leaf block up through lists, tables, sections, and the whole `preview`.
- **Drafts and submission.** Draft marks belong to one item and persist in `walkr-feedback:draft:<session-id>` beside that item's comment, surviving polls and page reloads (if browser storage refuses a write, the page shows a notice). Submitting an item (individually or via `Submit all ready`) sends only that item's marks in `responses[i].pickr` together with `responses[i].round` and clears that item's draft; a new round starts with no marks. Before sending a single or batch request, the page checks the serialized JSON size against the 8 MiB server limit; above the limit it sends nothing, never splits the batch automatically, and tells the owner to submit fewer items at one time. `Clear drafts` clears unsaved Pickr marks along with comments.
- **Read-only display.** After an item's response is saved, its marks show read-only on that item (mark list without remove controls, plus outlines and badges on the preview). Earlier rounds archived in `item.rounds` show their saved marks read-only inside that round's owner bubble while keeping archived preview frames opaque.
- **Response shapes.** `walkr-feedback wait` returns flattened response entries in `wait.responses[]` (example below), while `walkr-feedback view` nests each item's marks under `items[].response.pickr` (and archived rounds under `items[].rounds[].response.pickr`). Both omit `pickr` when empty.

Example `wait.responses[]` entry:

```json
{
  "itemId": "banner",
  "title": "Compact warning banner",
  "kind": "component",
  "decision": "another-round",
  "comment": "Tighten the header spacing.",
  "pickr": [
    {
      "component": "div.banner",
      "path": "body > div.banner",
      "comment": "Keep the warm accent.",
      "text": "Sync paused: retry when online."
    }
  ],
  "submittedAt": "2026-11-30T20:00:00.000Z"
}
```

Example `view` item response (`items[].response.pickr`):

```json
{
  "actionId": "resp-banner-1",
  "decision": "another-round",
  "comment": "Tighten the header spacing.",
  "pickr": [
    {
      "component": "div.banner",
      "path": "body > div.banner",
      "comment": "Keep the warm accent.",
      "text": "Sync paused: retry when online."
    }
  ],
  "submittedAt": "2026-11-30T20:00:00.000Z"
}
```

- Each mark has `{ component, path, comment, text? }`. Marks omit `optionId` because they sit inside the item's own response and always target its `preview`.
- Store limits match Compare: up to 50 marks per item, unique `path` per item, required non-empty `comment` (at most 8000 characters; a mark of an older client with a whole `rating` from 1 to 4 and no comment is dropped, and a view leaves out such a saved mark), `component` at most 200 characters, `path` at most 2000, and `text` at most 200. For compatibility, an older client's optional `rating` field is ignored and never stored. The store refuses `pickr` on any item without a `preview` (`decision` and `grill` items).
- `GET /_walkr/feedback/api/capabilities` advertises `pickr: 1`. An older running server without Feedback Pickr refuses `pickr` in `respond` with `400 INVALID_REQUEST`; restart the server to use Feedback Pickr.

## Tree layout and hybrid submission

When any item specifies `parentId` (or `layout` is `"tree"`), the request order of the tiles is depth-first: a parent, then its children. The wall has no indent. A tile with a `parentId` shows a trail line above its title: the title of the parent, and its `branchLabel` as a pill. An already-decided parent (`status: "settled"` with `settledAnswer`) is a row of the Done stack with its answer, so the decision trail reads from top to bottom there.

Submission works in hybrid mode:

- **Expand** always fires immediately to the server, waking the waiting runner worker while keeping every typed comment and radio selection intact in `localStorage`.
- **Single-item chunks** submit directly when you click `Accept`, `Submit`, or `Another round`.
- **Multi-item trees and grills** save drafts per session in `localStorage`. You can submit one item at a time (each item's own buttons), or fill out multiple items and click **Submit all ready** in the dock below the board along with an optional overall session note. A folded tile with a ready draft shows `Ready` and `Your pick`.

## Lazy on-demand Expand flow

1. The runner worker creates a session with Option 1 already expanded (`explanation` + small HTML `overview`) and Options 2 and 3 marked `"expandable": true` with concise `summary` lines.
2. The runner worker starts `walkr-feedback wait <session-id> --timeout 240 --after-revision 0`.
3. If the owner wants more detail on Options 2 and 3 before deciding, they click **Expand options 2 & 3** (or **Expand this option** on a single option).
4. The page sends `POST /_walkr/feedback/api/sessions/<id>/expand`. The waiting runner worker wakes immediately with `{ "status": "expand", "expand": [{ "itemId": "...", "optionIds": ["opt-2", "opt-3"] }] }`.
5. The runner worker generates the rich explanations and small HTML concept overviews from the coordinator's brief and runs `walkr-feedback patch <session-id> <patch.json>`.
6. Within one poll cycle (2 seconds), the page updates live with the newly expanded explanations and sandboxed HTML concept overviews while keeping the owner's radio selection and typed comment drafts intact.

## Coordinator and runner worker split

Walkr Feedback is designed to offload session rendering and wait/expand polling to a fast, capable runner worker:

- The **coordinator** supplies a detailed brief specifying the exact items, decision tree links, button presets, option facts, and visual overview guidance.
- The **runner worker** renders the small sandboxed HTML overviews, creates the session, hands the URL back to the coordinator, handles any **Expand** requests autonomously via `patch`, and returns structured owner responses when the owner clicks `Accept`, `Submit`, or `Another round`.

The default runner uses `claude2` with `claude-opus-5-5` at thinking `medium`. This needs the `claude2` launcher on `PATH` and a signed-in second Claude account with access to that model. If either is unavailable, give the same brief to your configured worker. Alternatives include `agy` with `neon` or `pi` with `astra`, both at thinking `medium`, when configured.

## Commands

`walkr-feedback` and `walkr feedback` run the same commands:

```sh
walkr-feedback create /absolute/request.json
walkr-feedback open [session-id]
walkr-feedback list
walkr-feedback view <session-id>
walkr-feedback wait <session-id> [--timeout <seconds>] [--after-revision <n>]
walkr-feedback patch <session-id> /absolute/patch.json
walkr-feedback round <session-id> /absolute/round.json
walkr-feedback received <session-id>
walkr-feedback outcome <session-id> /absolute/outcome.json
walkr-feedback close
```

- Pass `-` in place of a file path on `create`, `patch`, `round`, or `outcome` to read JSON from standard input.
- `wait` returns immediately with `"status": "expand"` when an Expand request is pending, or `"status": "ready"` (after sending the receipt so the page shows "The agent received your response at ...") when `lastResponseRevision > afterRevision`, or `"status": "timeout"` after the timeout elapses (default 240 s, max 3600 s).
- `HUMAN_REVIEW_FEEDBACK_ROOT` overrides the session storage directory (default `~/.local/.walkr/feedback`).

### Example create request

```json
{
  "actionId": "fb-banner-1",
  "workflow": "component-review",
  "title": "Status banner component",
  "brief": "Check spacing and hierarchy of the compact alert banner before wiring it into the header.",
  "repo": { "name": "my-app", "revision": "3bc9b6c" },
  "herdr": { "workspace": "my-app" },
  "layout": "single",
  "items": [
    {
      "itemId": "banner",
      "kind": "component",
      "title": "Compact warning banner",
      "summary": "Single-row warning with inline retry button",
      "actions": "accept-revise",
      "tileWidth": "full",
      "preview": {
        "format": "html",
        "content": "<!doctype html><html><body style=\"font-family:system-ui;margin:16px;background:#fff;color:#111\"><div style=\"padding:10px 14px;border:1px solid #d97706;border-radius:8px;background:#fffbeb\">Sync paused: retry when online.</div></body></html>"
      }
    }
  ]
}
```

Optional top-level origin fields:

- `repo`: `{ name, revision? }` (`name` uses 1 to 100 letters, digits, dots, underscores or hyphens; `revision` up to 200 characters).
- `herdr`: `{ workspace }` (1 to 100 visible characters, spaces allowed inside, no control or format characters).

Both fields are stored with the session, included in list and detail data, shown as one muted line under the title in the session list (`Herdr: <workspace> · Repo: <name>`, omitting absent parts), and shown in the session header beside the workflow chip (`Herdr space <workspace>` and `Repository <name> at <revision>`).

When `create` omits `repo`, `walkr-feedback` fills `repo.name` from the Git repository of its working directory (the main checkout or `origin` remote name, not a worktree folder name) and `repo.revision` from the short `HEAD` commit. When it omits `herdr`, `walkr-feedback` fills `herdr.workspace` from Herdr (`herdr-core` `hc ls --json` `where` prefix before ` / ` for `HC_TERMINAL_ID`, or the Herdr 1 workspace label for `HERDR_ENV=1` and `HERDR_PANE_ID`). Probes are read-only and bounded to 2 seconds; outside Git or Herdr the field is omitted without error. A value in the request always wins. When an older local or remote server refuses a CLI-filled field as unknown (`INVALID_REQUEST`), `walkr-feedback` retries once without the refused filled field.

## Security and sandboxing

- Only the current-round HTML `preview` of a `component` item (`/_walkr/feedback/o/<capability>/<session-id>/<item-id>/preview`, via a checked `WalkrFrame` with `walkr_pickr: true`) and the current-round open HTML `overview` frames of a `decision` or `grill` item (`/_walkr/feedback/o/<capability>/<session-id>/<item-id>/<option-id>`, via a checked `WalkrFrame` with `walkr_fitOverview: true`, never beside `walkr_pickr`) get `sandbox="allow-same-origin"` and the response CSP `default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'; sandbox allow-same-origin` with strict `frame-ancestors`, matching Compare HTML options so Pickr can read component previews and the page can measure overview heights. `allow-scripts` is never set: the frame document itself runs no scripts, submits no forms, opens no nested frames, and loads no external subresources (inline styles and `data:` images/fonts only). The server decides from the item kind, item state, and route, not from the last path part alone: an option whose `optionId` is `"preview"` resolves only to that option's overview and never enables Pickr, and a component preview never gets the overview grant.
- **Navigation limit:** the sandbox and CSP do not block link navigation of a preview's own context (this applies to every Feedback HTML frame, including option overviews and archived rounds). Inside the Walkr page (whose shell sets `frame-src 'self'`), following a link while Pickr is off can navigate that iframe to another path on the same origin. If a preview or overview URL is opened directly in its own browser tab, following a link navigates that tab, and the destination document is outside the preview's CSP and can make network requests. Do not open a preview or overview URL directly as its own tab.
- Every archived round frame (`/_walkr/feedback/o/<capability>/<session-id>/<item-id>/rounds/<round>/<preview|option-id>`), every answered or Done option `overview` frame, and every other Feedback HTML frame keeps `sandbox=""` and the plain `sandbox` CSP (opaque origin).
- Before Pickr attaches to a loaded HTML preview frame or saves a mark on it, the page compares the loaded document URL against the registered preview URL of that item. On any mismatch (for example after following a link inside the frame while Pickr is off), Pickr attaches nothing, saves nothing, keeps existing marks, and shows "Pickr cannot read this option." until the frame shows its own preview again.
- Browser writes (`seen`, `expand`, `respond`) require the page token and are refused for the local agent token. Agent writes (`create`, `patch`, `round`, `received`, `outcome`) require the local agent token and are refused for the page token and for public-origin requests.
- Behind the local server servr or a configured `publicOrigin`, page writes enforce the same `Origin` check as Compare.
- Remote mode (`artifactr setup --remote HOST`) forwards `create`, `open`, `list`, `view`, `wait`, `patch`, `round`, `received`, and `outcome` over SSH using `walkr-feedback --here`, matching Compare's exit-code and retry contract.
