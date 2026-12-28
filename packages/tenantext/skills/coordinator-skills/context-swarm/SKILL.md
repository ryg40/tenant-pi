---
name: context-swarm
description: 'Use for /context-swarm, "context swarm", "contex-swarm" or "use haiku5.5xhigh context-swarm to find X, then a worker to fix it". Gather facts from code, session files or the web in read-only Herdr panes. For a review of maps and tickets use /context-swarm-review instead.'
---

# Context swarm

Each **slice** is one source or one question for one Herdr pane.

Load the herdr skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi.
In `agy`, read its SKILL.md too. <!-- edition:full-line -->
Use section B and the sections it names in `SPAWN.md`.

## Swarm grant

**Coordinator.** For a swarm the owner gives another agent, plan no slices. Separate swarm and agent inputs (section 1). "A swarm" means one; "whenever" means standing. Use section 2 to ask once for any missing or unclear values. Offer limits instead of slices. Wait for all four values. Write this in the task file before starting the agent:

```markdown
## Swarm grant
Model: <model, with harness and account if named>
Level: <level>
Maximum panes per swarm: <count>
Scope: <one swarm | standing for this task>
Owner: <exact words including any answer>
Swarm folder: <absolute path>
Load the context-swarm skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi.
```

A grant for an `agy` pane adds the line `In agy, read its SKILL.md too.` to the template. <!-- edition:full-line -->

Give the task a new result file: `--result` (`result_file` in Pi). The task ends only when the file exists. Until then, watch again and close nothing.

After the task, check the pane ids from each swarm `PLAN.md` with `panes.py`. Use `close.py` only for finished panes still open. Leave waiting panes open and show their questions to the owner.

**Task session.** Read the grant in your task. Open no dialog. A single grant ends with the first swarm. If the grant is missing, incomplete or too small, start nothing. Make no folder or digest. Give only the subject and proposed slices in your result. Otherwise use sections 1 and 3 to 5 with the granted inputs. Count additions against the maximum. Give no gather pane a grant. In your result, name each open pane with its id and any question. Start no next step.

## 1. Plan the slices

1. Read the request as free text. Accept close spellings of "context swarm". Separate the gather request from any agent that runs it and any next step. Take the subject, window, sources, web tools, count, model and thinking level from the gather request only. Keep any harness and account the owner names.
2. Read model names by "Model table" in `SPAWN.md`. Pass a table name whole, including its level, for example `haiku5.5xhigh` or `haiku5.5 xhigh`. A level in a name or a model slug counts as given. With no harness named, take it from the model table row or, for other models, from herdr section B. Never guess a model. As coordinator, take unclear words to section 2.
3. As coordinator, use the requested count or propose 3 to 6 slices. In a task session, plan only the slices you need within the grant.
4. Give each slice a short unique id, a name, its sources and the points to record. Split by source type. A `scout` reads local sources, including code and session files. A `researcher` reads web sources. Ignore role words like "workers" for the swarm. Put each web tool the owner names in every web brief.

## 2. Settle the plan

With a clear request that gives model, level and count, skip the dialog. Name the plan in the first report.

Otherwise ask **one question** before any launch. Keep all given inputs, including harness and account. For a missing model:

- With `pi` named, recommend its scout model from the role models in force, else `models.json`. If neither names one, show the plan and ask for the missing inputs in plain text instead of offering choices.
- With `agy` named, do the same as for `pi`. <!-- edition:full-line -->
- Otherwise recommend Haiku 5.5. Use the matching table name when present, else `claude-haiku-5-5`.

For a model without a level, propose `xhigh` if supported, else a supported level.

Use `ask_user_question` in Pi.
Use `AskUserQuestion` in Claude Code and `ask_question` in `agy`. <!-- edition:full-line -->
Without a working question tool, print the same plan and choices and wait for the owner's words.

Ask "Which plan should I start?" Give the subject, count, model, level and each slice name with its role in the question. Flag any unclear word. Show the exact choice that would replace it. Give these choices:

1. **Start as planned (Recommended)**: the proposed plan.
2. **Smaller**: give the count and name each slice with its role. Combine related questions or narrow the scope.
3. **Larger**: give the count and name each slice with its role. Split a broad question.

Use the free text field for changes to a slice, model, level or count. Apply the edits to the proposed plan and keep the rest. Reconcile the slice list with the new count. Start nothing on a deferred, absent or unclear answer. Proceed only with a complete plan the owner chose.

## 3. Start the panes

