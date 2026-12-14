---
name: bash-mode
description: Turn bash-mode on or off for this agy conversation, or show its state. With bash-mode on, the kit hook denies the built-in file, search and web tools and lets read_file read only images. Use when the user types /bash-mode.
---

# The command `/bash-mode` in `agy`

The arguments are the text that the user typed after `/bash-mode`. The first word is the subcommand: `status`, `on`, `off` or `help`. With no word, the subcommand is `status`.

1. Run the script of this skill with `run_command` and `BypassSandbox` set to true. Write it as one plain command: `node <home>/.gemini/config/skills/bash-mode/scripts/bash-mode.mjs <subcommand>`. Put your real home folder in place of `<home>`. Use no shell variable and chain no other command.
2. Print the output of the script exactly as it is. Add nothing before or after it.

While bash-mode is on, do each file and search step with `run_command`. A denied tool call is the switch at work: take the same step with `run_command`. Only the user runs `/bash-mode off`.
