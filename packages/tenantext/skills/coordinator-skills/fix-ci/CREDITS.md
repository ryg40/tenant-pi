# Credits

The text of this skill is adapted for this kit from an upstream skill.

| Item | Value |
| --- | --- |
| Upstream source | `cursor/plugins` (https://github.com/cursor/plugins) |
| Upstream path | `cursor-team-kit/skills/fix-ci/SKILL.md` |
| Upstream version | no release tag; commit `b4dd22336193349fc85f21956cda8abb8e7ae0cb` |
| Licence | MIT |
| Copyright | 2026 Cursor |

The frontmatter `name` is the upstream one. The file `agents/openai.yaml` is new in this kit. The upstream licence text and its copyright notice are in [`licenses/cursor-team-kit-MIT.txt`](../../../licenses/cursor-team-kit-MIT.txt) of this package. The changes are under the MIT licence of this package.

## Changes from the pinned upstream commit

- One repair for each run, and an end after the push. The repeat until green moved to `loop-on-ci`.
- New steps: bind to the commit, find the first error, sort out a cause that is not in the branch, reproduce it, and prove the repair with the same command.
- New rights: commits and normal pushes to the named branch only. A test or check is never weakened without a word of the user.
- New script `scripts/ci.py`: it reads the checks and logs of GitHub and Forgejo for one commit. It is original.
