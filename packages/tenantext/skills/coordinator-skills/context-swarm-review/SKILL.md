---
name: context-swarm-review
description: Review each map and ticket against what is built, judge the scope creep (adapt, end or defer), realign the maps and make only the tracker writes that the user approves. Use for /context-swarm-review.
argument-hint: "[harness] [<model>] [<thinking>] [<n>d] [<map number>] [no-walkr]"
disable-model-invocation: true
---

# context-swarm-review

Review maps and tickets here. Use `context-swarm` for every other gather task.

Words: a **map** is an issue with the label `wayfinder:map`; a **ticket** is a child issue of a map (`wayfinder:parent:<map>`); a **deliverable** is what a user gets when a ticket or a map is done. **Scope creep** is work that no issue states, or a result that differs from the stated deliverable. Judge it by its real output, not as a fault.

Needs: Herdr and the kit skill `herdr`. The tracker document `docs/agents/issue-tracker.md` and its token are needed for the tracker part; without them the review proposes no write. Walkr Feedback (command `walkr-feedback`, optional Walkr module), OpenViking and OpenKnowledge are optional. The skill changes no code.

Before each step, read the section of the **form**, [REVIEW-FORM.md](REVIEW-FORM.md), that the step names.

## 1. Arguments

| Word | Meaning | Absent |
| --- | --- | --- |
| `pi`, first word only | The harness of the scouts | `context-swarm` infers it |
| `claude`, `claude1`, `claude2`, `claude3` or `agy`, first word only | The harness of the scouts | `context-swarm` infers it | <!-- edition:full-line -->
| one of `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max` | The thinking level of the scouts | The plan question, section 3 |
| `<n>d`, n from 1 | The window in days | 14 |
| a number from 1 | One map | Each open map, and each issue with no map that is open or closed inside the window |
| `no-walkr` | Show the review in the chat | Walkr Feedback when its command exists |
| any other word | The model of the scouts, as the user writes it | The plan question, section 3 |

If two words fit one row or a word fits no row, name the conflict and ask before proceeding.

## 2. Prepare

1. Find the main checkout: the parent of `git rev-parse --git-common-dir`. Make `<main checkout>/.local/ops/<YYYYMMDD>-context-swarm-review/`. Add `-2`, `-3` as needed. Start `NOTES.md` with the mode `operational`, integration branch, date and goal.
2. Write the goal and deliverable lines (form, "The goal"). When no source states the deliverable, ask the user one question and wait.
3. Read the window rule in [SCOUTS.md](SCOUTS.md). Read each issue in scope (tracker document, "Map and children"). Without the document or token, or when the tracker fails, record `Tracker: unavailable (<cause>)`. If you cannot read a requested map, ask whether to review without a map scope. Wait for the answer.

## 3. The swarm

Load the context-swarm skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi.
In `agy`, read its SKILL.md too. <!-- edition:full-line -->
Run it through the digest:

- **Fixed plan.** Use the main checkout as the working directory. Use only these `scout` slices: `tracker` (only with a tracker), `git`, `built`, `record`. Pass their count and the requested harness, account, model and level.
- **Plan question.** Keep the slices and count fixed. Offer other supported levels of the recommended model when you have one.
  For a Claude harness, replace Smaller and Larger with Sonnet 5.6 high and Opus 5.6 high instead. <!-- edition:full-line -->
  Show each change. Keep the harness and account.
- **Files.** Put the swarm folder under the review session folder. Link its `PLAN.md` from `NOTES.md`. Apply the review rules in `SCOUTS.md` to the shared instructions and template in the swarm copy of `BRIEF.md`. Append each selected brief under its id.
- **Digest.** Keep the fact ids. Check every fact needed for the review against its source here, including each `Not tracked` candidate. Give no separate swarm report or `Decide` row for a gap. Apply the next-step rule to section 4 in this session.

Use the swarm's `PLAN.md` as the only plan. Include these review fields before the scouts start:

- Window: start and end dates. Scope: one line per issue with number, title, URL, state and stated deliverable.
- Integration branch (`git config kit.integration`, else `main`) and main checkout.
- Goal, deliverable and first version in dev (form, "The goal").
- Tracker: available or the unavailable line from section 2. Name absent sources.
- Scouts: harness, account, model, level and their source (request or answer).
- Forbidden: each port, service, device and command the scouts must not touch, or `none`.

## 4. The review

For all four steps, read `DIGEST.md` and the available `context/<id>.md` files in the swarm folder. Use only facts the digest confirms. Cite their ids. Put each gap and unchecked claim under Sources. Write `<session>/REVIEW.md` (form, "REVIEW.md", "The status", "The score", "The verdict of a scope-creep entry"):

