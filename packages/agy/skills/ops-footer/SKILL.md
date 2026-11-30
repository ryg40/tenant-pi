---
name: ops-footer
description: Print the ops-footer report of the agy status line, with every value that the status line hides, or the help table of the subcommands. Use when the user types /ops-footer or asks for the footer report.
---

# The command `/ops-footer` in `agy`

The arguments are the text that the user typed after `/ops-footer`. The first word is the subcommand. With no word, the subcommand is `report`.

1. Run the script of this skill with `run_command` and `BypassSandbox` set to true. Write it as one plain command: `node <home>/.gemini/config/skills/ops-footer/scripts/ops-footer.mjs <subcommand>`. Put your real home folder in place of `<home>`. Use no shell variable and chain no other command. Run it in the workspace folder of this session: the report takes the session lines from the last status line in that folder.
2. Print the output of the script exactly as it is. Add nothing before or after it.

The script prints text only and changes no file. Each subcommand other than `report` prints the help table, which says what the subcommand means in `agy`.
