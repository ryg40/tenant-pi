# heliumpublic

The optional kit module `heliumpublic`: one skill and one CLI to drive a configured remote Helium browser seat over SSH. A seat is a remote computer with the browser of the user, reached over SSH, that the user provides.

| Path | What |
| --- | --- |
| `skills/heliumpublic/SKILL.md` | The skill: when to use the seat instead of a plain fetch, the tab rule, the read-mostly rule, login walls and CAPTCHAs, and the two CLI forms. |
| `skills/heliumpublic/scripts/heliumpublic` | The CLI (Python 3.11 or later, standard library only). |

The package is separate from `packages/tenantext`, because Pi loads every skill of a package entry: a separate package keeps the skill out of profiles that do not select `heliumpublic`. `install.sh --with heliumpublic` adds this package to the Pi profile and links the CLI to `~/.local/bin/heliumpublic`.
When `~/.claude` exists, it also links the skill to `~/.claude/skills/heliumpublic`. <!-- edition:full-line -->
With `--with heliumpublic,agy` (full edition only), `scripts/kit_agy.py` links the skill into `~/.gemini/config/skills/heliumpublic` and adds five allowed command prefixes: `command(heliumpublic tab)`, `command(heliumpublic get)`, `command(heliumpublic snapshot)`, `command(heliumpublic screenshot)` and `command(heliumpublic open)`. These rules apply only when the installer selects the `heliumpublic` skill for `agy`. `tab` also opens and closes a tab, `open` navigates, and `screenshot` writes a local file. <!-- edition:full-line -->
The install writes no config file, stores no key and makes no SSH connection. See `docs/guides/modules.md#heliumpublic` of the kit.

## Forms

1. Browser control (`agent-browser` over CDP, the Chrome DevTools Protocol):

   ```sh
   heliumpublic <agent-browser arguments>
   heliumpublic -- <agent-browser arguments>
   ```

   Runs `agent-browser --cdp <cdpPort> --idle-timeout 2h <arguments>` in the seat over one SSH call, prints its output and returns its exit code. The session daemon exits after 2 h with no command and only detaches from the seat browser: Helium and its tabs stay, and the next command starts a new daemon. agent-browser 0.37.0 has no default idle exit for a `--cdp` browser. A caller `--idle-timeout` comes later on the line and wins. Every caller argument is shell-quoted with `shlex.quote` so the remote shell never interprets caller input as shell syntax.

   For `heliumpublic screenshot [options] [selector] [local-path]`, the CLI captures into a temporary file inside a temporary seat directory created with `mktemp -d`, streams the image back in the same SSH call, removes only that temporary file and directory in the seat, writes the file only to `<local-path>` (or to a generated filename in the current directory when omitted), and prints the local path on stdout (or on stderr with `--json`, leaving seat JSON unchanged on stdout). With one positional argument, it is treated as `<local-path>` only when it contains `/` or ends with `.png`, `.jpg`, `.jpeg` or `.webp`; otherwise it is passed as `<selector>`. The destination never comes from seat output.

   Warning: A screenshot replaces an existing file at the output path.

2. Seat screen task (Pi in the seat):

   ```sh
   heliumpublic screen-task "<prompt>"
   ```

   Runs `<piLauncher> -p "<prompt>"` in the seat over one SSH call, waits and prints the reply. The hyphenated spelling `screen-task` avoids collision with single-word `agent-browser` subcommands; `--` passes any literal arguments to Form 1.

## Configuration

The CLI holds no host address, port, username, key path or launcher path. It reads `~/.config/heliumpublic/config.json` (`$XDG_CONFIG_HOME/heliumpublic/config.json` when `XDG_CONFIG_HOME` is absolute, or `$HELIUMPUBLIC_CONFIG` when set to an absolute path). The file holds connection metadata only (no secrets).

Example configuration with placeholder values only (replace every value with your own seat details; `127.0.0.1` reaches the local computer unless a port forward points to the seat):

```json
{
  "host": "127.0.0.1",
  "port": 2222,
  "user": "seat",
  "keyFile": "~/.ssh/seat_ed25519",
  "knownHostsFile": "~/.config/heliumpublic/known_hosts",
  "cdpPort": 9222,
  "piLauncher": "/home/seat/.local/bin/main"
}
```

Environment overrides (when non-empty) override the matching key:

| Config key | Environment variable | Required for |
| --- | --- | --- |
| `host` | `HELIUMPUBLIC_HOST` | Form 1 and Form 2 |
| `port` | `HELIUMPUBLIC_PORT` | Form 1 and Form 2 |
| `user` | `HELIUMPUBLIC_USER` | Form 1 and Form 2 |
| `keyFile` | `HELIUMPUBLIC_KEY_FILE` | Form 1 and Form 2 |
| `knownHostsFile` | `HELIUMPUBLIC_KNOWN_HOSTS_FILE` | Form 1 and Form 2 |
| `cdpPort` | `HELIUMPUBLIC_CDP_PORT` | Form 1 |
| `piLauncher` | `HELIUMPUBLIC_PI_LAUNCHER` | Form 2 |

SSH runs with `-F /dev/null`, `-o IdentitiesOnly=yes`, `-o BatchMode=yes`, `-o StrictHostKeyChecking=yes`, `-o GlobalKnownHostsFile=/dev/null` and `-o UserKnownHostsFile=<knownHostsFile>`.

## Exit codes

- `0`: success.
- `1`: local screenshot transfer or decoding error, or remote exit 1.
- `2`: usage error, invalid configuration, refused local output path or missing `ssh` command (no SSH call made).
- `4`: missing configuration file when the environment also lacks a required field (one line on stderr naming the path; no SSH call made).
- Any other non-zero code: the exit code returned by `ssh` or the remote command.
