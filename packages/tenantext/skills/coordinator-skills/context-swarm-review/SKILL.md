---
name: context-swarm-review
description: Review each map and ticket against what is built, judge the scope creep (adapt, end or defer), realign the maps and make only the tracker writes that the user approves. Use for /context-swarm-review.
argument-hint: "[pi|claude|claude1|claude2|claude3|agy] [<model>] [<thinking>] [<n>d] [<map number>] [no-walkr]"
disable-model-invocation: true
---

# context-swarm-review

A **swarm** is four read-only scout panes, each writing one context file. You, the session that runs this skill, are the reviewer.

Words: a **map** is an issue with the label `wayfinder:map`; a **ticket** is a child issue of a map (`wayfinder:parent:<map>`); a **deliverable** is what a user gets when a ticket or a map is done. **Scope creep** is work that no issue states, or a result that differs from the stated deliverable. Judge it by its real output, not as a fault.

Needs: Herdr and the kit skill `herdr`. The tracker document `docs/agents/issue-tracker.md` and its token are needed for the tracker part; without them the review proposes no write. Walkr Feedback (command `walkr-feedback`, optional Walkr module), OpenViking and OpenKnowledge are optional. The skill changes no code.

Before each step, read the section of the **form**, [REVIEW-FORM.md](REVIEW-FORM.md), that the step names.

## 1. Arguments

| Word | Meaning | Absent |
| --- | --- | --- |
| `pi`, `claude`, `claude1`, `claude2`, `claude3`, `agy`, first word only | The harness of the scouts | Section 3 |
| one of `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max` | The thinking level of the scouts | The scout dialog, section 2 |
| `<n>d`, n from 1 | The window in days | 14 |
| a number from 1 | One map | Each open map, and each issue with no map that is open or closed inside the window |
| `no-walkr` | Show the review in the chat | Walkr Feedback when its command exists |
| any other word | The model of the scouts, as the user writes it | The scout dialog, section 2 |

Each word fits one row by its form. Two words for one row, or a word that fits no row, stop the skill before any pane starts: name the word and ask. `/context-swarm-review 30d no-walkr` opens the scout dialog, with a 30-day window and the chat.

The window limits closed issues, merges, commits, tags and session files. Open maps, open issues and live branches count at any age.

## 2. Prepare

Load the herdr skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi. In `agy`, read its SKILL.md too.

**The scout dialog.** The words of section 1 and of the chat input give the scout model and level. Settle them before step 1:

- A model and a level: use them as given, with no dialog. An `agy` slug with an effort part counts as both.
- Neither: ask one question with these options. The answer of the free-text field gives any other model and level.
  - Haiku 5.5 xhigh (Recommended): `--harness claude --model claude-haiku-5-5 --thinking xhigh`
  - Sonnet 5.5 high: `--model claude-sonnet-5-5 --thinking high`
  - Opus 5.5 high: `--model claude-opus-5-5 --thinking high`
- Only one of the two: ask only for the missing part, and keep the given part. For a missing model, the options are the three models above; for a missing level, `xhigh`, `high` and `medium`.
- The harness word `pi` or `agy` with no model: skip the dialog. A thinking word that the user gave stays. Section 3 gives the model and any missing level. The harness words `claude`, `claude1`, `claude2` and `claude3` take the dialog.

Ask with the question tool: `AskUserQuestion` in Claude Code, `ask_user_question` in Pi, `ask_question` in agy. With no question tool, ask in plain text. Wait for the answer. The answer is the word of the owner for this launch (section 3).

1. Make the session folder `<main checkout>/.local/ops/<YYYYMMDD>-context-swarm-review/` with `context/` and `scratch/`. The main checkout is the parent of `git rev-parse --git-common-dir`. When the folder exists, add `-2`, `-3`. Start it with `NOTES.md`: the mode `operational`, the integration branch, the date, the goal and a link to `params.md`.
2. Write the goal line and the deliverable line (form, "The goal"). When no source states the deliverable, ask the user one question and wait.
3. Read the tracker: each issue of the scope, open or closed inside the window. Use the tracker document, "Map and children". Without the token, or when the tracker fails, write `Tracker: unavailable (<cause>)`. When a requested map cannot be read, ask the user whether to review with no map scope, and wait.
4. Write `<session>/params.md`: the window as two dates, the scope as one line for each issue (number, title, URL, state, stated deliverable in one line), the integration branch, the main checkout, the goal line, the deliverable line, the tracker line, the scout line (harness, model and thinking level, and their source: words, dialog or fallback), the absent sources, and the forbidden line: each port, service, device and command that no scout may touch, or `none`.

## 3. The swarm

Start the scouts `tracker`, `git`, `built` and `record` in one turn, role `scout`, working directory the main checkout. Without the tracker, start no `tracker` scout. The launch inputs and the commands are in the herdr skill, section B, and `SPAWN.md` sections 3, 3b and 4. The values of this skill:

- Harness: the first word, else the harness that the herdr skill infers from the model (section B), else the scout entry of the role models of the owner, else your own. Model and thinking: the words of section 1 and the answer of the scout dialog (section 2). For `pi` or `agy` with no model word: the scout entry for that harness in the role models of the owner, else in `models.json` (read it yourself: `spawn.py` skips it for a named model). Compare the chosen scout inputs (harness, account, model and level) with any role models of the owner in force. When they differ, pass the words of the owner (command words, dialog answer, or both) as `--owner-word "<text>"` (`owner_word` in Pi). Else `spawn.py` exits with 5. An `agy` slug with an effort part carries the level: drop an inherited level, and stop at the check below when a thinking word of section 1 names another level. A scout gathers and does not judge: pass `medium` only when none of these gives a level.
- Before any pane starts, check the model and the level as the herdr skill says (`SPAWN.md`, "Model and effort" for `agy`). A failed check, or no model for `pi` or `claude`, stops the skill: name it and ask.
- `claude1`, `claude2` or `claude3`: harness `claude` with account `1`, `2` or `3`.
- An `agy` scout reads the session folder: `extra_args: ["--add-dir", "<session>"]` in Pi, `-- --add-dir <session>` after the `spawn.py` options in the shell.
- Prompt, one line: `Read <absolute path of SCOUTS.md> and do the brief of the scout <id>. Parameters: <session>/params.md. Context file: <session>/context/<id>.md. Scratch folder: <session>/scratch/<id>/.`
- Pi with `herdr_spawn`: one call for each scout, `label` `swarm <id>`, `timeout_seconds` 1800. Else `spawn.py`, then one background `ask.py --timeout 1800` for each scout.

Append the name, harness, model and thinking level of each pane to `NOTES.md` and tell the user. The swarm has 3600 seconds from the launch. When a wait ends in a timeout, wait again with no prompt and the time left as the timeout: `herdr_watch_start` with `wait_only` in Pi, `ask.py <name> --wait-only --timeout <left>` in the shell.

When a scout replies, check that its context file exists, and read its result block: `Files or commands touched` names the file, and the first line of `Relevant findings` is `DONE` or `PARTIAL: <reason>`. A `PARTIAL` is a gap under Sources. Then close the pane: the `close:` line of the notification in Pi, `close.py <name>` in the shell. A scout that does not start, ends with another status than a reply (herdr skill, section A2), writes no file or block, or still works at 3600 seconds is a gap: name it under Sources, do what A2 says for its status, leave its pane open, and give the user its name. Put no other model in its place unless the user says so.

## 4. The review

Read the context files that exist. Check each fact that a verdict rests on against its source. Write `<session>/REVIEW.md` (form, "REVIEW.md", "The status", "The score", "The verdict of a scope-creep entry"):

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
