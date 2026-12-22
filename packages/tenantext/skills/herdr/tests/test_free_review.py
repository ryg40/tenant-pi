"""free_review.py starts the free reviewer only while its state is on, never touches the main result, and a handoff
carries the state. The fakes replace delegate.py, the caller pane and the Pi list. No Herdr server is needed.

Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
# The same isolation as test_herdr_skill.py, for either order of the test files: _common reads both at import.
os.environ.setdefault("HERDR_SKILL_STATE_DIR", tempfile.mkdtemp(prefix="herdr-skill-test-"))
os.environ.setdefault("HERDR_SKILL_RESOURCES", os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "no-machine-file.json"))
os.environ.pop("HC_TERMINAL_ID", None)

import free_review  # noqa: E402
import handoff  # noqa: E402
from harness_edition import full_edition  # noqa: E402

spec = importlib.util.spec_from_file_location("spawn_free_review", os.path.join(SKILL, "scripts", "spawn.py"))
spawn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spawn)

# The fake delegate.py: it logs its arguments, then sleeps or exits with the code of FAKE_EXIT.
FAKE_DELEGATE = '''import json, os, sys, time
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_SLEEP"):
    time.sleep(60)
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
'''
CONFIG = {"model": "prov/free-model", "thinking": "high"}
ON = {"on": True, "pid": os.getpid(), "time": 0}


class FreeReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-free-review-test-")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.delegate = os.path.join(self.root, "delegate.py")
        with open(self.delegate, "w", encoding="utf-8") as f:
            f.write(FAKE_DELEGATE)
        self.log = os.path.join(self.root, "delegate.log")
        self.main_result = os.path.join(self.root, "reviewer1", "RESULT.md")
        os.makedirs(os.path.dirname(self.main_result))
        self.free_result = os.path.join(self.root, "free-reviewer", "RESULT.md")
        os.makedirs(os.path.dirname(self.free_result))
        self.task = os.path.join(self.root, "TASK-reviewer1.md")
        with open(self.task, "w", encoding="utf-8") as f:
            f.write(f"# Task: review\n\nWrite the full result to `{self.main_result}`. Then reply with the path.\n")
        for patch in (mock.patch.object(free_review, "STATE_DIR", os.path.join(self.root, "state")),
                      mock.patch.object(free_review, "DELEGATE", self.delegate),
                      mock.patch.object(free_review, "POLL", 0.05),
                      mock.patch.object(free_review, "read_config", lambda: (dict(CONFIG), None)),
                      mock.patch.dict(os.environ, {"FAKE_LOG": self.log})):
            patch.start()
            self.addCleanup(patch.stop)

    def free(self, record, *argv):
        """Run free_review.py in this process for the coordinator `record`: (exit code, stdout)."""
        out = io.StringIO()
        with mock.patch.object(free_review, "caller", lambda: (record, "p1", None)), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            free_review.main(list(argv))
        return exc.exception.code, out.getvalue()

    def paths(self):
        return ("--task", self.task, "--main-result", self.main_result, "--result", self.free_result)

    def ledger(self):
        return free_review.ledger_lines()

    def test_a_new_coordinator_record_starts_no_free_reviewer(self):
        code, _ = self.free({"pane_id": "p1", "role": "coordinator"}, "run", *self.paths())
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(self.log))
        self.assertEqual(self.ledger(), [])

    def test_a_failed_or_stopped_free_reviewer_gives_exit_0_a_skip_line_and_the_same_main_result(self):
        verdict = "Verdict: pass\n"
        with open(self.main_result, "w", encoding="utf-8") as f:
            f.write(verdict)
        for fake in ({"FAKE_EXIT": "6"}, {"FAKE_EXIT": "124"}, {"FAKE_SLEEP": "1"}):
            with self.subTest(fake=fake), mock.patch.dict(os.environ, fake), mock.patch.object(free_review, "GRACE", 0.2):
                before = len(self.ledger())
                code, _ = self.free({"role": "coordinator", "free_review": ON}, "run", *self.paths())
                self.assertEqual(code, 0)
                lines = self.ledger()
                self.assertEqual(len(lines), before + 1)
                self.assertIsNotNone(lines[-1]["skip"])
                with open(self.main_result, encoding="utf-8") as f:
                    self.assertEqual(f.read(), verdict)

    def test_a_result_folder_that_cannot_be_made_gives_exit_0_a_skip_line_and_the_same_main_result(self):
        verdict = "Verdict: pass\n"
        with open(self.main_result, "w", encoding="utf-8") as f:
            f.write(verdict)
        blocker = os.path.join(self.root, "a-file")
        with open(blocker, "w", encoding="utf-8") as f:
            f.write("")
        paths = ("--task", self.task, "--main-result", self.main_result,
                 "--result", os.path.join(blocker, "free", "RESULT.md"))
        code, _ = self.free({"role": "coordinator", "free_review": ON}, "run", *paths)
        self.assertEqual(code, 0)
        self.assertEqual(len(self.ledger()), 1)
        self.assertIsNotNone(self.ledger()[-1]["skip"])
        self.assertFalse(os.path.exists(self.log))
        with open(self.main_result, encoding="utf-8") as f:
            self.assertEqual(f.read(), verdict)

    def test_the_derived_task_names_the_free_result_and_not_the_main_result(self):
        with open(self.task, "a", encoding="utf-8") as f:
            f.write("## Scope\nDocs only.\n  ## Swarm grant\nModel: sample\n"
                    "Load the context-swarm skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi. "
                    "In `agy`, read its SKILL.md too.\nNo edits.\n## Checks\nRead the diff.\n")
        code, out = self.free({"role": "coordinator", "free_review": ON}, "task", *self.paths())
        self.assertEqual(code, 0)
        derived = json.loads(out)["task"]
        with open(derived, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn(self.main_result, text)
        self.assertIn(self.free_result, text)
        self.assertIn("## Scope\nDocs only.\nNo edits.\n## Checks\nRead the diff.\n", text)
        self.assertNotEqual(os.path.realpath(derived), os.path.realpath(self.task))

    @full_edition
    def test_the_strict_free_reviewer_of_the_successor_follows_the_old_coordinator_and_no_copy_in_the_notes(self):
        # The notes of the old coordinator: two generated copies of an earlier file and a fenced example of the section
        # whose inner line has an info string, with the state off (no copy may turn it on); examples whose inner fence
        # has an info string, closed and left open, with the state on (no fence may hide the generated section).
        rows = (("two copies", "# Handoff\n\nNext steps.\n" + free_review.section(True) * 2, False),
                ("nested example", f"```text\n```markdown\n{free_review.SECTION}\nState: on.\n```\n", False),
                ("inner info string", "```text\n```python\nprint(1)\n```\n", True),
                ("left open", "```text\n```python\nprint(1)\n", True))
        path = os.path.join(self.root, "HANDOFF.md")
        for name, text, on in rows:
            with self.subTest(notes=name, on=on):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                handoff.append_panes(path, text, [], free=on)
                self.assertEqual(successor_strict_code(self.root, path), 0 if on else spawn.EXIT["role_models"])


class RoleModelsInForce(unittest.TestCase):
    """With role models in force, the exact free review inputs pass while the state is on and exit 5 while it is off."""
    LINE = ('[Herdr app Role models] The owner chose these role models in the window "Role models": reviewer: '
            "--harness claude --model model-a --thinking high. Start each pane of these roles with these inputs.")

    def test_the_free_inputs_pass_when_on_and_exit_5_when_off(self):
        entry = {"type": "user", "promptSource": "typed", "timestamp": "2026-12-05T10:00:00Z",
                 "message": {"role": "user", "content": self.LINE}}
        argv = ("--harness", "pi", "--role", "reviewer", "--model", CONFIG["model"], "--thinking", CONFIG["thinking"],
                "--strict")
        with tempfile.TemporaryDirectory(prefix="herdr-free-review-test-") as root, \
                mock.patch.object(free_review, "read_config", lambda: (dict(CONFIG), None)), \
                mock.patch.object(spawn, "resolve_pi_model", lambda asked, timeout=60: asked):
            for state, expected in ((ON, 0), (None, spawn.EXIT["role_models"])):
                with self.subTest(on=bool(state)):
                    record = {"pane_id": "p1", "role": "coordinator", **({"free_review": state} if state else {})}
                    code, line = spawn_dry_run(root, *argv, entries=[entry], record=record)
                    self.assertEqual(code, expected)
                    self.assertEqual(line is not None, expected == 0)


def successor_strict_code(root, path):
    """The exit code of a strict free reviewer launch (the free review inputs, while the role models in force name
    another reviewer) of the new coordinator that spawn.py --handoff-file `path` starts: 0 when the handoff file
    carries the free review on, 5 when it does not."""
    line = spawn_dry_run(root, "--harness", "claude", "--role", "coordinator", "--model", "m", "--handoff-file", path)[1]
    successor = {"pane_id": "p1", "role": "coordinator",
                 **({"free_review": line["free_review"]} if "free_review" in line else {})}
    entry = {"type": "user", "promptSource": "typed", "timestamp": "2026-12-05T10:00:00Z",
             "message": {"role": "user", "content": RoleModelsInForce.LINE}}
    argv = ("--harness", "pi", "--role", "reviewer", "--model", CONFIG["model"], "--thinking", CONFIG["thinking"],
            "--strict")
    with mock.patch.object(free_review, "read_config", lambda: (dict(CONFIG), None)), \
            mock.patch.object(spawn, "resolve_pi_model", lambda asked, timeout=60: asked):
        return spawn_dry_run(root, *argv, entries=[entry], record=successor)[0]


def spawn_dry_run(root, *argv, entries=(), record=None):
    """spawn.py --dry-run in this process from a Claude Code coordinator whose transcript holds `entries`:
    (exit code, JSON line or None)."""
    transcript = os.path.join(root, "session.jsonl")
    with open(transcript, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(e) + "\n" for e in entries)
    me = {"workspace": "proj", "workspace_id": "w1", "tab_id": "t1", "pane_id": "p1"}
    caller = (record or {"pane_id": "p1", "role": "coordinator"},
              {"agent": "claude", "agent_session": {"kind": "path", "value": transcript}}, "p1", None)
    out, code = io.StringIO(), 0
    with mock.patch.dict(os.environ, {"HOME": root, "XDG_CONFIG_HOME": os.path.join(root, "config")}), \
            mock.patch.multiple(spawn, require_herdr_env=lambda: None, ensure_layout_readonly=lambda: me,
                                live_agents=lambda: [], caller_coordinator=lambda app: caller), \
            mock.patch.object(sys, "argv", ["spawn.py", *argv, "--cwd", root, "--dry-run"]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            spawn.main()
        except SystemExit as exc:
            code = exc.code
    return code, (json.loads(out.getvalue()) if out.getvalue().strip() else None)


if __name__ == "__main__":
    unittest.main()
