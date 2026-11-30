---
name: side-browser
description: Show a web page or a local HTML file in the browser block of the Herdr app, beside your terminal, with the side-browser command. Use in a terminal of the Herdr app (HC_TERMINAL_ID is set) to open a page, a mockup or a local dev server for the person, reload it after an edit, check it at phone, tablet or desktop width, read its address, title, load state and last error as JSON, or take a picture of it.
---

# side-browser

The `side-browser` command drives the `browser` mod of the Herdr app. It shows one page in a browser block of the window: the block that is shown, or a new block beside your terminal. It works only on the computer of the Herdr window, on Linux, in a Herdr app built with the `servo` feature.

## Start

1. Find the command. It has no link on `PATH`: call it by its path in the app home.

   ```sh
   SB="${HERDR_APP_HOME:-${XDG_CONFIG_HOME:-$HOME/.config}/herdr-app}/mods/browser/side-browser"
   if test -x "$SB"; then echo "side-browser found"; else echo "no side-browser command at $SB"; fi
   ```

   If it prints "no side-browser command", stop. Tell the person that the command is missing or cannot run, and that `scripts/mods-local install --with-browser` in the herdr-app checkout installs the browser mod. The command also needs `node`, and `herdr-app` on `PATH` or its path in `HERDR_APP_BIN`.
2. Run `"$SB" open <address or local file>`. The step is done when the command exits 0 and `url` in its output is your page.
3. Tell the person that the page is ready, and where it is.

## Commands

```sh
"$SB" open <address or local file> [--size fit|phone|tablet|desktop] [--timeout <ms>]
"$SB" reload [--timeout <ms>]
"$SB" size fit|phone|tablet|desktop [--timeout <ms>]
"$SB" state
```

- `open` loads the page in the browser block that is shown, wherever it is in the window (`placement` is `shown`). With no block shown, it splits the pane of your terminal (`$HC_TERMINAL_ID`) to the right with a new browser block and then asks the app to give the keyboard back to your terminal (`placement` is `split`). Without `HC_TERMINAL_ID` it splits the focused pane, and the keyboard stays where the app puts it.
- `reload` reloads the page. Run it after you change a file of the page.
- `size` sets the width of the page and reloads it, so that its CSS `@media` rules apply at once. `fit` fills the block; `phone` is 390, `tablet` 768 and `desktop` 1280 CSS px. In a narrower block the page keeps its width and scrolls to the side.
- `state` prints the state of the page.

Each command that gets its result prints the state of the page as JSON on stdout. `reload`, `size` and `state` need a shown browser block; without one they exit 1 with "no browser block is shown".

## The wait

`open`, `reload` and `size` wait for a confirmed result. A result is confirmed when the page has an error, when the view saw the page load and it is idle again, or when the page stayed idle for 1 second after the view took the command. `state` waits only until the view took it. One deadline holds for the whole command: 15 seconds, or `--timeout <ms>`; 5 seconds for `state`.

- Without a confirmed result by the deadline, the command prints no state, says why on stderr and exits 1. Run `"$SB" state` to read the page then.
- When another command reached the browser block before this one had its result, the command exits 1 in the same way.
- A page that starts to load late, about 1 second or more after the view took the command, can count as loaded with its old state. When `url` or `title` is not your page, run `"$SB" state` one more time. When `url` is still another address, the page went there (a redirect, for example): report that address.
- A later `state` that works does not make a failed `open`, `reload` or `size` a success.

## What open takes

| You give | It loads |
| --- | --- |
| An `http:` or `https:` address | The address |
| A bare host: `example.com`, `localhost:8000`, `127.0.0.1:3000` | `https://` and the text; `http://` for `localhost`, a name that ends in `.localhost`, `127.0.0.1` and `[::1]` |
| A `file:` address; a path that starts with `/`, `./`, `../` or `~/`; a relative path that exists; a bare name that ends in `.html` or `.htm` | The local file |

A text that starts with a scheme name and a colon is an address, also when a file of that name exists. `./about:blank` names the file. A relative path that exists is a local file, also when it looks like a host: with a file `example.com` in the current folder, write `https://example.com`.

A local file opens only when its folder is a subfolder of the home folder or of the app home. The real path counts: the command resolves each symbolic link and each `..` first. The page reads only files in the folder of the opened file and below it (the `folder` field): a page that loads `../style.css` gets no style. Keep each part of the page in the folder of the opened file or below it.

## Refusals

The command refuses before it asks the app. It writes `side-browser: refused (<kind>): <reason>` on stderr and exits 1.

| Kind | When | What to do |
| --- | --- | --- |
| `scheme` | An address with another scheme: `ftp://example.com/`, `data:`, `javascript:`, `about:` | Give an `http:` or `https:` address or a local file |
| `credentials` | A user name or a password in the address: `https://user:pass@example.com/`, also `user:pass@example.com`. The message does not repeat them | Give the address without them; the person signs in in the page. Never put a user name or a password in a command: remove them before you call `open` |
| `address` | A text that is no web address and no local file (`foo`); a `file:` address that names another computer | Give a full address or a path |
| `missing` | No file at the path. Each part of a path as written must exist: `./absent/../page.html` is missing | Correct the path |
| `not-a-file` | A folder | Name the HTML file in it |
| `outside` | A file directly in the home folder or the app home, a file outside both (for example in `/tmp`), or a file in `web-profile/` of the app home | For a page that you made for the person: put it in a project folder below the home folder. For a file in `web-profile/`: stop, do not copy it |

Other exits:

- Exit 1 when the state has an `error` (`open`, `reload`, `size`). The JSON is still on stdout: read `error`.
- Exit 1 when no browser block is shown and `HC_TERMINAL_ID` names a terminal that the window does not list. No pane was split. With a shown block, `open` does not check `HC_TERMINAL_ID`.
- Exit 1 with "cannot run" and the path of the app when the command cannot start the app. Set `HERDR_APP_BIN`, or put `herdr-app` on `PATH`.
- Exit 2 for a wrong argument. The message is on stderr.

## The state file

The view writes the state to `side-browser-state.json` in the app home each time it changes. The command prints these fields of it:

| Field | Value |
| --- | --- |
| `url`, `title` | The address and the title of the page |
| `loading`, `loadState` | `loadState` is `loading`, `error` or `idle` |
| `error` | The first line under the bar of the block, or null |
| `refused` | The page's own last refusal as `{ kind, scheme }` (a link to `ftp:`, for example), or null |
| `canGoBack`, `canGoForward` | `true` when the page can go back or forward in its history |
| `folder` | The local folder that the page can read, or null |
| `size`, `width` | The width preset, and its width in CSS px (null for `fit`) |
| `updatedAt` | The time of the write |
| `placement` | Only from `open`: `shown` or `split` |

The file also holds `token`, `handled` and `sawLoading`: the command waits with them. Every shown browser block writes the file, also when no agent uses the command. With more than one shown browser block, each one loads the page, and the file holds the state that was written last.

## See the page

The command reads no text of the page, and it does not click or type in the page. To see what the page shows, take a picture of the window and look at it:

```sh
"${HERDR_APP_BIN:-herdr-app}" shot <file.png>
```

It saves the current frame of the whole Herdr window as a PNG and prints its absolute path.

## The person acts in the page

The person does each click and each input in the page: each Submit, Send, Approve, Merge and Delete stays theirs. Tell the person what to press, then read the result with `"$SB" state` or a picture.
