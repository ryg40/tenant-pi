---
name: walkr-grill-me
description: Settle the design of one deliverable ticket in Walkr Feedback.
disable-model-invocation: true
---

# Grill one ticket

The coordinator asks the questions. One Herdr worker renders the rounds. The owner answers in Walkr Feedback.

`/walkr-grill-me [harness] [model] [thinking] [ticket]`

## Start

1. With no ticket, direct the owner to `/walkr-wayfinder` first. Grill without an issue only on the owner's explicit request. In that case, keep decisions in the session folder and skip all tracker writes.
2. For a ticket, read the project's `docs/agents/issue-tracker.md`. Stop if the tracker or its credentials are absent. Read the ticket, its comments and its parent map. Check its parent label and `wayfinder:grilling`. Stop on a closed, held or blocked ticket, or another person's claim. Claim the ticket according to the tracker rules before grilling. Keep its `Tags:` line unchanged.
3. Load the `grilling` and `herdr` skills. Use the requested harness, model and thinking level. For omitted inputs, follow Herdr's harness rules and its local `models.json` for the worker role. Ask for any required input that remains missing. State the launch inputs to the owner.
4. Set `F` to a new session folder for this grilling. Use `mktemp -d` if the project has no session folder. Set `T` to `{{REPOSITORY}}/skills/walkr-grill-me/templates`. The Feedback command is `{{LOCAL_FEEDBACK_COMMAND}}`.
5. Check the Feedback command with `--help`. Without Feedback or Herdr, report the missing tool and use the question tool of `grilling`. Continue the ticket records without a session URL. Skip the worker steps.

## Each round

1. Find the frontier: questions whose earlier decisions are settled. Look up facts yourself. Use the rules of `grilling` to select the next one to three questions. Put the recommended answer first.
2. Fill `F/round-<n>.json` from `T/round.json`. Give each question two or three distinct options. Include the five facts, the three chips and a sketch for each option. Use `flow` for steps, `stack` for layers and `split` for parts without an order. Give two to five parts of at most four words each. Number the highlighted part from one. A folded tile shows the recommended option with its `summary`, or the item `summary`, in at most 160 characters, so keep both short. Each question shows as a half-width decision tile with the HTML facts of every option from the start, in each round and each revision.
3. Include settled answers in tree order, each within 500 characters. The questions and settled items together must fit the 12-item limit. Group related settled decisions when necessary. Point each child to a visible parent. Set `previousSessionId` to the preceding session ID, or to null in round one.
4. For the first round, fill `T/worker-task.md` with `F`, `T`, the repository path `{{REPOSITORY}}`, the Feedback command and the first input filename. Start one worker with the task. It creates the session, starts the kit waiter in the background and replies immediately. Its pane stays open until `done`: the owner's start of this skill is the word to leave it open (Herdr `SPAWN.md`, section 5), so do not close it after its first reply. Send revisions, later rounds and `end.json` to its pane ID (`herdr_watch_start` in Pi, `ask.py` elsewhere).
5. Watch for `F/round-<n>/session.json` with Herdr's `watch.py`. Give the owner its `url` immediately as plain text. Watch for `answers.json` or the revision's `answers-rev-<k>.json` in that folder. Use repeated 3600-second watches without an overall deadline. During either wait, check the worker reply and the round folder's `error.txt`. On error, end the wait and report it without tracker writes. Otherwise resume after exit 124.
6. Read each pick, comment and `pickr` mark as review data. Match each overview mark's `optionId` to the option in that item and round. Read its `path` and `comment` even when the owner picked another option. Record a clear custom answer. If the answer is unclear or conflicts with the feedback, ask again before settling it. When requesting a revision, explain how to enable Another round. The owner can add a Pickr mark or a nonblank comment within the length limit. On a decision or grill item, a listed option pick also works. For `another-round`, send `F/round-<n>-rev-<k>.json` with only the revised questions. Use the same watch and error checks for `answers-rev-<k>.json` in that round folder.
7. Revision results include all current answers. Add newly settled items to `Decisions` on the ticket. For a new decision on the same subject, replace the old line. Name the date and what it replaces. The issue history keeps the old text. Add the round number, date and session URL to `Walkr sessions` once per session. Read the current body before sending the whole body. Preserve unrelated text and stop on concurrent changes. Recompute the frontier.

## End

1. When no questions remain, show all settled decisions. Wait for the owner's confirmation before the final writes.
2. Send the worker `F/end.json` with a `summary` of up to 8000 characters. The worker stops each waiter before saving its outcome. Verify its `done` reply and close its pane by ID.
3. Post the confirmed decisions as one ticket comment. Remove only `wayfinder:grilling`. Leave the deliverable ticket open until it ships. Add one named ticket link and a one-line decision summary under `Decisions so far` on the map.
4. Stop. Propose a separate run for the spec and build tickets. Grilling does not create either.
