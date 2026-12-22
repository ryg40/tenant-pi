---
description: The goal of the space that a coordinator handoff carried to this pane - status, pause, resume, clear
argument-hint: "[status|pause|resume|clear]"
disable-model-invocation: true
---

Carried goal: $ARGUMENTS

The UserPromptSubmit hook of the kit handles this command, and only a line that the owner typed. You see this text in two cases:

- After `resume`: the hook set the goal of the space active again. Reply with one line that says so. At the end of this turn, the Stop hook of the kit gives you the goal.
- Else the hook did not run, for example outside a coordinator terminal of the Herdr app. Reply with one line: nothing changed. Do not change the goal record yourself.
