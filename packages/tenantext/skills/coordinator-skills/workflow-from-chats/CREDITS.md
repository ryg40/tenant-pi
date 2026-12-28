# Credits

The method of this skill is adapted from an upstream skill.

| Item | Value |
| --- | --- |
| Upstream source | `cursor/plugins` (https://github.com/cursor/plugins) |
| Upstream path | `cursor-team-kit/skills/workflow-from-chats/SKILL.md` |
| Upstream version | commit `b4dd22336193349fc85f21956cda8abb8e7ae0cb` |
| Licence | MIT, Copyright (c) 2026 Cursor |

The upstream licence text is in [`licenses/cursor-team-kit-MIT.txt`](../../../licenses/cursor-team-kit-MIT.txt) of this package. The changes are under the MIT licence of this package.

## Kept

The window of 7 days, preference atoms, the four confidence levels, clusters by kind of work, the choice of the artifact, the short synthesis first and the privacy rule.

## Changes

- Reads the local sessions of the harnesses of this kit through `scripts/typed_words.py`, in place of the Cursor transcripts. The script uses the readers of `skill-doctor`, `catch-up` and `bash-to-skills`.
- Counts only the user's typed words and dialog answers as evidence. Agreement between other agents is no longer evidence.
- Compares each finding with the existing rules and labels it new, covered, covered but not followed, unverified, or in conflict.
- Prefers a check to a rule, a change of an existing text to a new one, and no artifact to a weak one.
- Proposes only. Each change needs the word of the user.
- Can put the report on a page in the artifactr store.
