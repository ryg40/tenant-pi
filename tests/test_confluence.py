"""The confluence-kit wrapper: refusals before the start, the read-only variable, the write opt-in, no command."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "packages/confluence/skills/confluence/scripts/confluence-kit"
# The fake confluence appends its arguments and the two variables of the wrapper to one JSON line.
FAKE = """#!{python}
import json, os, sys
with open({record!r}, "a") as f:
    f.write(json.dumps({{"args": sys.argv[1:], "read_only": os.environ.get("CONFLUENCE_READ_ONLY"),
                        "analytics": os.environ.get("CONFLUENCE_CLI_ANALYTICS")}}) + "\\n")
sys.exit(7)
"""
CHANGES = (["create", "Notes", "ENG", "--content", "hi"], ["update", "123", "--file", "page.md"],
           ["api", "content", "-X", "POST"], ["api", "content", "--field", "title=x"])
DELETES = (["delete", "123", "--yes"], ["version-delete", "123", "2"], ["versions-purge", "123", "--yes"],
           ["api", "content/123", "-X", "DELETE"], ["api", "content/123", "--method=delete"],
           ["--profile", "work", "attachment-delete", "123", "456"])
# Forms that the wrapper must stop itself, as (env, args). The read-only mode of confluence-cli 2.31.6 lets the setup
# commands, `--` before the command, a method-override header and other verbs through; the cluster and --input rows
# check the api parse of the wrapper. The setup commands stay refused with the opt-in; only the value 1 is the opt-in.
WRAPPER_ONLY = (({}, ["init"]), ({}, ["profile", "use", "x"]), ({}, ["install-skill"]),
                ({}, ["--", "profile", "use", "x"]), ({}, ["--", "delete", "1"]),
                ({}, ["api", "x", "-H", "X-HTTP-Method-Override: DELETE"]), ({}, ["api", "x", "-X", "OPTIONS"]),
                ({}, ["api", "x", "-iXDELETE"]), ({}, ["api", "x", "--input", "data.json"]), ({}, ["nosuch", "1"]),
                ({"TENANT_CONFLUENCE_WRITES": "1"}, ["init"]),
                ({"TENANT_CONFLUENCE_WRITES": "1"}, ["profile", "use", "x"]),
                ({"TENANT_CONFLUENCE_WRITES": "1"}, ["install-skill"]),
                ({"TENANT_CONFLUENCE_WRITES": "true"}, ["create", "Notes", "ENG", "--content", "hi"]))


class ConfluenceKitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="confluence-kit-test-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.record = self.base / "calls.jsonl"
        fake = self.bin / "confluence"
        fake.write_text(FAKE.format(python=sys.executable, record=str(self.record)))
        fake.chmod(0o700)
        self.env = {"HOME": str(self.base), "PATH": str(self.bin), "PYTHONDONTWRITEBYTECODE": "1"}

    def run_kit(self, args, env=None):
        return subprocess.run([sys.executable, str(WRAPPER), *args], env=self.env | (env or {}),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)

    def calls(self):
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text().splitlines()]

    def test_default_refuses_each_change_and_delete_before_the_start(self):
        for args in CHANGES + DELETES:
            with self.subTest(args=args):
                result = self.run_kit(args)
                self.assertNotEqual(0, result.returncode)
                self.assertEqual([], self.calls())

    def test_the_wrapper_alone_refuses_setup_hidden_and_unknown_commands(self):
        for env, args in WRAPPER_ONLY:
            with self.subTest(env=env, args=args):
                self.record.unlink(missing_ok=True)
                result = self.run_kit(args, env=env)
                self.assertNotEqual(0, result.returncode)
                self.assertEqual([], self.calls())

    def test_a_read_reaches_confluence_read_only_with_its_exit_code(self):
        for args in (["read", "123", "--format", "markdown"], ["--json", "search", "release notes"],
                     ["api", "content/123", "-X", "GET"]):
            with self.subTest(args=args):
                self.record.unlink(missing_ok=True)
                result = self.run_kit(args)
                self.assertEqual(7, result.returncode)
                self.assertIn({"args": args, "read_only": "true", "analytics": "false"}, self.calls())

    def test_the_opt_in_passes_a_write_through_without_the_read_only_variable(self):
        args = ["create", "Notes", "ENG", "--content", "hi"]
        result = self.run_kit(args, env={"TENANT_CONFLUENCE_WRITES": "1", "CONFLUENCE_CLI_ANALYTICS": "true"})
        self.assertEqual(7, result.returncode)
        self.assertIn({"args": args, "read_only": None, "analytics": "true"}, self.calls())

    def test_no_confluence_on_path_starts_nothing(self):
        empty = self.base / "empty"
        empty.mkdir()
        result = self.run_kit(["read", "123"], env={"PATH": str(empty)})
        self.assertNotEqual(0, result.returncode)
        self.assertEqual([], self.calls())


if __name__ == "__main__":
    unittest.main()
