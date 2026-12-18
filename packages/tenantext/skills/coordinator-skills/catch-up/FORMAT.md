# Catch-up renderer input format

`scripts/render_page.py` turns one structured JSON file of verified facts into a Walkr Feedback `create` request (or an in-place `round` revision payload) plus a `wait-input.json` for `planning-wait.js`. Every input string is HTML-escaped. Option overviews are rendered from the installed `walkr-grill-me/templates/overview.html`.

## CLI commands

```sh
python3 scripts/render_page.py --resolve-walkr
python3 scripts/render_page.py catch-up.json --out-dir round-1
python3 scripts/render_page.py catch-up.json --round 1 --out-dir round-1
python3 scripts/render_page.py catch-up.json --round 2 --previous-session-id 20261217T120000Z-0123456789ab --out-dir round-2
python3 scripts/render_page.py round-1-rev-1.json --revise --rev 1 --out-dir round-1
```

Optional flags:

- `--templates <dir>` or `--walkr-root <dir>`: override automatic Walkr discovery.
- `--out <file>`: write only the request JSON to one file (default prints to stdout when neither `--out` nor `--out-dir` is set).
- `--out-dir <dir>`: write `request.json` and `wait-input.json` (or `round-rev-<k>.json` and `wait-input-rev-<k>.json` with `--revise`).
- `--dump-previews <dir>`: also write each HTML preview (`sample-<itemId>.html`) and option overview (`sample-<itemId>-<optionId>.html`).

## Allowed values

- **Counted states** (`state`, `status`): `done`, `running`, `failed`, `not-proven`, `waits`.
- **Neutral future state** (`planned`, label `Planned`, dashed outline and its own icon): allowed only on diagram nodes (`diagrams[].nodes[].state`, plus the post-gate `to` node built from `waits.gates`) and roadmap steps (`roadmap[].state`) that have not started. `planned` never counts in the KPI strip or progress counts, is refused on counted items (status items, thread items, events, calls, ticket scores), and appears in the legend only when the page uses it.
- **Derived group and parent states:** omit `state` on every `status.groups[]` entry and on any tree node with non-empty `children` (in `status.groups[].items` or `thread.items`). `render_page.py` refuses an explicit `state` on a group or a parent tree node and derives its chip from its items by fixed severity order: `failed`, `waits`, `not-proven`, `running`, `done`. Only leaf items are counted in the `status` KPI strip.
- **Progress** (`progress`, optional): `{"done": <int >= 0>, "total": <int >= 1>, "unit": "<label>"}` with `done <= total`. Never pass an uncounted `percent`; omit `progress` when there is no count.
- **Sketch patterns** (`sketch.pattern`): `flow` (ordered steps), `stack` (layers), `split` (side-by-side parts). `parts` takes 2 to 5 short strings (at most 4 words each); `highlight` is 1-based.
- **Chips** (`chips`): `cost` (`low`, `medium`, `high`), `risk` (`low`, `medium`, `high`), `undo` (`easy`, `hard`, `none`).
- **Proof** (`proof`, optional): `verified`, `reported`, `unknown`.
- **Diagrams** (`diagrams`, optional list on `waits`, `happened`, `status`, `thread`):
  - `type: "flow"` | `"dependencies"` | `"gates"`: `title`, `nodes` (2 to 6 items of `{id, label, state, gate?}`; `state` accepts the counted states or `planned`), optional `edges` (`{from, to, label?, gate?}`), optional `caption`.
  - `type: "before-after"`: `title`, `before: {label, items: [...]}`, `after: {label, items: [...]}`, optional `caption`.

## Whole-project input (`mode: "project"`)

