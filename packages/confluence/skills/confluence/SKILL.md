---
name: confluence
description: Read and search Confluence pages, spaces and comments with the `confluence` command of confluence-cli through the kit wrapper `confluence-kit`; with the user's write opt-in, also create, change or delete them. Use when a task names Confluence, a Confluence page or space, or a Confluence page URL.
---

# confluence

`confluence-kit <arguments>` runs `confluence <arguments>` (confluence-cli 2.31.6) and passes its exit code through. When `confluence-kit` is not on `PATH`, run `~/.local/bin/confluence-kit`, or `scripts/confluence-kit` of this skill.

The wrapper is read-only by default. It starts `confluence` with `CONFLUENCE_READ_ONLY=true` and refuses each command that changes or deletes Confluence data before `confluence` starts.

## Setup: the user does it

1. Exit 4 means that the command `confluence` is missing. Give the user the install line from the message (`npm install -g confluence-cli@2.31.6`) and stop.
2. A "No configuration found" error means that the user has not connected an account. Ask the user to set `CONFLUENCE_DOMAIN`, `CONFLUENCE_AUTH_TYPE`, `CONFLUENCE_EMAIL` and `CONFLUENCE_API_TOKEN` through their own credential flow, or to run `confluence init` in a terminal. Then stop.

The API token stays with the user: it goes into the environment of the session through the credential flow of the user, never into a file of a repository and never into a command that you write.

## Read

Add `--json` for data that you parse. `read` takes `--format` instead.

| Task | Command |
| --- | --- |
| Find pages by text | `confluence-kit search "<text>" --limit 10 --json` |
| Find pages by CQL | `confluence-kit search '<CQL>' --cql --json` |
| Find a page by title | `confluence-kit find "<title>" --space <KEY> --json` |
| Read a page | `confluence-kit read <page id or URL> --format markdown` |
| Page facts (version, space) | `confluence-kit info <page id> --json` |
| Child pages | `confluence-kit children <page id> --recursive --json` |
| Spaces | `confluence-kit spaces --json`, `confluence-kit space-lookup <KEY> --json` |
| Comments, attachments, properties, versions | `comments`, `attachments`, `property-list`, `property-get`, `versions`, each with `<page id> --json` |
| Other REST endpoints | `confluence-kit api <endpoint>` (GET or HEAD only while writes are off) |

`export`, `attachments --download`, `convert -o` and `edit -o` write local files, also over an existing file.

## Write and delete: ask first

The wrapper refuses writes unless its environment holds `TENANT_CONFLUENCE_WRITES=1`. That variable is the user's: never set it, also not inline in one command, and never run `confluence` or `confluence-cli` directly. Exit 3 means that the wrapper refused the command: report the refusal to the user and stop.

This rule guards against mistakes; it is not a security boundary. For a hard limit, the user gives the session a Confluence account or API token that can only read.

With writes on, ask the user before each write and each delete: name the page, the command and the change, and wait for a yes. One yes covers one command. The write commands are `create`, `create-child`, `update`, `move`, `copy-tree`, `comment`, `comment-resolve`, `property-set`, `attachment-upload` and `api` with `POST`, `PUT` or `PATCH`. The delete commands are `delete`, `comment-delete`, `attachment-delete`, `property-delete`, `version-delete`, `versions-purge` and `api -X DELETE`.

The wrapper always refuses `init`, `profile use`, `profile add`, `profile remove` and `install-skill`: they change the setup, which the user does in a terminal.
