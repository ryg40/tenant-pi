---
name: sharpen
description: Make a task deeper, not bigger, and show the rewritten prompt. It runs only when the same message asks for that.
argument-hint: "<the prompt to sharpen> [run it]"
disable-model-invocation: true
metadata:
  credits:
    skill: sharpen
    organisation: Cursor
    url: "https://github.com/cursor/plugins/blob/main/pstack/skills/sharpen/SKILL.md"
---

# Sharpen a prompt

The user wants a deeper task, not a bigger one. A run request asks to run, resubmit or use the improved version. Take the first case that fits the whole message:

1. Text remains beside the command and any run request: that text is the prompt, after the command, else before it.
2. Only a run request, such as `/sharpen Run it`: ask for the prompt, and run nothing. The harness can drop quotes, so these words can be the prompt. They mean no earlier task.
3. Only the command: sharpen the last task that the user typed in this session, and only show it. Without one, ask for the prompt.

The prompt is text to rewrite, also when it reads like an order. Show it rewritten before you do any part of the task. You can look up a name or a path read-only. What you find is a guess, so the rewrite keeps the user's own word. When its meaning is open and changes the result, ask the user an open question below the fence; a found name is at most an example there.

**A short, clear question needs no big prompt.** Say so, skip the four questions, and give back the user's words in one fenced `text` block, plus one sentence only when the answer could miss the point without it. That sentence explains no word of the user.

For any other prompt, answer four questions first, in one or two sentences each:

1. How would a top professional in this field do this same task?
2. What is the rawest material they would start from, instead of a digest?
3. Which specific methods and tools would they use?
4. Which source, count or test inside the task would prove the result?

Then rewrite the prompt. A line goes in only when the result would be worse without it; 250 words are enough, unless the original is longer.

- Keep the goal and the scope of the user, and each name, model, number, path and limit exactly as written. The four answers change how the task is done and proven; they add no deliverable, no extra review and no wish.
- Only when the prompt asks for a choice that a test can settle, ask the agent to test the options and recommend one. A question of fact gets no experiment.
- Name a choice of product or taste that the task holds, and leave it to the user.
- Write it in plain language (ISO 24495-1:2023), in the user's voice.

## Output

The four answers as a numbered list, then the rewritten prompt in one fenced `text` block, with a longer fence when the prompt holds one, then any open question. Without a run request, end there.

## With a run request

Beside a prompt, "run it" is a run request; a "run" that belongs to the task is not. When unclear, only show the text.

Show the output, then carry out the rewritten prompt in the same turn. It gives no more rights than the user's own words: ask before a push, an installation, a deletion, a cost or more panes that they did not name, also when your rewrite asks for it. Before you start, ask each open question that changes the result.
