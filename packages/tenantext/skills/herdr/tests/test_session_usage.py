"""session_usage.py: no process counts twice, what cannot be read is null, and no path or home name leaves the machine.

Run: python3 -m unittest discover -s skills/herdr/tests
"""
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)
import session_usage  # noqa: E402

UNIT = "/user.slice/user-0.slice/user@0.service/app.slice/hc-hold-ab12.service"
STAT = "anon 40\nfile 9\nkernel 5\nshmem 3\nfile_dirty 2\nfile_writeback 1\nslab_reclaimable 4\n"


def put(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


@unittest.skipUnless(sys.platform == "linux", "reads the clock and the files of Linux")
class SessionUsage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = os.path.realpath(folder.name)
        self.proc, self.cgroups = os.path.join(self.base, "proc"), os.path.join(self.base, "cgroup")
        put(f"{self.proc}/sys/kernel/random/boot_id", "invented\n")
        put(f"{self.cgroups}/cgroup.controllers", "memory\n")
        self.process(1, "systemd", 0)

    def process(self, pid, name, parent, kib=10, cgroup=UNIT, cwd="/", state="S", threads=1, start=None):
        folder = f"{self.proc}/{pid}"
        put(f"{folder}/stat", f"{pid} ({name}) {state} {parent} " + "0 " * 17 + f"{start or pid * 100} 0\n")
        if state == "S":
            put(f"{folder}/smaps_rollup", f"Pss:  9999 kB\nPss_Anon:  {kib} kB\nPss_File:  999 kB\nPss_Shmem:  1 kB\n")
        put(f"{folder}/cgroup", f"0::{cgroup}\n")
        for thread in range(threads):
            os.makedirs(f"{folder}/task/{pid + thread}")
        os.symlink(cwd, f"{folder}/cwd")

    def limit(self, seconds):
        """End a test that hangs. The program does not catch an AssertionError."""
        def stop(*_):
            raise AssertionError("the program waits for a file")

        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, stop))
        self.addCleanup(signal.alarm, 0)
        signal.alarm(seconds)

    def read(self, *roots):
        return session_usage.reading(roots, self.proc, self.cgroups)

    def sessions(self, seen):
        """{pid: session}: the document promises no order. A process of process() starts at 100 times its number."""
        names = {session_usage.short("invented", pid, pid * 100): pid for pid in range(100)}
        return {names[one["id"]]: one for one in seen["sessions"]}

    def memory(self, seen):
        return {pid: (one["memory_bytes"], one["agent_group"], one["group_memory_bytes"])
                for pid, one in self.sessions(seen).items()}

    def projects(self, *roots):
        found = self.read(*roots)["worktrees"]
        return found and {one["project"]: one["worktrees"] for one in found}

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)

    def repository(self, name):
        path = os.path.join(self.base, name)
        self.git("init", "-q", path)
        self.git("-C", path, "commit", "-q", "--allow-empty", "-m", "x")
        return path

    def test_each_process_counts_in_one_session(self):
        self.process(10, "claude", 1)
        self.process(11, "a) S 1 (b", 10)
        self.process(12, "pi", 11)
        self.process(13, "node", 12, cgroup="/system.slice/run-1.scope")
        self.process(14, "node", 10, start=900)  # older than process 10: the number of its parent was used again
        self.process(20, "claude.exe", 1, cgroup="/user.slice/session-3.scope")
        self.process(30, "claude", 1, cgroup="/system.slice/docker-0123456789abcdef.scope")
        self.process(40, "node", 1)
        expected = {10: (4 * 11 * 1024, "hc-hold-ab12", 3 * 11 * 1024), 20: (11 * 1024, "none", None)}
        self.assertEqual(expected, self.memory(self.read()))
        real = session_usage.memory

        def memory(proc, pid):
            if pid == 11:  # it ends, and a foreign process gets its number before the value is read
                put(f"{self.proc}/11/stat", "11 (other) S 1 " + "0 " * 17 + "9900 0\n")
            return real(proc, pid)

        with mock.patch.object(session_usage, "memory", memory):
            self.assertEqual((3 * 11 * 1024, "hc-hold-ab12", 2 * 11 * 1024), self.memory(self.read())[10])

    def test_what_cannot_be_read_is_null(self):
        self.process(10, "claude", 1)
        self.process(11, "node", 10)
        os.unlink(f"{self.proc}/11/smaps_rollup")
        self.process(20, "pi", 1)
        self.process(21, "node", 20)
        os.unlink(f"{self.proc}/21/cgroup")
        self.process(30, "agy", 1)
        os.unlink(f"{self.proc}/30/cgroup")
        put(f"{self.cgroups}{UNIT}/memory.max", "max\n")
        put(f"{self.cgroups}{UNIT}/memory.stat", STAT.replace("kernel 5\n", ""))
        seen = self.read(os.path.join(self.base, "missing"))
        self.assertEqual({10: (None, "hc-hold-ab12", None), 20: (2 * 11 * 1024, "hc-hold-ab12", None),
                          30: (11 * 1024, None, None)}, self.memory(seen))
        self.assertIsNone(seen["worktrees"])
        group, = seen["agent_groups"]
        self.assertEqual((None, None, "max", 40, None, 2, 1),
                         tuple(group[key] for key in ("current_bytes", "high_bytes", "max_bytes", "anon_bytes",
                                                      "kernel_bytes", "dirty_bytes", "writeback_bytes")))

    def test_an_incomplete_search_is_no_empty_list(self):
        self.assertEqual(([], []), (self.read()["agent_groups"], self.read()["sessions"]))
        # A group with another form of name: neither the list nor the session may say "none".
        self.process(20, "pi", 1, cgroup="/user.slice/hc-hold-cd.scope")
        seen = self.read()
        self.assertEqual((None, {20: (11 * 1024, None, None)}), (seen["agent_groups"], self.memory(seen)))
        self.process(10, "claude", 1)
        group, = self.read()["agent_groups"]  # the session names it, and it has no folder
        self.assertEqual(("hc-hold-ab12", {None}), (group.pop("id"), set(group.values())))
        with mock.patch.object(session_usage.os, "scandir", side_effect=PermissionError):
            self.assertIsNone(self.read()["agent_groups"])
        os.makedirs(f"{self.cgroups}/other.slice/hc-hold-ab12.service")  # one ID for two groups
        self.assertIsNone(self.read()["agent_groups"])
        os.rename(f"{self.cgroups}/other.slice", f"{self.base}/moved")
        os.makedirs(f"{self.cgroups}/user.slice/hc-hold-cd.scope")
        self.assertIsNone(self.read()["agent_groups"])
        os.rename(f"{self.proc}/1", f"{self.proc}/hidden")
        seen = self.read()
        self.assertEqual([None] * 4, [seen[key] for key in ("sessions", "start_mark", "agent_groups", "worktrees")])

    def test_an_ended_agent_is_no_session_and_hides_none(self):
        self.process(10, "claude", 1, state="Z")
        self.process(20, "agy", 1, state="Z", threads=2)  # its other thread still runs
        self.process(30, "claude", 1)
        self.process(31, "pi", 30)
        self.process(32, "sh", 31, state="Z")
        real, reads = session_usage.memory, []

        def memory(proc, pid):
            if not reads:  # process 30 ends during the first reading, and its child goes on alone
                os.rename(f"{self.proc}/30", f"{self.proc}/ended")
                put(f"{self.proc}/31/stat", "31 (pi) S 1 " + "0 " * 17 + "3100 0\n")
            reads.append(pid)
            return real(proc, pid)

        with mock.patch.object(session_usage, "memory", memory):
            found = self.sessions(self.read())
        self.assertEqual({20: None, 31: 11 * 1024}, {pid: one["memory_bytes"] for pid, one in found.items()})
        self.process(11, "pi", 10)  # each reading shows a live child below an ended agent
        self.assertIsNone(self.read()["sessions"])

    def test_the_start_mark_changes_with_the_container(self):
        before = self.read()["start_mark"]
        self.assertEqual(before, self.read()["start_mark"])
        put(f"{self.proc}/1/stat", "1 (systemd) S 0 " + "0 " * 17 + "101 0\n")
        self.assertNotEqual(before, self.read()["start_mark"])

    def test_the_project_is_a_name_and_no_path_or_home(self):
        shop, home = self.repository("shop"), self.repository("alice")
        self.git("-C", shop, "worktree", "add", "-q", "--detach", os.path.join(self.base, "wt-one"))
        put(f"{shop}/part/.git/HEAD", "ref: refs/heads/main\n")  # not a whole repository, so Git goes on above it
        self.git("init", "-q", f"{shop}/empty")
        put(f"{shop}/empty/.git/HEAD", "")  # Git goes on here too
        self.process(10, "claude", 1, cwd=os.path.join(self.base, "wt-one"))
        self.process(20, "claude", 1, cwd=home)
        self.process(30, "claude", 1)
        self.process(40, "claude", 1, cwd=f"{shop}/part")
        self.process(50, "claude", 1, cwd=f"{shop}/empty")
        accounts = mock.patch.object(session_usage.pwd, "getpwall", return_value=[mock.Mock(pw_dir=home)])
        accounts.start()
        self.addCleanup(accounts.stop)
        seen = self.read(self.base)
        self.assertEqual({10: "shop", 20: None, 30: None, 40: "shop", 50: "shop"},
                         {pid: one["project"] for pid, one in self.sessions(seen).items()})
        self.assertEqual([{"project": "shop", "worktrees": 1}], seen["worktrees"])
        for word in ("alice", "/", "wt-one"):
            self.assertNotIn(word, json.dumps(seen))
        put(f"{self.proc}/20/stat", "20 (claude) Z 1 " + "0 " * 17 + "2000 0\n")
        os.makedirs(f"{self.base}/links")
        os.symlink(home, f"{self.base}/links/friend")
        for wrong in ("", "/cut/off\n"):  # a broken clone, and a link with another name leads to it
            put(f"{home}/.git/commondir", wrong)
            self.assertEqual({"shop": 1}, self.projects(f"{self.base}/links"), wrong)
        self.assertEqual({"id", "started_at", "project", "memory_bytes", "agent_group", "group_memory_bytes", "request"},
                         set(seen["sessions"][0]))

    def test_a_doubtful_number_of_worktrees_is_null(self):
        shop, other = self.repository("shop"), self.repository("elsewhere/shop")
        for clone, name in ((shop, "one"), (shop, "gone"), (other, "two")):
            self.git("-C", clone, "worktree", "add", "-q", "--detach", os.path.join(self.base, "wt-" + name))
        os.rename(os.path.join(self.base, "wt-gone"), os.path.join(self.base, "moved"))
        self.process(10, "claude", 1, cwd=shop)
        self.process(20, "pi", 1, cwd=other)
        self.assertEqual({"shop": 2}, self.projects())
        os.rename(f"{self.proc}/20/cwd", f"{self.proc}/20/hidden")  # now the 1 of the first clone would look complete
        self.assertEqual([None, None], [self.projects(), self.projects(self.base)])
        put(f"{self.proc}/20/stat", "20 (pi) Z 1 " + "0 " * 17 + "2000 0\n")  # an ended session raises no number
        self.assertEqual({"shop": 1}, self.projects(self.base))
        elsewhere = os.path.join(self.base, "elsewhere")
        self.assertEqual({"shop": 2}, self.projects(self.base, elsewhere))
        put(f"{other}/.git/HEAD", "")  # Git refuses the second clone, and its worktree still exists
        self.assertEqual({"shop": None}, self.projects(self.base, elsewhere))
        entry = os.path.join(shop, ".git", "worktrees", "wt-gone")
        for target in ("../../../../wt-gone/.git", f"{self.base}/wt-gone/.git"):
            put(f"{entry}/gitdir", target + "\n")
            self.assertEqual({"shop": 1}, self.projects(self.base), target)
            os.makedirs(os.path.join(self.base, "wt-gone"))  # the folder without its .git file
            self.assertEqual({"shop": None}, self.projects(self.base), target)
            os.rmdir(os.path.join(self.base, "wt-gone"))
        self.repository("wt-gone")  # another repository in the old place of the worktree
        self.assertIsNone(self.projects(self.base)["shop"])
        os.rename(os.path.join(self.base, "wt-gone"), os.path.join(self.base, "elsewhere", "new"))
        for wrong in ("garbage/.git", "/cut/off", f"{self.base}/wt-one/.git"):  # the last one belongs to another entry
            put(f"{entry}/gitdir", wrong + "\n")
            self.assertEqual({"shop": None}, self.projects(self.base), wrong)
        strange = os.path.join(os.fsencode(self.base), b"wt-\xff")  # a name that is no UTF-8
        os.makedirs(strange)
        put(strange + b"/.git", f"gitdir: {entry}\n")
        with open(f"{entry}/gitdir", "wb") as handle:
            handle.write(strange + b"/.git\n")
        self.assertEqual({"shop": 2}, self.projects(self.base))
        real = session_usage.repository_text

        def refuse(path):
            if path.startswith(entry):
                raise PermissionError
            return real(path)

        with mock.patch.object(session_usage, "repository_text", refuse):
            self.assertEqual({"shop": None}, self.projects(self.base))
        put(f"{self.proc}/10/stat", "10 (claude) Z 1 " + "0 " * 17 + "1000 0\n")
        self.assertEqual({"shop": 2}, self.projects(self.base))
        for wrong in ("", "/cut/off\n"):  # Git refuses the clone, and its entries are still there
            put(f"{shop}/.git/commondir", wrong)
            self.assertEqual({"shop": None}, self.projects(self.base), wrong)
        os.unlink(f"{shop}/.git/commondir")
        self.limit(20)
        for path in (f"{entry}/HEAD", f"{entry}/commondir", f"{entry}/gitdir"):
            os.rename(path, f"{path}.good")
            os.mkfifo(path)
            self.assertEqual({"shop": None}, self.projects(self.base), path)
            os.unlink(path)
            with open(f"{path}.good", "rb") as good, open(path, "wb") as long:
                long.write(good.read() + b"\n" * session_usage.LIMIT)  # right, but too long for a file of Git
            self.assertEqual({"shop": None}, self.projects(self.base), path)
            os.replace(f"{path}.good", path)
        self.assertEqual({"shop": 2}, self.projects(self.base))
        put(f"{entry}/HEAD", "")  # Git refuses this worktree
        self.assertEqual({"shop": None}, self.projects(self.base))

    def test_a_failed_write_keeps_the_old_file(self):
        path = os.path.join(self.base, "out", "usage.json")
        put(path, "old")
        with mock.patch.object(session_usage.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            session_usage.write(path, "new")
        with open(path, encoding="utf-8") as handle:
            self.assertEqual("old", handle.read())
        self.assertEqual(["usage.json"], os.listdir(os.path.dirname(path)))
        session_usage.write(path, "new")
        self.assertEqual(0o640, stat.S_IMODE(os.stat(path).st_mode))


if __name__ == "__main__":
    unittest.main()
