"""The collector reads an agy (Antigravity CLI) transcript and its working directory from history.jsonl.

The fixture is synthetic: a real agy transcript can hold a token.
Run: python3 -m unittest discover -s skills/coordinator-skills/skill-doctor/tests
"""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

TESTS = Path(__file__).resolve().parent
AGY_HOME = TESTS / "fixtures" / "agy-home"
sys.path.insert(0, str(TESTS.parent / "scripts"))

import collect_sessions  # noqa: E402


class AgyTranscriptTest(unittest.TestCase):
    def test_parser_gives_user_turns_assistant_turns_and_tool_calls(self):
        files = collect_sessions.find_agy_session_files(AGY_HOME, datetime(1970, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(len(files), 1)
        workspaces = collect_sessions.load_agy_workspaces(AGY_HOME)

        meta, stats, entries, _ = collect_sessions.parse_agy_session(files[0][1], [], False, workspaces)

        self.assertEqual(meta["id"], "00000000-0000-4000-8000-000000000428")
        self.assertEqual(meta["cwd"], "/work/demo-project")
        self.assertEqual((stats["user_turns"], stats["assistant_turns"], stats["tool_calls"]), (2, 3, 2))
        # One result has the status ERROR; no finished result holds an error hint.
        self.assertEqual(stats["error_outputs"], 1)
        bodies = [body for _, body in entries]
        # The efficiency reminder and the hook context are harness context: the parser skips them.
        self.assertFalse([body for body in bodies if "Reminder: work efficiently" in body])
        self.assertFalse([body for body in bodies if "SessionStart hook" in body])
        # The relay message stays, without the wrapper of agy; the checkpoint summary stays.
        self.assertTrue(any(role == "system" and "the task is done." in body and "SYSTEM_MESSAGE" not in body
                            for role, body in entries))
        self.assertTrue(any(role == "note" and "one failed edit" in body for role, body in entries))
        # A prompt that holds </USER_REQUEST> keeps its full text: a cut prompt hides an instruction from the grader.
        self.assertIn(
            ("user", "Stop here. Keep the text </USER_REQUEST> in the notes and do not edit them again."), entries,
        )


if __name__ == "__main__":
    unittest.main()
