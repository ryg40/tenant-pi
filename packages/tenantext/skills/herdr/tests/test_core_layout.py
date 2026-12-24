"""spawn.py, init.py and panes.py on herdr-core: role tabs, the first coordinator of a space, the pane list.

A fake `hc` in the process keeps the terminals; no herdr-core is needed. The backend is a fixed "core" result.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
# The same isolation as test_herdr_skill.py, for either order of the test files: _common reads both at import.
os.environ.setdefault("HERDR_SKILL_STATE_DIR", tempfile.mkdtemp(prefix="herdr-skill-test-"))
os.environ.setdefault("HERDR_SKILL_RESOURCES", os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "no-machine-file.json"))
os.environ.pop("HC_TERMINAL_ID", None)

import _common  # noqa: E402
import goal_carry  # noqa: E402
from harness_edition import full_edition  # noqa: E402


def load(script):
    spec = importlib.util.spec_from_file_location("core_" + script.replace("-", "_"), os.path.join(SKILL, "scripts", script))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


spawn, init, panes = load("spawn.py"), load("init.py"), load("panes.py")


def terminal(address, space="sp1", tab="tb1", state="live", role=None, age=60, where="proj / 1", name=None):
    labels = {"where": where}
    if space:
        labels["herdr.space"] = space
    if tab:
        labels["herdr.tab"] = tab
    if role:
        labels["skill.role"] = role
    return {"address": address, "name": name, "state": state, "cwd": "/work/proj", "created_ms": (time.time() - age) * 1000,
            "labels": labels, "status": {"app": "claude-code", "state": "idle"}, "title": f"title of {address}"}


class FakeCore:
    """The terminals of a fake herdr-core and a log of each call."""

    def __init__(self, *terminals, list_all=False, timeout_get=()):
        self.terminals = {t["address"]: t for t in terminals}
        self.calls = []
        self.list_all = list_all  # `hc ls` also lists the terminals that are not live
        self.timeout_get = set(timeout_get)  # `hc get` of these addresses times out

    def __call__(self, *args, timeout=None):
        self.calls.append(args)
        if args[0] == "ls":
            want = [args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "--label"]
            shown = [{"address": a, "name": t.get("name")} for a, t in self.terminals.items()
                     if (self.list_all or t["state"] == "live") and all(t["labels"].get(k) == v for k, v in want)]
            return 0, {"terminals": shown}, ""
        if args[0] == "get":
            if args[1] in self.timeout_get:
                return 124, None, "timeout"
            t = self.terminals.get(args[1])
            return (0, t, "") if t else (3, {"error": {"kind": "not_found"}}, "no terminal")
        if args[0] == "label":
            k, v = args[2].split("=", 1)
            if v:
                self.terminals[args[1]]["labels"][k] = v
            else:
                self.terminals[args[1]]["labels"].pop(k, None)
            return 0, {}, ""
        if args[0] == "run":
            name = args[args.index("--name") + 1]
            if any(t.get("name") == name and _common.core_local(a) for a, t in self.terminals.items()):
                return 1, {"error": {"kind": "name_taken"}}, "name_taken"
            address = f"t{98 + len(self.did('run'))}"
            self.terminals[address] = dict(terminal(address, name=name), created_ms=int(time.time() * 1000))
            return 0, self.terminals[address], ""
        return 0, {}, ""

    def did(self, command):
        return [c for c in self.calls if c[0] == command]


class CoreCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-core-test-")
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        patch = mock.patch.object(_common, "STATE_DIR", os.path.join(self.home, "state"))
        patch.start()
        self.addCleanup(patch.stop)
        # The goal of a space: a record folder of the test, and an empty transcript of the old coordinator, so that a
        # handoff never reads or writes a real one.
        self.transcript = os.path.join(self.home, "transcript.jsonl")
        open(self.transcript, "w").close()
        readers = [importlib.import_module(f"harness_{name}") for name in _common.EDITION_HARNESSES if name != "pi"]
        for patch in (mock.patch.object(goal_carry, "goal_dir", lambda: os.path.join(self.home, "goals")),
                      *(mock.patch.object(reader, "goal_transcript", lambda pid: self.transcript) for reader in readers)):
            patch.start()
            self.addCleanup(patch.stop)

    def run_main(self, module, core, me, argv, err=None):
        """Run main() of a script on the core backend with `me` as the caller. Return (exit code, stdout).

        `err` collects stderr when given."""
        found = {"backend": "core", "line": "core", "terminal": me["address"], "record": me,
                 "space": me["labels"].get("herdr.space"), "tab": me["labels"].get("herdr.tab")}
        env = {k: v for k, v in os.environ.items() if k != "HERDR_ENV"}
        env.update(HOME=self.home, SHELL="/bin/sh", HC_TERMINAL_ID=me["address"],
                   XDG_CONFIG_HOME=os.path.join(self.home, "config"))
        out = io.StringIO()
        code = 0
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(_common, "hc", core), \
                mock.patch.object(_common, "detect_backend", lambda: found), \
                mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err or io.StringIO()):
            with mock.patch.object(module, "hc", core) if hasattr(module, "hc") else contextlib.nullcontext():
                try:
                    module.main()
                except SystemExit as exc:
                    code = exc.code if isinstance(exc.code, int) else 1
        return code, out.getvalue()

    def spawn_run(self, me, role, harness="claude", core=None, thinking=None, extra=(), owner_word=None):
        """The `hc run` argv of one spawn.py run, or None when it ran none."""
        core = core or FakeCore(me)
        argv = ["spawn.py", "--harness", harness, "--role", role, "--model", "prov/m", "--cwd", self.home]
        argv += ["--thinking", thinking] if thinking else []
        argv += ["--owner-word", owner_word] if owner_word else []
        argv += ["--", *extra] if extra else []
        with mock.patch.multiple(spawn, app_wait=lambda a, s, **kw: "idle", system_prompt=lambda r, cfg=None: "prompt",
                                 resolve_pi_model=lambda m: m, pi_executable=lambda: "/opt/fake-bin/pi-launcher"), \
                mock.patch.object(spawn, "herdr") as herdr:
            code, self.spawn_out = self.run_main(spawn, core, me, argv)
        herdr.assert_not_called()
        runs = core.did("run")
        return code, (runs[0] if runs else None)


def label(run, key):
    return next(a.split("=", 1)[1] for a in run if a.startswith(key + "="))


class SayName(CoreCase):
    def test_the_owner_name_of_a_pane(self):
        cases = [(("tenant-pi-worker-1", None), "tenant-pi/worker1"),
                 (("tenant-pi-reviewer-2", None), "tenant-pi/reviewer2"),
                 (("tenant-pi-coordinator-2", None), "tenant-pi/coordinator"),
                 ((None, "tenant-pi / coordinator"), "tenant-pi/coordinator"),
                 ((None, "sample-space / 1"), "sample-space/1"),
                 (("shell", None), None)]
        self.assertEqual([_common.say_name(*args) for args, _ in cases], [want for _, want in cases])

    @full_edition
    def test_the_spawn_json_of_a_worker_holds_its_owner_name(self):
        code, _ = self.spawn_run(terminal("t1"), "worker")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(self.spawn_out)["say"], "proj/worker1")


class ParallelLaunch(CoreCase):
    def test_a_native_model_argument_leaves_one_flag_and_no_value_in_the_pane_record(self):
        me = terminal("t1")
        chosen = {"kind": "role models", "where": "test", "roles": {"reviewer": {"harness": "pi", "model": "prov/a"}}}
        for source, word in ((None, None), (chosen, "use another model")):  # no role choice, and one with an owner word
            for extra, flag in ((["--model", "prov/other"], True), (["--thinking", "low"], True), (["--verbose"], None),
                                ([], None)):
                with self.subTest(word=word, extra=extra), \
                        mock.patch.object(spawn, "role_models_in_force", lambda app: source):
                    core = FakeCore(me)
                    self.assertIsNotNone(self.spawn_run(me, "reviewer", harness="pi", core=core, extra=extra,
                                                        owner_word=word))
                    record = _common.read_record(next(a for a in core.terminals if a != "t1"))
                    self.assertEqual((record["model"], record.get("native_model")), ("prov/m", flag))
                    self.assertEqual(record.get("role_models", {}).get("owner_word"), word)
                    self.assertNotIn("prov/other", json.dumps(record))

    def test_two_scouts_get_two_names_and_two_panes_fifty_times(self):
        callers = (terminal("t1", space="sp1"), terminal("t2", space="sp2"))
        r = dict(harness="claude", role="scout", model="m", model_source="request", thinking=None,
                 session="subagent", access="read", web=False)
        opts = dict(dry_run=False, start_timeout=5)
        meet = threading.Barrier(2, timeout=5)

        def launch(me):
            meet.wait()  # both callers reach the name step together
            spawn.spawn_in_app(me, r, opts, self.home, build)

        def ready(*args, **kwargs):
            meet.wait()  # the other caller must be able to create its pane before this agent is ready
            return "idle"

        with ThreadPoolExecutor(2) as pool, contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()), mock.patch.multiple(
                    spawn, app_wait=ready, STATE_DIR=_common.STATE_DIR, system_prompt=lambda *args: "prompt"):
            build = spawn.prepare_command(r, {}, self.home, unattended=False, extra=(), write=True)
            for _ in range(50):
                core = FakeCore(*callers, terminal("far/t2", name="proj-scout-7"))
                with mock.patch.object(spawn, "hc", core), mock.patch.object(_common, "hc", core):
                    pair = [pool.submit(launch, me) for me in callers]
                    for call in pair:
                        call.result()
                self.assertEqual([c[0] for c in core.calls], ["ls", "run", "ls", "run"])
                self.assertEqual({core.terminals[p]["name"] for p in ("t99", "t100")}, {"proj-scout-1", "proj-scout-2"})

    @full_edition
    def test_a_busy_space_times_out_before_creation(self):
        me = terminal("t1")
        core = FakeCore(me)
        with spawn.creation_lock("core", False), mock.patch.object(spawn, "SPAWN_LOCK_SECONDS", 0):
            code, run = self.spawn_run(me, "scout", core=core)
        self.assertEqual(code, spawn.EXIT["failed"])
        self.assertIsNone(run)


class CoordinatorLink(CoreCase):
    @full_edition
    def test_the_new_pane_links_to_the_coordinator_of_the_caller_and_a_new_coordinator_gets_no_link(self):
        def linked(address, role, link=None):
            t = terminal(address, role=role)
            if link is not None:
                t["labels"]["skill.coordinator"] = link
            return t

        coordinator = linked("t2pw", "coordinator")
        cases = [
            ("coordinator caller", coordinator, "worker", ["t2pw"]),
            ("coordinator caller, new coordinator", coordinator, "coordinator", []),
            ("worker caller keeps its group", linked("t2q8", "worker", "t2pw"), "scout", ["t2pw"]),
            ("worker caller with no link", linked("t2q8", "worker"), "scout", []),
            ("worker caller with a link of another machine", linked("t2q8", "worker", "otherhost/t2a"), "scout", []),
            ("worker caller with a junk link", linked("t2q8", "worker", "t0;rm"), "scout", []),
        ]
        for case, me, role, want in cases:
            with self.subTest(case=case):
                core = FakeCore(me)
                code, run = self.spawn_run(me, role, core=core)
                self.assertEqual(code, 0)
                self.assertEqual(len(core.did("run")), 1)  # the link is in the one `hc run`, no second call
                self.assertEqual([a.split("=", 1)[1] for a in run if a.startswith("skill.coordinator=")], want)
                self.assertEqual(core.did("label"), [])


class RoleTabs(CoreCase):
    @full_edition
    def test_each_role_gets_its_own_tab_in_the_space_and_a_coordinator_the_tab_of_the_caller(self):
        me = terminal("t1")
        tabs = {}
        for role in ("scout", "scout", "researcher", "coordinator"):
            code, run = self.spawn_run(me, role)
            self.assertEqual(code, 0)
            tabs.setdefault(role, set()).add(label(run, "herdr.tab"))
        self.assertEqual(len(tabs["scout"]), 1)
        self.assertNotEqual(tabs["scout"], tabs["researcher"])
        self.assertEqual(tabs["coordinator"], {"tb1"})

    @full_edition
    def test_a_handoff_coordinator_goes_below_the_caller_and_a_worker_splits_the_largest_pane(self):
        me = terminal("t1")
        _common.write_record("t1", {"pane_id": "t1", "role": "coordinator", "backend": "herdr-core",
                                    "created_at_epoch": time.time()})
        for role, want in (("coordinator", ["herdr.split=down"]), ("worker", ["herdr.split=auto"])):
            code, run = self.spawn_run(me, role)
            self.assertEqual(code, 0)
            self.assertEqual([a for a in run if a.startswith("herdr.split=")], want)
            self.assertNotIn("--no-parent", run)  # the parent stays the caller; for a handoff the app places the pane below it

    def test_the_new_terminal_carries_its_model_and_its_thinking_level_for_the_notes_of_the_core(self):
        for thinking, want in (("medium", {"agent.model=prov/m", "agent.thinking=medium"}), (None, {"agent.model=prov/m"})):
            with self.subTest(thinking=thinking):
                code, run = self.spawn_run(terminal("t1"), "worker", harness="pi", thinking=thinking)
                self.assertEqual(code, 0)
                self.assertEqual({a for a in run if a.startswith("agent.")}, want)

    def test_the_core_launch_keeps_the_terminal_and_starts_pi_through_pi_executable(self):
        code, run = self.spawn_run(terminal("t1"), "worker", harness="pi")
        self.assertEqual(code, 0)
        options, command = run[:run.index("--")], run[run.index("--") + 1:]
        self.assertIn("--keep", options)
        self.assertIn("--outlive-parent", options)
        self.assertIn("/opt/fake-bin/pi-launcher", command)

    def test_a_core_terminal_without_space_and_tab_labels_starts_nothing(self):
        for missing in ({"space": None}, {"tab": None}):
            with self.subTest(missing=missing):
                core = FakeCore()
                code, run = self.spawn_run(terminal("t1", **missing), "worker", core=core)
                self.assertEqual(code, 2)
                self.assertIsNone(run)


class PanesList(CoreCase):
    def test_the_list_holds_only_the_live_local_terminals_of_the_callers_space(self):
        core = FakeCore(terminal("t1"), terminal("t2", tab="tb2"), terminal("t3", space="sp2"),
                        terminal("t4", state="finished"), terminal("far/t5"), list_all=True)
        code, out = self.run_main(panes, core, core.terminals["t1"], ["panes.py"])
        self.assertEqual(code, 0)
        shown = {line.split("\t")[0].split()[0] for line in out.splitlines()[1:]}
        self.assertEqual(shown, {"t1", "t2"})


class FirstUse(CoreCase):
    def test_init_claims_coordinator_only_when_the_space_has_none(self):
        core = FakeCore(terminal("t1", where="proj / 2"), terminal("t2", where="proj / 2"))
        code, first = self.run_main(init, core, core.terminals["t1"], ["init.py"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(first)["claimed"])
        self.assertEqual(_common.read_record("t1")["role"], "coordinator")
        code, second = self.run_main(init, core, core.terminals["t2"], ["init.py"])
        self.assertEqual(code, 0)
        self.assertEqual((json.loads(second)["role"], json.loads(second)["claimed"]), (None, False))
        self.assertIsNone(_common.read_record("t2"))

    def test_init_claims_nothing_when_hc_get_of_the_coordinator_times_out(self):
        core = FakeCore(terminal("t1", where="proj / 2"), terminal("t2", role="coordinator"), timeout_get={"t2"})
        code, out = self.run_main(init, core, core.terminals["t1"], ["init.py"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIsNone(_common.read_record("t1"))
        self.assertEqual(core.did("label"), [])


    def test_the_first_run_in_the_first_tab_claims_coordinator_also_beside_a_coordinator(self):
        core = FakeCore(terminal("t1", where="proj / 1"), terminal("t2", role="coordinator"))
        code, out = self.run_main(init, core, core.terminals["t1"], ["init.py"])
        self.assertEqual(code, 0)
        self.assertEqual((json.loads(out)["role"], json.loads(out)["claimed"]), ("coordinator", True))
        self.assertEqual(_common.read_record("t1")["role"], "coordinator")
        self.assertIn(("label", "t1", "skill.role=coordinator"), core.did("label"))

    def test_a_task_role_label_or_name_in_the_first_tab_is_never_claimed(self):
        for me in (terminal("t1", role="worker"), terminal("t1", name="proj-reviewer-2"),
                   terminal("t1", role=_common.RETIRED_ROLE), terminal("t1", where="proj / 2", role=_common.RETIRED_ROLE)):
            with self.subTest(me=(me["name"] or me["labels"].get("skill.role"), me["labels"].get("where"))):
                core = FakeCore(me)
                retired = _common.is_retired(me)
                code, out = self.run_main(init, core, core.terminals["t1"], ["init.py"])
                self.assertNotIn(("label", "t1", "skill.role=coordinator"), core.did("label"))
                if retired:
                    self.assertEqual(code, 1)
                    self.assertTrue(_common.is_retired(me))
                    continue
                self.assertEqual(code, 0)
                result = json.loads(out)
                self.assertFalse(result["claimed"])
                self.assertNotEqual(result["role"], "coordinator")


class StartupQuestion(CoreCase):
    """Exit 4 on herdr-core: no ready status, and stderr ends with the screen of the new terminal."""
    QUESTION = "Do you trust the files in this folder?"

    def run_blocked(self, core):
        argv = ["spawn.py", "--harness", "claude", "--role", "worker", "--model", "prov/m", "--cwd", self.home]
        err = io.StringIO()
        with mock.patch.multiple(spawn, app_wait=lambda a, s, **kw: "blocked", system_prompt=lambda r, cfg=None: "prompt"), \
                mock.patch.object(spawn, "herdr"):
            code, out = self.run_main(spawn, core, terminal("t1"), argv, err)
        self.assertEqual(code, spawn.EXIT["startup_question"])
        self.assertEqual(json.loads(out)["status"], "blocked")
        return err.getvalue()

    @full_edition
    def test_stderr_ends_with_the_screen_of_the_new_terminal(self):
        core = FakeCore(terminal("t1"))
        plain = core.__call__
        core_call = lambda *a, timeout=None: (0, None, self.QUESTION) if a[0] == "read" else plain(*a, timeout=timeout)
        err = self.run_blocked(core_call)
        self.assertTrue(err.rstrip().endswith(self.QUESTION))
        self.assertLess(err.index("startup question"), err.index(self.QUESTION))

    @full_edition
    def test_a_failed_screen_read_keeps_exit_4_and_names_the_read_command(self):
        core = FakeCore(terminal("t1"))
        plain = core.__call__
        core_call = lambda *a, timeout=None: (124, None, "timeout") if a[0] == "read" else plain(*a, timeout=timeout)
        err = self.run_blocked(core_call)
        self.assertIn("hc read t99", err[-2000:])


class Records(CoreCase):
    def test_a_record_older_than_its_terminal_is_ignored(self):
        t = terminal("t1", age=10)
        _common.write_record("t1", {"pane_id": "t1", "role": "reviewer", "backend": "herdr-core",
                                    "created_at_epoch": time.time() - 3600})
        self.assertIsNone(_common.core_record(t))
        self.assertIsNone(_common.core_role(t))
        _common.write_record("t1", {"pane_id": "t1", "role": "reviewer", "backend": "herdr-core",
                                    "created_at_epoch": time.time()})
        self.assertEqual(_common.core_role(t), "reviewer")


if __name__ == "__main__":
    unittest.main()
