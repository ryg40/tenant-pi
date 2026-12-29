# Claude accounts

`claude-account` keeps the logins of up to three Claude subscription accounts and switches the live login of Claude Code between them. The Claude quota meters then show one row for each logged-in account.

Claude Code keeps one login per config folder, `~/.claude` (or `CLAUDE_CONFIG_DIR`). The command swaps only that login. By default, all accounts share one set of memory, settings, plugins, skills and sessions.

## Store

| Path | Content |
| --- | --- |
| `${XDG_STATE_HOME:-~/.local/state}/claude-accounts/` | The store, mode `0700` |
| `<store>/1/`, `<store>/2/`, `<store>/3/` | One minimal Claude config folder per slot, mode `0700`: `.claude.json` holds `oauthAccount`. The Keychain or `.credentials.json` holds `claudeAiOauth`. Files are mode `0600` |
| `<store>/<slot>/.credentials.json.prev` | For file logins: the slot credential file before the last write that replaced its login with another refresh token, mode `0600`. One generation |
| `<store>/state.json` | `active` (the slot of the last `adopt` or `use`) and `switchedAt` (epoch milliseconds) |
| `<store>/pending.json` | During a change only: the command, slot, previous account ID, intended account, write state and hashes of the logins. Mode `0600` |

A slot folder works as `CLAUDE_CONFIG_DIR`, so `CLAUDE_CONFIG_DIR=<slot folder> claude auth status` works in it. The `claude` program can write more files into a slot folder. The command reads only the two objects.

The store exists when `state.json` names a slot. Without it, every meter works as with one login.

### macOS Keychain

Use the normal macOS home folder and set `USER` to your short user name. A different `HOME` does not isolate Claude Code from the Keychain. The kit refuses to start Claude Code or change logins there. Read-only checks there see only files.

| Config folder | Keychain service |
| --- | --- |
| Default, with `CLAUDE_CONFIG_DIR` unset | `Claude Code-credentials` |
| Explicit `CLAUDE_CONFIG_DIR`, including each slot | `Claude Code-credentials-<id>` |
| Previous login of a Keychain slot | `Claude Code-credentials-<id>.prev` |

The account name is `USER`, not the Claude email. The ID is the first eight hexadecimal digits of SHA-256 of the directory string in Unicode normal form C. Even a trailing slash changes it. Keep the same path and spelling.

Only a missing item permits a file login. An existing file login stays in the file until Claude Code writes a Keychain item. New slots use the Keychain. If both exist, the Keychain wins. A locked, unreadable or invalid item stops the command. Unlock the Keychain or grant access in your Mac session before retrying.

The kit passes a quoted, ASCII-only JSON string to `security -i` on standard input. Each complete line must fit in 4,095 bytes, including the command, escapes and newline. A 3,809-byte test object fit. Quotes, backslashes and Unicode escapes reduce the available space. The command checks every planned line before the first account write. A size refusal names the item and the line size. Check for large `mcpOAuth` entries. Reduce the item in Claude Code before trying another switch. The kit never passes the login as a process argument.

Warning: Turn off `NODE_DEBUG` tracing of child processes. It can print standard input.

Warning: Close all Claude Code sessions before `adopt`, `login` or `use`. A running session can renew the old login or write it back.

## Commands

