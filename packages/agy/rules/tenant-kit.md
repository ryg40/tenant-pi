---
trigger: always_on
description: Rules of the tenant-pi kit for Antigravity CLI - the terms line, the skill folders, the sandbox use of the kit scripts and coordinator rules
---
## Terms of the Antigravity service

- Do not copy, print or reuse the Antigravity login (the files under `~/.gemini/` that hold the login) in another program, harness or proxy.

## Kit skills

- The skills of the tenant-pi kit are in the skills folder `~/.gemini/config/skills/`. Read the `SKILL.md` of a skill before you use it.
- More skills of this host are in `~/.agents/skills/`.

## Kit scripts and the terminal sandbox

- The scripts of the herdr skill that control panes check that they descend from the terminal of this pane. The terminal sandbox hides that process, so inside the sandbox these scripts stop.
- Run each script of the herdr skill with `BypassSandbox` set to true. Write it as one plain command with the interpreter and the absolute path of the script: `python3 <absolute path>/<script>`, for example `python3 ~/.gemini/config/skills/herdr/scripts/<script>` with your real home folder in place of `~`. Use no shell variable for the path and chain no other command to it: the allow rule matches the words of the command.
- Run `page.py` of the dummies skill the same way. It writes the log into the main checkout and the shared Git directory, which the sandbox hides or mounts read-only. It needs no network.
- Run `okknow read`, `okknow ls` and `okknow search` the same way. They read settings that the sandbox hides, and they need the network. The kit adds no rule for another `okknow` command, so the normal approval applies.
- Run `heliumpublic` the same way when the `heliumpublic` skill is installed. The five allowed command prefixes (`tab`, `get`, `snapshot`, `screenshot`, `open`) run with no question; each other subcommand asks the user first. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file. It reads user config and an SSH key that the sandbox hides, and it connects over SSH.
- Run the state check of the dummies skill the same way, with the word `status`: `python3 <absolute path>/state.py status`. The sandbox hides the kit clone when the workspace is another repository. The allow rule holds the word `status`, so `state.py on`, `off`, `log` and `format` keep the normal approval: they change the state file.
- Run `confluence-kit` with `BypassSandbox` set to true when the `confluence` skill is installed: it needs the network, and the config of confluence-cli is in `~/.config`. The kit adds no allow rule for it, so each `confluence-kit` command asks the user first.
- Start a task pane that has a task file and a result file with one background call of `delegate.py` (rule 4 of the coordinator role). It starts the pane, sends the task one time and waits for the result file.
- For a pane that exists, `ask.py` waits for the reply. Give it `--timeout`, and start it as a background command when the wait is longer than your command limit. To wait with no prompt, run `ask.py <pane-id> --wait-only --timeout <s>` as one background command. Do not poll the pane with `hc`.
- The sandbox mounts `.git` read-only, also for a worktree. It hides the other repositories of the host, the Docker socket and the host name (`hostname` prints `sandbox`). Run these commands with `BypassSandbox` set to true at the first attempt: a git command that writes (`worktree add`, `submodule update`, `checkout`, `merge`, `add`, `commit`), a command or a script of another repository (`git -C <other repository>`, a deploy script), `docker`, `hostname`, `gh api`, `npm ci`, and a test that uses Docker or the network. The normal review applies to each one.
- Each other command follows the normal sandbox and approval rules.

## Coordinator work in agy

- A long command (a build, a download, a deploy, a benchmark, a long `ssh` job) goes to a worker pane. When `run_command` moves a command to a background task (except the wait and handoff scripts of the herdr skill), that task belongs to your pane, and it ends when your pane closes at a handoff. Before a handoff, check that no other background task of your pane still runs.
- For a lookup that needs more than about five file reads, start a scout pane with `delegate.py`, not an agy subagent.
- While the free review is on (`/free-review`), each review run except a council also starts the free reviewer: after the `delegate.py` call of the main reviewer, start one more background call of `free_review.py run` (rule 16 of the coordinator role). Run it as one plain command with `BypassSandbox` set to true.
- A coordinator puts its scratch scripts into its session folder in `.local/`, where a later coordinator of another harness finds them.
- A test that fails with no change of the code is not run again unchanged. Run `uptime` first: at a load above the count of the processors, wait or report the load.
- Give `page.py add` the session data: `--harness agy --model <slug of agy models> --session <id>`. Without a model, the entry says "Model: unknown". Without a session identifier from `--session`, `ANTIGRAVITY_CONVERSATION_ID` or the pane record, `add` stops with exit 2.
