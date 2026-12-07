# The review form of context-swarm-review

## The goal

The standing goal of the owner, for every project: build, get a working prototype up and running in dev with a secure design from the start, and re-assess the hardening only after the first version works in a real environment. The review measures everything against that goal.

Read, in this order, and stop at the first clear statement of what a user gets when the project works: the `README.md` status and purpose lines, `GLOSSARY.md`, the Destination of each open map and of each open issue whose title starts with `Spec:`, the goal lines of the newest `.local/*/NOTES.md`, and the words of the user in the session. Write the deliverable line: who uses it, where it runs, what they see. Then write in one line whether a first version already runs in dev, and where. The score turns on that line.

## The status

When two rows fit, the higher row wins.

| Status | Meaning |
| --- | --- |
| `closed, not delivered` | Closed with no delivery: cancelled, a duplicate, or replaced. |
| `failing` | Delivered, and the `built` scout proved that it fails. |
| `done` | Delivered, and the `built` scout proved that it works. |
| `done, not proven` | Closed or merged, and no proof that it works or fails. |
| `waits` | Open and held by `needs-approval`, by an open blocker or by a step of the owner. |
| `drifted` | Work happens, but the result differs from the stated deliverable or leads away from the Destination of the map. |
| `stalled` | Open, with no commit, comment or session inside the window. |
| `on track` | The work leads to the stated deliverable, and the built result agrees with it so far. |
| `in progress` | Open, with a commit, comment or session inside the window, and no built proof yet. Also each active, undelivered item that fits no other row. |

## The score

Score each row of Position and each scope-creep entry. A `closed, not delivered` row gets `-` and counts in no share. One score, one sentence that says what the item does for "working in dev, user in the loop".

| Band | Meaning | Example |
| --- | --- | --- |
| 9-10 | The critical path. The item puts the working deliverable in front of the user in dev, or removes what stops that run. | The install that fails on a fresh client is fixed and a user gets a model reply. |
| 7-8 | On the path, one step back. It is needed before the next run, it is the secure design of the first version, or it is a defect that a user met. | A scoped credential for the dev service; a pin that the next install needs. |
| 4-6 | Useful but off the path. It improves a thing that already runs, or it prepares for a case that no user has met. | A second test suite for a module that works; a more elaborate backup strategy. |
| 2-3 | Hardening or polish before the first working version runs, and work on the agents' own process. | A retry matrix for a service nobody has used; a faster check script; a report form. |
| 1 | A supplemental deliverable. It is fine to have and changes nothing about the running version. | A nicer report format; an explainer page. |

Rules of the score:

- Secure design from the start is on the path: scoped keys, isolated data, a cost cap, owner approval for live actions. Hardening before the first working version is off the path. The two differ by the question "does the first user need it to run safely today?"
- After a first version runs: a defect or a hardening need that a user met scores as the item it blocks (7-10); a need nobody met scores 2-3.
- Inside a band, 10 is the single next step that gets the working deliverable in front of the user in dev; 9 is the rest of the band. In each lower band, the higher score goes to the item that the next run needs first.
- Work that lets the user interact with the running version scores higher than work of the same size that does not: real use improves the later planning.
- A blocker inherits the band of the item it blocks, when that item is on the path. A `needs-approval` item is scored as if approved, and its status says that it waits.
- A fix round or a review follow-up scores with its parent: on the path when the parent is, else one band lower. A release scores as the best item it ships. An open item with the status `done` scores 1.
- Work on the agents' own process (roles, check speed, report forms, session files) scores 2-3, unless it removes a stop on the run.
- A test earns a score by the risk it closes for the first user; a test of a case no user meets is 4-6 at most.

## The verdict of a scope-creep entry

Judge each entry by its real output: what the `built` scout proved and what the owner said about it in the record.

| Verdict | When |
| --- | --- |
| `adapt` | The output works, and it serves the deliverable or shows a better one. The map and its tickets change to fit the work. |
| `end` | The output does not serve the deliverable, or it costs more than it gives. The work stops and the tracker says why. |
| `defer` | The output is useful, and the next usable deliverable does not need it. The work waits, with the condition that starts it again. |

A score of 7 or more points to `adapt`. A score of 3 or less before a first version runs points to `defer` or `end`. An order of the owner in the record wins over the score.

## REVIEW.md