Use [`tenant-pi account`](accounts.md) to change the live login and Herdr Role models together. With `--sync` at the end, it also does so [on each connected machine](accounts.md#run-the-command-on-each-connected-machine). The separate commands below do not change the model table and have no `--sync`.

Install the account command links from the kit root:

```sh
node packages/tenantext/claude-code/install-launcher.mjs --account
```

This links `claude-account` and `codex-account` in `~/.local/bin`. The installer checks both names before it creates either link. It keeps unrelated entries and reports a conflict.

| Command | Effect |
| --- | --- |
| `claude-account adopt <slot>` | Save the live login into the slot and mark it active. Use it for the account that is logged in now |
| `claude-account login <slot>` | Run `claude auth login` in an empty private folder. Complete the browser step. If the slot is live when sign-in finishes, the command saves the current live login in the slot first. Then it writes the new login to the live account and the slot, in that order |
| `claude-account use <slot>` | Save the live login back to its slot, because Claude Code can have renewed it. Then select the slot and enable its meter, even if the slot was already live |
| `claude-account activate <slot>` | Enable the meter without changing any login |
| `claude-account deactivate <slot>` | Hide the meter and stop its quota polls without changing any login |
| `claude-account status` | Show the slots, the active slot, the plan, the token state, and the not-shared entries (real files or folders that also exist in `~/.claude`) of every slot except the live slot. A session that runs with `CLAUDE_CONFIG_DIR` set to a slot folder also lists that slot. It shows no token or file content. `--email` also shows the account email |
| `claude-account help` | Show the help |

`use` changes `claudeAiOauth` in the live credentials and `oauthAccount` in the live `.claude.json`. It keeps every other key, for example `mcpOAuth`. Each file write goes to a temp file in the same folder and then a rename, with mode `0600`. Claude Code keeps `.claude.json` in the home folder, or in `CLAUDE_CONFIG_DIR` when that is set.

The kit uses `flock` or Python 3. Only one account change can hold the home folder lock. Launchers and `status` wait up to five seconds for the store lock. A change takes that lock during the writes, not during browser sign-in. The system releases both locks if the command stops.

Claude Code does not take these locks. The kit reads the login again before replacement. It stops if the login changed and keeps other keys from the fresh copy. It also reads back each Keychain write before continuing.

Warning: A concurrent write in the last milliseconds between the check and the Keychain write or file rename can still be lost.

Two logins are one account when `oauthAccount.accountUuid` matches. With no account id, the refresh tokens must match. The credentials have no account id. So `use` also compares the live tokens with the saved tokens of each slot.

If a change stops between writes, follow [Recovery](#recovery). The note blocks other changes and launches. It does not block `status`.

A failed sign-in cleanup prints a warning with the temporary item name. Check that item in Keychain Access. A killed sign-in can leave `Claude Code-credentials-<id>` without a warning. The ID uses the full path of `<store>/.login-<slot>-<uuid>` as described [above](#macos-keychain).

These checks run before the planned writes. A later failure can interrupt a change:

- The slot is not `1`, `2` or `3`.
- The new login (`login`), the live login (`adopt`) or the target slot's saved login (`use`) lacks a refresh token or an account ID.
- `login`: the live folder is a slot folder, sign-in failed or another slot holds this account.
- `use`: the live login belongs to no slot. The swap would lose it. Run `adopt` first.
- `use`: the live credentials and `.claude.json` name different accounts. The live tokens are the saved tokens of one slot, and `.claude.json` names the account of another slot. This follows from a switch that stopped between the two writes, or from a running session that wrote its old data back. The error names the slot whose tokens are live. `use` of that slot finishes the switch.
- `adopt`: there is no live login, the live login is already in another slot, or the slot holds the login of another account. This holds for the active slot too: its saved copy can be the only copy of that login. To put another account into a slot, use `login <slot>`.
- A required login file does not parse, a Keychain read fails, or `claudeAiOauth` exists but is not an object. An item with only `mcpOAuth` has no Claude login.

An incomplete live login never replaces a saved login.

## Recovery

Warning: Do not sign in to any account before the retry.

1. Close all Claude Code sessions. Use the original home and config folder.
2. Run `claude-account status`. With a recovery note, it shows saved slots without a live mark.
3. Retry the original command for the same slot. If the ID has not yet changed to the intended ID, the new login must match the interrupted write exactly. A renewal requires both a verified write and the intended ID.

A failed replacement leaves no new note if the old login is intact. A third ID or an uncertain renewal stops recovery.

Warning: An interrupted write can leave an old account ID beside a new login. Never infer ownership from that ID.

If the retry refuses:

1. Check access to both accounts and the [backups](#restore-a-saved-login). Stop if a new sign-in could lose the only login.
2. Run `claude auth status` for the live login. It can show the previous account from `.claude.json` even when the login has changed.
3. After an interrupted `use` or `login` to the live slot, always sign in again with plain `claude auth login`. Do the same if you are unsure which account is live. Run `claude auth status` to confirm the account you selected in the browser.
4. After an interrupted `login` to a non-live slot, always sign in again with `CLAUDE_CONFIG_DIR=<slot folder> claude auth login`. The slot status can still show the old account before you sign in again. Confirm the account with `CLAUDE_CONFIG_DIR=<slot folder> claude auth status` before you move the note. Use the same status command to check each other affected saved slot. If another non-live slot needs a fresh login, use `CLAUDE_CONFIG_DIR=<slot folder> claude auth login` for its own account.
5. Move `<store>/pending.json` to an unused name such as `<store>/pending.saved`. Keep it private.
6. Run `claude-account adopt <slot>` for the confirmed live account. Use its own slot or an empty slot.
7. Run `claude-account status` again. Check the active slot before you start a launcher.

## Restore a saved login

When the refresh token changes, the command keeps one previous generation of the slot credentials.

For a Keychain slot, the backup is the service with the same ID and the suffix `.prev`. It is not a file. Check the service and account in Keychain Access before recovery. Use `claude-account login <slot>` if you need a fresh login.

For a file login, the backup is `.credentials.json.prev`:

1. `claude-account status`. Check which slot has the wrong login.
2. Copy the old file back, for slot 1: `cp ~/.local/state/claude-accounts/1/.credentials.json.prev ~/.local/state/claude-accounts/1/.credentials.json`. The target file keeps its mode `0600`.
3. `claude-account status`. The slot shows its login again.

Warning: A later `use` can replace the backup. Restore it before the next switch. Claude Code renews tokens, so an old refresh token can be no longer valid.

## Set up accounts

1. `claude-account adopt 1`. The account that is logged in now becomes slot 1.
2. `claude-account login 2`. Log in the second account in the browser. Slot 2 now has its own login. Repeat with `claude-account login 3` for a third account.
3. `claude-account status`. Each configured slot shows a login, and slot 1 is active.
4. `claude-account use 2` (or `use 3`) when you want another account. Start a new Claude Code session after the switch.

Warning: A running Claude Code session can keep the old login in memory. Not verified: whether it writes the old login back to the live files. Start new sessions after `use`, and check the result with `claude-account status`.

## claude1, claude2 and claude3

`claude1`, `claude2` and `claude3` start Claude Code with the login of slot 1, slot 2 or slot 3. Use them to run saved accounts at the same time. All commands have the settings, plugins, skills, hooks, memory and sessions of plain `claude`. Only the login is different.

Install the links once for each host, and again after an update that adds a slot, from the kit root:

```sh
node packages/tenantext/claude-code/install-launcher.mjs --slots
```

This links `~/.local/bin/claude1`, `~/.local/bin/claude2` and `~/.local/bin/claude3` to `claude-code/bin/claude-slot.sh`. It keeps an unrelated entry of any of those names, reports the conflict and exits with 2.

The commands need `bash` and `node` on `PATH`. The shell script runs `claude-code/bin/claude-slot.mjs`, beside its own real path. That helper uses the store rules of `claude-code/scripts/claude-accounts.mjs`. It makes every check before it changes a link or a file. The helper reads the same Keychain or file login as `claude-account`.

These cases stop the command with exit 1 and a message. `claude` does not start, and no link or file changes:

- `state.json` is missing, does not parse, or names no slot (`1`, `2` or `3`).
- A Keychain read fails, the live credentials lack `claudeAiOauth`, or `~/.claude.json` lacks `oauthAccount`.
- The live `oauthAccount` is not the account of the active slot (the account rule of `use`).
- The live refresh token is the saved refresh token of a non-active slot. This follows from a `use` that stopped before it wrote `state.json`.
- `~/.claude` is a slot folder, for example through a link.
- The slot has no `claudeAiOauth` with a refresh token. The message names `claude-account login <slot>`.
- The slot `.credentials.json` is not a regular file, links to the live file or fails to parse when needed.
- A non-active slot only: the slot folder is a link or no folder, `~/.claude` is no folder, `~/.claude.json` or `<slot folder>/.claude.json` does not parse, or the slot copy has no `oauthAccount`.

If a change stopped, follow the recovery command before starting a launcher. Otherwise, check the slots with `claude-account status`.

- The active slot (`active` in `state.json`): the command removes `CLAUDE_CONFIG_DIR` from the environment and starts plain `claude`. The live login in `~/.claude` is that account. After `adopt`, the slot holds a copy of the same login. Only the live credentials are in use.
- A non-active slot: before each start, the command links each entry of `~/.claude` into the slot folder, except `.credentials.json`, `.credentials.json.*`, `.claude.json`, `.last-update-result.json` and `backups`. The rule for `.last-update-result.json` prevents new links only. An existing link in a slot folder stays until you remove it. The command removes dead links that point into `~/.claude`. A real file or folder in the slot folder with the name of an entry stays, and the command warns. Then it copies `~/.claude.json` into `<slot folder>/.claude.json` and keeps the `oauthAccount` of the slot (a temp file and a rename, mode `0600`). It also keeps each folder trust that you gave in a pane of this slot. Claude Code starts with `CLAUDE_CONFIG_DIR=<slot folder>`. Two non-active launchers can run at the same time, each in its own slot folder.

Both cases set `CLAUDE_ACCOUNT_SLOT=<slot>`. The command starts the `claude` on `PATH`, so a wrapper of `claude` on `PATH` still applies.

| Shared | Own to the slot |
| --- | --- |
| Each entry of `~/.claude` through a link: settings, plugins, skills, hooks, memory, sessions | The login: a Keychain item or `.credentials.json` |
| The content of `~/.claude.json`, copied at each start | The copy `<slot folder>/.claude.json` with the `oauthAccount` of the slot and the folder trust given in its panes |

Limits:

- Do not run `claude-account use` while a session of the non-active command runs. `adopt` and `use` refuse when the live config folder is a slot folder: `CLAUDE_CONFIG_DIR` is a slot folder, as in a session of the non-active command, or `~/.claude` is a link to a slot folder. Run them in a shell outside that session, with `~/.claude` as a real folder.
- At each start, the non-active command copies `~/.claude.json` over its slot copy. A top-level key that `~/.claude.json` also has gets its value from `~/.claude.json` again, so a change to it in the non-active command (for example `claude mcp add --scope user` in `mcpServers`) is lost. A top-level key that only the slot copy has stays. Make such changes in plain `claude`. The folder trust is the exception: `hasTrustDialogAccepted: true` of a path in `projects` of the slot copy stays.
- A folder trust from the non-active command counts only for that slot. A folder trust from plain `claude` is copied to each non-active slot at its next start, and it stays there. Both hold for `.claude.json` only: a slot folder with an old `.config.json` uses that file in place of the copy, and a `.config.json` in `~/.claude` is linked into each non-active slot that has no real file of that name. To take a trust back, also one that you gave in plain `claude`, remove `hasTrustDialogAccepted` of the path, or set it to `false`, in `~/.claude.json` and in the `.claude.json` of each slot folder that has the path. When you set `CLAUDE_CONFIG_DIR` to a folder of your own, do the same in the `.claude.json` of that folder. When one of these config folders (`~/.claude`, a slot folder or your own) holds an old `.config.json`, do the same there: Claude Code reads that file in place of `.claude.json`. Close the Claude Code sessions first, because a running session can write the old value again.
- When the live credentials hold MCP logins (`mcpOAuth`), the non-active command does not have them and needs its own MCP login.
- Not verified: the status line meters inside a session of the non-active command.

Herdr starts a Claude pane with one of the slot commands: `spawn.py --harness claude --account 1`, `2` or `3` (`skills/herdr/SPAWN.md`, section 3).

The installer targets the live Claude Code configuration, not a slot folder. The plugin steps of `install.sh` and `scripts/kit_aws.py` ignore `CLAUDE_CONFIG_DIR`. Each launcher gets the shared changes at its next start. A slot with its own `plugins` folder needs a [separate plugin update](../../../UPDATE.md#claude-code-plugins). <!-- edition:full-line -->

Run upgrades outside a slot session, with `CLAUDE_CONFIG_DIR` unset. Manual `claude plugin` and `claude mcp` commands, including the `okknow` MCP setup, follow `CLAUDE_CONFIG_DIR`.

`claude-account status` lists unshared files and folders that also exist in `~/.claude`. Outside a slot session, it omits the list of unshared entries for the live slot. Check the `plugins` folder in each slot, including the live slot.

## Meters

Both commands accept slots `1`, `2` and `3`. The meter preferences apply to Pi and the kit status lines for this user on this machine.
`activate` permits normal collection for a configured source. It does not add a source or guarantee a reading.
`deactivate` also hides cached readings on the next refresh. Other slots and the unnumbered Claude meter keep their settings.
`codex-account use` means `codex-account activate`. Only `claude-account use` switches the live login.

| Exit code from `claude-account use` | Result |
| --- | --- |
| 0 | The requested login is live and its meter is enabled. |
| 2 | The switch did not finish. The command did not try to change the meter. |
| 3 | A write in the switch or the meter update failed. |

After exit 3, correct the reported problem before you follow the recovery command. If only the meter update failed, `claude-account activate <slot>` is enough.

Each preference is a private file such as `~/.local/state/tenant-pi/quota-meters/claude-2.json`. This path ignores `XDG_STATE_HOME`.
The file contains `{"enabled":true}` or `{"enabled":false}`. A missing file means the previous behavior.
An invalid file hides the meter. Check the JSON, file ownership, mode `0600` and parent folders before retrying.
The commands refuse links and folders that other users can write.

With a store, the Pi operations footer and the Claude Code status line show each logged-in slot on a row of its own: `Claude1`, `Claude2` and `Claude3` (short forms `CL1`, `CL2`, `CL3`), one below the other, after the Codex row and before Copilot. A `*` marks the slot of the live login. When the row budget cannot hold one row for each slot, or the shared row shows an alert that the separate rows hide, the slots share one Claude row again. A shared row that is too wide for the terminal continues on the next row; see [Quota rows](ops-footer.md#quota-rows).

- The status lines identify the live slot from account IDs in `.claude.json`. On macOS, only a background poll reads the login. It saves an `expired` flag with the reading, not the login. On file-only systems, the status lines check the expiry in the saved `.credentials.json` locally.
- Each poll reads each enabled login at most once. A Keychain refusal shows a meter error until the next poll or manual refresh. During recovery, the footers show one Claude error row.
- The live slot reads the live login, as the meter does with no store.
- Each non-active slot reads its slot folder.
- Each slot has its own shared reading, `~/.cache/claude-pi-footer/usage-<slot>.json`, with the claim rule of the [shared reading](anthropic-usage.md#shared-reading). So a reading of one account never shows under the label of another. <!-- edition:full-line -->
- The file of a slot keeps `account`, a short hash of the account id of the reading. A reading with another hash is not used. So after `login` of another account into a slot, the old reading does not show.
- The kit never renews a login and sends no OAuth refresh request. A saved slot login that is not live and past its expiry (no valid access token, or no future `expiresAt`) is expired.
- An expired slot with a fresh reading shows that reading as `ok`, with no mark. A reading is fresh while it is younger than two poll periods and 5 minutes. Both the Pi footer and the Claude Code status line share the default `pollSeconds` of 3600 (`DEFAULT_POLL_SECONDS` in `shared/claude-accounts.mjs`).
- An expired slot with no fresh reading shows its last good reading with the dim mark `login expired`, up to one day. With no reading, the mark stands alone: `Claude2 login expired`. The row never shows `✗ error` and does not count for the `stale` mark of the quota group. The quota group shows `stale` only when a reading without the `login expired` mark is old. `/ops-footer report` shows the mark in its `LIMITS` and `ANTHROPIC` sections.
- The Pi footer and both status lines use the same freshness rule, `freshReading` in `shared/claude-accounts.mjs`.
- To renew an expired slot, start its slot command (`claude1`, `claude2` or `claude3`) once. Claude Code renews its own login in the slot folder. The next refresh of the meter reads the new token.
- Old `renew-*.json` files in `~/.cache/claude-pi-footer/` from an earlier kit are no longer read.
- In the status line, the `7d` chip of the running session goes on the row of the live slot only when the session started at or after `switchedAt`. The start is the time now minus `cost.total_duration_ms` of the status line JSON.
- A session that started before the last switch can still use the old account. Then the live row shows the slot's own reading, as the other slot does, and the chips of that session are not cached. With no `cost.total_duration_ms`, every row uses the slot's own reading.

The meter in Pi uses only the Claude Code login with a store. The Pi `anthropic` login is not a slot.

## Verification state

| Fact | State |
| --- | --- |
| `use` saves the live login first and changes only the two objects | Verified with a fixture test in a temp home |
| `use` refuses with no write when the live login belongs to no slot | Verified with a fixture test |
| `use` refuses with no write when the live files name different accounts | Verified with a fixture test |
| `adopt` refuses over a slot, active or not, that holds another account | Verified with a fixture test |
| `cost.total_duration_ms` counts from the start of the process, also for a resumed session | Not verified |
| The reading of one account stays under its own label after a switch | Verified with a fixture test and an injected fetch |
| A live swap in a running Claude Code session | Not verified |
| An expired slot shows `login expired` and no error; a fresh reading shows as `ok` | Verified with a fixture test (Pi footer and status line) |
| `claude auth login` in an empty private folder | Not verified |
| Keychain service names and read order | Verified with Claude Code 2.1.348 and a fake `security` on macOS 27.3 |
| Keychain switches, status and both launchers | Verified over SSH with a temporary Keychain, fake logins and a fake `claude` |
| Locked Keychain | Verified over SSH: the command refused to read an existing item |
| Interrupted writes and a simulated renewal | Verified with a temporary Keychain and fake accounts |
| Two real Mac accounts, browser sign-in, access prompts, the owner's item size and a successful OAuth renewal | Not verified |
| The non-active launcher keeps the slot login and its `oauthAccount`, keeps a real file of the slot, and starts `claude` in the slot folder | Verified with a fixture test in a temp home and a fake `claude` |
| The active launcher starts `claude` with no `CLAUDE_CONFIG_DIR`, also when the caller set one | Verified with a fixture test |
| `adopt` and `use` refuse with no write when `CLAUDE_CONFIG_DIR` is a slot folder, or `~/.claude` is a link to a slot folder | Verified with a fixture test |
| The launcher refuses with no change for a missing or invalid `state.json`, a live account that is not the active slot's, the live token of the non-active slot, a slot login with no `claudeAiOauth`, and a slot login that is a link to the live file | Verified with a fixture test in a temp home and a fake `claude` |
| `install-launcher.mjs --slots` keeps an unrelated `claude2` and creates no `claude1` | Verified with a fixture test |
| `claude1 auth status` and `claude2 auth status` show two logged-in accounts | Verified on one machine |
| The status line meters inside a session of the non-active launcher | Not verified |
