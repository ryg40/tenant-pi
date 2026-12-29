"""spawn.py, init.py and panes.py on herdr-core: role tabs, the first coordinator of a space, the pane list.

A fake `hc` in the process keeps the terminals; no herdr-core is needed. The backend is a fixed "core" result.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import importlib.util
import io
import itertools
import json
import os
import subprocess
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
from caught_stderr import catch_stderr  # noqa: E402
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


def listed_row(t):
    """The row of `hc ls --json` for a terminal: `short` of the core."""
    status = t.get("status") or {}
    row = {"address": t["address"], "name": t.get("name"), "agent": status.get("app") or "bash", "status": status.get("state"),
           "state": t["state"], "turn": t.get("turn", 0), "cwd": t.get("cwd"), "where": t["labels"].get("where"),
           "parent": t.get("parent")}
    return {k: v for k, v in row.items() if v is not None}


class FakeCore:
    """The terminals of a fake herdr-core and a log of each call."""

    def __init__(self, *terminals, list_all=False, timeout_get=()):
        self.terminals = {t["address"]: t for t in terminals}
        self.calls = []
        self.list_all = list_all  # `hc ls` also lists the terminals that are not live
        self.timeout_get = set(timeout_get)  # `hc get` of these addresses times out
        self.tab_names = None  # the tabs of a running Herdr app: {tab ID: name}
        self.renames = []

    def app(self, *args, timeout=None):
        if self.tab_names is None:
            return 127, None, "herdr-app not found in PATH"
        if args == ("ls",):
            held = lambda tab: [{"terminal": a} for a, t in self.terminals.items() if t["labels"].get("herdr.tab") == tab]
            tabs = [{"id": k, "name": v, "terminals": held(k)} for k, v in self.tab_names.items()]
            return 0, {"spaces": [{"id": "sp1", "tabs": tabs}]}, ""
        self.renames.append(args)
        return 0, {}, ""

    def __call__(self, *args, timeout=None):
        self.calls.append(args)
        if args[0] == "ls":
            want = [args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "--label"]
            # The nine fields of a real row, with no label and no creation time. A row leaves out an empty field.
            shown = [listed_row(t) for t in self.terminals.values()
                     if (self.list_all or t["state"] == "live") and all(t["labels"].get(k) == v for k, v in want)]
            return 0, {"terminals": shown}, ""
        if args[0] == "get":
            if args[1] in self.timeout_get:
                return 124, None, "timeout"
            t = self.terminals.get(args[1])
            return (0, json.loads(json.dumps(t)), "") if t else (3, {"error": {"kind": "not_found"}}, "no terminal")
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

    @contextlib.contextmanager
    def own_state(self, **case):
        """A subtest with a state folder of its own: a record of one case never decides another one."""
        with self.subTest(**case), tempfile.TemporaryDirectory(dir=self.home) as state, \
                mock.patch.object(_common, "STATE_DIR", state):
            yield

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
                mock.patch.object(_common, "detect_backend", lambda pid=None: found), \
                mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), \
                catch_stderr(err or io.StringIO()):
            app = getattr(core, "app", FakeCore().app)  # never the app of this computer
            with mock.patch.object(module, "hc", core) if hasattr(module, "hc") else contextlib.nullcontext(), \
                    mock.patch.object(_common, "app", app), \
                    mock.patch.object(module, "app", app) if hasattr(module, "app") else contextlib.nullcontext():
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

    def answered(self, core, answer):
        """`core`, on which `answer(args, value)` can replace the JSON of a call."""
        def hc(*args, timeout=None):
            code, data, raw = core(*args, timeout=timeout)
            return code, answer(args, data), raw
        hc.terminals, hc.did, hc.app = core.terminals, core.did, core.app
        return hc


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
                    code, _ = self.spawn_run(me, "reviewer", harness="pi", core=core, extra=extra, owner_word=word)
                    self.assertEqual(code, 0)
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


    def test_a_run_in_the_first_tab_claims_nothing_beside_a_live_coordinator(self):
        label_only = terminal("t2", role="coordinator")
        by_record = terminal("t2", where="proj / coordinator")
        for case, other in (("label", label_only), ("record", by_record)):
            with self.own_state(case=case):
                core, err = FakeCore(terminal("t1", where="proj / coordinator"), other), io.StringIO()
                if case == "record":
                    _common.write_record("t2", _common.core_coordinator_record(other, "sp1"))
                code, out = self.run_main(init, core, core.terminals["t1"], ["init.py"], err)
                self.assertEqual(code, 0)
                self.assertEqual((json.loads(out)["role"], json.loads(out)["claimed"]), (None, False))
                self.assertIsNone(_common.read_record("t1"))
                self.assertEqual(core.did("label"), [])
                self.assertEqual((err.getvalue().count("\n"), "t2" in err.getvalue()), (1, True))
        for bad in ({}, {"terminals": []}, {"terminals": [{"address": "t2"}]}):  # no list with this terminal
            with self.own_state(answer=bad):
                core = self.answered(FakeCore(terminal("t1", where="proj / 1"), label_only),
                                     lambda args, data: bad if args[0] == "ls" else data)
                self.assertEqual(self.run_main(init, core, core.terminals["t1"], ["init.py"])[0], 1)
                self.assertIsNone(_common.read_record("t1"))

    def test_a_run_in_the_first_tab_takes_over_an_ended_coordinator_beside_a_shell_and_repeats(self):
        core = FakeCore(terminal("t1", where="proj / 1"), terminal("t2", role="coordinator", state="finished"),
                        terminal("t3", where="proj / 1"), list_all=True)
        code, out = self.run_main(init, core, core.terminals["t1"], ["init.py"])
        self.assertEqual((code, json.loads(out)["role"], json.loads(out)["claimed"]), (0, "coordinator", True))
        self.assertEqual(_common.read_record("t1")["role"], "coordinator")
        self.assertIn(("label", "t1", "skill.role=coordinator"), core.did("label"))
        core.terminals["t4"] = terminal("t4", role="coordinator")  # also a handoff successor beside its predecessor
        code, out = self.run_main(init, core, core.terminals["t1"], ["init.py"])
        self.assertEqual((code, json.loads(out)["role"], json.loads(out)["claimed"]), (0, "coordinator", False))

    def test_a_task_role_label_or_name_in_the_first_tab_is_never_claimed(self):
        for me in (terminal("t1", role="worker"), terminal("t1", name="proj-reviewer-2"),
                   terminal("t1", role=_common.RETIRED_ROLE), terminal("t1", where="proj / 2", role=_common.RETIRED_ROLE)):
            with self.own_state(me=(me["name"] or me["labels"].get("skill.role"), me["labels"].get("where"))):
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


RENAME = ("do", "tab.rename", "--id", "tb1", "--name", "coordinator")


class SessionStart(CoreCase):
    """init.py --session-start, which the start hooks of the harnesses call."""

    def start(self, core, me="t1"):
        err = io.StringIO()
        found = json.loads(json.dumps(core.terminals[me]))
        code, out = self.run_main(init, core, found, ["init.py", "--session-start", "1"], err)
        self.assertEqual((code, out, err.getvalue()), (0, "", ""))
        return core.did("label")

    def test_the_first_tab_gets_the_record_the_label_and_the_tab_name_one_time(self):
        core = FakeCore(terminal("t1"), terminal("t2", space="sp2", role="coordinator"), terminal("t3", role="worker"))
        core.tab_names = {"tb1": "1", "tb2": "2"}
        self.assertEqual(self.start(core), [("label", "t1", "skill.role=coordinator")])
        record = _common.read_record("t1")
        self.assertEqual((record["role"], record["workspace_id"]), ("coordinator", "sp1"))
        self.assertEqual(core.renames, [RENAME])
        core.terminals["t1"]["labels"]["where"], core.tab_names["tb1"] = "proj / coordinator", "coordinator"
        self.assertEqual(len(self.start(core)), 1)
        self.assertEqual(_common.read_record("t1"), record)
        self.assertEqual(core.renames, [RENAME])

    def test_no_claim_for_another_pane_or_beside_a_live_coordinator(self):
        prompt = ["claude", "--append-system-prompt-file", "/state/herdr-skill/prompts/proj-worker-4.md"]
        cases = {
            "second coordinator": (terminal("t1"), terminal("t2", role="coordinator", where="proj / 2")),
            "unread terminal": (terminal("t1"), terminal("t9")),
            "other tab": (terminal("t1", where="proj / 2"),),
            "task role": (terminal("t1", role="worker"),),
            "role name": (terminal("t1", name="proj-reviewer-2"),),
            "role name with a letter": (terminal("t1", name="proj-worker-a"),),
            "retired": (terminal("t1", role=_common.RETIRED_ROLE),),
            "task prompt": (dict(terminal("t1"), foreground={"argv": prompt}),),
            "task prompt in a shell": (dict(terminal("t1"), argv=["sh", "-ic", " ".join(prompt)]),),
            "no pane of the app": (terminal("t1", space=None, tab=None),),
        }
        for case, terminals in cases.items():
            with self.own_state(case=case):
                core = FakeCore(*terminals, timeout_get={"t9"})
                core.tab_names = {"tb1": "1"}
                self.assertEqual(self.start(core), [])
                self.assertIsNone(_common.read_record("t1"))
                self.assertEqual(core.renames, [])

    def test_a_coordinator_that_ended_does_not_stop_the_claim(self):
        core = FakeCore(terminal("t1"), terminal("t2", role="coordinator", state="finished"), list_all=True)
        self.assertEqual(len(self.start(core)), 1)

    def changed_by(self, call, change, count=1):
        """A core on which `change(core)` happens at the end of the call number `count` that starts with `call`: its
        answer shows the state before the change."""
        core = FakeCore(terminal("t1"), terminal("t2", role="worker"))
        core.tab_names = {"tb1": "1"}
        seen = []

        def hc(*args, timeout=None):
            answer = core(*args, timeout=timeout)
            if args[:len(call)] == call:
                seen.append(args)
                if len(seen) == count:
                    change(core)
            return answer
        hc.terminals, hc.did, hc.app, hc.core = core.terminals, core.did, core.app, core
        return hc

    def test_a_change_of_the_caller_during_the_scan_or_the_last_list_stops_the_claim(self):
        def labels(**new):
            return lambda core: core.terminals["t1"]["labels"].update({k.replace("_", "."): v for k, v in new.items()})
        prompt = {"argv": ["pi", "/state/prompts/proj-scout-1.md"]}
        cases = {
            "task role": labels(skill_role="worker"),
            "retired": labels(skill_role=_common.RETIRED_ROLE),
            "handoff": labels(skill_handoff="0" * 32),
            "other space": labels(herdr_space="sp2"),
            "other tab": labels(where="proj / 2"),
            "task name": lambda core: core.terminals["t1"].update(name="proj-worker-a"),
            "task prompt": lambda core: core.terminals["t1"].update(foreground=prompt),
            "ended": lambda core: core.terminals["t1"].update(state="finished"),
            "gone": lambda core: core.terminals.pop("t1"),
        }
        # During the scan, and during the last list: only a read of the caller after that list shows the second.
        for (case, change), (call, count) in itertools.product(cases.items(), ((("get", "t2"), 1), (("ls",), 2))):
            with self.own_state(case=case, after=call):
                core = self.changed_by(call, change, count)
                me = json.loads(json.dumps(core.terminals["t1"]))
                self.assertEqual(self.run_main(init, core, me, ["init.py", "--session-start", "1"]), (0, ""))
                self.assertEqual((core.did("label"), core.core.renames), ([], []))
                self.assertIsNone(_common.read_record("t1"))

    def test_a_coordinator_record_that_does_not_fit_changes_nothing(self):
        cases = {  # the space of the record, more of the record, the terminal
            "other space": ("sp2", {}, terminal("t1")),
            "other space, with the label": ("sp2", {}, terminal("t1", role="coordinator")),
            "handoff": ("sp1", {"handoff_attempt": "0" * 32}, terminal("t1")),
            "task name": ("sp1", {}, terminal("t1", name="proj-worker-a")),
            "other tab": ("sp1", {}, terminal("t1", where="proj / 2")),
        }
        for case, (space, more, me) in cases.items():
            with self.own_state(case=case):
                record = dict(_common.core_coordinator_record(me, space), **more)
                _common.write_record("t1", record)
                core = FakeCore(me)
                core.tab_names = {"tb1": "1"}
                self.assertEqual(self.start(core), [])
                self.assertEqual((_common.read_record("t1"), core.renames), (record, []))

    def test_a_place_that_comes_late_still_gives_the_claim_and_no_place_gives_none(self):
        me = terminal("t1")
        del me["labels"]["where"]
        core = FakeCore(me)
        with mock.patch.object(init, "START_SECONDS", 1):
            self.assertEqual(self.start(core), [])
        self.assertIsNone(_common.read_record("t1"))
        late = self.changed_by(("get", "t1"), lambda core: core.terminals["t1"]["labels"].update(where="proj / 1"))
        del late.terminals["t1"]["labels"]["where"]
        found = json.loads(json.dumps(late.terminals["t1"]))
        self.assertEqual(self.run_main(init, late, found, ["init.py", "--session-start", "1"]), (0, ""))
        self.assertEqual(late.did("label"), [("label", "t1", "skill.role=coordinator")])

    def test_an_answer_of_another_form_is_no_empty_space(self):
        first = {"address": "t1", "state": "live"}
        # A worker stops no claim, so only the missing field does.
        without = lambda key: {k: v for k, v in terminal("t2", role="worker").items() if k != key}
        cases = {  # the answer of `hc ls`, or of `hc get` of the other terminal
            "no list": ("ls", {}), "null": ("ls", {"terminals": None}), "empty": ("ls", {"terminals": []}),
            "no object": ("ls", []), "rows of another form": ("ls", {"terminals": [first, {"id": "t2"}]}),
            "without the caller": ("ls", {"terminals": [{"address": "t3", "state": "live"}]}),
            "a terminal of another form": ("get", {}), "no labels": ("get", without("labels")),
            "no creation time": ("get", without("created_ms")),
        }
        for case, (call, bad) in cases.items():
            with self.own_state(case=case):
                core = self.answered(FakeCore(terminal("t1"), terminal("t2", role="worker")),
                                     lambda args, data: bad if args[0] == call and args[1] != "t1" else data)
                self.assertEqual(self.start(core), [])
                self.assertIsNone(_common.read_record("t1"))

    def test_a_list_that_changes_after_the_scan_stops_the_claim(self):
        def successor(core):
            core.terminals["t3"] = terminal("t3", role="coordinator")
            core.terminals["t2"]["labels"]["skill.role"] = _common.RETIRED_ROLE

        def by_hand(core):
            _common.write_record("t2", _common.core_coordinator_record(core.terminals["t2"], "sp1"))

        def label_alone(core):  # role_set.py sets the label first; t2 can have the record of its old role
            core.terminals["t2"]["labels"]["skill.role"] = "coordinator"

        def label_beside_a_record(core):
            by_hand(core)
            _common.write_record("t2", dict(_common.read_record("t2"), role="worker"))
            label_alone(core)
        for case, change in {"new terminal": successor, "claim by hand": by_hand, "label": label_alone,
                             "label beside a task record": label_beside_a_record}.items():
            for call in (("ls",), ("get", "t2")):
                with self.own_state(case=case, after=call):
                    core = self.changed_by(call, change)
                    self.assertEqual(self.start(core), [])
                    self.assertIsNone(_common.read_record("t1"))

    def test_a_second_start_during_a_claim_waits_and_does_not_claim(self):
        def second(core):
            with mock.patch.object(init, "START_SECONDS", 1):
                self.assertEqual(self.start(core, "t3"), [])
        core = self.changed_by(("get", "t2"), second)
        core.terminals["t3"] = terminal("t3")
        self.assertEqual(self.start(core), [("label", "t1", "skill.role=coordinator")])

    def test_a_run_by_hand_and_a_session_start_at_the_same_moment_give_one_role(self):
        core, write = FakeCore(terminal("t1"), terminal("t3")), _common.write_record

        def late(address, record):  # the other start runs whole, directly before the write of the run by hand
            if address == "t1":
                with mock.patch.object(init, "START_SECONDS", 1):
                    self.start(core, "t3")
            write(address, record)
        me = json.loads(json.dumps(core.terminals["t1"]))
        with mock.patch.object(init, "write_record", late):
            self.assertEqual(self.run_main(init, core, me, ["init.py"])[0], 0)
        self.assertEqual(core.did("label"), [("label", "t1", "skill.role=coordinator")])
        self.assertIsNone(_common.read_record("t3"))

    def test_a_run_by_hand_claims_nothing_when_its_terminal_changes_before_the_write(self):
        def labels(**new):
            return lambda core: core.terminals["t1"]["labels"].update({k.replace("_", "."): v for k, v in new.items()})
        cases = {
            "task role": labels(skill_role="worker"), "role of another program": labels(skill_role="observer"),
            "handoff": labels(skill_handoff="0" * 32), "other space": labels(herdr_space="sp2"),
            "other tab": labels(herdr_tab="tb9"), "other generation": lambda core: core.terminals["t1"].update(created_ms=1),
        }
        for case, change in cases.items():
            with self.own_state(case=case):
                core, err = self.changed_by(("ls",), change, 2), io.StringIO()
                me = json.loads(json.dumps(core.terminals["t1"]))
                code, out = self.run_main(init, core, me, ["init.py"], err)
                self.assertEqual((code, json.loads(out)["role"], json.loads(out)["claimed"]), (0, None, False))
                self.assertEqual((core.did("label"), core.core.renames), ([], []))
                self.assertIsNone(_common.read_record("t1"))
                self.assertIn("claimed nothing", err.getvalue())

    def test_a_held_lock_stops_only_a_start_in_the_same_space(self):
        core = FakeCore(terminal("t1"), terminal("t2", space="sp2"))
        with _common.locked_file(_common.ledger_dir("sp1"), "coordinator-claim.lock", "lock", 0), \
                mock.patch.object(init, "START_SECONDS", 1):
            self.assertEqual(self.start(core), [])
            self.assertEqual(self.start(core, "t2"), [("label", "t2", "skill.role=coordinator")])

    def test_a_failed_label_comes_at_the_next_start(self):
        core = FakeCore(terminal("t1"))
        broken = lambda *a, timeout=None: (124, None, "timeout") if a[0] == "label" else core(*a, timeout=timeout)
        code, out = self.run_main(init, broken, core.terminals["t1"], ["init.py", "--session-start", "1"])
        self.assertEqual((code, out), (0, ""))
        record = _common.read_record("t1")
        self.assertEqual(self.start(core), [("label", "t1", "skill.role=coordinator")])
        self.assertEqual(_common.read_record("t1"), record)


class SessionStartProcess(unittest.TestCase):
    """The real script with a stand-in for herdr-core on files."""

    def machine(self, core):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-start-test-")
        self.addCleanup(tmp.cleanup)
        for name, text in (("herdr-core", core), ("herdr-app", "#!/bin/sh\nexit 1\n")):
            with open(os.path.join(tmp.name, name), "w") as f:
                f.write(text)
            os.chmod(os.path.join(tmp.name, name), 0o700)
        return tmp.name

    def start(self, folder, address):
        env = {k: v for k, v in os.environ.items() if k not in ("HERDR_ENV", "HERDR_PANE_ID")}
        env.update(PATH=folder + os.pathsep + env["PATH"], HOME=folder, HC_TERMINAL_ID=address,
                   HERDR_SKILL_STATE_DIR=os.path.join(folder, "state"))
        return subprocess.Popen([sys.executable, os.path.join(SKILL, "scripts", "init.py"), "--session-start", str(os.getpid())],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def test_the_time_limit_ends_the_script_with_exit_0_and_ends_its_child(self):
        folder = self.machine('#!/bin/sh\necho $$ > "${0%/*}/pid"\nexec sleep 60\n')
        run = self.start(folder, "t1")
        self.assertEqual((run.communicate(timeout=30)[0], run.returncode), (b"", 0))
        with open(os.path.join(folder, "pid")) as f, self.assertRaises(ProcessLookupError):
            os.kill(int(f.read()), 0)


class TabName(CoreCase):
    def test_a_coordinator_names_only_the_first_tab_that_shows_its_place(self):
        cases = [  # the label `where`, the tabs of the app, the role before, the renames
            ("proj / 1", {"tb1": "1"}, None, [RENAME]),
            ("proj / 1", {"tb1": "1"}, "coordinator", [RENAME]),
            ("proj / 1", {"tb1": "1"}, "worker", []),
            ("proj / 1", {"tb1": "plans"}, "coordinator", []),  # the label is old
            ("proj / plans", {"tb1": "plans"}, "coordinator", []),
            ("proj / 42", {"tb1": "42"}, "coordinator", []),  # a name that somebody gave
            ("proj / 1", {"tb2": "plans", "tb1": "1"}, "coordinator", []),
            ("proj / 1", {"tb2": "1"}, None, []),  # an app that does not show this tab
            ("proj / 1", None, None, []),
        ]
        for where, tabs, role, want in cases:
            with self.subTest(where=where, tabs=tabs, role=role):
                core = FakeCore(terminal("t1", where=where, role=role))
                core.tab_names = tabs
                if role == "coordinator":
                    _common.write_record("t1", _common.core_coordinator_record(core.terminals["t1"], "sp1"))
                code, _ = self.run_main(init, core, core.terminals["t1"], ["init.py"])
                self.assertEqual((code, core.renames), (0, want))
                if os.path.exists(_common.record_path("t1")):
                    os.remove(_common.record_path("t1"))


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
        core_call = lambda *a, timeout=None: (0, {"text": self.QUESTION}, "") if a[0] == "read" else plain(*a, timeout=timeout)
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


@full_edition
class FolderTrust(CoreCase):
    """A claude pane in a folder that Claude Code does not trust would stop at a question: it must not start."""

    def setUp(self):
        super().setUp()
        self.main, self.tree = os.path.join(self.home, "main"), os.path.join(self.home, "tree")
        for args in (["init", "-q", self.main],
                     ["-C", self.main, "-c", "user.name=t", "-c", "user.email=t", "commit", "-q", "--allow-empty", "-m", "x"],
                     ["-C", self.main, "worktree", "add", "-q", self.tree]):
            subprocess.run(["git", *args], check=True, capture_output=True,
                           env=dict(os.environ, HOME=self.home, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"))

    def spawn(self, cwd, config, *extra):
        """(the exit code, stderr, whether a pane started) of one start with this text as ~/.claude.json."""
        with open(os.path.join(self.home, ".claude.json"), "w") as f:
            f.write(config if isinstance(config, str) else json.dumps(config))
        core, err = FakeCore(terminal("t1")), io.StringIO()
        with mock.patch.multiple(spawn, app_wait=lambda a, s, **kw: "idle", system_prompt=lambda r, cfg=None: "prompt"), \
                mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR="", CLAUDE_CODE_SANDBOXED="", XDG_STATE_HOME=""), \
                mock.patch.object(spawn, "herdr"), \
                mock.patch.object(spawn.shutil, "which", side_effect=lambda name: f"/fixture/{name}"):
            code, _ = self.run_main(spawn, core, terminal("t1"), ["spawn.py", "--harness", "claude", "--role", "worker",
                                                                  "--model", "m", "--cwd", cwd, *extra], err)
        return code, err.getvalue(), bool(core.did("run"))

    def trusting(self, *folders):
        return {"projects": {os.path.realpath(path): {"hasTrustDialogAccepted": True} for path in folders}}

    def test_a_folder_without_trust_starts_nothing_and_the_message_names_it(self):
        # The trust of the folder above does not cover a repository below it.
        for extra in ((), ("--dry-run",)):
            with self.subTest(extra=extra):
                code, err, started = self.spawn(self.tree, self.trusting(self.home), *extra)
                self.assertEqual((code, started), (spawn.EXIT["invalid"], False))
                self.assertIn(os.path.realpath(self.tree), err)

    def test_a_worktree_of_a_trusted_main_checkout_starts(self):
        self.assertEqual(self.spawn(self.tree, self.trusting(self.main))[::2], (0, True))

    def test_a_configuration_that_cannot_be_read_starts_as_before(self):
        for config in ("", "{", "[]", "{}", {"projects": []}):
            with self.subTest(config=config):
                self.assertEqual(self.spawn(self.tree, config)[::2], (0, True))

    def test_a_trust_that_only_the_slot_copy_has_counts_for_that_account(self):
        store = os.path.join(self.home, ".local", "state", "claude-accounts")
        os.makedirs(os.path.join(store, "2"))
        for path, data in (("state.json", {"active": "1"}), ("2/.claude.json", self.trusting(self.main))):
            with open(os.path.join(store, path), "w") as f:
                json.dump(data, f)
        for account, started in (("2", True), ("1", False)):
            with self.subTest(account=account):
                self.assertEqual(self.spawn(self.tree, self.trusting(), "--account", account)[2], started)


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
