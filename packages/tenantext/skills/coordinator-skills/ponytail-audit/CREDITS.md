# Credits

This skill is copied for this kit from an upstream skill. Its text is the upstream text with the changes below.

| Item | Value |
| --- | --- |
| Upstream source | `DietrichGebert/ponytail` (https://github.com/DietrichGebert/ponytail) |
| Upstream path | `skills/ponytail-audit/SKILL.md` |
| Upstream version | 5.3.3, commit `ebd8654c` |
| Licence | MIT |
| Copyright | 2026 DietrichGebert |

The frontmatter `name` is the upstream one. The file `agents/openai.yaml` is new in this kit: the upstream skill has none. The kit ships only this skill of `ponytail`. It does not ship the core skill `ponytail`, the hooks or the other skills, and this skill does not need them. The upstream licence text and its copyright notice are in [`licenses/ponytail-MIT.txt`](../../../licenses/ponytail-MIT.txt) of this package. The changes are under the MIT licence of this package.

## Changes from the pinned upstream commit

- Frontmatter: the `description` is one line in single quotes, in the form of the other kit skills. Its last sentence limits the skill to an explicit audit request, so a question about one change does not start an audit.
- Section 4: each finding ends with `Proof: verified` (a test, a probe, or cited lines that prove the result alone) or `Proof: inferred` (read only, with an assumption). The example finding shows the line.
- Section 4: "Must fix" is only for a bug that loses data, opens a security hole or breaks at the expected load. A small bug with no such effect goes to "Should fix".
- The rule about the `shortcut:` comment stays as upstream. It needs no other `ponytail` skill.
