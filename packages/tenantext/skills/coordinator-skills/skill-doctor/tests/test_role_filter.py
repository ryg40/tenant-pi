"""The collector selects sessions by Herdr role (--role).

The fixtures are synthetic. A session with no role prompt file counts as a coordinator session. The agy cases live in
the separate agy source test suite of the full edition and leave the core edition with the agy fixture.
Run: python3 -m unittest discover -s skills/coordinator-skills/skill-doctor/tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "scripts"
COLLECTOR = SCRIPTS / "collect_sessions.py"


def collect(env, out, *args):
    """The IDs of the sampled sessions of one collector run."""
    command = [sys.executable, "-B", str(COLLECTOR), "--source", "local", "--all-conversations",
               "--days", "100000", "--out", str(out), *args]
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    inventory = json.loads((out / "inventory.json").read_text(encoding="utf-8"))
    return {session["meta"]["id"] for session in inventory["sessions"]}


class PiRoleFilterTest(unittest.TestCase):
    def test_the_pi_sessions_are_selected_by_the_role_of_their_first_system_message(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        worker = {"role": "system", "content": "You are an agent.",
                  "sections": {"addendum": "<addendum>\n# Role: worker\n\nYou implement one change.\n</addendum>"}}
        # A hand-started session: the project context quotes a role line, and the message has no addendum.
        plain = {"role": "system", "content": "You are an agent.\nAn example role file:\n# Role: worker\n",
                 "sections": {"project_context": "An example role file."}}
        for session_id, system in (("pi-worker", worker), ("pi-plain", plain)):
            records = [
                {"type": "session", "id": session_id, "timestamp": "2026-11-28T10:00:00Z", "cwd": "/work/demo"},
                {"type": "message", "message": system},
                {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "Fix it."}]}},
                {"type": "message", "message": {"role": "assistant", "content": [
                    {"type": "toolCall", "name": "edit", "arguments": {"path": "notes.md"}}]}},
            ]
            path = tmp / "pi" / "sessions" / "demo" / f"{session_id}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
        env = {key: value for key, value in os.environ.items() if not key.startswith("OPENVIKING_")}
        env.update({"HOME": str(tmp / "home"), "PYTHONDONTWRITEBYTECODE": "1"})

        selected = collect(env, tmp / "out", "--harness", "pi", "--pi-home", str(tmp / "pi"), "--role", "worker")

        self.assertEqual(selected, {"pi-worker"})


if __name__ == "__main__":
    unittest.main()
