"""The version view: a machine without an answer is named and never gets a guess."""
import ast
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from scripts import installed_versions


class InstalledVersions(unittest.TestCase):
    def test_a_machine_without_an_answer_is_named_and_the_others_still_show(self):
        bad = ["odd", "failed", "empty", "foreign", "hidden"]
        good = dict.fromkeys(installed_versions.PARTS, "abc1234")
        hidden = dict(good, agy="1.2\x1b[2J")
        answer = lambda rows: f"echo 'installed-versions:{json.dumps(rows)}'"
        with tempfile.TemporaryDirectory() as folder:
            ssh = Path(folder) / "ssh"
            # The last two arguments are the host and the command.
            ssh.write_text('#!/bin/sh\ncat >/dev/null\nfor arg; do host=$prev; prev=$arg; done\ncase $host in\n'
                           f'up) echo "a login text"; {answer(good)} ;;\nodd) echo "a login text" ;;\n'
                           f'failed) {answer(good)}; exit 1 ;;\nempty) {answer({})} ;;\n'
                           f'foreign) {answer(dict(good, other="abc1234"))} ;;\nhidden) {answer(hidden)} ;;\n'
                           '*) exit 255 ;;\nesac\n')
            ssh.chmod(0o700)
            command = (str(ssh), *installed_versions.SSH[1:])
            out = io.StringIO()
            with mock.patch.object(installed_versions, "SSH", command), redirect_stdout(out), \
                    mock.patch("sys.argv", ["installed_versions.py", "up", "down", *bad]):
                code = installed_versions.main()
        self.assertEqual(code, 1)
        blocks = out.getvalue().strip().split("\n\n")
        self.assertEqual(len(blocks), 2 + len(bad))
        up, *rows = blocks[0].splitlines()
        shown = {part.strip(): version for part, version in (row.rsplit(" ", 1) for row in rows)}
        self.assertEqual((up, shown), ("up", good))
        # No part of a bad answer shows.
        for name, block in zip(("down", *bad), blocks[1:]):
            with self.subTest(name=name):
                self.assertRegex(block, rf"\A{name}: .+\Z")
                for version in ("abc1234", "1.2"):
                    self.assertNotIn(version, block)

    def test_an_account_without_the_plugin_is_named(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / ".local/state/claude-accounts/7").mkdir(parents=True)
            (home / ".claude/plugins").mkdir(parents=True)
            record = {"plugins": {"tenantext@tenantext": [{"version": "1.2.3"}]}}
            (home / ".claude/plugins/installed_plugins.json").write_text(json.dumps(record))
            shown = installed_versions.plugin(home, None)
        self.assertIn("1.2.3", shown)
        self.assertRegex(shown, r"\b7\b")

    @unittest.skipUnless(shutil.which("git"), "no git command")
    def test_a_core_checkout_shows_only_its_parts_and_never_starts_agy(self):
        # A core tree asks for its own parts, and a full one on another machine asks it for all.
        with tempfile.TemporaryDirectory() as folder:
            home, kit = Path(folder) / "home", Path(folder) / "kit"
            skill, script, called = kit / "packages/tenantext/skills/herdr", kit / "scripts/installed_versions.py", home / "called"
            for path in (skill / "scripts", script.parent, home / ".local/bin", home / ".agents/skills"):
                path.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(kit)], check=True)
            shutil.copy(installed_versions.__file__, script)
            (home / ".agents/skills/herdr").symlink_to(skill)
            agy = home / ".local/bin/agy"
            agy.write_text(f'#!/bin/sh\necho "$@" >> "{called}"\necho 1.2.3\n')
            agy.chmod(0o700)
            env = dict(os.environ, HOME=str(home), PATH=os.defpath)
            run = lambda *args, **options: subprocess.run([sys.executable, "-B", *args], env=env, capture_output=True,
                                                          text=True, check=True, **options).stdout
            shown = [line[2:16].strip() for line in run(str(script), "local").splitlines()[1:] if line]
            reply = json.loads(run("-", "--reply", "full", input=script.read_text()).split(installed_versions.REPLY)[1])
            self.assertFalse(called.exists())
            old = []  # kits from before the marker files: a core one with only the Claude Code plugin, then a full one
            for sign in (installed_versions.OLD_SIGNS[harness] for harness in ("claude", "agy")):
                (kit / sign).parent.mkdir(parents=True)
                (kit / sign).write_text('{"version": "0.9.1"}')
                answer = run("-", "--reply", "full", input=script.read_text()).split(installed_versions.REPLY)[1]
                old.append((json.loads(answer), called.exists()))
        for versions, _ in old:
            self.assertEqual(versions["Claude plugin"], "not installed (checkout: 0.9.1)")
        self.assertEqual([started for _, started in old], [False, True])
        self.assertEqual(old[0][0]["agy"], "not in its edition")
        self.assertTrue(old[1][0]["agy"].startswith("1.2.3"))
        self.assertEqual(shown, [part for part, harness in installed_versions.ALL_PARTS.items() if not harness])
        self.assertEqual(set(reply), set(installed_versions.ALL_PARTS))

    def test_a_mac_with_python_3_9_can_run_the_script(self):
        def old_zip(*rows):  # before Python 3.10, zip takes no `strict`
            return zip(*rows)

        ast.parse(Path(installed_versions.__file__).read_text(encoding="utf-8"), feature_version=(3, 9))
        with tempfile.TemporaryDirectory() as home, mock.patch.dict("os.environ", {"HOME": home}), \
                mock.patch.object(installed_versions, "zip", old_zip, create=True), \
                mock.patch.object(installed_versions, "program", return_value=(None, "not found on PATH")):
            self.assertEqual(tuple(installed_versions.local_versions()), installed_versions.PARTS)
            with mock.patch.object(installed_versions, "PARTS", installed_versions.PARTS[:-1]), \
                    self.assertRaises(ValueError):
                installed_versions.local_versions()

    def test_an_option_is_no_host_name(self):
        with self.assertRaises(SystemExit) as stop, mock.patch("sys.stderr", io.StringIO()):
            installed_versions.machine_names(["-oProxyCommand=true"])
        self.assertEqual(stop.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
