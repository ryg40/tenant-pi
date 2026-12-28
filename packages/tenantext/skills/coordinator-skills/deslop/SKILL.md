---
name: deslop
description: 'Remove AI slop from the changes of this branch without changing behavior. Use for "deslop", "remove AI slop", "clean up this branch" or /deslop.'
metadata:
  credits:
    skill: deslop
    organisation: Cursor
    url: "https://github.com/cursor/plugins/blob/main/cursor-team-kit/skills/deslop/SKILL.md"
---

# Remove AI slop

Take the diff of the branch against its merge base with the integration branch (`git config kit.integration`, else `main`), plus uncommitted and untracked files. Make small edits, only in lines that this diff added or changed. Finding nothing is a good result.

ponytail-audit reports on a whole repository, a review looks for bugs, and a council copy under review stays as it is.
Claude Code also has its own `/simplify`. <!-- edition:full-line -->

## Focus areas

- A comment that retells the code or the history of the change.
- A check or a `try` block for a case that cannot happen.
- A cast to `any` that only silences the type checker.
- Deep nesting that an early return makes flat.
- A wrapper, a parameter or an option that has one caller and one value and makes nothing clearer.
- A fallback that nobody asked for.
- A second copy of a helper of the repository. Report one that needs an edit outside the diff.
- A test that pins a text, a count or an internal step in place of a behavior.
- Padding in documents: a sentence that a reader would not miss, or that the document already says.
- Any other pattern that does not fit the file around it.

## Guardrails

- Keep behavior the same. Run the tests of the changed parts before the first edit and after the last, and compare.
- Remove a check only after you name the callers and show from the code that the case cannot happen, or that removal keeps the same behavior, including side effects, for every input. Passing tests are no proof. Input from a user, a file, the network, another process or another version is not trusted. A check that guards data, secrets, permissions, a deletion or a refusal stays.
- Keep a comment or a sentence that gives a reason, a limit, an exception or a source.
- Remove a test only when you can name, for each of its assertions, the test that still catches the same defect.
- Repair a bug, or commit, only when the user or the task says so.

## Report

One to three sentences: what went, and the test results before and after. Add one line for each removed test with the test that replaces it, one for each bug, and at most one about older slop beside the diff.
