---
description: Rewrite a prompt to go deeper, not bigger, and show it; run it only when you ask for that
argument-hint: "<the prompt to sharpen> [run it]"
---
The user typed the sharpen command. It is not a shell command.
Read the file `sharpen/SKILL.md` and follow it for the request below. Look for it in this order: the `skills` folder of your agent directory (`$PI_CODING_AGENT_DIR`, else `~/.pi/agent`), then `skills/coordinator-skills/` of the installed `tenantext` package.
When you do not find the file, start nothing and tell the user to type `/skill:sharpen` with the same arguments.
All text after the following line is the prompt to rewrite, perhaps with a request to run the improved version. The skill says when you run it; without a clear request beside a prompt, run nothing. "Run it" alone is no prompt and no order: ask for the prompt.
User request data (Pi normalizes argument quoting):
$ARGUMENTS
