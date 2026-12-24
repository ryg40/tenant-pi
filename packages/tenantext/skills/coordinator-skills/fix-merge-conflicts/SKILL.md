---
name: fix-merge-conflicts
description: 'Resolve the conflicts of a stopped merge, rebase, cherry-pick or revert, keep the intent of both sides, and prove that nothing got lost. Use for "fix merge conflicts", "resolve conflicts", a merge or rebase that stopped, or /fix-merge-conflicts. A question such as "why did my rebase stop?" gets an answer only.'
metadata:
  credits:
    skill: fix-merge-conflicts
    organisation: Cursor
    url: "https://github.com/cursor/plugins/blob/main/cursor-team-kit/skills/fix-merge-conflicts/SKILL.md"
---

# Fix merge conflicts

Each side changed the code for a reason. The result keeps both intents, also in the files that Git merged without a conflict.

## 1. Look at what runs

`git status` names the operation: merge, rebase, cherry-pick or revert. Note the branch, the worktree and the goal of the operation. Tell the two sides apart: in a rebase, "ours" is the new base and "theirs" is your own commit.

List the changes that were there before the operation, staged, unstaged and untracked. They belong to the user: keep them, and keep them out of the commit.

No operation runs, but the user asks to merge: `git merge --no-commit --no-ff <ref>`, so that a clean merge also waits for step 4. A coordinator session follows rule 9 of its herdr role and resolves nothing itself.

## 2. Understand both sides

For each file with a conflict, read the commits of each side since the merge base (`git log --merge -p -- <file>` in a merge), with their messages, tickets and tests. This step ends when you can say in one sentence for each side what it wanted.

## 3. Resolve

- Combine both intents, conflict by conflict. Add no other improvement.
- When the intents exclude each other, follow the stated goal of the operation and note the trade-off. When neither the goal nor the history decides, stop and ask.
- Take a whole file from one side only when it is generated.
- Lock files and generated files: start from one side and run the tool of the project, so that it adds what the other side needs. Then compare the versions: each one comes from one of the two sides.
- Decide one by one: a file deleted on one side and changed on the other, a rename, a binary file, a submodule, a file mode.

## 4. Prove that nothing got lost

1. Stage the resolved files by name. No file of the merge holds a conflict marker, and `git diff --check` and `git diff --cached --check` are clean.
2. Compare the changes of each side with the result, for all files: `git diff <merge base> <side>` against the staged tree. Each change is there, or you can say why not. In a rebase or a cherry-pick, the base is the parent of the commit that is applied; in a revert, it is the commit that is taken back.
3. Look for a clean merge that is wrong. For each name that one side renamed, removed, moved or gave other parameters, search the result for uses that the other side added. Look also for a doubled entry, such as an import or a migration number.
4. Run the build, types and tests that cover the changed parts of both sides. After a repair, begin again at 1.

## 5. Finish

When the user asked only to resolve the conflicts, leave the proven result staged, without a commit, and say in the report that the operation still waits.

When the user asked to finish or to merge, end a proven merge with a normal merge commit in the style of the repository, or continue the rebase, cherry-pick or revert; each stop begins again at step 1. Git commits the clean steps by itself, so prove the whole result at the end.

Never push, force or use `--no-verify`. An abort, a reset and a skip each need a word of the user.

## Report

For each file with a conflict: what each side wanted, how it is solved, and the trade-off if there is one. Then the repairs in other files, the checks with their results, and what is not proven.
