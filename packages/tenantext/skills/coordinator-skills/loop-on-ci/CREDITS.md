# Credits

The text of this skill is adapted for this kit from an upstream skill.

| Item | Value |
| --- | --- |
| Upstream source | `cursor/plugins` (https://github.com/cursor/plugins) |
| Upstream path | `cursor-team-kit/skills/loop-on-ci/SKILL.md` |
| Upstream version | no release tag; commit `b4dd22336193349fc85f21956cda8abb8e7ae0cb` |
| Licence | MIT |
| Copyright | 2026 Cursor |

The frontmatter `name` is the upstream one. The file `agents/openai.yaml` is new in this kit. The upstream licence text and its copyright notice are in [`licenses/cursor-team-kit-MIT.txt`](../../../licenses/cursor-team-kit-MIT.txt) of this package. The changes are under the MIT licence of this package.

## Changes from the pinned upstream commit

- The result is bound to the full hash of the pushed commit, and a missing, skipped, cancelled or waiting check is not green. Upstream reads the checks of the pull request that is current.
- GitHub and Forgejo, with or without a pull request, through the script of `fix-ci`. Upstream needs a GitHub pull request.
- The repair and its rights moved to `fix-ci`. This skill keeps the watch and a new limit of three repairs for one cause.
- New: how each harness waits, and the coordinator that gives each repair to a worker pane.
