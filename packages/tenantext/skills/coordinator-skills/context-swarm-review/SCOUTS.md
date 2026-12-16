# The scouts of context-swarm-review

## Review rules for all scouts

- The window limits closed issues, merges, commits, tags and session files. Open maps, open issues and live branches count at any age.
- Add the scope (all open maps, the map title or no tracker) to the window line. Name each issue by its title in a link.
- In the Facts table, add `Map` and `Item` after `Id`. Give the map title or `none`, then the ticket title, branch, feature or session.
- Use fact ids starting at 1: `T1` (tracker), `G1` (git), `B1` (built) or `R1` (record). Continue the numbering across both tables.
- Before Gaps, add `## Not tracked` with the same columns. Put each piece of work that names no issue in scope there instead of under Facts. With one map in scope, include only work that touches its subject. Use `none` for Map. List possible matches by link, title words, branch, merges and dates. The reviewer decides the match. With no candidates, write `None found.`

## Brief: tracker

Use the operations of `docs/agents/issue-tracker.md`, all pages. Without the token, stop and write the gap, as that document says.

- The labels of the repository.
- Each map in scope: its title, URL, Destination, the count of lines under "Decisions so far", and its frontier (tracker document, "Frontier").
- Each ticket of a map in scope, and each issue of the scope with no map (Map `none`), open or closed inside the window: state, labels, assignee, the dates of creation, last update and close, its blockers, the stated deliverable in one line from its body, and the gist of its last comment (the merge that it names, or why it stopped).
- Each ticket created after its map, with the date.
- Not tracked, for this scout: `None found.` An issue is tracked work.

## Brief: git

Use `git` in the main checkout.

- The merges into the integration branch inside the window: hash, date, branch name, the issue that the message or the branch names, and the size (files changed, the top folders).
- The commits made on the integration branch with no merge, the same fields.
- Each worktree and each branch that is not merged: its last commit date, the count of commits ahead, the issue that it names, and whether it has a remote copy.
- The tags and releases inside the window, with the merges that each one holds.
- Not tracked, for this scout: each merge, direct commit or live branch that names no issue of the scope.

## Brief: built

Use the issues in `PLAN.md` and the merges in the window from `git log`.

For each feature:

- Where it lives: the folders and the entry file.
- Its tests: the files, and the last result line of the test command of that package. Run the tests of one package, not the full check set.
- Its run state: a status command, a health request, an installed link, a config entry. Use the words `works`, `fails` or `not run`, each with the proof or the reason.
- The difference between the documents and the code: a README or guide that promises what the code does not hold, and code that no document names.
- Not tracked, for this scout: each feature, command or setting in the code of the window that no document and no commit message ties to an issue of the scope.

## Brief: record

Read the record of the sessions inside the window.

- The session folders under `.local/` of the main checkout: each `NOTES.md` and handoff file. Of the task, result and review files, read for each ticket only the last result and the last review: the verdict and the items still open. Count the earlier rounds; do not read them. Give the goal, the mode, the branch, the state at the end, and the open questions to the owner.
- The decisions and orders of the owner. Mark each one that changes the deliverable of a map or ticket.
- The log page `DUMMIES` of the project through the `okknow` command, when the command exists.
- The memory of the project through the OpenViking tools of the session, when they exist: the decisions and the preferences of the owner for the maps in scope.
- The panes that run now, when Herdr runs: `panes.py` of the herdr skill.
- Not tracked, for this scout: each piece of work that a session did or started with no issue named in its notes.
