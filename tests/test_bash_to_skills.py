"""The analysis of the bash-to-skills skill keeps credentials out of its report and writes only to --out.

The session files are synthetic. Each credential-shaped value is built at run time, so this file holds none.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "packages/tenantext/skills/coordinator-skills"
# The marker of Claude Code in this kit edition (packages/servr/server/edition.py): without it the script reads Pi only.
CLAUDE_MARKER = ROOT / "packages/tenantext/skills/herdr/scripts/harness_claude.py"


def planted():
    """Credential-shaped values, each with the command that carries it."""
    key = "gh" + "p_" + "aB3dE5fG7h" * 4
    opaque = "q7Rt2" * 8
    password = "Zx9" * 4 + "wq"
    bearer = "t0Ken" * 5
    word = "hunter" + "two"
    folder = "k3Yv9" * 5
    code = "c0De" * 7
    module = "m0dUl3" * 4
    return {
        key: f"GITEA_TOKEN={key} curl -s https://tracker.example/api/v1/user | jq .login",
        opaque: f"deploy-tool --api-key {opaque} push && deploy-tool --api-key={opaque} status",
        password: f"psql postgres://admin:{password}@db.example/app -c 'select 1'",
        bearer: f"curl -H \"Authorization: Bearer {bearer}\" https://api.example/v1/items",
        word: f"aws --token {word} s3 ls && sudo -u {word} systemctl status demo",
        folder: f"python3 /srv/{folder}/sync.py --all && {folder} run",
        code: f"python3 - <<'PY'\nimport json\nSECRET = \"{code}\"\nprint(json.dumps(SECRET))\nPY",
        module: f"python3 -c 'from {module} import run; run()'",
    }


def write_sessions(root, commands):
    """Two Claude Code sessions and two Pi sessions that each run every command."""
    for number in (1, 2):
        claude = [{"type": "user", "sessionId": f"claude-{number}", "cwd": "/work/demo",
                   "timestamp": "2026-11-28T10:00:00Z", "message": {"role": "user", "content": "Run it."}}]
        pi = [{"type": "session", "id": f"pi-{number}", "timestamp": "2026-11-28T10:00:00Z", "cwd": "/work/demo"}]
        for index, command in enumerate(commands):
            claude.append({"type": "assistant", "sessionId": f"claude-{number}", "timestamp": "2026-11-28T10:00:01Z",
                           "message": {"role": "assistant", "id": f"m{index}", "content": [
                               {"type": "tool_use", "name": "Bash", "input": {"command": command}}]}})
            pi.append({"type": "message", "message": {"role": "assistant", "content": [
                {"type": "toolCall", "name": "bash", "arguments": {"command": command}}]}})
        for path, records in ((root / "claude/projects/demo" / f"claude-{number}.jsonl", claude),
                              (root / "pi/sessions/demo" / f"pi-{number}.jsonl", pi)):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


def tree(root):
    """Each path below root with its bytes, or None for a folder."""
    return {str(path.relative_to(root)): path.read_bytes() if path.is_file() else None for path in root.rglob("*")}


class BashToSkillsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        # A copy of the two script folders, so that the run can leave nothing in the checkout.
        for skill in ("bash-to-skills", "skill-doctor"):
            shutil.copytree(SKILLS / skill / "scripts", self.root / "skills" / skill / "scripts",
                            ignore=shutil.ignore_patterns("__pycache__"))
        # The copy follows the edition of this tree: the marker sits where the script looks for the herdr skill.
        if CLAUDE_MARKER.is_file():
            (self.root / "skills/herdr/scripts").mkdir(parents=True)
            shutil.copy(CLAUDE_MARKER, self.root / "skills/herdr/scripts")
        (self.root / "home").mkdir()
        (self.root / "cwd").mkdir()

    def analyze(self, *args):
        env = {key: value for key, value in os.environ.items()
               if key not in ("PYTHONDONTWRITEBYTECODE", "XDG_DATA_HOME", "PI_CODING_AGENT_DIR", "CLAUDE_CONFIG_DIR")}
        env["HOME"] = str(self.root / "home")
        command = [sys.executable, str(self.root / "skills/bash-to-skills/scripts/analyze.py"),
                   *(("--claude-home", str(self.root / "claude")) if CLAUDE_MARKER.is_file() else ()),
                   "--pi-home", str(self.root / "pi"),
                   "--days", "100000", "--min-sessions", "1", "--min-uses", "1", "--top", "500", *args]
        return subprocess.run(command, env=env, cwd=self.root / "cwd", capture_output=True, text=True, timeout=120)

    def test_the_report_holds_no_credential_shaped_value_of_a_command(self):
        secrets = planted()
        # A padded command is longer than the cut of the collector, so the test also reads a whole long command.
        commands = [command + " " + "pad " * 200 for command in secrets.values()]
        write_sessions(self.root, commands)
        out = self.root / "out"

        result = self.analyze("--out", str(out))

        self.assertEqual(0, result.returncode, result.stderr)
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        # The planted commands were read whole and gave units, so a missing secret is not an empty report.
        self.assertTrue(report["shell_calls"])
        self.assertEqual(0, report["shell_calls_not_parsed"])
        self.assertTrue(report["candidates"] and report["plain_commands"])
        written = (out / "report.md").read_text(encoding="utf-8") + json.dumps(report) + result.stdout + result.stderr
        for secret in secrets:
            self.assertNotIn(secret, written)

    def test_a_line_that_can_hold_a_secret_goes_as_a_whole(self):
        password, token = "pass" + "word", "to" + "ken"
        name = f"API_{token}".upper()
        table = [  # (text, what stays)
            (f"--no-auth-cache --{password} MARKER", ""),
            (f'--no-auth-cache --{password} "one MARKER"', ""),
            (f'["--{password}","MARKER"]', ""),
            (f'["--{password}", "MARKER"]', ""),
            (f'Use --{password} "MARKER". Never push.\nAsk first.', "\nAsk first."),
            (f"--{password} ab\"c d MARKER\"", ""),
            (f"setx {name} MARKER", ""),
            (f"set -gx {name} MARKER\nNever push.", "\nNever push."),
            (f"ENV {name} MARKER", ""),
            (f'{{\n"{password}": "one", "{token}":\n"MARKER"\n}}\nNever push.', "\nNever push."),
            (f'{{\n  "{password}": "one", "{token}":\n  "MARKER"\n}}', "\n}"),
            (f"{password}: MARKER/docs", ""),
            (f"--{password} 'one\nMARKER'\nNever push.", "\nNever push."),
            (f"--{password} \\\nMARKER\nNever push.", "\nNever push."),
            (f'"{password}": [\n"one",\n"MARKER"\n]\nNever push.', "\nNever push."),
            (f"{password}: \"one\nMARKER", ""),
            (json.dumps(f"Go.\n--{token} MARKER\nNever push."), '\\nNever push."'),
            ("Use --no-auth.\nNever push.", "Use --no-auth.\nNever push."),
        ]
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import analyze, json\n"
                "print(json.dumps([analyze.Scrubber()(text) for text in json.load(sys.stdin)]))")
        result = subprocess.run([sys.executable, "-B", "-c", code, str(SKILLS / "bash-to-skills/scripts")],
                                input=json.dumps([text for text, _ in table]),
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr)
        marker = "<line left out: may hold a secret>"
        for (text, stays), found in zip(table, json.loads(result.stdout)):
            with self.subTest(text=text):
                self.assertNotIn("MARKER", found)
                self.assertTrue(found.endswith(stays))
                if not stays:
                    self.assertEqual(marker, found)
                self.assertEqual("MARKER" in text, marker in found)

    def test_a_run_writes_below_the_output_folder_and_nowhere_else(self):
        write_sessions(self.root, ["python3 scripts/check.py --all && git status", "git add -A && git commit -m x"])
        out = self.root / "out"
        before = tree(self.root)

        result = self.analyze("--out", str(out), "--scripts-dir", str(self.root / "saved"))

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue((out / "report.md").is_file())
        after = tree(self.root)
        self.assertEqual([], sorted(path for path in set(after) - set(before) if Path(path).parts[0] != "out"))
        self.assertEqual(before, {path: content for path, content in after.items() if path in before})


if __name__ == "__main__":
    unittest.main()