1. **Match.** For each `Not tracked` candidate, read the issue that it names and reject a pull request, else search the issue list with `state=all&type=issues&q=<words>`, all pages. Match by links, titles, branches and merge evidence; an empty result alone proves nothing. It is then `in scope` (it joins the row of its issue), `tracked outside scope` (dropped, the issue under Sources), `untracked` (scope creep) or `not resolved` when the tracker is unavailable, the search fails or the match is uncertain (under Sources, no create).
2. **Position.** One row for each issue of the scope.
3. **Scope creep.** Untracked work, each ticket whose result differs from its stated deliverable, and each ticket that does not serve the Destination of its map. One verdict each, with the output that it rests on. Give each entry a map, or `none` when no map fits.
4. **Realignment.** For each map: the deliverable now, the tickets that lead to it in order, what stops, and what changes.

## 5. Show the review

With the command `walkr-feedback` and no `no-walkr`: follow the `walkr-feedback` skill with the items and the runner brief of the form, "The Walkr sessions". Start one runner `worker` pane for each session. Its model comes from the worker entry of the role models of the owner, then `models.json`, then the default of that skill. Give the user each page link and the three-part verdict.

Without Walkr, or when the runner or `walkr-feedback create` fails: show the form, "The chat form". Ask the verdicts as the grilling skill, "How to ask, by harness", says, three questions in each round, your verdict first. Wait for the answer of each round.

Then build the write list from the settled answers (section 6), number it `W1` up under Proposed writes of `REVIEW.md`, and ask for approval. An entry with no settled answer gets no write. With an empty list or `Tracker: unavailable`, write `None: <reason>` there and ask nothing.

## 6. The tracker writes

**Approval** is an affirmative answer of the user to one exact numbered list of writes, each with its target and its content: `Accept` on the approval item in Walkr, or a plain yes to the approval question in the chat. A change of the list, by the user or by you, needs a new affirmative answer to the new list. Silence, a timeout, an accepted review item, a picked verdict and a missing comment approve nothing.

Build the list with the tracker document. The skill adds these rules:

1. Preflight. Read the labels of the repository, and for each issue to close its open blockers and its open dependents. A missing `wayfinder:parent:<map>` becomes a create write ("Labels"). Each open dependent of an issue to close gets a `needs-approval` write, also a dependent whose own close follows ("Frontier", last paragraph).
2. Untracked work: after a check of all issue pages, open and closed, for a duplicate, the first write creates an issue with its evidence ("Publication safety", "Map and children"), under its map, or with no parent label when the map is `none`. The writes of its verdict follow on that issue.
3. The writes of a verdict:
   - `adapt`: open work stays open; work with the status `done` gets "Resolve". A changed deliverable gets one comment with the new deliverable and the reason; the issue body stays as it is.
   - `end`: "Resolve", with the reason in the resolution comment. "Resolve" adds no map-body line for an issue with no map.
   - `defer`: `needs-approval` and the comment `Deferred: <reason>. Take up again when: <condition>.`
   - An open ticket with the status `done` and no scope-creep entry: "Resolve", with the merge in the comment.
   - Each reviewed map: one comment with the date, the window, its position rows, its realignment and its verdicts.
4. Order: each write comes after the writes that it needs and names them (`needs W<n>`). A create under a map needs the create of its parent label; a write on a new issue needs its create and names it `W<n>` as the target; a close needs its resolution comment, the holds of its open dependents and the closes of its open blockers, and an open blocker outside the list stops it; a map-body line needs its close, read back as closed, and its content is the one line that it adds. A write whose needed write failed or was refused is not made.

Make only the approved writes, in the list order, and add no hold or other write in a recovery. Before the first write, read each target again: a changed map body, blocker or dependent set stops the writes; show the changed list for a new approval. Before each map-body patch, read the body again and compare it with the body read for the approval plus the earlier lines of this list that read back: a difference stops the writes for a new approval; else send that body with the one new line. Read each write back. Add one line to `REVIEW.md` for each: the write number, the named link, and `written`, `refused`, `skipped: needs W<n>` or `failed: <cause>`. Record the outcome of each Walkr session that has a response with `walkr-feedback outcome` and check it with `walkr-feedback view`. A session with no response gets no outcome: write `timed out` for it in `REVIEW.md`; it approves nothing.

Completion: each approved write is read back or reported as failed, and no other write was made.

## 7. Close

Tell the user in the chat: the three-part verdict, the count of writes made and refused, each gap under Sources, each `timed out` Walkr session, and the path of `REVIEW.md`. Where `dummies` applies, end with the report of `../dummies/REPORT.md`.
