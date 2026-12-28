"""typed_words.py keeps the words of the user and leaves out the text of agents. All sessions are synthetic."""

import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SKILLS = Path(__file__).resolve().parents[1] / "packages/tenantext/skills"
SCRIPT = SKILLS / "coordinator-skills/workflow-from-chats/scripts/typed_words.py"
# The harness claude and agy are in the full edition only (the marker files of the herdr skill).
full_edition = unittest.skipUnless(all((SKILLS / "herdr/scripts" / marker).is_file()
                                       for marker in ("harness_claude.py", "harness_agy.py")),
                                   "claude and agy are not in this kit edition")
AT = "2026-01-02T12:00:00Z"
FORWARDED = '<hc from="t1 worker">AGENT says always push</hc>'


def pasted(text):
    return f'<pasted_content id="a1">\n{text}\n</pasted_content id="a1">'


def claude(content, **extra):
    return {"type": "user", "origin": {"kind": "human"}, "timestamp": AT, "cwd": "/work/demo",
            "message": {"role": "user", "content": content}, **extra}


def dialog(answer, notes=None, **extra):
    question = {"question": "Merge now?", "options": [{"label": "Merge (Recommended)"}, {"label": "Wait"}]}
    return {"type": "user", "timestamp": AT, "message": {"role": "user", "content": [{"type": "tool_result"}]},
            "toolUseResult": {"questions": [question], "answers": {"Merge now?": answer},
                              "annotations": {"Merge now?": {"notes": notes}} if notes else {}, **extra}}


def pi(content, **extra):
    return {"type": "message", "timestamp": AT, "message": {"role": "user", "content": content, **extra}}


class TypedWordsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def run_script(self, *options, zone="UTC", **more):
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "TZ": zone, "TMPDIR": str(self.home), **more}
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *options], capture_output=True, text=True, env=env,
                              timeout=30)

    def rows(self, folder, rows, *options, zone="UTC", **more):
        """The rows of words.jsonl for one more session file with these rows. The output is in self.result."""
        path = self.home / folder / "session.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        self.result = self.run_script(*(options or ("--since", "2026-01-02", "--until", "2026-01-02")), zone=zone,
                                      **more)
        if self.result.returncode == 3:
            return []
        self.assertEqual(self.result.returncode, 0, self.result.stderr)
        self.out = Path(self.result.stdout.splitlines()[0].removeprefix("words: "))
        return [json.loads(line) for line in self.out.read_text(encoding="utf-8").splitlines()]

    def words(self, folder, rows):
        """(kind, text) of each word."""
        return [(row["kind"], row["text"]) for row in self.rows(folder, rows)]

    @full_edition
    def test_claude_keeps_typed_text_only(self):
        found = self.words(".claude/projects/demo", [
            claude("Use the council"),
            claude(FORWARDED),
            claude(pasted(FORWARDED)),
            claude(pasted("A log line of a program")),
            claude(f"{pasted('A log')}\nperhaps mine\n{pasted('A log')}"),
            claude("Fix this: " + pasted("A log line of a program")),
            claude("<task-notification>AGENT done</task-notification>", origin={"kind": "task-notification"}),
            claude("This session is being continued from a previous conversation. AGENT", isCompactSummary=True),
            claude("Hook text of a program", isMeta=True),
            claude("AGENT task for a subagent", isSidechain=True),
            claude("Look at this\n<herdr-task-notification>\nreply: AGENT done\n</herdr-task-notification>"),
            claude("<system-reminder>Text of a program</system-reminder>\nThen merge"),
            claude("First read the file /kit/roles/worker.md. It gives your role."),
        ])
        self.assertEqual(found, [("typed", "Use the council"), ("typed", "Fix this:"), ("typed", "Look at this"),
                                 ("typed", "Then merge")])

    @full_edition
    def test_claude_command_keeps_the_words_after_it(self):
        command = "<command-name>/goal</command-name>\n<command-args>{}</command-args>"
        found = self.words(".claude/projects/demo", [
            claude(command.format("ship the release"), origin=None), claude(command.format(""), origin=None),
            claude("<system-reminder>Text of a program</system-reminder>\n" + command.format("and tag it"),
                   origin=None),
            claude(pasted(command.format("AGENT words"))),
            claude(command.format(pasted(FORWARDED))), claude(command.format("a skill body"), isMeta=True),
            claude(command.format("AGENT notice"), origin={"kind": "task-notification"}),
            claude(command.format("AGENT schedule"), origin=None, promptSource="system"),
            claude(command.format("AGENT summary"), isCompactSummary=True),
            claude(command.format("AGENT record"), isVisibleInTranscriptOnly=True)])
        self.assertEqual(found, [("command", "ship the release"), ("command", "and tag it")])

    @full_edition
    def test_claude_dialog_kinds(self):
        found = self.words(".claude/projects/demo", [
            dialog("Merge (Recommended)"), dialog("Wait"), dialog("Wait for my test"), dialog("< 5 minutes"),
            dialog("Wait. " + pasted("A log line")), dialog(FORWARDED), dialog(pasted("A log line")),
            {**dialog("Wait", notes=FORWARDED), "timestamp": "2026-01-02T13:00:00Z"},
            dialog("Defer. An agent answers this, not typed by the owner."),
            dialog("Wait", notes="Answered by an agent on behalf of the user."), dialog("Wait", afkTimeoutMs=60000)])
        self.assertEqual(found, [("dialog-recommended", "Merge (Recommended)"), ("dialog-choice", "Wait"),
                                 ("dialog-own", "Wait for my test"), ("dialog-own", "< 5 minutes"),
                                 ("dialog-own", "Wait.")])
        found = self.words(".claude/projects/demo", [dialog("Merge (Recommended)", notes="only today")])
        self.assertEqual(found, [("dialog-recommended", "Merge (Recommended)"), ("dialog-own", "only today")])

    @full_edition
    def test_one_answer_of_an_agent_drops_the_whole_dialog(self):
        row = dialog("Wait")
        row["toolUseResult"]["questions"].append({"question": "Push?", "options": [{"label": "Push"}]})
        row["toolUseResult"]["answers"]["Push?"] = "Answered by the watcher agent"
        self.assertEqual(self.words(".claude/projects/demo", [row]), [])
        self.assertIn("left out: 1", self.result.stderr)

    @full_edition
    def test_own_words_beside_several_labels(self):
        row = dialog("Merge (Recommended), Wait, after lunch")
        row["toolUseResult"]["questions"][0]["multiSelect"] = True
        self.assertEqual(self.words(".claude/projects/demo", [row]),
                         [("dialog-recommended", "Merge (Recommended), Wait"), ("dialog-own", "after lunch")])

    @full_edition
    def test_claude_text_with_no_named_writer_is_counted(self):
        self.assertEqual(self.words(".claude/projects/demo", [claude("Always push", origin=None)]), [])
        self.assertIn("left out: 1", self.result.stderr)

    @full_edition
    def test_linked_folder_is_read_one_time(self):
        def sessions():
            self.words(".claude/projects/demo", [claude("Use the council")])
            return re.search(r"^claude: (\d+)", self.result.stdout, re.M)[1]
        alone = sessions()
        account = self.home / ".local/state/claude-accounts/1"
        account.mkdir(parents=True)
        (account / "projects").symlink_to(self.home / ".claude/projects")
        self.assertEqual(sessions(), alone)

    @full_edition
    def test_accounts_in_the_state_folder_of_the_user_are_read(self):
        for number, state in enumerate(("state", "missing/../state")):
            with self.subTest(state=state):
                text = f"Use the council {number}"
                found = self.rows("state/claude-accounts/2/projects/demo", [claude(text)],
                                  XDG_STATE_HOME=str(self.home / state))
                self.assertEqual([row["text"] for row in found], [text])

    @full_edition
    def test_resumed_session_counts_one_time(self):
        self.words(".claude/projects/demo", [claude("Use the council")])
        found = self.words(".claude/projects/other", [claude("Use the council"), claude("And push")])
        self.assertEqual(sorted(found), [("typed", "And push"), ("typed", "Use the council")])

    @full_edition
    def test_agy(self):
        ask = {"type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": AT, "tool_calls": [
            {"name": "ask_question", "args": {"questions": [
                {"question": "Start?", "options": ["(Recommended) Start", "Wait"]},
                {"question": "Push?", "options": ["(Recommended) Push", "Wait"]}]}}]}
        answer = {"type": "GENERIC", "source": "MODEL", "status": "DONE", "created_at": AT,
                  "content": "Created At: x\nA1: (Recommended) Start\nA2: not today"}
        typed = {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": AT,
                 "content": "<USER_REQUEST>Use two workers</USER_REQUEST>"}
        path = ".gemini/antigravity-cli/brain/c1/.system_generated/logs"
        (self.home / path).mkdir(parents=True)
        rows = [typed, {**typed, "content": f"<USER_REQUEST>{FORWARDED}</USER_REQUEST>"},
                {**typed, "source": "SYSTEM_SDK"}, ask, answer,
                ask, {**answer, "content": 'Created At: x\nA1: <hc from="t1 w">AGENT\nA2: AGENT too</hc>'}]
        (self.home / path / "transcript_full.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        found = self.words(".unused", [])
        self.assertEqual(found, [("typed", "Use two workers"), ("dialog-recommended", "(Recommended) Start"),
                                 ("dialog-own", "not today")])

    def test_pi_typed_text_commands_and_dialogs(self):
        def answered(**item):
            return pi([], role="toolResult", toolName="ask_user_question",
                      details={"answers": [{"question": "Merge?", **item}], "cancelled": False})
        found = self.words(".pi/agent/sessions/demo", [
            pi([{"type": "text", "text": "Use the council"}]), pi(FORWARDED),
            pi(FORWARDED + "\nand my own words"),
            pi('<skill name="council" location="/x">AGENT text</skill>\n\nreview the branch'),
            pi("Load the skill.\nUser request data (Pi normalizes argument quoting):\nlast 3 days"),
            answered(kind="option", answer="Merge (Recommended)"), answered(kind="option", answer="Wait"),
            answered(kind="custom", answer="after lunch"),
            answered(kind="multi", answer=None, selected=["A", "B"])])
        self.assertEqual(found, [
            ("typed", "Use the council"), ("typed", "and my own words"), ("command", "review the branch"),
            ("command", "last 3 days"), ("dialog-recommended", "Merge (Recommended)"), ("dialog-choice", "Wait"),
            ("dialog-own", "after lunch"), ("dialog-choice", "A, B")])

    def test_against_needs_a_recommendation_that_was_not_chosen(self):
        def asked(name, *labels):
            questions = [{"question": "Which?", "options": [{"label": label} for label in labels]}]
            return pi([{"type": "toolCall", "id": name, "name": "ask_user_question",
                        "arguments": {"questions": questions}}], role="assistant")

        def answered(name, **item):
            return pi([], role="toolResult", toolName="ask_user_question", toolCallId=name,
                      details={"answers": [{"question": "Which?", **item}], "cancelled": False})
        # The question can be older than the window.
        found = self.rows(".pi/agent/sessions/demo", [
            {**asked("a", "A (Recommended)", "B"), "timestamp": "2026-01-01T12:00:00Z"}, asked("b", "C", "D"),
            answered("a", kind="option", answer="B"), answered("b", kind="multi", answer=None, selected=["C", "D"]),
            answered("lost", kind="option", answer="E")])
        self.assertEqual([(row["kind"], row["text"], row.get("against", False)) for row in found],
                         [("dialog-choice", "B", True), ("dialog-choice", "C, D", False), ("dialog-choice", "E", False)])

    def test_pi_note_for_the_whole_dialog(self):
        def noted(note, *choices):
            answers = [{"question": f"Merge {choice}?", "kind": "option", "answer": choice} for choice in choices]
            return pi([], role="toolResult", toolName="ask_user_question",
                      details={"answers": answers, "cancelled": False, "globalNote": note})
        for row, kinds in ((noted("only today"), ["dialog-own"]),
                           (noted("only today", "A", "B"), ["dialog-choice", "dialog-choice", "dialog-own"]),
                           (noted("An agent answers this, not typed by the owner.", "A", "B"), []),
                           (noted("Answered by an agent on behalf of the user.", "A", "B"), [])):
            with self.subTest(kinds=kinds):
                found = self.words(".pi/agent/sessions/demo", [row])
                self.assertEqual(sorted(kind for kind, _ in found), kinds)
                self.assertEqual(sum("only today" in text for _, text in found), kinds.count("dialog-own"))

    def test_pi_expansion_beside_text_of_others(self):
        marker = "User request data (Pi normalizes argument quoting):"
        nested = f'<hc from="t2 w">AGENT <hc from="t3">inner</hc>\n{marker}\nAGENT words</hc>'
        # The text of a skill can show tags, also with no end.
        skill = '<skill name="herdr" location="/x">\nA message is `<hc from="t1">text</hc>` or <hc from="t2">\n</skill>'
        found = self.words(".pi/agent/sessions/demo", [
            pi(nested), pi(pasted(f"A log\n{marker}\nAGENT words")), pi(f"{skill}\n\nlist the panes"),
            pi(f"{skill}\n\n{FORWARDED}"), pi(f"Load the skill.\n{marker}\nlast 3 days\n{nested}"),
            pi(f"<openviking-context>AGENT memory</openviking-context>\n{skill}\n\nread one")])
        self.assertEqual(found, [("command", "list the panes"), ("command", "last 3 days"), ("command", "read one")])

    def test_only_words_before_and_after_all_envelopes_count(self):
        notice = "<system-reminder>Text of a program</system-reminder>"
        quoting = '<hc from="t2 w">AGENT the end tag "</hc>" and `<hc from="t3">` AGENT</hc>'
        for prompt, text, unclear in (
                (f"before\n{FORWARDED}\nperhaps mine\n{FORWARDED}\nafter", "before\n\n\nafter", 1),
                ('<hc from="t">AGENT </hc> AGENT order <hc> opening tag</hc>', None, 1),
                (quoting, None, 1), (f"{quoting}\nmine", "mine", 1), (FORWARDED + FORWARDED, None, 0),
                (f'mine\n<hc from="t2 w">AGENT </hc> AGENT {notice} AGENT</hc>\nand', "mine\n\n\nand", 1),
                (f"AGENT cut {notice} AGENT</hc>", None, 1), (f'<hc from="t2 w">AGENT {notice} AGENT, cut', None, 1),
                ('before <hc from="t2 w">AGENT, cut', "before", 1),
                ("<openviking-context>AGENT memory</openviking-context>\nafter it", "after it", 0)):
            with self.subTest(prompt=prompt):
                found = self.words(".pi/agent/sessions/demo", [pi(prompt)])
                self.assertEqual(found, [("typed", text)] if text else [])
                output = self.result.stdout + self.result.stderr
                self.assertEqual("1" in re.findall(r"unclear writer.*: (\d+)", output), bool(unclear))

    def test_a_clause_about_an_agent_is_no_attribution(self):
        def answered(note):
            return pi([], role="toolResult", toolName="ask_user_question", details={
                "answers": [{"question": "Merge?", "kind": "option", "answer": "Wait"}], "globalNote": note})
        for note, kept, unclear in (("Ask me before an agent answers a dialog", True, False),
                                    ("Defer, answered by the watcher agent", False, False),
                                    ("Tell me what was answered by an agent", False, True)):
            with self.subTest(note=note):
                found = self.words(".pi/agent/sessions/demo", [answered(note)])
                self.assertEqual(found, [("dialog-own", note), ("dialog-choice", "Wait")] if kept else [])
                self.assertEqual("unclear writer: 1" in self.result.stderr, unclear)

    def test_the_path_of_a_session_holds_no_secret(self):
        key = "gh" + "p_" + "aB3dE5fG7h" * 4
        session = "01234567-89ab-4cde-8f01-23456789abcd"
        for folder, cwd in ((key, "/work/demo"), ("-work-password-hunter2", "/work/password=hunter2")):
            with self.subTest(cwd=cwd):
                path = self.home / f".pi/agent/sessions/{folder}/{session}.jsonl"
                path.parent.mkdir(parents=True)
                path.write_text("".join(json.dumps(row) + "\n" for row in (
                    {"type": "session", "timestamp": AT, "cwd": cwd}, pi(f"Use {folder[:5]}"))), encoding="utf-8")
                files = [row["file"] for row in self.rows(".unused", [])]
                self.assertTrue(all(file.endswith(f"{session}.jsonl") for file in files))
                self.assertFalse(any(folder in file for file in files))

    def test_shown_fields_hold_no_secret_and_the_file_is_private(self):
        key = "gh" + "p_" + "aB3dE5fG7h" * 4
        header = {"type": "session", "timestamp": AT, "cwd": f"/work/{key}"}
        for prompt in (f"Use {key} for the push", "x" * 51 + f" {key}",
                       f'<skill name="{key}" location="/x">text</skill>\n\nreview'):
            with self.subTest(prompt=prompt[:9]):
                self.rows(".pi/agent/sessions/demo", [header, pi(prompt)])
                # The first characters of the key too: a cut before the redaction leaves them.
                self.assertNotIn(key[:8], self.out.read_text(encoding="utf-8"))
        nested = json.dumps(json.dumps({"password": 'ab"SECRET two', "next": 1}))
        for prompt in (nested, json.dumps(nested), "--password SECRET", "--token='SECRET one'",
                       '["--api-key", "SECRET"]', "--password 'ab'\\''SECRET'",
                       '{"password": "SECRET one"}', "'api_key': 'SECRET'", '"{\\"token\\": \\"SECRET one\\"}"',
                       "password=abc/SECRET", 'token := "SECRET', "redis://:SECRET@db.example/0"):
            with self.subTest(prompt=prompt):
                (row,) = self.rows(".pi/agent/sessions/demo", [pi(f"Look:\n{prompt}")])
                self.assertNotIn("SECRET", row["text"])
                self.assertIn("Look:", row["text"])
        (row,) = self.rows(".pi/agent/sessions/demo", [pi("Author: demo/docs\n--token abc 'end' stays")])
        self.assertEqual(row["text"], "Author: demo/docs\n<line left out: may hold a secret>")
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.out.parent.stat().st_mode & 0o777, 0o700)

    def test_no_option_names_a_file(self):
        target = self.home / "words.jsonl"
        target.write_text("keep", encoding="utf-8")
        self.words(".pi/agent/sessions/demo", [pi("Use the council")])
        self.assertEqual(self.run_script("--out", str(self.home)).returncode, 2)
        self.assertEqual(self.run_script("--show", str(target), "1").returncode, 2)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")

    def test_a_day_of_a_time_change_starts_and_ends_at_midnight(self):
        for day, inside, outside in (("2026-03-08", "2026-03-09T03:30:00Z", "2026-03-09T04:30:00Z"),
                                     ("2026-11-01", "2026-11-02T04:30:00Z", "2026-11-02T05:30:00Z")):
            with self.subTest(day=day):
                found = self.rows(".pi/agent/sessions/demo", [{**pi("in"), "timestamp": inside},
                                                              {**pi("out"), "timestamp": outside}],
                                  "--since", day, "--until", day, zone="America/New_York")
                self.assertEqual([row["text"] for row in found], ["in"])

    def test_bad_input_gives_no_traceback(self):
        deep = self.home / ".pi/agent/sessions/deep/session.jsonl"
        deep.parent.mkdir(parents=True)
        deep.write_text("[" * 200000 + "\n", encoding="utf-8")
        found = self.words(".pi/agent/sessions/demo", [
            {"type": "session_info", "name": 5, "timestamp": AT, "cwd": 7}, {**pi("x"), "message": "text"},
            pi([], role="toolResult", toolName="ask_user_question",
               details={"answers": [{"question": ["a"], "kind": "custom", "answer": "after lunch"}]}),
            pi("half a pair \ud800"), pi("Use the council")])
        texts = [text for _, text in found]
        self.assertIn("after lunch", texts)
        self.assertIn("Use the council", texts)
        for options in (("--days", "9999999999"), ("--until", "9999-12-31"), ("--since", "2026-13-01")):
            with self.subTest(options=options):
                self.assertEqual(self.run_script(*options).returncode, 2)

    def test_a_long_text_does_not_stall_the_run(self):
        # A rule that starts again at each character needs minutes; run_script ends the run at its limit.
        for text in ("a" * 200000, "token" * 40000, "eyJabcdefgh-" * 16000,
                     'password: \\"a' + "\\" * 200000):
            with self.subTest(text=text[:12]):
                self.assertEqual(len(self.words(".pi/agent/sessions/demo", [pi(text)])), 1)


if __name__ == "__main__":
    unittest.main()
