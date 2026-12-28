# Operations footer

The operations footer replaces Pi's footer with stable status rows. It reads local session data and optional status sources without model calls.

## Rows and priorities

The footer is visual first. The prompt editor comes first. Below it sit the model row, the directory row, one full-width color bar, and quiet text rows. Each row appears only when it has something to say. This is layout v4, the default. No row sits above the editor. `/ops-footer layout v3` restores the earlier composition with the directory row and the bar above the editor.

All rows are the Pi footer below the editor. Layout v4 sets no widget. In layout v3 the directory row and the bar are a Pi widget above the editor (`ops-footer-top`), and the model row is the first row below the editor.

| Row | Content | Present |
| --- | --- | --- |
| 1 Prompt editor | Pi's editor | Always |
| 2 Model | `example-provider/example-model · high` on the left: provider muted, model in text weight, thinking level bold. Usage and costs stay on the right | From 40 columns |
| 3 Location and repository | Directory name, branch, original `pwd`, changed `cwd`, and Git facts on the left. Right: agent state, `queued`, duration, session name, `@host`, and the `/ops-footer report` hint (on a narrow row its short cue `report`) | From 40 columns |
| 4 Context bar | Proportional `sys`, `prompt`, `assistant`, `think`, `tools`, and `free` blocks; threshold markers; totals inside the bar | Always |
| 5 and later: Quota | One row per provider family: all Codex accounts (`Codex1 · Codex2 · ...`) on one row, then one row for each Claude account, then `Copilot`, `Google` and `OpenRouter` (see [Quota rows](#quota-rows)). A Copilot-only machine has one Copilot row | When quotas exist and the row budget permits |
| Right of the quota rows: Memory | OpenViking connectivity and activity; LLM Wiki status, assigned model, and manual capture advice below it; OpenKnowledge (okknow) state and activity below that; the servr state below OpenKnowledge. In layout v3 this place is directly below the costs | When an integration is present or the `servr` CLI reports a state |
| Last: Services and alerts | Failed or stale services, MCP problems, pending prompts, blocked work, reviews, deployments, flagged output, footer conflict | When it has content |

A healthy session with two Codex accounts shows four rows below the editor at 138 columns: model, directory, bar, and one Codex row with `Codex1` and `Codex2`. Below 40 columns the footer shows one compact row and then the bar. Below 20 columns it shows the bar only.

Layout v3 holds the same rows with the same text. Its order is: directory row, bar, prompt editor, model row, then the quota, memory, and services rows.

### Information hierarchy

| Priority | State | Treatment |
| --- | --- | --- |
| 1 | Input request, model failure, blocked work, failed service | Bright error or warning text with a glyph: `⌨ input needed`, `✗ model error`, `⛔ 1 blocked`, `OV ✗ unavailable` |
| 2 | Thinking level | Bold: `warning` for `high` and `xhigh`, `accent` otherwise. The most distinct element, because the level drives spend and quality |
| 3 | Context pressure and quota pressure | Stage word and tinted free block inside the bar; amber or red quota chips with `⚠` or `✗` |
| 4 | Repository changes, divergence, multiple worktrees | Accent words: `2 staged · 4 modified · 1 untracked · ahead 3 · behind 2 · 3 worktrees` |
| 5 | Model name | Text weight, provider prefix muted; `working` and `compacting` in accent; `idle` dim; branch and chips muted |
| 6 | Healthy services, tool counts, host, session, diagnostics | Hidden, except the memory stack. `/ops-footer report` retains them |

### Context bar

The shared context service owns all estimates, thresholds, and the stage. The footer reads `state()` and draws; it computes no percentage of its own.

| Element | Meaning |
| --- | --- |
| Colored blocks | Share of the model window per source in one muted, even-luminance family (frost sys, sage prompt, blue assistant, lavender think, sand tools); saturated amber and red belong only to stages and alerts. The first cell of each block is one step lighter. Labels use the longest form that fits the block: `assistant`, `as`, or none |
| Dark free block | Remaining window in deep slate. Three slightly lighter bands begin at 60%, 75%, and 90%; inside a band every other cell is a faint step lighter |
| `▏` markers | The 60%, 75%, and 90% thresholds. Inside a used block the marker is dark; the crossed threshold stays visible |
| Right-aligned totals | `72.5k/272k 27%` in muted text. `PLAN 62%`, `WARN 78%`, or `CRIT 91%` replace the quiet form and tint the free block |
| `sys!` | The system prompt estimate reached the warning threshold. ` · sys 20.8k!` follows the totals when space permits |

The bar has no text legend. Guidance text stays in `/ops-footer report` and `/context-meter report`.

### Alerts

An alert appears only for actionable or threshold-crossed state. Steady healthy state has no `!N` counter, no `WARN` prefix, and no warning color.

| Rule | Behavior |
| --- | --- |
| Placement | Inline, next to its group: agent state on the directory row, quota chips with their account, services on the last row. No row starts with an alert word |
| Signal | A word or glyph always accompanies the color: `✗`, `⚠`, `⏳`, `⛔`, `⌨` |
| Decay | An unchanged alert paints in the muted color after ten minutes. Its glyph and word remain |
| Row budget | `maximumRows` counts all rows (in layout v3: the rows above and below the editor). Model, location, and bar rows stay. Alert rows keep priority, followed by memory rows, then quiet quota rows; kept rows stay in display order. A `no login` account drops before other accounts, and the last quota row shows `+N` for dropped accounts. A dropped alert, memory row, or quota displaced by memory adds `/ops-footer report` to the directory row. So do dropped accounts that no `+N` counts on the rows, an alert that the form of a shown account leaves out, and a route error that no row shows. On a narrow directory row the hint has the short cue `report` |

### Quota rows

Each provider family has one row, except Claude: all Codex accounts on one row, then one row for each Claude account, then one row each for `Copilot`, `Google` and `OpenRouter`.
`Google` and `Antigravity` are one family: Google AI Ultra and Antigravity share the `Google` row. <!-- edition:full-line -->
The families keep the identity order below. On a row with two or more accounts, the accounts stand in identity order with ` · ` between them:

```text
Codex1   [7d 80%] ↺ 6d 5h  end 10-05 · Codex2 [7d 60%] ↺ 5d 5h  ◂ routed · Codex3 [7d 45%] ↺ 2d 5h
Claude   [7d 41%] ↺ 4d 5h   [fable 78%] ↺ 4d 5h
Copilot  [premium 83%] ↺ 8d 17h
Google   [month 99.9%] ↺ 15d 6h
```

<!-- edition:full -->
With an `agy` sign-in, Antigravity shares the `Google` row:

```text
Google   [month 99.9%] ↺ 15d 6h · Antigravity [Gemini 7d 72%] ↺ 5d 1h [Claude 7d 78%] ↺ 4d 20h
```

With the account store of `claude-account` (see [Claude accounts](claude-accounts.md#meters)), each Claude account has a row of its own, the Claude stack:

```text
Claude1* [7d 41%]   ↺ 4d 5h   [fable 78%] ↺ 4d 5h
Claude2  [7d 70%]   ↺ 4d 5h   [fable 90%] ↺ 4d 5h
Claude3  [⚠ 7d 20%] ↺ 4d 5h   [fable 50%] ↺ 4d 5h
```

The Claude accounts stand one below the other, so their chips line up in columns: the first chip, its reset and the second chip. With full account labels, the minimum chip width is ten cells. With short labels, it can drop to eight. Color chips always use at least the minimum width. Without color, the footer pads each chip before a later chip to that width when the row has room. With full labels, `[7d 41%]` and `[⚠ 7d 20%]` then take the same width. A chip wider than the minimum, for example `[✗ sonnet 10%]`, moves the later chips of its row, with and without color. One Claude account takes one row, as before. The stack has no setting. When the row budget cannot hold the stack, the Claude accounts share one row again; see [Row budget for quota rows](#row-budget-for-quota-rows).
<!-- /edition:full -->

Each account keeps its label, its chips, its resets, its period end and its marks (`no login`, `✗ error`, `*`, `◂ routed`). An account without windows and without an error takes no place, except a configured Codex account that has no login.

The first account of each row pads its label to one width, and pads a relative reset before a later chip to one width. So the first chips line up in a column across rows. When the padded form does not fit, the account drops the padding before it drops a reset.

A shared row that is wider than the terminal continues on the next row. The row breaks only between two accounts, so no chip is cut. Each account has the form that it has alone on a row of that width: a break never makes the form of an account shorter. Only the period end changes: on a row with two or more accounts it has its short form, see [Subscription period end](#subscription-period-end). A new family always starts a new row.

Accounts appear in identity order: Codex accounts (`Codex1`, then `Codex2`, then later Codex accounts), then Claude accounts, then `Copilot` (short form `CP`), then `Google`, then `OpenRouter` (short form `OR`).
`Antigravity` (short form `AG`) stands between `Google` and `OpenRouter`. <!-- edition:full-line -->
The Claude account is `Claude` (short form `CL`).
With the account store of `claude-account`, the Claude accounts are `Claude1`, `Claude2` and `Claude3` (short forms `CL1`, `CL2`, `CL3`), and `*` marks the active account; see [Claude accounts](claude-accounts.md#meters). <!-- edition:full-line -->
An account appears only when this machine has it: a Codex account needs a `tokenFile` or a stored login, a Claude account needs an Anthropic login that gives a reading, Copilot needs a credential the usage endpoint accepts, Google needs a Pi `google-ai-ultra` login, and OpenRouter needs an API key with a budget limit (see [OpenRouter money left](#openrouter-money-left)).
Antigravity needs `agy` on the `PATH` with an account sign-in (see [Antigravity limits](#antigravity-limits)). The `Antigravity` row shows two weekly chips: `Gemini 7d` from the first group of `agy` whose name starts with `Gemini` ("Gemini Models"), and `Claude 7d` from the first group whose name starts with `Claude` ("Claude and GPT models"). Five-hour buckets are left out; other groups show only in `/ops-footer report`. <!-- edition:full-line -->
Severity, remaining quota, reset time, route, and refresh order never reorder accounts. Every window of an account follows its name.

| Chip | Fill | Text |
| --- | --- | --- |
| Normal | Calm teal, width equals remaining percent | `7d 80%` |
| Low, 25% or less | Amber | `⚠ 7d 20%` |
| Exhausted, 10% or less | Red, bright text | `✗ 7d 2%` |
| Unavailable | Dim, full width | `7d n/a` |

Without color, chips render as `[7d 80%]`.

A configured Codex account that has no login shows its label and `no login` in the dim style: `Codex3  no login`. It keeps its place in the identity order. It raises no alert and it does not change the state of the quota group. Two cases count as no login. In the first case, the `tokenFile` of the account exists, but its `access_token` or `account_id` is empty or null. In the second case, the account is in `codex-accounts/settings.json`, it has no `tokenFile`, and Pi has no stored login for it. An expired token is not this case: it keeps the last good reading and then shows an error chip. With no settings file, an account with no credential stays hidden.

#### Subscription period end

A Codex account with a `tokenFile` can show its saved subscription period end after its chips: `period end 2026-11-05 (cached)`. The period end is the saved active-until time of the login. It is not a billing date: a billing date is the next charge that an authoritative billing source confirms, and the footer has no such source. The date is cached evidence only. It does not show that the login works, that the subscription renews, or that a charge follows.

| Text | Meaning |
| --- | --- |
| `(cached)` | The provider checked the subscription less than 24 hours ago |
| `(cached, stale)` | The provider check is more than 24 hours old, or its time is unknown |
| `(cached, past)` | The period end is at or before the current time. It is not an upcoming charge. The footer does not infer a cancellation, a failed payment, or a new period |

The date is the calendar day in the zone of the setting `timeZone`, else in the system zone. A row that is too narrow first shortens the label to `end`, then drops the date before any relative reset. The qualifier always stays with the date, except `cached` on a shared row.

On a row with two or more accounts, the period end has a short form: `end 10-05`, the month and the day with no year and no `cached`. A `stale` or `past` qualifier stays: `end 10-05 (stale)`, `end 09-12 (past)`. With this form, three Codex accounts that each show a weekly chip and a period end fit one row at about 120 columns, or at about 136 columns beside the memory stack. An account alone on its row keeps the full text, and `/ops-footer report` keeps the full date. The date never raises an alert, never changes the quota state, and takes no row of its own. A `no login` account shows no date. An account with a Pi login and no `tokenFile` has no supported source, so it shows no date. Without color, the date shows the same words.

The report keeps every date that a row drops, see [Detailed report](#detailed-report).

#### Row budget for quota rows

`maximumRows` is the row budget. The location row, the bar and the model row always stay, so the other rows share `maximumRows` minus 3. The default is 8, so the three fixed rows leave five rows for the quota, memory and services rows. A family row counts as one row, also when it holds three accounts. A family row that continues on a next row counts one row for each line.
Each row of the Claude stack counts as one row, so three Claude accounts take two rows more than one shared Claude row. <!-- edition:full-line -->
This is not a limit on the accounts: a machine can have more accounts than rows, and the rules below choose the accounts that stay.

The Claude stack stays only when all its rows fit: every account, every memory row and the services alert row that `maximumRows` allows. Else the Claude accounts share one row, as with no stack, and the rules below apply to that row. So the stack never drops an account, a memory row or the services alert row. A stack that fits can still hide an alert window or the route error, for example when a Claude row beside the memory stack takes a narrower form. Then the shared Claude row takes its place when it also fits whole and shows an alert that the stack hides. Else the stack stays and the directory row shows `/ops-footer report`. With the default 8, the Codex row, three Claude rows and the Copilot row take the five rows. At 120 columns the memory rows stand beside them. When the memory rows need rows of their own, or the Codex row continues on a next row, the stack does not fit and the Claude accounts share one row. <!-- edition:full-line -->

When the quota rows do not fit, these rules apply:

1. An account with an alert stays first. The Codex account that carries `route ✗` counts as an account with an alert.
2. A `no login` account drops before an account that has a reading.
3. Then the last accounts in identity order drop, until the rows of the other accounts fit. The accounts that stay keep the identity order.
4. Quiet accounts also drop until the memory rows and a services alert row fit. An account with an alert does not drop for them.
5. The last quota row that stays shows a dim `+N`. `N` is the count of accounts that are not shown. When no row shows `+N`, because no quota row stays or because the last account has its narrow form, the directory row shows `/ops-footer report`.
6. An account that stays can have a form that leaves out one of its alerts: the narrow form keeps one window, and a short form leaves out `route ✗`. Then the directory row also shows `/ops-footer report`. So does a route error that no row shows.
7. `/ops-footer report` adds one line: `Quota rows not shown: <labels>`, with the value of `maximumRows`.

From 40 columns up, the directory row always shows the agent state. A Git alert keeps at least `git ✗`. The report hint keeps at least its short cue `report` in the warning color. Run `/ops-footer report` or `/ops-footer` with no argument to see the report.

The width needed for the full hint depends on the agent state, the Git summary and the changed `cwd`. When no complete row fits, the footer shortens the path first, down to `pwd /h`. It tries the full hint, then the cue, with the changed `cwd`. If neither fits, it drops the `cwd` and tries the full hint again before the cue. Next it drops the Git summary (`git ✗ timeout` becomes `git ✗`), then the rest of the path.

Example with `maximumRows` 5 and five accounts in three families (`Codex1`, `Codex2`, `Codex3` with no login, `Claude`, `Copilot`): two rows are left. The footer shows the row `Codex1 ... · Codex2 ...` and the row `Claude ... +2`. The report names `Codex3` and `Copilot`.

A settings file that holds `maximumRows` keeps its value. The default applies only when the key is absent. Set `maximumRows` to 8 in `~/.pi/agent/ops-footer/settings.json` to allow five rows below the fixed rows.

Reset times are never raw ISO text. Every window shows a relative reset, such as `↺ 2h 47m`, when the row fits. A far reset also shows only the relative time, for example `↺ 5d 7h`, with no date, weekday or time zone. This applies to every provider and every width. A row that is too narrow drops the resets of the normal windows first, then the resets of the low windows. The `/ops-footer report` keeps the full reset times.

Each account picks its own form for the width of its row. Candidates run from full account names with resets to short names (`C1`, `CL2`), then one window. Narrow forms prefer an alert window. Usage on the location row never displaces a quota chip.

`◂ routed` follows the account that served the last gateway response. The mark needs an account name in the account header of that response: `llm_provider-x-codex-account` through the gateway, or `X-Codex-Account` from a direct connection to the router. Only the quota router of the gateway sends it; the default gateway routes send none, so the mark does not show (see [Codex routing](codex-routing.md#local-status)). Not verified: the mark after a live request through the gateway and the router. `route ✗` marks routing failure and `stale` marks an expired snapshot. Both follow the routed account, else the last Codex account that has a login, else the last Codex account. With no Codex account on the rows, `stale` follows the last account. On a narrow row the short form of the Codex account (`C2 ...`) can leave out `route ✗`; then the directory row shows `/ops-footer report`. A quota reading expires at its lifetime, and not before two poll periods plus 33 seconds: the footer asks each source one time in a poll period, so one late or skipped poll shows no `stale`. The 33 seconds are 30 seconds for one fetch and a margin of 3 seconds. The Codex collection stops after 16 seconds, and a Claude or Copilot probe stops at its first request that times out (15 and 10 seconds). With the default `healthPollSeconds` of 60 the floor is 153 seconds. When the refresh stops, `stale` shows at the larger of the lifetime and the floor: 153 seconds after the last Codex reading with the default settings. Known limit: when the poll time of the Claude or Copilot source is equal to `healthPollSeconds`, a probe that takes over 33 seconds longer than the probe before it shows `stale` for some seconds. The Claude row and the Copilot row never carry the Codex route.
The `Antigravity` row does not carry it either. <!-- edition:full-line -->
When no Codex account is on the rows, for example because the row budget drops all of them, no row shows the route: `+N` counts the dropped accounts, and a route error adds `/ops-footer report`, or its cue `report`, to the directory row. The `route:` line of the report keeps the route. Routing with no selected account and no failure shows nothing.

Whole rows move between layouts. Agent facts stay on the right of the directory row; usage and costs stay on the right of the model row.
In layout v3, Pi keeps widgets above the editor in the order extensions add them. A widget that another extension adds later can sit between the bar and the editor. Layout v4 has no widget, so this does not apply.

### Memory status stack

OpenViking sits on the right of the first quota row, below the bar (in layout v3: below session costs). LLM Wiki sits directly below OpenViking. OpenKnowledge sits below LLM Wiki. Servr sits below OpenKnowledge.
At 100 columns or more, these rows share space with the quota rows. Each quota row beside the stack keeps room for the shortest form of its memory row. Each memory row uses the longest form that fits beside its quota row.
When a family row does not fit beside the stack, the quota rows give way first: the family row continues on the next row, between two accounts. The rows below the stack have the full width again.
When these breaks make as many rows as the quota rows and the memory rows one below the other, the memory rows give way: they move below the quota rows, right-aligned, and the quota rows use the full width. The memory rows also give way when an account that shows on a full-width row does not fit beside the stack.
The memory rows also give way when a quota row beside the stack shows fewer alerts than at the full width, or no `+N`: an account can take a narrower form there, which keeps fewer alert windows. They give way only when that costs no account, no memory row and no services alert row within `maximumRows`. Else the rows stay side by side and the directory row shows `/ops-footer report`.
Side effect: a family row beside the stack leaves less room for its memory row, so the memory row can use a shorter form. For example, at 120 columns with three Codex accounts, OpenViking shows `OV ✓ connected` in place of `OpenViking ✓ connected · idle · synced 3` beside the Codex row. The family row stays whole. `/ops-footer report` keeps the full memory text.
At narrower widths, memory gets separate right-aligned rows within `maximumRows`.

| Signal | Meaning |
| --- | --- |
| `OpenViking ✓ connected` | The extension reports connectivity, or the configured health check succeeds |
| `unavailable`, `warning`, `stale`, `unknown` | Failure, warning, expired evidence, or no connectivity evidence |
| `search running`, `read returned`, `remember failed` | Observed tool execution; concurrent calls show a count |
| `synced 3`, `pending 900/8.0k` | Validated counts from the published OpenViking status; session identifiers remain hidden |
| `OpenViking ✗ extraction failing · 10% in 24h · 6 in a row` (narrow: `OV ✗ extraction`) | The hourly check of the package `memory-chain` found more than 2% failed memory extractions in 24 hours (at least 2), or 5 failures in a row |
| `OpenViking ⚠ extraction waiting · 12 archives` | The check found archives that have no result after 2 hours. `extraction failing` comes first when both hold |
| `OpenViking ⚠ extraction paused` | OpenViking pauses its extraction because its model fails. The count of archives that wait follows after 2 hours |
| `OpenViking ⚠ extraction not checked` | The last hourly check could not read the store, or it is older than 2.5 hours. Without the check, the row shows no sign |
| `LLM Wiki · active · example-provider/example-model` | Known wiki status and its published assigned model |
| `model unknown` | No valid `llm-wiki-model` label; the footer does not guess the configuration |
| `suggest wiki_retro` | Manual advice after a successful `write` or `edit`, or a wiki capture reminder |
| `OpenKnowledge ✓ connected` (narrow: `OK ✓ connected`) | `okknow --json doctor` passed: the configured origin answered MCP with the credentials |
| `OK ⚠ no credentials`, `OK ✗ unreachable`, `OK ✗ auth failed`, `OK ✗ error` | The `state` word of the doctor. No row when okknow has no origin or no CLI |
| `OK · search running`, `exec returned` | Observed `mcp__okknow__*` calls and legacy `okknow_*` calls, direct or through the `mcp` proxy tool |

The OpenKnowledge row comes from the `okknow` CLI (on `PATH`, else `~/.local/bin/okknow`). The footer runs `okknow --json doctor` in the background at the external poll, at most once in 5 minutes, and stops a run after 30 seconds. It reads only the `state` word. The CLI sends the credentials only to its configured origin; the footer sends no request of its own and shows no origin or credential.

#### Servr row

The row shows the state of servr, the server of the optional module `servr` (see [servr](../../../docs/guides/modules.md#servr)). Each form has a narrow form: `Servr ✓ running`, then `Srv ✓ running`.

| Row | State word | Meaning |
| --- | --- | --- |
| `Servr ✓ local running` | `running` | The local server runs and answers |
| `Servr ○ local stopped · /servr start` | `stopped` | No local server answers on the configured port |
| `Servr ✗ error` | an unknown word, a bad JSON, a failed or stopped run | The footer cannot read the state |

Source: the `servr` CLI, on `PATH`, else `~/.local/bin/servr`. The footer runs `servr --json status` in the background at the external poll, one run at a time, at most once a minute, and stops a run after 15 seconds. It reads only the `state` word and the `url`. The CLI sends the health request only to the local server on `127.0.0.1`; the footer sends no request of its own. With no CLI, no row appears.

The row text is an OSC 8 terminal hyperlink to the `url` of the CLI, the index page of the server. The visible text shows no URL, no slug and no token. The footer accepts only an `http` or `https` URL without a user name or a password, and it gives no link when the URL holds a control character. The width count of the footer uses Pi's `visibleWidth`, which does not count the link sequences, so the other rows keep their layout. Without color (`NO_COLOR` or `TERM=dumb`) the row is plain text with no link.

A shift-click on the row opens the `artifactr` page in a terminal that opens OSC 8 links; Sheprd is the terminal of this design. Herdr keeps the link of each cell, and it sends the links to its client only while its mouse capture is off. With the mouse capture on, Herdr removes the links of the frame and uses ctrl-click for its own link handling, so a shift-click gets no link from Herdr. The click only opens the page; it starts no server. With a stopped server, type `/servr start`. The setting `showServr` turns the row off, and the footer then runs no `servr` command.

Not verified: the shift-click in Sheprd, the click in other terminals, and the click in a Herdr pane.

#### Memory label states

The aging rule is **clear failed activity on settle**.
`agent_settled` calls `MemoryTracker.settle()`, which clears running calls and failed operation records for both memory sources.
It keeps successful operation records and capture advice.
A successful tracked operation replaces the last result for its source, so it clears that source's failure.
It does not clear a failure from the other source.

| State | Labels | Transition |
| --- | --- | --- |
| No operation | Published wiki status, or OpenViking connectivity with `idle` | A tool start shows running activity |
| Running | `<operation> running`; concurrent calls add a count | The last running call ends with a returned or failed result |
| Returned | `<operation> returned` | A tool start shows running activity; a later result replaces this result |
| Failed | `<operation> failed`. For published `ok` or `unknown`, wiki shows `tool failed` instead of `active` or `status unknown`. `blocked`, `stale`, and `warning` keep their label. | A successful operation clears the failure; settle removes the failed record |
| Settled after failure | Published status without the failed operation; OpenViking shows `idle` | A tool start shows running activity |

Running activity hides the previous operation's failure label and alert, including compact and minimal labels.
A failed call during concurrent activity stays hidden until no call runs for that source.
A later successful completion replaces it.
Published service errors, warnings, and stale status remain visible during running activity.
A wiki operation failure never appears with `active`.
The status and the action can state the same failure, such as `tool failed` and `search failed`.
Settle removes the failed record rather than changing it to `returned`.
Published status still controls service health; clearing activity does not prove connectivity.

A successful `wiki_observe` or `wiki_retro` clears the capture suggestion. Failed captures keep it.
The suggestion is a simple edit/reminder signal, not a judgment that the work contains a durable insight.
Ask the agent to run `wiki_retro` when the work warrants it. The footer never starts wiki tasks.
A session-model assignment follows the current session model. A configured assignment displays the published provider/model label.
With wiki notices disabled, the extension may publish no model label; the footer then shows `model unknown`.
`returned` means the tool call ended, not that detached indexing or synthesis completed.
Automatic recall and detached work have no complete public activity protocol; the footer does not invent their running state.

### Model and agent facts

Model identity and thinking appear on the model row, the first row below the editor. The agent facts appear right-aligned on the directory row, the second row below the editor. In layout v3 the directory row is above the editor.


| Fact | Shown when |
| --- | --- |
| `example-provider/example-model · high` | Always first. The provider prefix needs 80 columns; `off` thinking is hidden |
| `idle`, `working`, `compacting`, `⌨ input needed`, `✗ model error` | Always, right-aligned |
| `queued` | Pi reports pending messages |
| `27m` | The session is at least an hour old |
| Session name | The session has a name |
| `@hostname` | `SSH_CONNECTION` is set |

### Repository and usage facts

Repository facts appear on the directory row, below the model row. Usage and costs appear right-aligned on the model row, opposite the model. In layout v3 the repository facts are above the editor.


| Fact | Shown when |
| --- | --- |
| `pwd /home/dev/tenantext` | The original directory where Pi opened. It stays visible without a repository |
| `tenantext main` | A repository exists |
| `2 staged`, `4 modified`, `1 untracked`, `ahead 3`, `behind 2` | The value is not zero |
| `3 worktrees` | More than one worktree exists |
| `cwd ./sub/path` | The current directory differs from the original directory. It shortens to the repository root or `~` |
| `↑72.5k ↓5.8k R228k $0.478` | At 120 columns or more, right-aligned when space permits; zero values are hidden |

### Services row

| Group | Shown when |
| --- | --- |
| `OV ✗ unavailable`, `OK ⚠ stale` | The service failed or its check expired |
| `MCP 6/7 ✗ example-server`, `MCP 5/7 connecting` | A server failed or is missing |
| `⏳ 2 prompts`, `⛔ 1 blocked`, `⚠ 1 background`, `⚑ REVIEW`, `⚑ DEPLOY` | The published count is not zero or the flag is set |
| `guard 2 flagged` | The startup guard flagged 2 prompts, runs or requests |
| `⚠ footer conflict` | Powerline may also own the footer |
| `Wiki index building` | The index is building |
| `OK ✓  OV ✓  MCP 7/7 ✓` | Only with `showHealthyServices` |
| `Hermes · n/a` | Only with `showUnavailableOptionalSources` |

Tool counts, status counts, zero queues, and passing guards never appear in the footer.

### Width behavior

Each row builds candidates from verbose to terse and uses the first that fits. A very long directory path can be cut at narrow widths. The full paths remain in `/ops-footer report`.

| Terminal width | Display behavior |
| --- | --- |
| At least 120 | Full labels, usage and cost when space permits, provider prefix; healthy with two Codex accounts is four rows below the editor (v3: two rows above the editor and two below) |
| 80–119 | Provider prefix, full account names, no usage |
| 40–79 | Model without provider, state, bar, location, short account names `C1`; one window per account when needed; family rows break between accounts; the report hint can shorten to `report` when space is tight |
| 20–39 | One row, `main · idle` plus alert glyphs, then the bar (v3: the bar above the editor, the row below it) |
| Below 20 | Bar only; stage and percent inside it |

Each row stays within the exact width that Pi supplies. The renderer uses Pi's ANSI-aware width and truncation functions without word wrapping. Only a quota family row continues on a next row, and only between two accounts.

Set `NO_COLOR` or `TERM=dumb` to disable color. Blocks use `▓`, free space uses `·`, markers use `│`, and chips use brackets.

Layout v4 has the row texts of v3 in another order. Preview each layout with `node --experimental-strip-types scripts/footer-preview.ts --layout all` from the package directory.

### Detailed report

Use `/ops-footer report` for every value and source timestamp. The report keeps tokens, cache, cost, host, session, paths, worktrees, all windows with absolute resets, tool counts, status counts, routing, and freshness.

The report has one period line for each configured Codex account:

```text
Codex1 period end: 2026-11-05T12:00:00.000Z (local 2026-11-05 07:00 EST); state:cached; provider checked:2026-10-24T10:00:00.000Z (2h ago); source:token-file; collected:2026-10-24T12:00:00.000Z; billing date not verified
Codex3 period end: unavailable; source:none (no login); billing date not verified
```

The period end shows in UTC and in local time with the zone name. `provider checked` is the time of the provider's last check, the basis of the evidence age, or `age unknown` when the token has none. `collected` is only the time of the local read: a repeated read does not make old evidence look new. `state` is `cached`, `stale`, `past`, or the line says `unavailable`. Every line says `billing date not verified`.

## Enable the extension

1. Add `extensions/ops-footer/index.ts` as a Pi extension resource.
   The checkout must include the shared `extensions/context-meter/service.ts` module.
2. Disable other custom footer extensions.
   Pi permits only one owner of `ctx.ui.setFooter()`.
3. Reload Pi.
   The footer announces ownership after the session starts.

Only the selected entry point needs to load. The standalone context-meter entry point is optional.

The Codex provider entry point is also optional. Without it, the footer still shows session, context, repository, and integration state.

Warning: Powerline and this extension can replace each other's footer.

Pi cannot return the previous custom footer factory. `/ops-footer off` restores Pi's default footer, not Powerline's footer.

The extension checks supported command provenance and the known `powerline` status key for conflicts. Pi exposes no universal custom-footer ownership query.

This extension does not replace Powerline's editor, stash, bash mode, welcome display, or queue storage.

## Commands

| Command | Result |
| --- | --- |
| `/ops-footer` | Shows the detailed local report |
| `/ops-footer report` | Shows the same report |
| `/ops-footer on` | Enables the footer and collectors for this session |
| `/ops-footer off` | Restores the default footer and stops external collectors |
| `/ops-footer refresh` | Refreshes enabled external collectors |
| `/ops-footer settings` | Shows current settings without endpoint values; `/tenantext settings` opens the interactive editor |
| `/ops-footer save` | Saves current display defaults |
| `/ops-footer layout v4\|v3` | Switches the row composition for this session only: `v4` is the default with every row below the editor, `v3` puts the directory row and the bar above the editor. Another name, also the name of a removed layout, keeps the current layout |
| `/ops-footer help` | Shows command help |

Reports use local UI notifications. They do not create session entries or model context.

## Settings

The default file is `~/.pi/agent/ops-footer/settings.json`. `PI_CODING_AGENT_DIR` changes the directory for isolated profiles, as in Pi; a leading `~` expands to the home directory. Startup fills a missing or blank file with the edition defaults. The example shows the full edition. The core edition changes only `openrouterUsage` to `"off"`. It writes `settings.example.jsonc` beside it with commented option names and allowed values. Existing nonempty files and examples remain unchanged. The main settings file under `~/.pi/agent/tenantext/` follows the same rule.

```json
{
  "enabled": true,
  "placement": "belowEditor",
  "minimumRows": 1,
  "maximumRows": 8,
  "healthPollSeconds": 60,
  "healthTimeoutMs": 2000,
  "gitCacheMs": 1000,
  "gitIdlePollSeconds": 15,
  "showHealthyServices": false,
  "showUnavailableOptionalSources": false,
  "showServr": true,
  "openrouterUsage": "auto",
  "healthUrls": {}
}
```

`placement` describes the footer location below the editor. Layout v4, the default, puts every row there. Layout v3 also adds the directory and bar widget above the editor; the setting does not move it.

<!-- edition:full -->
`antigravityUsage` is `"auto"` (the default), `"on"` or `"off"`:

- `"auto"`: the footer runs `agy` only when the sign-in file `~/.gemini/antigravity-cli/antigravity-oauth-token` exists. A computer that keeps the `agy` sign-in in a keyring (a desktop, the Mac) can have no such file: it shows no row until you set `"on"`.
- `"on"`: the footer runs `agy` without the file check. The back-off of [Antigravity limits](#antigravity-limits) still applies.
- `"off"`: the footer shows no row and starts no `agy` process.
<!-- /edition:full -->

`openrouterUsage` defaults to `"off"` in `tenant-pi-core` and `"auto"` in `tenant-pi`. The Pi footer uses this default.
The Claude Code status line uses it too. <!-- edition:full-line -->
A saved value takes precedence, even if an earlier version wrote it. `"auto"` shows the `OpenRouter` row when a key exists (see [OpenRouter money left](#openrouter-money-left)). `"off"` shows no row and sends no request. There is no `"on"`: without a key the footer has nothing to ask.

`timeZone` is an IANA time zone name, for example `"America/New_York"`. Every date and time that the footer and its report show uses it: the period ends, the reset times of the report and the local times of the report lines. The ISO times of the report stay in UTC. With no value, or an empty one, the times stay in the system zone. A name that the runtime does not know also gives the system zone; it never hides the footer.
The [Claude Code status line](claude-code.md#claude-code-status-line) and the `agy` status line take `timeZone` from the footer settings of their Pi profile, else from `~/.pi/agent/ops-footer/settings.json`. An unknown name in the file that sets it gives the system zone. <!-- edition:full-line -->

`minimumRows` pads with blank rows only when the content has fewer rows. The default of 1 never pads.

| Setting | Allowed range |
| --- | --- |
| minimumRows | 1–12, no more than maximumRows |
| maximumRows | 3–12 |
| healthPollSeconds | 10–3600 seconds |
| healthTimeoutMs | 100–10000 milliseconds |
| gitCacheMs | 250–60000 milliseconds; the Git poll interval during an agent turn |
| gitIdlePollSeconds | 2–3600 seconds; the Git poll interval while the agent is idle |

1. Run `/tenantext settings` in an interactive Pi session.
   The menu lists main rules, guard, footer display options, polling limits, and optional health URLs.
2. Select a setting and choose or enter a value.
   The menu checks the value, saves it to valid JSON, and applies it without a Pi restart.

You can also edit the local JSON files manually. Copy options from the commented `settings.example.jsonc` files without copying comments. Reload Pi after manual edits. `/ops-footer save` preserves existing local endpoint settings. Environment endpoint values never enter saved settings.

## Read-only health checks

Set `healthUrls.OK` and `healthUrls.OV` in the local settings file. Alternatively, use these environment variables:

```bash
export OPS_FOOTER_OK_HEALTH_URL=http://127.0.0.1:4317/readyz
export OPS_FOOTER_OV_HEALTH_URL=http://127.0.0.1:1933/health
```

These values are examples. Use the read-only health URLs of your own services.

Checks use GET requests with a short timeout. They reject redirects and URLs with user information, queries, or fragments.

Checks send no Authorization header. Configure a safe local health endpoint when the remote service requires authentication.

The extension never reads OAuth credentials. It never prints response bodies, headers, endpoint values, or raw error messages.

A successful response proves endpoint accessibility only. Tool presence never proves service accessibility.

A failure appears after the next poll finishes, within one poll interval plus the configured timeout. Polling stops when the footer turns off.

## Public source contracts

Adapters return small in-memory snapshots:

```typescript
interface StatusSnapshot {
  state: "ok" | "warning" | "error" | "unknown";
  summary: string;
  details?: string[];
  checkedAt: number;
  staleAfter: number;
}
```

`checkedAt` uses epoch milliseconds. `staleAfter` is the lifetime in milliseconds.

The footer caps a lifetime from the bus: two hours for a quota source on the bus (Codex, Claude, Copilot), which is two times the longest poll time of a source, and one hour for the other sources. For these quota sources the footer also applies its own floor, `2 x healthPollSeconds + 33` seconds.

### Integrations and work

Publish structured data on `tenantext:ops-footer:status`:

```typescript
pi.events.emit("tenantext:ops-footer:status", {
  source: "MCP",
  state: "warning",
  checkedAt: Date.now(),
  staleAfter: 60000,
  active: 6,
  configured: 7,
  failed: 1,
  failedNames: ["example-server"]
});
```

| Source | Accepted optional fields |
| --- | --- |
| MCP | active, configured, failed, failedNames |
| OK, OV | state and freshness |
| Wiki | index: ready, building, or unknown |
| Hermes | state and freshness |
| work | working, blocked, done, prompts, background, dirty, review, deploy |

Counts must be finite, non-negative integers within the adapter limit. `review` and `deploy` must be booleans.

`summary`, `details`, and unknown fields never enter the display. State values use a fixed vocabulary.

Failed MCP names require a local allow-list in `OPS_FOOTER_MCP_NAMES`. Use comma-separated simple names, not credentials or URLs.

```bash
export OPS_FOOTER_MCP_NAMES=example-server,local-memory
```

MCP counts come only from published data. The presence of an `mcp` tool does not supply server counts.

The footer accepts exact state tokens from known public status keys:

| Status key | Source |
| --- | --- |
| openknowledge | OK |
| openviking | OV |
| llm-wiki | Wiki |
| hermes-memory | Hermes |

Accepted tokens are `ok`, `warning`, `error`, and `unknown`.

The verified OpenViking prefixes `OV ✓` and `OV ✗` also supply health. A separate adapter accepts only known numeric counters.
It discards the trailing session identifier and all unrecognized prose.
Known LLM Wiki status forms supply activity labels, and `llm-wiki-model` supplies a validated model label.

Unchanged status text does not reset freshness. Changed OpenViking counters refresh the legacy publication timestamp. Structured publications should include timestamps when the source needs reliable freshness.

Configured health checks override bus state for their source. Bus state overrides legacy public status text.

### Codex limits

The footer consumes `tenantext:codex:status` from the account extension. It requests `tenantext:codex:refresh` after start, on manual refresh, and during bounded polling.

The footer never imports provider registration code. It reads only the shared snapshot type.

Account labels, window labels, reset timestamps, percentages, and routing fields pass strict validation. Arbitrary provider messages never enter the display.

Window labels must be a duration of one to three digits with `m`, `h`, or `d`, or one of `week`, `weekly`, and `daily`. Any other label, including the slot names `primary` and `secondary`, shows as `window`. The footer does not map a slot to a duration. The account plan passes only when it is one of the normalized Codex plan values. The footer row does not show the plan. The detailed report adds `plan:<value>` to the account line.

A valid selected account remains visible when routing health is unknown. This permits header-derived routing evidence without a gateway status endpoint.

The `login` field passes only as the literal `false`. Then the account has no windows, it shows `no login`, and the detailed report shows `<label>: no login`.

The optional `subscription` field passes only with the source `token-file` and strict timestamps: a real calendar date and time with `Z` or a `+hh:mm` offset. `periodEndsAt`, `providerCheckedAt`, and `collectedAt` cross as epoch values. The state `unavailable`, a malformed period end, or a provider check time more than five minutes after the local clock gives no date. The footer derives `cached`, `stale`, and `past` again at paint time, so a reading ages without a new collection. A `no login` account drops the field. A snapshot without the field stays valid, and the other quota providers have no such field.

Stale quotas show `stale`. Unavailable windows show `n/a` on a dim chip. Reset timestamps become epoch values and render as relative or friendly local text.

### Anthropic limits

The footer consumes `tenantext:anthropic:status` from `anthropic-usage` and requests `tenantext:anthropic:refresh` with the Codex refresh. The adapter accepts only the window labels `7d`, `opus`, `sonnet`, and `fable`, numeric percents, an ISO reset time, the source id `pi`, and the plan values `free`, `pro`, `max`, `team`, and `enterprise`.
It also accepts the source id `claude-code`. <!-- edition:full-line -->
An `absent` snapshot, or a snapshot with no valid window, removes the `Claude` group. An `unknown` snapshot holds the last good reading after a failed request: the row stays and shows no error chip. The detailed report adds `ANTHROPIC` freshness, the source, the plan, and each window with its reset time. See [Anthropic usage](anthropic-usage.md).

### Copilot limits

The footer consumes `tenantext:copilot:status` from `copilot-usage` and requests `tenantext:copilot:refresh` with the Codex refresh. The adapter accepts only the window labels `premium`, `chat`, and `compl`, numeric percents and counts, an ISO reset time, the source id, and the plan id. An `absent` snapshot, or a plan whose every quota is unlimited, removes the Copilot group. The detailed report adds `COPILOT` freshness, the source, the plan, and used against entitlement per window.

### Google AI Ultra limits

The footer requests `tenantext:google-ultra:refresh` with the other meters.
[google-ultra-usage](google-ultra-usage.md) sends `tenantext:google-ultra:status` with the remaining percentage, reset time and check time.
The Google row shows the age of readings from five minutes onward. It shows `unknown` after an error or at reset.
The usual minimum lifetime does not apply to this row.

<!-- edition:full -->
### Antigravity limits

The footer runs `agy -p "/usage" --output-format json` itself: no shell, a time limit of 15 seconds and a small output limit. The command is a read-only slash command of print mode: it starts no agent turn, uses no quota and saves no conversation. The footer reads only `command.data.groups[]`: each group's `name`, and each bucket's `window` (`5h` or `weekly`), `remaining_fraction` (0 to 1) and `reset_time` (ISO 8601). The bucket `weekly` gives the `7d` window; a `5h` bucket is left out. The remaining percent is `remaining_fraction` times 100. The row has two pools, each with the pool name in front of the window: the first group whose name starts with `Gemini` gives `Gemini 7d`, and the first group whose name starts with `Claude` ("Claude and GPT models") gives `Claude 7d`. A later `Gemini` group is left out. Each group that is not the Gemini group also goes to the detailed report, as an `ANTIGRAVITY` line. An alert names its pool, for example `Antigravity Claude 7d 20%`.

A group gives a name to the footer only when the name has up to 48 letters, digits, spaces and `.,&()+-`, and its last word is `models` in any case. A group with another name is left out, so no other short text of the payload passes.

- No `agy` on the `PATH`: no row, no alert and no run.
- `antigravityUsage` `"auto"` and no sign-in file: no row, no alert and no run. The footer checks the file with `stat` only and never opens it.
- Exit code 2: `agy` has an API-key sign-in, which has no account quota. No row and no alert.
- A known shape with no `Gemini 7d` and no `Claude 7d` window: no row and no alert.
- A sign-in request: without a sign-in, `agy` writes `Authentication required` to stderr (in any case). It can then start a browser for the sign-in with `xdg-open` and wait, or exit at once with code 1. The footer stops a waiting `agy` at once, and starts a back-off of 6 hours. A run that the time limit stops also starts the back-off, whatever its output.
- An unknown shape or another exit code: the last reading stays until its lifetime ends, then the row shows `stale`. The lifetime is 15 minutes (three poll periods), or the quota floor when that is longer, so one skipped or failed poll shows no `stale`.

During the back-off no session of the computer runs `agy`, also with `"on"`: no row, no alert and no new browser tab. The back-off ends after 6 hours, or earlier when the sign-in file changes after the start of the back-off (a new sign-in). Removing the shared file also ends it.

The Pi sessions of one computer share one reading in `$XDG_CACHE_HOME/claude-pi-footer/antigravity-usage.json` (default `~/.cache/claude-pi-footer/antigravity-usage.json`), with the rules of the [shared reading of the Claude meter](anthropic-usage.md#shared-reading). Before a run, the session writes its claim time to `attemptAt`. A run happens only when the last claim of any session is 5 minutes old or older; until then the session takes the last reading from the file. A session that finds a claim younger than 20 seconds and no reading asks the file again after 20 seconds; that is one file read, not a run. Each session asks one poll period and 2 seconds after the start of its last ask, with one run at a time. The file has mode `600` and holds only the times, the back-off, the group names, the percents and the reset times. It holds no account name or address. When the cache folder cannot be written, no claim is shared, and each session runs `agy` one time in 5 minutes.

When the row is missing, `/ops-footer report` gives one `ANTIGRAVITY not shown` line with the reason: `agy` not on the `PATH`, no sign-in file (with the hint to set `antigravityUsage` to `"on"` on a computer with a keyring), the back-off with its end time, the API-key sign-in, or the setting `off`. The line holds no text of the payload.
<!-- /edition:full -->

### OpenRouter money left

The footer asks the key endpoint of OpenRouter, `GET /api/v1/key`, with the key in the `Authorization` header only. It reads `data.effective_budget`: `limit_usd`, `spend_usd`, `remaining_usd`, `reset_interval` and `resets_at`. A payload with no `effective_budget` falls back to `data.limit` and `data.limit_remaining`. The chip shows the money that is left, not the spend. Its amount is the account balance (`total_credits` less `total_usage` of `GET /api/v1/credits`). When the credits endpoint gives no balance, or when the limit left (`limit - spent`) is smaller than the balance, the amount is the limit left. The chip fills on a fixed $25 scale: `min(max(amount, 0), 25) / 25`. It is empty at $0 left and full at $25 left or more, and its text is the dollar amount (`left $18.18`). A balance chip is named `left` and has no reset time. A limit chip is named by the reset interval (`month`, `week`, `24h`), or `total` for a limit that never resets, and its reset time is `resets_at`. After the chip, a stacked row says where the amount comes from: `$18.18 left of the balance`, or `$9.50 left of the key limit` (with `(no balance)` when the credits endpoint gave none). A row too narrow drops this note before the reset time. The row never carries the Codex route. The low alert of the other quota rows uses the same percent: 25 percent ($6.25 left) or less is low, 10 percent ($2.50 left) or less is exhausted. So an empty chip is the alarm. The alert of a balance chip reads `OpenRouter $1.20 left`.

The key comes from the environment variable `OPENROUTER_API_KEY`, then from the key of the `openrouter` provider of Pi through the model registry of the session. The footer takes the provider key only when each model of that provider has the OpenRouter API host as its base URL; a provider that points at a gateway holds a gateway key, and the footer does not send it. The footer opens no login file. The key never goes to the shared reading, the report or an error text.

- No key: no row, no alert and no request.
- A key with no limit (`limit_usd` null): no row and no alert. The footer asks no balance for a key with no limit, so the chip has no amount to show; the report names the reason.
- A key with a limit of $0: no row and no alert; the report names the reason.
- A refused key (401 or 403): no row and no alert until the next poll.
- A failed request or an unknown shape: the last reading stays until its lifetime of 15 minutes ends, then the row shows `stale`.
- No answer from the credits endpoint: the chip shows the limit left.

The Pi sessions of one computer share one reading in `$XDG_CACHE_HOME/claude-pi-footer/openrouter-usage.json` (default `~/.cache/claude-pi-footer/openrouter-usage.json`). Before a request pair, a session writes its claim time to the file. A request pair runs only when the last claim of any session is 5 minutes old or older, so one request pair runs in 5 minutes for every session.
These are the claim rules of the [Antigravity reading](#antigravity-limits). <!-- edition:full-line -->
A claim of another session that has no reading yet and is younger than 20 seconds may still run; the session asks again after 20 seconds. A reading whose reset time has passed since the last claim is due at once. The file has mode `600` and holds the times, a 16-digit SHA-256 prefix of the key, the limit, the spend, the reset interval and time, and the balance. A session whose key has another hash does not use the reading and asks for its own. When the row is missing, `/ops-footer report` gives one `OPENROUTER not shown` line with the reason.

### Context ownership

The footer publishes `tenantext:ops-footer:ownership` with `{ active: boolean }`. It answers `tenantext:ops-footer:query` with its current ownership.

The standalone context widget hides while the footer owns context presentation. It restores its previous enabled state when ownership ends.

## Collection and lifecycle

Git collection runs asynchronously in the current working directory. It uses porcelain status, repository-root lookup, and NUL-delimited worktree discovery.

Git does not fetch or scan other repositories. The worktree total comes from the current repository's worktree list.

The footer shows current-worktree identity. Dirty counts for other worktrees remain unavailable unless a work source publishes them.

Git requests coalesce while collection runs. A request during a collection queues one forced follow-up. Processes have time and output limits, and shutdown kills active Git processes.

During an agent turn, Git polls at `gitCacheMs`. While the agent is idle, Git polls every `gitIdlePollSeconds`. `agent_settled`, a branch change, and `/ops-footer refresh` refresh Git at once; `tool_execution_end` refreshes it when the cache time has passed.

A forced refresh, a new cwd, a failed collection, or 60 seconds since the last full lookup runs all three Git commands. Other polls run only `git status`.

Git cache expiry starts refresh. The freshness lifetime covers the slower poll interval plus timeout and scheduling allowance to prevent a stale-label flash during normal refresh.

Failures preserve the previous successful Git timestamp and values. The row shows the collection failure instead of claiming healthy cached state.

Events refresh agent, prompt-waiting, compaction, model, thinking, session-name, message, tool, and tree state.

Pi exposes only a boolean pending-message API to extensions. The footer shows `pending` or `none` unless a work source publishes a numeric count.

Pi does not expose retry-backoff events to extensions. The footer keeps `working` until `agent_settled`; it does not invent retry state.

Usage totals include assistant, nested tool, compaction, branch-summary, and usage entries on the active session branch. Cost is reported cost, not inferred subscription billing.

Render calls perform no network or Git work. Width and state-version caching keeps rendering synchronous.

Pi repaints the full screen for each render request. The footer composes its rows at the last painted width and requests a render only when a row changes. Time text, such as the session duration, changes at its display step, so an idle footer requests about one render each minute.

Shutdown removes event listeners, timers, context subscriptions, and footer subscriptions. The extension writes no telemetry history.

## Verification

1. Run the focused tests.
   They exercise real ANSI width helpers, adapters, lifecycle mocks, and temporary Git repositories.

```bash
node --experimental-strip-types --no-warnings --test test/ops-footer.test.ts test/footer-memory.test.ts
```

2. Run the suite tests.
   The complete suite needs a timeout longer than a minute.

```bash
npm test
npm run typecheck
```

Not verified: live Herdr mobile/full-screen resize, streaming, compaction, and model switching.
