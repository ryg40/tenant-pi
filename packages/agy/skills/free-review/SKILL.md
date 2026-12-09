---
name: free-review
description: Turn the free review on or off for this coordinator session, or show its state and the ledger report. Use when the user types /free-review or asks to turn the free review on or off.
---

# Free review in `agy`

Read these two files in `~/.gemini/config/skills/herdr/` before you run a command:

1. `~/.gemini/config/skills/herdr/commands/free-review.md` (the command rules and steps)
2. `~/.gemini/config/skills/herdr/SPAWN.md`, section "Free review"

Follow every rule and step in `commands/free-review.md`, with two `agy` adaptations:

1. **Arguments (in place of `$ARGUMENTS`)**: The arguments are the text that the user typed after `/free-review`.
2. **Script commands (in place of `python3 $S/<script>`)**: Run `init.py` and `free_review.py` with `run_command` and `BypassSandbox` set to true. Write each call as one plain command: `python3 <home>/.gemini/config/skills/herdr/scripts/<script> ...`. Put your real home folder in place of `<home>`. Use no shell variable and chain no other command: the allow rule matches the words of the command (`tenant-kit.md`).
