"""spawn.py starts no pane when neither the request nor models.json names a model. No Herdr server is needed.

Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import datetime
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from caught_stderr import catch_stderr  # noqa: E402
from harness_edition import full_edition  # noqa: E402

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
    @full_edition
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
                                contextlib.redirect_stdout(out), catch_stderr(err), \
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
                mock.patch.object(spawn._common, "_herdr1_candidate", lambda pid=None: (True, "valid", os.getpid())), \
                mock.patch.object(spawn._common, "hc", return_value=(0, stale, "")) as hc:
            self.assertIsNone(spawn.herdr_app_pane())
        # Only the read of the detection; no hc run or hc ls.
        self.assertEqual({c.args[0] for c in hc.call_args_list}, {"get"})

    @full_edition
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
                                        live_agents=lambda **kw: [], panes=lambda ws, **kw: [], herdr=herdr,
                                        place=lambda *args: ("w1:p9", "new tab", False),
                                        write_record=lambda *a: None, set_agent_meta=lambda p, r: False,
                                        system_prompt=lambda r, cfg=None: "prompt"), \
                    mock.patch.object(spawn._common, "herdr", read), mock.patch.object(spawn.time, "sleep"), \
                    mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), catch_stderr(err), \
                    self.assertRaises(SystemExit) as exc:
                spawn.main()
        self.assertEqual(exc.exception.code, spawn.EXIT["startup_question"])
        self.assertEqual(json.loads(out.getvalue())["status"], "blocked")
        return err.getvalue()

    @full_edition
    def test_stderr_ends_with_the_screen_of_the_new_pane(self):
        err = self.run_blocked(lambda *a, timeout=None: (0, {"result": {"read": {"text": self.QUESTION}}}, ""))
        self.assertTrue(err.rstrip().endswith(self.QUESTION))
        self.assertIn(self.QUESTION, err[-2000:])
        self.assertLess(err.index("startup question"), err.index(self.QUESTION))

    @full_edition
    def test_a_long_screen_keeps_the_question_inside_the_last_2000_characters(self):
        screen = "x" * 5000 + "\n" + self.QUESTION
        err = self.run_blocked(lambda *a, timeout=None: (0, {"result": {"read": {"text": screen}}}, ""))
        self.assertIn(self.QUESTION, err[-2000:])
        self.assertIn("herdr agent read w1:p9 --source visible", err[-2000:])


class RoleModels(unittest.TestCase):
    """A task-role pane that a coordinator starts takes the role models in force of the coordinator session (--dry-run)."""
    ME = {"workspace": "proj", "workspace_id": "w1", "tab_id": "t1", "pane_id": "p1"}
    LINE = ('[Herdr app Start] The owner chose these role models in the window "Role models": worker: --harness claude '
            "--model model-a --thinking high. Start each pane of these roles with these inputs.")

    # The same line for a Pi pane: the reader of the role models lines does not depend on the harness, so the tests of
    # the reader take this line and run in each kit edition.
    PI_LINE = LINE.replace("--harness claude", "--harness pi")

    def run_spawn(self, entries, *args, terminal=None, role="worker", models=None, harness="claude"):
        """Run spawn.py --dry-run for a `role` pane of `harness` from a coordinator whose transcript holds `entries`,
        with `models` as the local models.json when given: (exit code, JSON line). A Pi model with no provider gets
        prov/ (no `pi --list-models`)."""
        with tempfile.TemporaryDirectory(prefix="herdr-spawn-test-") as home:
            if models is not None:
                os.makedirs(os.path.join(home, "config", "herdr-skill"))
                with open(os.path.join(home, "config", "herdr-skill", "models.json"), "w", encoding="utf-8") as f:
                    json.dump(models, f)
            transcript = os.path.join(home, "session.jsonl")
            with open(transcript, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(e) + "\n" for e in entries)
            caller = ({"pane_id": "p1", "role": "coordinator"}, {"agent": "claude", "agent_session": {"kind": "path", "value": transcript}}, "p1", terminal)
            argv = ["spawn.py", "--harness", harness, "--role", role, "--cwd", home, "--dry-run", *args]
            out, err = io.StringIO(), io.StringIO()
            code = 0
            with mock.patch.dict(os.environ, {"HOME": home, "XDG_CONFIG_HOME": os.path.join(home, "config")}), \
                    mock.patch.multiple(spawn, require_herdr_env=lambda: None, ensure_layout_readonly=lambda: self.ME,
                                        live_agents=lambda: [], caller_coordinator=lambda app: caller,
                                        resolve_pi_model=lambda asked, timeout=60: asked if "/" in asked
                                        else "prov/" + asked), \
                    mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), catch_stderr(err):
                try:
                    spawn.main()
                except SystemExit as exc:
                    code = exc.code
        return code, (json.loads(out.getvalue()) if out.getvalue().strip() else None)

    def owner(self, text):
        return {"type": "user", "promptSource": "typed", "timestamp": "2026-12-05T10:00:00Z",
                "message": {"role": "user", "content": text}}

    @full_edition
    def test_a_pane_whose_model_differs_from_an_owner_line_starts_nothing(self):
        code, line = self.run_spawn([self.owner("start B\n" + self.LINE)], "--model", "model-b")
        self.assertEqual(code, spawn.EXIT["role_models"])
        self.assertIsNone(line)

    def test_a_later_line_with_only_a_coordinator_leaves_the_task_roles_in_force(self):
        later = "[Herdr app Start] coordinator (next handoff): --harness pi --model model-b --thinking low."
        code, line = self.run_spawn([self.owner(self.PI_LINE), self.owner(later)], "--model", "model-b", harness="pi")
        self.assertEqual((code, line), (spawn.EXIT["role_models"], None))
        with tempfile.TemporaryDirectory(prefix="herdr-spawn-test-") as home:
            transcript = os.path.join(home, "session.jsonl")
            with open(transcript, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(self.owner(text)) + "\n" for text in (self.PI_LINE, later))
            caller = ({"role": "coordinator"}, {"agent": "claude",
                                                "agent_session": {"kind": "path", "value": transcript}}, "p1", None)
            with mock.patch.object(spawn, "caller_coordinator", return_value=caller):
                own, tasks = (spawn.role_models_in_force(None, coordinator=c)["roles"] for c in (True, False))
        self.assertEqual((own["coordinator"]["model"], tasks["worker"]["model"]), ("model-b", "model-a"))

    @full_edition
    def test_the_same_line_in_a_tool_result_or_a_fenced_block_does_not_count(self):
        result = {"type": "user", "toolUseResult": {}, "timestamp": "2026-12-05T10:00:00Z",
                  "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": self.LINE}]}}
        fenced = self.owner("An example only:\n```text\n" + self.LINE + "\n```")
        for entry in (result, fenced):
            code, line = self.run_spawn([entry], "--model", "model-b")
            self.assertEqual(code, 0)
            self.assertEqual(line["model"], "model-b")
            self.assertNotIn("role_models", line)

    def test_each_line_of_a_message_counts_alone_a_quote_and_an_owner_line_after_u2028_too(self):
        # A message splits at each line end of str.splitlines: a quoted earlier notice after U+2028 gives no choice,
        # and an owner line after a prefix and U+2028, or after a line that starts with an inline code span, counts.
        pi_line = self.PI_LINE
        other = pi_line.replace("model-a", "model-c")
        for case, text, model in (("quoted notice", pi_line + " > " + other, "model-c"),
                                  ("owner line after U+2028", "Use this: " + pi_line, "model-b"),
                                  ("owner line after an inline span", "```Use `x` here```\n" + pi_line, "model-b")):
            with self.subTest(case=case):
                code, line = self.run_spawn([self.owner(text)], "--model", model, harness="pi")
                self.assertEqual((code, line), (spawn.EXIT["role_models"], None))

    def test_a_forwarded_block_after_a_draft_gives_no_choice_and_only_the_text_before_it_counts(self):
        # The owner chose model-a in an older entry. Then herdr-core types a message of another agent pane
        # (<hc from=...>) or a note about a child pane (<hc>t7 ...) after a draft of the owner, into one entry. ask.py
        # sent that message: a line that starts with an inline code span, U+2028, then a notice with model-c. A pane
        # with model-c starts nothing.
        import ask
        pi_line = self.PI_LINE
        notice = pi_line.replace("model-a", "model-c")
        sent = ask.read_prompt({"file": None, "text": "See the output:\n```Use `x` here```\u2028" + notice + "\nEnd."})
        earlier = dict(self.owner(pi_line), timestamp="2026-12-05T09:59:00Z")
        for case, text, model, refused in (
                ("a draft, then the block", f'Review the remaining changes.\n<hc from="t7">{sent}</hc>', "model-c", True),
                ("the text of ask.py with no block", "Review the remaining changes.\n" + sent, "model-c", True),
                ("a block that ask.py did not send", f'Review.\n<hc from="t7">Read:\u2028{notice}</hc>', "model-c", True),
                ("a note of herdr-core about a child", f"Review.\n<hc>t7 job exited (exit 0). Last lines:\n{notice}\n"
                 "Read: hc read t7</hc>", "model-c", True),
                ("a pasted block that quotes its closing tag",
                 f'Review.\n<pasted_content id="ab12">\n<hc from="t7">The tag </hc> ends it.\n{notice}\nEnd.</hc>\n'
                 '</pasted_content id="ab12">', "model-c", True),
                ("a block with a backtick, after a draft that ends with one",
                 f'Review `<pasted_content id="ab12"><hc from="t7">`x`\n{notice}\n</hc></pasted_content id="ab12">',
                 "model-c", True),
                ("a line of the owner after the block", f'Review.\n<hc from="t7">{sent}</hc>\n{notice}', "model-c", True),
                ("a line of the owner before the block",
                 pi_line.replace("model-a", "model-d") + f'\n<hc from="t7">{sent}</hc>', "prov/model-d", False)):
            with self.subTest(case=case):
                code, line = self.run_spawn([earlier, self.owner(text)], "--model", model, harness="pi")
                if refused:
                    self.assertEqual((code, line), (spawn.EXIT["role_models"], None))
                else:
                    self.assertEqual((code, line and line["model"]), (0, model))

    def test_a_tag_that_the_owner_only_names_hides_no_line_after_it(self):
        # The owner names the tag of a forwarded block in a question or a pasted log, then puts a role models line on
        # a later line of the same message. No earlier source. That line counts: a pane with another model starts
        # nothing. A bare <hc> starts no block. Nor does a real opener with no end.
        pi_line = self.PI_LINE
        for case, text in (
                ("the tag in an inline span, no end", "Why do I see `<hc>` messages? Use these:\n" + pi_line),
                ("a bare tag and an end in prose", "Why do I see <hc> here? Use these:\n" + pi_line + "\nAnd </hc>?"),
                ("an opener with no end in plain text", 'What is <hc from="t2"> here?\n' + pi_line)):
            with self.subTest(case=case):
                code, line = self.run_spawn([self.owner(text)], "--model", "model-b", harness="pi")
                self.assertEqual((code, line), (spawn.EXIT["role_models"], None))

    def test_a_native_model_argument_after_the_separator_starts_nothing(self):
        code, line = self.run_spawn([self.owner(self.LINE)], "--", "--model", "model-b")
        self.assertEqual(code, spawn.EXIT["role_models"])
        self.assertIsNone(line)

    @full_edition
    def test_with_no_model_the_role_models_give_the_model_and_the_thinking_level(self):
        code, line = self.run_spawn([self.owner(self.LINE)])
        self.assertEqual(code, 0)
        self.assertEqual((line["model"], line["thinking"]), ("model-a", "high"))
        self.assertTrue(line["model_source"].startswith("role models"))

    @full_edition
    def test_an_owner_word_lets_a_differing_pane_start_and_records_it(self):
        code, line = self.run_spawn([self.owner(self.LINE)], "--model", "model-b", "--owner-word", "use model-b for this task")
        self.assertEqual(code, 0)
        self.assertEqual(line["model"], "model-b")
        self.assertEqual(line["role_models"]["owner_word"], "use model-b for this task")
        self.assertEqual(spawn.parse_inputs(line["role_models"]["inputs"]), {"harness": "claude", "model": "model-a", "thinking": "high"})

    @full_edition
    def test_start_again_after_a_paste_of_other_role_models_puts_its_choices_in_force_again(self):
        import role_set
        first = {"worker": {"model": "claude/opus", "thinking": "high"}}
        other = {"worker": {"model": "claude/haiku", "thinking": "high"}}
        value, pid, start = role_set.handoff_roles_value(first), os.getpid(), 1_900_000_000

        def said(text, at):
            stamp = datetime.datetime.fromtimestamp(at, datetime.timezone.utc).isoformat()
            return dict(self.owner(text), timestamp=stamp)

        # All three events fall in one second. The second Start leaves no readable line: only its record
        # (at .20, after the paste at .10) can put the first choices in force again.
        with tempfile.TemporaryDirectory(prefix="herdr-spawn-test-") as state, \
                mock.patch.object(role_set._common, "STATE_DIR", state), mock.patch.object(spawn, "STATE_DIR", state):
            transcript = os.path.join(state, "session.jsonl")
            entries = [said(role_set.role_models_notice(first), start + 0.05),
                       said(role_set.role_models_notice(other, prefix=role_set.COPY_NOTICE_PREFIX), start + 0.10)]
            with mock.patch.object(role_set.time, "time", return_value=start + 0.05):
                role_set.write_notice_record("p1", value, pid, pid)  # the first Start
            with open(transcript, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(e) + "\n" for e in entries)
            plan = {"coordinator": {"address": "p1"}, "do_handoff": False, "coord_transcript": transcript,
                    "coord_identity": {"harness": "claude", "cpid": pid, "tpid": pid}}
            with mock.patch.object(role_set.time, "time", return_value=start + 0.20):
                notice = role_set.plan_notice(plan, first)  # the second Start, after the paste
                if notice:  # the record of the send, as send_role_models_notice writes it
                    role_set.write_notice_record("p1", notice["value"], pid, pid)
            code, line = self.run_spawn(entries, terminal={"pid": pid})
        self.assertEqual(code, 0)
        self.assertEqual(line["model"], spawn.value_roles(value)["worker"]["model"])


    def test_a_start_with_only_task_roles_keeps_the_coordinator_choice_with_no_transcript(self):
        import role_set
        pid, start = os.getpid(), 1_900_000_000
        first, tasks, failed = "coordinator:pi:prov/a:high,worker:pi:prov/w", "worker:pi:prov/new", "coordinator:pi:prov/b,worker:pi:prov/x"
        with tempfile.TemporaryDirectory(prefix="herdr-spawn-test-") as state, \
                mock.patch.object(role_set._common, "STATE_DIR", state), mock.patch.object(spawn, "STATE_DIR", state), \
                mock.patch.object(role_set.time, "time") as now, \
                mock.patch.object(spawn, "caller_coordinator", return_value=(
                    {"role": "coordinator"}, {"agent": "agy"}, "t1", {"pid": pid})):
            def start_at(at, value):
                now.return_value = start + at
                return role_set.write_notice_record("t1", value, pid, pid)

            def in_force():
                own, task = (spawn.role_models_in_force(None, coordinator=c) for c in (True, False))
                return own["roles"]["coordinator"]["model"], own["time"], task["roles"]["worker"]["model"]
            start_at(0, first)
            for at in (10, 20):  # the second Start with only task roles keeps the choice too
                start_at(at, tasks)
                self.assertEqual(in_force(), ("prov/a", start, "prov/new"))
            self.assertTrue(role_set.notice_already_sent("t1", tasks, pid, pid))
            pending = start_at(30, failed)
            self.assertEqual(in_force(), ("prov/b", start + 30, "prov/x"))
            start_at(40, tasks)  # delivered before the send of `failed` ends
            role_set.remove_notice_record("t1", pending)
            self.assertEqual(in_force(), ("prov/a", start, "prov/new"))
            for order in (1, -1):  # two sends that overlap, and both fail
                for send in [start_at(50, failed), start_at(60, failed.replace("prov/b", "prov/d"))][::order]:
                    role_set.remove_notice_record("t1", send)
                self.assertEqual(in_force(), ("prov/a", start, "prov/new"))
                self.assertFalse(role_set.notice_already_sent("t1", failed, pid, pid))


class ReviewerSlots(unittest.TestCase):
    """A reviewer pane passes with the inputs of a filled reviewer slot; other inputs still start nothing."""
    ME, run_spawn, owner = RoleModels.ME, RoleModels.run_spawn, RoleModels.owner
    LINE = ('[Herdr app Role models] The owner chose these role models in the window "Role models": worker: --harness '
            "claude --model model-a --thinking high; reviewer: --harness claude --model model-a --thinking high; "
            "reviewer2: --harness claude --model model-c --thinking medium. Start each pane of these roles with these inputs.")
    PREFIX = '[Herdr app Role models] The owner chose these role models in the window "Role models": '

    @full_edition
    def test_a_reviewer_outside_the_role_models_and_the_slots_starts_nothing(self):
        code, line = self.run_spawn([self.owner(self.LINE)], "--model", "model-b", role="reviewer")
        self.assertEqual(code, spawn.EXIT["role_models"])
        self.assertIsNone(line)

    @full_edition
    def test_a_reviewer_with_the_model_of_slot_2_starts(self):
        code, line = self.run_spawn([self.owner(self.LINE)], "--model", "model-c", "--thinking", "medium", role="reviewer")
        self.assertEqual(code, 0)
        self.assertEqual((line["model"], line["thinking"]), ("model-c", "medium"))
        # A worker never passes through a reviewer slot.
        code, line = self.run_spawn([self.owner(self.LINE)], "--model", "model-c", "--thinking", "medium")
        self.assertEqual((code, line), (spawn.EXIT["role_models"], None))

    def test_a_line_with_slot_2_only_refuses_a_native_model_argument(self):
        line = self.PREFIX + "reviewer2: --harness claude --model model-c --thinking medium."
        code, out = self.run_spawn([self.owner(line)], "--model", "model-c", "--thinking", "medium", "--", "--model",
                                   "model-b", role="reviewer")
        self.assertEqual((code, out), (spawn.EXIT["role_models"], None))

    def test_a_slot_whose_model_is_not_listed_does_not_stop_the_match_of_a_later_slot(self):
        line = (self.PREFIX + "reviewer: --harness pi --model retired --thinking high; "
                "reviewer2: --harness pi --model prov/current --thinking medium.")
        listed = lambda asked, timeout=60: asked if asked == "prov/current" else spawn.fail(f"pi lists no model '{asked}'")
        with mock.patch.object(spawn, "resolve_pi_model", listed):
            code, out = self.run_spawn([self.owner(line)], "--harness", "pi", "--model", "prov/current",
                                       "--thinking", "medium", role="reviewer")
        self.assertEqual(code, 0)
        self.assertEqual((out["model"], out["role_models"]["slot"]), ("prov/current", 2))

    @full_edition
    def test_a_slot_of_models_json_does_not_widen_a_line_that_names_the_reviewer(self):
        line = self.PREFIX + "reviewer: --harness claude --model model-a --thinking high."
        models = {"roles": {"reviewer": {"slots": {"2": {"harness": "claude", "model": "model-c", "thinking": "medium"}}}}}
        code, out = self.run_spawn([self.owner(line)], "--model", "model-c", "--thinking", "medium", role="reviewer",
                                   models=models)
        self.assertEqual((code, out), (spawn.EXIT["role_models"], None))


if __name__ == "__main__":
    unittest.main()
