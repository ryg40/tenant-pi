---
name: spawn_agent
description: Start a new Herdr agent pane from harness, role, model and thinking level. Use when the user types /spawn_agent or asks for a new Herdr agent pane.
---

# Start a Herdr agent in `agy`

Read these three files in `~/.gemini/config/skills/herdr/` before you start a pane:

1. `~/.gemini/config/skills/herdr/commands/spawn_agent.md` (the command rules and steps)
2. `~/.gemini/config/skills/herdr/SKILL.md` (use function B, or function A when the pane already exists)
3. `~/.gemini/config/skills/herdr/SPAWN.md`, only the sections that function B of `SKILL.md` names for a launch, each by its line range

Follow every rule and step in `commands/spawn_agent.md`, with three `agy` adaptations:

1. **Arguments (in place of `$ARGUMENTS`)**: The arguments are the text that the user typed after `/spawn_agent`.
2. **Script commands (in place of `python3 $S/<script>` and Pi `herdr_spawn`)**: `agy` has no `herdr_spawn` tool, so use the `spawn.py` and `ask.py --file` path. Run each Herdr script (`panes.py`, `spawn.py`, `ask.py`, `close.py`) with `run_command` and `BypassSandbox` set to true. Write each call as one plain command: `python3 <home>/.gemini/config/skills/herdr/scripts/<script> ...`. Put your real home folder in place of `<home>`. Use no shell variable and chain no other command: the allow rule matches the words of the command (`tenant-kit.md`).
3. **Background wait**: `ask.py` waits for the reply of the new pane. Give it `--timeout`, and start it as a background command when the wait passes your command limit (`tenant-kit.md`). Do not poll the pane with `hc`.
