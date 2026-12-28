---
name: arena
description: 'Several models answer the same open question alone (research, a plan, a design, ideas, a decision), and the best parts become one result. Use for /arena, "arena this", a council that shall come up with, suggest, propose, determine or agree on something, or a second opinion on the approach of this thread. A review of finished work is council; only gathering facts is context-swarm.'
metadata:
  credits:
    skill: arena
    organisation: Cursor
    url: "https://github.com/cursor/plugins/blob/main/pstack/skills/arena/SKILL.md"
---

# Arena

- Finished work at a fixed commit, to be judged: **council**.
- Facts to gather, with no answer to choose: **context-swarm**.
- One open question, answered in full by several models: **arena**.

The verb decides, not the word "council": "come up with", "suggest" and "agree on" mean arena; "review" and "validate" mean council. When the test names another skill, load that one and stop here.

A **candidate** is one complete answer. A **member** is the pane that writes it. You are the coordinator. A task session starts no arena; it names the need in its result.

Load the herdr skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi.
In `agy`, read its SKILL.md too. <!-- edition:full-line -->

## 1. Frame

Make `<arena>`, a new folder `arena-<slug>/` in the session folder of the project, else in a private, untracked folder that each member can reach. Write `FRAME.md` and `STATE.md` there from [STATE.md](STATE.md):

1. **Goal and end product**, in the owner's exact words, which stay in `FRAME.md`: the members get a neutral question with the same goal and every limit. The end product is one thing: a plan, a design, a ranked list, a decision, a prototype.
2. **What the owner gave**: members with model and level, a swarm, a judge or a pane that compiles, criteria, a place for the result. Use each one as given.
3. **Merge**, one of three:
   - `base`: one candidate becomes the base and gets the best parts of the others. The default for a plan, a design or research.
   - `shared`: first what the candidates have in common, then each unique idea. For ideas.
   - `accept`: only what every member accepts, after one vote on the merged text. For a decision, or when the owner wants agreement.
4. **Rubric**: 3 to 6 criteria that you can grade, fixed before the first answer exists. Criteria that the owner named also go into the task. Those that you derived stay in `FRAME.md`: a member that knows them writes for the grade.
5. **Second opinion**: when the owner asks for one on this thread, write the present approach down now, in the answer form, as one more candidate. Tell no member that it exists. When the packet gives it away, say so in the result.

**Members.** Those that the owner names, exactly; else the first three filled reviewer slots in force that this edition can start (section 2 of `../council/SKILL.md`). With fewer than three, ask as that section says. The limit is one swarm, three members, two judges and one second round. More needs the owner's word.

**Show the plan** and wait for a yes, unless the prompt names both the members and the end product; then put it in your first report and start. When a duty or goal of the owner orders the run, its text counts as the prompt. The default members then count as named only when they are the reviewer slots of a role models line of the owner, not of the local defaults file. A start without the yes covers only the members: ask before a swarm, a judge or a second round that the owner did not order. The plan is one question: goal, end product, merge, members with levels, and panes at the start and at most.

## 2. Facts first

A swarm that the owner asks for always runs. Else skip this step when the material exists, and list its files as the packet. For a swarm, load the context-swarm skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi. Settle its model, level, count and slices in the question of step 1. Its next step is this arena.

The **packet** is the same for each member: `DIGEST.md`, the context files, and the paths and the commit to read. Add no opinion of yours.

When the owner gives each member a swarm of its own, fill the `Swarm grant` in the task, and count its panes.

## 3. Start the members

1. Write `<arena>/task.md` from [CANDIDATE.md](CANDIDATE.md), one file for all.
2. Give each candidate its own id in random order (`a`, `b`, `c`, `d` and on): each member, also an extra one, and the present approach. Only `STATE.md` says which id is whose. Each id gets `answers/<id>.md` and `scratch/<id>/`. For a prototype, each member also gets its own writable worktree or clone.
3. Check the exact model and level of each launch with `spawn.py --dry-run`.
4. Start all members in one turn, as section 4 of `../council/SKILL.md` says, with the role `reviewer` (for a prototype `worker`), the label `arena <slug> <id>`, and no `reviews` and no `round`. An arena starts no free reviewer.
5. Report the panes.

A file with content can still change. For each answer, score and vote, wait until the turn of the pane has ended (`ask.py <pane> --wait-only` of the herdr skill). Then check the form, and count an answer with `wc -w`: one over the limit goes back once; then take it as it is. Record it in `STATE.md`, and close the pane. Name a member that gives no answer as a dropout, and replace it only on the owner's word. With fewer than two candidates, stop and ask.

## 4. Judge

Read each candidate in full.

Unless the owner orders a judge, only a `base` that is hard to undo (data, money, an interface that others build on) starts one. Any other `base` or ranking you score yourself.

Unless the owner asks for scores or a judge, an unranked `shared` and an `accept` go straight to step 5. Else skip the scoring only when no choice remains: the candidates agree on every criterion and on how to undo the work. Then take the most complete one.

**With a hard to undo base or an ordered judge, no scorer scores a candidate of its own provider.** The provider counts, not the model name; the present approach is of your provider. Take the first case that fits:

1. No candidate comes from your provider, and the owner ordered no judge: score them all yourself.
2. You can reach a provider without a candidate, other than yours: start one judge pane of it like a member, with [JUDGE.md](JUDGE.md). It scores them all, and its order decides.
3. You can reach another provider: its judge scores all but those of its provider, and you score all but those of yours, in writing, before you read its file. The candidates that both scored tie the scales together. When the first two places stay open, a judge of a provider that wrote neither compares only those two. Without one, show both to the owner.

When a candidate has no eligible scorer, or two scorers share no candidate, give no order: tell the owner why, and ask which one becomes the base.

Score the candidates that fall to you criterion by criterion, and check the claims that decide the order at their source. A false claim lowers the score. Of two equals, take the one easier to change later.

## 5. Merge

- `base`: take the chosen base whole. Walk through each other candidate for the one or two parts that make the base better, and work them in by hand. When the candidates share no common shape, ask the owner which direction to follow.
- `shared`: a table of what they share, with the ids behind each row, then each unique idea with its id. Merge only identical ideas.
- `accept`: write the merged text, then hold the vote of [CANDIDATE.md](CANDIDATE.md) once. An item goes in only with a yes from each member in `FRAME.md`. An item with a "no" goes to the options not taken, with the count and the text that the "no" would accept. Items with a missing vote go to the owner as open.

When the owner names a pane that compiles, it does this step from your scores and files, and you check its text.

A **second round** has two causes only: a new fact that can change the answer, or the vote. It gets an `r2/` folder, new panes, and a task that names the fact or the merged text.

Then test the merged result: open the source of each fact that it stands on, and run what can run. Work in a problem that a candidate had seen; for `accept`, only an approved change. Any other problem stays open in the result.

## 6. Report

Write `<arena>/RESULT.md` from the template in [STATE.md](STATE.md). For a second opinion its first line says **better found** or **confirmed**: confirmed when the present approach is the base or all candidates reach it, also when it gained parts.

The chat gets the short answer. A page or ticket only when the owner asks.

Put all decisions of the owner, with the open points of the members, in one place: chat questions, one Walkr session or one page.

A build is a new task; its review is a council.

## After a handoff

Update `STATE.md` after each step. A successor reads `FRAME.md` and `STATE.md`, collects the open panes, and continues at the first line not done.
