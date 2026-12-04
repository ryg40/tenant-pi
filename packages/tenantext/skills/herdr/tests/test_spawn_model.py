"""spawn.py starts no pane when neither the request nor models.json names a model. No Herdr server is needed.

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
# The in-process runs of main() take the Herdr 1 path, also when the tests run in a herdr-core terminal.
os.environ.pop("HC_TERMINAL_ID", None)

spec = importlib.util.spec_from_file_location("spawn_model", os.path.join(SKILL, "scripts", "spawn.py"))
spawn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spawn)


class NoModel(unittest.TestCase):
    def test_no_model_from_the_request_or_models_json_starts_nothing_and_exits_with_2(self):
        me = {"workspace": "proj", "workspace_id": "w1", "tab_id": "t1", "pane_id": "p1"}
        with tempfile.TemporaryDirectory(prefix="herdr-spawn-test-") as home:
            for harness in ("pi", "claude"):
                for dry_run in (False, True):
                    with self.subTest(harness=harness, dry_run=dry_run):
                        argv = ["spawn.py", "--harness", harness, "--role", "worker", "--cwd", home] + (["--dry-run"] if dry_run else [])
                        out, err = io.StringIO(), io.StringIO()
                        with mock.patch.dict(os.environ, {"HOME": home, "XDG_CONFIG_HOME": os.path.join(home, "config")}), \
                                mock.patch.multiple(spawn, require_herdr_env=lambda: None, ensure_layout=lambda quiet: me,
                                                    ensure_layout_readonly=lambda: me, live_agents=lambda: []), \
                                mock.patch.object(spawn, "place") as place, mock.patch.object(spawn, "herdr") as herdr, \
                                mock.patch.object(spawn, "system_prompt") as prompt, \
                                mock.patch.object(sys, "argv", argv), \
                                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                                self.assertRaises(SystemExit) as exc:
                            spawn.main()
                        self.assertEqual(exc.exception.code, spawn.EXIT["invalid"])
                        message = err.getvalue()
                        self.assertIn(f"no model for the role worker and the harness {harness}", message)
                        self.assertIn("--model", message)
                        self.assertIn(os.path.join(home, "config", "herdr-skill", "models.json"), message)
                        self.assertIn("No pane was started.", message)
                        self.assertEqual(out.getvalue(), "")
                        place.assert_not_called()
                        herdr.assert_not_called()
                        prompt.assert_not_called()


class HerdrAppPane(unittest.TestCase):
    """spawn.py uses `hc run` only in a pane of the Herdr app; a classic Herdr pane keeps the herdr CLI.

    The backend comes from detect_backend(): the app pane is a live herdr-core terminal whose pid is this
    process (an ancestor of the caller); a stale terminal has a pid that is no ancestor.
    """
    ME = {"address": "t1", "cwd": "/work/proj", "state": "live", "pid": os.getpid(),
          "labels": {"herdr.space": "sp1", "herdr.tab": "tb1", "where": "proj / 1"}}
    NO_ANCESTOR = 2 ** 22 + 12345

    def test_a_classic_herdr_pane_never_takes_the_hc_path(self):
        stale = dict(self.ME, pid=self.NO_ANCESTOR)
        with mock.patch.dict(os.environ, {"HERDR_ENV": "1", "HC_TERMINAL_ID": "t1"}), \
                mock.patch.object(spawn._common, "_herdr1_candidate", lambda: (True, "valid", os.getpid())), \
                mock.patch.object(spawn._common, "hc", return_value=(0, stale, "")) as hc:
            self.assertIsNone(spawn.herdr_app_pane())
        # Only the read of the detection; no hc run or hc ls.
        self.assertEqual({c.args[0] for c in hc.call_args_list}, {"get"})

    def test_an_app_pane_starts_the_agent_with_hc_run_in_the_space_of_the_caller(self):
        calls = []

        def hc(*args, timeout=None):
            calls.append(args)
            return 0, {"ls": {"terminals": []}, "get": self.ME}.get(args[0], {"address": "t2"}), ""

        with tempfile.TemporaryDirectory(prefix="herdr-spawn-test-") as home:
            argv = ["spawn.py", "--harness", "claude", "--role", "worker", "--model", "m", "--cwd", home]
            env = {k: v for k, v in os.environ.items() if k != "HERDR_ENV"}
            env.update(HOME=home, SHELL="/bin/sh", HC_TERMINAL_ID="t1")
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(spawn._common, "hc", hc), \
                    mock.patch.multiple(spawn, hc=hc, app_wait=lambda a, s, **kw: "idle",
                                        system_prompt=lambda r, cfg=None: "prompt", write_record=lambda *a: None), \
                    mock.patch.object(spawn, "herdr") as herdr, mock.patch.object(sys, "argv", argv), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                spawn.main()
        herdr.assert_not_called()
        run = next(c for c in calls if c[0] == "run")
        command = run[run.index("--") + 1:]
        self.assertIn("herdr.space=sp1", run)
        self.assertNotIn("herdr.tab=tb1", run)  # a worker gets the tab of its role, not the tab of the caller
        self.assertEqual(command[:2], ("/bin/sh", "-ic"))
        self.assertIn("OPENVIKING_RECALL_COMPRESS=off", command)


class StartupQuestion(unittest.TestCase):
    """Exit 4 on Herdr 1: stderr ends with the screen of the new pane, after the instruction line."""
    ME = {"workspace": "proj", "workspace_id": "w1", "tab_id": "t1", "pane_id": "p1"}
    QUESTION = "Do you trust the files in this folder?\n> 1. Yes, proceed\n  2. No, exit"

    def run_blocked(self, read):
        def herdr(*args, timeout=None):
            if args[:2] == ("agent", "start"):
                return 1, {"error": {"code": "agent_not_ready"}}, "not ready"
            return 0, {}, ""

        with tempfile.TemporaryDirectory(prefix="herdr-spawn-test-") as home:
            argv = ["spawn.py", "--harness", "claude", "--role", "worker", "--model", "m", "--cwd", home]
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {"HOME": home, "XDG_CONFIG_HOME": os.path.join(home, "config")}), \
                    mock.patch.multiple(spawn, require_herdr_env=lambda: None, ensure_layout=lambda quiet: self.ME,
                                        live_agents=lambda: [], place=lambda r, me, cwd: ("w1:p9", "new tab"), herdr=herdr,
                                        write_record=lambda *a: None, set_agent_meta=lambda p, r: False,
                                        system_prompt=lambda r, cfg=None: "prompt"), \
                    mock.patch.object(spawn._common, "herdr", read), mock.patch.object(spawn.time, "sleep"), \
                    mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                    self.assertRaises(SystemExit) as exc:
                spawn.main()
        self.assertEqual(exc.exception.code, spawn.EXIT["startup_question"])
        self.assertEqual(json.loads(out.getvalue())["status"], "blocked")
        return err.getvalue()

    def test_stderr_ends_with_the_screen_of_the_new_pane(self):
        err = self.run_blocked(lambda *a, timeout=None: (0, {"result": {"read": {"text": self.QUESTION}}}, ""))
        self.assertTrue(err.rstrip().endswith(self.QUESTION))
        self.assertIn(self.QUESTION, err[-2000:])
        self.assertLess(err.index("startup question"), err.index(self.QUESTION))

    def test_a_long_screen_keeps_the_question_inside_the_last_2000_characters(self):
        screen = "x" * 5000 + "\n" + self.QUESTION
        err = self.run_blocked(lambda *a, timeout=None: (0, {"result": {"read": {"text": screen}}}, ""))
        self.assertIn(self.QUESTION, err[-2000:])
        self.assertIn("herdr agent read w1:p9 --source visible", err[-2000:])


if __name__ == "__main__":
    unittest.main()
