"""The window starts at the last typed message, not at a later delivery."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "packages/tenantext/skills/coordinator-skills/catch-up/scripts/window.py"
START = "2026-01-02T03:00:00Z"
LATER = "2026-01-02T03:01:00Z"


class WindowTests(unittest.TestCase):
    def run_window(self, harness, *rows):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "session.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            return subprocess.run([sys.executable, str(SCRIPT), harness, str(path)], capture_output=True, text=True)

    def test_agent_message_after_typed_prompt(self):
        prompt = {"type": "user", "origin": {"kind": "human"}, "timestamp": START,
                  "message": {"role": "user", "content": "Check the build"}}
        agent = {**prompt, "timestamp": LATER, "message": {"role": "user", "content": '<hc from="a">Done</hc>'}}
        result = self.run_window("claude", prompt, agent)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.split()[0], START)

    def test_task_notification_after_typed_prompt(self):
        prompt = {"type": "message", "timestamp": START,
                  "message": {"role": "user", "content": [{"type": "text", "text": "Check the build"}]}}
        notice = {"type": "message", "timestamp": LATER,
                  "message": {"role": "user", "content": "<herdr-task-notification>Done</herdr-task-notification>"}}
        result = self.run_window("pi", prompt, notice)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.split()[0], START)

    def test_dialog_answer_after_queued_prompt(self):
        prompt = {"type": "attachment", "timestamp": START,
                  "attachment": {"type": "queued_command", "commandMode": "prompt", "humanTurn": True,
                                 "origin": {"kind": "human"}, "prompt": "Check the build"}}
        answer = {"type": "user", "timestamp": LATER,
                  "message": {"role": "user", "content": [{"type": "tool_result", "content": "Yes"}]}}
        result = self.run_window("claude", prompt, answer)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.split()[0], START)

    def test_no_typed_message_before_command(self):
        command = {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": LATER,
                   "content": "<USER_REQUEST>/catch-up</USER_REQUEST>"}
        injected = {**command, "source": "SYSTEM_SDK", "created_at": START,
                    "content": "<USER_REQUEST>Continue</USER_REQUEST>"}
        self.assertEqual(self.run_window("agy", injected, command).returncode, 1)
