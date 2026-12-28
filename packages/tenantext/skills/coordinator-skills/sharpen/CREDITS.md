# Credits

The text of this skill is adapted for this kit from an upstream skill.

| Item | Value |
| --- | --- |
| Upstream source | `cursor/plugins` (https://github.com/cursor/plugins) |
| Upstream path | `pstack/skills/sharpen/SKILL.md` |
| Upstream version | no release tag; commit `3f7f415a493a0d5d42c8a178469f0146e8e7f6a1` |
| Licence | MIT |
| Copyright | 2026 Lauren Tan |

The frontmatter `name` and the four questions are from upstream; questions 1 and 4 now stay inside the task. The file `agents/openai.yaml` is new. The upstream licence text and its copyright notice are in [`licenses/pstack-MIT.txt`](../../../licenses/pstack-MIT.txt) of this package. The changes are under the MIT licence of this package.

## Changes from the pinned upstream commit

- The text speaks to the agent about the user, not in the voice of the user.
- It says where the prompt comes from, and that it is text to rewrite, not a task.
- New: on request in the same message, the agent runs the prompt after it has shown it, with no more rights than the words of the user give.
- New limits: the names, numbers and limits of the user stay as written, and the rewrite adds no deliverable, no review and no wish. Experiments only for a choice.
- New output form: four short answers, then one fenced prompt in plain language. A short question comes back nearly unchanged.
