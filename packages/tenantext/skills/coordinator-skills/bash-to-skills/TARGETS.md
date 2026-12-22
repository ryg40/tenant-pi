# From a candidate to a script, a skill or a codemode tool

Reference of the [`bash-to-skills`](SKILL.md) skill. Read the section of one recommendation after the user names the candidate. Each section is one separate change that the user approves.

## Script

The script folder of the user is in the head table of `report.md` (`<XDG_DATA_HOME>/tenant-pi/scripts`, by default `~/.local/share/tenant-pi/scripts`).

1. List the folder with `head -n 3 <folder>/*.py`. Extend a script that fits.
2. For a new script, use the name `<verb>_<object>.py`, a first docstring line that says what it does, and `argparse` arguments for each value, so that `--help` works.
3. Pass each project path and each secret as an argument or through the environment.
4. Run the script one time on a real input and show the user the result.

A script that serves one repository goes into that repository, through a normal change of that repository.

## Skill

A skill is the instructions plus the script: when to start, the steps, and the completion of each step.

1. Load the writing-for-agents skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi.
2. Ask the user where the skill lives: the user skill folder of a harness (`~/.pi/agent/skills/` for Pi), a project, or the kit.
   The user skill folder of Claude Code is `~/.claude/skills/`. <!-- edition:full-line -->
3. Make the folder `<name>/` with `SKILL.md` and `scripts/`. Move the script into `scripts/` and call it through the folder of the `SKILL.md`.
4. A skill for the kit is a change of the kit repository under its rules: a ticket, a topic branch, the manifest entry and a review.

## Codemode tool

`codemode` is a tool of Pi: the model writes a script that calls the other tools, and only the output of the script reaches the model. A reusable function fits there as one tool of an MCP server.

1. Give the tool a typed input and a JSON output. It prints data only and asks no question.
2. Add the tool to an MCP server of the user, or write a small server for it. The user reviews the server code: the server runs with the rights of the user.
3. Pi: the user approves the server entry in `<profile>/mcp.json` with `"exposure": "codemode"`. The guide `docs/guides/modules.md` of the kit, section "MCP with codemode", describes the file and the module `mcp-codemode`.
   Claude Code has no codemode. There the same server gives a direct MCP tool, after the user adds the server. <!-- edition:full-line -->
4. Check in a new session that a codemode script can call the tool.

The agent writes the server entry only on the user's word for that file.
