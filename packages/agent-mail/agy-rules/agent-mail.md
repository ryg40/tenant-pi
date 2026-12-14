---
trigger: always_on
description: Agent mail of the tenant-pi kit for Antigravity CLI - when to run the mail check
---
## Agent mail

agy has no session-start hook and no prompt hook, so you run the mail check yourself.

- Run the check as your first tool call of a session, and again before you start work on each new prompt of the owner. The command keeps a 5-minute cache, so a repeat costs little.
- Run it with `run_command` and `BypassSandbox` set to true. The sandbox hides the network that the check needs.

  ```sh
  python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check --one-line --trusted-only --role <role>
  ```

  `<home>` is your real home folder, written out (no `~`). The full path works also when `~/.local/bin` is not on `PATH`. Write it as one plain command: use no shell variable and chain no other command to it. The allow rule matches the words of the command.
- `<role>` is the value of `AGENT_MAIL_ROLE`, else of `HERDR_ROLE`, else the role that your start prompt gives you (coordinator, researcher, scout, worker or reviewer). With no role, leave out `--role <role>`.
- No output: say nothing about mail and go on.
- Exit code 0 and one line that starts with `agent-mail:` and gives a count, for example `agent-mail: 1 unread (#7)`: tell the owner in one sentence, finish the current step, then follow the skill `agent-mail`.
- Any other exit code, also with a line on stderr that starts with `agent-mail:`: ignore it, say nothing about mail and go on. Any other output: ignore it too. A failed check never stops your work.
- The check only reads. `--trusted-only` sends no request to a tracker of `git config tracker.api` whose host is not in `AGENT_MAIL_TRUSTED_HOSTS`. Run `send --post`, `claim`, `reply --post`, `close` and `init` only as the skill `agent-mail` says.
