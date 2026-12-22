# The chat WebSocket

servr, the local server of `packages/servr`, has the section Chatr. Its thread page `/chat/t/<address>` shows the live chat of one terminal of the Herdr app. When the chat bridge of the Herdr app is installed, the page opens one WebSocket to servr. For each socket, servr starts the bridge as a child process and sends each line of the bridge to the page. A socket whose bridge does not start ends with `servr.closed`.

This document is the contract between servr and the page: the address, the sign-in, the refusals, the frames that servr makes, the frames of the page that servr passes to the bridge, the limits and the rules of the child process. The lines of the bridge follow the chat stream contract of the Herdr app, `docs/chat-stream.md`. The bridge and that contract come with the Herdr app, whose public repository is `tenant-herdr` on GitHub, in the same account as this repository. A release of the Herdr app whose `scripts/mods-local install` has no option `--with-chat-bridge` does not have the bridge yet. This kit does not distribute the bridge. This document does not repeat the lines of the bridge. [The Chatr section](../README.md#the-chatr-section) of the README says what the pages show.

## Address

```text
ws://127.0.0.1:<port>/chat/ws/<address>
```

- `<port>` is the port of servr (6790 by default). Through a port forward, use the local port of the forward. The page builds the address from its own location: `ws:`, its host and port, and the path.
- `<address>` is the address of a terminal of the Herdr app, as the list page `/chat` links it: one part, or two parts with one `/`, for example `t12` or `<machine>/t12`. Each part starts with a letter or a digit and holds only letters, digits, `.`, `_` and `-`. The whole address has at most 128 characters. Another path is no socket of servr (step 4 of [the refusals](#refusals)). A two-part (other-machine) address opens `/chat/t/<address>` or `/chat/ws/<address>` only when it matches `<machine>/t[0-9a-z]+` (machine name `[a-z0-9][a-z0-9-]{0,31}`) and appears with `role: "coordinator"` in the current `herdr-chat-bridge list`; otherwise servr answers `404` and starts no bridge (for `/chat/ws/<address>`, after sign-in and `Origin` checks).
- servr listens on `127.0.0.1` only. It answers a request only from a loopback peer with a loopback name in the `Host` header (`127.0.0.1`, `localhost` or `[::1]`, any port), as for each page. The host of the public origin (the key `publicOrigin`) is the other name that passes there. The serve host of `tailscale serve` (the key `tailnetServeHost`) passes only on the Unix socket `serve.sock` of the state folder of servr ([README](../README.md#the-serve-host-of-tailscale-serve)); the TCP port refuses it. On the socket, servr reads the serve host from `X-Forwarded-Host`, because `tailscale serve` sends `Host: localhost` to a Unix backend. Through `tailscale serve`, the address is `wss://<serve host>/chat/ws/<address>`.

## Sign-in

- The socket needs a live admin session of [the login of servr](../README.md#the-login): the session cookie that the browser got from `/login`. The local CLI token of servr does not open a socket. A request with no live session gets 401, not a redirect to the login page, unless an earlier step of [the refusals](#refusals) refuses it.
- The request has exactly one `Origin` header. Its value must be `http://` and the value of the `Host` header of the request; case and spaces at the ends do not count. So the page also works through a port forward, where both headers name the local port of the forward. A page of another origin, of another loopback port, or of an `https` origin gets 403. On the public origin of servr (the key `publicOrigin`), the value must be that origin exactly.
- A `Sec-Fetch-Site` header is not needed. When it is there, it must be one header with the value `same-origin`.
- The answer 101 renews the session cookie when the session is due for a new cookie, as each other answer of servr does.
- On the serve host of `tailscale serve` (the keys `tailnetServeHost` and `tailnetOwnerLogin`, [README](../README.md#the-serve-host-of-tailscale-serve)), the session is the header `Tailscale-User-Login`: exactly one, equal to the owner login. No cookie counts there. The request needs exactly one `Origin` header with the value `https://<serve host>` (case and spaces at the ends do not count), and the `Sec-Fetch-Site` rule above stays. At each ping and before each command goes to the bridge, servr reads the two keys again: when the serve host or the owner login is no longer the one of the handshake, the socket ends with `session_end`, and no waiting command goes to the bridge.
- Accepted risk R1: a process of the owner's own user can connect to the Unix socket, send the serve host in `X-Forwarded-Host` and a `Tailscale-User-Login` header itself, and then opens a socket with no login: the same reach as running the chat bridge. Processes of other users and containers reach only the TCP port, which refuses the serve host. A request with a loopback `Host` gets nothing from that header.
- On the public origin with the key `publicAuthentikUsers` ([README](../README.md#the-authentik-login-on-the-public-origin)), exactly one `X-Authentik-Username` header with a name of that key, from a client socket of the user of servr, is the session; then steps 2 and 5 pass with no cookie. The `Origin` rule of the public origin stays. At each ping and before each command goes to the bridge, servr reads the key again: when the name is no longer in it, the socket ends with `session_end`, and no waiting command goes to the bridge. A loopback `Host` and the socket of the serve host never read that header.
- A socket lives only as long as the login session of its handshake. servr checks the session at each ping and before each command goes to the bridge. This check does not renew the session. A logout, a new admin key and the end of the session time end the session. servr then sends `servr.closed` with the reason `session_end`, and no waiting command goes to the bridge.

## Refusals

servr checks a request in this order, and the first check that fails gives the answer. Each refusal is a plain HTTP answer, and no bridge starts. The answer to a `HEAD` request has no body.

| Step | Check | Status | Body |
| --- | --- | --- | --- |
| 1 | A loopback peer and one `Host` header with a loopback name, the host of the public origin (the key `publicOrigin`) or the serve host (the key `tailnetServeHost`). For the serve host, also exactly one `Tailscale-User-Login` header equal to the owner login; then steps 2 and 5 pass with no cookie. | 403 | A text line. |
| 2 | The login of each page: a live admin session, or one `X-Tenant-Servr-Token` header with the local CLI token. A token header that is not valid, or more than one, fails also with a live session. A request of the public origin with a token header fails. | 401 | `{"error": {"code": "UNAUTHORIZED", ...}}` |
| 3 | The method is `GET` or `HEAD`. | 405, with `Allow: GET, HEAD` | A text line. |
| 4 | The path is `/chat/ws/` and a valid address. | 404 | The page "Not found". |
| 5 | A live admin session. The local CLI token alone does not pass. | 401 | `{"error": {"code": "UNAUTHORIZED", ...}}` |
| 6 | The method is `GET`. | 405, with `Allow: GET` | A text line. |
| 7 | The `Origin` and `Sec-Fetch-Site` rules of the sign-in. | 403 | `{"error": {"code": "FORBIDDEN", ...}}` |
| 8 | `HTTP/1.1`, the token `websocket` in `Upgrade` and the token `upgrade` in `Connection`. | 400 | `{"error": {"code": "INVALID_REQUEST", ...}}` |
| 8 | Exactly one `Sec-WebSocket-Version` header with the value `13`. | 426, with `Sec-WebSocket-Version: 13` | `{"error": {"code": "INVALID_REQUEST", ...}}` |
| 8 | Exactly one `Sec-WebSocket-Key` header with the base64 form of 16 bytes. | 400 | `{"error": {"code": "INVALID_REQUEST", ...}}` |
| 9 | A free place: at most 4 sockets at one time, and none while servr stops. | 503 | `{"error": {"code": "BUSY", ...}}` |

A request that passes each step gets `101 Switching Protocols` with `Upgrade`, `Connection` and `Sec-WebSocket-Accept`. servr agrees to no extension and to no subprotocol.

## Frames

The socket uses RFC 6455 with text data frames only. servr sends each frame whole and unmasked. The page gets two kinds of text frames: the lines of the bridge, and the frames of servr. A frame of servr is one JSON object with a `type` that starts with `servr.`, and it has no `seq`.

### The lines of the bridge

- servr sends each line of the bridge as one text frame, unchanged, without its line end. servr does not read a line as JSON and adds no field: the `seq` of each line is the `seq` of the bridge.
- A line that is not valid UTF-8 ends the bridge, and the page gets `servr.closed` with `bridge_exit`.
- A line above 262,144 bytes with its line end ends the bridge, and the page gets `servr.closed` with `line_too_long`. The page does not get that line.

### The frames of servr

| `type` | Fields | When |
| --- | --- | --- |
| `servr.hello` | `v: 1`, `limits: {line_bytes: 262144, command_bytes: 65536}` | The first frame of each socket, before the first line of the bridge. |
| `servr.rtt` | `ms`: the round trip time of a ping of servr, in milliseconds, with at most two decimals | After each Pong that matches an outstanding Ping of servr (see [the limits](#limits)). |
| `servr.error` | `reason: "not_a_command"` | A text frame of the page that is no command (see below). The socket stays open. |
| `servr.closed` | `reason` | The last frame before servr closes the socket with a Close frame, code 1000. |

```text
{"type":"servr.hello","v":1,"limits":{"line_bytes":262144,"command_bytes":65536}}
{"type":"servr.error","reason":"not_a_command"}
{"type":"servr.closed","reason":"bridge_missing"}
```

The reasons of `servr.closed`:

| `reason` | When |
| --- | --- |
| `bridge_missing` | No `herdr-chat-bridge` is on the `PATH` of servr when the socket opens. |
| `bridge_exit` | The bridge ended or closed its output. Also: the bridge did not start, a line of the bridge is not valid UTF-8, or the commands that wait for the bridge are above their limit. |
| `line_too_long` | A line of the bridge is above its limit. |
| `ping_timeout` | No matching Pong came for 45 seconds. |
| `session_end` | The login session of the handshake ended. |
| `server_stop` | servr stops. |

A socket can also end with no `servr.closed`: the page closes it, the connection is lost, or a frame of the page breaks a rule of the WebSocket layer.

### The frames of the page

- A text frame goes to the bridge as one line when it is an allowed command: one JSON object with the `type` `prompt.send`, `turn.stop` or `question.answer` on loopback and on a socket admitted through the tailnet serve host (`tailnetServeHost`); or `prompt.send` or `turn.stop` on `publicOrigin`. An other-machine address (`/` in `<address>`) opens a socket only when the current bridge `list` gives it as a remote coordinator; that socket gets the same command set as a local one of its origin, and the bridge refuses a command when its stream cannot send (`hello` with `can_send` false). On `publicOrigin`, `question.answer` is refused with `servr.error` (`reason: "not_a_command"`) and never reaches the bridge; every other non-command frame is refused the same way on every origin. servr writes an allowed frame unchanged and adds one line feed. A frame with a raw line feed or carriage return byte, duplicate JSON object keys, an unpaired UTF-16 surrogate in validated text fields, or the number `NaN` or `Infinity` is no command.
- For `question.answer`, servr validates the shape and size before forwarding to the bridge (the bridge checks again against the live open question and terminal):
  - Total frame payload at most 16,384 bytes (16 KiB).
  - Exact top-level keys `type`, `id`, `item` and `answers`.
  - `id` is a non-empty string (at most 128 UTF-8 bytes, no NUL) or a safe integer (`-9007199254740991` to `9007199254740991`).
  - `item` is a non-empty string (at most 256 UTF-8 bytes, no NUL).
  - `answers` is an array of 1 to 12 objects. Each object has `question_index` (integer `0` to `11`, unique across `answers`), `selected` (array of 1 to 9 unique non-empty strings, each at most 1,024 UTF-8 bytes with no NUL), and optionally `custom_text` only when `null` (the bridge refuses non-null `custom_text`). No other key is allowed.
- For `prompt.send` and `turn.stop`, servr checks no other field. The bridge decides each command, and the chat stream contract defines its answer `command.result`. A client cannot count on one answer for each command: the bridge can give several commands one shared answer, or none (that contract says when). servr can also drop a command that waits for the bridge: from the moment that servr sends or gets a Close frame, or that the connection is lost, no byte that waits goes to the bridge. The same holds when the bridge closes its input. Match each answer to its command by `id`.
- Each other text frame goes to no bridge. The page gets `servr.error`, and the socket stays open. Only a text frame that passes the WebSocket layer reaches this check. A text frame that breaks a rule of the table below closes the socket and gets no `servr.error`.
- The client answers each Ping of servr with a Pong, as RFC 6455 asks. servr answers a Ping of the page with a Pong. A Close frame of the page with a valid payload gets the Close frame of servr with the code 1000, unless servr sent its own Close frame before. A valid payload is empty, or a status code that a Close frame can hold and then a reason in UTF-8 (RFC 6455, sections 5.5.1 and 7.4). A Close frame with a payload that is not valid gets the code of the table below, also unless servr sent its own Close frame before. servr never sends a second Close frame. Then the socket ends.
- The WebSocket layer closes the socket for a frame that breaks a rule. servr sends a Close frame with the code (none when it sent its own Close frame before), reads no more frames of the page and does not wait for the Close frame of the page. The bridge ends. servr checks the rows of the table in their order, and the first row that applies gives the code.

| Frame of the page | Close code |
| --- | --- |
| A binary frame. | 1003 |
| A frame in parts, a frame with a reserved bit, a frame with no mask, an unknown opcode, a control frame above 125 bytes, a length that is not in its shortest form, or a 64-bit length with its highest bit set. | 1002 |
| A text frame with a payload length above 65,536 bytes. servr refuses it as soon as it has the length field, and does not wait for the payload. | 1009 |
| A text frame that is not valid UTF-8. | 1007 |
| A Close frame with a payload of 1 byte, or with a status code that a Close frame cannot hold: below 1000, 1004 to 1006, 1015 to 2999, or above 4999. | 1002 |
| A Close frame with a valid status code and a reason that is not valid UTF-8. | 1007 |

## Limits

| Limit | Value | Effect |
| --- | --- | --- |
| Sockets at one time | 4 | One more handshake gets 503. A socket keeps its place until servr has finished its end: the close of the socket and the end of the bridge, or the grace time and the kill. |
| Text payload of the page | 65,536 bytes (`command_bytes` of `servr.hello`) | A text frame with a larger payload length closes the socket with code 1009, in the order of the table of close codes. |
| Line of the bridge | 262,144 bytes with its line end (`line_bytes` of `servr.hello`) | A longer line ends the bridge: `line_too_long`. |
| Commands that wait for the bridge | 262,144 bytes | More ends the bridge: `bridge_exit`. |
| Read threshold of the frames that wait for the page | 1 MiB | While more than 1 MiB waits for the page, servr reads no frame of the page, also no Pong. So a page that does not read can end with `ping_timeout`. |
| Ping | Every 15 seconds by default (a setting for tests can make it shorter), the first one at that time after the open | servr sends a Ping with a counter as its payload, and `servr.rtt` after a matching Pong. A matching Pong also drops each older Ping that has no Pong. A Pong that matches no outstanding Ping counts for nothing. |
| Pong | 45 seconds | With no matching Pong for 45 seconds after the open or after the last matching Pong, the socket ends: `ping_timeout`. |
| Grace time at the end of the bridge | 2 seconds | Then servr kills a bridge that still runs, and waits for it again. So the end can take longer than 2 seconds. |

servr reads more output of the bridge only when each earlier frame went out to the page. So a page that reads slowly also slows the bridge.

## The bridge as a child process

- servr looks for the program `herdr-chat-bridge` on its own `PATH` each time that a socket opens. So an install into a folder of that `PATH` needs no restart of servr. The `PATH` of servr is the `PATH` of the shell that ran `servr start`.
- servr starts one bridge for each socket: `herdr-chat-bridge stream <address>`, with the address as one argument and with no shell. An address never starts with `-`. A socket can open with no bridge: when servr finds no bridge, when the bridge does not start or when servr stops, the socket gets `servr.closed` (`bridge_missing`, `bridge_exit` or `server_stop`) and ends.
- The bridge gets only these environment variables, when they are set: `PATH`, `HOME`, the `XDG_*` variables, `LANG`, `LANGUAGE`, the `LC_*` variables, `CLAUDE_CONFIG_DIR`, `PI_CODING_AGENT_DIR`, `HC_SOCKET` and `HERDR_APP_HOME`. `servr start` gives servr the same variables, so a variable that is not in the shell of `servr start` does not reach the bridge. No other variable of servr reaches it.
- The bridge runs in its own process group. Its standard input is a pipe from servr, with one line for each command. Its standard error goes nowhere.
- When the socket ends for any reason, servr closes the standard input of the bridge, and the bridge ends. servr gives it 2 seconds of grace, and reads and drops its output in that time. Then servr kills the process group of a bridge that still runs (SIGKILL) and waits for it again. When servr stops, each socket gets `servr.closed` with `server_stop`, and each bridge has 2 seconds of grace from the stop.
- When the bridge ends first, the page gets each line of the bridge that ends with a line feed, and then `servr.closed` with `bridge_exit`. A last part of the output with no line feed does not go to the page. A process that the bridge left behind does not keep the socket open when it holds the output of the bridge.
- A page with a slow or lost connection can miss the last lines and `servr.closed`: servr does not wait for the page past the grace time.
- The log `server.log` gets these lines of a socket and its bridge:
  - The start of the bridge: the address and the process ID.
  - The stop of the bridge: the address, the process ID, the way it stopped and the exit code. The way is the end of its input, its own exit, or a kill.
  - A bridge that cannot start, or a socket that fails: the address and a short reason or the name of the error type.
  - A refused handshake: its request line and status, as for each plain HTTP answer, with the address in its path. A handshake that opens a socket gets no request line.
  - Each `question.answer` logs one line in `server.log` when its last byte goes into the pipe of the bridge, with the time, the pane address, the `item` (as `sha256:` and 12 hex digits when it is not a plain token of at most 128 characters) and the route `local`, `public` or `tailnet`, never the option labels, the `id` or other text. `prompt.send`, `turn.stop` and a refused frame get no line.

  The log never gets a line of the bridge, a frame of the page or an environment value.
- The list page `/chat` runs `herdr-chat-bridge list` as its own short child, with other limits, shows checked other-machine coordinators (`role: "coordinator"`, `<machine>/t[0-9a-z]+`) in their own group per machine below the local groups with a space and above the group `Other` (thread link, no peek, no inline answer, no screen link), and hides all other non-local terminals. [The Chatr section](../README.md#the-chatr-section) of the README describes it.

## Read-only screen fallback and PWA routes

In addition to `/chat`, `/chat/t/<address>` and `/chat/ws/<address>`, servr serves these read-only Chatr routes on loopback (behind the login) and through `tailnetServeHost` (behind `Tailscale-User-Login`) only. They are excluded from `PUBLIC_ROUTES`: on `publicOrigin`, each answers `404` and starts no bridge. On loopback, unauthenticated requests to `/chat/s/<address>` redirect to `/login`, while `/chat/screen/<address>` and the PWA asset routes return `401` JSON; non-`GET`/`HEAD` requests receive `405`:

| Route | Content-Type | Behavior |
| --- | --- | --- |
| `GET /chat/s/<address>` | `text/html; charset=utf-8` | Standalone read-only screen page for local panes with `chat: "none"`. Loads only `chat-theme.js` and `chat-screen.js`: opens no WebSocket and never runs `stream`; returns `404` for any address containing `/`. |
| `GET /chat/screen/<address>` | `application/json` | Runs only `herdr-chat-bridge screen <address>` with closed standard input (5 s timeout, 512 KiB JSON limit, at most 4 concurrent runs). Returns `{"v":1,"address":"...","text":"...","cut":false}`. Never sends keys or any other command; rejects addresses containing `/` with `403` (`other_machine`). |
| `GET /chat/api/list` | `application/json` | The derived inbox view as JSON (`v: 1`, `host`, local `groups` with coordinator links, remote coordinator `machines`, state pills, badges and validated `requests` of blocked rows, omitting permission `arg` and hidden remote rows), sharing `Terminals` (`LastResult` 2 s stale-while-refresh cache, 5 s timeout, 256 KiB limit) and `inbox_model` with `/chat`. Each `200` answer also carries four top-level freshness fields from the same `Snapshot`: `fetched_at` (ISO-8601 UTC with `Z`, matching the `#inbox-age` instant), `age_seconds` (whole number `>= 0`), `refreshing` (boolean), and `refresh_failed` (boolean only, never error text or code). Once a list is cached, `/chat/api/list` answers `200` from the last successful list and refreshes in the background after 2 s (keeping the last list with `refresh_failed: true` if a background refresh fails, while still returning `503` `bridge_missing` immediately when `herdr-chat-bridge` is absent). Because `/chat` shares `inbox_model`, the `GET /chat` HTML now validates a permission request as the bridge does, so a malformed request shows "in terminal" without the tool name. An absent `Origin` passes; a present `Origin` must match the server origin and `Sec-Fetch-Site` must be `same-origin` or `none` (`403` otherwise). Before a cached list exists, returns `503` (`bridge_missing`, `server_stop`, or `busy` if waiting for the first in-flight `list` child times out), `504` (`hc_timeout`) or `502` on bridge failure. |
| `GET /chat/api/hello` | `application/json` | Contract version (`v: 1`), `host` (`name`, `theme_color`, `icon_tint`), `bridge_installed`, enforced `limits` (`chat_sockets`, `command_bytes`, `line_bytes`, `request_bytes`) and active `features` (`list`, `queue`, `respond_answers`, `screen`, `thread_ws`, plus `owner_rail` when configured). Same admission and `Origin` rule as `/chat/api/list`. |
| `GET /chat/manifest.webmanifest` | `application/manifest+json; charset=utf-8` | Per-host Web App Manifest (`id`, `start_url`, `scope` = `/chat`, `display: "standalone"`) built from `chatPwaName` (default `"Herdr"`) and `chatPwaThemeColor` (default `"#1a1446"`). |
| `GET /chat/host.css` | `text/css; charset=utf-8` | Validated `--host-band` and `--host-tint` CSS variables from `chatPwaThemeColor` and `chatPwaIconTint` (default `"#ffd000"`), avoiding inline styles under `style-src 'self'`. |
| `GET /chat/icon.svg`, `/chat/icon-192.png`, `/chat/icon-512.png` | `image/svg+xml`, `image/png` | Per-host icons tinted with `chatPwaThemeColor` and `chatPwaIconTint`. |
| `GET /chat/sw.js` | `text/javascript; charset=utf-8` | Minimal install/activate service worker with `Service-Worker-Allowed: /chat` and `Cache-Control: no-cache` for Android Chrome PWA installation and Web Push (`push` shows title and body only, with the payload `tag` and `renotify` so one pane keeps one notification; `notificationclick` focuses an open Chatr page and sends it `{"type":"chat.oldest"}`, else opens `/chat`). Caches nothing and stores no pane text. |
| `GET /chat/queue` | `text/event-stream; charset=utf-8` | The open queue (`packages/servr/server/queue_front.py`): the waiting panes and the open owner-rail rows, the oldest first by the time at which servr first saw each, and the same time in the order of the inbox page. One `data:` line `{"v":1,"items":[...]}` at each change, and a comment line every 15 seconds. The session rules of `/chat/ws/<address>`; an absent `Origin` passes, another one gets `403`. At most 8 streams (`503` for one more). The stream ends with the session. |
| `GET /chat/push/key` | `application/json` | Returns `{"enabled": true, "publicKey": "..."}` when `SERVR_VAPID_PRIVATE_KEY` and `node` are available, else `{"enabled": false, "publicKey": null}`. Requires a live session on loopback or `Tailscale-User-Login` on `tailnetServeHost`; returns `404` on `publicOrigin`. |
| `POST /chat/push/subscribe`, `POST /chat/push/unsubscribe`, `POST /chat/push/held` | `application/json` | Stores (mode `0600`, max 4), removes, or (read only) checks one Web Push subscription. Requires a live session (not CLI token) or `Tailscale-User-Login`, exact `Origin` (`http://<Host>` or `https://<tailnetServeHost>`), `Sec-Fetch-Site` absent or `same-origin`, and `Content-Type: application/json` (<= 4096 bytes). Returns `404` on `publicOrigin` and writes nothing on any refusal. |

### Chatr PWA configuration keys and asset registration

- Configuration keys in `~/.config/tenant-servr/config.json` (validated by `chat_pwa_of` in `packages/servr/server/artifactr_store.py`; invalid or absent values fall back to safe defaults): `chatPwaName`, `chatPwaThemeColor`, `chatPwaIconTint`, `chatOtherHostUrl` (optional `https://` URL for the single other-host link on `/chat`; absent/invalid renders no link), and `chatOtherHostName`.
- Route table and admission (`packages/servr/server/servr_server.py`): `ROUTES`, `TAILNET_ROUTES`, `PUSH_POST_ROUTES` (not `PUBLIC_ROUTES`), `CHAT_ASSET_PATHS`, `/chat/api/` and `/chat/queue` (in `page_request`), and `STATIC` (`chat-theme.js`, `chat-cards.js`, `chat-inbox.js`, `chat-oldest.js`, `chat-push.js`, `chat-rail.js`, `chat-rail-state.js`, `a2ui.js`, `chat-screen.js`, plus existing `chat.css`, `chat.js`, `chat-markdown.js`, `vendor/marked.umd.js`, `vendor/highlight.min.js`).
- CSP (`packages/servr/server/servr_server.py`): `CHAT_POLICY` extends `PAGE_POLICY` with `img-src 'self'; worker-src 'self'; manifest-src 'self'`.
- Manifest and head links (`packages/servr/server/servr_server.py`): `CHAT_PAGE_HEAD` sets `viewport-fit=cover`, `<meta name="theme-color">`, `<script src="/static/chat-theme.js">`, and on loopback and `tailnetServeHost` adds `<link rel="manifest" href="/chat/manifest.webmanifest" crossorigin="use-credentials">`, `<link rel="icon" href="/chat/icon.svg" type="image/svg+xml">`, and `<link rel="stylesheet" href="/chat/host.css">`.
- Server logic and assets: `packages/servr/server/chat_front.py` (`Screens`, `Terminals`, `screen_page`, `manifest_bytes`, `host_css_bytes`, `icon_svg_bytes`, `icon_png_bytes`, `SW_JS`), `packages/servr/server/push_front.py` (`PushService`), `packages/servr/server/push_watcher.py` (`PushWatcher`), `packages/servr/server/queue_front.py` (`OpenQueue`, the route `/chat/queue`), `packages/servr/server/push_sender.mjs`, and `packages/servr/server/web/{chat-theme.js,chat-cards.js,chat-inbox.js,chat-oldest.js,chat-push.js,chat-rail.js,chat-rail-state.js,a2ui.js,chat-screen.js,chat.js,chat.css}`. On loopback and `tailnetServeHost` (never on `publicOrigin`), the inbox `/chat` opens one `/chat/rail/ws` socket when `ownerRailUpstream` is set and renders `owner-tasks:*` surfaces inside `#owner-rail-slot`; the thread's `#owner-rail-drawer-slot` stays empty in v1. On `publicOrigin`, Claude Code question cards stay read-only (no Send), matching `PUBLIC_COMMANDS`. In the phone rail client, sending a Button press never drops a `walkr_draftKey` draft because the proxy can drop stale revisions silently: a draft stays (detached when its field disappears) until `reset`, a `deleteSurface` without a same-frame `createSurface`, a covering non-root `updateDataModel`, or eviction at the 32-draft limit.

## The owner-rail WebSocket

When the configuration key `ownerRailUpstream` is set to `ws://127.0.0.1:<port>/a2ui` (loopback only, port 1 to 65535), servr exposes a second WebSocket route for the owner-task rail:

```text
ws://127.0.0.1:<port>/chat/rail/ws
```

Through `tailscale serve`, the address is `wss://<serve host>/chat/rail/ws`. `/chat/rail/ws` is excluded from `PUBLIC_ROUTES`: on `publicOrigin`, an admitted request gets 404. On loopback and `tailnetServeHost`, an unauthenticated request gets 401 (or 403 on an unadmitted host or serve host) before the route checks `ownerRailUpstream`, and an admitted request gets 404 when `ownerRailUpstream` is unset or invalid.

### Admission and session checks

`/chat/rail/ws` follows the admission, sign-in, `Origin`, `Sec-Fetch-Site` and refusal order of `/chat/ws/<address>` (loopback and `tailnetServeHost` only; excluded from `PUBLIC_ROUTES`), with the `ownerRailUpstream` check at step 4 (after host and login admission):

- A live admin session on loopback, or the serve host (`tailnetServeHost`) with the owner's `Tailscale-User-Login` header. An admitted `publicOrigin` request gets 404 before login or `ownerRailUpstream` checks. On loopback, an unauthenticated request gets 401 before the route checks `ownerRailUpstream`; the local CLI token alone gets 401 once the route is enabled.
- Exactly one matching `Origin` header (`http://<Host>` or `https://<serve host>`) and `Sec-Fetch-Site` absent or `same-origin`.
- At each ping, on frame receipt and again right before taking the per-upstream send lock, servr checks the session (or reads `tailnetServeHost` and `tailnetOwnerLogin` again) outside the hub lock. servr encodes the action frame before that final admission read, then under the per-upstream send lock checks shutdown and phone membership and performs the nonblocking first send. `leave()` and `stop()` take the same send lock, so an unsent press is either sent or removed, never both. A login or configuration change cannot be atomic with the socket send (the window is one admission read). When the session or tailnet admission ended, servr drops any queued action, sends `servr.closed` with `session_end` and forwards nothing; if admission or phone membership ends while an action frame is partly written, servr closes and reconnects the upstream without finishing that frame. Shutdown does not flush unsent actions.
- At most 8 client sockets may be open at one time; another gets 503.

### Shared upstream and downstream replay

- servr holds at most one upstream WebSocket to `ownerRailUpstream` for all connected phone clients and the internal members, the push watcher and the open queue (the producer allows 4 sockets in total).
- servr opens the upstream when the first client or internal member joins and closes it 5 seconds after the last client and member leave. While at least one Web Push subscription exists, the push watcher and the open queue each hold one internal hub membership (consuming no phone socket slot and never forwarding actions), so the shared upstream stays open; while a Chatr page listens to `/chat/queue`, and for 15 seconds after the last page leaves, the open queue holds its membership.
- The upstream handshake sends no `Origin` header, `Host: 127.0.0.1:<port>` and path `/a2ui`, with one total handshake deadline (2 seconds). servr pings the upstream every 30 seconds (before the producer's 2-minute idle timeout) and answers producer pings with masked Pongs.
- On an upstream drop or failed connect, servr clears its replay cache and component state, sends one status frame `{"type":"servr.rail","state":"reconnecting"}` to connected clients, and reconnects with exponential backoff (0.5 s to 15 s). On an unexpected hub error, servr logs one line, sends `{"type":"servr.rail","state":"reset"}` followed by `reconnecting`, and reconnects with backoff. On each new upstream connection, before forwarding the new snapshot, servr sends `{"type":"servr.rail","state":"reset"}` (telling clients to drop all rendered surfaces) followed by `{"type":"servr.rail","state":"connected"}`.
- Every A2UI text frame from the producer goes to every connected client unchanged (original bytes). Each client receives `{"type":"servr.hello","v":1,"limits":{"frame_bytes":16384}}` first, then the current `servr.rail` status frame, then either any cached surfaces or `{"type":"servr.rail","state":"no-replay"}` after `connected` when the replay cache is disabled.
- Replay cache: per surface, servr keeps the producer's frames as they arrived since the surface's last `createSurface` (one cached frame per producer frame per surface, in order, so each replay frame keeps valid A2UI batch boundaries) and drops them at `deleteSurface`, counting each cached frame's WebSocket framing cost (plus `servr.hello`, the status frame and the reserved termination frames) against a 1 MiB limit so a late joiner never trips `slow_client` on replay. On cache overflow from accumulated updates, servr clears the cache and reconnects the upstream for a fresh snapshot. When a snapshot alone exceeds the 1 MiB limit, servr logs once and serves live frames without replaying partial state (sending `{"type":"servr.rail","state":"no-replay"}` after `connected` to phones that join while the cache is off). While the cache is off, servr keeps held frames of surfaces that fit within the 1 MiB budget and re-enables replay automatically once all live surfaces are covered by held frames (for example after an oversized surface is deleted or replaced by a fresh `createSurface` that fits); if surviving surfaces have no held frames, servr keeps `no-replay` until fresh creates arrive, without reconnecting to force a snapshot.
- Output bounds: total outstanding bytes per socket (queued, in-flight and WebSocket output buffer bytes, including control frames) are bounded to 1 MiB for each phone client (exceeding it closes the phone with `servr.closed` `slow_client`) and 256 KiB for the upstream socket (exceeding it reconnects the upstream). Bounded room for `servr.closed` and the Close frame is reserved inside the 1 MiB phone output limit; when no room remains, servr closes the phone transport without queueing them.

### Upstream filter and logging

- Client frames must be masked, whole text frames of at most 16,384 bytes (16 KiB). Binary frames close with 1003, frames over 16 KiB close with 1009, and protocol errors close with 1002 or 1007.
- servr refuses JSON with duplicate keys at any level and forwards the original text frame bytes to the producer only when it is a JSON object with exactly the keys `version` (`"1.0"`) and `action`, whose `action` has only the keys `name`, `surfaceId`, `sourceComponentId`, `timestamp` and `context`, where:
  - `surfaceId` starts with `owner-tasks:`, uses only visible ASCII characters within the 140-character limit, and matches a live surface currently held by the hub;
  - `sourceComponentId` is a rendered `Button` reachable in the hub's current component set for that surface (from the received `createSurface` and `updateComponents` frames) and `name` equals that Button's event name (`choose`, `other`, `toggle`, `confirm`, `send`, `close`);
  - every literal value of that Button's context is present with equal value, and every other context key is a key that the Button binds with `@path`.
- Every other text frame (including one that does not parse as JSON) is dropped and never forwarded, keeping the phone socket open.
- For each action whose last byte is written to the upstream socket, servr writes one line to `server.log` with the timestamp, the action name and the surface id (`rail: action <name> <surfaceId>`), never drafts or other text.

## Web Push delivery

- **Key and setup**: set `SERVR_VAPID_PRIVATE_KEY` (unpadded base64url of the raw 32-byte P-256 private scalar) in the environment of `servr start`. Generate and store one per host with `--keep-existing` so a rerun cannot replace an active key:

  ```sh
  servr push-keygen | bw-session-update.sh --keep-existing SERVR_VAPID_PRIVATE_KEY
  ```

  servr derives the public key once at startup via Node's `crypto` (private key on stdin, bounded time), caches it in memory, and writes no private key file in the repository or in its data directory. Like the owner's other host secrets, credsync (`bw-session-update.sh`) renders `SERVR_VAPID_PRIVATE_KEY` in plaintext into the managed shell rc file. Without a valid `SERVR_VAPID_PRIVATE_KEY` or without `node` on the server's `PATH`, push is off (`GET /chat/push/key` returns `{"enabled": false, "publicKey": null}`, `POST /chat/push/subscribe` returns `503` and writes nothing, and the inbox header menu shows `Push is off on this host`).
- **Key rotation**: to replace an active VAPID key, (1) turn Notifications off on each subscribed phone (if browser `unsubscribe()` fails, the switch stays on with a retry prompt), (2) run `servr push-keygen | bw-session-update.sh SERVR_VAPID_PRIVATE_KEY` (without `--keep-existing`), reload the shell rc file, and restart `servr`, and (3) turn Notifications on again on each phone (`chat-push.js` compares any existing browser subscription's `applicationServerKey` with the server's public key and resubscribes when it differs).
- **Routes**: `GET /chat/push/key`, `POST /chat/push/subscribe`, `POST /chat/push/unsubscribe`, `POST /chat/push/held`. Excluded from `PUBLIC_ROUTES` (`404` on `publicOrigin`); admitted on loopback (live browser session; CLI token alone gets `401`) and on `tailnetServeHost` (owner `Tailscale-User-Login`). The `POST` routes require exact `Origin` and `Sec-Fetch-Site` (`same-origin` or absent).
- **Allowed endpoints and subscriptions**: only subscription endpoints whose origin is `https://fcm.googleapis.com` (default HTTPS port 443, no userinfo, no redirects) are accepted, enforced at subscribe time and again before each send. Subscriptions are stored at `<state_dir>/push-subscriptions.json` with mode `0600`, at most 4 entries (newest kept). A `404` or `410` status from the push service drops that subscription automatically.
- **Sender and encryption**: `packages/servr/server/push_sender.mjs` uses only built-in `node:crypto` and `node:https` (no npm dependency). servr runs it as a child process with a 10 s timeout and sends one JSON job on stdin (never putting the private key in argv or the child environment). Payloads are encrypted with RFC 8291 `aes128gcm` and authenticated with an RFC 8292 VAPID ES256 JWT whose `sub` is `https://<tailnetServeHost>` (never an email address). `node:https` does not follow HTTP redirects.
- **Service worker and switch**: `/chat/sw.js` shows only `title` and `body` on `push` (one notification per pane through the payload `tag`), on `notificationclick` focuses an open Chatr page (the inbox, a thread or a screen page) and sends it `{"type":"chat.oldest"}`, so that the page moves to the oldest open item at that moment, not to the item of the notification (`packages/servr/server/web/chat-oldest.js`; no move while a draft or a send could be lost), or opens `/chat` in a new window, whose cold start moves there; it keeps no cache. On turn-on, `chat-push.js` compares an existing browser subscription's `applicationServerKey` against the server's public key and unsubscribes/resubscribes when it differs. Whenever browser `unsubscribe()` fails on turn-off (even if `/chat/push/unsubscribe` succeeded), the switch stays on with a retry prompt. On each load of the inbox, the switch asks `/chat/push/held` (read only) and shows on only when the browser subscription has the current key and the server holds it, because the server keeps only the newest 4 subscriptions and its store can be lost. Only a turn-on adds a subscription.
- **Internal delivery API**: `server.push.send_push(kind, pane_name)` (reusing startup VAPID derivation) delivers `{"title": "<chatPwaName>", "body": "<pane name>: <kind>"}` where `kind` is `question`, `permission`, `auth`, `waiting` or `owner row`. With a pane address (`pane_key`, passed by the watcher), the payload also has `"tag": "pane:<16 hex digits>"` from the SHA-256 of the address, the same for every kind of one address, so a new push replaces the old notification of that pane address and alerts again. Without an address, there is no tag. No agent text, question text or file path enters the payload.
- **Push watcher and rate limits (`packages/servr/server/push_watcher.py`)**:
  - Runs a background watcher (one poll thread and one off-loop delivery thread with a small bounded queue of 32 items) only while push is on (`SERVR_VAPID_PRIVATE_KEY` valid and `node` present) and at least one subscription is stored; stops when the last subscription is removed (or dropped on 404/410) and on server stop (bounded join), cancelling any active sender child and starting no new endpoint send after stop. Subscription changes and watcher state are serialized under one lock; when a start is needed while an old watcher or sender is still stopping, a pending start launches the replacement once the old threads exit.
  - **Waiting panes**: polls `herdr-chat-bridge list` every 10 seconds measured from poll start as a one-shot child process (5 s timeout, 256 KiB output limit; not a chat WebSocket and does not count against the 4-socket pool). Delivery runs off the poll loop and due polls run ahead of queued rail events; a `blocked` wait shorter than one 10-second poll interval can still be missed. Bridge leader exit is observed without reaping (`waitid(..., WNOWAIT)`), and on stop or timeout the bridge process group is signaled and its stored ID cleared under one lock before the leader is reaped. Watches local panes and checked other-machine coordinator panes (`role` `coordinator`, `<machine>/t[0-9a-z]+`); other non-local panes stay out. The first successful poll records current state and pushes nothing. A pane whose state transitions to `blocked` triggers one push for that episode (`question`, `permission` or `auth` when the bridge reports `kind`, else `waiting`; remote coordinator pushes use `<machine> / <name>: <kind>`); no repeat while it stays `blocked`, and a new episode after leaving `blocked`.
  - **New owner rows**: when `ownerRailUpstream` is configured, the watcher joins `RailHub` as an internal member (no own producer socket, no phone admission, no phone socket slot, never sends an action; keeps the shared owner-rail upstream open while a subscription exists, and `RailHub` sends the `rail-sync` barrier ping only when an internal member is joined). The snapshot at join pushes nothing; the initial `rail-sync` wait is bounded to 10 seconds, after which servr logs once and leaves owner-row alerts off for that connection. Each new row key not yet seen in this server run pushes `owner row` with the coordinator pane name; seen keys are capped at 10,000 entries (evicting least-recently-seen first), so after more than 10,000 distinct keys in one server run an evicted key can alert again if redrawn. Off when `ownerRailUpstream` is unset or invalid.
  - **Rate limits**: at most 1 push per pane per 60 seconds and 20 pushes per hour in total, checked when each event's delivery starts (once per event, not per phone); excess pushes (or events when the bounded delivery queue is full) are dropped and a drop count is logged in `server.log`.
- **What leaves the host**:
  - **Encrypted notification text**: the `aes128gcm`-encrypted payload (`title` and `<pane name>: <kind>`).
  - **Visible to the push service (`https://fcm.googleapis.com`)**: the subscription endpoint, `TTL`, request timing, and the signed (unencrypted) VAPID JWT claims (`aud`, `exp`, and `sub`, including the tailnet host `https://<tailnetServeHost>`) plus the VAPID public key.
- **Tailnet conditions (R4)**: Web Push on a tailnet-only origin requires (1) Tailscale HTTPS certificates enabled on the tailnet (the `.ts.net` host name enters the public certificate transparency log), (2) outbound HTTPS access from the host to the browser's push service, and (3) Tailscale enabled on the phone when the notification is tapped.
