# The compact report

Use this form when the state check of `REPORT.md` shows `format: compact`. The rules of `REPORT.md` hold too. Pi and each other harness use the same form: plain Markdown lines with no table and no code fence.

```markdown
**REPORT 3** The fix is merged; the tag check failed

- **[1]** Done: The footer fix is on main at commit 1a2b3c4.
- **[2]** Failed: The macOS check of the tag failed. https://git.example.org/team/project/actions/runs/812
- **[3]** Needs approval: The release entry of the tag waits for the owner.
- **[4]** Proposal: Remove the old worktree after the release.

**Warning:** The tag is public, and its macOS check failed.

**Next:**
- **[a]** Owner decides, after the macOS check passes: Make the release entry, or hold the release.
    - The release entry lists the changes for the public tag.
    - Your approval lets the agent publish the entry after the check passes.
- **[b]** Agent: Open a ticket for a second macOS runner, which is outside this task.

A new run of the check uses the same tag. Do not move the tag by hand.
```

- `REPORT <n>`: the number of the report in this session, then the result in 8 words or less.
- Items: one or two short sentences each, 25 words or less. Put active subjects first.
- The state word of an item keeps completed work, failed checks, unverified results, proposals and pending approval apart.

| State | Meaning |
| --- | --- |
| `Done` | Completed and checked. |
| `Failed` | A step or a check failed. |
| `Unverified` | Done, but not proven. |
| `Running` | In progress now. |
| `Blocked` | It waits for another item or for a fact. |
| `Proposal` | A suggestion. Nobody approved it. |
| `Needs approval` | Ready, but it waits for the owner. |
| `Retired` | Stopped or replaced. |

- `**Warning:**`: 0 to 2 lines for a risk, a failed check or an unverified limit that the reader must see. A warning does not replace the item of a failed check.
- `**Next:**` replaces the old `Open`. Each `Owner` and `Owner decides` action comes before each `Agent` action, so the owner actions have the first labels with no gap. In each group, the first action is the recommended action. Add as many actions as needed for other unfinished or unverified work, in this order. Each action has an independent lowercase label, its actor and its condition, when present. Name relevant subjects in words; action labels do not identify report items. Actions are proposals, not authorization.
- Actors: `Agent` acts. `Owner` acts, when only the owner can do the step. `Owner decides` means that the owner must decide, and the action text gives the choices.
- `**Next:** None.` and a reason: no safe next action, or no work is left. The reason says which. Then no action line follows.
- The block is the whole answer. Its `REPORT` line gives the result, and its first item answers the question of the user, when there is one. Before the block, write only the `added:` line of `REPORT.md` section 5 and at most one sentence of status: no prose summary of the result. After the block, write 1 to 3 short sentences of ordinary prose: only the steps and the pitfalls that the block does not say. Do not repeat the block.
- A program reads the block, so keep its form exactly: the lines in the order of the example, the first action directly below `**Next:**`, no empty line between the actions, no space at the end of a line, and no colon in a condition, except in a time such as 08:45. The prose after the block follows an empty line.

## Report numbers and action labels

1. Number the main items `1`, `2`, through `N`, in order. Restart at `1` in every report and outcome.
2. Label next actions independently `a`, `b`, through `z`, then `aa`, `ab`, through `az`, `ba`, through `zz`, then `aaa`. Continue as bijective base-26: carry `z` to `a` and increase the letter to its left; prepend `a` when all letters carry.
3. Restart next-action labels at `a` in every report and outcome. Neither sequence has a count cap.
4. A number identifies an item only within that report. A lowercase label identifies only a next action, never a numeric subject.

## The outcome

At the end of the work (`REPORT.md` section 5), this outcome report replaces the report. It has the same form.

```markdown
**OUTCOME** The plan is settled; live changes wait for approval

- **[1]** Done: The two routes of the service had one shared timeout.
- **[2]** Done: The owner chose eight slots in the question tool.
- **[3]** Needs approval: The new service profile is ready, but it is not live.
- **[4]** Unverified: The health check of the new profile did not run. https://status.example.org/service/health
- **[5]** Done: The session entry is in the log DUMMIES.md.

**Warning:** Clients wait while the cache copy runs after the change.

**Next:**
- **[a]** Owner decides: Approve the new profile, or ask for changes.
    - The profile lets the service handle eight requests at once.
    - Your approval lets the agent change the live service and check its health.
- **[b]** Agent, after the owner approves the new profile: Change the profile and run the health check.

Tell the users of the service about the wait before the change.
```

- `OUTCOME`: the result at the end of the session, in 12 words or less. It is also the `--summary` text of the log entry.
- Items: include the subjects of the session with their final states. Restart item numbers at `1` and independent next-action labels at `a`, as above. Neither sequence has a count cap.
- Each item names its real resources (a repository, an endpoint, an external tool, a URL) and the most important fact about them.
- `**Warning:**`, `**Next:**` with its context bullets, the prose after the block and the URL rules are as in the report. Use no table at the end of the work.
