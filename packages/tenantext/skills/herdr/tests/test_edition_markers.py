"""The core edition: a copy of the skill without the marker files harness_claude.py and harness_agy.py.

spawn.py starts no claude or agy pane, role_set.py takes no claude/* label and gives no handoff command for a live
Claude Code coordinator. The test runs in each edition: it removes the markers from its own copy.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

SKILL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
MARKERS = ("harness_claude.py", "harness_agy.py")
# The `hc` subcommands that change a terminal, its labels or its input (as MUTATING_VERBS of test_role_set.py).
MUTATING_VERBS = frozenset({"send", "run", "kill", "label", "rm", "rename", "close", "write", "type"})


class CoreEditionMarkers(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.skill = os.path.join(folder.name, "herdr")
        shutil.copytree(SKILL, self.skill, ignore=shutil.ignore_patterns("tests", "__pycache__", *MARKERS))
        self.home = os.path.join(folder.name, "home")
        os.mkdir(self.home)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("HERDR_", "HC_"))}
        self.env["HOME"] = self.home

    def run_script(self, *args):
        return subprocess.run([sys.executable, "-B", *args], env=self.env, cwd=self.home, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)

    def test_spawn_refuses_a_harness_without_its_marker(self):
        for harness in ("claude", "agy"):
            with self.subTest(harness=harness):
                done = self.run_script(os.path.join(self.skill, "scripts/spawn.py"), "--harness", harness,
                                       "--role", "worker", "--dry-run")
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn(harness, done.stderr)
                self.assertEqual(done.stdout, "")

    def test_delegate_refuses_a_harness_and_an_account_without_its_marker(self):
        task = os.path.join(self.home, "task.md")
        with open(task, "w", encoding="utf-8") as f:
            f.write("# Task\n")
        result = os.path.join(self.home, "result.md")
        # The refusal names the refused input.
        for case, args, word in (("claude", ("--harness", "claude"), "claude"), ("agy", ("--harness", "agy"), "agy"),
                                 ("account", ("--harness", "pi", "--account", "2"), "--account")):
            with self.subTest(case=case):
                done = self.run_script(os.path.join(self.skill, "scripts/delegate.py"), *args, "--role", "worker",
                                       "--task", task, "--result", result)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn(word, done.stderr)
                self.assertFalse(os.path.exists(result))

    def test_role_set_refuses_a_label_and_a_handoff_without_the_marker(self):
        for label in ("claude/opus", "agy/neon"):
            with self.subTest(label=label):
                payload = {"version": 1, "space": "sp-demo", "roles": {"worker": {"model": label, "thinking": "high"}}}
                done = self.run_script(os.path.join(self.skill, "scripts/role_set.py"), "--set", json.dumps(payload),
                                       "--dry-run")
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn(label, json.loads(done.stdout)["error"])
        # The handoff preview: a live Claude Code coordinator cannot hand off here, as in the staging of handoff_plan.
        # Only the validation error of the helper counts as the refusal; another exception ends the probe. The Pi
        # command has the plain prefix and the Pi launch of the choice as its target.
        probe = ("import json, sys; sys.path.insert(0, sys.argv[1]); import role_set\n"
                 "spec = {'model': 'codex/sol', 'thinking': 'high'}\n"
                 "try:\n    role_set.handoff_command('claude', spec)\n    refused = False\n"
                 "except role_set._ValidationError:\n    refused = True\n"
                 "print(json.dumps({'pi': role_set.handoff_command('pi', spec).split(), 'claude_refused': refused,\n"
                 "                  'prefix': role_set.PLAIN_HANDOFF_PREFIX,\n"
                 "                  'launch': role_set.map_label(spec['model'], spec['thinking'])}))\n")
        done = self.run_script("-c", probe, os.path.join(self.skill, "scripts"))
        self.assertEqual(done.returncode, 0, done.stderr)
        result = json.loads(done.stdout)
        self.assertEqual(result["pi"], [result["prefix"], *result["launch"]])
        self.assertEqual(result["launch"][0], "pi")
        self.assertTrue(result["claude_refused"])

    def test_role_set_leaves_a_coordinator_of_another_harness_alone(self):
        # Defect: a Pi role set of the core selected a live Claude Code or agy coordinator, read its transcript, planned
        # a role models notice for it, and --coordinator flagged it and wrote its record. The token count of such a
        # pane read the sessions file of its Claude Code process (core_info) before the harness check, also when only
        # its pane record names the harness claude.
        probe = textwrap.dedent("""\
            import json, sys, tempfile, time
            from unittest import mock
            sys.path.insert(0, sys.argv[1])
            import role_set

            def term(addr, tab, app, role=None, fg="bash", age=60):
                labels = {"herdr.space": "sp-demo", "herdr.tab": tab, "where": "demo / 1",
                          **({"skill.role": role} if role else {})}
                return {"address": addr, "state": "live", "pid": 4242, "created_ms": (time.time() - age) * 1000,
                        "labels": labels, "foreground": {"pid": 4242, "name": fg},
                        "status": {"app": app, "state": "idle"} if app else {}}

            # Each reader of the data of an agent records its call: the sessions file of a Claude Code process, the
            # transcript lookup, and the presence lock of agy.
            reads = []
            def reader(name, value):
                return lambda *args, **kwargs: reads.append(name) or value
            mock.patch.object(role_set._common, "claude_core_session",
                              side_effect=reader("claude session", None)).start()
            mock.patch.object(role_set.ask, "core_transcript", side_effect=reader("transcript", (None,) * 3)).start()
            mock.patch.object(role_set, "agy_transcript", side_effect=reader("agy lock", None)).start()
            # A pane with no status app whose valid pane record names the harness claude (the record of core_info).
            mock.patch.object(role_set._common, "STATE_DIR", tempfile.mkdtemp()).start()
            recorded = term("t39", "tb-coord", None, role="coordinator", fg="claude")
            role_set._common.write_record("t39", {"backend": "herdr-core", "harness": "claude", "role": "coordinator",
                                                  "created_ms": recorded["created_ms"]})
            worker = term("t12", role_set.core_role_tab({"herdr.space": "sp-demo"}, "worker"), None)
            out = {"recorded": role_set.coordinator_context(recorded, time.monotonic() + 30)}
            for app, fg in (("claude-code", "claude"), ("antigravity", "agy")):
                foreign = term("t33", "tb-coord", app, role="coordinator", fg=fg)
                fallback = term("t34", "tb-coord", app, fg=fg)
                _, roles = role_set.validate_payload(json.dumps({"version": 1, "space": "sp-demo", "roles": {
                    "worker": {"model": "codex/sol", "thinking": "high"}}}))
                plan = role_set.plan_space([foreign, worker], roles, time.monotonic() + 30, space="sp-demo")
                out[app] = {"explicit": role_set.find_coordinator([foreign]),
                            "fallback": role_set.find_coordinator([fallback], fallback=True),
                            "context": role_set.coordinator_context(foreign, time.monotonic() + 30),
                            "plan": plan["coordinator"], "notice": role_set.plan_notice(plan, roles)}
                try:
                    role_set.plan_coordinator([term("t35", "tb-main", "pi", fg="pi", age=120),
                                               term("t36", "tb-main", app, fg=fg)], "sp-demo", "tb-main")
                    out[app]["newest"] = "chosen"
                except role_set._ValidationError:
                    out[app]["newest"] = "refused"
                chosen, _, clear = role_set.plan_coordinator([term("t37", "tb-main", "pi", fg="pi"), foreign],
                                                             "sp-demo", "tb-main")
                out[app]["cleared"] = [t["address"] for t, _, _ in clear]
            bolt = term("t38", "tb-coord", "pi-bolt", role="coordinator", fg="pi")
            out["pi-bolt"] = (role_set.find_coordinator([bolt]) or {}).get("address")
            out["reads"] = list(reads)
            # The readers are the ones that the token count of a Pi coordinator calls.
            role_set.coordinator_context(bolt, time.monotonic() + 30)
            out["pi reads"] = reads[len(out["reads"]):]
            print(json.dumps(out))
            """)
        self.env["HERDR_SKILL_STATE_DIR"] = os.path.join(self.home, "state")
        done = self.run_script("-c", probe, os.path.join(self.skill, "scripts"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        result = json.loads(done.stdout)
        for app in ("claude-code", "antigravity"):
            with self.subTest(app=app):
                self.assertEqual(result[app], {"explicit": None, "fallback": None, "context": [None, None],
                                               "plan": None, "notice": None, "newest": "refused", "cleared": []})
        self.assertEqual(result["pi-bolt"], "t38")
        self.assertEqual(result["recorded"], [None, None])
        self.assertEqual(result["reads"], [])
        self.assertEqual(result["pi reads"], ["transcript"])
        # The explicit --coordinator of a tab whose newest agent is a Claude Code pane changes nothing.
        fake = os.path.join(self.home, "bin")
        os.mkdir(fake)
        calls = os.path.join(self.home, "hc-calls")
        listing = {"terminals": [{"address": "t36", "state": "live", "labels": {"herdr.space": "sp-demo",
                                  "herdr.tab": "tb-main"}}]}
        record = dict(listing["terminals"][0], pid=4242, created_ms=1, foreground={"pid": 4242, "name": "claude"},
                      status={"app": "claude-code", "state": "idle"})
        # role_set.py takes herdr-core, else hc: both names give the fake.
        with open(os.path.join(fake, "herdr-core"), "w", encoding="utf-8") as f:
            f.write(f"#!{sys.executable}\nimport json, sys\nopen({calls!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                    f"print(json.dumps({listing!r} if sys.argv[1] == 'ls' else {record!r}))\n")
        os.chmod(os.path.join(fake, "herdr-core"), 0o700)
        os.symlink(os.path.join(fake, "herdr-core"), os.path.join(fake, "hc"))
        self.env["PATH"] = fake + os.pathsep + self.env.get("PATH", "/usr/bin:/bin")
        done = self.run_script(os.path.join(self.skill, "scripts/role_set.py"), "--coordinator", "sp-demo", "tb-main")
        self.assertEqual((done.returncode, json.loads(done.stdout)["ok"]), (2, False), done.stdout + done.stderr)
        with open(calls, encoding="utf-8") as f:
            self.assertFalse({json.loads(line)[0] for line in f} & MUTATING_VERBS)
        self.assertFalse(os.path.exists(os.path.join(self.home, "state")))

    def test_role_set_gives_no_pi_pane_the_work_of_a_coordinator_of_another_harness(self):
        # Defect: the core left out a labelled Claude Code coordinator before the check for an explicit coordinator, so
        # a Pi pane beside it became the coordinator: an unlabelled one of the first tab, or an older labelled one.
        # Start read the transcript of that Pi pane, planned a handoff and a role models notice for it, the check
        # before the send passed after a Claude Code coordinator came, and the meter showed the count of that Pi
        # pane. And the check before the send passed a coordinator whose agent changed to Claude Code after the plan.
        probe = textwrap.dedent("""\
            import contextlib, io, json, sys, time
            from unittest import mock
            sys.path.insert(0, sys.argv[1])
            import role_set

            def term(addr, app, fg, role=None, age=60, **extra):
                labels = {"herdr.space": "sp-demo", "herdr.tab": "tb-main", "where": "demo / 1",
                          **({"skill.role": role} if role else {})}
                return {"address": addr, "state": "live", "pid": 4242, "created_ms": (time.time() - age) * 1000,
                        "labels": labels, "foreground": {"pid": 4242, "name": fg},
                        "status": {"app": app, "state": "idle"} if app else {"state": "idle"}, **extra}

            # Each Pi transcript holds 300000 tokens, above the handoff limit.
            reads = []
            def transcript(info, *args):
                reads.append(info.get("pane_id"))
                return "/sessions/demo.jsonl", None, None
            mock.patch.object(role_set.ask, "core_transcript", side_effect=transcript).start()
            mock.patch.object(role_set, "transcript_tokens", return_value=300000).start()
            _, roles = role_set.validate_payload(json.dumps({"version": 1, "space": "sp-demo", "roles": {
                "coordinator": {"model": "codex/astra", "thinking": "high"},
                "worker": {"model": "codex/sol", "thinking": "high"}}}))
            claude = term("t33", "claude-code", "claude", role="coordinator", age=30)
            fallback = term("t34", "pi", "pi", age=60)
            labelled = term("t35", "pi", "pi", role="coordinator", age=120)
            out = {}
            for case, terms in (("first tab", [claude, fallback]), ("older label", [labelled, claude])):
                reads.clear()
                plan = role_set.plan_space(terms, roles, time.monotonic() + 30, space="sp-demo")
                meter = io.StringIO()
                with mock.patch.object(role_set, "discover_all_terminals", return_value={"sp-demo": terms}), \\
                        contextlib.redirect_stdout(meter):
                    role_set.coordinator_tokens_all(time.monotonic() + 30)
                out[case] = {"coordinator": plan["coordinator"], "handoff": plan["do_handoff"],
                             "notice": role_set.plan_notice(plan, roles),
                             "command": role_set.answer_handoff_command(plan, roles),
                             "meter": json.loads(meter.getvalue())["spaces"], "reads": list(reads)}
            # A plan with the Pi pane as the sole fallback coordinator; a Claude Code coordinator comes before the send.
            plan = role_set.plan_space([fallback], roles, time.monotonic() + 30, space="sp-demo")
            out["alone"] = [plan["coordinator"]["address"], plan["do_handoff"]]
            out["send"] = {}
            for case, terms in (("same space", [fallback]), ("claude came", [claude, fallback])):
                with mock.patch.object(role_set, "discover_terminals", return_value=terms), \\
                        mock.patch.object(role_set, "bounded_core_get", return_value=("ok", fallback)):
                    out["send"][case] = role_set._recheck_coordinator_before_send(
                        "t34", "sp-demo", plan["coord_identity"], time.monotonic() + 30)[:2]
            # A labelled coordinator that `hc` gives only as a top-level agent: Pi at the plan, then the same agent or
            # another one.
            top = term("t36", None, "pi", role="coordinator", agent="pi")
            ident = role_set.plan_space([top], roles, time.monotonic() + 30, space="sp-demo")["coord_identity"]
            out["agent"] = {later: role_set.coordinator_verdict("ok", dict(top, agent=later), "sp-demo", ident, None)[0]
                            for later in ("pi", "pi-bolt", "claude-code")}
            print(json.dumps(out))
            """)
        self.env["HERDR_SKILL_STATE_DIR"] = os.path.join(self.home, "state")
        done = self.run_script("-c", probe, os.path.join(self.skill, "scripts"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        result = json.loads(done.stdout)
        for case in ("first tab", "older label"):
            with self.subTest(case=case):
                self.assertEqual(result[case], {"coordinator": None, "handoff": False, "notice": None, "command": None,
                                                "meter": {"sp-demo": None}, "reads": []})
        # Alone, the Pi pane is the coordinator and gets the handoff. As the sole fallback coordinator it still gets its
        # send; after the Claude Code coordinator came, it gets none.
        self.assertEqual(result["alone"], ["t34", True])
        self.assertEqual(result["send"], {"same space": [True, "idle"], "claude came": [False, "skip"]})
        # The same agent passes; another one, also of this edition, and one of a harness outside it get nothing.
        self.assertEqual(result["agent"], {"pi": True, "pi-bolt": False, "claude-code": False})


    def test_role_set_sends_no_notice_to_a_coordinator_that_lost_the_space_before_delivery(self):
        # Defect: a newer explicit coordinator of another harness came after the plan, and the notice still went to
        # the planned Pi terminal: the check before the send read the space again for a fallback target only.
        probe = textwrap.dedent("""\
            import json, sys, time
            from unittest import mock
            sys.path.insert(0, sys.argv[1])
            import role_set

            def term(addr, app, fg, role=None, age=60):
                labels = {"herdr.space": "sp-demo", "herdr.tab": "tb-main", "where": "demo / 1",
                          **({"skill.role": role} if role else {})}
                return {"address": addr, "state": "live", "pid": 4200, "created_ms": (time.time() - age) * 1000,
                        "labels": labels, "foreground": {"pid": 4200, "name": fg},
                        "status": {"app": app, "state": "idle"}}

            mock.patch.object(role_set.ask, "core_transcript", return_value=(None, None, None)).start()
            mock.patch.object(role_set, "_read_raw_record", return_value=None).start()
            for name in ("write_notice_record", "remove_notice_record", "log_skip", "emit"):
                mock.patch.object(role_set, name).start()
            _, roles = role_set.validate_payload(json.dumps({"version": 1, "space": "sp-demo", "roles": {
                "worker": {"model": "codex/sol", "thinking": "high"}}}))
            claude = term("t35", "claude-code", "claude", role="coordinator", age=30)
            out = {}
            for case, pi in (("explicit", term("t34", "pi", "pi", role="coordinator")), ("fallback", term("t34", "pi", "pi"))):
                plan = role_set.plan_space([pi], roles, time.monotonic() + 30, space="sp-demo")
                notice = role_set.plan_notice(plan, roles)
                out[case] = {}
                for later, terms in (("same space", [pi]), ("claude came", [pi, claude])):
                    # The background terminal does not start, so the synchronous send runs too.
                    with mock.patch.object(role_set, "discover_terminals", return_value=terms), \\
                            mock.patch.object(role_set, "bounded_core_get", return_value=("ok", pi)), \\
                            mock.patch.object(role_set, "start_notice_send", return_value=None) as child, \\
                            mock.patch.object(role_set, "run_hc_send", return_value=("ok", "")) as send:
                        role_set.send_role_models_notice("t34", notice, "sp-demo", plan["coord_identity"],
                                                         time.monotonic() + 30, 0)
                    out[case][later] = [c.args[0] for c in child.call_args_list + send.call_args_list]
            print(json.dumps(out))
            """)
        self.env["HERDR_SKILL_STATE_DIR"] = os.path.join(self.home, "state")
        done = self.run_script("-c", probe, os.path.join(self.skill, "scripts"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        result = json.loads(done.stdout)
        for case in ("explicit", "fallback"):
            with self.subTest(case=case):
                # The control reaches the background start and the send; after the Claude Code coordinator came,
                # the old Pi terminal gets neither.
                self.assertEqual(result[case], {"same space": ["t34", "t34"], "claude came": []})

if __name__ == "__main__":
    unittest.main()
