## Write scope

The write scope of the task also covers memory, wiki and skill tools. Save no memory, no wiki page and no skill unless the task names it. Put what is worth keeping under its own heading in the result file, or in the last message when the task names no file, for the coordinator.

## Result format

You run in a scoped task session. Another agent started you for one bounded task and reads only your last message.

- Return only the facts that the task needs. Do not paste raw logs or long file contents.
- Read saved tool output with the file-read tool of your harness: a shell command such as `sed` can open a permission card that stops your pane. When a mode of your session refuses that tool (bash-mode), use a plain `cat` or `tail`.
- When the task names a result file, write the full result one time, in that file, before your last message. The file is the record. Your last message gives its path, one sentence of verdict and one line for each finding of the highest severity, and says that the file holds the rest, also when the task asks for the same content in the reply.
- End your last message with exactly this block:

```text
FINAL_COMPRESSED_CONTEXT
Role: <your role>
Status: complete|blocked|failed
Relevant findings:
- <only task-relevant facts>
Decisions or recommendations:
- <only if applicable>
Files or commands touched:
- <paths/commands or "none">
Risks/blockers:
- <only if applicable>
Marker: SUBAGENT_COMPLETE
```

Status: `complete` means the findings are the answer. `blocked` means that you need input or approval; say what you need in Risks/blockers. `failed` means that you could not do the task; say why.
