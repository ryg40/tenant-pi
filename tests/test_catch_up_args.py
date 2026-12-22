"""The catch-up launch and scope come only from the argument prefix."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "packages/tenantext/skills/coordinator-skills/catch-up/scripts/args.py"


def parse(text):
    return json.loads(subprocess.check_output([sys.executable, "-B", str(SCRIPT), text], text=True))


class CatchUpArgsTests(unittest.TestCase):
    def test_worker_with_scouts_and_question(self):
        question = ("I want to know if we can utilize codeql local cli and make sure that downstream alerts "
                    "dont prevent deploys in a secure environment")
        args = parse("claude1 fable5.2 medium with sonnet5.6 medium context-swarm -48hrs. " + question)
        self.assertEqual(args["runner"], dict(harness="claude", account="1", model="fable5.2", thinking="medium"))
        self.assertEqual(args["scouts"], dict(model="sonnet5.6", thinking="medium"))
        self.assertEqual(args["windowHours"], 48)
        self.assertEqual(args["question"], question)
        self.assertEqual(args["unclear"], [])

    def test_scouts_without_a_runner(self):
        args = parse("with sonnet5.6 medium context-swarm -7d")
        self.assertIsNone(args["runner"])
        self.assertEqual(args["unclear"], [])

    def test_question_is_not_a_source_of_arguments(self):
        question = "Can we run full  checks on the -12h window?"
        args = parse(question)
        self.assertEqual(args["question"], question)
        self.assertFalse(args["full"])
        self.assertIsNone(args["windowHours"])
        # A question must not set a thread or request scores without a dialog.
        for text in ("12 tickets?", "e.g. this", "CI/CD is failing?", "full stack status?"):
            with self.subTest(text=text):
                args = parse(text)
                self.assertTrue(args["unclear"] or (args["thread"] is None and not args["full"]))

    def test_invalid_arguments_need_clarification(self):
        for text in ("-0h", "--2days", "--unknown"):
            with self.subTest(text=text):
                self.assertTrue(parse(text)["unclear"])
