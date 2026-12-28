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

## 1. Look at what runs

`git status --ignore-submodules=none` names the operation. Note the branch, its commit before the operation and the goal. In a rebase, "ours" is the new base and "theirs" your own commit.

Earlier changes, also untracked, belong to the user: list them, keep them uncommitted.

No operation runs, but the user asks to merge: `git merge --no-commit --no-ff <ref>`. A coordinator session resolves nothing itself (rule 9 of its herdr role).

## 2. Understand both sides

For each file with a conflict, read the commits of each side since the merge base (`git log --merge -p -- <file>` in a merge), with their tickets and tests, until you can state what each side wanted. Long lines: `git diff --word-diff <merge base> <side> -- <file>`.

For each other `Auto-merging` file (4.2 lists them), also in a clean merge, read the diff of each side.

## 3. Resolve

- Combine both intents. Add no other improvement.
- If they exclude each other, follow the goal of the operation and note the trade-off. Undecided: ask.
- Only lock files and generated files (also an ignored output whose source was in the merge) come whole from one side; the tool of the project adds the rest. Each locked version must exist on one side.
- Decide one by one: a file deleted on one side and changed on the other, a rename, binary file, submodule or file mode.

## 4. Prove that nothing got lost

After any repair, also of a failed test, restart at 1.

1. Stage the resolved files by name. No merged file holds a conflict marker, and `git diff --check` and `git diff --cached --check` are clean.
2. At the top of the worktree, compare the result with Git's own merge:

   ```bash
   ours=HEAD theirs=MERGE_HEAD base=() result=$(git write-tree)
   auto=$(LC_ALL=C git merge-tree --write-tree --messages "${base[@]}" "$ours" "$theirs")
   printf '%s\n' "$auto" '== diff'
   git diff --ignore-submodules=none --no-ext-diff --no-textconv --no-color "${auto%%$'\n'*}" "$result"
   echo '== drivers'; printf '%s\n' "$auto" | sed -n 's/^Auto-merging //p' | git check-attr --stdin merge | grep -v ': unspecified$'
   echo '== default'; git config merge.default
   ```

   An empty part or exit 1 is no fault.

   Other operations replace values in the first line and drop none (a merge commit as the source has `^<its -m number>` for `^`):
   - cherry-pick: `theirs=CHERRY_PICK_HEAD base=(--merge-base="CHERRY_PICK_HEAD^")`; rebase: same with `REBASE_HEAD`
   - revert: `theirs=REVERT_HEAD^ base=(--merge-base=REVERT_HEAD)`
   - finished step: `ours=<commit>^ result=<commit>`, and its original commit for `…_HEAD`; a merge: `theirs=<commit>^2`

   Account for each part, or repair it:
   - `CONFLICT` line: your decision, also when the diff shows nothing.
   - Between markers: a removed line is text of one side, or of the base after `|||||||`. Name the change of the other side that removes it. An empty side is a deletion. For a moved block, `diff` the two copies.
   - Outside markers: your own edit; a removed line you did not mean is a loss.
   - Renamed, new or deleted file: your own path change. A file back under its old name loses the rename.
   - `merge: <driver>` or `union`, or a `merge.default`: the repeated merge repeats the loss. Diff the file of each side against the result and account for each line, else report the path as "not proven".

   An error, an octopus merge or Git before 2.40: stop and report "not proven".
3. For each name that one side renamed, removed, moved or gave other parameters, search the result for uses that the other side added. Look for a doubled entry (an import, a migration number) and a count or word ("only", "these four") that the other side made false.
4. Run the build, types and tests that cover the changed parts of both sides. When an earlier change of the user touches what they read, run them also on the staged tree in a scratch copy.

## 5. Finish

Asked only to resolve: leave the result staged; say that the operation waits.

Asked to finish or merge: commit the proven merge or continue the operation; each stop restarts at step 1. Check each step that finished without a stop with 4.2. After a rebase or picks, `git range-diff --creation-factor=999 <old base>..<old tip> <old HEAD or new base>..HEAD` pairs the commits (an ignored submodule needs `-c submodule.<name>.ignore=none`). Look at each `!` (changed context alone is fine) and each `<` (fine only for a commit that nobody selected).

Never push, force or use `--no-verify`. Abort, reset and skip need the user's word.

## Report

For each file with a conflict: what each side wanted, the solution, any trade-off. Without one: the tree hash and the `Auto-merging` files. Then drivers, other repairs, checks, and what is not proven.
