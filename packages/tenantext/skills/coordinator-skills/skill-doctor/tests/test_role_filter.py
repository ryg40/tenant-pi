"""The collector selects sessions by Herdr role (--role).

The fixtures are synthetic. A session with no role prompt file counts as a coordinator session.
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
AGY_SESSION = TESTS / "fixtures" / "agy-home" / "brain" / "00000000-0000-4000-8000-000000000428"
WORKER_ID = "00000000-0000-4000-8000-000000000001"
PLAIN_ID = "00000000-0000-4000-8000-000000000002"


def collect(env, out, *args):
    """The IDs of the sampled sessions of one collector run."""
    command = [sys.executable, "-B", str(COLLECTOR), "--source", "local", "--all-conversations",
               "--days", "100000", "--out", str(out), *args]
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    inventory = json.loads((out / "inventory.json").read_text(encoding="utf-8"))
    return {session["meta"]["id"] for session in inventory["sessions"]}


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
