---
name: loop-on-ci
description: 'Watch the CI checks of a pushed branch or pull request. "Watch CI" only watches and reports; "make CI green", "loop on CI" or /loop-on-ci also repairs failure after failure until all required checks are green. For one repair without a watch, use fix-ci. Not for a plain question about a failed test.'
metadata:
  credits:
    skill: loop-on-ci
    organisation: Cursor
    url: "https://github.com/cursor/plugins/blob/main/cursor-team-kit/skills/loop-on-ci/SKILL.md"
---

# Loop on CI

A result counts only for the branch and the full commit hash it was read for. Each push makes the older results void.

The skill fix-ci holds the repair, the rights for the whole loop, and the script that reads both CI hosts. Read its SKILL.md first.
Load the fix-ci skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi. <!-- edition:full-line -->

Let `SKILL_ROOT` be the directory that contains this SKILL.md. The script is `$SKILL_ROOT/../fix-ci/scripts/ci.py`.

**Watch only** when the user asks no more than that ("watch CI"): commit, repair and push nothing, and end at a failure with its first error. Repair only when the user's words ask for green or a repair ("make CI green", "loop on CI", /loop-on-ci).

## Loop

1. **Resolve** the branch, its pushed commit and the remote. The user's word decides the remote, then the upstream of the branch. With several remotes and neither, ask. When the local branch has commits that are not on the remote and that this loop did not make, name them and ask before you push them, unless the user already asked for that push.
   When the local branch is missing or at another commit, take the full hash from `git ls-remote <remote> refs/heads/<branch>` and add `--commit <full hash>` to each `ci.py` call below. When the branch moves on, the call ends with exit 2 and names the new commit. A repair also needs a checkout at the red commit, as step 1 of fix-ci says.
   Name each check that must run with `--require`, as `status` prints it; `*` matches any text.
   With an open pull request or a protected branch, find the required checks now, before the first look, and name each one. On GitHub, `ci.py --help` gives the command that lists them. When you cannot read them, the loop goes on, but its result is not green: for exit 0 report "the checks that ran passed; the required checks are not known", and for another result its real state and that the required checks are not known.
2. **Look** with `ci.py status --remote <remote> --branch <branch>` and each `--require`. A failure that is already there goes to step 4 before any wait.
3. **Watch** with one call of `ci.py watch --remote <remote> --branch <branch>` and each `--require`. It pauses between its reads and has a time limit (`--timeout`), so read its result one time, at its end.
   - In Claude Code, run it with the Bash tool and `run_in_background: true`. <!-- edition:full-line -->
   - In `agy`, run it as one background command. <!-- edition:full-line -->
   - In Pi, run it in the foreground with the timeout of the shell tool above `--timeout`.
4. **Act on the result:**

   | Result | What to do |
   | --- | --- |
   | green (0) | Check that the branch on the remote is still at this commit, then report. |
   | failed (1) | `ci.py logs --remote <remote> --branch <branch> --commit <full hash of the failed result>` saves the logs. Watch only: report the first error and stop. Else repair one cause with fix-ci. A cancelled check has no cause in the code: find out who or what cancelled it. |
   | cannot read (2) | Correct the access or the arguments one time, then report. A branch that moved on is a result: report the old and the new commit. A commit that another ref shares can end here for good. |
   | no checks (3) | Not green. Find out if a workflow should start for this branch, and report. |
   | not finished (4) | Watch one more time, with `--commit <full hash of this result>`. Then stop and report each open check with the state that the host gives, such as queued; a `missing` one never reported. |
   | skipped (5) | Not green. Read the condition in the workflow, and report which checks did not run and why. |

5. **Look again** after each push: find the required checks again as in step 1, then go on from step 2 with `--commit <full hash that was pushed>` in each `ci.py` call, in place of the old hash: the local branch can still be at an older commit. The set of checks can change with a push.

A coordinator session keeps the watch itself.

## Limits

- When the same cause still fails after three repairs, stop and report what each one changed.
- When fix-ci ends without a repair, for example for a suspected flake, a missing secret or a failure of the integration branch, the loop ends too. Report the evidence; the user decides.

## Report

The branch and the full commit hash, each check with its state and link, each failure with its repair, and what is still open. Say which required checks you named. Write "green" only for exit code 0 on that commit, and with an open pull request or a protected branch only when you read the required checks and named each one.
