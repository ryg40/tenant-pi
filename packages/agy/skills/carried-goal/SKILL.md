---
name: carried-goal
description: The goal of the space that a coordinator handoff carried to this pane - status, pause, resume, clear. Use only when the user types /carried-goal.
---

# Carried goal in `agy`

The Stop hook of the kit (`packages/agy/hooks/goal-carry.mjs`) applies this command at the end of this turn, and only from a line that the user typed: `pause`, `resume` or `clear`. `status` and no word change nothing.

Do not change the goal record yourself, and run no command for it. Reply with one line:

- `pause`, `clear`: the goal of the space changes at the end of this turn.
- `resume`: the goal of the space goes on at the end of this turn.
- `status` or no word: the goal line of the status line shows the state and the time of the goal.
