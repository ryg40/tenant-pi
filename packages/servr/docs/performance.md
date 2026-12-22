# Servr performance

This page gives the method and the baseline numbers of the page weight and the times of each Servr page. A later change of the delivery or of a page compares with these numbers. Run the same method again after the change, on the same hosts.

The numbers are of two hosts:

| Host | Use | System | Servr code | Measured |
| --- | --- | --- | --- | --- |
| Development host | the local address only; a small artifact store (2 items) and no Travelr data | Debian 12, Python 3.11.2 | server process of `3a66edb6`; static files read from the checkout at `08416932` (only the Configuratr files differ) | 2026-12-07 |
| Public host | the public site, 138 artifacts, Travelr with 238 sessions (`page.json` 294,404 B) | Fedora 44, Python 3.14.10 | script run: the code of `3a66edb6` plus one change that was not on `main` on that date | 2026-12-07 |

<!-- edition:full -->
Full edition only. The public host also served the phone path of `tailscale serve`. The change of the script run was the one for the Chatr pull hold. The phone run used the same code plus the change for the phone answer to a pi question.
<!-- /edition:full -->

The data of a host decides most of the weight of the Travelr and Artifactr pages. So compare a host only with the same host.

## The measure script

[`scripts/servr_measure.py`](../../../scripts/servr_measure.py) measures the first view of each page with plain HTTP requests. It needs the running server and its CLI token.

```sh
python3 scripts/servr_measure.py            # a table
python3 scripts/servr_measure.py --json     # each file, each status and each run
```

- Pages: `/travelr`, `/artifactr` and `/configuratr`.
  In the full edition, also `/chat` and one thread page `/chat/t/<address>`. The thread is `--thread <address>`, or else the first thread link of the `/chat` page, a local pane first. <!-- edition:full-line -->
- Safety: the script sends GET only. Each request passes one allow-list: the pages and a file below `/static/`.
  In the full edition, also the Chatr files `/chat/manifest.webmanifest`, `/chat/host.css` and the icons. <!-- edition:full-line -->
  It never requests `/login`, a path below `/api/` or a path of `STATE_PATHS`, the paths whose request changes state: `/walkr` (that GET starts `walkr-compare`), `/_walkr/`, `/logout`, `/memory` and the write paths of Artifactr and Configuratr.
  In the full edition, also the push control. <!-- edition:full-line -->
  A link to another path is listed as skipped. A page or a file of a page that does not answer 200 stops the run with exit 3: a missing file would make a page look lighter. The script follows no redirect.
- Sign-in: the header `X-Tenant-Servr-Token` with the CLI token of `$XDG_STATE_HOME/tenant-servr/cli-token` (default `~/.local/state/tenant-servr/cli-token`). The host is a loopback address only. The script never prints the token.
- Files of a page: each `src` and `href` of a `<script>`, `<link>` or `<img>` tag of the HTML, then the static imports of each script and the `@import` lines of each style sheet, to the end. A dynamic `import()` is listed as lazy and not fetched. A file that more pages use is counted for each page: each page is a first view with an empty cache.
- Requests: the HTML and each file, one time each.
- Bytes on the wire (`wire B`): the bytes received on the socket, with the status line and the headers. The request sends `Accept-Encoding: gzip, deflate, br, zstd`, so a compressed answer counts with its compressed size.
- Bodies (`body B`): the bodies as sent, with no status line and no headers. Compare this column with a number of bodies only, for example a sum of file sizes.
- By type (`html`, `js`, `css`, `other`): the bodies as sent, split by content type.
- `gzip-9 B` (computed): the sum of each decoded body after gzip level 9. It shows what compression would give.
- Elements: the count of start tags (`<` and a letter) in the HTML of the first run. It does not count elements that a script adds.
- Time to first byte: from the connect to the first byte of the answer, as `time_starttransfer` of `curl`. Each page gets 3 GETs of its HTML (`--runs`). Run 1 is cold. Warm is the median of the other runs.
- A cold time is cold only when no other client loaded the page shortly before: the server keeps the Configuratr inventory for 60 s.
  It keeps the `/chat` list for 2 s. <!-- edition:full-line -->

<!-- edition:full -->
## The phone profile

Full edition only.

`scripts/servr_phone.py` loads each page in a Chromium-based browser over the DevTools protocol and measures the paint times, the blocking time, the requests, the bytes and the WebSockets. It needs a browser that the run may drive: a separate browser with its own profile, not the browser of a person. The baseline used Chrome/157.0.8103.78 on the public host, with Servr at `http://127.0.0.1:6790`.

```sh
python3 scripts/servr_phone.py --cdp 127.0.0.1:<devtools port> /chat /chat/t/<address> /travelr /artifactr /configuratr
python3 scripts/servr_phone.py --cdp 127.0.0.1:<devtools port> --json /chat     # each view, each file and each socket
```

| Parameter | Value |
| --- | --- |
| `--cdp` | the `host:port` of the DevTools endpoint of the browser, a loopback address (required) |
| pages | the paths to load: `/chat`, `/travelr`, `/artifactr`, `/configuratr` or a thread page `/chat/t/<address>` |
| `--host`, `--port` | the Servr address, a loopback address (default `127.0.0.1` and `6790`) |
| `--runs` | runs of each page (default 3) |
| `--window` | seconds after the load event (default 5) |

The script uses the standard library of Python only, and the login and WebSocket code of Servr from the same checkout. A copy runs elsewhere with the same folder layout: `scripts/servr_phone.py`, `scripts/servr_measure.py`, and `key_store.py`, `login.py` and `websocket.py` of `packages/servr/server/`.