```markdown
# Review: <project>, <date>

Window: <from> to <to>. Scope: <each open map | map title>.
Goal: <the goal line>
Deliverable: <the deliverable line>
First version in dev: <yes, where | no>

## Verdict

1. **On the rails?** <yes, partly or no; the share of open work in the bands 7-10 and in 1-3>
2. **Stop or wait.** <the open items of the bands 1-3 that are claimed or in a pane now, by name, and why each can wait>
3. **The shortest path.** <the ordered items that get a running version in front of the user, with the first step the user can take today>

## Position

### <map title as a named link>

| Score | Ticket | Status | Promised | Built | Facts |
| --- | --- | --- | --- | --- | --- |
| 9 | [title](url) | on track | <stated deliverable> | <what works, with the proof> | T4, G2, B7 |

### No map

<the same table for the rows with no map>

## Scope creep

| No. | Entry | Map | Output | Verdict | Why | Facts |
| --- | --- | --- | --- | --- | --- | --- |
| S1 | <the work, by name> | <map title> | <what it produced> | adapt | <one sentence> | G5, B3, R2 |

## Realignment

### <map title>

- Deliverable now: <one line>
- Order: <the tickets that lead to it, first to last>
- Stops: <what ends or waits>
- Changes: <what the map or a ticket states differently>

## Proposed writes

| No. | Write | Target | Content | Needs | For |
| --- | --- | --- | --- | --- | --- |
| W1 | create | <map title, or no map> | <issue title and body> | | S1 |
| W2 | label | W1 | `needs-approval` | W1 | S1 |
| W3 | comment | W1 | `Deferred: <reason>. Take up again when: <condition>.` | W1 | S1 |

## Written

<one line for each write after section 6 of the skill>

## Sources

<the window, the count of issues read, the scouts with harness, model and thinking level, each gap>
```

Name each issue by its title in a named link, as [Refer by name](../wayfinder/SKILL.md#refer-by-name) says.

## The Walkr sessions

Each session has `workflow` `context-swarm-review`, `layout` `list` and at most 12 items. The `itemId` values stay the same across sessions: `overview`, `map-<number>`, `S<n>`, `approval`.

1. The review sessions. Fill them in this order, 12 items each at most:

   | `itemId` | `kind` | `actions` | Content |
   | --- | --- | --- | --- |
   | `overview` | `component` | `accept-revise` | The goal, the deliverable, the three-part verdict, one chart of the open tickets for each score band, and the count of tickets for each status. |
   | `map-<number>` | `component` | `accept-revise` | One item for each reviewed map: its position table, its realignment, and a chart only when its numbers need one. |
   | `S<n>` | `decision` | `submit-revise` | One item for each scope-creep entry. Three options, `adapt`, `end` and `defer`, your verdict first and recommended. Each option says which tracker writes it brings, with no write number, and gives its full explanation; mark none as expandable. |

2. The approval session, after the answers of each review session. One item `approval`, `component`, `accept-revise`: the exact write list of `REVIEW.md` with each number, target, content and need. Its text says: "Accept approves exactly these writes. Another round with a comment changes the list." A revised list is a new round of the item and needs a new `Accept`.

The brief of each runner: keep as the `wait` cursor the `lastResponseRevision` of the last `ready` result that it processed, never the revision of `round`. Return each `another-round` response that has no new round yet, by item and round, to you at once, before any wait or stop check. You write the revised item and send its path to the runner in its pane; the runner calls `round`, then resumes `wait --after-revision <cursor>`. Else return at `sessionStatus: "submitted"`, or with the last partial responses and the open items named when the time runs out: 60 minutes from the first `create` for the review sessions, 60 more for the approval session. Only `accept` or `submit` as the last response settles an item; an open item is a named gap, and its writes stay out of the list. A session with no response at the deadline is `timed out`: return that, and record no `outcome`.

Rules for the previews, in the brief of the runner:

- Give the exact rows of each table and the exact numbers of each chart. The runner draws; it computes nothing.
- A preview is one HTML document with inline style and inline SVG, with no script and no outside file, as the Walkr skill says.
- Use a table for names and text. Use a chart only to compare numbers: a bar for each score band, a bar for each status. Give each bar its number as a text label, and keep the table below the chart.
- Mark a status with a word, not with a colour alone.

## The chat form

Without Walkr, show in the chat: the three-part verdict; one position table with the 10 highest rows, the open rows of the bands 1-3 and one counted row for each other group; the scope-creep table; the realignment of each map. Use a Mermaid chart only where it shows an order or a comparison that a table does not. After the verdict rounds, show the write list as in `REVIEW.md` and ask: `Approve W1 to W<n> exactly as listed? Answer yes, or name the changes.`
