# Layout and names

The scripts apply these rules. You do not set tabs, panes or names by hand.

## Names

| Thing | Pattern | Example |
| --- | --- | --- |
| Workspace | The project. The user sets it. | `Example-Workspace-2026` |
| Tab | `<role>` | `coordinator`, `researcher`, `scout`, `worker`, `reviewer` |
| Agent name | `<project>-<role>-<n>` | `example-workspace-scout-2` |
| Pane label | `<agent name> <harness>:<model>/<thinking>` | `example-workspace-scout-2 pi:example-model/xhigh` |

- `project` is the workspace label in lower case. Each character outside `a-z0-9` becomes `-`. It is cut to 17 characters, so that the name of each role has 32 characters or less and all names of a project start with the same word.
- `role` is the full role word. It is the same word as the `--role` input and the tab label.
- `n` starts at 1. A new agent gets the highest live number for its project and role, plus 1. For coordinators, `n` is the generation: `-2` took the handoff from `-1`.
- `spawn.py` waits up to 60 seconds for the user's pane creation lock for the backend.
  It holds the lock across all spaces while it reads the names, chooses a name and creates the pane.
  On Herdr 1 the pane record reserves the name and shell during agent startup outside the lock, for up to ten minutes.
  On herdr-core the lock ends when `hc run --bg` returns, before the wait for the agent.
- The agent name is the handle for `ask.py`, `last-reply.py` and `close.py`. It is unique on the Herdr server.
- The first word of a pane label is always the agent name. The second word is for the human reader.

## Tabs

| Rule | Detail |
| --- | --- |
| One tab for each role | All agents of a role in a workspace share the tab of that role. |
| Role tabs are first | Order: `coordinator`, `researcher`, `scout`, `worker`, `reviewer`. Tabs of the user stay behind them. |
| `coordinator` is tab 1 | Always. |
| First use | The first session that uses the skill in a workspace is the coordinator. Its tab gets the label `coordinator`, moves to position 1, and the session gets the name `<project>-coordinator-1`. |
| Made on demand | A role tab appears with the first agent of that role. It goes away when its last pane closes. |

## Panes

| Role | Where the new pane goes |
| --- | --- |
| `coordinator` | Below the active coordinator pane. A handoff always goes down, never to the side and never to a new tab. On herdr-core the label `herdr.split=down` asks the app for this place (section "On herdr-core"). |
| All other roles | First agent: the root pane of the new role tab. Next agents: on Herdr 1 a free pane that `spawn.py` made before, or a split of the largest pane in the tab. A wide pane splits to the right, all others split down. On herdr-core the label `herdr.split=auto` asks the app for the same split rule. The app reuses no free pane. |

- The focus of the user does not move.
- `move.py` moves a session into herdr-core with its name and role. It joins the space that has the name of the workspace, and the tab of the role there (`SPAWN.md`, section 3c).
- `close.py` closes task panes of your workspace. It refuses coordinator panes, interactive sessions, and panes that `spawn.py` did not start.

## On herdr-core

In a pane of the Herdr app the same names and one tab for each role apply. The core has spaces and tab IDs, not tab labels:

