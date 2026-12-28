# Credits

The text of this skill is adapted for this kit from an upstream skill.

| Item | Value |
| --- | --- |
| Upstream source | `cursor/plugins` (https://github.com/cursor/plugins) |
| Upstream path | `pstack/skills/arena/SKILL.md`; the second opinion comes from `pstack/docs/guide/10-recipes-and-pitfalls.md` |
| Upstream version | no release tag; commit `3f7f415a493a0d5d42c8a178469f0146e8e7f6a1` |
| Licence | MIT |
| Copyright | 2026 Lauren Tan |

The frontmatter `name` is the upstream one. The files `CANDIDATE.md`, `JUDGE.md`, `STATE.md` and `agents/openai.yaml` are new in this kit. The upstream licence text and its copyright notice are in [`licenses/pstack-MIT.txt`](../../../licenses/pstack-MIT.txt) of this package. The changes are under the MIT licence of this package.

## Changes from the pinned upstream commit

A case number names one of 25 real requests of the kit owner from December 2026. The list is private and is not part of this repository. A change without a number has its reason beside it.

- **Start and frame.** A model can start the skill, and a three-line test separates it from `council` and `context-swarm` (5, 21: the owner's word did not separate them). The owner sees goal and cost before the start (13). The plan is not shown when the prompt names members and end product (20, 22). Criteria that the owner names go to the members (15, 21, 22); derived criteria stay hidden, as upstream. A context-swarm and one packet for all can come first (5, 6, 10, 16, 23).
- **Members.** Herdr panes with harness, account, model and level that the owner names (5, 13, 18, 20), else the reviewer slots of the kit, in place of background tasks of Cursor and its model file. The exact model is checked before the start (15). A fixed answer form with a word limit (18) and a list of allowed tests (16).
- **Judge and merge.** The rule against self-review counts providers and also covers the coordinator (21); one candidate can be the present approach, unmarked (5: the coordinator wrote its own answer first). A judge starts only for a base that is hard to undo, or when the owner orders one (the owner's word): upstream starts one always. Upstream has one way to merge; here there are three: base and parts (5, 6, 7), shared parts first, then unique ideas (18), only what all accept, with one vote (15, 24, 25). Strong differences are wanted for ideas (16, 18). Upstream runs again when candidates differ widely; here the owner picks a direction.
- **Result.** The options not taken stay visible (4, 18). All decisions go to one place (19). A second round has two causes: a new fact (5) or a vote (15, 24). The arena ends at the merged result, and the review of the build is a council (20).
- **Running it.** The state is in files, for a handoff in the middle (11, 13, 15). The number of panes is said before the start (13). Finished panes are closed (21).
