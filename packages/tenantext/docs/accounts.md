# Accounts on this host

`tenant-pi account` shows the saved logins and the active accounts for new sessions and [Herdr Role models](role-set.md#active-accounts). It does not start Pi. It changes this host only, unless `login` or `use` ends with [`--sync`](#run-the-command-on-each-connected-machine). Replace `tenant-pi` with your profile name.

Only the owner runs `login` and `use`.
Only the owner runs `adopt` too. Run these commands in a shell outside a Claude slot session. <!-- edition:full-line -->

Warning: Close all Claude Code sessions before changing a Claude login. A concurrent renewal can still overwrite a login in the last milliseconds. <!-- edition:full-line -->

`install.sh --shell none` writes no launcher. In a hand-written launcher, add this line after exporting `PI_CODING_AGENT_DIR` and before starting Pi. Substitute the kit folder, the Pi package program and the profile name. Do not pass a wrapper script for `<Pi program>`. The command reads the modules beside the program.

```sh
if [ "${1-}" = account ]; then shift; exec node "<kit>/packages/tenantext/scripts/account.mjs" "<Pi program>" "<name>" "$@"; fi
```

<!-- edition:full -->
## Sign in to Antigravity

Antigravity has one login per host. It has no slots or `use` command. Only the owner runs the login.

1. Open an interactive terminal on the host. On a Mac, use Mac Terminal because SSH cannot open the login Keychain.
2. Run `tenant-pi account login antigravity`. On a host without a browser, run `tenant-pi account login antigravity --no-browser` instead.
3. Follow the prompts from `agy login`. The command checks the exit code of `agy login --status` before it changes the shared reading.

After sign-in, the command clears the six-hour wait and runs `agy -p "/usage" --output-format json` once. It reports the Gemini seven-day percentage left, a new wait or the reason for no reading. A failed or cancelled sign-in leaves the shared reading unchanged.

The [footer](ops-footer.md) writes `$XDG_CACHE_HOME/claude-pi-footer/antigravity-usage.json` (default: `~/.cache/claude-pi-footer/antigravity-usage.json`). The left quota rail in tenant-herdr reads this file every 45 seconds. The rail needs no separate login.

On Fedora or macOS, `agy` can keep the login in a keyring instead of a file. The kit checks only the presence and modification time of the sign-in file. It never opens an Antigravity login file or keyring entry. Without the file, set `"antigravityUsage": "on"` in `<profile>/ops-footer/settings.json` for regular readings. The login command does not change this setting.

Run `tenant-pi account status` to check the sign-in and the age of the last reading. It checks the exit code of `agy login --status` without showing its output or requesting a new reading.
<!-- /edition:full -->

## Sign in to an account

A slot is a number from `1` to `3` in one account family. Codex logins belong to this Pi profile.
Claude slots belong to this user on the host. <!-- edition:full-line -->

1. Run `tenant-pi account status`. For Codex, it checks local files, not token validity or quota. It names a meter only when it is off.
   For Claude, it checks local files and the macOS Keychain. <!-- edition:full-line -->
2. If you already use Claude without a slot store, run `tenant-pi account adopt claude 1` once. This saves the live login in slot 1. <!-- edition:full-line -->
3. Run the appropriate `login` command for each new slot. Finish the sign-in before you start another one.

```sh
tenant-pi account login codex 1
tenant-pi account login codex 2 --no-browser
```

<!-- edition:full -->
```sh
tenant-pi account login claude 2
```
<!-- /edition:full -->

- [Claude Code](claude-accounts.md) runs `claude auth login` in an empty private folder and prints its own link. If the slot is live when sign-in finishes, the command saves the current live login in the slot first. Then it writes the new login to the live account and the slot, in that order. If another slot already holds the account, choose the other account in the browser or use a private window. <!-- edition:full-line -->
- On macOS, use your normal home and set `USER` to your short name. The [Keychain](claude-accounts.md#macos-keychain) takes priority over a file login. A failed read stops the command. Unlock the Keychain or grant access before retrying. <!-- edition:full-line -->
- Each Keychain write must fit in 4,095 bytes on standard input, including the command and escapes. For a size refusal, check large `mcpOAuth` entries first. <!-- edition:full-line -->
- Tests on macOS used a temporary Keychain and fake accounts. Not verified: real browser sign-in, renewal, permission prompts or the size of your login. <!-- edition:full-line -->
- Sign in to Codex 1 first. Pi stores each direct login separately in `auth.json`. `--no-browser` selects device sign-in. The command refuses an account that another slot already uses. Extra slots need the `codex-accounts` extension for model requests.
- Both `login` and `use` check an existing `codex-accounts/settings.json` before they add a missing Codex entry. Both add missing slots to matching rows of an existing Herdr model table and clear the slot's `"login": false` marks. Only `use` selects the slot. Check any rows the command names. A row needs a matching entry to copy and a valid `active` choice before it can have multiple accounts.

## Select an account

Only one Claude account change can run at a time. Browser sign-in allows `status` and other launchers. If a change stops between writes, run `tenant-pi account status` and follow [Recovery](claude-accounts.md#recovery). Other changes and launchers refuse until recovery finishes. <!-- edition:full-line -->

1. Run `tenant-pi account use codex 2`. The command checks the login and the model table before it changes either.
   For a Claude slot, run `tenant-pi account use claude 2`. <!-- edition:full-line -->
2. Reopen Role models. It now shows the same active account. A host without a table needs no Herdr setup.
3. Run `tenant-pi account` to check the result. If the choices differ, the report gives a command to make them agree.

`use` enables the slot's meter. It changes the root `active` choice, not fixed model IDs or explicit account choices. The table writer keeps the previous file as `model-table.json.prev`.

- Claude: `use` changes the live login. On systems with `/proc`, it refuses while one of your `claude` processes uses the target slot folder. Without `/proc`, it skips this check. Not verified: whether running Claude sessions switch logins. <!-- edition:full-line -->
- Codex: `use` changes a direct Codex default and adds the current model to `enabledModels` if that list needs it. It leaves a [gateway](codex-routing.md) or other provider unchanged. Running Pi sessions keep their provider.

## Run the command on each connected machine

Put `--sync` at the end of `login` or `use`. After this machine, the command runs on each machine that `hc machine ls` shows as connected, one after the other.

```sh
tenant-pi account use codex 2 --sync
tenant-pi account login codex 2 --sync
```

Warning: A slot number is not an account. Slot 2 can hold different accounts on two machines, and `use --sync` selects by number. Run `tenant-pi account status` on each machine first.

- `login --sync` asks for one browser approval per machine. Open the link that each machine prints. No login, token or credential file travels between machines.
- When this machine refuses or fails, the command runs on no other machine.
- The command uses `ssh` in your terminal and the launcher with the same profile name there. That machine needs no kit with `--sync`. A login there uses `--no-browser`.
- Claude has no `--no-browser`: open the link that it prints, and paste the code if it asks for one. <!-- edition:full-line -->
- Each machine makes its own checks. A refusal, a failure or Ctrl-C on one machine does not stop the next one.
- A Mac can refuse a Claude change over SSH because of the Keychain. The Antigravity login does not run on a Mac over SSH. Run the printed command in Mac Terminal there. <!-- edition:full-line -->
- A machine added with `hc machine add --via` has no `ssh` target, so the command does not run there. Two sessions of herdr-core on one machine count as one machine. The result line names the entry that counts.

The last lines give one result per machine. For each machine that did not finish or is not connected, they show the command to run there later. A machine without the launcher is skipped. The command starts no herdr-core: without a running one on this machine, it reaches no other machine. With `HC_SOCKET` set, it uses the machine list of that herdr-core, as `hc` does.

"Done" means that the account command there finished with exit code 0. "Result unclear" means that no answer came back, for example because the connection was lost. The change can be saved or missing there: run `tenant-pi account status` on that machine first. A lost connection ends after about one minute, then the next machine follows. A long wait for your browser does not end a working connection.

## Exit codes

| Exit | Result |
| --- | --- |
| `0` | The command finished. With `--sync`: also on each connected machine that has the launcher. |
| `2` | The command refused the change. |
| `3` | The command could not finish the change. Correct the reported problem before you retry. With `--sync`: this machine can be done. Read the result lines. |
