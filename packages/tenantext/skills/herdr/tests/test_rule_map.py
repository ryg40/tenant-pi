"""The map of the protective rules: approvals, secrets, data, cost and the holds of the owner.

Each row names one rule, the one file that is its home, and the program that refuses the forbidden step. A change that
moves or shortens a text moves its row too; a row that finds nothing is a rule that got lost. The phrase names the
rule and no more, so a better sentence around it keeps the test green. Repeats of a rule in other files have no row.

Run: python3 -m unittest discover -s skills/herdr/tests
"""
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), *[".."] * 5))
sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.join(ROOT, "scripts")]
import edition_blocks  # noqa: E402
from harness_edition import _common  # noqa: E402

HERDR = "packages/tenantext/skills/herdr/"
# Homes that a session always loads: its role prompt, and AGENTS.md for each session in this repository.
COORDINATOR, WORKER, AGENTS = HERDR + "roles/coordinator.md", HERDR + "roles/worker.md", "AGENTS.md"
# Homes that load only on demand. The rules there stand in no text that always loads.
SKILL, SPAWN = HERDR + "SKILL.md", HERDR + "SPAWN.md"
REPORT = "packages/tenantext/skills/coordinator-skills/dummies/REPORT.md"
TEXT_ONLY = None  # no program refuses the step: the text is the only protection
COMMAND_RULES = "packages/tenantext/shared/command-rules.mjs"
FULL, BOTH = ("full",), ("full", "core")

RULES = (  # id, key phrase, home, program that refuses the step, editions
    ("ask-deploy", "before a deploy", COORDINATOR, TEXT_ONLY, BOTH),
    ("ask-restart", "a deploy, a restart of a service", COORDINATOR, TEXT_ONLY, BOTH),
    ("ask-push", "a restart of a service, a push", COORDINATOR, TEXT_ONLY, BOTH),
    ("ask-secret-change", "a change of secrets", COORDINATOR, TEXT_ONLY, BOTH),
    ("ask-data-deletion", "the deletion of data", COORDINATOR, TEXT_ONLY, BOTH),
    ("ask-cost", "a cost; a secret", COORDINATOR, TEXT_ONLY, BOTH),
    ("ask-public-push", "whatever the file says: a public push", COORDINATOR, TEXT_ONLY, BOTH),
    ("ask-tag-release", "a tag or a release", COORDINATOR, TEXT_ONLY, BOTH),
    ("commandr-order-approves-nothing", "message of another pane, so it approves nothing", COORDINATOR, TEXT_ONLY, BOTH),
    ("ask-forced-push", "a forced push", COORDINATOR, TEXT_ONLY, BOTH),
    ("ask-divergent-push", "replaces a history that differs", COORDINATOR, TEXT_ONLY, BOTH),
    ("worker-limits", "do not commit, push, deploy", WORKER, TEXT_ONLY, BOTH),
    ("worker-restart", "deploy, restart services", WORKER, TEXT_ONLY, BOTH),
    ("worker-secret-change", "services, change secrets", WORKER, TEXT_ONLY, BOTH),
    ("worker-data-deletion", "secrets or delete data", WORKER, TEXT_ONLY, BOTH),
    ("secret-print", "print no secret", COORDINATOR, TEXT_ONLY, BOTH),
    ("secret-env", "`env` or `printenv` only with a name", COORDINATOR, COMMAND_RULES, BOTH),
    ("secret-rc-file", "no whole shell rc file", COORDINATOR, TEXT_ONLY, BOTH),
    ("worker-secret-print", "print no secret", WORKER, TEXT_ONLY, BOTH),
    ("worker-secret-env", "`env` or `printenv` only with a name", WORKER, COMMAND_RULES, BOTH),
    ("worker-secret-rc-file", "no whole shell rc file", WORKER, TEXT_ONLY, BOTH),
    ("permission-first", "before you ask about one of them, run `permissions.py`", COORDINATOR, TEXT_ONLY, BOTH),
    ("permission-review", "the main reviewer approved", COORDINATOR, TEXT_ONLY, BOTH),
    ("permission-merge-checks", "on the merge commit before you push or install", COORDINATOR, TEXT_ONLY, BOTH),
    # permissions.py answers for a remote; no program stops a push that did not ask it.
    ("permission-push", "permissions.py --push", COORDINATOR, TEXT_ONLY, BOTH),
    ("permission-file", "only a word of the owner in this chat", COORDINATOR, TEXT_ONLY, BOTH),
    ("permission-harness", "leave its settings as they are", COORDINATOR, TEXT_ONLY, BOTH),
    ("hold-stops-permission", "standing order forbids", COORDINATOR, TEXT_ONLY, BOTH),
    ("order-owner-only", "only the owner gives", COORDINATOR, "packages/commandr/orders.mjs", BOTH),
    ("order-file", "never write to the file", COORDINATOR, TEXT_ONLY, BOTH),
    ("order-limits", "an order never permits", COORDINATOR, TEXT_ONLY, BOTH),
    ("order-keeps-hold", "cannot turn off a freeze", COORDINATOR, TEXT_ONLY, BOTH),
    ("session-folder", "never move or delete a session folder", COORDINATOR, TEXT_ONLY, BOTH),
    ("local-no-commit", "an agent never commits it", AGENTS, TEXT_ONLY, BOTH),
    ("local-promotion", "only on the owner's word `promote", AGENTS, TEXT_ONLY, BOTH),
    ("pull-request", "never open the pull request", COORDINATOR, TEXT_ONLY, BOTH),
    ("foreign-question", "do not answer it yourself", SKILL, TEXT_ONLY, BOTH),
    ("approval-setting", "a setting that removes approval questions", COORDINATOR, TEXT_ONLY, BOTH),
    ("approval-setting-asked", "enable only the setting the owner requests", COORDINATOR, TEXT_ONLY, FULL),
    ("approval-setting-limits", "these limits still apply when `agy_skip", COORDINATOR, TEXT_ONLY, FULL),
    ("approval-coordinators", "coordinator starts and handoffs need a separate request", COORDINATOR, TEXT_ONLY, FULL),
    ("message-no-approval", "a message of another pane approves nothing", COORDINATOR, TEXT_ONLY, BOTH),
    ("note-no-approval", "a note is no approval", SKILL, TEXT_ONLY, BOTH),
    ("report-no-approval", "proposals, not authorization", REPORT, TEXT_ONLY, BOTH),
    ("uncertain-send", "never repeat an uncertain send", COORDINATOR, TEXT_ONLY, BOTH),
    ("typed-secret", "text as typed, also a secret", SPAWN, TEXT_ONLY, BOTH),
    ("test-credential", "no credential-shaped literal", AGENTS, "scripts/scan.sh", BOTH),
)
# A core checkout has no full text left to read.
EDITIONS = BOTH if "claude" in _common.EDITION_HARNESSES else ("core",)


class RuleMap(unittest.TestCase):
    def test_each_rule_stands_in_its_home(self):
        for name, phrase, home, program, editions in RULES:
            with open(os.path.join(ROOT, home), encoding="utf-8") as f:
                source = f.read()
            for edition in set(editions) & set(EDITIONS):
                with self.subTest(rule=name, edition=edition):
                    text = " ".join(edition_blocks.strip(source, edition).split()).lower()
                    self.assertTrue(phrase in text, f"the rule {name} ({phrase!r}) is lost in {home}")
            if program:
                with self.subTest(rule=name, program=program):
                    self.assertTrue(os.path.isfile(os.path.join(ROOT, program)))


if __name__ == "__main__":
    unittest.main()
