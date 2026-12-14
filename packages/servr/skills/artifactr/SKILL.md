---
name: artifactr
description: Store an HTML or Markdown file in the artifactr store with the `artifactr` CLI and give the user the view link. Use when the user asks for a link to a report, a mockup, a handoff or another page, or asks to list, open, archive, restore or delete the stored artifacts.
---

# artifactr

The `artifactr` CLI stores a page in the artifactr store of this computer and prints its view link. servr, the local server, shows the stored pages on its page `/artifactr`. Its root page `/` links to `/artifactr`, to the Walkr page `/walkr` and to the memory viewer `/memory/`. The user starts and stops servr with `/servr start`, `/servr off` and `/servr status`. When the user asks for this in words, run `servr start`, `servr off` or `servr status` yourself. `servr off` stops this server, its memory viewer and the live Walkr server; while a `walkr-compare wait` runs, use `servr off --keep-walkr`.

## Commands

| Command | What it does |
|---|---|
| `artifactr upload FILE [--title TEXT] [--repo NAME]` | Scans the file for secrets, stores it and prints `slug:`, `view:` and `expires:`. Only `.html`, `.htm`, `.md` and `.markdown`, UTF-8, up to 10 MiB. Without `--repo`, the repo is the repository of the working directory. |
| `artifactr upload FILE --replace SLUG` | Stores a new version under the slug of an earlier upload, so the link stays. The title and the repo stay unless `--title` or `--repo` gives a new one. A file-name title takes the title of the new file, when the new file gives one. |
| `artifactr list` | One line for each stored artifact, newest first: slug, title, expiry, and `archived` for an archived item. `artifactr --json list` prints the same items as one JSON array of objects with `slug`, `title`, `expires`, `repo`, `created`, `fileName` and `archived`. |
| `artifactr open [SLUG]` | Prints the URL of the index page or of the viewer page of one artifact. In a Herdr pane with Sheprd, Sheprd shows the page. |
| `artifactr archive SLUG [SLUG ...]` | Moves the named artifacts to `/artifactr/archive`. Their links still work. |
| `artifactr restore SLUG [SLUG ...]` | Returns the named artifacts to the main list. |
| `artifactr delete SLUG [SLUG ...]` | Deletes the named artifacts. Run it only on the word of the user. |
| `artifactr retitle [--apply]` | Prints `slug`, old title and new title for each artifact with a file-name title (a title that the upload took from the file name); the new title comes from its content. `--apply` writes these titles. A title that an agent gave is never changed; the slugs and the files stay. It works on the store of this computer only: with the key `remote`, run `artifactr --here retitle`. |
| `artifactr retention [DAYS \| none]` | Prints the retention, or sets it. With no setting, the server deletes nothing. |
| `artifactr doctor` | The store, the port, the server state, the retention and the scanner. The last line is `doctor: PASS` or `doctor: FAIL`. |

The index shows 15 rows or 12 gallery cards per page. Search and sorting cover the whole list. The store host runs `server/artifactr_thumbnail.py` in the background when Bubblewrap and system PyQt6 are available. A type tile means no picture is ready. Do not repeat an upload to make a picture. Open the viewer for scripts and the full layout.

## Upload a file

1. Write the page to a file with one of the four extensions. Run the upload from the directory of the repository that the page is about, or give `--repo NAME`.
2. Run `artifactr upload FILE --title "<short title>"`. Exit 0 means the page is stored. With no `--title`, the title comes from the content: HTML `<title>`, else the first `<h1>`; Markdown front matter `title:`, else the first heading; else the file name.
3. Give the `view:` link and the `expires:` value to the user, in your reply only.

In a Markdown file, a fenced code block with a language name (for example `python`, `sh` or `json`) gets syntax colors in the view; a block with a language that the view does not know stays plain text. For a report with code or commands, write Markdown with these blocks.

When you change a page that you uploaded in this session, upload it again with `--replace SLUG`. The user keeps the same link, and an open viewer page offers a reload.

The view link is a loopback link to the viewer page (`http://127.0.0.1:<port>/v/<slug>`). It works only on the computer of the server, or through a port forward to it. Each holder of the link on that computer can read the page, so put it only in your reply to the user, never in a commit, an issue, a log or a shared file.

With a remote store (`artifactr setup --remote HOST`), `upload`, `list`, `open`, `archive`, `restore` and `delete` work on the store of HOST over SSH, and `upload` prints one more line `on: HOST`. The view link is then valid on HOST, not on this computer: give the link and name HOST in the same reply. `artifactr --here <command>` uses the store of this computer for one call.

A line on standard error says when no server runs. The page is stored all the same; the user views it after `/servr start`.

To show a page, run `artifactr open SLUG` and give the user the printed URL. The CLI is the only way to show a page: start no local browser.

## Exit codes

- 5: the secret scanner found a secret or a policy finding, or it could not run. Remove the finding from the file, then upload again. Never upload around the scan.
- 3: the server did not start or did not answer, or the remote computer did not answer. The file is then not stored, unless the connection ended after the remote computer finished: `artifactr list` shows it. Run `artifactr doctor` and report its lines.
- 2: a refused input, for example a wrong extension, a file over 10 MiB, a bad or unknown slug, or a port that another program uses. Give the message to the user.
