---
name: plain
description: Show the state of the plain language rules of tenantext in agy, print the rules, or give the steps that switch them on or off. Use when the user types /plain.
---

# The command `/plain` in `agy`

The arguments are the text that the user typed after `/plain`. The first word is the subcommand: `status`, `on`, `off`, `rules` or `help`. With no word, the subcommand is `status`.

1. Run the script of this skill with `run_command` and `BypassSandbox` set to true. Write it as one plain command: `node <home>/.gemini/config/skills/plain/scripts/plain.mjs <subcommand>`. Put your real home folder in place of `<home>`. Use no shell variable and chain no other command.
2. Print the output of the script exactly as it is. Add nothing before or after it.

The script prints text only and changes no file. For `on` and `off` it prints the manual steps for the user.
