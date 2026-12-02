# The chat WebSocket

servr, the local server of `packages/servr`, has the section Chatr. Its thread page `/chat/t/<address>` shows the live chat of one terminal of the Herdr app. When the chat bridge of the Herdr app is installed, the page opens one WebSocket to servr. For each socket, servr starts the bridge as a child process and sends each line of the bridge to the page. A socket whose bridge does not start ends with `servr.closed`.

This document is the contract between servr and the page: the address, the sign-in, the refusals, the frames that servr makes, the frames of the page that servr passes to the bridge, the limits and the rules of the child process. The lines of the bridge follow the chat stream contract of the Herdr app, `docs/chat-stream.md`. The bridge and that contract come with the Herdr app, whose public repository is `tenant-herdr` on GitHub, in the same account as this repository. A release of the Herdr app whose `scripts/mods-local install` has no option `--with-chat-bridge` does not have the bridge yet. This kit does not distribute the bridge. This document does not repeat the lines of the bridge. [The Chatr section](../README.md#the-chatr-section) of the README says what the pages show.

## Address

```text
ws://127.0.0.1:<port>/chat/ws/<address>
```

- `<port>` is the port of servr (6790 by default). Through a port forward, use the local port of the forward. The page builds the address from its own location: `ws:`, its host and port, and the path.
- `<address>` is the address of a terminal of the Herdr app, as the list page `/chat` links it: one part, or two parts with one `/`, for example `t12` or `<machine>/t12`. Each part starts with a letter or a digit and holds only letters, digits, `.`, `_` and `-`. The whole address has at most 128 characters. Another path is no socket of servr (step 4 of [the refusals](#refusals)).
- servr listens on `127.0.0.1` only. It answers a request only from a loopback peer with a loopback name in the `Host` header (`127.0.0.1`, `localhost` or `[::1]`, any port), as for each page.

## Sign-in

- The socket needs a live admin session of [the login of servr](../README.md#the-login): the session cookie that the browser got from `/login`. The local CLI token of servr does not open a socket. A request with no live session gets 401, not a redirect to the login page, unless an earlier step of [the refusals](#refusals) refuses it.
- The request has exactly one `Origin` header. Its value must be `http://` and the value of the `Host` header of the request; case and spaces at the ends do not count. So the page also works through a port forward, where both headers name the local port of the forward. A page of another origin, of another loopback port, or of an `https` origin gets 403.
- A `Sec-Fetch-Site` header is not needed. When it is there, it must be one header with the value `same-origin`.
- The answer 101 renews the session cookie when the session is due for a new cookie, as each other answer of servr does.
- A socket lives only as long as the login session of its handshake. servr checks the session at each ping and before each command goes to the bridge. This check does not renew the session. A logout, a new admin key and the end of the session time end the session. servr then sends `servr.closed` with the reason `session_end`, and no waiting command goes to the bridge.

## Refusals

servr checks a request in this order, and the first check that fails gives the answer. Each refusal is a plain HTTP answer, and no bridge starts. The answer to a `HEAD` request has no body.

| Step | Check | Status | Body |
| --- | --- | --- | --- |
| 1 | A loopback peer and one `Host` header with a loopback name. | 403 | A text line. |
| 1 | No request of the public origin of the Walkr page (the key `walkrPublicOrigin`). Such a request never reaches the section. | 404 | The page "Not found". |
| 2 | The login of each page: a live admin session, or one `X-Tenant-Servr-Token` header with the local CLI token. A token header that is not valid, or more than one, fails also with a live session. | 401 | `{"error": {"code": "UNAUTHORIZED", ...}}` |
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

- A text frame goes to the bridge as one line when it is a command: one JSON object with the `type` `prompt.send` or `turn.stop`. servr writes the frame unchanged and adds one line feed. A frame with a raw line feed or carriage return byte, or with the number `NaN` or `Infinity`, is no command.
- servr checks no other field of a command. The bridge decides each command, and the chat stream contract defines its answer `command.result`. A client cannot count on one answer for each command: the bridge can give several commands one shared answer, or none (that contract says when). servr can also drop a command that waits for the bridge: from the moment that servr sends or gets a Close frame, or that the connection is lost, no byte that waits goes to the bridge. The same holds when the bridge closes its input. Match each answer to its command by `id`.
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

  The log never gets a line of the bridge, a frame of the page or an environment value.
- The list page `/chat` runs `herdr-chat-bridge list` as its own short child, with other limits. [The Chatr section](../README.md#the-chatr-section) of the README describes it.
