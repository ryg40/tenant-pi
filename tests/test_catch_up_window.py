"""The window starts at the last typed message, not at a later delivery."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SKILLS = Path(__file__).resolve().parents[1] / "packages/tenantext/skills"
SCRIPT = SKILLS / "coordinator-skills/catch-up/scripts/window.py"
MARKERS = ("harness_claude.py", "harness_agy.py")
# The harness claude and agy are in the full edition only (the marker files of the herdr skill).
full_edition = unittest.skipUnless(all((SKILLS / "herdr/scripts" / marker).is_file() for marker in MARKERS),
                                   "claude and agy are not in this kit edition")
START = "2026-01-02T03:00:00Z"
LATER = "2026-01-02T03:01:00Z"


class WindowTests(unittest.TestCase):
    def run_window(self, harness, *rows):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "session.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            return subprocess.run([sys.executable, str(SCRIPT), harness, str(path)], capture_output=True, text=True)

    @full_edition
    def test_agent_message_after_typed_prompt(self):
        prompt = {"type": "user", "origin": {"kind": "human"}, "timestamp": START,
                  "message": {"role": "user", "content": "Check the build"}}
        agent = {**prompt, "timestamp": LATER, "message": {"role": "user", "content": '<hc from="a">Done</hc>'}}
        result = self.run_window("claude", prompt, agent)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.split()[0], START)

    @full_edition
    def test_a_pasted_agent_message_is_no_word_of_the_owner_and_words_beside_it_are(self):
        def paste(text, mark="1aaf"):
            return f'<pasted_content id="{mark}">\n{text}\n</pasted_content id="{mark}">'
        agent = '<hc from="t2 demo-worker-1">Done.\nSee the result.</hc>'
        for case, content, start in (
                ("one agent message", f"\n\n{paste(agent)}\n", START),
                ("two blocks of agent messages", paste(agent) + "\n" + paste(f"{agent}\n{agent}", "2bbf"), START),
                ("words after the block", paste(agent) + "\nGo on with this", LATER),
                ("words between two messages in the block", paste(f"{agent}\nGo on\n{agent}"), LATER),
                ("a paste of other text", paste("The build log"), LATER)):
            with self.subTest(case=case):
                prompt = {"type": "user", "origin": {"kind": "human"}, "timestamp": START,
                          "message": {"role": "user", "content": "Check the build"}}
                pasted = {**prompt, "timestamp": LATER, "message": {"role": "user", "content": content}}
                result = self.run_window("claude", prompt, pasted)
                self.assertEqual((result.returncode, result.stdout.split()[0]), (0, start), result.stderr)

    def test_task_notification_after_typed_prompt(self):
        prompt = {"type": "message", "timestamp": START,
                  "message": {"role": "user", "content": [{"type": "text", "text": "Check the build"}]}}
        notice = {"type": "message", "timestamp": LATER,
                  "message": {"role": "user", "content": "<herdr-task-notification>Done</herdr-task-notification>"}}
        result = self.run_window("pi", prompt, notice)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.split()[0], START)

    @full_edition
    def test_dialog_answer_after_queued_prompt(self):
        prompt = {"type": "attachment", "timestamp": START,
                  "attachment": {"type": "queued_command", "commandMode": "prompt", "humanTurn": True,
                                 "origin": {"kind": "human"}, "prompt": "Check the build"}}
        answer = {"type": "user", "timestamp": LATER,
                  "message": {"role": "user", "content": [{"type": "tool_result", "content": "Yes"}]}}
        result = self.run_window("claude", prompt, answer)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.split()[0], START)

    @full_edition
    def test_no_typed_message_before_command(self):
        command = {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": LATER,
                   "content": "<USER_REQUEST>/catch-up</USER_REQUEST>"}
        injected = {**command, "source": "SYSTEM_SDK", "created_at": START,
                    "content": "<USER_REQUEST>Continue</USER_REQUEST>"}
        self.assertEqual(self.run_window("agy", injected, command).returncode, 1)

    def test_core_edition_reads_no_transcript_of_claude_or_agy(self):
        with tempfile.TemporaryDirectory() as folder:
            skills = Path(folder) / "skills"
            shutil.copytree(SCRIPT.parent, skills / "coordinator-skills/catch-up/scripts")
            shutil.copytree(SKILLS / "herdr", skills / "herdr", ignore=shutil.ignore_patterns("tests", "__pycache__", *MARKERS))
            transcript = Path(folder) / "session.jsonl"
            transcript.write_text("", encoding="utf-8")
            script = skills / "coordinator-skills/catch-up/scripts/window.py"
            for harness in ("claude", "agy"):
                result = subprocess.run([sys.executable, "-B", str(script), harness, str(transcript)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, harness)
                self.assertIn(harness, result.stderr)
