# confluence

The optional kit module `confluence`: one skill and one wrapper command for the `confluence` command of [confluence-cli](https://github.com/pchuri/confluence-cli). The kit ships no code of confluence-cli and installs no copy of it. The user installs the command.

| Path | What |
| --- | --- |
| `skills/confluence/SKILL.md` | The skill: the setup that the user does, the read commands, the write opt-in that the agent never sets and the rule to ask before each write and each delete. |
| `skills/confluence/scripts/confluence-kit` | The wrapper (Python 3, standard library only). |

The package is separate from `packages/tenantext`, because Pi loads every skill of a package entry: a separate package keeps the skill out of profiles that do not select `confluence`. `install.sh --with confluence` adds this package to the Pi profile and links the wrapper to `~/.local/bin/confluence-kit`.
When `~/.claude` exists, it also links the skill to `~/.claude/skills/confluence`. <!-- edition:full-line -->
The install asks nothing, writes no config file and makes no network request. See `docs/guides/modules.md#confluence` of the kit.

## Upstream

confluence-cli is the work of pchuri, under the MIT license. The kit read the source of version 2.31.6 from the npm registry (tarball sha1 `170c30c50fc89e75681614210a23964946a919c5`) to write the command lists of the wrapper. It needs Node.js 20 or later.

Install it yourself:

```sh
npm install -g confluence-cli@2.31.6
```

The npm package is also a Pi package with its own skill and extension.
It is a Claude Code plugin too. <!-- edition:full-line -->
This module does not use them.

## The wrapper

`confluence-kit <arguments>` checks the arguments, then starts `confluence <arguments>` in its place, so the exit code of `confluence` comes back unchanged.

1. With no `confluence` on `PATH`, it prints the install line and exits 4.
2. Without the opt-in, it refuses each command that changes or deletes Confluence data (exit 3) and starts every other command with `CONFLUENCE_READ_ONLY=true`.
3. With `TENANT_CONFLUENCE_WRITES=1` in the environment, it passes every known command through, except the setup commands of item 4, and sets no read-only variable.
4. It always refuses the setup commands `init`, `profile use`, `profile add`, `profile remove` and `install-skill`, a command that confluence-cli 2.31.6 does not have, and an option before the command that it does not know.
5. It sets `CONFLUENCE_CLI_ANALYTICS=false` unless the variable is set: confluence-cli then writes no usage counter file.

The opt-in variable has the prefix `TENANT_`, outside `CONFLUENCE_*`, the names that confluence-cli reads.

The opt-in guards against mistakes; it is not a security boundary. The wrapper refuses writes unless its environment holds `TENANT_CONFLUENCE_WRITES=1`, and the skill tells the agent never to set that variable and never to call `confluence` directly. An agent with a shell can still do both: it can set the variable in its own command, or run `confluence` or `confluence-cli`. For a hard limit, give the session a Confluence account or API token that can only read.

The read commands `export`, `attachments --download`, `convert -o` and `edit -o` write local files where the caller names them, also over an existing file.

| Kind | Commands |
| --- | --- |
| Reads | `read`, `info`, `search`, `spaces`, `space-lookup`, `find`, `children`, `versions`, `comments`, `comment-lookup`, `attachments`, `attachment-lookup`, `property-list`, `property-get`, `export`, `edit`, `convert`, `stats`, `help`, `profile list`, `api` with `GET` or `HEAD` |
| Changes | `create`, `create-child`, `update`, `move`, `copy-tree`, `comment`, `comment-resolve`, `property-set`, `attachment-upload`, `api` with another method, a field or an input file (a POST), or a method-override header |
| Deletes | `delete`, `comment-delete`, `attachment-delete`, `property-delete`, `version-delete`, `versions-purge`, `api -X DELETE` |

The read-only mode of confluence-cli 2.31.6 also blocks `version-delete`, `versions-purge` and `api` with `POST`, `PUT`, `PATCH` or `DELETE`. It does not block `api` with another method or with a method-override header, and it does not block the setup commands. The wrapper covers those. `edit` only reads, but the read-only mode of confluence-cli blocks it; use `read --format storage`.

## Credentials

The wrapper reads no credential, no config file of confluence-cli and no `~/.netrc`. It prints no argument of the caller. confluence-cli itself reads the `CONFLUENCE_*` variables, else its config file (`$CONFLUENCE_CONFIG_DIR/config.json`, `~/.confluence-cli/config.json` or `~/.config/confluence-cli/config.json`), and for a profile with no token the macOS Keychain and then `~/.netrc` (or `$NETRC`).

## Exit codes

- `3`: the wrapper refused the command; `confluence` did not start.
- `4`: no `confluence` on `PATH`; nothing started.
- Any other code: the exit code of `confluence`.
