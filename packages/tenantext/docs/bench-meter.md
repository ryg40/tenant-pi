# bench-meter

`bench-meter` shows speed bars for Pi benchmark runs in one block below the editor. It also writes the numbers of each
model request to the session file, so a benchmark can read them after the run.

It only reads events. It registers no tool and no command. It sends no message to the model and changes no system
prompt, context, provider request or header. It makes no network call, starts no process and writes no file. The only
write is one `bench-meter` session entry for each model request. It does not touch the footer: `ops-footer` owns the
footer in the normal profile, and the built-in footer stays in a benchmark VM.

## When it is on

The kit catalog lists it with `"default": "off"`. The profile loads every extension of the tenantext package, so the
extension turns itself on only in one of these cases:

- Pi's command line names it with `-e` or `--extension`, with a path that ends in `bench-meter` or
  `bench-meter/index.ts`.
- `TENANTEXT_BENCH_METER` is `on` or `1`.

`TENANTEXT_BENCH_METER=off` (or `0`) keeps it off, also with `-e`. In print mode (`-p`) and JSON mode it shows no bars,
because Pi has no UI there, but it still writes the session entries.

## The bars

| Bar | Value |
| --- | --- |
| `decode` | Tokens per second of the output of the last request. While a request streams, the live decode of that request: `live <rate> tok/s, <count> tok` (see [Live decode](#live-decode)). |
| `prefill` | Tokens per second of the prompt processing of the last request. |
| `draft accept` | Accepted drafted tokens / drafted tokens of the last request, in percent. `n/a` when the server gives no draft numbers. |
| `decode max/avg` | Over the session: the highest request value, and the token-weighted average (sum of tokens / sum of seconds). |
| `prefill max/avg` | The same for prefill. |
| `run time` | From the start of the first model request of the session to the end of the last one, with the request count. While a request runs, it counts live and shows `live`. |

The `decode` and `decode max/avg` bars use the session maximum of decode as their full scale; the prefill bars use the
session maximum of prefill. The `draft accept` bar uses 100 percent. In a max/avg bar, the first block is the average
and the second block reaches the maximum. A terminal narrower than about 50 columns shows the text without bars.

## Sources

Each value shows its source:

- `srv`: the server gave the number. A llama.cpp server puts a `timings` object in the last chunk of a stream:
  `prompt_n`, `prompt_ms`, `prompt_per_second`, `predicted_n`, `predicted_ms`, `predicted_per_second`, `draft_n`,
  `draft_n_accepted`. The extension reads it with the `provider_stream_event` event and does not change the chunk.
  Prefill uses `prompt_*`, decode uses `predicted_*`, and draft acceptance is `draft_n_accepted / draft_n`.
- `est`: a client estimate from Pi's event times, when the server gives no `timings`.
- `est+srv` in a max/avg bar: the session has values of both sources.
- `live`: the client count of the request that streams now. Only the `decode` bar shows it.

Server values win, one value at a time. A request with `timings` but `prompt_n` 0 gets an `est` prefill.

### The client estimate

- t0: the request start. This is the `timestamp` of the assistant message, which Pi sets before the HTTP request.
  The `message_start` event comes only after the response headers, so the extension does not use its time.
- t1: the first `message_update` of the message (the first text, thinking or tool call delta).
- t2: t0 + `durationMs` of the message, or the time of `message_end` when `durationMs` is missing.
- prefill = (`usage.input` + `usage.cacheWrite`) / (t1 - t0). Pi's `usage.input` already excludes the cached tokens
  (`cacheRead`), so the extension does not subtract them again.
- decode = `usage.output` / (t2 - t1).
- No value when the token count or the time is 0, or when no delta came.

Limits of the estimate:

- It includes network time, queue time at the server or a proxy, and the wait of Pi's retries of the request.
  The prefill estimate is low by that time; on a remote provider it measures time to first token more than prefill.
- The first delta already holds some output tokens, so decode is high for short answers. When the whole answer
  comes in one or two chunks, the decode estimate has no meaning: a 3-token answer gave 1000 tok/s in a test.
- Draft acceptance has no estimate.

### Live decode

While a request streams, the `decode` bar shows `live <rate> tok/s, <count> tok` for that request, and the bar
updates each second. Before the first delta it shows `live 0 tok`. At `message_end` the bar shows the finished
request again, with its `srv` or `est` value.

- count: the number of text, thinking and tool call deltas of the request (`message_update` events). A llama.cpp
  server sends one token per stream chunk, so the count is close to the token count. A provider that sends a
  partial `usage.output` during the stream gives that number instead.
- rate: count / (now - t1), with t1 the first delta.
- The live values are for display only. They never go into a session entry, a max/avg bar or the request count.
- Limits: a server that sends more than one token in a chunk (for example with speculative decoding) makes the count
  low. The rate includes stalls of the stream.

## Session entry

After each assistant message, the extension calls `pi.appendEntry("bench-meter", data)`. Pi writes it to
`session.jsonl` as an entry of type `custom` with `customType: "bench-meter"`. Pi never sends these entries to the
model. With `--no-session` (no short flag), Pi writes no session file, so there are no entries to read.

| Field | Value |
| --- | --- |
| `v` | Format version, `1`. |
| `provider`, `model`, `stopReason` | From the assistant message. |
| `startMs`, `firstDeltaMs`, `endMs` | t0, t1 and t2 in Unix milliseconds. `firstDeltaMs` is `null` when no delta came. |
| `usage` | `input`, `output`, `cacheRead`, `cacheWrite` of the message. |
| `timings` | The server `timings` object, or `null`. |
| `decode`, `prefill` | `{ tps, tokens, seconds, source }`, or `null`. |
| `draft` | `{ accepted, drafted, percent }`, or `null`. |
| `session` | `requests`, `decodeMax`, `decodeAvg`, `prefillMax`, `prefillAvg`, `runSeconds`, after this request. |

Read the entries of a run:

```sh
jq -c 'select(.type == "custom" and .customType == "bench-meter") | .data' session.jsonl
```

## Use in a benchmark VM

```sh
pi -nc -ne -ns -np -e <path>/extensions/bench-meter/index.ts ...
```

`-ne` turns off the discovered extensions but keeps the explicit `-e` paths. `-ns` is `--no-skills`. Do not add
`--no-session` (no short flag) when the benchmark reads the `bench-meter` entries from the session file.

Copy these files of `packages/tenantext` to the VM, with the same relative paths:

- `extensions/bench-meter/index.ts`
- `extensions/bench-meter/render.ts`
- `extensions/bench-meter/stats.ts`
- `extensions/context-meter/bar.ts` (the shared bar primitive; pure)
- `extensions/context-meter/snapshot.ts` (imported by `bar.ts` for its `allocate` function; pure, and its other
  imports are type-only)

Pi supplies `@earendil-works/pi-tui` and `@earendil-works/pi-coding-agent` to an extension. None of these files does I/O
when it is imported.

## Not verified

- That LiteLLM keeps the `timings` object of a llama.cpp server in the chunks that it forwards.
- The `srv` path against a live llama.cpp server. A test covers it with a fixture chunk.
