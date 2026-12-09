"""The collector reads an agy (Antigravity CLI) transcript and its working directory from history.jsonl, and selects agy
sessions by Herdr role (--role).

The fixture is synthetic: a real agy transcript can hold a token.
Run: python3 -m unittest discover -s skills/coordinator-skills/skill-doctor/tests
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

TESTS = Path(__file__).resolve().parent
AGY_HOME = TESTS / "fixtures" / "agy-home"
AGY_SESSION = AGY_HOME / "brain" / "00000000-0000-4000-8000-000000000428"
WORKER_ID = "00000000-0000-4000-8000-000000000001"
PLAIN_ID = "00000000-0000-4000-8000-000000000002"
sys.path.insert(0, str(TESTS.parent / "scripts"))
sys.path.insert(0, str(TESTS))

import collect_sessions  # noqa: E402
from test_role_filter import collect  # noqa: E402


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


class AgyRoleFilterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.agy_home = self.tmp / "agy"
        # The worker session: spawn.py sends the role prompt file as the first message of the agy pane.
        self.add_session(WORKER_ID, "Read the file /state/herdr-skill/prompts/demo-project-worker-1.md. "
                                    "It gives your role.")
        self.add_session(PLAIN_ID, None)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("OPENVIKING_")}
        self.env.update({"HOME": str(self.tmp / "home"), "PYTHONDONTWRITEBYTECODE": "1"})

    def add_session(self, session_id, request):
        shutil.copytree(AGY_SESSION, self.agy_home / "brain" / session_id)
        if request is None:
            return
        transcript = self.agy_home / "brain" / session_id / ".system_generated" / "logs" / "transcript_full.jsonl"
        lines = transcript.read_text(encoding="utf-8").splitlines()
        first = json.loads(lines[0])
        first["content"] = f"<USER_REQUEST>\n{request}\n</USER_REQUEST>"
        lines[0] = json.dumps(first)
        transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def selected(self, *roles):
        role_args = [arg for role in roles for arg in ("--role", role)]
        return collect(self.env, self.tmp / ("out-" + "-".join(roles)),
                       "--harness", "agy", "--agy-home", str(self.agy_home), *role_args)

    def test_a_worker_session_is_selected_by_worker_and_not_by_coordinator(self):
        self.assertEqual(self.selected("worker"), {WORKER_ID})

    def test_a_session_with_no_role_file_is_selected_by_coordinator(self):
        self.assertEqual(self.selected("coordinator"), {PLAIN_ID})
        self.assertEqual(self.selected(), {WORKER_ID, PLAIN_ID})

    def test_a_worker_prompt_path_outside_the_launch_message_sets_no_role(self):
        owner_id = "00000000-0000-4000-8000-000000000003"
        self.add_session(owner_id, "Edit app/prompts/summarize-worker-2.md in the repo.")

        self.assertEqual(self.selected("coordinator"), {PLAIN_ID, owner_id})


if __name__ == "__main__":
    unittest.main()
