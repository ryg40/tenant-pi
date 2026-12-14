# agy-codemode

The codemode MCP server of the kit for Antigravity CLI (`agy`). The model writes a script that calls the MCP tools of the servers of a Pi profile. Only the output of the script reaches the model, and the `agy` prompt lists no tool of those servers. `scripts/kit_agy.py` installs it with the modules `agy` and `mcp-codemode` (see [the agy component](../agy/README.md#codemode)).

## The two tools

| Tool | `agy` rule | What the server does |
| --- | --- | --- |
| `codemode_read` | allow: `mcp(codemode/codemode_read)` | Runs the script. The first call of a tool that is not on the read-only list is refused at run time: the tool does not run, the script stops, and the result tells the model to call `codemode` with the same script. |
| `codemode` | none, so `agy` asks each time | Runs the script with each tool of the listed servers. |

Both take one argument, `script`: raw JavaScript that runs as the body of an async function in the QuickJS sandbox of `@earendil-works/pi-codemode`, the engine of the Pi `codemode` tool. A script calls a tool as in Pi: `await tools.mcp__<server>__<tool>({ ...args })`. The call resolves to the `CallToolResult` of the server (`content`, `structuredContent`, `isError`), also for a tool error. The tool names are those of Pi (`createMcpToolName` of `@earendil-works/pi-mcp`). `ALL_TOOLS`, `searchTools(query, { limit, namespace })`, `describeTool(name)` and `describeNamespace(server)` find tools; they are not tool calls, so `codemode_read` refuses none of them. `text()`, `console.log()`, `image()` and `return` give the output. A first line `// @options: {"timeout_ms": 60000, "max_output_tokens": 2000}` sets the deadline (default 120000 ms; it starts with the call and also covers the wait for the servers, and a cancel of `agy` ends that wait) and the size of the result text (default 10000 tokens, about 4 characters each; a longer text keeps its start and its end).

A script has no file system, network, timers, process, shell or environment: it can only call the tools of the listed servers. The credentials of the servers (`env` and `headers` values) stay in the server process.

The server removes the secret values that it holds from each free text that goes back to `agy`: the text of a result, an error message and a tool description. These values are each resolved `env` and `headers` value of a listed server, each environment value in such a value, and each word of it (the token of `Bearer <token>`). Each such value becomes `[secret removed]`; a value shorter than 8 characters stays, so that normal words do not break, and so does a value that is part of a tool name of this server (`codemode_read`, `codemode`), a public word. The protocol fields stay as they are: request ids, method names, tool names, input schemas, annotations and the other fixed fields. The same values leave the lines on standard error and in the log. A server that does not connect gets only its name and a short fixed reason in the description and in the result of a failed script; the error message, which can hold an excerpt of an HTTP error body, goes to standard error. The server changes nothing else in the result of a listed tool: what a listed tool returns is its contract. A secret that the server does not hold (for example a token that a gateway returns in a result) is not removed.

The description of `codemode_read` declares the tools of the connected servers (name, arguments, read-only mark), so the model needs no discovery code in the script. `agy` loads the two tools lazily: its prompt lists only the two names, and the model reads the description from `~/.gemini/antigravity-cli/mcp/codemode/<tool>.json` when it uses a tool. The description of `codemode` is short and points to `codemode_read`. `tools/list` waits up to 10 seconds for the servers; a server that is not ready then is one line in the description, and a script waits for it up to its deadline.

## The approval card of `codemode`

The card of `agy` shows only `codemode/codemode`, not the script. Press `ctrl+o` while the card is open: the history expands, and the call line shows the script as JSON, with the card still below it. Press no other key before: the first key can answer the card. Then answer with option 1 (allow this call) or option 2 (this conversation). Never choose option 3: it writes `mcp(codemode/codemode)` to `permissions.allow` of `~/.gemini/antigravity-cli/settings.json`, and `agy` then asks for no later script. `kit_agy.py plan` and `apply` report such a rule.

## Files

```sh
node server.mjs --list <list file> --mcp <profile>/mcp.json [--log <file>]
```

- `--list`: the list file of the host, `~/.gemini/config/tenant-kit-codemode.json`. The owner edits it; the installer writes it only when it is absent.

  ```json
  {
    "version": 1,
    "servers": ["okknow", "donsetch", "grep"],
    "readOnly": {
      "okknow": ["search", "audit", "links", "history"],
      "donsetch": ["web_fetch", "web_search"],
      "grep": ["searchGitHub"]
    }
  }
  ```

  `servers` names the servers of `mcp.json` that a script reaches. `readOnly` names, per server, the exact tool names that `codemode_read` runs. There is no pattern: a tool that is not named asks, also a new tool of a server. The `readOnlyHint` of a server is not used. The values above are the defaults: the `grep` search tool, four `okknow` tools, and the two `donsetch` tools that only fetch. `okknow` `exec`, `donsetch` `web_crawl` (it can forget stored sites) and `web_screenshot` (it writes a file on the server) ask.
- `--mcp`: the `mcp.json` of the Pi profile. The server reads only the entries that the list names, with the rules of Pi: stdio (`command`, `args`, `env`, `cwd`) or streamable HTTP (`url`, `headers`); `${NAME}` and `$NAME` are environment values, a value that starts with `!` is a shell command, and a leading `~/` in `command`, `args` and `cwd` is the home folder. A `!` command runs in its own process group and does not block the server: a request waits for it only until its own deadline or cancel. After 10 s, or at shutdown, the server ends the command and each child of it with `SIGKILL`; a failed command gives no value. A listed server that is absent, invalid, disabled (`"enabled": false`) or hidden gets no connection and one line in the result. A server whose connection fails gets one line with its name and a short fixed reason. A tool with `hidden` exposure in `toolExposure` is not reachable.
- `--log`: one JSON line per call, with the script and the outcome. The folder must exist: the server makes no folder (Node 22.22.2 loops in a recursive `mkdirSync` under `/proc`).

A bad argument or a bad file gives one line on standard error and exit 2.

## Limits

- No OAuth: an HTTP server that needs a Pi sign-in (`/mcp login`) and has no `Authorization` header does not connect.
- No `store()` across calls: `load()` gives `undefined`, and a stored value is dropped at the end of the script.
- Resources (`list_mcp_resources`, `read_mcp_resource`) are not offered.
- A line on standard input is at most 4 MiB. The server drops a longer line and answers with one error (`-32600`, no id).
- The server sets no limit on parallel requests.
- At shutdown (the end of standard input, `SIGINT` or `SIGTERM`), the server closes each upstream at once, also one that still connects or already closes after a failed connection. A stdio upstream gets 0.5 s after the end of its stdin, then `SIGTERM`, then `SIGKILL` 1 s later; the server exits when each stdio upstream has exited, at the latest 2.5 s after the start of the shutdown.

## Tests

```sh
npm ci --ignore-scripts
npm test
```

The tests start `server.mjs` with a scratch list file, a scratch `mcp.json` and the fake upstream server `tests/fixtures/fake-upstream.mjs`. They check that `codemode_read` refuses a tool outside the read-only list (also through a search and a computed name), that no later call reaches a server after a caught refusal, that a server outside the list is not reachable and never starts, that a script reads no file, network or environment value, that a secret `env` value of an upstream entry is in no result, error text or tool description, and that the error body of a failed HTTP connection is in no tool description. The only network is a local HTTP server of the test on `127.0.0.1`.

## Not verified

- An `agy` session with this server and the real servers `okknow`, `donsetch` and `grep`; the token cost of the descriptions in such a session.
- That `agy` passes its environment to the server, so that `${NAME}` values resolve.
- How a long script shows on the open card after `ctrl+o`.
- Images in a result in `agy`.
