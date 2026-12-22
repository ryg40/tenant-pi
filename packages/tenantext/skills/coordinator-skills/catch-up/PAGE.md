# The catch-up page

Use Walkr Feedback with `workflow: grill-me` and the visual renderer `scripts/render_page.py`. Use plain words and names the owner knows. Give the effect on the user, not a commit log. Keep secrets, raw transcripts and private tool output off the page and out of the runner brief.

Render the page from structured facts, never hand-written HTML. See [FORMAT.md](FORMAT.md) for the JSON input schema and CLI flags of `scripts/render_page.py`.

## Items in order

| Item | Kind, width and actions | Visual form and content |
| --- | --- | --- |
| What waits on you (`waits`) | `component`, `full`, `accept-only` | HTML preview. Count and group every open call by area with headings, counts, approval-gate flow and status chips. Give the window. Show "0 calls" when clear. Put `waits.faster` below the gates under "Ways to go faster". |
| What happened (`happened`) | `component`, `full`, `accept-only` | HTML preview. Show `happened.paths` under "What you got" above the timeline. Give UTC times, subject lane chips and status nodes. Keep timeline captions under 100 words total, one line per subject, showing what changed for the user. |
| Status now (`status`) | `component`, `full`, `accept-only` | HTML preview. Follow [Status now form](#status-now-form): KPI strip, share bar, legend, area cards with visual trees and counted rings, compact roadmap strip and dated footer lists. |
| Answer to your question (`answer`) | `component`, `full`, `accept-only` | Only for a question in the command. Show the owner's words, the short answer, the evidence and one next step. |
| Open ticket scores (`scores`) | `component`, `full`, `accept-only` | HTML preview. Include only for `full`. Inline SVG bar chart by score band plus the full score table. |
| What is next (`next`) | `decision`, `half`, `submit-revise` | Grill-me tile. Compare the shortest path to a working version with 1 or 2 alternatives. Highlight the recommended first step and its cost in Option 1 (`opt-1`). |
| On the rails (`rails`) | `decision`, `half`, `submit-revise` | Grill-me tile. Verdict (`yes`, `partly` or `no`), reason and at most 3 proposals (`stop`, `wait` or `do first`). Compare the recommended direction (`opt-1`) with 1 or 2 alternatives. |
| Each open call (`call-<n>`) | `decision`, `half`, `submit-revise` | Grill-me tile. One decision per tile, with 2 or 3 real choices the owner can pick (`opt-1` recommended). A yes/no call gets two options (do it or hold it), with effect, evidence, risk and undo in the facts. Combine calls with the same decision into one tile first. |
| Ticket changes (`tickets`) | `component`, `full`, `accept-revise` | HTML preview. Show the exact approval sentence and the whole numbered write list (`W1`, `W2`, ...). Omit the item for an empty list. |

For one thread, replace `waits`, `happened`, `status`, `next` and `rails` with one short HTML `component` (`thread`, `full`, `accept-only`):

- **What this is:** the problem and why it matters.
- **Where it is:** what works, what failed and what still lacks proof, drawn as a visual tree with the ticket or branch, sources and gaps.
- **Still needed:** `still needed` or `can stop` with its evidence. Put a proposed drop on the approval list. Without a ticket, ask for acceptance of the drop as a `decision` tile only.
- **Next step:** one action or decision, recommendation first. Keep `answer` after `thread` for a question. Attach `scores` after these items for `full`.

## Results, waits and questions

- **What you got:** Group the timeline into 3 to 5 deliverable paths. Write for a junior developer. Name the result for the user, not the work, in at most 6 words. Give one sentence for what it delivers and one for how it helps the owner. Cite at least one timeline event by code in each path, for example `(H2)`. Keep ticket numbers, commits, branches and file names out of both sentences. Omit the paths if the records support fewer than 3 results.
- **Ways to go faster:** Give up to 5 suggestions. For each, name the wait it removes with a count or time from this window. Give the first step and say whether it needs the owner's word. Use fewer suggestions or none when the records show fewer measured waits. A suggestion grants no approval.
- **Answer:** Use at most 2 sentences for the short answer. Give up to 6 points, each with a label, state, detail, proof and source. Name what remains unknown. Keep the answer out of the status areas.

## Visual rules

- **Grill-me decision tiles:** Every `next`, `rails` and open call tile uses `kind: "decision"`, `tileWidth: "half"`, `actions: "submit-revise"`, `recommended: "opt-1"`, and 2 or 3 distinct options. Every option fills `walkr-grill-me/templates/overview.html` from the start (no `expandable` option and no Expand step): the five facts (`what`, `why`, `cost`, `risk`, `undo`), a sketch (`flow`, `stack` or `split`, 2 to 5 parts of at most 4 words each, one highlight) and three chips (`cost`, `risk`, `undo`). Frame height follows the `walkr-grill-me` formula (`130 + 18 * L`, plus `34 * (parts - 1)` for `stack`, clamped to `160` to `1200`).
- **Counted percentages only:** Show a progress bar or ring only from counted evidence (steps done of steps planned, tests passed of tests run, tickets closed of tickets in a map), always printing the base (for example `3 of 5 steps, 60%`). Without a count, show the status chip only. Never guess a percentage.
- **Status chips and legend:** Mark every tracked state with `done`, `running`, `failed`, `not-proven` or `waits`. For diagram nodes and roadmap steps that have not started, use `planned` (label `Planned`, dashed outline and its own icon); `planned` never counts in the KPI strip or progress counts, and is refused on counted items. Derive every group chip and every tree node with children from its items by fixed severity (`failed`, `waits`, `not-proven`, `running`, `done`). Pair color with a distinct inline SVG shape and text word so the page works for color-blind readers, and include a legend (adding `planned` only when the page uses it).
- **Item codes:** `render_page.py` prints a small code on each tile so the owner can name it in a comment: `S<n>` on each status leaf item, `R<n>` on each roadmap step, `G<n>` on each gate line, `F<n>` on each way to go faster, `H<n>` on each event of "What happened", and `C<n>` on each open call. The code does not replace the status chip. `codes.json` in `--out-dir` maps each code to its label and place. A code stays with its item through revisions and rounds, and a number is never used again (see `codes.json` in [FORMAT.md](FORMAT.md)).
- **Sandbox and phone safety:** Use inline CSS and inline SVG on the light architectural palette of `overview.html`. Include no `<script>`, external resources, `<iframe>`, `<form>` or navigation links inside preview HTML. Escape every input string for HTML. Keep layouts readable at phone width with no sideways scrolling.

## Status now form

The reference Status now layout is the base form; any later change of the form starts from it. Follow these limits when writing the facts file:

- **Areas:** 2 to 4 areas, each named for a subject in at most 4 words. Do not make an area for "other", and do not put a free question in a status area.
- **Leaf items:** at most 18 leaf items total.
- **Item labels:** at most 6 words, a short noun phrase (no sentence); put the finding in `detail`.
- **Children:** use `children` only for the steps of one work item, at most 5 children and no nested grandchildren.
- **Detail:** 1 sentence, at most 22 words.
- **Proof and source:** include `proof` and `source` (with a date where it applies) on each top item; children need neither. Put a date on every entry in `status.sources`.
- **What waits:** write `waits.gates` lines (`from`, `gate`, `to`) for the open calls (at least 1 when calls exist and at most 1 per open call) instead of custom `waits.diagrams`, and keep `waits.approvalNote` to at most 25 words.
- **Diagram and roadmap:** at most 1 diagram in `status`, and the status must read without it. Put at most 4 steps in `roadmap` with label, state and cost only (no `detail`).
- **Sources, gaps, gates:** at most 3 `sources`, 4 `gaps` and 2 `gates`.

## Over 12 items

Walkr Feedback allows at most 12 items per session. Combine calls with the same decision into one tile first. Never pack remaining calls into one numbered text list.

When more than 12 items remain, split them into linked round sessions:

1. Round 1 counts `answer` and `scores` when present alongside the other base items. Fill the remaining places with open call tiles. Keep `tickets` off Round 1 so the owner settles every call before approving writes. The `waits` preview states how many calls appear now and how many follow in the next round.
2. Wait until Round 1 reaches `submitted` (`answers.json`). Walkr requires at least one submitted response on the earlier session before accepting `previous`.
3. Send Round 2 to the same runner pane with `previous` set to Round 1's `sessionId` (`--round 2 --previous-session-id <session-id>` on the full facts file, or a dedicated `mode: "followup"` JSON if Round 1 answers changed later calls or ticket writes). Add `--previous-codes <F>/round-1/codes.json` to either form, so that each call keeps its code. Repeat for further rounds of up to 12 items, placing `tickets` at the end of the final round.
4. At the end, record the outcome on every linked session.

## Runner and responses

1. Check Walkr availability first: run `python3 scripts/render_page.py --resolve-walkr` from this skill directory and confirm `walkr-feedback --help` works. `render_page.py` locates the installed Walkr templates (`walkr-grill-me/templates/overview.html`), `src/planning-wait.js` and `walkr-feedback` in both full and core editions by checking the kit sibling `packages/walkr`, then the resolved `walkr-feedback` command link, then the rendered `walkr-grill-me/SKILL.md` written by Walkr setup (or an explicit `--templates` / `--walkr-root`). If Walkr is absent, follow [Without Walkr](#without-walkr).
2. Write the structured facts JSON (`catch-up.json`) in a private session folder `F` under `.local/` (or `mktemp -d` if the project has no session folder). Follow the `walkr-feedback` instructions of the optional Walkr module for command formats and exit codes. If the command names a runner, that worker runs the page itself. Otherwise the coordinator starts one Herdr `worker` pane with the owner's worker role model and thinking level. Give this render-only worker `F`, the renderer and facts paths, the paths from `--resolve-walkr` and the round number. Keep the runner pane open until `done`.
3. Render Round 1 with `--strict` first: `python3 <catch-up-dir>/scripts/render_page.py <F>/catch-up.json --strict --out-dir <F>/round-1` (adding `--round 1` when items exceed 12). The coordinator or the runner corrects the facts file for each finding in `form-findings.txt` and gives the page to the owner only with 0 findings, or re-renders without `--strict` with a named reason for each finding that stays. That script serializes JSON with Python's `json` library, fills `walkr-grill-me/templates/overview.html`, checks all fields and writes `request.json`, `wait-input.json`, `codes.json` and `form-findings.txt`. The runner runs `walkr-feedback create <F>/round-1/request.json`, saves `sessionId` and `url` to `<F>/round-1/session.json` immediately, starts the kit waiter in the background and replies immediately with the `session.json` path, URL and waiter PID:

   ```sh
   node "<walkr-root>/src/planning-wait.js" --pid-file "$out/wait.pid" --session-dir "$out" \
     --input "$out/wait-input.json" --templates "$templates" --action-id "$action" \
     --after-revision 0 --answers answers.json </dev/null >"$out/wait.log" 2>&1 &
   ```

   Include `--here` only when `create` used `--here`. On exit 3, retry with the exact same file and `actionId`.
4. Watch for `<F>/round-1/session.json` with Herdr's `watch.py`. Give only that full link in the [dummies report form](../dummies/REPORT.md), with one Owner row to open and answer the page. Keep the required context bullets about using the page. Put no findings or separate questions in chat.
5. Watch for `<F>/round-1/answers.json` (or `answers-rev-<k>.json`) with repeated `watch.py` calls while also checking the runner reply and `error.txt`. On error, stop and report it without tracker writes. `planning-wait.js` advances across `partial` responses and retries timeouts until `sessionStatus` is `submitted`. A timeout leaves unanswered items open and authorizes nothing.
6. For any item answered `another-round`, write `<F>/round-<n>-rev-<k>.json` with only the revised item(s) keeping each `itemId`, and send it to the same runner pane (`herdr_watch_start` in Pi, `ask.py` elsewhere). The runner renders the revision with `render_page.py <file> --revise --rev <k> --out-dir <F>/round-<n>`, runs `walkr-feedback round <sessionId> <F>/round-<n>/round-rev-<k>.json`, and restarts `planning-wait.js` with the original create `actionId`, `--input "$out/wait-input-rev-<k>.json"`, `--base-input "$out/wait-input.json"`, `--after-revision <prior lastResponseRevision>` (never the `round` command's revision) and `--answers answers-rev-<k>.json`.
7. Check the final replies against the displayed items. The `tickets` item must say: "Accept approves exactly these ticket changes. Choose Another round to change or refuse them." For a refusal, replace that item in-place with a receipt for no writes (`refusalReceipt: true`). Require a new `Accept` for any revised list. If another answer conflicts with an accepted list, stop the writes. Neither an option pick, silence, a comment nor acceptance of any other item approves a write.
8. After acting, send `<F>/end.json` (`{ "summary": "..." }`) to the runner pane. The runner stops each round's waiter with `node "<walkr-root>/src/planning-wait.js" --stop "$out/wait.pid"`, saves the outcome once per linked session with `walkr-feedback outcome` (using `<create-action-id>-out`), confirms each with `walkr-feedback view` and replies `done`. Include each write result, the pane cleanup and any unresolved call in the summary. Without a response, stop the waiter, save no Walkr outcome and record the timeout locally instead. Verify `done`, close the runner pane by ID, give the link again in the closing report and flag any timeout or failed outcome save.

## Without Walkr

A runner worker returns these facts to the coordinator and asks nothing.

If the command or runner is unavailable, or creation fails, show the same material in chat. Load the grilling skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi.
In `agy`, read its SKILL.md too. <!-- edition:full-line -->
Follow "How to ask, by harness" for the question tool and its text fallback. Ask up to three independent questions per round. Wait for each round before the next.

Show the final numbered list separately. Ask whether to approve exactly that list. Only an explicit yes to that question counts. Save the answers and outcome in the session folder and report the results in chat.
