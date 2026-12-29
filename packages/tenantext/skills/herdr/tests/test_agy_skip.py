"""The per-space agy skip-permissions switch (agy_skip.py) and its spawn.py integration.

A fake `agy` binary on a scratch PATH and fake Herdr/herdr-core backends; no live agy session or Herdr server starts.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import inspect
import io
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
# The same isolation as test_herdr_skill.py, for either order of the test files: _common reads both at import.
os.environ.setdefault("HERDR_SKILL_STATE_DIR", tempfile.mkdtemp(prefix="herdr-skill-test-"))
os.environ.setdefault("HERDR_SKILL_RESOURCES", os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "no-machine-file.json"))
os.environ.pop("HC_TERMINAL_ID", None)

import _common  # noqa: E402
import agy_skip  # noqa: E402
from caught_stderr import catch_stderr  # noqa: E402
from test_agy_harness import AgyCase  # noqa: E402
from test_core_layout import FakeCore, spawn, terminal  # noqa: E402
from test_role_set import (FAKE_AGY, FAKE_HC, FAKE_PI, PI_HEADER,  # noqa: E402
                           SCRIPT as ROLE_SET_SCRIPT, parse_opts, role_set, role_tab)

SPACE = "sp1"


def run_cli(argv):
    """Run agy_skip.main(argv); return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), catch_stderr(err):
        try:
            agy_skip.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


class AgySkipSwitch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-agy-skip-test-")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        patch = mock.patch.object(_common, "STATE_DIR", os.path.join(self.root, "state"))
        patch.start()
        self.addCleanup(patch.stop)

    def test_on_off_and_status_for_core_and_herdr1(self):
        code, out, err = run_cli(["status"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out.strip())["on"], 0)
        self.assertFalse(agy_skip.is_on("core", SPACE))

        code, out, err = run_cli(["on", "--owner-word", "skip agy approvals here", "--backend", "core", "--space", SPACE])
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("agy-skip: on "))
        self.assertTrue(agy_skip.is_on("core", SPACE))
        self.assertFalse(agy_skip.is_on("core", "sp2"))
        self.assertFalse(agy_skip.is_on("herdr1", SPACE))
        self.assertEqual(stat.S_IMODE(os.stat(agy_skip.state_path("core", SPACE)).st_mode), 0o600)

        code, out, err = run_cli(["status", "--backend", "core", "--space", SPACE])
        self.assertEqual(code, 0, err)
        row = json.loads(out.strip())
        self.assertEqual((row["backend"], row["space"], row["state"], row["owner_word"]),
                         ("core", SPACE, "on", "skip agy approvals here"))

        code, out, err = run_cli(["on", "--owner-word", "also herdr1", "--backend", "herdr1", "--space", "w0"])
        self.assertEqual(code, 0, err)
        self.assertTrue(agy_skip.is_on("herdr1", "w0"))

        code, out, err = run_cli(["status"])
        self.assertEqual(code, 0, err)
        lines = [json.loads(line) for line in out.strip().splitlines()]
        self.assertEqual(lines[-1]["spaces"], 2)
        self.assertEqual(lines[-1]["on"], 2)

        code, out, err = run_cli(["off", "--backend", "core", "--space", SPACE])
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("agy-skip: off "))
        self.assertFalse(agy_skip.is_on("core", SPACE))
        self.assertTrue(agy_skip.is_on("herdr1", "w0"))

        code, out, err = run_cli(["status", "--backend", "core", "--space", SPACE])
        self.assertEqual(code, 0, err)
        row = json.loads(out.strip())
        self.assertEqual(row["state"], "off")
        self.assertEqual(row["owner_word"], "skip agy approvals here")

    def test_on_and_off_use_caller_space_by_default_on_both_backends(self):
        core_found = {"backend": "core", "terminal": "t1"}
        with mock.patch.object(agy_skip, "require_backend", return_value=core_found), \
                mock.patch.object(agy_skip, "herdr_app_pane", return_value=terminal("t1", space="sp-caller")):
            code, _, err = run_cli(["on", "--owner-word", "owner approved"])
            self.assertEqual(code, 0, err)
            self.assertTrue(agy_skip.is_on("core", "sp-caller"))
            code, _, err = run_cli(["off"])
            self.assertEqual(code, 0, err)
            self.assertFalse(agy_skip.is_on("core", "sp-caller"))

        h1_found = {"backend": "herdr1"}
        pane_reply = (0, {"result": {"pane": {"workspace_id": "w9"}}}, "")
        with mock.patch.object(agy_skip, "require_backend", return_value=h1_found), \
                mock.patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "w9:p1"}), \
                mock.patch.object(agy_skip, "herdr", return_value=pane_reply):
            code, _, err = run_cli(["on", "--owner-word", "owner approved"])
            self.assertEqual(code, 0, err)
            self.assertTrue(agy_skip.is_on("herdr1", "w9"))

    def test_empty_owner_word_and_bad_inputs_refused_with_exit_2(self):
        for words in ([], ["--owner-word", ""], ["--owner-word", "   "]):
            with self.subTest(words=words):
                code, _, err = run_cli(["on", *words, "--backend", "core", "--space", SPACE])
                self.assertEqual(code, 2, err)
                self.assertFalse(os.path.exists(agy_skip.state_path("core", SPACE)))
                self.assertFalse(agy_skip.is_on("core", SPACE))

        for bad in (["nope"],
                    ["on", "--owner-word", "ok", "--backend", "other", "--space", SPACE],
                    ["on", "--owner-word", "ok", "--backend", "core", "--space", "has space"],
                    ["status", "--backend", "other"]):
            with self.subTest(bad=bad):
                code, _, _ = run_cli(bad)
                self.assertEqual(code, 2)

    def test_coordinators_need_owner_words(self):
        code, _, err = run_cli(["on", "--coordinators", "--owner-word", "   ", "--backend", "core", "--space", SPACE])
        self.assertEqual(code, 2, err)
        self.assertFalse(agy_skip.is_on("core", SPACE, coordinators=True))

    def test_option_as_owner_word_leaves_both_caller_settings_off(self):
        with mock.patch.object(agy_skip, "caller_space", return_value=("core", SPACE)):
            code, _, err = run_cli(["on", "--coordinators", "--owner-word", "--space"])
        self.assertEqual(code, agy_skip.EXIT["usage"], err)
        self.assertFalse(agy_skip.is_on("core", SPACE, coordinators=True))
        self.assertFalse(agy_skip.is_on("core", SPACE))

    def test_symlink_state_file_fails_closed(self):
        target = os.path.join(self.root, "outside.json")
        with open(target, "w", encoding="utf-8") as f:
            json.dump({"on": True, "backend": "core", "space": SPACE, "owner_word": "x", "time": "t"}, f)
        os.makedirs(agy_skip.spaces_dir(), mode=0o700, exist_ok=True)
        os.symlink(target, agy_skip.state_path("core", SPACE))
        self.assertFalse(agy_skip.is_on("core", SPACE))