1. Make a fresh `<session folder>/swarm-<slug>/`. Use a new suffix for a repeat. Use the project session folder, else a private local folder outside tracked files that all panes can reach. For a single grant, use its `Swarm folder` path. For a standing grant, make each folder below it. Make `context/` and one `scratch/<id>/` per slice. Leave each result path absent.
2. Write `PLAN.md` there with the subject, window, forbidden actions, launch choices, count and next step. Include the full slice list from section 1. Copy [BRIEF.md](BRIEF.md) there. Append one section per id with the question, sources, tools and points for that pane only. Include no secret.
3. Write `task-<id>.md` for each slice with this line, using absolute paths:

   `Read <swarm>/BRIEF.md and do slice <id> only. Plan: <swarm>/PLAN.md. Result file: <swarm>/context/<id>.md. Scratch folder: <swarm>/scratch/<id>/.`

4. If a launch differs from the role models in force, pass the owner's words choosing it as `--owner-word` (`owner_word` in Pi). Include the dialog answer when relevant. Never override a role model without those words. Check each distinct launch with `spawn.py --dry-run`. Require success with no quota warning. The output must show the planned model ID and level (`thinking`).
   For `agy`, the slug shows the level. <!-- edition:full-line -->
   Otherwise refuse the launch, skip its panes and record the gaps (section 4).
5. Set one deadline in `PLAN.md`: 40 minutes from the first launch. Start all remaining slices in one turn, one Herdr pane per slice. Use the planned role, model and level. Choose a trusted working directory with access to the swarm folder.
   For `agy` panes, pass `-- --add-dir <swarm>` (in Pi, `extra_args: ["--add-dir", "<swarm>"]`). <!-- edition:full-line -->
   Limit each wait (`--timeout` or `timeout_seconds`) to the seconds left, allowing for launch time.
   - Claude Code and `agy`: one background `delegate.py` call per slice. Give the task as `--task` and the context file as `--result`. <!-- edition:full-line -->
   - Pi: one `herdr_spawn` call per slice. Give the task as `prompt_file` and the context file as `result_file`.
6. Record each pane name and id against its slice in `PLAN.md`. Report the plan, panes and launch gaps. Use only Herdr panes, never the Agent tool.

For a slice the owner adds mid-run, update the plan, count and brief. Make its scratch folder. Repeat steps 3 to 6 for it with the same model, level and deadline.

## 4. Collect the files

Use the background results and notifications of the herdr skill.

- For each result, read the context file, not just the reply. Check the slice id, first line (`DONE` or `PARTIAL: <reason>`), facts and gaps. Record the status in `PLAN.md`. The session running the swarm closes each finished pane after reading its file. Use the close command of the result.
- Record each reported gap and each failure in `PLAN.md` with its cause. This includes no quota, a refused launch, an invalid or missing file and each `PARTIAL`. Keep the usable facts. No second try, model change or account switch.
- As coordinator, show a waiting pane's question to the owner at once. In a task session, tell your coordinator at once with one `hc send <address> "<pane name> waits on a question"`. Omit the question text because the shell can run parts of it. The coordinator reads the question in the pane. Without `hc` or the address, name the pane and its question in your result. The owner answers in the waiting pane or through the coordinator. Answer nothing yourself. Continue your watch. Count the wait as a gap only if no file arrives by the deadline.
- A launch that stops at a startup question has not sent the task. After the answer, send the task once as the tool output directs. At a later question, send no prompt. After the answer or an early timeout, watch the same pane for the time left. Stop waiting when every slice has a result or a gap, or at the deadline. At the deadline, read any remaining result files. Leave a blocked pane or a pane without a file open. Record its name and the cause of the gap.

## 5. Check and report

Account for every id in `PLAN.md`, including additions. Open the sources of each key fact and every claim or count you use. Check the cited line or repeat the read-only check. Write `DIGEST.md` in the swarm folder, even if no pane started:

- **What is known**: the facts the report or next step uses. Give the context file id and supporting source for each. Leave other facts in the context files.
- **Counts**: checked totals for the subject, the number of planned slices and the totals by status. Count a shared fact once.
- **Gaps**: each gap and its cause, including each partial or missing pane by id and each pane left open.
- **Could not check**: each claim with missing, inaccessible or conflicting evidence, or a citation that does not support it. Give the id and reason. Keep it out of the known facts and totals.

Report in 5 to 10 lines in chat, or in your result for a task session. Include the findings, counts, gaps, unchecked claims and paths to the digest and context files. Give one `Decide` row per gap another pass can close: start one named follow-up slice or leave the gap. Start none without the owner's choice. Where `dummies` applies, use the form of `../dummies/REPORT.md` (`Owner decides` in compact form).

**Coordinator only.** If the digest has no known fact that the requested next step needs, stop. Report the cause and ask. Otherwise start that step after the report without asking again. Put the absolute path of `DIGEST.md` and each available context file in its task. Name unchecked claims as such in the handoff. Follow `herdr` for a worker, `council` for a review, `arena` when several models each answer a question, `grilling` for questions or `artifactr` for a page. Keep the approval rules of that step.
