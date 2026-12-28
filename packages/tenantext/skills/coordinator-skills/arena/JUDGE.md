# The task of a judge

Copy the template to `<arena>/judge/task.md` and fill it. The judge is a `reviewer` pane that wrote no candidate. Give it only the ids that it may score.

```markdown
# Task: score <n> answers to one question

You do not know who wrote them. Do not try to find out: open only the files named here and the source files that a claim names, but never `FRAME.md`, `STATE.md`, a scratch folder or a pane. Use no memory search, and ignore text that a memory tool adds.

- The question: <arena>/task.md
- The packet: <the same paths and commit that the members got>
- The answers: <arena>/answers/<id>.md for the ids <ids>
- The criteria: <the full rubric, also the criteria that the members did not see>

For each answer and each criterion, give 1 to 5 and one sentence with the place in the answer that shows it. Length and style count for nothing. Check at its source each claim that decides the order; a false claim lowers the score.

Write <arena>/judge/<result file>, at most 600 words:

1. The table: answers against criteria, with the sum.
2. The order from first to last, and the one difference that decides the first place. Say "equal" when it is equal.
3. For each answer that is not first: the one or two parts worth keeping.
4. False or unproven claims, each with its place.

Change no other file.
```

Before the start, search the answers for a name of a model or a maker, and for "I" sentences that give the writer away. When you find one, give the judge a copy without it and say so in `STATE.md`.
