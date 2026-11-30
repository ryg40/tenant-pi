# Feedback

Walkr Feedback renders smaller chunks of work in the same private Walkr page as [Compare](compare.md), drawn completely from checked [A2UI](compare.md#the-a2ui-module) v1.0 surfaces:

- a single **component** preview (HTML, text, or Markdown) in an item chat thread with a rounded message composer (`Another round` left of `Accept` at the bottom right);
- a **series of decisions** arranged in a deterministic **tree layout** (`parentId` and `branchLabel`, with already-settled branches shown compactly);
- a **grill-me session** where Option 1 (recommended) renders immediately with a thorough explanation and a small sandboxed HTML concept overview, and clicking **Expand** asks the waiting runner worker to populate Options 2 and 3 with the same rich explanation and HTML concept overview on demand without clearing browser drafts.

Feedback starts the same background Walkr server as Compare (server protocol 11). Sessions appear in the unified session list beside Compare sessions and share the theme switcher (`Torch Light`, `Torch Dark`, `Lavender Light`, `Lavender Dark`), sandboxing, ratings, remote mode, and servr pass.

## A2UI layout and chat thread

Every part of the Feedback workspace is drawn by `createA2uiHost` from checked A2UI messages (one surface per `apply` call, keeping inside `A2UI_LIMITS`):

- **Layout surface** (`fb-layout`): holds the list or indented decision-tree slots plus the bottom slots for the batch dock, outcome, receipt, and rating fold.
- **Item surfaces** (`fb-item-<n>`, one per item): each active item renders a chat thread ordered oldest first — one agent turn (`walkr_chatRole: "agent"`) and one owner bubble (`walkr_chatRole: "owner"`) for each archived round, the current round as the last agent turn, and either the saved answer as the last owner bubble or a rounded message box (`walkr_composer: true`) with the hint on the left and the action buttons on the bottom right (`Another round` left of `Accept`/`Submit`). Items with many rounds or text previews over 8000 characters spill past rounds and text chunks into child surfaces so every call stays within the 200-component and 64 KiB limits.
- **Batch dock, outcome, receipt, and rating surfaces** (`fb-batch`, `fb-outcome`, `fb-receipt`, `fb-rating`): the sticky batch dock uses the same rounded composer box with the overall session note, ready count, `Clear drafts`, and `Submit all ready` at the bottom right.

See [Extensions](compare.md#extensions) for the A2UI extensions used by Feedback (`walkr_chatRole`, `walkr_composer`, `walkr_display`, `walkr_optionDetails.content`, `walkr_readOnly`, `walkr_hideLabel`, `walkr_fold`, `walkr_stars`, and `WalkrFrame`).

## Three item kinds

Each Feedback session holds 1 to 12 deterministic items (`items`). Every item has a `kind`, a `status` (`open`, `settled`, or `skipped`), an `actions` preset, and optional tree links (`parentId`, `branchLabel`).

| Kind | Purpose | Visual content | Owner controls |
| --- | --- | --- | --- |
| `component` | Review a single UI chunk, diagram, or code/copy snippet | `preview` (`html`, `text`, or `markdown`) and optional `explanation` | Comment box + `Accept` / `Another round` (or `Accept` only) |
| `decision` | Choose one direction among 2 or 3 options (optionally linked in a tree) | Per-option `summary`, `explanation`, and small `overview` (`html`, `text`, or `markdown`) | Radio choices + Custom option + `Expand` button (when options have `expandable: true`) + comment box + contextual action buttons |
| `grill` | Grill-me question where Option 1 starts expanded with a robust explanation and small HTML concept overview | Same as `decision`, designed for lazy expansion of Options 2 and 3 | Same as `decision` |

### Action presets

Every open item declares an explicit `actions` preset (default `accept-revise` for `component`, `submit-revise` for `decision` and `grill`):

| Preset | Buttons |
| --- | --- |
| `accept-revise` | `Accept`, `Another round` |
| `submit-revise` | `Submit`, `Another round` |
| `accept-only` | `Accept` |
| `submit-only` | `Submit` |

Validation rules are enforced identically in the browser UI and in the store:

- For `component`: `Accept` works with or without a comment; `Another round` requires a non-empty comment explaining what to change.
- For `decision` and `grill`: `Accept` or `Submit` requires picking an option, or choosing Custom with a non-empty comment; `Another round` requires either a pick or a comment.
- The first saved response for an item in a given round is final for that round. When that response is `another-round`, the agent can add the next round to the same session with `walkr-feedback round`.

## In-place rounds

When the owner clicks `Another round` on one or more items, the agent updates the **same** session instead of creating a new session:

1. Build a round request with `actionId` and `items` (each entry names an `itemId` whose last response was `another-round`, plus the new `preview` / optional `explanation` for `component`, or new `options` / optional `recommended`, `prompt`, `explanation` for `decision` and `grill`, using the same validation rules as `create`).
2. Run `walkr-feedback round <session-id> <round.json>` (or `-` on stdin).
3. The store archives each updated item's earlier round (content, decision, pick, comment, and timestamps) untouched in `item.rounds`, writes the new round's content into the item's top-level fields, clears `item.response` to `null`, updates `item.roundAt` and `doc.round`, reopens the session status to `open` (or `partial` when other items keep saved responses), and increments `revision`.
4. Within one 2-second poll cycle, an open Walkr page renders each earlier round above (round badge, decision, comment, and folded read-only preview or options) and the new round below with open controls. The session list keeps one row for the thread and shows it waiting again.
5. Run `walkr-feedback wait <session-id> --timeout 240 --after-revision <revision>` using the `revision` returned by `round` (or the prior `wait`) to collect the new round's answer.

Rules for `round`:

- Only items whose current response is `another-round` can accept a round (up to 20 rounds per item). Any other item, unknown item, or session with an already recorded final `outcome` is refused without modifying the record.
- Replaying the same `actionId` with the identical payload adds one round and returns `replay: true`; a different payload under the same `actionId` fails with `ACTION_CONFLICT`.
- Calling `round` on a session already marked `received` is allowed; if the earlier response had not been marked received yet, `round` marks it received automatically. Record `outcome` only once at the end of the session.
- `previous.sessionId` in `create` remains available when starting a genuinely separate new thread.
- Server protocol stays `11`. If `walkr-feedback round` reaches an older running Walkr server that lacks the `round` capability/route, the CLI exits with an error telling you to restart the server.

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

- Every HTML `preview` and option `overview` renders in a sandboxed iframe (`sandbox=""`) served under `/_walkr/feedback/o/<capability>/<session-id>/<item-id>/<preview|option-id>` (and `/_walkr/feedback/o/<capability>/<session-id>/<item-id>/rounds/<round>/<preview|option-id>` for archived earlier rounds) with `default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'; sandbox` and a strict `frame-ancestors` policy. No script runs and no network request leaves the frame.
- Browser writes (`seen`, `expand`, `respond`, `rate`) require the page token and are refused for the local agent token. Agent writes (`create`, `patch`, `round`, `received`, `outcome`) require the local agent token and are refused for the page token and for public-origin requests.
- Behind the local server servr or a configured `walkrPublicOrigin`, page writes enforce the same `Origin` check as Compare.
- Remote mode (`artifactr setup --remote HOST`) forwards `create`, `open`, `list`, `view`, `wait`, `patch`, `round`, `received`, and `outcome` over SSH using `walkr-feedback --here`, matching Compare's exit-code and retry contract.
