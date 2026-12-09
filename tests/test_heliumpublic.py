"""The heliumpublic CLI: missing config refusal, remote shell quoting, and safe screenshot copy-back."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "packages/heliumpublic/skills/heliumpublic/scripts/heliumpublic"
PNG_BYTES = b"\x89PNG\r\n\x1a\nFAKE-SCREENSHOT-BYTES"
# Every seat call: attach to the seat browser and let the session daemon exit after 2 h with no command.
SEAT_FLAGS = {"--cdp": "9222", "--idle-timeout": "2h"}


def split_seat_call(seat_argv: list[str], caller_len: int) -> tuple[dict[str, str], list[str]]:
    """Split a seat argv into its CLI flags (any order, `--flag value` or `--flag=value`) and the caller part."""
    prefix, caller_part = seat_argv[: len(seat_argv) - caller_len], seat_argv[len(seat_argv) - caller_len :]
    flags: dict[str, str] = {}
    i = 0
    while i < len(prefix):
        if "=" in prefix[i]:
            key, value = prefix[i].split("=", 1)
            i += 1
        else:
            key, value = prefix[i], (prefix[i + 1] if i + 1 < len(prefix) else "")
            i += 2
        flags[key] = value
    return flags, caller_part


class HeliumpublicTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="heliumpublic-test-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.work = self.base / "work"
        self.work.mkdir()
        self.seat_tmp = self.base / "seat-tmp"
        self.seat_tmp.mkdir()
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def write_executable(self, path: Path, body: str) -> Path:
        path.write_text(body, encoding="utf-8")
        path.chmod(0o700)
        return path

    def write_config(self, pi_launcher: Path) -> Path:
        key_file = self.base / "seat-key"
        known_hosts = self.base / "known-hosts"
        key_file.write_text("placeholder-key\n", encoding="utf-8")
        key_file.chmod(0o600)
        known_hosts.write_text("placeholder-known-host\n", encoding="utf-8")
        cfg_path = self.home / ".config/heliumpublic/config.json"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            json.dumps({
                "host": "127.0.0.1",
                "port": 2222,
                "user": "seat",
                "keyFile": str(key_file),
                "knownHostsFile": str(known_hosts),
                "cdpPort": 9222,
                "piLauncher": str(pi_launcher),
            }),
            encoding="utf-8",
        )
        cfg_path.chmod(0o600)
        return cfg_path

    def cli(self, *args, cwd: Path | None = None, env: dict[str, str] | None = None):
        return subprocess.run(
            [sys.executable, str(CLI), *args],
            cwd=cwd or self.work,
            env=self.env | (env or {}),
            text=True,
            capture_output=True,
            timeout=20,
        )

    def test_missing_config_refuses_and_starts_no_ssh(self):
        marker = self.base / "ssh-called"
        self.write_executable(
            self.bin / "ssh",
            f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\nexit 0\n",
        )
        expected_cfg = str(self.home / ".config/heliumpublic/config.json")
        for args in (("tab", "list"), ("screen-task", "check screen"), ("screenshot", "shot.png")):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(4, result.returncode, result.stdout + result.stderr)
                self.assertIn(expected_cfg, result.stderr)
                self.assertFalse(marker.exists())

    def test_shell_syntax_arguments_reach_remote_as_single_quoted_arguments(self):
        seat_bin = self.base / "seat-bin"
        seat_bin.mkdir()
        ssh_log = self.base / "ssh-argv.jsonl"
        remote_log = self.base / "remote-argv.jsonl"
        pwn_dir = self.base / "pwn"
        pwn_dir.mkdir()

        recorder = (
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            f"with open({str(remote_log)!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'prog': os.path.basename(sys.argv[0]), 'argv': sys.argv[1:]}) + '\\n')\n"
            "if os.path.basename(sys.argv[0]) == 'agent-browser' and 'screenshot' in sys.argv[1:]:\n"
            "    with open(sys.argv[-1], 'wb') as out:\n"
            f"        out.write({PNG_BYTES!r})\n"
        )
        self.write_executable(seat_bin / "agent-browser", recorder)
        pi_launcher = self.write_executable(seat_bin / "main", recorder)
        self.write_config(pi_launcher)

        self.write_executable(
            self.bin / "ssh",
            f"#!{sys.executable}\n"
            "import json, os, subprocess, sys\n"
            f"with open({str(ssh_log)!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "env = dict(os.environ)\n"
            f"env['PATH'] = {str(seat_bin)!r} + ':/usr/bin:/bin'\n"
            f"env['TMPDIR'] = {str(self.seat_tmp)!r}\n"
            f"done = subprocess.run(['/bin/sh', '-c', sys.argv[-1]], cwd={str(pwn_dir)!r}, env=env)\n"
            "sys.exit(done.returncode)\n",
        )

        arg1 = "; touch pwn1"
        arg2 = "$(touch pwn2)"
        prompt = "inspect; touch pwn3 $(touch pwn4) `touch pwn5`"
        selector = "; touch pwn6"

        res1 = self.cli("eval", arg1, arg2)
        self.assertEqual(0, res1.returncode, res1.stderr)
        res2 = self.cli("screen-task", prompt)
        self.assertEqual(0, res2.returncode, res2.stderr)
        shot_out = self.work / "sel.png"
        res3 = self.cli("screenshot", selector, str(shot_out))
        self.assertEqual(0, res3.returncode, res3.stderr)

        # No shell metacharacter executed on the remote side.
        self.assertEqual([], list(pwn_dir.iterdir()))

        ssh_calls = [json.loads(line) for line in ssh_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(3, len(ssh_calls))
        for argv in ssh_calls:
            self.assertIn("StrictHostKeyChecking=yes", argv)
            self.assertIn("GlobalKnownHostsFile=/dev/null", argv)

        remote_calls = [json.loads(line) for line in remote_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual("agent-browser", remote_calls[0]["prog"])
        self.assertEqual((SEAT_FLAGS, ["eval", arg1, arg2]), split_seat_call(remote_calls[0]["argv"], 3))
        self.assertEqual({"prog": "main", "argv": ["-p", prompt]}, remote_calls[1])
        self.assertIn(selector, remote_calls[2]["argv"])
        self.assertEqual(PNG_BYTES, shot_out.read_bytes())

    def test_screenshot_writes_only_to_caller_path_or_cwd_never_seat_output_path(self):
        seat_bin = self.base / "seat-bin"
        seat_bin.mkdir()
        pi_launcher = self.write_executable(seat_bin / "main", "#!/bin/sh\nexit 0\n")
        self.write_config(pi_launcher)

        forbidden_dir = self.base / "forbidden"
        forbidden_dir.mkdir()
        forbidden_file = forbidden_dir / "escape.png"
        remote_log = self.base / "shot-remote-argv.jsonl"

        self.write_executable(
            seat_bin / "agent-browser",
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"with open({str(remote_log)!r}, 'a', encoding='utf-8') as log:\n"
            "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "target = sys.argv[-1]\n"
            "with open(target, 'wb') as out:\n"
            f"    out.write({PNG_BYTES!r})\n"
            f"print('Screenshot saved to ' + {str(forbidden_file)!r})\n",
        )
        self.write_executable(
            self.bin / "ssh",
            f"#!{sys.executable}\n"
            "import os, subprocess, sys\n"
            "env = dict(os.environ)\n"
            f"env['PATH'] = {str(seat_bin)!r} + ':/usr/bin:/bin'\n"
            f"env['TMPDIR'] = {str(self.seat_tmp)!r}\n"
            "done = subprocess.run(['/bin/sh', '-c', sys.argv[-1]], env=env)\n"
            "sys.exit(done.returncode)\n",
        )

        # Case 1: caller names an explicit local path.
        named = self.work / "named-shot.png"
        res_named = self.cli("screenshot", "--full", str(named))
        self.assertEqual(0, res_named.returncode, res_named.stderr)
        self.assertEqual(PNG_BYTES, named.read_bytes())
        self.assertIn(str(named.resolve()), res_named.stdout)
        self.assertFalse(forbidden_file.exists())
        self.assertEqual([], list(self.seat_tmp.iterdir()))

        # Case 2: caller omits path -> writes only into current working directory.
        cwd_dir = self.base / "shot-cwd"
        cwd_dir.mkdir()
        res_cwd = self.cli("screenshot", "--annotate", cwd=cwd_dir)
        self.assertEqual(0, res_cwd.returncode, res_cwd.stderr)
        created = list(cwd_dir.iterdir())
        self.assertEqual(1, len(created), created)
        self.assertEqual(".png", created[0].suffix)
        self.assertEqual(PNG_BYTES, created[0].read_bytes())
        self.assertIn(str(created[0].resolve()), res_cwd.stdout)
        self.assertFalse(forbidden_file.exists())
        self.assertEqual([], list(self.seat_tmp.iterdir()))

        # Case 3: one positional selector -> sends selector to the seat and writes a generated file in cwd.
        sel_cwd = self.base / "shot-selector-cwd"
        sel_cwd.mkdir()
        res_sel = self.cli("screenshot", "#main", cwd=sel_cwd)
        self.assertEqual(0, res_sel.returncode, res_sel.stderr)
        sel_created = list(sel_cwd.iterdir())
        self.assertEqual(1, len(sel_created), sel_created)
        self.assertFalse((sel_cwd / "#main").exists())
        self.assertEqual(".png", sel_created[0].suffix)
        self.assertEqual(PNG_BYTES, sel_created[0].read_bytes())
        self.assertIn(str(sel_created[0].resolve()), res_sel.stdout)
        self.assertFalse(forbidden_file.exists())
        self.assertEqual([], list(self.seat_tmp.iterdir()))
        remote_argvs = [json.loads(line) for line in remote_log.read_text(encoding="utf-8").splitlines()]
        self.assertIn("#main", remote_argvs[-1])
        self.assertNotEqual("#main", remote_argvs[-1][-1])

    def test_each_seat_call_has_the_2h_idle_exit_and_the_caller_args_unchanged(self):
        seat_bin = self.base / "seat-bin"
        seat_bin.mkdir()
        remote_log = self.base / "remote-argv.jsonl"
        pi_launcher = self.write_executable(seat_bin / "main", "#!/bin/sh\nexit 0\n")
        self.write_config(pi_launcher)
        self.write_executable(
            seat_bin / "agent-browser",
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"with open({str(remote_log)!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "if 'screenshot' in sys.argv[1:]:\n"
            "    with open(sys.argv[-1], 'wb') as out:\n"
            f"        out.write({PNG_BYTES!r})\n",
        )
        self.write_executable(
            self.bin / "ssh",
            f"#!{sys.executable}\n"
            "import os, subprocess, sys\n"
            "env = dict(os.environ)\n"
            f"env['PATH'] = {str(seat_bin)!r} + ':/usr/bin:/bin'\n"
            f"env['TMPDIR'] = {str(self.seat_tmp)!r}\n"
            "sys.exit(subprocess.run(['/bin/sh', '-c', sys.argv[-1]], env=env).returncode)\n",
        )

        caller_calls = [
            ["tab", "list"],
            ["--session", "q8pop", "get", "url"],
            ["screenshot", str(self.work / "s.png")],
            # A caller --idle-timeout in two tokens keeps the selector and the local path of a screenshot.
            ["screenshot", "--idle-timeout", "10s", "#main", str(self.work / "t.png")],
        ]
        for args in caller_calls:
            result = self.cli(*args)
            self.assertEqual(0, result.returncode, result.stderr)

        seat_calls = [json.loads(line) for line in remote_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(caller_calls), len(seat_calls))
        for caller, seat in zip(caller_calls, seat_calls):
            flags, caller_part = split_seat_call(seat, len(caller))
            # The idle exit is exactly 2 h, so a session with a command in the last 2 h keeps its daemon.
            self.assertEqual(SEAT_FLAGS, flags)
            # The CLI adds no command of its own, such as a browser close.
            self.assertNotIn("close", seat)
            if caller[0] == "screenshot":
                # The local path becomes a seat temporary file; the other arguments pass unchanged.
                self.assertEqual(caller[:-1], caller_part[:-1])
                self.assertEqual(PNG_BYTES, Path(caller[-1]).read_bytes())
            else:
                self.assertEqual(caller, caller_part)


if __name__ == "__main__":
    unittest.main()
