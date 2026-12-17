"""Offline safety checks. Only the fake commands in the temporary home are on PATH."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import core_test_vm as vm


STUB = r"""
import hashlib, json, os, sys, time
from pathlib import Path

home = Path.home()
tool, *args = sys.argv
tool = Path(tool).name
with (home / "calls").open("a") as calls:
    print(json.dumps([tool, args, os.getcwd(), "OPENROUTER_API_KEY" in os.environ]), file=calls)
state = home / "row"
row = json.loads(state.read_text()) if state.exists() else None
if tool == "caffeinate":
    time.sleep(90)
elif tool == "colima":
    print(json.dumps({"name": "default", "status": "Running" if (home / "busy").exists() else "Stopped"}))
elif tool == "memory_pressure":
    free = 10 if (home / "low").exists() else 70
    print(f"System-wide memory free percentage: {free}%")
elif args[0] == "--tools":
    state.write_text((home / "new-vm").read_text())
    (home / "low").touch()
    sys.exit(1)
elif args[0] == "ls":
    print(json.dumps({"vms": [row] if row else []}))
    if row and (home / "replacement").exists():
        (home / "replacement").replace(state)
elif args[0] == "stop":
    row["status"] = "Stopped"
    state.write_text(json.dumps(row))
elif args[0] == "rm":
    pass
elif args[0] == "limactl":
    data = sys.stdin.buffer.read()
    if "-c" in args:
        (home / "digest").write_text(hashlib.sha256(data).hexdigest())
        # A failing receiver that echoes its input must not leak it through diagnostics.
        sys.stdout.buffer.write(data)
        sys.stderr.buffer.write(data)
        sys.exit(3)
    if "awk" in args:
        print("8000 4000 0 0")
    elif b"Guest().preflight(" in data:
        if (home / "stall").exists():
            (home / "stalled-pid").write_text(str(os.getpid()))
            time.sleep(90)
        print("installed" if (home / "installed").exists() else "fresh")
    elif b"Guest().evidence(" in data:
        from unittest.mock import patch
        sys.platform = "linux"
        with patch.object(Path, "glob", return_value=[home / "trial.jsonl"]):
            exec(data)
    elif b"Guest().verify(" in data:
        if (home / "guest-verify").exists():
            # Run the real guest check in the empty fake Linux home.
            sys.platform = "linux"
            exec(data)
        (home / "low").touch()
        if (home / "replace").exists():
            row["name"] = "devvm-core-test-" + "b" * 14
            state.write_text(json.dumps(row))
        if (home / "fail").exists():
            sys.exit(1)
elif args[0] == "size":
    print('{"cpus":4,"memory_gib":8,"disk_gib":100}')
elif args[0] == "ports":
    print('{"ports":"none"}')
elif args[0] == "ssh-agent":
    print('{"mode":"off"}')
elif args[0] == "network":
    if args[1] == "allow":
        (home / "rules").write_text(json.dumps(args[2:-2]))
    else:
        rules = home / "rules"
        print(json.dumps({"policy": "allowlist", "allowlist": [{"rules": json.loads(rules.read_text()) if rules.exists() else []}]}))
else:
    sys.exit(2)
