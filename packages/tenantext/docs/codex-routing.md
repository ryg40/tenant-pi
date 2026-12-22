# Codex automatic routing

The optional `litellm-codex` provider sends complete conversations through LiteLLM's automatic Codex routes.
Direct OAuth providers remain separate and available.
Use [`tenant-pi account`](accounts.md) to sign in and select a direct account. It leaves a gateway default unchanged.

## Configuration

The extension reads `TENANTEXT_LITELLM_BASE_URL` and `TENANTEXT_LITELLM_API_KEY` from the process environment.
The base URL must include the gateway's API prefix, usually `/v1`.
There is no default URL or tracked credential.
HTTPS is required, except for loopback HTTP addresses.
URLs cannot contain user information, queries, fragments, spaces, or backslashes.
Missing or invalid configuration disables only the gateway provider.

A saved Pi API key for `litellm-codex` can replace the environment key.
The base URL still comes from the environment.
The extension does not copy the saved key into its provider configuration.
Pi resolves the saved key when it sends a request.
Reload the extension after changing configuration or adding a saved key.

Warning: Do not put gateway keys in tracked files, shell command arguments, or session messages.

Warning: Do not copy Pi OAuth refresh tokens into LiteLLM token directories.

## Model entries

| Pi model ID | Upstream catalog model |
| --- | --- |
| `codex-auto/luna` | `gpt-6-luna` |
| `codex-auto/sol` | `gpt-6.2-sol` |
| `codex-auto/astra` | `gpt-6.3-astra` |
| `codex-auto/terra` | `gpt-6.1-terra` |