| Setting | Value | DevTools call |
| --- | --- | --- |
| Viewport | 390 x 844 CSS pixels, device scale 3, mobile, touch with 5 points | `Emulation.setDeviceMetricsOverride`, `Emulation.setTouchEmulationEnabled` |
| User agent | `Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/157.0.0.0 Mobile Safari/537.36`, platform `Linux armv8l` | `Emulation.setUserAgentOverride` |
| CPU | 4 times slower | `Emulation.setCPUThrottlingRate` with `rate: 4` |
| Network | latency 562.5 ms, download 188,743.68 B/s (1,474.56 kbit/s), upload 86,400 B/s (675 kbit/s) | `Network.emulateNetworkConditions` |
| Focus | on: a browser window in the background paints only with it | `Emulation.setFocusEmulationEnabled` |
| Cache | on | `Network.setCacheDisabled` with `cacheDisabled: false` |
| Sign-in | a session cookie: one `POST /login` with the admin key of the store that the verifier of the server names, as the login form does | `Network.setCookie` |
| Blocked | each request to a path of `STATE_PATHS` of `scripts/servr_measure.py`, on any host and port, with the leading slashes folded to one, from the page and from each frame and worker that it starts | `Fetch.enable` on the browser session and `Fetch.failRequest`; `Target.setAutoAttach` with `waitForDebuggerOnStart`; a script in the page and in each frame and worker for WebSockets |

The network values are those of the Lighthouse mobile profile with DevTools throttling: a round trip of 150 ms times 3.75, 1.6 Mbit/s down and 750 kbit/s up, times 0.9.

Sign-in and safety:

- The script reads the admin key from its store and sends it only in the login form. It never prints the key or the cookie and writes neither to a file. One run makes one login try, so the throttle of the login never locks.
- The script never rotates the key and never requests `/logout`. The session of the run stays until it expires; no other session ends.
- One `Fetch` block for the whole browser fails each request to a blocked path before the request leaves the browser. It covers each page, frame and worker, and it stays while a page closes, so a `keepalive` fetch or a beacon at `pagehide` is failed too.
- Servr folds the leading slashes of a path to one, so `//logout` is `/logout`. The block, the WebSocket script and the check of each view fold them too.
- `Fetch` does not see a WebSocket. So a script that runs before the page, before each frame and before each worker refuses a WebSocket to a blocked path. A new frame, a worker and a service worker wait at their start until they have the script.
- A view that still reached a blocked path stops the run with exit 3. A request counts as blocked only when the block failed it; a request that failed after the server answered (for example a CORS error) reached the server.

Steps of one run:

1. A new browser context: an empty cache, no cookie and no service worker. Then the session cookie.
2. One navigation to a `data:` page.
3. The first view: the page, until the load event and 5 s more.
4. A repeat view of the same address in the same tab. This page does not report it: see [Limits](#limits).
5. The context is closed.

Each page gets 3 runs. The table gives the median of the 3 first views.

- Largest contentful paint (LCP) and first contentful paint (FCP): the last `largest-contentful-paint` entry and the `first-contentful-paint` entry of a `PerformanceObserver`, in ms from the start of the navigation.
- Total blocking time (TBT): for each long task of the `longtask` observer, the part after FCP and before the load event plus 5 s, less 50 ms. Lighthouse ends this window at the time to interactive, so its value can be lower.
- Requests: each HTTP request from the navigation to the load event plus 5 s. A WebSocket is not a request here; the tables name the sockets apart.
- Bytes: the sum of `encodedDataLength` of each finished request: the headers and the body as received.
- Elements: `document.getElementsByTagName('*').length` at the end of the view, with the elements that the scripts added.
- Sockets: each WebSocket of the view, the status of its handshake (101 opens it), and the time to its first frame: from the request of the page to the first frame that the browser receives, in ms. For a thread page, this is the time until the thread can show its first message.
<!-- /edition:full -->

## Baseline

### First view by the script, development host

Run at 2026-12-07T20:54:06Z, `--runs 3`.

| Page | Requests | Wire B | Body B | HTML B | JS B | CSS B | Other B | gzip-9 B (computed) | Elements | TTFB cold s | TTFB warm s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `/chat` | 14 | 321,191 | 316,973 | 17,589 | 202,337 | 95,396 | 1,651 | 77,862 | 344 | 0.7926 | 0.0010 | <!-- edition:full-line -->
| `/chat/t/<address>` | 13 | 244,368 | 240,461 | 8,852 | 134,562 | 95,396 | 1,651 | 63,215 | 171 | 0.0007 | 0.0004 | <!-- edition:full-line -->
| `/travelr` | 4 | 78,775 | 77,454 | 1,507 | 2,667 | 73,280 | 0 | 15,377 | 38 | 0.0007 | 0.0004 |
| `/artifactr` | 7 | 66,613 | 64,367 | 5,574 | 24,403 | 34,390 | 0 | 19,111 | 108 | 0.0018 | 0.0005 |
| `/configuratr` | 9 | 353,736 | 350,885 | 225,677 | 58,046 | 67,162 | 0 | 84,115 | 2,130 | 0.5752 | 0.0319 |

### First view by the script, public host

Run at 2026-12-07T20:54:10Z, `--runs 3`, from a copy of the script outside the checkout.

| Page | Requests | Wire B | Body B | HTML B | JS B | CSS B | Other B | gzip-9 B (computed) | Elements | TTFB cold s | TTFB warm s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `/chat` | 14 | 315,284 | 311,066 | 11,407 | 202,328 | 95,666 | 1,665 | 77,670 | 211 | 2.0988 | 0.0011 | <!-- edition:full-line -->
| `/chat/t/<address>` | 13 | 245,881 | 241,974 | 8,871 | 135,772 | 95,666 | 1,665 | 63,898 | 171 | 0.0010 | 0.0006 | <!-- edition:full-line -->
| `/travelr` | 4 | 750,160 | 748,837 | 672,890 | 2,667 | 73,280 | 0 | 83,400 | 11,133 | 0.0203 | 0.0160 |
| `/artifactr` | 7 | 214,249 | 212,001 | 153,208 | 24,403 | 34,390 | 0 | 37,132 | 2,254 | 0.0158 | 0.0049 |
| `/configuratr` | 9 | 340,042 | 337,191 | 217,987 | 55,037 | 64,167 | 0 | 81,773 | 2,093 | 0.2578 | 0.0267 |

<!-- edition:full -->
### Phone profile, public host

Full edition only for `scripts/servr_phone.py` and the `/chat` pages.

Runs from 2026-12-07T21:52:34Z to 2026-12-07T21:57:22Z, `scripts/servr_phone.py` with the defaults, signed in with a session.

| Page | LCP ms | TBT ms | FCP ms | Requests | Bytes | Elements | Sockets: status, first frame ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `/chat` | 1,924 | 0 | 1,924 | 14 | 325,504 | 204 | `/chat/rail/ws`: 101, 4,315 |
| `/chat/t/<address>` | 3,744 | 0 | 2,196 | 12 | 260,206 | 199 | `/chat/ws/<address>`: 101, 3,693 |
| `/travelr` | 1,920 | 0 | 1,920 | 4 | 758,095 | 11,270 | - |
| `/artifactr` | 1,680 | 30 | 1,680 | 8 | 214,624 | 2,283 | - |
| `/configuratr` | 2,488 | 28 | 2,488 | 9 | 340,042 | 4,126 | - |

- Each WebSocket answered 101 in each run. Each view sent GET only, and no request failed.
- The thread page paints its frame at 2.2 s (FCP). The socket opens after the load event (3.1 s); its first frame comes at 3.7 s, and the messages are the largest paint (LCP) right after it. A later change of the thread page compares its time to the first frame with this value.
- On the other pages LCP is FCP: the first paint already holds the largest element.
- TBT is low on each page: the long tasks are few and short, also at a 4 times slower CPU.
- `/travelr` paints at about 2 s, but its load event comes at about 4.6 s: the large HTML (about 680 KB in this run) is still on the way.

### App shell route and first-read preloads, development host

Runs on 2026-12-08 with two scratch Servr servers (`appPages: ["travelr"]`) on the same Travelr data copy (304,075 B, schema version 3), Chromium `Chrome/148.0.7778.96`, `scripts/servr_phone.py` phone profile (562.5 ms RTT, 4x CPU slowdown) and unthrottled desktop (1280x800), medians of 5 runs (1-minute host load 5.49 to 8.23).

- Before: `200.html` preloads only the 12 shell files; the browser waits for the shell to fetch the error node, then the route chunks and Effect Schema chunk, then `/api/v1/session` and `/api/v1/travelr/summary`.
- After: `servr build` writes `route-preloads.json` next to `200.html`, and the server adds an HTTP `Link` header with the matched route's first API reads (`rel=preload; as=fetch; crossorigin=anonymous`), route stylesheet (`rel=preload; as=style; crossorigin=anonymous`), and non-shell route modules (`rel=modulepreload`). `200.html` and its CSP script hashes stay unchanged.

| Profile | Page | View | State | LCP ms | FCP ms | TBT ms | Requests (wire / total) | Bytes on wire |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| Phone | `/travelr` | First | Before | 4,040 | 4,040 | 0 | 24 / 24 | 93,752 |
| Phone | `/travelr` | First | After | 3,312 | 3,312 | 0 | 24 / 24 | 94,332 |
| Phone | `/travelr` | Repeat | Before | 1,864 | 1,864 | 0 | 5 / 24 (0 `/_app/`) | 5,383 |
| Phone | `/travelr` | Repeat | After | 1,296 | 1,296 | 0 | 5 / 24 (0 `/_app/`) | 5,963 |
| Desktop | `/travelr` | First | Before | 140 | 140 | 0 | 24 / 24 | 93,752 |
| Desktop | `/travelr` | First | After | 128 | 128 | 0 | 24 / 24 | 94,332 |
| Desktop | `/travelr` | Repeat | Before | 76 | 76 | 0 | 5 / 24 (0 `/_app/`) | 5,383 |
| Desktop | `/travelr` | Repeat | After | 68 | 68 | 0 | 5 / 24 (0 `/_app/`) | 5,963 |
| Phone | `/travelr/repos` | First | Before | 3,956 | 3,956 | 0 | 22 / 22 | 86,876 |
| Phone | `/travelr/repos` | First | After | 3,124 | 3,124 | 0 | 22 / 22 | 87,342 |
| Phone | `/travelr/repos` | Repeat | Before | 1,836 | 1,836 | 0 | 5 / 22 (0 `/_app/`) | 5,383 |
| Phone | `/travelr/repos` | Repeat | After | 1,264 | 1,264 | 0 | 5 / 22 (0 `/_app/`) | 5,849 |
| Desktop | `/travelr/repos` | First | Before | 112 | 112 | 0 | 22 / 22 | 86,876 |
| Desktop | `/travelr/repos` | First | After | 108 | 108 | 0 | 22 / 22 | 87,342 |
| Desktop | `/travelr/repos` | Repeat | Before | 64 | 64 | 0 | 5 / 22 (0 `/_app/`) | 5,383 |
| Desktop | `/travelr/repos` | Repeat | After | 108 | 108 | 0 | 5 / 22 (0 `/_app/`) | 5,849 |

- Each API read (`/api/v1/session`, `/api/v1/travelr/summary`, `/api/v1/travelr/repos/<name>`, `/api/v1/travelr/initiatives/<id>`) went out once per view with zero console warnings.
- On the local HTTP/1.1 loopback server (6 connections per origin), all 23 subresources of `/travelr` start right after `200.html` finishes and complete in 4 connection batches (5 round trips total including `200.html`), cutting phone first-view LCP by 728 ms (4,040 to 3,312 ms) and repeat-view LCP by 568 ms (1,864 to 1,296 ms).
- Proposed phone first-view LCP mark for later app pages on the same profile: 3,600 ms or less (median of 5 runs), giving headroom above `/travelr` (3,312 ms) for pages up to the 120 KB wire limit while catching any missing route/API preload or extra HTTP/1.1 round-trip batch.

### The Artifactr app page, scratch store, development host

Runs from 2026-12-08T06:01:32Z to 2026-12-08T06:08:30Z, at a 1-minute load from 6.5 to 8.6. The worktree code of the app page of Artifactr. Two scratch servers on loopback ports, each with its own home and the same made-up store: 134 artifacts, 14 of them archived, 22 with no repo, and one Markdown page of 1.3 MB. One server has no `appPages` (the classic page); the other has `"appPages": ["artifactr", "travelr"]` and one `servr build`. Browser: Chrome/148.0.7778.96 headless, a scratch profile.

- Phone: `scripts/servr_phone.py --runs 5 /artifactr`, the profile above.
- Desktop: the same views with a viewport of 1280 x 800, device scale 1, no CPU slowdown and no network throttling.
- First view: a new browser context. Repeat view: the same address again in the same tab, with the cache of the first view.
- First view with the shell cached: a new context opens `/travelr` (another app page), then loads `/artifactr` in the same tab.
- Each cell is the median of 5 runs, with the range in brackets.

| Page | Profile | View | LCP ms | TBT ms | Requests | Bytes | Elements |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| classic | phone | first | 1,364 (1,360-1,424) | 0 (0-1) | 8 | 34,742 | 2,040 |
| classic | phone | repeat | 1,324 (1,324-1,328) | 0 | 9 | 33,590 | 2,040 |
| app | phone | first | 4,180 (4,176-4,196) | 0 | 24 | 101,275 | 284 |
| app | phone | repeat | 1,916 (1,900-1,944) | 0 | 25 | 9,405 | 284 |
| app | phone | first, shell cached | 2,636 (2,628-2,664) | 0 | 25 | 29,067 | 284 |
| classic | desktop | first | 104 (92-120) | 0 | 8 | 34,742 | 2,040 |
| classic | desktop | repeat | 80 (76-92) | 0 | 8 | 33,590 | 2,040 |
| app | desktop | first | 156 (144-216) | 0 | 25 | 101,544 | 414 |
| app | desktop | repeat | 108 (96-212) | 0 | 25 | 9,405 | 414 |
| app | desktop | first, shell cached | 152 (140-208) | 0 | 25 | 29,067 | 414 |

One state change, with the page open (Playwright, desktop window, no throttling): the CLI archives one live artifact, and the row leaves the page after 1.52 s in both forms.

| Page | Requests of the change | Bytes received |
| --- | --- | ---: |
| classic | `/api/state`, then the whole page `GET /artifactr` | 14,792 |
| app | `/api/state`, then `GET /api/v1/artifactr/changes?since=<state>` | 636 |

- Bytes received are the status line, the headers and the body of the answer. With the request (its headers carry the session cookie), the `changes` read is 1,197 B.
- Both forms read `/api/state` (269 B received) each 3 seconds, also when nothing changed. The table does not count this poll.
- The bytes of the app page are the shell (the same for each app page), the route chunk of Artifactr and the first page of items (about 7 KB for 120 items here). The repeat view loads the items again and takes the files from the cache.
- The phone LCP of the app page is later than the one of the classic page: the shell, the route chunk and the items read come one after the other, and each waits for the round trip of the profile. With the shell cached, the LCP is at 2.6 s.
- The element count of the app page is that of the rows in the window: the list draws only the visible rows. The phone window is smaller, so the phone count is lower than the desktop count.
- The repeat view grows with the titles and the file names of the first 200 items. The made-up titles are short; a store with long titles gives a larger repeat view.

### Route preloads on the Artifactr app page, development host

Runs on 2026-12-08 from 06:43Z to 06:49Z on one scratch server (`appPages: ["travelr", "artifactr"]`) with the made-up store of the section above and the Travelr data copy of the preload section (304,075 B). Chromium `Chrome/148.0.7778.96`, `scripts/servr_phone.py --runs 5`, medians with the range. "No Link" is the same build with `route-preloads.json` moved out of the build folder, so the server sends no `Link` header.

| Page | View | Link | LCP ms | Requests | Bytes | 1-minute load |
| --- | --- | --- | ---: | ---: | ---: | --- |
| `/travelr` | first | yes | 3,672 (3,640-3,940) | 26 | 96,066 | 14.7 to 17.5 |
| `/travelr` | repeat | yes | 1,308 (1,300-1,308) | 26 | 6,066 | 14.7 to 17.5 |
| `/travelr` | first | no | 4,604 (4,560-4,620) | 26 | 95,428 | 18.3 to 27.9 |
| `/travelr` | repeat | no | 1,892 (1,872-1,920) | 26 | 5,428 | 18.3 to 27.9 |
| `/artifactr` | first | yes | 3,336 (3,324-3,540) | 25 | 102,027 | 14.7 to 17.5 |
| `/artifactr` | repeat | yes | 1,328 (1,304-1,332) | 25 | 9,888 | 14.7 to 17.5 |
| `/artifactr` | first | no | 4,240 (4,208-4,248) | 24 | 101,221 | 18.3 to 27.9 |
| `/artifactr` | repeat | no | 1,936 (1,924-1,964) | 25 | 9,351 | 18.3 to 27.9 |

- `route-reads.json` names the first read of each Artifactr page with its query: `/api/v1/artifactr/items?state=live` and `?state=archived`. The preload target equals the URL of the client fetch, so the browser uses the preload.
- In each run with the `Link` header, `/api/v1/session` and `/api/v1/artifactr/items?state=live` went out one time. The repeat views loaded no `/_app/` file over the wire.
- The host load was higher during the runs with no `Link` header, so the "no" rows are not a measure at equal load. The earlier Artifactr section gives a first-view LCP of 4,180 ms for `/artifactr` with no preload, at a load from 6.5 to 8.6.

### The Chatr app page, made-up bridge, development host

Full edition only.

Runs on 2026-12-08 from 09:36Z to 09:40Z, at a 1-minute load from 19.7 to 8.7. The worktree code of the app page of the Chatr inbox. Two scratch servers on loopback ports, each with its own home and the same made-up chat bridge: 9 terminals in 4 groups and one coordinator of another machine. One server has no `appPages` (the classic inbox); the other has `"appPages": ["chat"]` and one `servr build`. Browser: Chrome/148.0.7778.96 headless, a scratch profile.

- Quiet data: no pane waits, so the open queue is empty and the first view stays on `/chat`. `scripts/servr_phone.py --runs 5 /chat`.
- Waiting data: 4 panes wait, 3 of them with a question card. Each blocked pane is an item of the open queue, so a cold start moves to the oldest item and `servr_phone.py` stops the view. These rows come from a DevTools script with the same phone profile and the start mark of the oldest mover set, as on a phone that already had the inbox open. Classic and app alternate run by run.
- The list cache of the server answers the last list and reads the next one in the background. So the first run of each data set drew the list of the other set; the LCP did not change.
- Each cell is the median of 5 runs, with the range in brackets. "First card" is the time from the start of the navigation to the first question card in the list (runs 2 to 5).

| Page | Data | View | LCP ms | First card ms | TBT ms | Requests | Bytes | Elements |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| classic | quiet | first | 1,400 (1,392-1,552) | - | 0 | 13 | 51,472 | 226 |
| classic | quiet | repeat | 1,376 (1,376-1,400) | - | 0 | 13 | 51,473 | 226 |
| app | quiet | first | 3,168 (3,128-3,212) | - | 0 | 30 | 69,636 | 244 |
| app | quiet | repeat | 660 (640-676) | - | 0 | 30 | 1,509 | 244 |
| classic | waiting | first | 1,384 (1,380-1,412) | 2,477 (2,475-2,483) | 0 | 13 | 51,663 | 360 |
| app | waiting | first | 3,152 (3,140-3,188) | 3,771 (3,754-3,790) | 0 | 30 | 69,763 | 378 |

The marks of the worker, from a DevTools script on the same two servers and in the same browser (no CPU slowdown):

| Mark | Result |
| --- | --- |
| Repeat visit (a new navigation, the phone network), local address | 4,340 B of page and static answers and 0 requests for build files before the first socket; the reads add 1,637 B |
| Repeat visit, serve host | 4,636 B and 0 requests for build files before the first socket; the reads add 1,789 B |
| First visit, critical path | 52,966 B br: the shell 40,402 B, the Chatr route files 12,111 B and `200.html` 453 B. `theme.css` and `chat-theme.js` of the head add 4,940 B br. |
| Network off | the shell from the cache and the line `offline`, 0 sockets, no exception and no policy error. The console names the failed reads. |
| Push tap | `ServiceWorker.deliverPushMessage` shows the notification. The tap of the worker moves the open inbox to the oldest open item, the same item as the cold start of the classic page. |
| A new build | the first read of an open page gets the new version; the page takes the new worker and reloads one time; the cache of the old build is deleted (2 of 2 runs) |
| Rollback | the first visit passes the classic page through the old worker, which takes the classic worker; from the next visit the classic page loads with no worker in the way. The cache of the old shell stays. |

- The repeat view of `servr_phone.py` counts the answers of the page only; the worker answers the build files from its cache. The worker then checks `/chat` and the static files of the head: `theme.css`, `chat-theme.js` and `chat-push.js` with their `ETag` (a 304 of 310 to 370 B each), `host.css` and `icon.svg` again in full (446 B and 1,157 B; Servr sends them with `no-store` and no `ETag`).
- The classic repeat loads the whole page again: the cache of a new browser context did not keep its files (see [Limits](#limits)).
- The first view of the app page is about 1.8 s later than the classic page, as for Artifactr: the shell, the route chunk and the read come one after the other, and each waits for the round trip of the profile. It is under the proposed mark of 3,600 ms for app pages. With the worker, the list draws at about 0.66 s.
- The question cards come from the live chunk after the list draws: one socket at a time, as on the classic page.
- Not measured: a real phone, the cold start with open items (the move to the oldest item leaves the inbox), and a host with more panes.

### The Walkr Compare page, scratch servers, development host

Full edition only for the phone benchmark script `scripts/walkr_phone.py`.

Runs on 2026-12-08 from 08:16Z to 08:26Z, 1-minute load 11.6 at the start and 8.1 at the end. `scripts/walkr_phone.py --runs 5 --window 3` (below), Chromium `Chrome/148.0.7778.96` headless, medians with the range. Three forms on scratch Walkr servers with the same made-up sessions (one Compare session of 3 HTML options, newest, and one Feedback session of 6 items): `classic` is the classic page; `app` is the SvelteKit app page (`walkr build`, source `19e2428998394818`); `nofw` is the same page bundled by Rolldown with no framework (minified, hashed names, stored `.br` and `.gz` files, 4 build files). "Direct" is the own port of the Walkr server with `Accept-Encoding: br, gzip`; "servr" is the pass of a scratch servr, which forwards `Accept-Encoding`. Bytes are the bytes on the wire of every request of the view (CDP `encodedDataLength`), also the API reads and the option frames. "Build files" is the share of `/_walkr/compare/_app/`.

| Form | Path | View | Phone LCP ms | Phone FCP ms | Requests | Bytes | Build files | Elements | Desktop LCP ms |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| classic | direct | first | 4,164 (4,148-4,188) | 1,944 | 12 | 343,182 | 0 | 125 | 88 |
| app | direct | first | 3,904 (3,900-4,112) | 3,348 | 17 | 104,529 | 80,732 | 141 | 100 |
| nofw | direct | first | 2,724 (2,724-2,840) | 1,488 | 8 | 69,650 | 44,782 | 124 | 80 |
| classic | servr | first | 2,852 (2,840-2,932) | 1,384 | 12 | 93,848 | 0 | 133 | 100 |
| app | servr | first | 3,920 (3,884-3,952) | 3,356 | 17 | 88,544 | 80,167 | 149 | 108 |
| nofw | servr | first | 2,656 (2,628-2,728) | 1,340 | 8 | 54,092 | 44,652 | 132 | 92 |
| classic | direct | repeat | 2,376 | 1,192 | 12 | 12,624 | 0 | 125 | 56 |
| app | direct | repeat | 1,796 | 1,220 | 18 | 4,615 | 0 | 141 | 60 |
| nofw | direct | repeat | 1,780 | 1,184 | 8 | 5,686 | 0 | 124 | 60 |
| classic | servr | repeat | 2,376 | 1,204 | 12 | 7,650 | 0 | 133 | 60 |
| app | servr | repeat | 1,804 | 1,228 | 18 | 4,555 | 0 | 149 | 60 |
| nofw | servr | repeat | 1,788 | 1,192 | 8 | 5,618 | 0 | 132 | 64 |

- Total blocking time was 0 ms in each view of each form, phone and desktop.
- Repeat view: the app and nofw forms load no build file over the wire (each from the cache); the classic page revalidates 9 files (304).
- The classic page through servr is smaller and faster than on its own port, because servr compresses the classic files and the Walkr server does not.
- Through servr with no `Accept-Encoding` forward (one run, same day): the build files were 89,275 B as servr gzip, and the app first view 97,649 B (phone), above the classic page (93,845 B). The forward gives the stored Brotli copies: 80,167 B and 88,544 B.
- The marks of the app page: first visit on the own port 104,529 B (phone) and 105,661 B (desktop) against 100,000 B: a miss by 4.5 % and 5.7 %. Through servr 88,544 B against 93,848 B: pass. Repeat requests for build files 0: pass. Repeat bytes 4,615 B against 12,624 B: pass. Phone LCP on the own port 3,904 ms against 4,580 ms (110 % of 4,164): pass. Through servr the phone LCP is 3,920 ms against 2,852 ms of the classic page: 137 %, a miss of the same 110 % rule on that path. TBT 0 against 0: pass.
- The app page paints late on the phone (FCP 3,348 ms against 1,944 ms): the fallback page, then the start and app entries, then the route node, then the API read. The nofw form loads the page code with the page and paints first in every phone row.

The command, with a separate headless browser on a loopback DevTools port and a new scratch folder:

```sh
python3 scripts/walkr_phone.py --cdp 127.0.0.1:<port> --scratch <new folder> --runs 5 --json <file>
```

The script needs a valid build of this checkout (`walkr build`). It builds the nofw form in a copy of the package inside the scratch folder, and starts and stops its own Walkr servers and servr instances there.

### The Walkr app page, speed round 1: preload

Two runs on 2026-12-08 with the same script, browser, sessions and options as the block above. "Base" is the app build of the source before this change (`19e2428998394818`), from 09:36Z to 09:47Z, 1-minute load 18.0 at the start and 55.1 at the end. "Round 1" is the app build with the preload (`309b860173ffb9fd`), from 09:59Z to 10:09Z, load 19.2 at the start and 29.6 at the end. The host load rose during both runs. Medians of 5 runs.

What changed in the app page:

- `walkr build` reads the Vite client manifest and writes a `modulepreload` link for each page node of the kit and for each static import of a node, and a `preload` link (`as="style" crossorigin`) for the CSS of the nodes. The fallback page then names the error node, the route node, the Pickr chunk and the route CSS at once; before, they waited for the start and app entries.
- An inline script of the fallback page starts the first read (`GET /_walkr/compare/api/history` with the page token) while the browser parses the page. The route gives its answer to the page code once. A `preload` link cannot carry the token header, so the server would refuse it. The page policy gets the hash of the new script; no `unsafe-*` source is added.

| Form | Path | Phone LCP ms, base | Phone LCP ms, round 1 | Phone FCP ms, base | Phone FCP ms, round 1 | Bytes, round 1 | Desktop LCP ms, round 1 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| classic | direct | 4,156 | 4,260 (4,156-4,332) | 1,936 | 1,984 | 343,282 | 104 |
| app | direct | 3,896 | 2,836 (2,708-2,892) | 3,340 | 2,756 | 104,957 | 108 |
| nofw | direct | 2,728 | 2,812 | 1,464 | 1,492 | 69,751 | 88 |
| classic | servr | 2,840 | 2,880 (2,860-2,924) | 1,364 | 1,404 | 93,946 | 136 |
| app | servr | 3,888 | 2,724 (2,716-2,904) | 3,328 | 2,688 | 88,970 | 220 |
| nofw | servr | 2,624 | 2,640 | 1,332 | 1,336 | 54,192 | 120 |

- The app page against the classic page of the same run, phone LCP: own port 67 % (base 94 %), through servr 95 % (base 137 %). The mark of 50 % is not reached on either path.
- Not worse: repeat view with 0 build requests, TBT 0 ms. The first view grows by about 325 B on each path (the links and the script). The own-port first visit stays above 100,000 B, as before.
- The waterfall of the phone first view (`--waterfall`): each request starts at about 600 ms, but 16 requests share the 6 HTTP/1.1 connections of one host, so they end in three waves at about 1,200, 1,850 and 2,600 ms. The route node and the Pickr chunk come in the last wave; the read starts at about 1,260 ms (after `/theme.css`) and waits for a connection until 2,440 ms. The paint follows at about 2,700 ms.
- Desktop rows are within noise of the base, except app through servr (220 ms against 108 ms), measured at the high load of the end of the run.

The command of both runs:

```sh
python3 scripts/walkr_phone.py --cdp 127.0.0.1:<port> --scratch <new folder> --runs 5 --json <file> --waterfall <file>
```

### The Walkr app page, speed round 2: one wave

Two runs on 2026-12-08 with the command of the block above. "Round 1" is the app build of round 1 (`309b860173ffb9fd`), from 11:34Z to 11:45Z, 1-minute load 22.5 at the start and 23.2 at the end. "Round 2" is the app build with one bundle (`9bedd861b48ee78f`), from 12:01Z to 12:11Z, load 22.6 at the start and 19.8 at the end. Medians of 5 runs.

What changed in the app page:

- The kit builds one JS file and one CSS file (`kit.output.bundleStrategy: 'single'` in `packages/walkr/app/vite.config.ts`), and the fallback page names both. The first view has 6 requests (the page, `theme.css`, `theme.js`, the JS, the CSS and the read): one wave of the 6 HTTP/1.1 connections of one host. Before, 16 requests ended in three waves.
- The script of the first read is the first element of `<head>`, before the stylesheets, so it no longer waits for `/theme.css`. It reads the page token from `<html>`, because the body is not parsed yet; the route copies the token to the body for the page code.

| Form | Path | Phone LCP ms, round 1 | Phone LCP ms, round 2 | Phone FCP ms, round 1 | Phone FCP ms, round 2 | Bytes, round 1 | Bytes, round 2 | Requests | Desktop LCP ms, round 2 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| classic | direct | 4,168 | 4,164 | 1,960 | 1,948 | 343,282 | 343,282 | 12 / 12 | 104 |
| app | direct | 2,712 | 1,908 | 2,692 | 1,868 | 104,956 | 114,801 | 17 / 7 | 112 |
| nofw | direct | 2,756 | 2,752 | 1,512 | 1,492 | 69,751 | 69,750 | 8 / 8 | 108 |
| classic | servr | 2,852 | 2,876 | 1,380 | 1,396 | 93,947 | 93,949 | 12 / 12 | 112 |
| app | servr | 2,704 | 1,816 | 2,680 | 1,796 | 88,972 | 99,247 | 17 / 7 | 96 |
| nofw | servr | 2,636 | 2,640 | 1,336 | 1,340 | 54,193 | 54,192 | 8 / 8 | 140 |

- The app page against the classic page of the same run, phone LCP: own port 46 % (round 1 65 %), through servr 63 % (round 1 95 %). The mark of 50 % is reached on the own port and not through servr (mark 1,438 ms).
- Not worse: repeat view with 0 build requests (phone repeat LCP 1,240 ms, round 1 1,768 ms), TBT 0 ms.
- Worse: the first visit grows by about 9,800 B on the own port and 10,300 B through servr. The one bundle holds the Feedback code that `src/compare.js` loads with a dynamic import; the split build left it out of the first view. Through servr the first visit is now above the classic page (99,247 B against 93,949 B).
- The waterfall of the phone first view: the subresources start at 595 to 650 ms. The read starts at 600 to 650 ms and ends at 1,200 to 1,250 ms, before the JS. The CSS ends at about 1,315 ms and the JS (81.6 KB) at 1,718 to 1,775 ms; the paint follows at about 1,800 to 1,900 ms. The wave is now limited by the bytes on the wire (about 96 KB through servr at about 184 KB/s), not by the connections.
- Not chosen: `'inline'`. The fallback page has `no-store`, so the JS and CSS in the page would go to the network again on each view, and the repeat view would grow from about 5,000 B to about 90,000 B. Not measured.

### The Walkr app page, speed round 3: the first view from the server

Two runs on 2026-12-08 with the command of the speed round 1 block. "Round 2" is the app build of round 2 (`cd6912a5b1430c68`), from 16:12Z to 16:23Z, 1-minute load 42.7 at the start (after a 15-minute wait for a load under 20) and 17.9 at the end. "Round 3" is the build with the first view from the server (`eb7c9126b089450b`), from 16:25Z to 16:35Z, load 8.6 at the start and 3.8 at the end. Medians of 5 runs.

What changed in the app page:

- The Walkr server draws the first view into the fallback page at each request: the markup of `src/compare.html` with the rows of the session list, at the marker `<!--walkr-page-->`. The rows come from the same code as the rows that the page code draws (`sessionRow` of `src/compare.js`), with each value escaped. With no session, or a read that fails, the server draws nothing and the app draws the page as in round 2.
- The route draws nothing when the page holds the drawn view. The page code takes over the drawn nodes; its first draw puts rows of the same size in the same place, so the browser records no later, larger paint.
- The Feedback code is not in the bundle again. The page code imports `/_walkr/compare/feedback.js`, the file of the classic page, when a Feedback session opens.
- The LCP element of the app page is the meta line of the first session row (`span.cmp-row-meta`, 2,112 px), in both rounds. In round 2 it painted after the JS; in round 3 it is the first paint, and the only LCP entry.

| Form | Path | Phone LCP ms, round 2 | Phone LCP ms, round 3 | Phone FCP ms, round 2 | Phone FCP ms, round 3 | Bytes, round 2 | Bytes, round 3 | Requests | Desktop LCP ms, round 3 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| classic | direct | 4,164 | 4,156 | 1,952 | 1,924 | 343,282 | 346,024 | 12 / 12 | 72 |
| app | direct | 1,904 | 1,476 | 1,872 | 1,476 | 114,720 | 103,091 | 7 / 7 | 84 |
| nofw | direct | 2,736 | 2,120 | 1,472 | 1,460 | 69,751 | 68,474 | 8 / 7 | 88 |
| classic | servr | 2,876 | 2,848 | 1,400 | 1,360 | 93,948 | 95,053 | 12 / 12 | 84 |
| app | servr | 1,812 | 1,336 | 1,784 | 1,336 | 99,170 | 87,544 | 7 / 7 | 88 |
| nofw | servr | 2,648 | 2,036 | 1,352 | 1,316 | 54,192 | 52,958 | 8 / 7 | 84 |

- The app page against the classic page of the same run, phone LCP: own port 36 % (round 2 46 %), through servr 47 % (round 2 63 %). The mark of 50 % is reached on both paths; through servr the margin is 88 ms (mark 1,424 ms).
- Not worse: the first visit is 103,091 B on the own port and 87,544 B through servr, below round 1 (104,956 B and 88,972 B) and below the classic page through servr. The bundle is 67,760 B br, against 81,296 B. Repeat view: 0 build requests, TBT 0 ms. The repeat view grows from about 5,000 B to about 6,800 B, because the `no-store` page now holds the drawn view (limit 12,824 B).
- The classic and nofw forms load the page code of `src/` too, so they also changed: the classic files grew by about 2,700 B (about 1,100 B through servr), and nofw no longer bundles the Feedback code. The classic page answer is the same.
- The waterfall of the phone first view through servr: the page ends at 590 ms (3,818 B), `/theme.css` at 1,242 ms, the CSS of the build at 1,289 ms, the read at 1,203 ms; the paint is at 1,336 ms. The JS (68 KB) ends at 1,615 ms, after the paint. On the own port `/theme.css` is not compressed (18,734 B) and ends at 1,431 ms; the paint is at 1,476 ms.

### The Walkr app page: the page chrome as Svelte components

Two runs on 2026-12-08 with `scripts/walkr_phone.py --runs 5 --window 3`, Chrome/148.0.7778.96 headless, both profiles and both paths. "Base" is `d5b363dd` (build `0fd1a830293d48a1`), from 22:44Z to 22:54Z, 1-minute load 5.54 at the start and 10.20 at the end. "Chrome" is the Svelte chrome build (`f6f75d1d061cb4ae`), from 23:24Z to 23:34Z, load 8.71 at the start and 8.73 at the end. Medians of 5 runs.

What changed in the app page:

- The page chrome (top bar, section band, workflow/renderer/view filters, theme picker copied from `packages/servr/app/src/lib/ThemeSwitch.svelte`, session list, session header and state line, alert banner, single-option tabs) moved from imperative DOM code to Svelte 5 components. The option stage, frames, Pickr overlay, A2UI decision panel and Feedback view stay plain JavaScript behind `WorkspaceHost.svelte`.
- The server-drawn first view (`<!--walkr-page-->`) stays. After bundle evaluation, the route yields one macrotask, reads the drawn rows, removes the static copy and mounts the Svelte tree synchronously with `flushSync`, keeping TBT at 0 ms with no flash and one LCP entry (`span.cmp-row-meta in #sessions`, 2,112 px).
- The bundle drops `compare.html?raw`, the classic DOM chrome updater (`globalThis.__WALKR_APP_ONLY__`), and the unused A2UI preview renderer (`compare-a2ui.js`, loaded at runtime on demand like `feedback.js`). Theme restoration runs in the head inline script before `/theme.css`, removing the `/theme.js` request on the app page (6 requests instead of 7).
- With the renderer A2UI stored, the first A2UI pane waits for four more files (`compare-a2ui.js`, `a2ui.js`, `pickr.js`, `frame-zoom.js`): on the phone profile 4.35 s instead of 2.46 s (time to the first `.a-pane`, own port, a session in the hash). The default renderer Current does not load them.

| Form | Path | Phone LCP ms, base | Phone LCP ms, chrome | Phone FCP ms, base | Phone FCP ms, chrome | Bytes, base | Bytes, chrome | Requests | TBT ms | Desktop LCP ms, chrome |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| classic | direct | 4,200 | 4,216 | 1,968 | 1,988 | 346,641 | 354,043 | 12 / 12 | 0 / 0 | 108 |
| app | direct | 1,512 | 1,480 | 1,512 | 1,480 | 103,144 | 101,820 | 7 / 6 | 0 / 0 | 104 |
| nofw | direct | 2,160 | 2,172 | 1,492 | 1,480 | 68,529 | 69,452 | 7 / 7 | 0 / 0 | 128 |
| classic | servr | 2,884 | 2,888 | 1,392 | 1,404 | 95,282 | 96,583 | 12 / 12 | 0 / 0 | 136 |
| app | servr | 1,380 | 1,356 | 1,380 | 1,356 | 87,649 | 87,490 | 7 / 6 | 0 / 0 | 136 |
| nofw | servr | 2,052 | 2,068 | 1,344 | 1,344 | 53,062 | 53,984 | 7 / 7 | 0 / 0 | 108 |

- The app page against the classic page of the same run, phone LCP: own port 35.1 % (base 36.0 %), through servr 47.0 % (base 47.9 %, 88 ms under the 50 % mark).
- First-visit bytes: own port 101,820 B (-1,271 B below round 3's 103,091 B; still above the old 100,000 B limit), through servr 87,490 B (-54 B below round 3's 87,544 B and 9,093 B below classic). Bundle: 219,013 B raw, 68,751 B br (base 216,918 B raw, 67,756 B br).
- Repeat view (phone): 0 build requests on both paths, 6,411 B own port (base 6,836 B) and 6,432 B through servr (base 6,833 B). TBT: 0 ms median on all profiles and paths. Elements at first view: 129 direct / 141 servr (base 131 / 143).

### The Configuratr app page, scratch settings, development host

Runs on 2026-12-08 from 08:59Z to 09:02Z. The worktree code of the app page of Configuratr. Two scratch servers on loopback ports, each with its own home: the kit of the worktree (10 groups, 49 catalog items, 48 skills, 51 explanations) and the same made-up settings of Pi, Claude Code and agy, Herdr role table and two skill links. One server has no `appPages` (the classic page); the other has `"appPages": ["configuratr"]` and one `servr build`. Browser: Chrome/148.0.7778.96 headless, a scratch profile. `scripts/servr_phone.py --runs 5 /configuratr`, the phone profile above, first views, medians with the range. The 1-minute load was 11.5 to 21.4 during the classic runs and 19.2 to 51.1 during the app runs.

| Page | LCP ms | TBT ms | Requests | Bytes | Elements |
| --- | ---: | ---: | ---: | ---: | ---: |
| classic | 1,656 (1,652-1,728) | 53 (50-101) | 9 | 89,129 | 4,341 |
| app | 3,272 (3,232-4,148) | 0 | 22 | 102,582 | 596 |

| Read | Body bytes | On the wire, phone run |
| --- | ---: | ---: |
| `GET /api/v1/configuratr/inventory`, local address | 47,086 | 10,833 |
| `GET /api/v1/configuratr/inventory`, public origin | 38,590 | - |
| `GET /api/v1/configuratr/explanations/x-claude-code` | 5,021 | - |

- The app page draws the Modules part at the first view. Elements in a desktop window: 596 at the first view, 1,214 with the Skills part open, 1,774 with each part open, and 4,412 with each explanation open. The skills table is not virtual: its 48 rows draw only when the part opens.
- The classic page holds the text of each explanation and of the module guide (about 112 KB of Markdown). The app page reads one explanation when it opens; the renderer files `/static/chat-markdown.js` and `/static/vendor/marked.umd.js` load with the first one.
- The phone LCP of the app page is later than the one of the classic page, as on the Artifactr app page: the shell, the route chunk and the inventory read come one after the other. The `Link` header preloads the inventory read.
- The local inventory is larger than the public one: it holds the facts of the edit controls.
<!-- /edition:full -->

## Limits

- Not measured: the public site through its proxy and its login.
  The phone run uses a desktop CPU with a slowdown factor, and it did not measure a real phone or the phone path of `tailscale serve` either. <!-- edition:full-line -->
- Not measured: a repeat view. In the new browser contexts of the agent browser, the cache did not keep the static files in a repeatable way: in some runs each file answered 304, in others most files loaded again. A repeat-view number of that run is not a baseline. <!-- edition:full-line -->
- The measure script counts the files that the HTML names and their static imports. A browser also loads what a script asks for after the start, for example `/api/state`.
  In the phone run, the browser also loaded `/chat/push/key`, and it did not load `/chat/manifest.webmanifest`. So the two request counts differ. <!-- edition:full-line -->
- Chrome does not send a Speculation Rules `prefetch` or `prerender` through `Fetch`, so the block does not stop it. No Servr page uses `speculationrules`. A view that still sends one stops the run with exit 3, after the request. <!-- edition:full-line -->
- A sandboxed `srcdoc` frame without `allow-same-origin` runs in its own process and does not wait for the debugger. A WebSocket that its script opens at once can leave before the script that refuses it. The frame has an opaque origin, so the WebSocket carries no session cookie. No Servr page has such a frame. <!-- edition:full-line -->
- The script tables and the phone table of the public host come from two states of the Servr code; see the table of the hosts. <!-- edition:full-line -->
- Each number is of one time and one data set. A host with more artifacts or Travelr sessions gives larger pages.
  A host with more panes gives a larger Chatr inbox. <!-- edition:full-line -->
