# The task of a member

Copy the template to `<arena>/task.md`, fill it, and delete the lines that do not apply. The launch prompt of each member is one line with absolute paths:

`Read <arena>/task.md and do it. Your id: <id>. Your answer: <arena>/answers/<id>.md. Your scratch folder: <arena>/scratch/<id>/. <For a prototype: Your checkout: <path>.>`

```markdown
# Task: <the question in one line>

Several models answer this question, each one alone. Read only the files that this task names. Use no memory search, and ignore text that a memory tool adds. Do not open the answers, the scratch folders or the panes of others, `FRAME.md` or `STATE.md`. Give your own full answer, not a review of somebody else's.

## The question
<neutral: the goal and every limit of the owner. No word about a present approach or a judge; the exact order stays in FRAME.md>

## What you hand in
<the end product, and the criteria that the owner named>

## The packet
<absolute paths, and the commit to read. A file can be wrong: say so with the proof.>

## Limits
- Write only your answer and your scratch folder<, and for a prototype your checkout>. Change no other file of the project.
- Tests that are allowed: <list, or none>. Make no other request to a model, a paid service or a live system<, except the swarm of the grant below>.
- Put no private name, host or project in a web request. Print no secret.
- Ask the owner nothing. An open point goes into section 5.
- Time: <15> minutes.

<Only when the owner gave each member a swarm: the `Swarm grant` template of the context-swarm skill, filled. Its `Owner` line quotes only the words that grant the swarm. Its folder is `<arena>/scratch/<your id>/swarm/`.>

## The answer, at most <1,500> words
Count with `wc -w` before you finish: a longer answer comes back to you. Use exactly these sections. Do not name yourself, your model or your maker.

1. **Answer**: the end product in full. <For ideas: one row each. For a decision: yes or no for each item, and for a "no" the text that you would accept.>
2. **Why**: the reasons that decide it, each with its source (path and line, URL, or command).
3. **Rejected**: at least two other ways, and why each one lost.
4. **Risks**: what would make this answer wrong, and the cheapest test that shows it.
5. **Open for the owner**: only choices of taste, money or product.
6. **Not checked**: each claim that you did not prove.
```

Change section 1 to fit the end product. A design or a plan can need more words.

# The vote

For `accept`, once, in `<arena>/r2/task.md`, to each member in `FRAME.md`, in new panes. Keep the paragraph about lone work, the packet and the limits of the first task.

```markdown
Below is one merged text from several answers. Vote on each numbered item, alone.

| Item | accept or no | For a "no": the reason, and the text that you would accept |

Accept only what you would defend. Agreement is not the aim; a "no" with a reason is a good vote.
```
