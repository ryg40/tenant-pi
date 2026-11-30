---
name: heliumpublic
description: Drive the owner's remote Helium browser seat over SSH with the `heliumpublic` CLI (`agent-browser` or a seat Pi `screen-task`). Use when a task needs a real browser, a logged-in site, interactive UI, a page screenshot, or a desktop screen check on the seat, rather than a plain HTTP fetch.
---

# heliumpublic

`heliumpublic` controls the owner's remote Helium browser seat over SSH. When `heliumpublic` is not on `PATH`, run `~/.local/bin/heliumpublic`.

## When to use it

- Use a plain fetch (`curl`, web fetch or web search) for public static pages, JSON APIs, raw files and documentation that need no login, no JavaScript rendering and no visual check.
- Use `heliumpublic` when the task needs the owner's logged-in browser session, a JavaScript-rendered page, interactive UI steps, a page screenshot or a visual check of the seat desktop.

## Commands

| Form | Command | Use for |
| --- | --- | --- |
| Browser (`agent-browser`) | `heliumpublic <agent-browser arguments>` | Tabs, navigation, accessibility snapshots, text reads, clicks and page screenshots over CDP. Pass `--` before arguments to force Form 1. |
| Screenshot copy-back | `heliumpublic screenshot [--full] [--annotate] [selector] [local-path]` | Captures in a temporary seat directory, copies the file to `local-path` (or a generated name in the current directory when omitted), deletes the temporary seat file and prints the local path (on stderr with `--json`). One positional argument is `local-path` only when it contains `/` or ends with `.png`, `.jpg`, `.jpeg` or `.webp`; otherwise it is `selector`. |
| Seat screen task (Pi) | `heliumpublic screen-task "<prompt>"` | Visual or desktop-level tasks in the seat when DOM/CDP is not enough. Keep prompts short and follow the limits of the configured seat model. |

Browser inspection sequence:

```sh
heliumpublic tab list
heliumpublic tab new https://example.com
heliumpublic get text body
heliumpublic screenshot ./example.png
heliumpublic tab close <tab-id>
```

## Tab rule

1. List tabs first (`heliumpublic tab list`) so you know which tabs belong to the owner; `tab list` shows each tab ID (for example `t1`, `t2`).
2. Open your own tab (`heliumpublic tab new <url>`) and work only inside tabs that you opened.
3. Close only the tabs that you opened (`heliumpublic tab close <tab-id>`) when finished. Leave every other tab open and untouched.

## Read-mostly rule

Read freely: open pages, inspect snapshots, read text and take screenshots.

Before any action that posts, purchases, sends a message, submits a form with side effects or changes settings in an account of the owner:

1. Stop before clicking submit or sending the action.
2. Show the owner the exact account, target and planned action in the chat.
3. Wait for the owner's explicit confirmation before proceeding.

## Login walls and CAPTCHAs

When a page hits a login wall, MFA prompt, CAPTCHA or anti-bot check:

1. Stop immediately and keep the tab open.
2. Tell the owner the page URL and what blocks progress, and ask the owner to take over in the browser stream.
3. Wait for the owner to say they finished before continuing.

Never type, request or store a password of the owner. Never solve, click through or work around a CAPTCHA or bot check.

## Configuration

The CLI reads `~/.config/heliumpublic/config.json` (`$XDG_CONFIG_HOME/heliumpublic/config.json` when `XDG_CONFIG_HOME` is absolute, or `$HELIUMPUBLIC_CONFIG`) with `HELIUMPUBLIC_*` environment overrides. If the config file is absent and the environment lacks a required field, the CLI exits 4 and starts no SSH call. Report the missing path to the owner and stop; do not invent connection values.
