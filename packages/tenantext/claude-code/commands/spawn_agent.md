---
description: Start a new Herdr agent pane from harness, role, model and thinking level
argument-hint: "[harness] [coordinator|researcher|scout|worker|reviewer] [model] [thinking] <task>"
---

Start a new Herdr agent for: $ARGUMENTS

Load the herdr skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi. Use function B. In `SPAWN.md` in the skill directory, read the sections that function B names for a launch.

1. Take harness, role, model and thinking level from the arguments.
   The harness is `pi`, `claude` or `agy`. `claude1`, `claude2` or `claude3` in place of `claude` is the optional account of the claude harness: give `--harness claude --account 1`, `2` or `3`. <!-- edition:full-line -->
   Pass the model and the thinking level as I give them. If I give no model or no thinking level and I chose role models for this role, use those inputs: a role models line of mine that starts with `[Herdr app Start]` or `[Herdr app Role models]`, or the section "Role models of the owner" of the handoff file that started this session (herdr skill, section B). With no model from me and none from my role models, leave it out only when the local models file names one for the role and the harness; else ask me for it, because `spawn.py` starts no `pi` pane without a model.
   It starts no `claude` pane without a model either. An `agy` pane without a model starts with the default model of `agy`. <!-- edition:full-line -->
   With no thinking level from me and none from my role models, leave it out. Ask me only if two roles fit the task.
2. If the request names a pane that exists already, do not start a pane. Use function A of the skill.
3. Run `spawn.py` with `--dry-run` first and tell me the resolved harness, role, model and thinking level in one line.
4. In Pi with the `herdr_spawn` tool, start a task session and send the task with one `herdr_spawn` call. Do not wait: the reply arrives as a `<herdr-task-notification>` message. For a coordinator, or without the tool, run `spawn.py` without `--dry-run`, then send the task with `ask.py --file`. Report the result, the model used, and the blockers.
5. Close task panes with `close.py` unless I ask you to leave them open. After a notification of `herdr_spawn`, run its `close:` line. Never close a coordinator or an interactive session.

The tab, the pane position and the name follow `LAYOUT.md` in the skill directory. `spawn.py` applies them.

<!-- edition:full -->
## For an agy pane

An `agy` pane (the Antigravity CLI) that `spawn.py` or `herdr_spawn` starts gets its role prompt (and, for a task session, its result format) through a role-specific first message, as the other harnesses do. `herdr-role-set` tries to deliver the same first message; check `first_message` in its launch line before a task goes to the pane. Write its task in the same form, and send it with `herdr_spawn` or `ask.py --file`. `agy` asks a folder trust question in a folder that it does not know, so start it from a trusted folder and give the work folder with `--add-dir`. An `agy` worker that edits a worktree outside `--cwd` needs `-- --add-dir <worktree>`. `SPAWN.md`, section "The agy harness", gives the start, the model and effort rules and the reply reader.
<!-- /edition:full -->
