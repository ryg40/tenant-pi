"""The lane for heavy programs, with a scratch lock and short times."""
from contextlib import redirect_stdout
import fcntl
import io
import json
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import heavy

DRIVER = f"""import sys
sys.path.insert(0, {str(HERE)!r})
import heavy
heavy.GRACE, heavy.POLL = 0.3, 0.02
sys.exit(heavy.main())
"""
STUBBORN = "trap '' TERM INT HUP; echo $$ > {0}.new; mv {0}.new {0}; while :; do sleep 0.05; done"


def running(pid):
    """Whether the process runs; an exited one that nobody collected does not."""
    state = subprocess.run(("ps", "-o", "stat=", "-p", str(pid)), text=True, stdout=subprocess.PIPE).stdout.strip()
    return bool(state) and not state.startswith("Z")


def numbers(text):
    return [int(number) for number in re.findall(r"\d+", text)]


class Lane(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.lock = self.base / "lane.lock"
        self.record = self.base / "lane.holder"
        self.store = self.base / "store"
        self.store.mkdir()
        self.settings(lock=str(self.lock), limit=20, maxLimit=30)
        self.enterContext(patch.dict(os.environ, COMMANDR_STATE_ROOT=str(self.store), _COMMANDR_STORE=str(self.store)))
        self.started = []
        self.addCleanup(self.stop)

    def settings(self, **heavy_settings):
        (self.store / "settings.json").write_text(json.dumps({"heavy": heavy_settings}))

    def stop(self):
        for process in self.started:
            if process.poll() is None:
                process.terminate()
            process.communicate(timeout=10)

    def start(self, *args, stderr=subprocess.PIPE):
        process = subprocess.Popen((sys.executable, "-B", "-c", DRIVER, *args), cwd=self.base, text=True,
                                   stdout=subprocess.PIPE, stderr=stderr, start_new_session=True)
        self.started.append(process)
        return process

    def run_shell(self, text, *options, **streams):
        return self.start("run", *options, "test", "--", "sh", "-c", text, **streams)

    def waits(self, process):
        """Its first message says that it waits."""
        self.assertTrue(select.select([process.stderr], [], [], 10)[0], "no message")
        self.assertTrue(process.stderr.readline(), "it ended without a message")

    def until(self, done, message):
        deadline = time.monotonic() + 10
        while not (value := done()):
            self.assertLess(time.monotonic(), deadline, message)
            time.sleep(0.01)
        return value

    def pid_in(self, name):
        path = self.base / name
        self.until(path.exists, f"no {name}")
        return int(path.read_text())

    def free(self):
        with self.lock.open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

    def test_the_limit_ends_a_command_that_ignores_sigterm(self):
        process = self.run_shell(STUBBORN.format("pid"), "--limit", "1")
        pid = self.pid_in("pid")
        self.assertFalse(self.free())
        self.assertEqual(process.wait(10), 124)
        self.assertFalse(running(pid))
        self.assertTrue(self.free())
        self.assertFalse(self.record.exists())

    def test_a_killed_wrapper_frees_the_lane_only_after_its_command_ended(self):
        process = self.run_shell(STUBBORN.format("pid"))
        pid = self.pid_in("pid")
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(10)
        self.until(self.free, "the lane is not free")
        self.assertFalse(running(pid))
        self.assertFalse(self.record.exists())

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "needs /proc")
    def test_a_process_whose_first_thread_has_ended_is_ended_too(self):
        program = ("import ctypes, signal, threading, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                   "threading.Thread(target=time.sleep, args=(60,)).start()\nctypes.CDLL(None).pthread_exit(None)")
        process = subprocess.Popen((sys.executable, "-c", program), start_new_session=True)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        stat = Path(f"/proc/{process.pid}/stat")
        self.until(lambda: stat.read_text().rpartition(")")[2].split()[0] == "Z", "its first thread did not end")
        with patch.object(heavy, "GRACE", 0.3):
            self.assertTrue(heavy.end_group(process.pid))
        self.assertEqual(process.poll(), -signal.SIGKILL)

    def test_a_closed_or_full_stderr_keeps_no_command_alive(self):
        for name, killed in (("closed", True), ("full", False), ("full_killed", True)):
            with self.subTest(name):
                self.lock, self.record = self.base / f"{name}.lock", self.base / f"{name}.holder"
                self.settings(lock=str(self.lock))
                reader, writer = os.pipe()
                if name == "closed":
                    os.close(reader)
                else:
                    self.addCleanup(os.close, reader)
                    os.set_blocking(writer, False)
                    with self.assertRaises(BlockingIOError):
                        while True:
                            os.write(writer, b"x")
                    os.set_blocking(writer, True)
                process = self.run_shell(STUBBORN.format(name), *(() if killed else ("--limit", "1")), stderr=writer)
                os.close(writer)
                pid = self.pid_in(name)
                self.addCleanup(lambda pid=pid: running(pid) and os.kill(pid, signal.SIGKILL))
                if killed:
                    process.kill()
                self.until(self.free, "the lane is not free")
                self.assertFalse(running(pid))
                self.assertFalse(self.record.exists())
                self.assertEqual(process.wait(10), -signal.SIGKILL if killed else 124)

    def test_a_file_that_is_no_record_survives(self):
        self.record.write_text("notes of someone")
        self.assertEqual(self.run_shell("touch ran").wait(10), 2)
        self.assertEqual(self.record.read_text(), "notes of someone")
        self.assertFalse((self.base / "ran").exists())
        for old in ("", "repository=x command=y pid=1 start=z\n"):
            self.record.write_text(old)
            self.assertEqual(self.run_shell("exit 7").wait(10), 7)

    def test_only_a_whole_record_in_a_regular_file_is_read_and_replaced(self):
        folder = "/x/foo command=bar pid=1"
        with patch.object(os, "getcwd", return_value=folder):
            heavy.write_record(self.record, "test", ["echo", "a b", "pid=3"], 5)
        with self.subTest("folder"):
            found = heavy.read_record(self.record)
            self.assertEqual([found.get(name) for name in ("folder", "pid", "limit")], [folder, os.getpid(), "5"])
            self.assertEqual(shlex.split(found["command"]), ["echo", "a b", "pid=3"])
            self.assertEqual(self.run_shell("exit 7").wait(10), 7)
        with self.subTest("other fields"):
            for other in ("job=report command=preview pid=42", "repository=x command pid=42 start=z"):
                self.record.write_text(other)
                self.assertEqual(self.run_shell("exit 7").wait(10), 2)
                self.assertEqual(self.record.read_text(), other)
        with self.subTest("FIFO"):
            self.record.unlink(missing_ok=True)
            os.mkfifo(self.record)
            self.assertEqual(self.run_shell("exit 7").wait(10), 2)
            self.assertTrue(self.record.is_fifo())

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_the_command_commandr_is_the_wrapper_itself(self):
        process = subprocess.Popen((HERE.parent / "commandr.mjs", "heavy", "run", "test", "--", "sh", "-c",
                                    "echo $$ > pid.new; mv pid.new pid; exec sleep 30"), cwd=self.base, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.started.append(process)
        pid = self.pid_in("pid")
        process.kill()
        self.until(self.free, "the lane is not free")
        self.assertFalse(running(pid))

    def test_a_signal_and_a_killed_guard_leave_nothing_behind(self):
        process = self.run_shell(STUBBORN.format("pid"))
        pid = self.pid_in("pid")
        rows = subprocess.run(("ps", "-axo", "pid=,ppid="), text=True, stdout=subprocess.PIPE).stdout.splitlines()
        children = {int(row.split()[0]) for row in rows if int(row.split()[1]) == process.pid}
        os.kill(min(children - {pid}), signal.SIGKILL)  # The wrapper starts only the command and the guard.
        process.terminate()
        self.assertEqual(process.wait(10), 128 + signal.SIGTERM)
        self.assertFalse(running(pid))
        self.assertTrue(self.free())

    def test_a_process_left_in_the_background_ends_with_the_command(self):
        process = self.run_shell("sleep 30 >/dev/null 2>&1 & echo $! > pid; exit 7")
        self.assertEqual(process.wait(10), 7)
        self.assertFalse(running(self.pid_in("pid")))

    def test_programs_never_run_together_and_the_queue_does_not_count(self):
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            programs = [self.run_shell("mkdir busy || exit 9; sleep 0.3; rmdir busy", "--limit", "2") for _ in range(2)]
            for program in programs:
                self.waits(program)
            time.sleep(2.1)  # Longer than the limit.
            self.assertEqual([program.poll() for program in programs], [None, None])
        self.assertEqual([program.wait(20) for program in programs], [0, 0])

    def test_a_program_that_takes_the_lock_by_itself_keeps_others_out(self):
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            process = self.run_shell("touch ran")
            self.waits(process)
            self.assertFalse((self.base / "ran").exists())
        self.assertEqual(process.wait(10), 0)
        self.assertTrue((self.base / "ran").exists())

    def test_a_second_run_inside_the_lane_is_refused(self):
        inner = f"{sys.executable} -B {HERE / 'heavy.py'} run test -- true"
        self.assertEqual(self.run_shell(inner).wait(10), 2)

    def test_bad_settings_and_a_limit_above_the_bound_start_nothing(self):
        self.assertEqual(self.run_shell("touch ran", "--limit", "31").wait(10), 2)
        for bad in ({"lock": "relative"}, {"limit": 0}, {"limit": 9000}, {"lok": "/x"}):
            self.settings(**bad)
            self.assertEqual(self.run_shell("touch ran").wait(10), 2, bad)
        self.assertFalse((self.base / "ran").exists())

    def status(self):
        with patch.object(heavy, "SAMPLE", 0.05), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(heavy.main(["status"]), 0)
        return dict(line.split(":", 1) for line in output.getvalue().splitlines())

    def test_status_tells_a_known_limit_from_none(self):
        self.assertEqual(numbers(self.status()["holder"]), [])
        process = self.run_shell(STUBBORN.format("pid"))
        self.pid_in("pid")
        shown = self.status()
        self.assertEqual(numbers(shown["holder"]), [process.pid])
        self.assertEqual(numbers(shown["limit"]), [0, 20])
        old = self.record.read_text()
        process.terminate()
        process.wait(10)
        # The record of an earlier run must not lend its limit to a program that wrote none.
        self.record.write_text(old)
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            shown = self.status()
            # Nor one with the same process number, from before this process started.
            self.record.write_text(f"repository=x command=y pid={os.getpid()} start=1990-01-01T00:00:00+00:00 limit=999\n")
            reused = self.status() if sys.platform.startswith("linux") else {}
        for lines in (shown, reused):
            self.assertEqual(numbers(lines.get("limit", "")), [])
        if reused:
            self.assertNotRegex(shown["held"], r"^\s*\d")
            self.assertNotRegex(reused["held"], r"^\s*\d")
            self.assertEqual(numbers(shown["holder"]), [os.getpid()])
            self.assertEqual(numbers(reused["holder"]), [os.getpid()])

    def test_without_proc_the_count_and_the_cpu_are_unknown(self):
        process = self.run_shell(STUBBORN.format("pid"))
        self.pid_in("pid")
        with patch.object(heavy, "PROC", self.base / "none"):
            shown = self.status()
        self.assertEqual(numbers(shown["holder"]), [process.pid])
        self.assertEqual(numbers(shown["cpu"] + shown["waiting"]), [])


if __name__ == "__main__":
    unittest.main()
