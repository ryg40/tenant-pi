---
description: Turn the free review on or off for this coordinator session, or show its state and the ledger report
argument-hint: "on|off|status|report"
---

Free review: $ARGUMENTS

Load the herdr skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi.
In agy, read its SKILL.md too. <!-- edition:full-line -->
Read `SPAWN.md`, section "Free review", in the skill directory. `$S` is the scripts folder of the skill.

The free review is advisory. While it is on, each review run of this coordinator, except a council, also starts a free reviewer pane beside the main reviewer. The main reviewer keeps the merge gate.

1. Take the first word of the arguments: `on`, `off`, `status` or `report`. With no word, use `status`. With another word, show this list and stop.
2. Only a coordinator pane runs `on` and `off`. If this pane has no coordinator record yet, run `python3 $S/init.py` first.
3. Run `python3 $S/free_review.py <word>`. For `on` and `off`, add `--notes <session NOTES.md>` when the session folder has one.
4. After `on` with exit 1, report the error. The state stays off. Do not write the config file `free-review.json` yourself: the owner chooses its model.
5. Report the state, the model, the thinking level and the counts in one or two lines. After `report`, give the counts of the JSON line to the owner: runs with a result, skips, findings, confirmed, dropped, confirmed findings that the main reviewer missed, minutes, and the causes of the skips.