class SpawnAgySkip(AgyCase):
    def switch_on(self, space=SPACE, backend="core"):
        code, _, err = run_cli(["on", "--owner-word", "skip approvals in this space",
                                "--backend", backend, "--space", space])
        self.assertEqual(code, 0, err)

    def run_spawn(self, *args, harness="agy", role="worker", space=SPACE, cwd=None):
        """Run spawn.py on FakeCore; return (exit code, stdout, stderr, core)."""
        me = terminal("t1", space=space)
        core = FakeCore(me)
        argv = ["spawn.py", "--harness", harness, "--role", role, "--cwd", cwd or self.home, *args]
        err = io.StringIO()
        ok_reply = mock.Mock(returncode=0, stdout=f"--- reply ---\n{role}\n", stderr="")
        real_run = spawn.subprocess.run

        def run_or_reply(cmd, **kwargs):
            if any(os.path.basename(a) == "ask.py" for a in cmd):
                return ok_reply
            return real_run(cmd, **kwargs)

        with mock.patch.multiple(spawn, app_wait=lambda a, s, **kw: "idle",
                                 resolve_pi_model=lambda m: m, pi_executable=lambda: "/opt/fake-bin/pi-launcher",
                                 STATE_DIR=_common.STATE_DIR), \
                mock.patch.object(spawn.subprocess, "run", run_or_reply), \
                mock.patch.object(spawn, "herdr") as herdr:
            code, out = self.run_main(spawn, core, me, argv, err=err)
        herdr.assert_not_called()
        return code, out, err.getvalue(), core

    @staticmethod
    def agy_argv(core):
        run, = core.did("run")
        after = list(run[run.index("--") + 1:])
        return after[after.index("agy") + 1:]

    def test_agy_task_roles_get_skip_flags_when_on_and_not_when_off_or_other_space(self):
        real_dir = os.path.join(self.home, "real-work")
        os.makedirs(real_dir)
        link_dir = os.path.join(self.home, "link-work")
        os.symlink(real_dir, link_dir)
        real_cwd = os.path.realpath(link_dir)

        code, out, err, core = self.run_spawn(cwd=link_dir)
        self.assertEqual(code, 0, err)
        args = self.agy_argv(core)
        self.assertNotIn("--dangerously-skip-permissions", args)
        self.assertNotIn("--settings", args)
        self.assertNotIn("agy_skip", json.loads(out))

        self.switch_on(space=SPACE)
        for role in ("worker", "reviewer", "scout", "researcher"):
            with self.subTest(role=role):
                code, out, err, core = self.run_spawn(role=role, cwd=link_dir)
                self.assertEqual(code, 0, err)
                args = self.agy_argv(core)
                self.assertIn("--dangerously-skip-permissions", args)
                self.assertIn("--settings", args)
                settings = json.loads(args[args.index("--settings") + 1])
                self.assertEqual(settings, {"trustedWorkspaces": [real_cwd]})
                self.assertIs(json.loads(out).get("agy_skip"), True)

        # Another space stays unaffected.
        code, out, err, core = self.run_spawn(space="sp-other", cwd=link_dir)
        self.assertEqual(code, 0, err)
        args = self.agy_argv(core)
        self.assertNotIn("--dangerously-skip-permissions", args)
        self.assertNotIn("--settings", args)
        self.assertNotIn("agy_skip", json.loads(out))

    def test_herdr1_worker_gets_skip_flags_when_switch_on(self):
        self.switch_on(space="w7", backend="herdr1")
        real_cwd = os.path.realpath(self.home)
        me = {"workspace_id": "w7", "workspace": "proj", "tab_id": "tab1", "pane_id": "w7:p1"}
        herdr_calls = []

        def fake_herdr(*args, **kwargs):
            herdr_calls.append(args)
            if args[:2] == ("agent", "start"):
                return 0, {"result": {"agent": {"agent_status": "idle"}}}, ""
            return 0, {"result": {}}, ""

        out, err = io.StringIO(), io.StringIO()
        code = 0
        ok_reply = mock.Mock(returncode=0, stdout="--- reply ---\nworker\n", stderr="")
        with mock.patch.dict(os.environ, {"HOME": self.home, "HERDR_ENV": "1", "HERDR_PANE_ID": "w7:p1",
                                          "XDG_CONFIG_HOME": os.path.join(self.home, "config")}), \
                mock.patch.multiple(spawn, require_backend=lambda *a, **k: {"backend": "herdr1"},
                                    require_herdr_env=lambda: None,
                                    ensure_layout=lambda **k: me,
                                    panes=lambda *a, **k: [],
                                    live_agents=lambda **k: [],
                                    place=lambda *a, **k: ("w7:p2", "new tab 'worker'", False),
                                    herdr=fake_herdr,
                                    set_agent_meta=lambda *a, **k: True,
                                    STATE_DIR=_common.STATE_DIR), \
                mock.patch.object(spawn.time, "sleep"), \
                mock.patch.object(spawn.subprocess, "run", return_value=ok_reply), \
                mock.patch.object(sys, "argv", ["spawn.py", "--harness", "agy", "--role", "worker",
                                                "--cwd", self.home]), \
                contextlib.redirect_stdout(out), catch_stderr(err):
            try:
                spawn.main()
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        self.assertEqual(code, 0, err.getvalue())
        data = json.loads(out.getvalue())
        self.assertIs(data.get("agy_skip"), True)
        start = next(c for c in herdr_calls if c[:2] == ("agent", "start"))
        args = list(start[start.index("--") + 1:])
        self.assertIn("--dangerously-skip-permissions", args)
        self.assertIn("--settings", args)
        self.assertEqual(json.loads(args[args.index("--settings") + 1]), {"trustedWorkspaces": [real_cwd]})

    def test_coordinator_setting_changes_only_coordinator_argv(self):
        target = ["--coordinators", "--backend", "core", "--space", SPACE]
        code, _, err = run_cli(["on", *target, "--owner-word", "coordinators only"])
        self.assertEqual(code, 0, err)
        code, out, err, core = self.run_spawn(role="coordinator")
        self.assertEqual(code, 0, err)
        args = self.agy_argv(core)
        self.assertIn("--dangerously-skip-permissions", args)
        self.assertEqual(json.loads(args[args.index("--settings") + 1]),
                         {"trustedWorkspaces": [os.path.realpath(self.home)]})
        self.assertTrue(json.loads(out)["agy_skip"])

        for extra in ((), ("--interactive",)):
            code, _, err, core = self.run_spawn(*extra, role="worker")
            self.assertEqual(code, 0, err)
            self.assertNotIn("--dangerously-skip-permissions", self.agy_argv(core))
            self.assertNotIn("--settings", self.agy_argv(core))

        code, _, err = run_cli(["off", *target])
        self.assertEqual(code, 0, err)
        code, out, err, core = self.run_spawn(role="coordinator")
        self.assertEqual(code, 0, err)
        self.assertNotIn("--dangerously-skip-permissions", self.agy_argv(core))
        self.assertNotIn("--settings", self.agy_argv(core))
        self.assertNotIn("agy_skip", json.loads(out))

    def test_coordinator_and_interactive_panes_not_changed_when_switch_on(self):
        self.switch_on(space=SPACE)
        for role, extra in (("coordinator", ()), ("worker", ("--interactive",))):
            with self.subTest(role=role, extra=extra):
                code, out, err, core = self.run_spawn(*extra, role=role)
                self.assertEqual(code, 0, err)
                args = self.agy_argv(core)
                self.assertNotIn("--dangerously-skip-permissions", args)
                self.assertNotIn("--settings", args)
                self.assertNotIn("agy_skip", json.loads(out))

    def test_pi_and_claude_panes_not_changed_when_switch_on(self):
        self.switch_on(space=SPACE)
        for harness, model in (("pi", "prov/m"), ("claude", "m")):
            with self.subTest(harness=harness):
                code, out, err, core = self.run_spawn("--model", model, harness=harness, role="worker")
                self.assertEqual(code, 0, err)
                run, = core.did("run")
                self.assertNotIn("--dangerously-skip-permissions", run)
                self.assertNotIn("--settings", run)
                self.assertNotIn("agy_skip", json.loads(out))

    def test_caller_settings_inline_json_is_merged(self):
        self.switch_on(space=SPACE)
        real_cwd = os.path.realpath(self.home)
        cases = (
            (["--settings", '{"theme":"dark"}'], {"theme": "dark", "trustedWorkspaces": [real_cwd]}),
            (['--settings={"trustedWorkspaces":["/other/dir"]}'], {"trustedWorkspaces": ["/other/dir", real_cwd]}),
            (["-settings", json.dumps({"trustedWorkspaces": [real_cwd], "a": 1})],
             {"trustedWorkspaces": [real_cwd], "a": 1}),
        )
        for extra, want in cases:
            with self.subTest(extra=extra):
                code, out, err, core = self.run_spawn("--", *extra)
                self.assertEqual(code, 0, err)
                args = self.agy_argv(core)
                self.assertEqual(args.count("--settings"), 1, args)
                self.assertEqual(json.loads(args[args.index("--settings") + 1]), want)
                self.assertIn("--dangerously-skip-permissions", args)
                self.assertIs(json.loads(out).get("agy_skip"), True)

    def test_caller_settings_file_path_or_bad_json_is_refused_when_on_and_kept_when_off(self):
        # When off, a file path passes through untouched.
        code, _, err, core = self.run_spawn("--", "--settings", "/tmp/custom-settings.json")
        self.assertEqual(code, 0, err)
        args = self.agy_argv(core)
        self.assertEqual(args[args.index("--settings") + 1], "/tmp/custom-settings.json")

        self.switch_on(space=SPACE)
        bad_cases = (
            ["--settings", "/tmp/custom-settings.json"],
            ["--settings=/tmp/custom-settings.json"],
            ["-settings", "/tmp/custom-settings.json"],
            ["--settings", "{not json"],
            ["--settings", "[]"],
            ["--settings", '{"trustedWorkspaces":"/not-a-list"}'],
            ["--settings", '{"trustedWorkspaces":[123]}'],
            ["--settings"],
            ["--settings", "{}", "--settings", "{}"],
            ["--dangerously-skip-permissions=false"],
        )
        for extra in bad_cases:
            with self.subTest(extra=extra):
                code, _, err, core = self.run_spawn("--", *extra)
                self.assertEqual(code, spawn.EXIT["invalid"], err)
                self.assertIn("conflicts", err)
                self.assertEqual(core.did("run"), [])

    def test_no_duplicate_skip_flag_when_caller_gives_it(self):
        self.switch_on(space=SPACE)
        real_cwd = os.path.realpath(self.home)
        for flag in ("--dangerously-skip-permissions", "-dangerously-skip-permissions",
                     "--dangerously-skip-permissions=true"):
            with self.subTest(flag=flag):
                code, out, err, core = self.run_spawn("--", flag)
                self.assertEqual(code, 0, err)
                args = self.agy_argv(core)
                skip_args = [a for a in args if "dangerously-skip-permissions" in a]
                self.assertEqual(skip_args, [flag])
                self.assertIn("--settings", args)
                self.assertEqual(json.loads(args[args.index("--settings") + 1]),
                                 {"trustedWorkspaces": [real_cwd]})
                self.assertIs(json.loads(out).get("agy_skip"), True)

    def test_core_edition_without_agy_skip_module_starts_normally(self):
        self.switch_on(space=SPACE)
        with mock.patch.dict(sys.modules, {"agy_skip": None}):
            code, out, err, core = self.run_spawn()
        self.assertEqual(code, 0, err)
        args = self.agy_argv(core)
        self.assertNotIn("--dangerously-skip-permissions", args)
        self.assertNotIn("--settings", args)
        self.assertNotIn("agy_skip", json.loads(out))


