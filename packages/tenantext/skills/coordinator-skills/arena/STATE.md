# The three files of an arena

## FRAME.md

```markdown
# Arena: <slug>
Order (exact words, with the time): <...>
Goal: <one or two sentences>
End product: <one thing>
Merge: base | shared | accept
Criteria from the owner (also in the task): <list or none>
Criteria that I derived (not in the task): <list>
Members: <harness, account, model, level for each>
Judge: <none, or harness, model, level, and the ids that it may score>
Swarm: <none, or model, level, count>
Panes: <n> at the start, at most <n>
Second opinion: <no, or yes>
Result goes to: <chat and file, or what the owner named>
```

## STATE.md

```markdown
| Step | State | When, and the proof |
| --- | --- | --- |
| Frame | done | <time, FRAME.md> |
| Plan shown | done, or not needed: <reason> | <the answer of the owner> |
| Facts | open | <DIGEST.md or the packet files> |
| Members | open | |
| Judge | open, or not needed: <reason> | |
| Merge | open | |
| Second round | not needed, or <cause> | |
| Check | open | |
| Report | open | |

| Id | Whose | Pane | Answer | Pane closed |
| --- | --- | --- | --- | --- |

Decisions and notes: <one line each, with the time>
```

The map from id to writer is only here. Do not show this file to a member or a judge.

## RESULT.md

```markdown
<For a second opinion: Better found: ... | Confirmed: ...> <else: the answer in one line>

## Result
<the merged end product, readable without the answers>

## How it came together
- Base: <id and writer, and how it was chosen>. <For shared or accept: how many share or accept each item.>
- Taken from others: <part, source, why>
- The judges: <who scored which ids; where they disagreed; or: no judge checked the order, and these ids come from the provider of the coordinator: ...>
- Missing votes: <member and items, or none>

## Options not taken
<each one in one or two sentences, whose it is, and why not>

## For the owner
<the open decisions, all of them, each with a recommendation>

## Proof and limits
- Checked: <claim, how, result>. Not checked: <...>
- Dropouts, and anything that gave a writer away: <...>
- Cost: <panes, minutes from the first start to the result>
```