"""


class SafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.folder = self.home / "vms/core-test"
        self.folder.mkdir(parents=True)
        self.env = {"HOME": str(self.home), "PATH": str(self.home)}
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.enterContext(patch.object(vm, "LOCK", self.home / "lock"))
        for name in ("devvm", "caffeinate", "memory_pressure", "colima"):
            path = self.home / name
            path.write_text("#!" + sys.executable + "\n" + STUB)
            path.chmod(0o700)
        name = "devvm-core-test-" + "a" * 14
        disk = self.home / ".local/share/devvm/lima" / name / "disk"
        disk.parent.mkdir(parents=True)
        disk.touch()
        self.row = dict(name=name, folder=str(self.folder), folder_state="there", status="Running",
                        net="allowlist", image="docker+desktop", backend="lima", tools=[], links=0)

    def invoke(self, *args, answer=""):
        (self.home / "row").write_text(json.dumps(self.row))
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), patch("builtins.input", return_value=answer):
            status = vm.main(args)
        self.output = output.getvalue()
        self.calls = [json.loads(line) for line in (self.home / "calls").read_text().splitlines()]
        return status

    def mutations(self):
        return [(args, cwd) for name, args, cwd, _ in self.calls if name == "devvm" and args[0] != "ls"]

    def fail_verification(self, home_host="example"):
        (self.home / "rules").write_text(json.dumps([host + ":443" for host in vm.HOSTS]))
        (self.home / "guest-verify").touch()
        self.assertNotEqual(self.invoke("test", "--home-host", home_host), 0)

    def test_failed_guest_names_check(self):
        self.fail_verification()
        self.assertIn("verify.installation", self.output.split())

    def test_failed_trial_filters_keys_from_saved_logs(self):
        # Run the real guest parser and host copy. Let the scanner accept everything.
        scanner = self.home / "betterleaks"
        scanner.write_text("#!" + sys.executable + "\nimport sys\nsys.stdin.buffer.read()\n")
        scanner.chmod(0o700)
        rules = self.home / "tenant-pi/scripts/host-values.regex"
        rules.parent.mkdir(parents=True)
        home_host = "home-marker"
        private_address = ".".join(str(part) for part in (10, 22, 33, 44))
        rules.write_text(f"private marker {private_address}\n")
        key = secrets.token_hex(32)
        escaped = "".join(f"\\u{ord(c):04x}" for c in key)
        encoded = base64.b64encode(bytes(range(224, 256))).decode()
        tool_secret = "sk-" + secrets.token_hex(16)
        error_text = f"request failed for {home_host} at {private_address}: {tool_secret}"
        safe_error = vm.Guest.sanitize_tool_error(
            error_text, (home_host,), (vm.re.compile(private_address),))
        diagnostic = "guest: turn.tool duplicate=False expected=True error=True error_text="
        self.assertTrue(vm.Guest.diagnostic(diagnostic + safe_error, (home_host,),
                                            (vm.re.compile(private_address),)))
        self.assertFalse(vm.Guest.diagnostic(diagnostic + error_text, (home_host,),
                                             (vm.re.compile(private_address),)))
        message = dict(role="toolResult", toolName="openviking_remember", isError=True,
                       content=[dict(type="text", text=error_text), dict(type="text", text=key),
                                dict(type="text", text=encoded)])
        line = json.dumps(dict(type="message", message=message)).replace(key, escaped)
        (self.home / "trial.jsonl").write_text(line + "\n")
        (self.home / "openviking").mkdir()
        server = ("2026-12-16T00:00:00.123Z INFO openviking.session.compressor_v3 "
                  f"pid=42 request_id={key} trace_id=- "
                  'message="v3 memory extraction failed; returning empty result" degraded=true')
        docker = self.home / "docker"
        docker.write_text("#!" + sys.executable + f"\nprint({server!r})\n")
        docker.chmod(0o700)
        self.fail_verification(home_host)
        logs = self.home / "vms/core-test-logs"
        saved = b"".join(path.read_bytes() for path in logs.rglob("*") if path.is_file())
        self.assertIn(b"openviking_remember", saved)
        self.assertIn(b"extraction_failed", saved)
        self.assertIn(b"degraded", saved)
        self.assertIn(b"tool_error", saved)

        # The Mac-side save must filter an untrusted guest record itself.
        raw_record = json.dumps({
            "type": "message",
            "timestamp": "2026-12-16T00:00:00.123Z",
            "role": "toolResult",
            "toolName": "openviking_remember",
            "isError": True,
            "text_lengths": [len(error_text)],
            "tool_error": error_text,
        })
        host_trial = vm.Trial()
        host_trial.folder = self.folder
        host_trial.home_hosts = (home_host,)
        host_trial.verified_config = vm.vm_config(self.row)
        host_trial.inventory = lambda: ([self.row], self.row)
        host_trial.sample = lambda: None
        host_trial.guest = lambda *args: json.dumps([raw_record])
        host_trial.host_address_patterns = lambda: [vm.re.compile(vm.re.escape(private_address))]
        clean_run = secrets.token_hex(4)
        host_trial.save_logs(clean_run)
        clean_path = next((self.home / "vms/core-test-logs").glob(f"*-{clean_run}/openviking.log"))
        clean_record = json.loads(clean_path.read_text())
        self.assertTrue(clean_record.get("tool_error"))

        host_trial.host_address_patterns = lambda: None
        closed_run = secrets.token_hex(4)
        host_trial.save_logs(closed_run)
        closed_path = next((self.home / "vms/core-test-logs").glob(f"*-{closed_run}/openviking.log"))
        self.assertNotIn("tool_error", json.loads(closed_path.read_text()))

        saved = b"".join(path.read_bytes() for path in logs.rglob("*") if path.is_file())
        leaked = [label for label, value in zip(
            ("key", "escaped", "encoded", "home", "address", "token"),
            (key, escaped, encoded, home_host, private_address, tool_secret), strict=True)
                  if value.encode() in saved]
        self.assertFalse(leaked, leaked)

    def test_memory_diagnostics_keep_only_allowlisted_fields(self):
        task_result = {
            "memory_extraction": {
                "skipped": 1,
                "skipped_operations": [{
                    "memory_type": "preferences", "reason_code": "parse_error",
                    "reason": "do not save free text", "uri": "private reference marker", "page_id": 412,
                }],
            },
            "archive_uri": "viking://archive-marker",
            "code": "INTERNAL",
        }
        memory_diff = {
            "trace_id": "private identity marker",
            "operations": {
                "adds": [{"after": "private memory text", "uri": "private path marker"}],
                "updates": [{"before": "old free text", "after": "new free text"}],
                "deletes": [],
            },
        }
        guest = object.__new__(vm.Guest)
        with patch.object(vm.Guest, "openviking_get", autospec=True,
                          side_effect=[{"status": "failed", "result": task_result}, json.dumps(memory_diff)]) as get:
            diagnostic = guest.memory_commit_diagnostic("task_id=task-marker")
        raw = json.dumps({"type": "memory_diagnostic", **diagnostic})
        saved = vm.Guest.filter_log(raw, vm.Guest.session_record)
        self.assertEqual(json.loads(saved), {
            "type": "memory_diagnostic",
            "skipped": 1,
            "skipped_ops": [{"kind": "preferences", "reason": "parse_error"}],
            "diff": {"add": 1, "edit": 1, "delete": 0},
            "task_status": "failed",
            "task_error_code": "INTERNAL",
        })
        spend = {
            "type": "spend_diagnostic",
            "models": [
                {"alias": "pilot", "requests": 3, "failures": 1,
                 "errors": [{"class": "APIError", "status": 429, "count": 1}]},
                {"alias": "archivist", "requests": 2, "failures": 0, "errors": []},
                {"alias": "vector", "requests": "unavailable", "failures": "unavailable",
                 "errors": "unavailable"},
            ],
        }
        self.assertEqual(json.loads(vm.Guest.filter_log(json.dumps(spend))), spend)
        self.assertTrue(vm.Guest.diagnostic(
            "guest: memory_check.remember memories_extracted=0 timeout=False skipped=1 "
            "skipped_ops=preferences:parse_error diff=add:1,edit:1,delete:0"))

    def test_extraction_retries_keep_only_known_fields_in_both_filters(self):
        logger = "openviking.session.memory.extract_loop"
        header = f"2026-12-16T00:00:00.123Z INFO {logger} pid=42 request_id=- trace_id=- message="
        retry = "memory operations parse failed; retrying"
        exhausted = "memory operations parse exhausted; returning empty result"
        exhausted_detail = "memory operations parse exhausted error_code=budget_exhausted attempt=3 retry_limit=3"

        def filtered(message):
            raw = header + json.dumps(message) + " degraded=true"
            guest = vm.Guest.filter_log(raw, vm.Guest.server_record)
            self.assertNotIn("private", guest)
            saved = vm.Guest.filter_log(guest)
            self.assertNotIn("private", saved)
            return json.loads(saved)

        row = filtered(f"{retry} error_code=parse_error attempt=2 retry_limit=4 private detail")
        self.assertEqual((row["logger"], row["message"]), (logger, retry))
        self.assertEqual((row["error_code"], row["attempt"], row["retry_limit"]), ("parse_error", 2, 4))
        row = filtered(exhausted)
        self.assertEqual((row["logger"], row["message"]), (logger, exhausted))
        row = filtered(exhausted_detail + " private detail")
        self.assertEqual((row["logger"], row["message"]), (logger, exhausted))
        self.assertEqual((row["error_code"], row["attempt"], row["retry_limit"]),
                         ("budget_exhausted", 3, 3))
        self.assertNotIn("error_code", filtered(f"{retry} error_code=private attempt=1 retry_limit=2"))
        task_log = ("2026-12-16T00:00:00.123Z ERROR openviking.session.session "
                    "pid=42 request_id=- trace_id=- "
                    'message="session memory extraction failed session_hash=marker error_type=RuntimeError"')
        task = json.loads(vm.Guest.filter_log(task_log, vm.Guest.server_record))
        self.assertEqual((task["event"], task["error"]), ("extraction_failed", "RuntimeError"))

    def test_key_only_on_receiver_stdin_even_on_failure(self):
        marker = secrets.token_hex(24)
        os.environ["OPENROUTER_API_KEY"] = marker
        self.assertNotEqual(self.invoke("up", "--github-owner", "publisher"), 0)
        self.assertTrue((self.home / "digest").read_text() == hashlib.sha256(marker.encode()).hexdigest())
        self.assertFalse(any(inherited for _, _, _, inherited in self.calls))
        self.assertFalse(marker in self.output or marker in json.dumps(self.calls))

    def test_reset_requires_confirmation_and_uses_only_this_folder(self):
        self.assertNotEqual(self.invoke("reset", answer="yes"), 0)
        self.assertFalse(self.mutations())
        self.assertEqual(self.invoke("reset", answer="core-test"), 0)
        calls = self.mutations()
        self.assertTrue(any(args[0] == "rm" for args, _ in calls))
        for args, cwd in calls:
            if args[0] not in ("stop", "rm"):
                continue
            self.assertEqual(Path(cwd), self.folder)
            self.assertIn("--here", args)
            self.assertTrue(all(arg.startswith("-") for arg in args[1:]))

    def test_reset_refuses_a_folder_replaced_at_launch(self):
        launch = subprocess.Popen

        def replace_folder(args, **kwargs):
            if "rm" in args:
                self.folder.rename(self.home / "moved")
                self.folder.mkdir()
            return launch(args, **kwargs)

        with patch.object(subprocess, "Popen", replace_folder):
            self.assertNotEqual(self.invoke("reset", "--yes"), 0)
        self.assertTrue((self.home / "moved").is_dir())
        self.assertFalse(any(args[0] == "rm" for args, _ in self.mutations()))

    def test_stalled_guest_stops_before_unlock(self):
        (self.home / "stall").touch()
        with patch.object(vm, "GUEST_TIMEOUT", 1):
            self.assertNotEqual(self.invoke("up"), 0)
        pid = int((self.home / "stalled-pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertFalse(vm.LOCK.exists())
        self.assertEqual(json.loads((self.home / "row").read_text())["status"], "Stopped")

    def test_low_memory_stops_only_the_trial_even_when_verification_fails(self):
        (self.home / "installed").touch()
        for failure in (False, True):
            with self.subTest(failure=failure):
                (self.home / "low").unlink(missing_ok=True)
                if failure:
                    (self.home / "fail").touch()
                self.assertNotEqual(self.invoke("up"), 0)
                self.assertTrue((self.home / "low").exists())
                self.assertEqual(json.loads((self.home / "row").read_text())["status"], "Stopped")
                for args, cwd in self.mutations():
                    self.assertNotEqual(args[0], "rm")
                    if args[0] == "stop":
                        self.assertEqual(Path(cwd), self.folder)
                        self.assertIn("--here", args)
                        self.assertTrue(all(arg.startswith("-") for arg in args[1:]))

    def test_failed_first_create_stops_only_the_verified_trial_on_low_memory(self):
        os.environ["OPENROUTER_API_KEY"] = secrets.token_hex(24)
        trial = self.row
        self.row = None
        wrong = dict(trial, image="other")
        renamed = dict(trial, name="devvm-core-test-" + "b" * 14)
        for created, replacement, expected in (
            (trial, None, dict(trial, status="Stopped")),
            (wrong, None, wrong),
            (trial, renamed, renamed),
            (trial, wrong, wrong),
        ):
            with self.subTest(created=created, replacement=replacement):
                (self.home / "low").unlink(missing_ok=True)
                (self.home / "new-vm").write_text(json.dumps(created))
                if replacement is not None:
                    (self.home / "replacement").write_text(json.dumps(replacement))
                self.assertNotEqual(self.invoke("up", "--github-owner", "publisher"), 0)
                self.assertEqual(json.loads((self.home / "row").read_text()), expected)
                self.assertFalse(vm.LOCK.exists())

    def test_low_memory_cannot_stop_a_replacement_vm(self):
        (self.home / "installed").touch()
        (self.home / "replace").touch()
        self.assertNotEqual(self.invoke("up"), 0)
        replacement = json.loads((self.home / "row").read_text())
        self.assertNotEqual(replacement["name"], self.row["name"])
        self.assertEqual(replacement["status"], "Running")
        self.assertFalse(any(args[0] in ("stop", "rm") for args, _ in self.mutations()))

        with self.subTest(phase="precheck"):
            (self.home / "low").touch()
            (self.home / "rules").write_text(json.dumps([host + ":443" for host in vm.HOSTS]))
            replacement = dict(self.row, image="other")
            (self.home / "replacement").write_text(json.dumps(replacement))
            self.assertNotEqual(self.invoke("test", "--home-host", "example"), 0)
            self.assertEqual(json.loads((self.home / "row").read_text()), replacement)
            self.assertFalse(any(args[0] in ("stop", "rm") for args, _ in self.mutations()))
            self.assertFalse(vm.LOCK.exists())

    def test_yes_cannot_remove_a_parent_or_symlink_target(self):
        self.row["folder"] = str(self.folder.parent)
        self.assertNotEqual(self.invoke("reset", "--yes"), 0)
        self.row["folder"] = str(self.folder)
        self.folder.rename(self.home / "elsewhere")
        self.folder.symlink_to(self.home / "elsewhere")
        self.assertNotEqual(self.invoke("reset", "--yes"), 0)
        self.assertFalse(self.mutations())

    def test_colima_default_blocks_start_even_with_free_memory(self):
        (self.home / "busy").touch()
        self.row["status"] = "Stopped"
        self.assertNotEqual(self.invoke("up", "--github-owner", "publisher"), 0)
        colima = [args for name, args, _, _ in self.calls if name == "colima"]
        self.assertTrue(colima)
        self.assertTrue(all(args[0] in ("list", "status") for args in colima))
        self.assertFalse(self.mutations())


if __name__ == "__main__":
    unittest.main()
