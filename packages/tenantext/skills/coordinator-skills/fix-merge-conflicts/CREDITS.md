# Credits

The text of this skill is adapted for this kit from an upstream skill.

| Item | Value |
| --- | --- |
| Upstream source | `cursor/plugins` (https://github.com/cursor/plugins) |
| Upstream path | `cursor-team-kit/skills/fix-merge-conflicts/SKILL.md` |
| Upstream version | no release tag; commit `b4dd22336193349fc85f21956cda8abb8e7ae0cb` |
| Licence | MIT |
| Copyright | 2026 Cursor |

The frontmatter `name` is the upstream one. The file `agents/openai.yaml` is new in this kit. The upstream licence text and its copyright notice are in [`licenses/cursor-team-kit-MIT.txt`](../../../licenses/cursor-team-kit-MIT.txt) of this package. The changes are under the MIT licence of this package.

## Changes from the pinned upstream commit

- New first steps: name the operation that runs, keep the earlier changes of the user, and read the commits of both sides.
- Two intents that exclude each other follow the goal of the merge, or the user decides. Upstream takes the variant that compiles.
- New proof: the changes of each side against the result, also in files that merged without a conflict. Git makes the automatic merge again, and the agent accounts for each difference.
- The skill ends the merge with a commit. It never pushes or forces, and an abort or a reset needs a word of the user. Upstream stops after the staging.
