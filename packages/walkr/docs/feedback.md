# Feedback

Walkr Feedback renders smaller chunks of work in the same private Walkr page as [Compare](compare.md), drawn completely from checked [A2UI](compare.md#the-a2ui-module) v1.0 surfaces:

- a single **component** preview (HTML, text, or Markdown) in an item chat thread with a rounded message composer (`Another round` left of `Accept` at the bottom right);
- a **series of decisions** arranged in a deterministic **tree layout** (`parentId` and `branchLabel`, with already-settled branches shown compactly);
- a **grill-me session** where Option 1 (recommended) renders immediately with a thorough explanation and a small sandboxed HTML concept overview, and clicking **Expand** asks the waiting runner worker to populate Options 2 and 3 with the same rich explanation and HTML concept overview on demand without clearing browser drafts.

Feedback starts the same background Walkr server as Compare (server protocol 12). Sessions appear in the unified session list beside Compare sessions and share the theme switcher (`Torch Light`, `Torch Dark`, `Lavender Light`, `Lavender Dark`), Pickr part-level marking, sandboxing, ratings, remote mode, and servr pass.

Rate each session with 1 to 4 whole stars. The page sends `{ actionId, rating, scale: 4, note? }` in the `rate` request.
Without `scale`, Walkr converts 1 to 10 old points before saving. See [Rate a session](compare.md#rate-a-session) for the conversion.

## A2UI layout and chat thread

Every part of the Feedback workspace is drawn by `createA2uiHost` from checked A2UI messages (one surface per `apply` call, keeping inside `A2UI_LIMITS`):

- **Layout surface** (`fb-layout`): holds the list or indented decision-tree slots plus the bottom slots for the batch dock, outcome, receipt, and rating fold.
- **Item surfaces** (`fb-item-<n>`, one per item): each active item renders a chat thread ordered oldest first — one agent turn (`walkr_chatRole: "agent"`) and one owner bubble (`walkr_chatRole: "owner"`) for each archived round, the current round as the last agent turn, and either the saved answer as the last owner bubble or a rounded message box (`walkr_composer: true`) with the hint on the left and the action buttons on the bottom right (`Another round` left of `Accept`/`Submit`). Items with many rounds or text previews over 8000 characters spill past rounds and text chunks into child surfaces so every call stays within the 200-component and 64 KiB limits.
- **Settled items fold**: after a saved `Accept` or `Submit`, the thread of the item is one closed fold (`walkr_fold` on the `thread` Column) below the item head. Its summary names the decision and the picked option or the comment. The fold opens for reference and stays open across polls. An item whose answer is `Another round` stays open.
- **Batch dock, outcome, receipt, and rating surfaces** (`fb-batch`, `fb-outcome`, `fb-receipt`, `fb-rating`): the sticky batch dock uses the same rounded composer box with the overall session note, ready count, `Clear drafts`, and `Submit all ready` at the bottom right.

See [Extensions](compare.md#extensions) for the A2UI extensions used by Feedback (`walkr_chatRole`, `walkr_composer`, `walkr_display`, `walkr_optionDetails.content`, `walkr_readOnly`, `walkr_hideLabel`, `walkr_fold`, `walkr_stars`, `walkr_pickr`, and `WalkrFrame`).

## Three item kinds

Each Feedback session holds 1 to 12 deterministic items (`items`). Every item has a `kind`, a `status` (`open`, `settled`, or `skipped`), an `actions` preset, and optional tree links (`parentId`, `branchLabel`).

| Kind | Purpose | Visual content | Owner controls |
| --- | --- | --- | --- |
| `component` | Review a single UI chunk, diagram, or code/copy snippet | `preview` (`html`, `text`, or `markdown`) and optional `explanation` | Comment box + `Accept` / `Another round` (or `Accept` only) |
| `decision` | Choose one direction among 2 or 3 options (optionally linked in a tree) | Per-option `summary`, `explanation`, and small `overview` (`html`, `text`, or `markdown`) | Radio choices + Custom option + `Expand` button (when options have `expandable: true`) + comment box + contextual action buttons |
| `grill` | Grill-me question where Option 1 starts expanded with a robust explanation and small HTML concept overview | Same as `decision`, designed for lazy expansion of Options 2 and 3 | Same as `decision` |

### Frame heights

Each HTML `preview` and `overview` shows in a frame that the owner can drag taller or shorter. The frame of a current `component` preview starts 640 px high. An option overview, current or archived, starts 480 px high, and an archived `component` preview 320 px. On a window of at most 600 px wide, a preview starts 420 px high and the other frames 320 px.

A request can set the start height of one frame with the optional field `height` on its `preview` or `overview` object: a whole number of pixels from 160 to 1200, for example `{ "format": "html", "content": "...", "height": 560 }`. `create`, `patch` and `round` refuse another value with `INVALID_REQUEST` and save nothing. An archived round keeps the height of its content. The page passes the value through the checked A2UI surface as the Column extension `walkr_frameHeight`; the A2UI check refuses it on another component or outside the range. A text or Markdown block ignores the field.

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
4. Within one 2-second poll cycle, an open Walkr page renders each earlier round above (round badge, decision, comment, any saved Pickr marks read-only, and folded read-only preview or options) and the new round below with open controls and no draft marks. The session list keeps one row for the thread and shows it waiting again.
5. Run `walkr-feedback wait <session-id> --timeout 240 --after-revision <revision>` using the `revision` returned by `round` (or the prior `wait`) to collect the new round's answer.

Rules for `round`:

- Only items whose current response is `another-round` can accept a round (up to 20 rounds per item). Any other item, unknown item, or session with an already recorded final `outcome` is refused without modifying the record.
- Each response built by the page carries `responses[i].round` (the item round shown on the page, starting at `1`). Under its lock, after exact `actionId` replay detection and before writing any item of the batch, the store checks `round` against the item's current round. On a mismatch it refuses the whole single or batch request with `409 STALE_ROUND` and saves nothing; the page reloads the latest round and tells the owner. A response carrying `pickr` must include `round`; a response with neither `round` nor `pickr` stays valid for older pages.
- Replaying the same `actionId` with the identical payload adds one round and returns `replay: true`; a different payload under the same `actionId` fails with `ACTION_CONFLICT`.
- Calling `round` on a session already marked `received` is allowed; if the earlier response had not been marked received yet, `round` marks it received automatically. Record `outcome` only once at the end of the session.
- `previous.sessionId` in `create` remains available when starting a genuinely separate new thread.
- `GET /_walkr/feedback/api/capabilities` advertises `rounds: 1` and `pickr: 1`. If `walkr-feedback round` reaches an older running Walkr server that lacks the `round` capability/route, the CLI exits with an error telling you to restart the server.

## Pickr

Pickr works on the `preview` of open `component` items (`html`, `text`, and `markdown`), reusing the same top-bar toggle (`Pickr on` / `Pickr off`), key `P`, stored on/off preference (`walkr-compare:pickr`, default on), reticle, wheel stepping, star keys, comment dialog, mark list, and limits as [Compare](compare.md#pickr).

- **Scope.** Current-round `component` item previews only (`html`, `text`, and `markdown`). Feedback sessions without an open `component` preview hide the toggle and leave `walkr-compare:pickr` unchanged. Pickr does not run on `decision` or `grill` option `overview` frames.
- **Text and Markdown previews.** Rendered with the semantic block tree of `renderTextBlocks` (root `preview`, literal text via A2UI `Text`, never live HTML), keeping the same visible text while letting the wheel step from a leaf block up through lists, tables, sections, and the whole `preview`.
- **Drafts and submission.** Draft marks belong to one item and persist in `walkr-feedback:draft:<session-id>` beside that item's comment, surviving polls and page reloads (if browser storage refuses a write, the page shows a notice). Submitting an item (individually or via `Submit all ready`) sends only that item's marks in `responses[i].pickr` together with `responses[i].round` and clears that item's draft; a new round starts with no marks. Before sending a single or batch request, the page checks the serialized JSON size against the 8 MiB server limit; above the limit it sends nothing, never splits the batch automatically, and tells the owner to submit fewer items at one time. `Clear drafts` clears unsaved Pickr marks along with comments.
- **Read-only display.** After an item's response is saved, its marks show read-only on that item (mark list without remove controls, plus outlines and star badges on the preview). Earlier rounds archived in `item.rounds` show their saved marks read-only inside that round's owner bubble while keeping archived preview frames opaque.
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
      "rating": 3,
      "meaning": "like-needs-work",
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
      "rating": 3,
      "meaning": "like-needs-work",
      "comment": "Keep the warm accent.",
      "text": "Sync paused: retry when online."
    }
  ],
  "submittedAt": "2026-11-30T20:00:00.000Z"
}
```

- Each mark has `{ component, path, rating, meaning, comment?, text? }`. Marks omit `optionId` because they sit inside the item's own response and always target its `preview`.
- Store limits match Compare: up to 50 marks per item, unique `path` per item, integer `rating` from 1 to 4, store-derived `meaning` (`do-not-use`, `redeeming`, `like-needs-work`, `use`, never accepted from the request), `component` at most 200 characters, `path` at most 2000, `text` at most 200, and `comment` at most 8000. The store refuses `pickr` on any item without a `preview` (`decision` and `grill` items).
- `GET /_walkr/feedback/api/capabilities` advertises `pickr: 1`. An older running server without Feedback Pickr refuses `pickr` in `respond` with `400 INVALID_REQUEST`; restart the server to use Feedback Pickr.

## Tree layout and hybrid submission

When any item specifies `parentId` (or `layout` is `"tree"`), the page renders items as an indented decision tree with optional `branchLabel` connectors. Already-decided parent nodes (`status: "settled"` with `settledAnswer`) render as compact read-only chips so the owner sees the decision trail without scrolling past settled options.

Submission works in hybrid mode:

- **Expand** always fires immediately to the server, waking the waiting runner worker while keeping every typed comment and radio selection intact in `localStorage`.
- **Single-item chunks** submit directly when you click `Accept`, `Submit`, or `Another round`.
- **Multi-item trees and grills** save drafts per session in `localStorage`. You can submit one item at a time (each item's own buttons), or fill out multiple items and click **Submit all ready** in the sticky batch dock along with an optional overall session note.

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
  "layout": "single",
  "items": [
    {
      "itemId": "banner",
      "kind": "component",
      "title": "Compact warning banner",
      "summary": "Single-row warning with inline retry button",
      "actions": "accept-revise",
      "preview": {
        "format": "html",
        "content": "<!doctype html><html><body style=\"font-family:system-ui;margin:16px;background:#fff;color:#111\"><div style=\"padding:10px 14px;border:1px solid #d97706;border-radius:8px;background:#fffbeb\">Sync paused: retry when online.</div></body></html>"
      }
    }
  ]
}
```

## Security and sandboxing

- Only the current-round HTML `preview` of a `component` item (`/_walkr/feedback/o/<capability>/<session-id>/<item-id>/preview`) gets `sandbox="allow-same-origin"` (via a checked `WalkrFrame` with `walkr_pickr: true`) and the response CSP `default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'; sandbox allow-same-origin` with strict `frame-ancestors`, matching Compare HTML options so Pickr can read the preview DOM. `allow-scripts` is never set: the preview document itself runs no scripts, submits no forms, opens no nested frames, and loads no external subresources (inline styles and `data:` images/fonts only).
- **Navigation limit:** the sandbox and CSP do not block link navigation of a preview's own context (this applies to every Feedback HTML frame, including option overviews and archived rounds). Inside the Walkr page (whose shell sets `frame-src 'self'`), following a link while Pickr is off can navigate that iframe to another path on the same origin. If a preview or overview URL is opened directly in its own browser tab, following a link navigates that tab, and the destination document is outside the preview's CSP and can make network requests. Do not open a preview or overview URL directly as its own tab.
- Every option `overview` frame (even when an option's `optionId` is literally `"preview"`), every archived round frame (`/_walkr/feedback/o/<capability>/<session-id>/<item-id>/rounds/<round>/<preview|option-id>`), and every other Feedback HTML frame keeps `sandbox=""` and the plain `sandbox` CSP (opaque origin).
- Before Pickr attaches to a loaded HTML preview frame or saves a mark on it, the page compares the loaded document URL against the registered preview URL of that item. On any mismatch (for example after following a link inside the frame while Pickr is off), Pickr attaches nothing, saves nothing, keeps existing marks, and shows "Pickr cannot read this option." until the frame shows its own preview again.
- Browser writes (`seen`, `expand`, `respond`, `rate`) require the page token and are refused for the local agent token. Agent writes (`create`, `patch`, `round`, `received`, `outcome`) require the local agent token and are refused for the page token and for public-origin requests.
- Behind the local server servr or a configured `walkrPublicOrigin`, page writes enforce the same `Origin` check as Compare.
- Remote mode (`artifactr setup --remote HOST`) forwards `create`, `open`, `list`, `view`, `wait`, `patch`, `round`, `received`, and `outcome` over SSH using `walkr-feedback --here`, matching Compare's exit-code and retry contract.