Terra targets GPT-6.1, not the older unavailable `gpt-6-terra` ID.
When Pi lacks Terra, the provider uses a 128,000-token output limit.
An exact Terra entry in Pi's Codex catalog gives its limits; the context limit below still applies.
The provider limits the context of each model entry to 272,000 tokens, the input limit of the gateway routes.
This limit also applies when Pi's catalog gives a larger value, as for Terra (500,000).
The API advertises 1,050,000 context tokens. Not verified: that larger limit through ChatGPT Codex.
Terra accepts text and images, with `none`, `low`, `medium`, `high`, `xhigh`, and `max` reasoning.
Pi maps `off` to `none` and `minimal` to `low`.
The provider copies GPT-6 Astra limits for other uncataloged GPT-6 variants.
Without a catalog entry, Sol 6.2 and Astra 6.3 have no `off` level.
Pi 1.11.0 catalogs Astra 6.3 with no `off` level and maps `minimal` to `low`, because the model refuses the efforts `none` and `minimal`.
The kit lists only Astra 6.3. The `codex-accounts` extension replaces the built-in `openai-codex` provider with the same provider without `gpt-6-astra` and `gpt-6.2-astra`, and the account providers leave them out too. Pi's catalog keeps both entries, so the gateway fallback still finds GPT-6 Astra.
It uses exact Pi catalog prices when available and pinned API-equivalent estimates for uncataloged variants.
A missing GPT-6 Astra catalog entry disables the gateway instead of inventing limits.
The gateway uses `openai-completions`, not native Responses or Codex WebSockets.
The provider sends the Pi session ID as `extra_body.litellm_session_id`.
The gateway routes are `openai/` deployments. LiteLLM sends the keys of the client's `extra_body` to the account proxy as top-level body keys and drops only `model` (source reading of LiteLLM 1.103.0, 1.108.5 and 1.109.1).
The account proxy turns `litellm_session_id` into the ChatGPT `session_id` header, which selects the prompt-cache server.
A top-level `litellm_session_id` stays in the gateway and does not reach the account proxy.
Without a client ID, an account proxy with a session hook, if you run one, derives a stable ID from the model, the system and developer messages, and the first user message.
Two conversations with the same model, system text, and first user message then share one ID.
Not verified: a live request that shows the Pi session ID in the log of an account proxy.
The standard Pi serializer and stream parser handle messages, reasoning settings, images, and function tools.
Grammar tools use Pi's function-tool fallback because gateway grammar support is not verified.
Price rates are USD per million tokens. The Luna fallback rate comes from Pi's GPT-6 catalog.
Not verified: whether that older fallback rate matches the current API price.
The Sol 6.2 and Astra fallback input, cache-read and output prices come from the OpenAI model pages of Sol 6.2 and Astra 6.2, checked on 2026-11-18.
Their cache-write prices and their prices above 272,000 input tokens come from the OpenRouter listing.
Astra 6.3 takes the prices of its Pi 1.11.0 catalog entry, which equal those page prices.
Terra limits and prices come from the [OpenAI model documentation](https://developers.openai.com/api/docs/models/gpt-6.1-terra), checked on 2026-10-26.
Terra cache writes use the 30-minute retention price.
Above 272,000 input tokens, Terra doubles input and cache prices and multiplies output prices by 1.5.

| Model | Input | Output | Cache read | Cache write |
| --- | ---: | ---: | ---: | ---: |
| Luna | $0.10 | $0.50 | $0.01 | $0.125 |
| Sol 6.2 | $2 | $10 | $0.10 | $2.50 |
| Astra 6.3 | $8 | $40 | $0.40 | $10 |
| Terra | $1 | $5 | $0.05 | $1.25 |

Pi uses these rates for session costs, footer totals, subagent costs, and stored assistant-message usage.
These values estimate equivalent API token spend, not gateway billing or incremental subscription charges.
Existing sessions retain their recorded cost. The change does not reprice past session records.
Reload Pi after updating this extension to use the new fallback rates.

## Route choices

| Route | Credential owner | Account choice |
| --- | --- | --- |
| `litellm-codex/codex-auto/*` | Separate gateway bearer key | The gateway chooses the account by its own policy |
| Gateway `codex1/<model>` | Separate gateway bearer key | Gateway account 1 only |
| Gateway `codex2/<model>` | Separate gateway bearer key | Gateway account 2 only |
| Gateway `codex3/<model>` | Separate gateway bearer key | Gateway account 3 only; the route exists only with three accounts |
| `openai-codex` | Pi's built-in OAuth provider | Direct Pi account 1 |
| `openai-codex-2` | Pi's isolated second OAuth provider | Direct Pi account 2 |
| `openai-codex-3` | Pi's isolated third OAuth provider | Direct Pi account 3 |

Only the automatic aliases enter the new Pi catalog.
Explicit gateway routes require separate client configuration; this extension does not register duplicate entries for them.
Direct Pi account credentials and gateway account credentials have separate refresh owners.
The extension does not assume those independent logins represent the same accounts.

The default gateway routes use up to three accounts.
With three accounts, `codex-auto/*` uses account 3 first, then account 2, then account 1: two fallbacks.
With two accounts, it uses account 2, then account 1: one fallback.
A fallback happens before response bytes reach the client.
A reported account limit or HTTP 429 can cause fallback.
The gateway applies its own account policy after a later reset.
Authentication errors and mid-stream failures do not cause an account switch.

Warning: Fallback cannot complete a request when all accounts have exhausted their allowance.

## Conversation safety

Every automatic request sends the full active Pi conversation, including its compaction summary when applicable.
The provider wrapper restores the complete serialized message list after request hooks run.
Sampling overrides cannot replace messages or select a continuation.
The wrapper removes top-level `previous_response_id` and `conversation` fields before transmission.
It does not remove matching words inside tool arguments or message text.
It also preserves the automatic model ID and streaming mode.

HTTP failures retain the status code and a fixed classification.
Pi uses these messages to classify failures for its existing retry policy.
The wrapper recognizes `MidStreamFallbackError` and `Response payload is not completed` as interrupted streams.
It matches these markers without copying upstream text, credentials, or account identities into the message.
Unknown errors keep the generic message.
No message copies a raw error body, a credential, or an account identity.
A request error with no HTTP status keeps the generic message.

| Class | Condition | Message |
| --- | --- | --- |
| Interrupted stream | Either interruption marker, without an HTTP failure status | Codex gateway response failed (interrupted stream). The response is incomplete. |
| Client error | HTTP 400 or 422 | Codex gateway rejected the request (HTTP {status}; client error). Check model parameters. |
| Authentication | HTTP 401 or 403 | Codex gateway denied access (HTTP {status}; authentication). Check gateway and account authentication. |
| Client error | HTTP 404 | Codex gateway route not found (HTTP 404; client error). Check the endpoint and model. |
| Client error | HTTP 408 | Codex gateway request timed out before streaming (HTTP 408; client error). |
| Client error | HTTP 409 | Codex gateway rejected an account-scoped continuation (HTTP 409; client error). Send full history or use an explicit account route. |
| Rate limit | HTTP 429 | Codex gateway reports a rate or account limit (HTTP 429; rate limit). Wait for the limit to reset. |
| Upstream error | HTTP 500, 502, or 503 | Codex gateway or upstream service is unavailable before streaming (HTTP {status}; upstream error). |
| Upstream error | HTTP 504 | Codex gateway request timed out before streaming (HTTP 504; upstream error). |
| Client error | Other HTTP 4xx | Codex gateway rejected the request (HTTP {status}; client error). |
| Upstream error | Other HTTP 5xx | Codex gateway request failed (HTTP {status}; upstream error). |
| Unknown error | No recognized status or interruption marker | Codex gateway request failed. Check configuration, account limits, and gateway availability. |

Pi classifies HTTP 408, 429, 500, 502, 503, 504, 520, and 524 as retryable because the message contains the status number.
`{status}` represents the numeric HTTP response status, never a value parsed from upstream text.
An HTTP failure status takes precedence over interruption markers.
The wrapper discards rejected HTTP bodies without reading them.

Only rejected HTTP requests receive the retry classification.
The interrupted-stream message does not trigger Pi's retry policy, even when the raw error mentions a retryable status.
Unknown stream errors keep the generic message, so partial output does not trigger automatic replay.
The wrapper adds no retry loop and does not override retry settings, account routing, models, or reasoning levels.
A disabled retry policy remains disabled; a persistent failure stops when the configured retry budget ends.
HTTP 429 identifies an account or rate limit without claiming which limit applies.
The wrapper does not change unrelated providers or replace global `fetch`.
Redirects fail instead of forwarding credentials to another URL.

## Local status

`/codex-accounts routing` displays local routing information without making a model call.
The `after_provider_response` hook accepts a gateway account name of the form `codexN` (`codex1`, `codex2`, `codex3`, ...) from the account header of the response.
The selected account means the last response account, not a promise about the next request.
Only a quota router in front of the account proxies, if you run one, sets `X-Codex-Account`.
The default `codex-auto/*` routes go to an account proxy with the native fallback of LiteLLM, not through that router.
Their responses carry no account name, so the selected account stays unknown.
LiteLLM returns the headers of an upstream response with the prefix `llm_provider-` (source reading of LiteLLM 1.109.1), so the router header reaches Pi as `llm_provider-x-codex-account`.
The hook reads `llm_provider-x-codex-account` first and the bare `X-Codex-Account` second, for a direct connection to the router.
When both names carry a valid account name, the prefixed one wins: it is the value of the router behind the gateway.
Not verified: a live request from Pi through the gateway and the router that shows the selected account.

The report also shows a preferred account. The extension does not know the policy of a gateway, so the default is `not set`.
To show the account that your gateway prefers, add `preferredAccount` to `codex-accounts/settings.json` in the Pi agent directory:

```json
{
  "accounts": [
    { "provider": "openai-codex", "label": "Codex 1" },
    { "provider": "openai-codex-2", "label": "Codex 2" }
  ],
  "preferredAccount": "codex1"
}
```

The value is a gateway account name of the form `codexN`. Another value stops the extension with an error.
The setting changes the report only. It does not change which account the gateway selects.

The extension does not query the router's private status endpoint.
The public gateway does not provide a verified routing status endpoint.
Blocked-until time and gateway quota-cache duration therefore remain unknown.
A successful completion does not make routing status fully known.

`tenant-pi account use codex 2` selects `openai-codex-2` and enables its meter; see [the account command](accounts.md).

<!-- edition:full -->
Use the [account commands](claude-accounts.md#commands) to control individual Codex meters.
`codex-account use 2` and `codex-account activate 2` both enable the meter for `openai-codex-2`.
`codex-account deactivate 2` stops polling that slot and hides cached readings. Neither command changes logins, provider registration, models or routing.
`codex-account status` shows the preferences, not live quota.
<!-- /edition:full -->

`/codex-accounts limits` publishes the same parsed quota snapshot used by footer consumers.
The default Pi profile also saves completed collections to `~/.cache/claude-pi-footer/codex-usage.json` when it uses the default cache directory.
The default Pi profile is the first of `tenant-pi`, `tenant-pi-full` and `main` that exists in `~/.pi/profiles`.
This shares existing readings with the status lines without additional requests. <!-- edition:full-line -->
Other Pi profiles do not write that file.
The writers lock the cache folder only to record a poll start, a reading or a removal.
The cache keeps the latest pending start for each provider. A confirmed logout can block a late reply even before the first reading.
A pending start or a removal alone does not count as a new reading.
The writers compare poll starts per provider. A late poll can update a different provider, but cannot undo a newer reading or logout.
The status lines clear a missing or empty login on an ordinary refresh, even when no account can poll. <!-- edition:full-line -->
An older Claude Code cache without a profile key cannot prove which profile collected its readings. <!-- edition:full-line -->
The status lines honor its poll time but do not display its quota. <!-- edition:full-line -->
A poll claim or a failed collection keeps that cache untagged. A successful scoped collection starts a new history without importing those readings. <!-- edition:full-line -->
A disabled meter retains its last good windows under the same age and reset limits as a credential failure.
A new collection does not reset the age of retained windows. A definite `no login` clears them.
Collection reads unexpired saved direct-account access tokens and queries the usage endpoint.
An account with a `tokenFile` setting uses the gateway's auth file instead of the Pi login.
Then a stale or invalidated Pi login for that account has no effect on the meter.
It does not refresh OAuth credentials or write credential files.
An expired token requires authentication or refresh by the login owner before a later quota check.
Until then, the snapshot keeps the account's last good plan and windows with state `unknown` for up to 24 hours, unless a window reset has passed.
Other failures, such as network errors, show an error at once.
Malformed or missing quota values appear unavailable, not as unused allowance.

The collector publishes only the windows in the response. `limit_window_seconds` sets each label, for example `5h`, `7d`, `1d`, or `90m`. The `primary_window` and `secondary_window` slots do not imply a duration. A window without a valid duration shows `window`. Windows sort from the shortest reported duration. The collector adds no placeholder for a window that the response omits.

`plan_type` becomes one allowlisted value: `free`, `go`, `plus`, `pro`, `pro_lite`, `team`, `business`, `enterprise`, `edu`, or `unknown`. The snapshot omits the plan when the response has none or the request fails. A cached last good reading keeps the plan it was read with. The server string never enters the snapshot. The plan does not change which windows appear.

| Response | Windows |
| --- | --- |
| `prolite`, `primary_window` of 604800 seconds, `secondary_window` null (observed) | `7d` |
| `plus`, 18000-second primary and 604800-second secondary | `5h`, `7d` |
| Weekly window in `secondary_window` only (not observed) | `7d` |
| Window without `limit_window_seconds` | `window` |

### Subscription period end

For an account with a `tokenFile`, each collection also reads the saved subscription period end from that file. The supported files are a flat account-worker file and a nested Codex CLI `tokens` container. The collector decodes the payload of the saved `id_token` in memory and reads two claims of the `https://api.openai.com/auth` namespace: `chatgpt_subscription_active_until` (the period end) and `chatgpt_subscription_last_checked` (the provider check time). Decoding is not verification: the collector does not check the token signature and makes no billing request. The date never comes from a token expiry, a login time, a subscription start, a quota reset, or a guessed monthly interval.

The snapshot account gets a `subscription` field with only `periodEndsAt`, `providerCheckedAt` when known, `collectedAt`, `source`, and `state` (`cached`, `stale`, `past`, or `unavailable`). The ID token, the claims, the identity values, and file errors never enter the snapshot. These cases give `unavailable` and no date:

- a file over 64 KiB
- an `id_token` over 16 KiB or not of three segments
- claims nested deeper than eight levels
- a missing claim
- a timestamp without a zone or with an invalid calendar date
- a provider check time more than five minutes in the future
- a file without an `account_id`, or an ID token without a `chatgpt_account_id`
- an ID token whose `chatgpt_account_id` differs from the `account_id` of the file

The period end is read again at each collection and at each throttled refresh request, from the current file only. It never rides on a last good reading. So a replaced, removed, or malformed file, or a file of another login, shows the new state and not an older date. An expired access token does not remove a readable period end, but the date stays cached evidence. A `no login` account has no `subscription` field. A Pi login without a `tokenFile` is not a supported source: the field is absent, and the collector requests no login and no token refresh.

## Status bus

| Export | Event name |
| --- | --- |
| `CODEX_STATUS_EVENT` | `tenantext:codex:status` |
| `CODEX_REFRESH_EVENT` | `tenantext:codex:refresh` |

`extensions/codex-accounts/status.ts` exports `CodexStatusSnapshot` for consumers.
Consumers can import that type without loading provider registration.
Refresh requests carry no secrets.
The service coalesces concurrent requests and reuses recent results: a request inside the skip time gets the cached snapshot.
The skip time is shorter than the default poll time of the footer (60 seconds), so one request a minute gives one fetch a minute.
A consumer request received before `session_start` waits for the session context.
The extension starts no polling and sends no network request from its factory or renderer.
Shutdown removes the refresh listener and aborts collection.

| Bound | Value |
| --- | ---: |
| Request skip time | 30 seconds |
| Snapshot lifetime | 120 seconds |
| Individual usage request timeout | 15 seconds |
| Complete collection deadline | 16 seconds |

## Verification

The local tests use Pi's real chat serializer and stream parser with simulated HTTP responses.
They cover full history, tool arguments/results, reasoning, streaming tools, each HTTP error mapping, header validation, and error suppression.
Interrupted-stream tests check both markers, with and without partial output, and confirm that no request replays.
Retry tests use Pi's real retry helper with simulated Astra `xhigh` HTTP 503 responses.
They check recovery, unchanged payloads, the retry budget, cancellation, disabled retries, and no replay after partial output.
They also cover configuration, model metadata, direct-provider registration, coalescing, and shutdown cancellation.

Not verified: recovery from a naturally recurring upstream 503.

Observed with LiteLLM 1.101.0: streamed tool responses can report `stop` instead of `toolUse`, even when tool arguments are present.
The gateway must map a completed streamed response with tool calls to `finish_reason: "tool_calls"`, which Pi reads as `toolUse`.
Not verified: a streamed tool call through every gateway version.
Not verified: a non-streaming tool request.
Not verified: live requests for every alias, or the account header of a live router response.

## Node child loader compatibility

Import the stream dispatcher from `@earendil-works/pi-ai/compat`.
The Node extension loader aliases the package root to `compat.js`.
A nested `api/openai-completions` import can resolve below that file and prevent provider registration.
The bundled interactive CLI can still work while Node subagents fail.
`test/codex-loader.test.ts` checks the real Node loader and a slash-containing alias with `:xhigh`.

Register one copy of the package only; `pi list` should show one Tenantext source.
Run `/reload` in existing Pi sessions after validation; new sessions load the changed source.