```json
{
  "slug": "daily-20261217",
  "title": "Catch-up: demo-app, last 24 hours",
  "brief": "What changed in the last 24 hours, current state, and the open owner calls.",
  "mode": "project",
  "window": {
    "start": "2026-12-16 12:00 UTC",
    "end": "2026-12-17 12:00 UTC",
    "label": "last 24 hours"
  },
  "waits": {
    "approvalNote": "Merges, deploys, restarts and deletions still wait for your word.",
    "gates": [
      {
        "title": "Release gate",
        "from": "Build reviewed",
        "gate": "Owner word",
        "to": "Service live",
        "state": "waits"
      }
    ]
  },
  "happened": {
    "events": [
      {
        "time": "09:15 UTC",
        "area": "App",
        "title": "Search filter is live",
        "detail": "Users can filter saved items by tag.",
        "state": "done"
      },
      {
        "time": "11:00 UTC",
        "area": "Verification",
        "title": "End-to-end suite ran",
        "detail": "11 of 12 checks passed; export check failed.",
        "state": "failed",
        "progress": { "done": 11, "total": 12, "unit": "checks" }
      }
    ]
  },
  "status": {
    "groups": [
      {
        "name": "App",
        "progress": { "done": 2, "total": 3, "unit": "milestones" },
        "items": [
          {
            "label": "Faster startup build",
            "detail": "Tests green; waiting on restart approval.",
            "proof": "verified",
            "source": "check log, 2026-12-17",
            "children": [
              { "label": "Unit suite", "state": "done", "detail": "Passed" },
              { "label": "Live restart", "state": "waits", "detail": "Needs owner word" }
            ]
          }
        ]
      }
    ],
    "roadmap": [
      {
        "label": "Approve release restart",
        "state": "waits",
        "cost": "10 s restart",
        "recommended": true
      },
      {
        "label": "Fix export check",
        "state": "planned",
        "cost": "1 worker task"
      }
    ],
    "sources": ["Session notes and Git integration branch checked 2026-12-17 12:00 UTC."],
    "gaps": ["Issue tracker read timed out; no ticket writes proposed."],
    "gates": ["Restarting the dev service requires owner approval."]
  },
  "next": {
    "title": "What is next",
    "prompt": "Ship the reviewed speedup first or fix the failing export check before releasing?",
    "options": [
      {
        "optionId": "opt-1",
        "label": "Release speedup, then fix export",
        "summary": "Unblock users now and queue the export fix next.",
        "facts": {
          "what": "Restart once for the reviewed build, then start the export fix.",
          "why": "Ships verified speed gains today without waiting on a separate bug.",
          "cost": "One 10-second restart now plus one worker task.",
          "risk": "Export stays broken until the follow-up fix ships.",
          "undo": "Roll back to the previous build and restart."
        },
        "sketch": {
          "pattern": "flow",
          "parts": ["Owner word", "Release build", "Fix export"],
          "highlight": 1,
          "caption": "Recommended first step unlocks the finished build right away."
        },
        "chips": { "cost": "low", "risk": "low", "undo": "easy" }
      },
      {
        "optionId": "opt-2",
        "label": "Hold release until export is fixed",
        "summary": "Bundle the export fix and release once.",
        "facts": {
          "what": "Keep the old build live while a worker fixes export.",
          "why": "Avoids two separate restarts.",
          "cost": "Delays the speedup until the fix passes review.",
          "risk": "A second round of testing could stretch the wait.",
          "undo": "Release the speedup at any time."
        },
        "sketch": {
          "pattern": "flow",
          "parts": ["Fix export", "Review both", "Single restart"],
          "highlight": 1,
          "caption": "Bundles both changes behind one later restart."
        },
        "chips": { "cost": "medium", "risk": "low", "undo": "easy" }
      }
    ]
  },
  "rails": {
    "title": "On the rails",
    "verdict": "yes",
    "reason": "Work stays focused on the dev deliverable with one failing check left.",
    "proposals": ["Release the reviewed build first", "Fix the failing export check", "Hold extra polish until export passes"],
    "options": [
      {
        "optionId": "opt-1",
        "label": "Follow the 3 proposals",
        "summary": "Release, fix export, and hold polish.",
        "facts": {
          "what": "Focus the next two tasks on release and export.",
          "why": "Keeps effort on user-visible dev progress.",
          "cost": "No wasted hardening work.",
          "risk": "Minor polish waits another cycle.",
          "undo": "Change priority on the next catch-up."
        },
        "sketch": {
          "pattern": "split",
          "parts": ["Release now", "Fix export", "Hold polish"],
          "highlight": 1,
          "caption": "Keeps work directly on the working dev path."
        },
        "chips": { "cost": "low", "risk": "low", "undo": "easy" }
      },
      {
        "optionId": "opt-2",
        "label": "Expand scope to polish now",
        "summary": "Add extra cleanup work before finishing export.",
        "facts": {
          "what": "Queue polish and refactors alongside the bug fix.",
          "why": "Reduces small nits earlier.",
          "cost": "Extra worker cycles before export is green.",
          "risk": "Delays the working version.",
          "undo": "Defer polish items later."
        },
        "sketch": {
          "pattern": "stack",
          "parts": ["Extra polish", "Bug fix", "Release"],
          "highlight": 1,
          "caption": "Adds non-critical work ahead of the core fix."
        },
        "chips": { "cost": "high", "risk": "medium", "undo": "easy" }
      }
    ]
  },
  "calls": [
    {
      "itemId": "call-release",
      "area": "App",
      "title": "Release the faster build?",
      "prompt": "Reviewed and tested. Needs your word and one service restart.",
      "options": [
        {
          "optionId": "opt-1",
          "label": "Approve release and restart",
          "summary": "Deploy the reviewed build with one restart.",
          "facts": {
            "what": "Promote the reviewed build and restart the service once.",
            "why": "Delivers verified startup gains now.",
            "cost": "One 10-second restart.",
            "risk": "Open tabs reconnect once.",
            "undo": "Switch back to the previous build."
          },
          "sketch": {
            "pattern": "flow",
            "parts": ["Reviewed build", "Approve restart", "Live app"],
            "highlight": 2,
            "caption": "Your pick unlocks the restart."
          },
          "chips": { "cost": "low", "risk": "low", "undo": "easy" }
        },
        {
          "optionId": "opt-2",
          "label": "Hold the release",
          "summary": "Keep the current build running unchanged.",
          "facts": {
            "what": "Leave the live service untouched.",
            "why": "Avoids any restart right now.",
            "cost": "No downtime.",
            "risk": "Reviewed work sits undeployed.",
            "undo": "Approve on the next round."
          },
          "sketch": {
            "pattern": "split",
            "parts": ["Current live build", "Queued build waits"],
            "highlight": 1,
            "caption": "No live change happens today."
          },
          "chips": { "cost": "low", "risk": "low", "undo": "easy" }
        }
      ]
    }
  ],
  "tickets": {
    "writes": [
      {
        "id": "W1",
        "action": "close",
        "target": "Search filter",
        "content": "Close after deployment at 09:15 UTC.",
        "proof": "Deployment check log, 09:15 UTC",
        "prerequisites": "None"
      }
    ]
  }
}
```

## Other input modes

- **One thread (`mode: "thread"`):** provide `thread` (`title`, `ref`, `state`, `verdict` as `"still needed"` or `"can stop"`, `verdictEvidence`, `whatThisIs`, `whereItIs`, `nextStep`, plus optional `progress`, `items`, `diagrams`, `sources`, `gaps`), optional `scores`, optional `calls`, and optional `tickets`.
- **Follow-up round (`mode: "followup"`):** provide `previousSessionId`, `round` (`>= 2`), optional `settled`, remaining `calls`, and optional `tickets` (at most 12 items total). Alternatively, pass `--round <n> --previous-session-id <id>` on the original full JSON.
- **Full scores (`scores`):** add `scores: { "rows": [{ "ticket": "...", "score": 9, "status": "running", "reason": "..." }] }` in `project` or `thread` mode.
- **In-place revision (`--revise --rev <k>`):** pass a JSON object with `slug`, `round`, and only the revised sections (`waits`, `happened`, `status`, `thread`, `scores`, `next`, `rails`, `calls`, or `tickets`). For a ticket write refusal receipt, set `"tickets": { "refusalReceipt": true, "message": "No ticket writes approved or made." }`.
