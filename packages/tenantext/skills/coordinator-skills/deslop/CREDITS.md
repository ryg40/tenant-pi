# Credits

The text of this skill is adapted for this kit from an upstream skill.

| Item | Value |
| --- | --- |
| Upstream source | `cursor/plugins` (https://github.com/cursor/plugins) |
| Upstream path | `cursor-team-kit/skills/deslop/SKILL.md` |
| Upstream version | no release tag; commit `b4dd22336193349fc85f21956cda8abb8e7ae0cb` |
| Licence | MIT |
| Copyright | 2026 Cursor |

The frontmatter `name` is the upstream one. The file `agents/openai.yaml` is new in this kit. The upstream licence text and its copyright notice are in [`licenses/cursor-team-kit-MIT.txt`](../../../licenses/cursor-team-kit-MIT.txt) of this package. The changes are under the MIT licence of this package.

## Changes from the pinned upstream commit

- The diff starts at the merge base with the integration branch and includes uncommitted changes. Only lines of the diff are edited.
- New focus areas: wrappers and options with one caller, fallbacks nobody asked for, second copies of helpers, tests that pin a detail, and padding in documents.
- New guardrails: name the caller before a check goes, keep checks that guard something, name the replacing test, and run the tests before and after.
- A bug is reported, not repaired without a word. Upstream permits the repair of a clear bug.