class RoleSetAgySkip(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-role-set-agy-skip-")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.home, self.state_dir, self.bin_dir, self.real_work = [
            os.path.join(self.root, d) for d in ("home", "state", "bin", "real-work")
        ]
        for d in (self.home, self.state_dir, self.bin_dir, self.real_work):
            os.makedirs(d, exist_ok=True)
        self.work_cwd = os.path.join(self.root, "link-work")
        os.symlink(self.real_work, self.work_cwd)
        self.real_cwd = os.path.realpath(self.work_cwd)

        core_bin = os.path.join(self.bin_dir, "herdr-core")
        with open(core_bin, "w", encoding="utf-8") as f:
            f.write(FAKE_HC.format(python=sys.executable, parse_opts_src=inspect.getsource(parse_opts)))
        os.chmod(core_bin, 0o700)
        os.symlink(core_bin, os.path.join(self.bin_dir, "hc"))

        pi_bin = os.path.join(self.bin_dir, "pi")
        with open(pi_bin, "w", encoding="utf-8") as f:
            f.write(FAKE_PI.format(python=sys.executable))
        os.chmod(pi_bin, 0o700)

        agy_bin = os.path.join(self.bin_dir, "agy")
        with open(agy_bin, "w", encoding="utf-8") as f:
            f.write(FAKE_AGY.format(python=sys.executable))
        os.chmod(agy_bin, 0o700)

        self.pi_listing = os.path.join(self.root, "pi-listing.txt")
        self.pi_log = os.path.join(self.root, "pi-log.txt")
        with open(self.pi_listing, "w", encoding="utf-8") as f:
            f.write(PI_HEADER + "openai-codex  gpt-6.2-sol  200K  32K  yes  no\n"
                    + "openai-codex  gpt-6-luna  200K  32K  yes  no\n"
                    + "google-ai-ultra  gemini-4-neon  200K  32K  yes  no\n")
        self.log_path = os.path.join(self.root, "hc-log.jsonl")
        self.state_path = os.path.join(self.root, "hc-state.json")
        self.env = {
            "PATH": self.bin_dir + os.pathsep + "/usr/bin:/bin",
            "HOME": self.home,
            "SHELL": "/bin/sh",
            "XDG_CONFIG_HOME": os.path.join(self.root, "config"),
            "HERDR_SKILL_STATE_DIR": self.state_dir,
            "HERDR_SKILL_RESOURCES": os.path.join(self.root, "no-machine-file.json"),
            "FAKE_HC_LOG": self.log_path,
            "FAKE_HC_STATE": self.state_path,
            "FAKE_PI_LISTING": self.pi_listing,
            "FAKE_PI_LOG": self.pi_log,
            "FAKE_AGY_MODELS": "gemini-4-neon-xhigh,gemini-4-neon-high,claude-sonnet-5-5-high,claude-sonnet-5-5-medium",
        }
        self.write_state({})

    def switch(self, action, *, space="sp-demo", backend="core", word="skip agy approvals"):
        argv = [action, "--backend", backend, "--space", space]
        if action == "on":
            argv += ["--owner-word", word]
        with mock.patch.object(_common, "STATE_DIR", self.state_dir):
            code, _, err = run_cli(argv)
        self.assertEqual(code, 0, err)

    def term(self, addr, tab, *, space="sp-demo", app=None, status_state=None, role=None,
             pid=4242, fg_pid=None, fg_name="bash", name=None, cwd=None, fg_cwd=None):
        use_cwd = self.work_cwd if cwd is None else cwd
        use_fg_cwd = use_cwd if fg_cwd is None else fg_cwd
        labels = {"herdr.space": space, "herdr.tab": tab, "where": "demo / 1",
                  **({"skill.role": role} if role else {})}
        fg = {"pid": pid if fg_pid is None else fg_pid,
              **({"cwd": use_fg_cwd} if use_fg_cwd is not None else {}),
              **({"name": fg_name} if fg_name is not None else {})}
        rec = {"address": addr, "state": "live", "pid": pid,
               "created_ms": (time.time() - 60) * 1000, "cols": 120, "rows": 40,
               "labels": labels, "foreground": fg,
               **({"cwd": use_cwd} if use_cwd is not None else {}),
               "status": {k: v for k, v in (("app", app), ("state", status_state)) if v is not None}}
        return dict(rec, name=name) if name else rec

    def write_state(self, terminals, *, mutations=None):
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump({"terminals": terminals, "mutations": mutations or {},
                       "send_errors": {}, "send_delay": 0, "run_fails": False,
                       "stage_patches": {}, "screens": {}, "type_errors": {},
                       "type_patches": {}, "cli_no_type": False}, f)

    def calls(self):
        with open(self.log_path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def sends(self):
        return [(fl, pos[0] if pos else None, pos[1] if len(pos) > 1 else "")
                for c in self.calls() if len(c) > 1 and c[1] == "send"
                for fl, pos in (parse_opts(c[2:], {"--if", "--timeout"}),)]

    def launch_argv_by_terminal(self):
        """Map terminal address -> shlex-split launch command (first `hc send` that runs `env ...`)."""
        out = {}
        for _, addr, text in self.sends():
            if addr not in out and text.startswith("env "):
                out[addr] = shlex.split(text)
        return out

    def run_helper(self, payload, *, dry_run=False):
        with open(self.log_path, "w", encoding="utf-8"):
            pass
        args = ["--set", json.dumps(payload)] + (["--dry-run"] if dry_run else [])
        return subprocess.run([sys.executable, ROLE_SET_SCRIPT, *args], env=self.env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)

    def run_inprocess(self, payload, *patches, dry_run=False):
        with open(self.log_path, "w", encoding="utf-8"):
            pass
        out, err, code = io.StringIO(), io.StringIO(), 0
        args = ["--set", json.dumps(payload)] + (["--dry-run"] if dry_run else [])
        with contextlib.ExitStack() as stack:
            for ctx in (mock.patch.dict(os.environ, self.env, clear=True),
                        mock.patch.object(role_set.spawn, "STATE_DIR", self.state_dir),
                        mock.patch.object(role_set.spawn._common, "STATE_DIR", self.state_dir),
                        mock.patch.object(role_set.spawn._common, "MACHINE_CATALOG", self.env["HERDR_SKILL_RESOURCES"]),
                        *patches, contextlib.redirect_stdout(out), catch_stderr(err)):
                stack.enter_context(ctx)
            try:
                role_set.main(args)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        return code, out.getvalue(), err.getvalue()

    def agy_ready_mutation(self):
        return {"foreground": {"pid": 4301, "cwd": self.work_cwd, "name": "agy", "argv": ["agy", "--model", "x"]},
                "status": {"app": "antigravity", "state": "idle"}}

    def test_worker_reviewer_scout_researcher_follow_switch_on_and_off(self):
        space = "sp-demo"
        terminals = {
            "t10": self.term("t10", role_tab(space, "worker"), pid=4100),
            "t11": self.term("t11", role_tab(space, "reviewer"), pid=4101),
            "t12": self.term("t12", role_tab(space, "scout"), pid=4102),
            "t13": self.term("t13", role_tab(space, "researcher"), pid=4103),
        }
        payload = {
            "version": 1, "space": space,
            "roles": {
                "worker": {"model": "agy/neon", "thinking": "xhigh"},
                "reviewer": {"model": "agy/sonnet", "thinking": "medium"},
                "researcher": {"model": "agy/sonnet", "thinking": "high"},
            },
        }
        ready = self.agy_ready_mutation()

        # Switch OFF: no skip flags and no agy_skip in dry-run or real-run JSON.
        self.write_state(terminals)
        dry = self.run_helper(payload, dry_run=True)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_launch = {x["terminal"]: x for x in json.loads(dry.stdout.strip())["launch"]}
        for addr in terminals:
            self.assertNotIn("agy_skip", dry_launch[addr])

        self.write_state(terminals, mutations={k: [None, ready] for k in terminals})
        real = self.run_helper(payload)
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        lines = [json.loads(line) for line in real.stdout.strip().splitlines()]
        by_term = {line["terminal"]: line for line in lines[:-1]}
        launches = self.launch_argv_by_terminal()
        for addr in terminals:
            self.assertNotIn("--dangerously-skip-permissions", launches[addr])
            self.assertNotIn("--settings", launches[addr])
            self.assertNotIn("agy_skip", by_term[addr])

        # Switch ON for (core, sp-demo): all four task roles get skip flags with resolved real cwd + agy_skip: true.
        self.switch("on", space=space, backend="core")
        self.write_state(terminals)
        dry = self.run_helper(payload, dry_run=True)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_launch = {x["terminal"]: x for x in json.loads(dry.stdout.strip())["launch"]}
        for addr in terminals:
            self.assertIs(dry_launch[addr].get("agy_skip"), True)

        self.write_state(terminals, mutations={k: [None, ready] for k in terminals})
        real = self.run_helper(payload)
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        lines = [json.loads(line) for line in real.stdout.strip().splitlines()]
        by_term = {line["terminal"]: line for line in lines[:-1]}
        launches = self.launch_argv_by_terminal()
        for addr in terminals:
            argv = launches[addr]
            self.assertIn("--dangerously-skip-permissions", argv)
            self.assertIn("--settings", argv)
            self.assertEqual(json.loads(argv[argv.index("--settings") + 1]),
                             {"trustedWorkspaces": [self.real_cwd]})
            self.assertIs(by_term[addr].get("agy_skip"), True)
            self.assertEqual(by_term[addr].get("first_message"), "sent")

        # Also keeps agy_skip: true on the real-run launch line when first_message is "not sent".
        working = dict(ready, status={"app": "antigravity", "state": "working"})
        self.write_state({"t10": terminals["t10"]}, mutations={"t10": [None, ready, working]})
        real_unsent = self.run_helper({"version": 1, "space": space,
                                       "roles": {"worker": {"model": "agy/neon", "thinking": "xhigh"}}})
        self.assertEqual(real_unsent.returncode, 0, real_unsent.stdout + real_unsent.stderr)
        unsent_line = json.loads(real_unsent.stdout.strip().splitlines()[0])
        self.assertEqual(unsent_line["first_message"], "not sent")
        self.assertIs(unsent_line.get("agy_skip"), True)

        # Switch OFF on (core, sp-demo), ON on another space and on herdr1: sp-demo stays unchanged.
        self.switch("off", space=space, backend="core")
        self.switch("on", space="sp-other", backend="core")
        self.switch("on", space=space, backend="herdr1")
        self.write_state({"t10": terminals["t10"]})
        dry_off = self.run_helper({"version": 1, "space": space,
                                   "roles": {"worker": {"model": "agy/neon", "thinking": "xhigh"}}}, dry_run=True)
        self.assertNotIn("agy_skip", json.loads(dry_off.stdout.strip())["launch"][0])
        self.write_state({"t10": terminals["t10"]}, mutations={"t10": [None, ready]})
        real_off = self.run_helper({"version": 1, "space": space,
                                    "roles": {"worker": {"model": "agy/neon", "thinking": "xhigh"}}})
        self.assertEqual(real_off.returncode, 0, real_off.stdout + real_off.stderr)
        argv = self.launch_argv_by_terminal()["t10"]
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertNotIn("--settings", argv)
        self.assertNotIn("agy_skip", json.loads(real_off.stdout.strip().splitlines()[0]))

    def test_coordinator_setting_applies_to_role_set_launch(self):
        with mock.patch.object(_common, "STATE_DIR", self.state_dir):
            code, _, err = run_cli(["on", "--coordinators", "--owner-word", "coordinators only",
                                    "--backend", "core", "--space", "sp-demo"])
        self.assertEqual(code, 0, err)
        terminals = {
            "t31": self.term("t31", "tb-coord", app="claude-code", status_state="working",
                             role="coordinator", pid=4310, fg_name="claude"),
            "t32": self.term("t32", "tb-coord", pid=4320),
        }
        self.write_state(terminals)
        payload = {"version": 1, "space": "sp-demo",
                   "roles": {"coordinator": {"model": "agy/neon", "thinking": "xhigh"}}}
        dry = self.run_helper(payload, dry_run=True)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(json.loads(dry.stdout)["launch"][0]["agy_skip"])
        self.write_state(terminals, mutations={"t32": [None, self.agy_ready_mutation()]})
        real = self.run_helper(payload)
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        args = self.launch_argv_by_terminal()["t32"]
        self.assertIn("--dangerously-skip-permissions", args)
        self.assertEqual(json.loads(args[args.index("--settings") + 1]), {"trustedWorkspaces": [self.real_cwd]})
        self.assertTrue(json.loads(real.stdout.splitlines()[0])["agy_skip"])

    def test_coordinator_launch_and_handoff_unchanged_when_switch_on(self):
        space = "sp-demo"
        self.switch("on", space=space, backend="core")
        ready = self.agy_ready_mutation()
        existing_coord = self.term("t31", "tb-coord", app="claude-code", status_state="working",
                                   role="coordinator", pid=4310, fg_name="claude")
        coord_state = {
            "t31": existing_coord,
            "t32": self.term("t32", "tb-coord", pid=4320),
            "t30": self.term("t30", role_tab(space, "worker"), pid=4300),
        }
        payload = {
            "version": 1, "space": space,
            "roles": {
                "coordinator": {"model": "agy/neon", "thinking": "xhigh"},
                "worker": {"model": "agy/neon", "thinking": "xhigh"},
            },
        }
        self.write_state(coord_state)
        dry = self.run_helper(payload, dry_run=True)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_launch = {x["terminal"]: x for x in json.loads(dry.stdout.strip())["launch"]}
        self.assertNotIn("agy_skip", dry_launch["t32"])
        self.assertIs(dry_launch["t30"].get("agy_skip"), True)

        self.write_state(coord_state, mutations={"t32": [None, ready], "t30": [None, ready]})
        real = self.run_helper(payload)
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        lines = [json.loads(line) for line in real.stdout.strip().splitlines()]
        by_term = {line["terminal"]: line for line in lines[:-1]}
        launches = self.launch_argv_by_terminal()
        self.assertNotIn("--dangerously-skip-permissions", launches["t32"])
        self.assertNotIn("--settings", launches["t32"])
        self.assertNotIn("agy_skip", by_term["t32"])
        self.assertIn("--dangerously-skip-permissions", launches["t30"])
        self.assertIs(by_term["t30"].get("agy_skip"), True)

        # Coordinator handoff to agy also gets no skip flags or agy_skip field.
        sessions_dir = os.path.join(self.home, ".claude", "sessions")
        proj_dir = os.path.join(self.home, ".claude", "projects", "demo")
        os.makedirs(sessions_dir, exist_ok=True)
        os.makedirs(proj_dir, exist_ok=True)
        with open(os.path.join(sessions_dir, "5104.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": 5104, "sessionId": "sess-agy-skip", "cwd": self.work_cwd}, f)
        with open(os.path.join(proj_dir, "sess-agy-skip.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "message": {
                "role": "assistant",
                "usage": {"input_tokens": 10000, "cache_read_input_tokens": 200000, "cache_creation_input_tokens": 5000}
            }}) + "\n")
        self.write_state({
            "t33": self.term("t33", "tb-coord", app="claude-code", status_state="idle",
                             role="coordinator", pid=5104, fg_name="claude", name="demo-coordinator-1"),
        })
        handoff_payload = {
            "version": 1, "space": space,
            "roles": {
                "coordinator": {"model": "agy/neon", "thinking": "xhigh"},
                "worker": {"model": "agy/neon", "thinking": "xhigh"},
                "reviewer2": {"model": "agy/sonnet", "thinking": "medium"},
            },
        }
        proc = self.run_helper(handoff_payload)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        action_lines = [json.loads(line) for line in proc.stdout.strip().splitlines()][:-1]
        self.assertEqual(len(action_lines), 1)
        self.assertEqual(action_lines[0]["action"], "handoff_staged")
        self.assertNotIn("agy_skip", action_lines[0])
        typed = [c[3] for c in self.calls() if len(c) > 4 and c[1] == "typed"]
        self.assertEqual(len(typed), 1)
        self.assertNotIn("--dangerously-skip-permissions", typed[0])
        self.assertNotIn("--settings", typed[0])

    def test_pi_and_claude_launches_unchanged_when_switch_on(self):
        space = "sp-demo"
        self.switch("on", space=space, backend="core")
        self.write_state({
            "t40": self.term("t40", role_tab(space, "worker"), pid=4400),
            "t41": self.term("t41", role_tab(space, "reviewer"), pid=4401),
            "t42": self.term("t42", role_tab(space, "researcher"), pid=4402),
        })
        payload = {
            "version": 1, "space": space,
            "roles": {
                "worker": {"model": "claude/opus", "thinking": "high"},
                "reviewer": {"model": "codex/sol", "thinking": "medium"},
                "reviewer2": {"model": "agy/neon", "thinking": "xhigh"},
                "researcher": {"model": "codex/luna", "thinking": "high"},
            },
        }
        dry = self.run_helper(payload, dry_run=True)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        for item in json.loads(dry.stdout.strip())["launch"]:
            self.assertNotIn("agy_skip", item)

        real = self.run_helper(payload)
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        lines = [json.loads(line) for line in real.stdout.strip().splitlines()]
        for line in lines[:-1]:
            self.assertNotIn("agy_skip", line)
        for argv in self.launch_argv_by_terminal().values():
            self.assertNotIn("--dangerously-skip-permissions", argv)
            self.assertNotIn("--settings", argv)

    def test_table_label_agy_launch_and_reviewer_slots_eligibility(self):
        space = "sp-demo"
        self.switch("on", space=space, backend="core")
        with mock.patch.object(_common, "STATE_DIR", self.state_dir):
            for role in ("worker", "reviewer", "reviewer2", "reviewer3", "reviewer4", "scout", "researcher"):
                self.assertTrue(spawn.agy_skip_applies("agy", role, "core", space))
            self.assertFalse(spawn.agy_skip_applies("agy", "coordinator", "core", space))
            self.assertFalse(spawn.agy_skip_applies("agy", "worker", "core", space, session="primary"))
            self.assertFalse(spawn.agy_skip_applies("agy", "worker", "core", space, interactive=True))
            self.assertFalse(spawn.agy_skip_applies("claude", "worker", "core", space))
            self.assertFalse(spawn.agy_skip_applies("pi", "reviewer", "core", space))

        cfg_dir = os.path.join(self.env["XDG_CONFIG_HOME"], "herdr-skill")
        os.makedirs(cfg_dir, exist_ok=True)
        with open(os.path.join(cfg_dir, "model-table.json"), "w", encoding="utf-8") as f:
            json.dump({
                "version": 1, "active": {},
                "rows": [{"alias": "neon", "harness": "agy", "family": "agy",
                          "thinking": ["high", "xhigh"],
                          "accounts": {"1": {"model": "gemini-4-neon-<level>"}}}],
            }, f)
        ready = self.agy_ready_mutation()
        t50_state = {"t50": self.term("t50", role_tab(space, "worker"), pid=4500)}
        payload = {"version": 1, "space": space,
                   "roles": {"worker": {"model": "table/agy/neon", "thinking": "high"}}}
        self.write_state(t50_state)
        dry = self.run_helper(payload, dry_run=True)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIs(json.loads(dry.stdout.strip())["launch"][0].get("agy_skip"), True)

        self.write_state(t50_state, mutations={"t50": [None, ready]})
        real = self.run_helper(payload)
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        argv = self.launch_argv_by_terminal()["t50"]
        self.assertIn("--dangerously-skip-permissions", argv)
        self.assertEqual(json.loads(argv[argv.index("--settings") + 1]),
                         {"trustedWorkspaces": [self.real_cwd]})
        self.assertIs(json.loads(real.stdout.strip().splitlines()[0]).get("agy_skip"), True)

    def test_shared_helper_extra_rules_bad_cwd_refusal_and_reread_cwd_skip(self):
        space = "sp-demo"
        self.switch("on", space=space, backend="core")
        term = self.term("t60", role_tab(space, "worker"), pid=4600)
        cfg = role_set.load_roles_config()
        resolved_base = {"harness": "agy", "role": "worker", "model": "gemini-4-neon-xhigh",
                         "model_source": "request", "thinking": "xhigh", "effort": None,
                         "strict": False, "session": "subagent", "access": "write", "web": False, "focus": ""}
        deadline = time.monotonic() + 30

        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(role_set.spawn, "STATE_DIR", self.state_dir), \
                mock.patch.object(role_set.spawn._common, "STATE_DIR", self.state_dir), \
                mock.patch.object(role_set.spawn._common, "MACHINE_CATALOG", self.env["HERDR_SKILL_RESOURCES"]):
            # Duplicate skip flag avoided; inline JSON --settings merged with real cwd.
            item = {"terminal": "t60", "role": "worker", "model": "agy/neon", "thinking": "xhigh"}
            cmd = role_set.build_shell_launch(
                term, item, dict(resolved_base), cfg, [term], deadline, space=space,
                extra=["--dangerously-skip-permissions", "--settings", '{"theme":"dark"}'],
            )
            argv = shlex.split(cmd)
            self.assertEqual([a for a in argv if "dangerously-skip-permissions" in a],
                             ["--dangerously-skip-permissions"])
            self.assertEqual(argv.count("--settings"), 1)
            self.assertEqual(json.loads(argv[argv.index("--settings") + 1]),
                             {"theme": "dark", "trustedWorkspaces": [self.real_cwd]})
            self.assertIs(item.get("agy_skip"), True)

            # Conflicting caller --settings or skip flag refused via _ValidationError.
            for bad_extra in (["--settings", "/tmp/file.json"], ["--settings", "{bad"],
                              ["--dangerously-skip-permissions=false"]):
                with self.subTest(bad_extra=bad_extra):
                    with self.assertRaises(role_set._ValidationError) as ctx:
                        role_set.build_shell_launch(
                            term, dict(item), dict(resolved_base), cfg, [term], deadline,
                            space=space, extra=bad_extra,
                        )
                    self.assertIn("conflicts", str(ctx.exception))

            # Missing, relative, or non-directory terminal cwd refused (never falls back to os.getcwd()).
            no_cwd_term = self.term("t61", role_tab(space, "worker"), pid=4601)
            no_cwd_term.pop("cwd", None)
            no_cwd_term["foreground"].pop("cwd", None)
            rel_cwd_term = self.term("t62", role_tab(space, "worker"), pid=4602, cwd="relative/dir", fg_cwd="relative/dir")
            missing_dir = os.path.join(self.root, "does-not-exist")
            missing_cwd_term = self.term("t63", role_tab(space, "worker"), pid=4603, cwd=missing_dir, fg_cwd=missing_dir)
            for label, bad_term in (("missing", no_cwd_term), ("relative", rel_cwd_term), ("nonexistent", missing_cwd_term)):
                with self.subTest(cwd_case=label):
                    with self.assertRaises(role_set._ValidationError) as ctx:
                        role_set.build_shell_launch(
                            bad_term, {"terminal": bad_term["address"], "role": "worker"},
                            dict(resolved_base), cfg, [bad_term], deadline, space=space,
                        )
                    self.assertIn("working directory", str(ctx.exception))

        # Full run with missing terminal cwd fails cleanly with exit 1 and sends nothing.
        self.write_state({"t61": no_cwd_term})
        fail_proc = self.run_helper({"version": 1, "space": space,
                                     "roles": {"worker": {"model": "agy/neon", "thinking": "xhigh"}}})
        self.assertEqual(fail_proc.returncode, 1, fail_proc.stdout + fail_proc.stderr)
        self.assertEqual(self.sends(), [])

        # Pre-send hc get cwd change skips the terminal cleanly with zero hc send.
        other_dir = os.path.join(self.root, "other-dir")
        os.makedirs(other_dir)
        self.write_state(
            {"t64": self.term("t64", role_tab(space, "worker"), pid=4604)},
            mutations={"t64": [{"foreground": {"pid": 4604, "name": "bash", "cwd": other_dir}, "cwd": other_dir}]},
        )
        skip_proc = self.run_helper({"version": 1, "space": space,
                                     "roles": {"worker": {"model": "agy/neon", "thinking": "xhigh"}}})
        self.assertEqual(skip_proc.returncode, 0, skip_proc.stdout + skip_proc.stderr)
        self.assertIn("working directory changed", skip_proc.stderr)
        self.assertEqual(self.sends(), [])

    def test_core_edition_without_agy_skip_module_role_set_starts_normally(self):
        space = "sp-demo"
        self.switch("on", space=space, backend="core")
        ready = self.agy_ready_mutation()
        t70_state = {"t70": self.term("t70", role_tab(space, "worker"), pid=4700)}
        payload = {"version": 1, "space": space,
                   "roles": {"worker": {"model": "agy/neon", "thinking": "xhigh"}}}
        with mock.patch.dict(sys.modules, {"agy_skip": None}):
            self.write_state(t70_state)
            code, out, err = self.run_inprocess(payload, dry_run=True)
            self.assertEqual(code, 0, err)
            self.assertNotIn("agy_skip", json.loads(out.strip())["launch"][0])

            self.write_state(t70_state, mutations={"t70": [None, ready]})
            code, out, err = self.run_inprocess(payload)
            self.assertEqual(code, 0, err)
            argv = self.launch_argv_by_terminal()["t70"]
            self.assertNotIn("--dangerously-skip-permissions", argv)
            self.assertNotIn("--settings", argv)
            self.assertNotIn("agy_skip", json.loads(out.strip().splitlines()[0]))


if __name__ == "__main__":
    unittest.main()
