# Credits

The text of this skill is adapted for this kit from an upstream skill.

| Item | Value |
| --- | --- |
| Upstream source | `t3dotgg/tstack` (https://github.com/t3dotgg/tstack) |
| Upstream path | `skills/council/SKILL.md` |
| Upstream version | no release tag; commit `11e37a74` (the file is unchanged at `main` `680a65b1`) |
| Licence | MIT |
| Copyright | 2026 Theo Browne |

The frontmatter `name` is the upstream one. The file `agents/openai.yaml` is new in this kit: the upstream skill has none. The kit ships only this skill of `tstack`. The upstream licence text and its copyright notice are in [`licenses/tstack-MIT.txt`](../../../licenses/tstack-MIT.txt) of this package. The changes are under the MIT licence of this package.

## Changes from the pinned upstream commit

- The council is three Herdr `reviewer` panes, started with the kit skill `herdr` (`herdr_spawn` in Pi, `spawn.py` and `ask.py` in Claude Code), in place of the T3 Code tools `orchestrator_capabilities` and `delegate_task`.
- The members follow the request of the user (harness, model, thinking level and `claude1` or `claude2` account), then the role models of the owner and the Herdr models file. One council per subject can have its own members.
- New steps: the requested commit first, a review-only mode with no edit before the user decides, one session folder below a trusted folder with a folder for each round, one task file with a fixed result form (verdict, score, findings with `Proof: verified` or `Proof: inferred`) and a result file for each member, and the close of each pane after its result.
- In the result form, each finding has one root cause, a `path:line` for each site, the trigger, the wrong result and the fix. It defines the severity levels `High`, `Medium` and `Low`. The coordinator marks each finding confirmed, narrowed, rejected, unproven, not taken or out of scope.
- The first round has all members. A round after a fix starts new panes only for the members of the gate round. A review-only council ends with the findings to the user. A fix council ends when each blocking member of the latest round approves. A blocking disagreement that no change resolves goes to the user. In a fix council, the council table follows section 7. It goes at the end of the merge record of the `pr` skill or an open pull request body.
- The description and the text are in the Simplified English of the kit.
