"""The harness agy (the Antigravity CLI): the start command, the model check, and the reply from its transcript.

A fake `agy` program on a scratch PATH and the fake `hc` of test_core_layout.py; no agy session starts.
The transcript fixture holds invented text only.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import datetime
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_core_layout import CoreCase, FakeCore, spawn, terminal  # noqa: E402
from test_core_ask import ASK, AskCase, AskCore, agent, ask  # noqa: E402

MODELS = "example-alpha-high\tExample Alpha (High)\nexample-beta\tExample Beta\n"
# Arguments that start a mode of agy that the skill must never start, and the flags of a role prompt.
REFUSED = {"-p", "--print", "--prompt", "-i", "--prompt-interactive", "acp",
           "--append-system-prompt", "--append-system-prompt-file", "--system-prompt", "--dangerously-skip-permissions"}


class AgyCase(CoreCase):
    def setUp(self):
        super().setUp()
        bin_dir = os.path.join(self.home, "bin")
        os.makedirs(bin_dir)
        fake = os.path.join(bin_dir, "agy")
        with open(fake, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nif [ \"$1\" = models ]; then printf '%s' \"$AGY_FAKE_MODELS\"; exit 0; fi\nexit 9\n")
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
        patch = mock.patch.dict(os.environ, {"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                                             "AGY_FAKE_MODELS": MODELS})
        patch.start()
        self.addCleanup(patch.stop)

    def spawn_agy(self, *args, role="worker"):
        """(exit code, stdout, core) of one spawn.py run with the harness agy."""
        core = FakeCore(terminal("t1"))
        argv = ["spawn.py", "--harness", "agy", "--role", role, "--cwd", self.home, *args]
        with mock.patch.multiple(spawn, app_wait=lambda a, s, **kw: "idle"), mock.patch.object(spawn, "herdr") as herdr:
            code, out = self.run_main(spawn, core, core.terminals["t1"], argv)
        herdr.assert_not_called()
        return code, out, core


class StartCommand(AgyCase):
    def test_the_dry_run_starts_plain_agy_with_no_prompt_mode_no_prompt_flag_and_no_model(self):
        code, out, core = self.spawn_agy("--dry-run")
        self.assertEqual(code, 0, out)
        command = json.loads(out)["command"]
        program = command[command.index("--") + 1:]
        self.assertIn("agy", program)
        self.assertFalse(REFUSED & set(program), program)
        self.assertNotIn("--model", program)
        self.assertEqual(core.did("run"), [])

    def test_each_spelling_of_a_print_prompt_or_acp_mode_after_the_separator_starts_no_pane(self):
        for arg in ("-p", "--print", "--prompt", "-i", "--prompt-interactive", "acp",
                    "-print", "-prompt=x", "-prompt-interactive", "--print=x"):
            with self.subTest(arg=arg):
                code, out, core = self.spawn_agy("--", arg)
                self.assertEqual(code, spawn.EXIT["invalid"], out)
                self.assertEqual(core.did("run"), [])
        code, out, core = self.spawn_agy("--dry-run", "--", "--mode", "plan")
        self.assertEqual(code, 0, out)


class RolePrompt(AgyCase):
    def first_turn(self, run, *args, role="worker"):
        """(exit code, stdout, the ask.py calls) of one spawn.py run whose subprocess.run is `run`."""
        state = os.path.join(self.home, "state")
        asks = []

        def recorded(argv, **kwargs):
            if any(os.path.basename(a) == "ask.py" for a in argv):
                asks.append(argv)
            return run(argv, **kwargs)
        with mock.patch.object(spawn, "STATE_DIR", state), mock.patch.object(spawn.subprocess, "run", recorded):
            code, out, core = self.spawn_agy(*args, role=role)
        return code, out, asks

    def test_role_confirmation_rejects_a_screen_echo_and_an_old_api_fallback(self):
        for output in ("--- screen tail ---\n--- reply ---\nworker",
                       ask.API_ERROR_NOTE + "\n--- reply ---\nworker"):
            with self.subTest(output=output):
                code, out, asks = self.first_turn(lambda *a, **k: mock.Mock(returncode=0, stdout=output, stderr=""))
                self.assertEqual(code, spawn.EXIT["failed"])
                self.assertEqual(len(asks), 1)
                self.assertTrue(json.loads(out)["pane_id"])

    def test_readiness_ignores_a_transient_get_error_and_the_idle_shell(self):
        agy = dict(terminal("t2"), status={"state": "done", "app": "antigravity"}, foreground={"name": "agy"})
        shell = dict(agy, foreground={"name": "bash"})
        with mock.patch.object(spawn, "hc", side_effect=[(5, {"error": {}}, ""), (0, shell, ""), (0, agy, "")]) as get, \
                mock.patch.object(spawn.time, "sleep"):
            self.assertEqual(spawn.app_wait("t2", 10, agy=True), "done")
            self.assertEqual(get.call_count, 3)

    def test_the_first_message_through_ask_py_names_the_role_prompt_file_of_the_role(self):
        code, out, asks = self.first_turn(
            lambda argv, **kw: mock.Mock(returncode=0, stdout="--- reply ---\nworker\n", stderr=""))
        self.assertEqual(code, 0, out)
        result = json.loads(out)
        self.assertEqual(len(asks), 1, asks)  # one delivery, to the returned pane
        self.assertIn(result["pane_id"], asks[0])
        path = result["role_prompt"]
        self.assertIn(path, asks[0][asks[0].index("--text") + 1])
        with open(os.path.join(spawn.SKILL, "roles.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        with mock.patch.dict(os.environ, {"HOME": self.home, "XDG_CONFIG_HOME": os.path.join(self.home, "config")}):
            built = spawn.system_prompt(result, cfg)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), built + "\n")

    def test_a_first_turn_that_cannot_start_gives_the_pane_id_and_exit_1(self):
        def run(argv, **kwargs):
            raise OSError("no python")
        code, out, asks = self.first_turn(run)
        self.assertEqual(code, spawn.EXIT["failed"], out)
        result = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(result["status"], "role prompt not confirmed")
        self.assertEqual(len(asks), 1, asks)  # no second send
        self.assertIn(result["pane_id"], asks[0])

    def assert_role_instruction(self, msg, path, role, *, task, identity=()):
        self.assertIn(path, msg)
        body = msg.replace(path, "").lower()
        self.assertIn(role, body)
        for other in spawn._common.ROLES:
            if other != role:
                self.assertNotIn(other, body)
        self.assertTrue(any("reply" in s and role in s for s in body.split(".")), body)
        self.assertIn("wait", body)
        for task_term in ("task session", "result format"):
            (self.assertIn if task else self.assertNotIn)(task_term, body)
        for word in identity:
            self.assertIn(word, body)

    def test_coordinator_and_task_first_messages_distinguish_identities_and_keep_ack_wait(self):
        for role, extra, is_task, identity in (("coordinator", (), False, ("primary",)),
                                               ("worker", (), True, ()),
                                               ("worker", ("--interactive",), False, ("primary", "interactive"))):
            with self.subTest(role=role, extra=extra):
                code, out, _ = self.spawn_agy("--dry-run", *extra, role=role)
                self.assertEqual(code, 0, out)
                data = json.loads(out)
                self.assert_role_instruction(data["first_message"], spawn.prompt_path(data["name"]), role,
                                             task=is_task, identity=identity)

        code, out, asks = self.first_turn(
            lambda argv, **kw: mock.Mock(returncode=0, stdout="--- reply ---\ncoordinator\n", stderr=""),
            role="coordinator")
        self.assertEqual(code, 0, out)
        result = json.loads(out)
        sent = asks[0][asks[0].index("--text") + 1]
        self.assertTrue(sent.startswith("Request "), sent)
        self.assert_role_instruction(sent, result["role_prompt"], "coordinator", task=False, identity=("primary",))

        # Mismatched role reply still fails confirmation.
        bad_code, _, _ = self.first_turn(
            lambda argv, **kw: mock.Mock(returncode=0, stdout="--- reply ---\nworker\n", stderr=""),
            role="coordinator")
        self.assertEqual(bad_code, spawn.EXIT["failed"])


class ModelCheck(AgyCase):
    def test_a_model_that_agy_models_does_not_list_starts_no_pane_and_exits_with_2(self):
        code, out, core = self.spawn_agy("--model", "example-gamma")
        self.assertEqual(code, spawn.EXIT["invalid"], out)
        self.assertEqual(core.did("run"), [])


class TranscriptReply(AskCase):
    PROMPT = "Count the invented widgets in the sample folder and answer in one sentence."

    def conversation(self, cid, rows):
        folder = os.path.join(self.home, ".gemini", "antigravity-cli", "brain", cid, ".system_generated", "logs")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "transcript.jsonl"), "a", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")

    @staticmethod
    def row(kind, **fields):
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return dict(fields, type=kind, status="DONE", created_at=now)

    def user(self, text):
        return self.row("USER_INPUT", content=f'<USER_REQUEST>\n<hc from="t1">{text}</hc>\n</USER_REQUEST>\n'
                                              "<ADDITIONAL_METADATA>invented</ADDITIONAL_METADATA>")

    def uncertain(self, code, delivered):
        test = self

        class LostReceipt(AskCore):
            def __call__(self, *args, timeout=None):
                if args[0] != "send":
                    return super().__call__(*args, timeout=timeout)
                self.calls.append(args)
                if delivered:
                    test.conversation("mine", [test.user(test.PROMPT),
                                               test.row("PLANNER_RESPONSE", tool_calls=[{"name": "read"}])])
                return code, None, "registry persistence timed out"

        target = agent("t2", state="done")
        target["status"]["app"] = "antigravity"
        return LostReceipt(agent("t1"), target)

    def test_lost_send_receipt_follows_matching_input_until_final_despite_stale_done(self):
        core = self.uncertain(5, delivered=True)

        def finish(_):
            self.conversation("mine", [self.row("PLANNER_RESPONSE", content="confirmed from disk")])

        with mock.patch.object(ask.time, "sleep", finish):
            code, out = self.run_main(ask, core, core.terminals["t1"], ["ask.py", "t2", "--text", self.PROMPT])
        self.assertEqual(code, ASK["reply"])
        self.assertEqual(out.split("--- reply ---\n")[1].strip(), "confirmed from disk")
        send, = core.did("send")
        self.assertEqual((send[send.index("--if") + 1], send[send.index("--if-app") + 1]), ("done", "antigravity"))

    def test_matching_input_without_a_final_reply_times_out_despite_stale_status(self):
        start = ask.time.time()
        self.conversation("mine", [self.user(self.PROMPT), self.row("PLANNER_RESPONSE", tool_calls=[{"name": "read"}])])
        for status in ("done", "idle"):
            info = dict(pane_id="t2", agent="agy", agent_status=status)
            output = io.StringIO()
            with self.subTest(status=status), mock.patch.dict(os.environ, {"HOME": self.home}), contextlib.redirect_stdout(output):
                with self.assertRaises(SystemExit) as exc:
                    ask.observe_agy(info, self.PROMPT, start, start, lambda: info, lambda: "screen", 1000)
                self.assertEqual(exc.exception.code, ASK["timeout"], output.getvalue())
                self.assertIn("TIMED OUT:", output.getvalue())

    def test_local_timeout_without_matching_input_is_not_a_receipt(self):
        self.conversation("other", [self.user("Another turn with a different user request"),
                                    self.row("PLANNER_RESPONSE", content="stale reply")])
        core = self.uncertain(124, delivered=False)
        with mock.patch.object(ask, "STALL_SECONDS", 0):
            code, out = self.run_main(ask, core, core.terminals["t1"], ["ask.py", "t2", "--text", self.PROMPT])
        self.assertEqual(code, ASK["no_turn"])
        self.assertEqual(len(core.did("send")), 1)
        self.assertNotIn("stale reply", out)

    def test_legacy_stalled_agy_prompt_survives_a_failed_lookup_without_resending(self):
        info = dict(pane_id="w:new", agent="agy", agent_status="idle")
        def send(*args):
            self.conversation("legacy", [self.user(self.PROMPT), self.row("PLANNER_RESPONSE", content="legacy reply")])
            return "agent_prompt_stalled"
        output = io.StringIO()
        with mock.patch.dict(os.environ, {"HOME": self.home}), \
                mock.patch.object(sys, "argv", ["ask.py", "w:new", "--text", self.PROMPT]), \
                mock.patch.multiple(ask, require_backend=lambda *a, **k: {"backend": "herdr1"}, require_herdr_env=lambda: None,
                                    ensure_layout=lambda **k: {}, begin_watch=lambda *a, **k: None), \
                mock.patch.object(ask, "agent_info", side_effect=[info, None, info]) as lookup, \
                mock.patch.object(ask, "send", side_effect=send) as sender, contextlib.redirect_stdout(output):
            ask.main()
        self.assertEqual(sender.call_count, 1)
        self.assertEqual(lookup.call_count, 3)
        self.assertEqual(output.getvalue().split("--- reply ---\n")[1].strip(), "legacy reply")

    def test_the_reply_is_the_last_final_planner_response_after_the_sent_prompt(self):
        self.conversation("c-mine", [self.user("An earlier invented question that is long enough."),
                                     self.row("PLANNER_RESPONSE", content="the earlier invented answer")])
        self.conversation("c-other", [])

        def turn():
            self.conversation("c-mine", [
                self.user(self.PROMPT),
                self.row("PLANNER_RESPONSE", tool_calls=[{"name": "list_dir", "args": {}}]),
                self.row("GENERIC", content="invented tool output"),
                self.row("PLANNER_RESPONSE", content="There are seven invented widgets.")])
            self.conversation("c-other", [self.user("Another invented prompt of another pane, long enough."),
                                          self.row("PLANNER_RESPONSE", content="the answer of another pane")])
        t2 = agent("t2")
        t2["status"]["app"] = "antigravity"
        core = AskCore(agent("t1"), t2, on_send=turn)
        code, out = self.run_main(ask, core, core.terminals["t1"], ["ask.py", "t2", "--text", self.PROMPT])
        self.assertEqual(code, ASK["reply"], out)
        self.assertEqual(len(core.did("send")), 1)
        reply = out.split("--- reply ---", 1)[1].strip()
        self.assertEqual(reply, "There are seven invented widgets.")


if __name__ == "__main__":
    unittest.main()
