"""`commandr copy` with two local folders. A stand-in for ssh runs the real rsync as the other side."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daily_copy  # noqa: E402

NOW = 1_800_000_000
# The options and the name of the machine go away. The rest is the command, which starts in the home folder there.
SSH = """#!/bin/sh
while [ "$1" != "host1" ]; do shift; done
shift
cd "$REMOTE_HOME" || exit 255
case "$TRANSPORT" in
  cut) sh -c "$*" | { dd bs=1 count=3000 2>/dev/null; kill $$; } ;;
  *) exec sh -c "$*" ;;
esac
"""


def usable_rsync():
    try:
        return "version 3." in subprocess.run(["rsync", "--version"], capture_output=True, text=True).stdout
    except OSError:
        return False


@unittest.skipUnless(usable_rsync(), "needs rsync 3")
class DailyCopy(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.home, self.remote, self.to = self.base / "home", self.base / "remote", self.base / "my copies"
        for one in (self.home, self.remote, self.base / "bin", self.base / "state"):
            one.mkdir()
        (self.base / "bin/ssh").write_text(SSH)
        (self.base / "bin/ssh").chmod(0o755)
        self.source = self.remote / "my work"
        (self.source / "empty").mkdir(parents=True)
        (self.source / "log.jsonl").write_text("one\n")
        (self.source / "-rf two\nlines").write_text("odd name")
        (self.source / "run.sh").write_text("true\n")
        (self.source / "run.sh").chmod(0o755)
        (self.source / "big").write_bytes(os.urandom(200_000))
        (self.source / "link").symlink_to("/nowhere/else")
        self.settings()
        env = {"HOME": str(self.home), "PATH": f"{self.base}/bin:{os.environ['PATH']}", "TRANSPORT": "",
               "REMOTE_HOME": str(self.remote), "_COMMANDR_STORE": str(self.base / "state")}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.clock = 0

    def settings(self, **more):
        value = {"machine": "host1", "folders": {"work": "~/my work"}, "to": str(self.to), "freeGB": 0, **more}
        (self.base / "state/settings.json").write_text(json.dumps({"copy": value}))

    def call(self, *args):
        """One command, each at its own second."""
        self.clock += 1
        now = NOW + self.clock
        out = io.StringIO()
        with mock.patch.object(daily_copy.time, "time", lambda: now), contextlib.redirect_stdout(out), \
                mock.patch.object(daily_copy.sys, "stderr", tempfile.TemporaryFile("w+")) as err:
            code = daily_copy.main(list(args))
            err.seek(0)
            self.err = err.read()
            err.close()
        self.out = out.getvalue()
        return code

    def status(self):
        self.call("status", "--json")
        return json.loads(self.out)

    def mark(self):
        return json.loads((self.to / "commandr-copy.json").read_text())

    def names(self):
        return sorted(one.name for one in self.to.iterdir() if one.is_dir())

    def test_a_restore_gives_back_each_entry(self):
        self.assertEqual(self.call("run"), 0)
        name, = self.names()
        self.assertEqual(self.to.stat().st_mode & 0o777, 0o700)
        back = self.base / "back"
        self.assertEqual(self.call("restore", name, str(back)), 0, self.err)
        for path in ("log.jsonl", "-rf two\nlines", "run.sh", "big"):
            self.assertEqual((back / "work" / path).read_bytes(), (self.source / path).read_bytes())
        self.assertEqual(os.readlink(back / "work/link"), "/nowhere/else")
        self.assertEqual(list((back / "work/empty").iterdir()), [])
        self.assertTrue(os.access(back / "work/run.sh", os.X_OK))
        self.assertEqual(self.call("restore", name, str(back)), 2)  # It would mix with the first one.
        real = daily_copy.write_tree

        def bad(source, into):
            real(source, into)
            Path(into, "work/log.jsonl").write_text("two\n")

        with mock.patch.object(daily_copy, "write_tree", bad):
            self.assertEqual(self.call("restore", name, str(self.base / "bad")), 1)

    def test_a_failed_run_leaves_the_older_copies(self):
        self.assertEqual(self.call("run"), 0)
        before = self.names()
        (self.source / "new").write_bytes(os.urandom(500_000))
        with mock.patch.dict(os.environ, TRANSPORT="cut"):
            self.assertEqual(self.call("run"), 1)
        self.assertEqual(self.names(), before)
        self.assertIsNotNone(self.status()["last_failure"])
        # An empty and a much smaller source, also with `keep` 1.
        self.settings(keep=1)
        moved = self.source.rename(self.remote / "away")
        self.source.mkdir()
        self.assertEqual(self.call("run", "--accept-smaller"), 1)
        (self.source / "log.jsonl").write_text("one\n")
        self.assertEqual(self.call("run"), 1)
        self.assertEqual(self.names(), before)
        shutil.rmtree(self.source)
        moved.rename(self.source)
        self.assertEqual(self.call("run"), 0)
        self.assertEqual(len(self.names()), 1)

    def test_an_older_copy_does_not_change_and_shares_its_files(self):
        self.assertEqual(self.call("run"), 0)
        with (self.source / "log.jsonl").open("a") as log:
            log.write("two\n")
        (self.source / "run.sh").chmod(0o700)
        self.assertEqual(self.call("run"), 0)
        one, two = (self.to / name / "data/work" for name in self.names())
        self.assertEqual((one / "log.jsonl").read_text(), "one\n")
        self.assertEqual((two / "log.jsonl").read_text(), "one\ntwo\n")
        self.assertEqual((one / "run.sh").stat().st_mode & 0o777, 0o755)
        self.assertTrue(os.path.samefile(one / "big", two / "big"))

    def test_only_own_copies_are_removed_or_renamed(self):
        self.settings(keep=1)
        self.assertEqual(self.call("run"), 0)
        first, = self.names()
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "file").write_text("keep")
        foreign = ["notes", "2001-01-01T000000Z", "partial-2001-01-02T000000Z", "partial-2001-01-03T000000Z"]
        for name in foreign:
            (self.to / name).mkdir()
        other = {"kind": "commandr-copy", "v": 1, "target": "another", "name": "2001-01-03T000000Z",
                 "started_at": "2001-01-03T00:00:00Z"}
        (self.to / foreign[-1] / "copy.json").write_text(json.dumps(other))
        (self.to / "2001-01-04T000000Z").symlink_to(outside)
        (self.to / "partial-2001-01-05T000000Z").symlink_to(outside)
        moved = ["2001-01-06T000000Z", "partial-2001-01-07T000000Z"]  # The mark inside has another name.
        for name in moved:
            shutil.copytree(self.to / first, self.to / name, symlinks=True)
        foreign += ["2001-01-04T000000Z", "partial-2001-01-05T000000Z", *moved]
        with self.assertRaises(daily_copy.Failed):  # Also when the caller did not look.
            daily_copy.remove(str(self.to), {**self.mark(), "id": "another"}, first)
        self.assertEqual(self.call("run"), 0, self.err)
        second, = set(self.names()) - set(foreign)
        self.assertNotEqual(second, first)
        # The name that the old copy needs on its way out is taken.
        taken = self.to / f"partial-{second}"
        taken.mkdir()
        inode = taken.stat().st_ino
        self.assertEqual(self.call("run"), 1)
        self.assertEqual(taken.stat().st_ino, inode)
        self.assertIn(second, self.names())
        self.assertLessEqual(set(foreign), set(self.names()))
        self.assertEqual((outside / "file").read_text(), "keep")

    def test_a_target_keeps_its_source(self):
        self.settings(keep=1)
        self.assertEqual(self.call("run"), 0)
        before = self.names()
        (self.remote / "other").mkdir()
        (self.remote / "other/file").write_text("x")
        for more in ({"folders": {"new": "~/other"}}, {"folders": {"work": "~/other"}}, {"machine": "host2"},
                     {"folders": {"work": "~/my work", "new": "~/other"}}):
            with self.subTest(more=more):
                self.settings(keep=1, **more)
                self.assertNotEqual(self.status()["state"], "good")
                self.assertEqual(self.call("run", "--accept-smaller"), 2)
                self.assertEqual(self.names(), before)
        self.settings(keep=2, exclude=["*.key"])
        self.assertEqual(self.call("run"), 0, self.err)
        self.assertEqual(len(self.names()), 2)

    def test_a_mount_below_the_target_stops_the_removal(self):
        self.settings(keep=1)
        self.assertEqual(self.call("run"), 0)
        before, mounts = self.names(), self.base / "mounts"
        place = str(self.to / before[0] / "data/work/empty").replace(" ", "\\040")
        mounts.write_text(f"30 1 0:1 / / rw - x x rw\n31 30 0:1 / {place} rw - x x rw\n")
        with mock.patch.object(daily_copy, "MOUNTS", str(mounts)):
            self.assertEqual(self.call("run"), 1)
        self.assertEqual(self.names(), before)
        # A mount that comes later than the look: the removal stops at the other device.
        with self.assertRaises(daily_copy.Failed):
            daily_copy.erase(str(self.to / before[0]), self.to.stat().st_dev + 1)
        self.assertTrue((self.to / before[0] / "data/work/big").exists())

    def test_a_clock_that_went_back_makes_and_removes_nothing(self):
        self.settings(keep=1)
        self.clock = 5000
        self.assertEqual(self.call("run"), 0)
        before, self.clock = self.names(), 0
        self.assertEqual(self.call("run"), 1)
        self.assertEqual(self.names(), before)
        self.assertNotEqual(self.status()["state"], "good")

    def test_a_refused_target_stays_as_it_is(self):
        full, link = self.base / "full", self.base / "link"
        full.mkdir()
        (full / "file").write_text("mine")
        (self.base / "free").mkdir()
        # A file that only looks like one of this program, and that leads out of the target.
        almost = self.base / "almost"
        almost.mkdir()
        (almost / "commandr-copy.json.new").symlink_to(full / "file")
        link.symlink_to(self.base / "free")
        for to in (full, almost, link, self.home, self.base, Path("/")):
            with self.subTest(to=to):
                self.settings(to=str(to))
                before = sorted(os.listdir(to))
                self.assertEqual(self.call("run"), 2)
                self.assertEqual(sorted(os.listdir(to)), before)
                self.assertNotEqual(self.status()["state"], "good")
        self.assertEqual((full / "file").read_text(), "mine")

    def test_a_marked_target_is_refused_for_what_it_became(self):
        for _ in range(3):
            self.assertEqual(self.call("run"), 0)
        before, link = self.names(), self.base / "link"
        link.symlink_to(self.to)
        for to, home in ((link, self.home), (self.to, self.to)):
            with self.subTest(to=to, home=home), mock.patch.dict(os.environ, HOME=str(home)):
                self.settings(keep=1, to=str(to))
                self.assertEqual(self.call("run"), 2)
                self.assertEqual(self.names(), before)
        self.settings(keep=1)
        real = daily_copy.locked

        def late(*args):  # It becomes a repository after the first look, before this run has the lock.
            (self.to / ".git").mkdir()
            return real(*args)

        with mock.patch.object(daily_copy, "locked", late):
            self.assertEqual(self.call("run"), 2)
        self.assertEqual(self.call("run"), 2)
        self.assertNotEqual(self.status()["state"], "good")
        self.assertEqual(self.names(), [".git", *before])

    def test_a_setting_becomes_no_option_and_no_command(self):
        for more in ({"machine": "-oProxyCommand=true"}, {"machine": "host1 true"}, {"folders": {"work": "-e true"}},
                     {"folders": {"../work": "/srv"}}, {"folders": {"work": "/srv/../etc"}}, {"folders": {"work": "/srv\n"}},
                     {"folders": {"work": "/srv/*"}}, {"exclude": ["+ *"]}, {"keep": 0}, {"kept": 3}):
            with self.subTest(more=more):
                self.settings(**more)
                self.assertEqual(self.call("run"), 2)
                self.assertFalse(self.to.exists())
        odd = self.remote / "a; touch hit $(touch hit) 'x"
        odd.mkdir()
        (odd / "file").write_text("text")
        (odd / "secret.key").write_text("no")
        self.settings(folders={"work": f"~/{odd.name}"}, exclude=["*.key", "--delete"])
        self.assertEqual(self.call("run"), 0, self.err)
        self.assertEqual(os.listdir(self.to / self.names()[0] / "data/work"), ["file"])
        self.assertFalse((self.remote / "hit").exists())

    def test_only_a_whole_and_present_copy_is_good(self):
        self.assertEqual(self.status()["state"], "none")
        self.assertEqual(self.call("run"), 0)
        name, = self.names()
        self.assertEqual(self.status()["state"], "good")
        self.clock += 37 * 3600
        self.assertEqual(self.status()["state"], "old")
        # A killed run leaves its folder, and the next run removes it.
        partial = self.to / "partial-2001-01-01T000000Z"
        (partial / "data").mkdir(parents=True)
        (partial / "copy.json").write_text(json.dumps(
            {"kind": "commandr-copy", "v": 1, "target": self.mark()["id"], "name": "2001-01-01T000000Z",
             "started_at": "2001-01-01T00:00:00Z"}))
        self.assertIsNotNone(self.status()["last_failure"])
        self.assertEqual(self.call("run"), 0)
        self.assertFalse(partial.exists())
        self.assertEqual(self.status()["state"], "good")
        (self.to / self.names()[-1] / "copy.json").write_text("{")
        shutil.rmtree(self.to / name)
        self.assertEqual(self.status()["state"], "none")

    def test_a_copy_that_is_not_as_its_list_is_noticed(self):
        self.assertEqual(self.call("run"), 0)
        name, = self.names()
        work = self.to / name / "data/work"
        # The same size: only the comparison of the content in `restore` can see it.
        (work / "log.jsonl").write_text("two\n")
        self.assertEqual(self.status()["state"], "good")
        self.assertEqual(self.call("restore", name, str(self.base / "back")), 1)
        (work / "log.jsonl").write_text("one\n")
        self.assertEqual(self.call("restore", name, str(self.base / "back2")), 0, self.err)
        for harm, repair in ((lambda: (work / "empty").rmdir(), lambda: (work / "empty").mkdir()),
                             (lambda: (work / "big").chmod(0), lambda: (work / "big").chmod(0o600)),
                             (lambda: (work / "more").touch(), lambda: (work / "more").unlink())):
            harm()
            if os.geteuid() or (work / "big").stat().st_mode & 0o400:  # Root can read each file.
                self.assertEqual(self.status()["state"], "none")
            repair()
            self.assertEqual(self.status()["state"], "good")
        told = json.loads((self.to / name / "list.json").read_text())
        del told["work/empty"]
        (self.to / name / "list.json").write_text(json.dumps(told))
        (work / "empty").rmdir()
        self.assertEqual(self.status()["state"], "none")

    def test_a_changed_mark_makes_a_copy_unusable(self):
        self.settings(keep=1)
        self.assertEqual(self.call("run"), 0)
        name, = self.names()
        path = self.to / name / "copy.json"
        mark = json.loads(path.read_text())
        for more in ({"machine": "host2"}, {"started_at": "2001-01-01T00:00:00Z"}):
            path.write_text(json.dumps({**mark, **more}))
            self.assertEqual(self.status()["state"], "none")
        mark["folders"]["work"].update(files=1, bytes=1)
        path.write_text(json.dumps(mark))
        self.assertEqual(self.status()["state"], "none")
        self.assertEqual(self.call("restore", name, str(self.base / "back")), 1)
        # A much smaller source must not pass because of the changed count, and so remove the old copy.
        self.source.rename(self.remote / "away")
        self.source.mkdir()
        (self.source / "file").write_text("x")
        self.assertEqual(self.call("run"), 1)
        self.assertEqual(self.names(), [name])

    def test_a_bare_name_is_a_copy_of_this_target(self):
        self.assertEqual(self.call("run"), 0)
        name, = self.names()
        other = self.base / "other"
        self.settings(to=str(other))
        self.assertEqual(self.call("run"), 0)
        shutil.copytree(self.to / name, other / name, symlinks=True)
        self.assertEqual(self.call("restore", name, str(self.base / "back")), 2)
        self.assertFalse((self.base / "back").exists())
        shutil.rmtree(other / name)
        (other / name).symlink_to(self.to / name)
        self.assertEqual(self.call("restore", name, str(self.base / "back")), 2)
        self.assertEqual(self.call("restore", str(other / name), str(self.base / "back")), 0, self.err)
        self.assertIn("host1", self.out.split())

    def test_too_little_space_gives_no_copy(self):
        self.settings(freeGB=1)
        for low in ("start", "transfer", "sync"):  # The space is low only from the end of this step to that of the next.
            ended, pull = ["start"], daily_copy.pull

            def transfer(*args):
                code = pull(*args)
                ended.append("transfer")
                return code

            with self.subTest(low=low), mock.patch.object(daily_copy, "pull", transfer), \
                    mock.patch.object(daily_copy.os, "sync", lambda: ended.append("sync")), \
                    mock.patch.object(daily_copy.shutil, "disk_usage",
                                      lambda path: mock.Mock(free=5 if ended[-1] == low else 1e12)):
                self.assertEqual(self.call("run"), 1)
                self.assertEqual(self.names(), [])


if __name__ == "__main__":
    unittest.main()