| Rule | Detail |
| --- | --- |
| Space | The label `herdr.space` of the caller's terminal. The scripts never choose a space by a name or a folder. |
| Project | The place that the app shows for the terminal (label `where`), else its folder. |
| Role tab | A coordinator goes into the tab of the caller. Each other role gets the tab ID `"tb" + md5("<space id>:<role>")`, so all agents of a role in a space share one tab. |
| Tab name | `spawn.py` sets the label `herdr.tab.name=<role>`. The app names a new tab after it and never renames a tab that exists. An app without this label shows a number. When the caller of `init.py` is the coordinator of the space and the app on this machine shows its tab as the first one with the name `1`, `init.py` names the tab `coordinator` with `herdr-app do tab.rename`. Each other tab keeps its name. The app does not tell a first tab without a name from one that somebody named `1`, and has no rename with a condition: `init.py` can overwrite a first tab that somebody named `1`, or a name given at the same moment. |
| First use | `init.py` makes the first caller of a space without a coordinator its coordinator: a record and the label `skill.role=coordinator`. Its name stays. The first tab holds the coordinator: a caller with no `skill.role` label and no role name whose `where` label ends in ` / 1` or ` / coordinator` becomes the coordinator at the start of its session (next row). While another live terminal of the space is a coordinator, `init.py` claims nothing for any caller and names that terminal in one line on stderr. A caller with a task role name is never claimed. |
| Session start | The kit runs `init.py --session-start` at the start of each interactive session in a pane of the app. It uses the first-tab rule alone, and claims only when no other live terminal of the space is a coordinator. It claims no pane with a task role, a role name, the retired label, a handoff or the role prompt of a task session, and none with a coordinator record of another space. It waits for a missing `where` label, reads the terminal and the list of the space again directly before the write, and claims nothing when a rule no longer holds, the list is not complete or has another form, or another terminal got the role in the meantime. After 5 seconds it ends without a claim. It is silent, and an error changes nothing in the session. |
| Coordinator name | The first coordinator has no terminal name and counts as number 1. A coordinator that a coordinator starts (a handoff) gets `<project>-coordinator-2`, then `-3`. |
| Handoff pane | The new coordinator of a handoff gets the label `herdr.split=down`. No other role gets this value. The app reads the label one time, when it places the pane. The value `down` puts the new pane below the target, with the same width; the app also knows `right`. The target is the pane of the parent terminal, the caller, when it is in the same tab, else the last pane of the tab. An older app ignores the label and puts the pane to the right of the last pane of the tab. |
| Role tab pane | Each role other than coordinator gets the label `herdr.split=auto`. The app splits the visible pane of the tab with the largest area, the first of equal panes. A wide pane splits to the right, all others split down. The parent does not matter. When a pane closes, its share goes back to the pane that it was split from. The label does not apply to the first pane of a new tab. An older app ignores the value and puts the pane to the right of the last pane of the tab. |
| Coordinator link | The label `skill.coordinator=<address>` names the coordinator of a task pane, for display only (the phone inbox groups by it). It gives no permission. The value is a bare address of this machine that matches `^t[1-9][0-9a-z]{0,13}$`. `spawn.py` sets it in the `hc run` of each role other than coordinator: the address of a coordinator caller, else the valid link of the caller, else no label. After the recorded acceptance of a handoff, and after `role_set.py --coordinator` clears coordinators (also when a later clear fails), the links move: each live local terminal of any space whose `skill.coordinator` is an old address, or with no `skill.coordinator`, a task role and an old address as `parent`, gets `hc label <t> skill.coordinator=<new>`. A terminal that `hc ls` shows as not live gets no `hc get`. Each `hc` call of the move gets the time left of one limit: 10 s, and for `role_set.py --coordinator` no later than 25 s after its start (the tab menu waits 30 s). The limit bounds the `hc` calls, not the start of each process. With no time left the move reads nothing. Each failure goes into one warning line on stderr; a closed stderr loses the line and stops nothing. A failure changes no exit code, JSON line or journal. `init.py` and `close.py` move no link. |
| Coordinators before | The label `skill.before` names the coordinators before a coordinator, for display only. It gives no permission. `handoff.py` sets it on the new terminal directly after the commit. The value is a compact JSON array, newest first, at most 20 entries: the old coordinator, then the entries of its own label. One entry has `address`, `created_ms`, `name`, `app`, `session`, `file` (the session file) and `until_ms` (the time of the handoff). Without the record `desktop-chat` of the old terminal, `app`, `session` and `file` are empty texts. |
| Local only | The scripts list and count only the live terminals of this machine. An address with `/` (for example `fedora/t1`) is another machine. |

The core cannot order tabs, rename a tab that exists (only the app can), or set the size of a pane. The label `herdr.split` gives the side of a new pane, and with `auto` also the target pane. A record counts on the core only when its `backend` is `herdr-core` and it is not older than its terminal: the core never gives an address a second time while its state lives, but a wiped or copied core state starts the count again, and an old record file can then name a new terminal.

For the scripts of the skill the record is the proof of the role; the label `skill.role` is a copy for other tools. When `hc label` fails after `init.py` wrote the record, the claim stays and `init.py` prints a warning. A call by hand and `--session-start` take the same lock of the space, so of two at the same moment one claims. Both read their own terminal again directly before the write. When its creation time, space, tab, name, role label or handoff changed since the start, a call by hand writes nothing, gives no role and says why on stderr. The next session start in the same first tab sets a label that failed. `role_set.py` or another program, which take no such lock, can still change the terminal between that last read and the label: the core has no label change with a condition. When `hc get` of a listed terminal fails for another reason than not found, `init.py` and `panes.py` exit 1 and act on nothing. The TAB column of `panes.py` shows the role word on the core, and `<index>:<label>` on Herdr 1.

## State

| Path | Content |
| --- | --- |
| `~/.local/state/herdr-skill/locks/spawn-<backend>.lock` | One pane creation lock per backend (`core` or `herdr1`) |
| `~/.local/state/herdr-skill/spaces/core-<space>/coordinator-claim.lock` | The lock of a coordinator claim by `init.py` for one space |
| `~/.local/state/herdr-skill/panes/<pane>.json` | One record for each pane that the skill named or started |
| `~/.local/state/herdr-skill/prompts/<name>.md` | The role prompt that the agent got at its start |
