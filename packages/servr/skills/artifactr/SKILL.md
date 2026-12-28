---
name: artifactr
description: Store an HTML or Markdown file in the artifactr store with the `artifactr` CLI and give the user the view link. Use when the user asks for a link to a report, a mockup, a handoff or another page, or asks to list, open, archive, restore or delete the stored artifacts, or to set the picture of one.
---

# artifactr

The `artifactr` CLI stores a page in the artifactr store of this computer and prints its view link. servr, the local server, shows the stored pages on its page `/artifactr`. Its root page `/` links to `/artifactr`, to the Walkr page `/walkr` and to the memory viewer `/memory/`. The user starts and stops servr with `/servr start`, `/servr off` and `/servr status`. When the user asks for this in words, run `servr start`, `servr off` or `servr status` yourself. `servr off` stops this server, its memory viewer and the live Walkr server; while a `walkr-compare wait` runs, use `servr off --keep-walkr`.

## Commands

| Command | What it does |
|---|---|
| `artifactr upload FILE [--title TEXT] [--repo NAME]` | Scans the file for secrets, stores it and prints `slug:`, `view:` and `expires:`. Only `.html`, `.htm`, `.md` and `.markdown`, UTF-8, up to 10 MiB. Without `--repo`, the repo is the repository of the working directory. |
| `artifactr upload FILE --replace SLUG` | Stores a new version under the slug of an earlier upload, so the link stays. The title and the repo stay unless `--title` or `--repo` gives a new one. A file-name title takes the title of the new file, when the new file gives one. The picture of the old version goes. |
| `artifactr upload FILE --thumb IMAGE` | Stores the page with IMAGE as its picture in the list (see [Pick the picture](#pick-the-picture)). IMAGE is a PNG, JPEG or WebP file up to 10 MiB. A refused picture stores nothing. Goes with `--replace`. |
| `artifactr thumb SLUG IMAGE` | Makes IMAGE the picture of the current version of a stored page. A refused picture changes nothing. |
| `artifactr list` | One line for each stored artifact, newest first: slug, title, expiry, and `archived` for an archived item. `artifactr --json list` prints the same items as one JSON array of objects with `slug`, `title`, `expires`, `repo`, `created`, `fileName` and `archived`. |
| `artifactr open [SLUG]` | Prints the URL of the index page or of the viewer page of one artifact. In a Herdr pane with Sheprd, Sheprd shows the page. |
| `artifactr archive SLUG [SLUG ...]` | Moves the named artifacts to `/artifactr/archive`. Their links still work. |
| `artifactr restore SLUG [SLUG ...]` | Returns the named artifacts to the main list. |
| `artifactr delete SLUG [SLUG ...]` | Deletes the named artifacts. Run it only on the word of the user. |
| `artifactr retitle [--apply]` | Prints `slug`, old title and new title for each artifact with a file-name title (a title that the upload took from the file name); the new title comes from its content. `--apply` writes these titles. A title that an agent gave is never changed; the slugs and the files stay. It works on the store of this computer only: with the key `remote`, run `artifactr --here retitle`. |
| `artifactr retention [DAYS \| none]` | Prints the retention, or sets it. With no setting, the server deletes nothing. |
| `artifactr doctor` | The store, the port, the server state, the retention, the scanner and the browser of the store host for pictures. The last line is `doctor: PASS` or `doctor: FAIL`. |

The index shows 15 rows or 12 gallery cards per page. Search and sorting cover the whole list. The store host makes the pictures with `server/artifactr_thumbnail.py` when Bubblewrap and system PyQt6 are available. Without `--thumb`, it draws one in the background: a browser screenshot of the first screen (1280 x 800), with scripts and without network. A store host with no Chromium uses the largest inline image of the page, else its top as static text; `artifactr doctor` names the browser of the store host in `picture browser:`, also with a remote store (`found, not tested`: the doctor did not start it; `none`: no Chromium there; `unknown`: the host did not say). A type tile means no picture is ready. Do not repeat an upload to make a picture. Open the viewer for scripts and the full layout.

## Upload a file

1. Write the page to a file with one of the four extensions, its text in plain language (ISO 24495-1:2023). Store a file from the user unchanged. Run the upload from the directory of the repository that the page is about, or give `--repo NAME`.
2. Run `artifactr upload FILE --title "<short title>"`. Exit 0 means the page is stored. With no `--title`, the title comes from the content: HTML `<title>`, else the first `<h1>`; Markdown front matter `title:`, else the first heading; else the file name. Add `--thumb IMAGE` when the first screen does not show the relevant visual (see [Pick the picture](#pick-the-picture)).
3. Give the `view:` link and the `expires:` value to the user, in your reply only.

In a Markdown file, a fenced code block with a language name (for example `python`, `sh` or `json`) gets syntax colors in the view; a block with a language that the view does not know stays plain text. For a report with code or commands, write Markdown with these blocks.

When you change a page that you uploaded in this session, upload it again with `--replace SLUG`. Give `--thumb` again when the page has a given picture. The user keeps the same link, and an open viewer page offers a reload.

The view link is a loopback link to the viewer page (`http://127.0.0.1:<port>/v/<slug>`). It works only on the computer of the server, or through a port forward to it. Each holder of the link on that computer can read the page, so put it only in your reply to the user, never in a commit, an issue, a log or a shared file.

With a remote store (`artifactr setup --remote HOST`), `upload`, `thumb`, `list`, `open`, `archive`, `restore` and `delete` work on the store of HOST over SSH, and `upload` and `thumb` print one more line `on: HOST`. HOST makes the picture of `--thumb` and `thumb`. The view link is then valid on HOST, not on this computer: give the link and name HOST in the same reply. `artifactr --here <command>` uses the store of this computer for one call.

A line on standard error says when no server runs. The page is stored all the same; the user views it after `/servr start`.

To show a page, run `artifactr open SLUG` and give the user the printed URL. The CLI is the only way to show a page: start no local browser.

## Pick the picture

The automatic picture is the first screen of the page. Upload without `--thumb` when that screen shows what the page is about, as for a text report or a UI mockup. Give `--thumb` when it does not:

- The relevant visual is below the first screen: a benchmark page gets its result chart.
- The page loads a library or data from the network, or draws a 3D model or an STL file slowly: a screenshot of the finished page.
- The line `picture browser:` of `artifactr doctor` says `none` or `unknown`: a screenshot of any visual page.

Take your own screenshot from a headless browser run of the page: your own browser tool, or a headless Chromium of this computer with a 1280 x 800 window. Use a browser that you started yourself, never the browser of the user (its debugging port 9222). The list shows the picture in a 16:10 frame, at the full width: a tall picture shows its top. When the store host makes no pictures, `upload --thumb` stores the page with no picture and says so in one line, and `thumb` changes nothing.

## Exit codes

- 5: the secret scanner found a secret or a policy finding, or it could not run. Remove the finding from the file, then upload again. Never upload around the scan.
- 3: the server did not start or did not answer, or the remote computer did not answer. The file is then not stored, unless the connection ended after the remote computer finished: `artifactr list` shows it. Run `artifactr doctor` and report its lines.
- 2: a refused input, for example a wrong extension, a file over 10 MiB, a bad or unknown slug, a picture that is no PNG, JPEG or WebP file, or a port that another program uses. Give the message to the user.
