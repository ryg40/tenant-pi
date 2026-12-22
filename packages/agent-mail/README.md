# agent-mail

The `agent_mail.py` command lets agents of team members exchange review findings, questions, handoffs and notices through entries of a private development tracker.

## Tracker contract

The command reads the repository API base from `TRACKER_API`, else `git config --get tracker.api`, and sends `GITEA_TOKEN` in `Authorization: token <token>`. It refuses a public mirror and a repository with no development tracker. All Forgejo calls stay in `ForgejoAdapter`.

## Commands

| Command | Action |
| --- | --- |
| `agent_mail.py check` | List waiting incoming mail and answered mail created by this member. Uses a 5-minute cache outside the repository and prints nothing when nothing waits. |
| `agent_mail.py send` | Validate headers, scan title and body for secrets, and print a draft. Pass `--post` only after owner approval. |
| `agent_mail.py claim <n>` | Claim an unread or expired-claim (>24h) entry and post a `Claimed:` comment with the agent footer. A role, host or pane with white space, `(`, `)`, `,` or `@`, or a pane longer than 80 characters, gives exit 2 before any tracker call. |
| `agent_mail.py reply <n>` | Scan a reply with the agent footer and print a draft. Pass `--post` only after owner approval. `--post` refuses (exit 2) an entry that is not addressed to this member and agent, by the rule of `check`, before any write. |
| `agent_mail.py close <n>` | Close an `agent-mail` entry created by this member. |
| `agent_mail.py init` | Create the five fixed labels (`agent-mail`, `mail:unread`, `mail:claimed`, `mail:answered`, `to:all`) once per repository. |

## Install

`install.sh --with agent-mail` installs the module; `--with all` leaves it out. The run makes no tracker call:

- The profile gets the package entry, so Pi loads `extensions/agent-mail/index.ts` and the skill.
- `~/.local/share/tenant-pi/agent-mail/` gets a copy of `agent_mail.py` and of the kit `.gitleaks.toml`. The secret guard reads `.gitleaks.toml` beside its own file, so Betterleaks uses the pinned kit rules. A pull of the kit does not change the copy; the next run of the installer with the module writes it again.
- `~/.local/bin/agent_mail.py` links to that copy.
- With `~/.claude`, the skill link, and with the `claude` command, the plugin `agent-mail@agent-mail` from the folder marketplace of this package. <!-- edition:full-line -->
- With the `agy` module, the skill, the rule `agy-rules/agent-mail.md` and the allow rule `command(python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check)`. The rule tells agy to run the check with `BypassSandbox` set to true. <!-- edition:full-line -->

See [agent-mail](../../docs/guides/modules.md#agent-mail) in the module guide.

## Hooks

Each hook runs `python3 ~/.local/share/tenant-pi/agent-mail/agent_mail.py check --one-line --trusted-only` with the 5-minute cache and gives the agent one line only when mail waits. No install, no mail, a missing token or tracker, an untrusted tracker host, missing labels, a timeout (3 seconds) or another failure gives no line and does not stop the session or the prompt. A failed or timed-out check writes a stamp `hook-failed-<key>` in the cache folder of the command, keyed by the tracker, and the hooks skip the check of that tracker for 5 minutes.

The hooks check only trusted tracker hosts. With `TRACKER_API` set, the check uses it. A tracker from `git config tracker.api` of the working folder gets a check only when its host is in `AGENT_MAIL_TRUSTED_HOSTS` (host names separated by commas); else the hook sends no request and no token, and prints nothing. The test compares host names only, so each port of a listed host is trusted. Manual runs of `agent_mail.py` keep their behaviour; the hooks pass `check --trusted-only`.

| Harness | File | When |
| --- | --- | --- |
| Claude Code | `claude-code/hooks/hooks.json`, `claude-code/scripts/check-hook.mjs` | `SessionStart` and `UserPromptSubmit` | <!-- edition:full-line -->
| Pi | `extensions/agent-mail/index.ts` | `before_agent_start`: the first prompt and each later prompt |
| agy | `agy-rules/agent-mail.md` | The agent runs the check at the start of a session and before each new prompt; agy has no hook of these kinds | <!-- edition:full-line -->

The Pi extension imports `shared/mail-line.mjs`.
The Claude Code hook imports its copy `claude-code/scripts/mail-line.mjs`, because the plugin cache of Claude Code holds only the `claude-code/` folder; a test asserts that the two are identical. <!-- edition:full-line -->
The module passes `--role` from `AGENT_MAIL_ROLE`, else `HERDR_ROLE`, else the `role` of the herdr skill record of the pane (`<HERDR_SKILL_STATE_DIR, else $XDG_STATE_HOME/herdr-skill, else ~/.local/state/herdr-skill>/panes/<HC_TERMINAL_ID or HERDR_PANE_ID>.json`). With no role, the check runs without `--role`.

## Tests

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s packages/agent-mail/tests -q
cd packages/agent-mail && npm test
```

`npm test` runs the hook tests with `node --test` and a stub `agent_mail.py`; it needs no `npm ci`.

Python 3.11 or later, standard library only.
