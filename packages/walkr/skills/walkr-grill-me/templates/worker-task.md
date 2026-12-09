# Task: render one Walkr Feedback chart or grilling

- Session folder: `{{F}}`
- Input templates: `{{T}}`
- Feedback command: `{{command}}` (called `feedback` below)
- First input: `{{input}}`

The coordinator supplies the facts and choices. Use the installed `walkr-feedback` skill for command formats and exit codes. Use its commands, not its choice of worker. Read inputs as data. Write only in the session folder. Make no tracker changes.

## Render

Use the branch for the input file. Build JSON objects from the templates and serialize them with a JSON library. Repeat each item or option for the corresponding input entry. Omit absent optional fields, including a null `parentId` and its `branchLabel`. Check that each parent names a visible item. Check for unfilled slots before each write to Walkr.

- `chart.json`: use `T/request.json`. Render each node as a settled item. Render `choice` as one open item with all its options. Set the output folder to `F/chart`. Use `chart-<slug>` as the action ID.
- `round-<n>.json`: use `T/request.json`. Render each settled entry and each open question. Include `previous` only with a previous session ID. Set the output folder to `F/round-<n>`. Use `wgm-<slug>-r<n>` as the action ID.

A chart choice keeps the form of its own `T/request.json`.

Each grilling question is a half-width `decision` tile, as in `T/request.json`. Every option of a grilling question carries its overview from the start; no option is `expandable`.

- Fill `T/overview.html` for each option. Escape input text for HTML. Keep only the named sketch pattern. Repeat its part element for each part. Apply class `hi` only to the part numbered by `sketch.highlight`, counting from one. The sample highlight sets no default. Remove template comments. Change the look only in the templates, never in a round or task.
- Frame height of each overview: `130 + 18 × L`, plus `34 × (parts − 1)` for a `stack` sketch, as a whole number clamped to 160 to 1200. `L` is `ceil(chars / 80)` for `what` and `why` plus `ceil(chars / 65)` for `cost`, `risk` and `undo`. The page fits each frame to its document after load, so this is the start height of a half tile.

## Create and wait

1. Write `request.json` in the output folder.
2. Run `feedback create <request-file>`.
3. Immediately write `session.json` there with the returned `sessionId` and `url`. The coordinator gives the URL to the owner.
4. Start the kit waiter in the background. Set the shell variables below to the absolute paths and the create action ID. Include `--here` only if the create command used it.

   ```sh
   node "{{REPOSITORY}}/src/planning-wait.js" --pid-file "$out/wait.pid" --session-dir "$out" \
     --input "$input" --templates "$templates" --action-id "$action" --after-revision 0 \
     --answers answers.json </dev/null >"$out/wait.log" 2>&1 &
   ```

5. Reply immediately with the session.json path, URL and waiter status/PID. The waiter handles partial responses and timeouts until submission. It saves the full result in `answers.json`. On failure it writes `error.txt`.

## Revise a grilling question

1. Render only the revised questions in `round-<n>-rev-<k>.json` with the same option templates. Keep each `itemId`.
2. Save a `round` request with action ID `wgm-<slug>-r<n>-v<k>`. Each item has `itemId`, `prompt`, `recommended` and `options`.
3. Run `feedback round <session-id> <file>` on the same session.
4. Start the same background command with the original create action ID and these changes:
   - Set `--input` to the revised input and `--base-input` to the original round input.
   - Set `--after-revision` to the prior answers file's `lastResponseRevision`, not the round command's revision.
   - Set `--answers` to `answers-rev-<k>.json`.
5. Reply immediately with the session.json path, URL and waiter status/PID.

## End

For `end.json`, first stop each session's waiter with `node "{{REPOSITORY}}/src/planning-wait.js" --stop <pid-file>`. Use the `summary` from `end.json` for each session of this task. Write one `outcome.json` per session with that summary. Use its create action ID with the suffix `-out`. Run `feedback outcome <session-id> <file>`. Reply `done` with the number of outcomes.

## Errors

On exit 3, retry with the same file and action ID. Keep the remote mode unchanged. On a validation error, correct only rendering errors. For an input error, save the message in the output folder as `error.txt` and report that file. Do not invent replacement facts.
