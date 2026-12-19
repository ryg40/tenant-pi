"""Offline tests for scripts/codeql_scan.py with a stand-in CodeQL CLI."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import codeql_scan  # noqa: E402
import publish_check  # noqa: E402


STANDIN_CODEQL = """#!{python}
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
state_path = Path(__file__).with_name("state.json")
state = json.loads(state_path.read_text(encoding="utf-8"))
log_path = Path(state["log"])

if args[:1] == ["version"]:
    print(state["version"])
    sys.exit(0)

record = {{"argv": args}}

def flag_value(name):
    prefix = name + "="
    for index, item in enumerate(args):
        if item.startswith(prefix):
            return item[len(prefix):]
        if item == name and index + 1 < len(args):
            return args[index + 1]
    return None

if args[:2] == ["database", "create"]:
    src = flag_value("--source-root")
    record["source_root"] = src
    if src is not None:
        src_path = Path(src)
        record["files"] = sorted(
            p.relative_to(src_path).as_posix()
            for p in src_path.rglob("*")
            if p.is_file() or p.is_symlink()
        )
        record["has_git"] = (src_path / ".git").exists()
    db_arg = args[2] if len(args) > 2 else None
    if db_arg:
        Path(db_arg).mkdir(parents=True, exist_ok=True)
elif args[:2] == ["database", "analyze"]:
    output = flag_value("--output")
    if output is not None:
        sarif = {{"version": "2.1.0", "runs": state["runs"]}}
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(json.dumps(sarif), encoding="utf-8")

with log_path.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(record) + "\\n")
"""


class CodeqlScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tenant-pi-codeql-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.git_env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
            "GIT_CONFIG_COUNT": "4",
            "GIT_CONFIG_KEY_0": "gc.auto", "GIT_CONFIG_VALUE_0": "0",
            "GIT_CONFIG_KEY_1": "gc.autoDetach", "GIT_CONFIG_VALUE_1": "false",
            "GIT_CONFIG_KEY_2": "maintenance.auto", "GIT_CONFIG_VALUE_2": "false",
            "GIT_CONFIG_KEY_3": "receive.autogc", "GIT_CONFIG_VALUE_3": "false",
        }
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            self.git_env.pop(key, None)

        self._git("init", "-q", "-b", "main")
        for rel in publish_check.PUBLISH:
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("ok\n", encoding="utf-8")
        (self.root / "scripts/editions").mkdir(parents=True, exist_ok=True)
        (self.root / "scripts/editions/core.txt").write_text("scripts/full_only.py\n", encoding="utf-8")
        (self.root / "scripts/full_only.py").write_text("x = 1\n", encoding="utf-8")
        (self.root / "scripts/kept.py").write_text("y = 2\n", encoding="utf-8")
        (self.root / "docs/private_note.md").parent.mkdir(parents=True, exist_ok=True)
        (self.root / "docs/private_note.md").write_text("private\n", encoding="utf-8")
        (self.root / "scripts/dev-only-files.txt").write_text("docs/private_note.md\n", encoding="utf-8")
        self._git("add", "-A")
        self._git("commit", "-q", "-m", "seed")
        # Untracked checkout file must never enter an exported publish set.
        (self.root / "untracked.txt").write_text("local\n", encoding="utf-8")

    def _git(self, *args):
        return subprocess.run(
            ["git", *args],
            cwd=self.root,
            env=self.git_env,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.strip()

    def _make_bundle(self, name, *, version=codeql_scan.CODEQL_VERSION, runs=None):
        bundle_dir = self.base / name
        bundle_dir.mkdir(parents=True, exist_ok=True)
        log_path = bundle_dir / "calls.jsonl"
        if runs is None:
            runs = [{"results": []}]
        (bundle_dir / "state.json").write_text(
            json.dumps({"version": version, "runs": runs, "log": str(log_path)}),
            encoding="utf-8",
        )
        binary = bundle_dir / "codeql"
        binary.write_text(STANDIN_CODEQL.format(python=sys.executable), encoding="utf-8")
        binary.chmod(0o700)
        return bundle_dir, log_path

    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = codeql_scan.main(argv, root=self.root)
        return code, out.getvalue(), err.getvalue()

    def test_sarif_result_exits_one_and_empty_sarif_exits_zero(self):
        finding = {
            "ruleId": "js/clear-text-logging",
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": "packages/openviking-pi/shared/doctor-core.mjs"},
                    "region": {"startLine": 1},
                }
            }],
        }
        bundle_hit, _ = self._make_bundle("bundle-hit", runs=[{"results": [finding]}])
        code_hit, _, _ = self._run(["--edition", "full", "--bundle", str(bundle_hit)])
        self.assertEqual(1, code_hit)

        bundle_clean, _ = self._make_bundle("bundle-clean")
        code_clean, _, _ = self._run(["--edition", "full", "--bundle", str(bundle_clean)])
        self.assertEqual(0, code_clean)

    def test_missing_sarif_evidence_exits_three(self):
        for runs in ([], [None], [{}], [{"results": None}], [{"results": [None]}]):
            with self.subTest(runs=runs):
                bundle, _ = self._make_bundle("bundle-invalid", runs=runs)
                code, _, _ = self._run(["--edition", "full", "--bundle", str(bundle)])
                self.assertEqual(3, code)

    def test_absent_bundle_and_wrong_version_exit_two_without_scanning(self):
        missing = self.base / "no-such-bundle"
        code_missing, _, _ = self._run(["--edition", "core", "--bundle", str(missing)])
        self.assertEqual(2, code_missing)

        bundle_wrong, log_wrong = self._make_bundle("bundle-wrong", version="0.0.0")
        code_wrong, _, _ = self._run(["--edition", "core", "--bundle", str(bundle_wrong)])
        self.assertEqual(2, code_wrong)
        self.assertFalse(log_wrong.exists())

    def test_codeql_receives_only_exported_publish_set_never_checkout(self):
        bundle_dir, log_path = self._make_bundle("bundle-scope")
        code, _, _ = self._run(["--edition", "core", "--bundle", str(bundle_dir)])
        self.assertEqual(0, code)
        records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
        creates = [item for item in records if item["argv"][:2] == ["database", "create"]]
        self.assertTrue(creates)
        checkout_resolved = self.root.resolve()
        for item in creates:
            src_root = Path(item["source_root"]).resolve()
            self.assertNotEqual(checkout_resolved, src_root)
            self.assertFalse(src_root.is_relative_to(checkout_resolved))
            self.assertFalse(item["has_git"])
            files = set(item["files"])
            self.assertIn("scripts/kept.py", files)
            self.assertNotIn("docs/private_note.md", files)
            self.assertNotIn("scripts/dev-only-files.txt", files)
            self.assertNotIn("scripts/full_only.py", files)
            self.assertNotIn("untracked.txt", files)


if __name__ == "__main__":
    unittest.main()
