"""herdr-place: the rule in one table, the read of a real clone, and a machine that does not answer.

Run: python3 -m unittest discover -s skills/herdr/tests
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)
import place  # noqa: E402

HERE = {"name": "desk", "reserve_gb": 4, "pane_limit_gb": 18}
THERE = {"name": "server", "on": "server", "reserve_gb": 16, "clones": ["/srv"],
         "free_check": {"command": ["queue"], "free": "0 items"}}
GB = 10**9
F = {"mem_bytes": 10 * GB, "disk_bytes": 41 * GB, "panes_bytes": 11 * GB, "clone": "/c", "has_commit": True, "free": None, "free_answer": None}
S = {"mem_bytes": 60 * GB, "disk_bytes": 218 * GB, "panes_bytes": None, "clone": "/c", "has_commit": True, "free": True,
     "free_answer": "0 items"}


def git(folder, *args):
    return subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t", *args], check=True,
                          capture_output=True, text=True).stdout.strip()


class Rule(unittest.TestCase):
    def test_the_proposal_and_the_reason_codes_of_each_case(self):
        cases = (
            ("full check on the desk", F, S, 7, "server", ["memory"], []),
            ("quiet desk, 12 GB", {**F, "mem_bytes": 12 * GB}, S, 7, "server", ["memory"], []),
            ("a model test runs", F, {**S, "free": False, "free_answer": "1 items RUNNING"}, 7, None, ["memory"], ["free_check"]),
            ("two sessions", F, S, 2, "desk", [], []),
            ("empty desk", {**F, "mem_bytes": 22 * GB, "panes_bytes": 3 * GB}, S, 7, "desk", [], []),
            ("the limit of the panes counts", {**F, "mem_bytes": 22 * GB}, S, 7, "server", ["memory"], []),
            ("exactly the need", {**F, "mem_bytes": 15 * GB, "panes_bytes": 7 * GB}, S, 7, "desk", [], []),
            ("one byte below the need", {**F, "mem_bytes": 15 * GB - 1, "panes_bytes": 7 * GB}, S, 7, "server", ["memory"], []),
            ("one byte above the limit", {**F, "mem_bytes": 15 * GB, "panes_bytes": 7 * GB + 1}, S, 7, "server", ["memory"], []),
            ("another history", F, {**S, "has_commit": False}, 7, None, ["memory"], ["commit"]),
            ("no answer", F, None, 7, None, ["memory"], ["answer"]),
            # A missing fact is never a fit.
            ("memory", {**F, "mem_bytes": None}, S, 1, "server", ["memory"], []),
            ("panes", {**F, "panes_bytes": None}, S, 1, "server", ["panes"], []),
            ("disk", {**F, "disk_bytes": None}, S, 1, "server", ["disk"], []),
            ("clone", {**F, "clone": None, "has_commit": None}, S, 1, "server", ["clone"], []),
            ("commit", {**F, "has_commit": None}, S, 1, "server", ["commit"], []),
            ("free_check", F, {**S, "free": None, "free_answer": None}, 7, None, ["memory"], ["free_check"]),
        )
        for name, desk, server, sessions, expected, *codes in cases:
            with self.subTest(name):
                entries = [place.judge(HERE, desk, sessions), place.judge(THERE, server, sessions)]
                self.assertEqual([[reason["code"] for reason in entry["reasons"]] for entry in entries], codes)
                self.assertEqual(next((entry["name"] for entry in entries if entry["fits"]), None), expected)

    def test_the_smaller_of_the_machine_and_its_host_counts(self):
        machine = {"name": "desk", "reserve_gb": 4, "host_memory": {"file": "/m", "reserve_gib": 16}}
        for name, own, on_host, fits, limit, codes, sessions_fit in (
                ("9.7 GiB are left on the host, the need is 11 GB", 61 * 2**30, int(25.7 * 2**30), False, "host", ["memory"], 6),
                ("the container is the smaller limit", 14 * GB, 60 * 2**30, False, "memory", ["memory"], 6),
                ("both have room", 61 * GB, 40 * 2**30, True, "host", [], 21),
                ("one byte below the need", 61 * GB, 16 * 2**30 + 11 * GB - 1, False, "host", ["memory"], 6),
                ("not known", 61 * GB, None, False, None, ["host_memory"], None),
                ("both not known", None, None, False, None, ["memory", "host_memory"], None)):
            with self.subTest(name):
                entry = place.judge(machine, {**F, "mem_bytes": own, "host_mem_bytes": on_host}, 7)
                self.assertEqual((entry["fits"], entry["limit"], [reason["code"] for reason in entry["reasons"]],
                                  entry["sessions_fit"]), (fits, limit, codes, sessions_fit))
                line = place.text_of({"proposal": None, "machines": [entry]}).splitlines()[-1]
                self.assertIn("machine" if limit == "memory" else "host", line)
        entry = place.judge({**machine, "pane_limit_gb": 18}, {**F, "panes_bytes": None, "host_mem_bytes": None}, 7)
        self.assertEqual([reason["code"] for reason in entry["reasons"]], ["panes", "host_memory"])
        self.assertNotIn("limit", place.judge(HERE, F, 7))


class Run(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="herdr-place-test-")
        self.addCleanup(folder.cleanup)
        self.base = os.path.realpath(folder.name)
        self.repo = self.folder("mine")
        git(self.repo, "init", "-q")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "one")

    def folder(self, *parts):
        path = os.path.join(self.base, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def setting(self, data):
        with open(os.path.join(self.folder("config/herdr-skill"), "place.json"), "w", encoding="utf-8") as handle:
            handle.write(data if isinstance(data, str) else json.dumps(data))

    def fake_hc(self, answer, names=("server",)):
        """An hc that notes the state folder it gets, lists <names> as connected and runs <answer> for exec."""
        listed = json.dumps({"machines": [{"name": name, "state": "connected"} for name in names]
                             + [{"name": "asleep", "state": "unreachable"}]})
        for name in ("herdr-core", "hc"):
            path = os.path.join(self.folder("bin"), name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(f"#!/bin/sh\necho $XDG_STATE_HOME > {self.base}/called\n[ $1 = exec ] && {{ {answer}; }}\n"
                             f"echo '{listed}'\n")
            os.chmod(path, 0o755)

    def core(self):
        """The lock file of a running herdr-core."""
        with open(os.path.join(self.folder("state/herdr-core/default"), "core.lock"), "w", encoding="utf-8") as handle:
            handle.write(os.path.join(self.base, "core.sock"))

    def run_place(self, *args, **more):
        env = {"PATH": self.folder("bin") + os.pathsep + os.environ.get("PATH", ""), "HOME": self.base,
               "XDG_CONFIG_HOME": self.folder("config"), "XDG_STATE_HOME": self.folder("state"), **more}
        done = subprocess.run([sys.executable, "-B", os.path.join(SCRIPTS, "place.py"), "--json", *(args or [self.repo])],
                              env=env, capture_output=True, text=True, timeout=30)
        return done.returncode, json.loads(done.stdout) if done.stdout else None

    def test_without_a_setting_only_this_machine_is_asked_and_hc_is_not_called(self):
        self.fake_hc("exit 1")
        code, result = self.run_place()
        self.assertEqual([entry["on"] for entry in result["machines"]], [None])
        self.assertEqual(code, 0 if result["proposal"] else 3)
        self.assertTrue(result["machines"][0]["facts"]["has_commit"])
        self.assertFalse(os.path.exists(os.path.join(self.base, "called")))

    def test_a_machine_that_does_not_answer_gives_no_facts_and_ends_at_the_limit(self):
        self.setting({"machines": [{"name": name, "on": name, "reserve_gb": 1, "clones": ["~"]}
                                   for name in ("server", "asleep", "unknown")]})
        self.fake_hc("sleep 60")
        self.core()
        start = time.monotonic()
        code, result = self.run_place()
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(code, 3)
        self.assertEqual([(entry["facts"], [reason["code"] for reason in entry["reasons"]]) for entry in result["machines"]],
                         [(None, ["answer"])] * 3)

    def test_a_stopped_core_is_not_started(self):
        self.setting({"machines": [{"name": "server", "on": "server", "reserve_gb": 1, "clones": ["~"]}]})
        self.fake_hc("exit 1")
        self.assertEqual(self.run_place()[0], 3)
        self.assertFalse(os.path.exists(os.path.join(self.base, "called")))

    def test_the_file_reads_the_other_machine_through_hc(self):
        # The fake hc runs the program of the exec call here: `exec -i --on server --timeout 5 -- <program>`.
        subprocess.run(["git", "clone", "-q", self.repo, os.path.join(self.folder("srv"), "other-name")], check=True)
        self.setting({"machines": [{"name": "server", "on": "server", "reserve_gb": 0, "disk_gb": 0, "clones": ["~/srv"],
                                    "free_check": {"command": ["echo", "0 items"], "free": "0 items"}}]})
        self.fake_hc("shift 7; exec \"$@\"")
        self.core()
        facts = self.run_place()[1]["machines"][0]["facts"]
        with open(os.path.join(self.base, "called"), encoding="utf-8") as handle:
            self.assertEqual(handle.read().strip(), os.devnull)  # so hc cannot start a core
        self.assertEqual((facts["clone"], facts["has_commit"], facts["free"]),
                         (os.path.join(self.base, "srv/other-name"), True, True))
        # A relative folder counts from the folder of the program, and `..` after a link is above the target of the link.
        os.symlink(self.folder("srv/sub"), os.path.join(self.folder("front"), "link"))
        self.setting({"machines": [{"name": "server", "on": "server", "reserve_gb": 0, "clones": ["front/link/.."]}]})
        self.fake_hc(f"shift 7; cd {self.base}; exec \"$@\"")
        self.assertEqual(self.run_place()[1]["machines"][0]["facts"]["clone"],
                         os.path.join(self.base, "front/link/../other-name"))
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "two")
        self.assertIs(self.run_place()[1]["machines"][0]["facts"]["has_commit"], False)

    def test_only_a_whole_line_and_exit_0_mean_free(self):
        ask = {"commit": git(self.repo, "rev-parse", "HEAD"), "name": None, "clones": [], "folder": self.repo, "panes": False}
        for command, expected in ((["echo", "0 items"], True), (["echo", "10 items"], False),
                                  (["sh", "-c", "echo 0 items; exit 1"], None), (["/no/such/command"], None)):
            with self.subTest(command):
                facts = place.read_facts({**ask, "free_check": {"command": command, "free": "0 items"}})
                self.assertIs(facts["free"], expected)

    def test_only_a_fresh_and_whole_sample_of_the_host_counts(self):
        path = os.path.join(self.base, "sample.json")
        self.setting({"machines": [{"name": "desk", "reserve_gb": 0, "host_memory": {"file": "~/sample.json", "reserve_gib": 0}}]})

        def sample(age=0, **more):
            taken = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age))
            return {"checked_at": taken, "state": "ready", "host": {"available_bytes": 7}, "schema": 2, **more}

        def read(data):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(data if isinstance(data, str) else json.dumps(data))
            return place.host_memory(path)

        self.assertEqual([read(sample(age)) for age in (0, 80, 100, -30)], [7, 7, None, None])
        entry = self.run_place()[1]["machines"][0]  # the file has the sample from the future
        self.assertEqual((entry["fits"], entry["facts"]["host_mem_bytes"], entry["limit"]), (False, None, None))
        self.assertIn("host_memory", [reason["code"] for reason in entry["reasons"]])
        read(sample())
        self.assertEqual(self.run_place()[1]["machines"][0]["facts"]["host_mem_bytes"], 7)
        with mock.patch("time.time", return_value=1767268800):
            self.assertEqual([read(sample(checked_at=taken)) for taken in ("2026-01-01T12:00:00Z", "2026-1-1T12:0:0Z")], [7, None])
        for name, data in (("a stored reading", sample(fixture=True)), ("NaN", sample(more=float("nan"))),
                           ("Infinity", sample(more=float("inf"))), ("cut off", json.dumps(sample())[:-9]),
                           ("a list", "[]"), ("too large", sample(more="x" * 2**18)),
                           ("another state", sample(state="unavailable")), ("no host", sample(host=None)),
                           ("a text as a number", sample(host={"available_bytes": "7"})),
                           ("true as a number", sample(host={"available_bytes": True})),
                           ("below zero", sample(host={"available_bytes": -1})),
                           ("no time", sample(checked_at=None)), ("no zone", sample(checked_at=sample()["checked_at"][:-1]))):
            with self.subTest(name):
                self.assertIsNone(read(data))
        os.remove(path)
        self.assertIsNone(place.host_memory(path))
        os.mkfifo(path)
        facts = self.run_place()[1]["machines"][0]["facts"]  # the program has a time limit, so a wait for a writer ends
        self.assertIsNotNone(facts)
        self.assertIsNone(facts["host_mem_bytes"])

    def test_bad_input_exits_2(self):
        good = {"name": "desk", "reserve_gb": 4}
        for name, data in (("no JSON", "{"), ("a key two times", '{"machines": [{"name": "desk", "reserve_gb": 9, "reserve_gb": 4}]}'),
                           ("no machine", {"machines": []}), ("no reserve", {"machines": [{"name": "desk"}]}),
                           ("a misspelt key", {"machines": [{**good, "pane_limit": 18}]}),
                           ("not a number", {"machines": [{**good, "disk_gb": "30"}]}),
                           ("NaN", '{"machines": [{"name": "desk", "reserve_gb": NaN}]}'),
                           ("too large", {"machines": [{**good, "reserve_gb": 10**400}]}), ("too deep", "[" * 100000),
                           ("an option as a name", {"machines": [{**good, "on": "--x", "clones": ["~"]}]}),
                           ("no clones", {"machines": [{**good, "on": "server"}]}),
                           ("host_memory without a reserve", {"machines": [{**good, "host_memory": {"file": "/m"}}]}),
                           ("a relative host file", {"machines": [{**good, "host_memory": {"file": "m", "reserve_gib": 1}}]}),
                           ("two of one name", {"machines": [good, good]})):
            with self.subTest(name):
                self.setting(data)
                self.assertEqual(self.run_place(), (2, None))
        self.setting({"machines": [good]})
        for args in (["--sessions", "0", self.repo], ["--sessions", "x", self.repo], [self.folder("no-repository")],
                     ["--read", "{}"]):
            with self.subTest(args):
                self.assertEqual(self.run_place(*args), (2, None))

    def test_a_bad_answer_gives_no_facts_and_leaves_the_other_machines(self):
        good = json.dumps(S)
        answers = {"good": good, "exit-1": good, "no-json": "{", "deep": "[" * 100000, "a-list": "[]",
                   "nan": json.dumps({**S, "disk_bytes": float("nan")}), "endless": json.dumps({**S, "mem_bytes": float("inf")}),
                   "negative": json.dumps({**S, "panes_bytes": -1}), "true-as-number": json.dumps({**S, "mem_bytes": True}),
                   "text-as-true": json.dumps({**S, "has_commit": "false"}), "one-as-true": json.dumps({**S, "free": 1}),
                   "control-character": json.dumps({**S, "free_answer": "0 items\x1b[2J"}),
                   "no-key": json.dumps({key: value for key, value in S.items() if key != "free"}),
                   "more-keys": json.dumps({**S, "more": 1}), "two-answers": good + good,
                   "a-key-two-times": '{"has_commit": false, ' + good[1:], "no-clone": json.dumps({**S, "clone": None}),
                   "empty-clone": json.dumps({**S, "clone": ""}), "relative-clone": json.dumps({**S, "clone": "c"}),
                   "zero-in-clone": json.dumps({**S, "clone": "/c\0"}), "line-end-in-clone": json.dumps({**S, "clone": "/c\n"}),
                   "free-without-answer": json.dumps({**S, "free_answer": None}),
                   "answer-without-free": json.dumps({**S, "free": None}),
                   "huge": json.dumps({**S, "mem_bytes": 10**400}), "above-the-bound": json.dumps({**S, "disk_bytes": 2**63 + 1})}
        for name, answer in answers.items():
            with open(os.path.join(self.folder("answers"), name), "w", encoding="utf-8") as handle:
                handle.write(answer)
        self.setting({"machines": [{"name": name, "on": name, "reserve_gb": 1, "clones": ["~"]} for name in answers]})
        self.fake_hc(f"cat {self.base}/answers/$4; [ $4 != exit-1 ]; exit $?", answers)
        self.core()
        code, result = self.run_place()
        self.assertEqual((code, result["proposal"]), (0, "good"))
        for entry in result["machines"][1:]:
            with self.subTest(entry["name"]):
                self.assertEqual((entry["facts"], [reason["code"] for reason in entry["reasons"]]), (None, ["answer"]))

    def test_an_amount_just_below_the_limit_does_not_fit(self):
        ask = {"commit": git(self.repo, "rev-parse", "HEAD"), "name": None, "clones": [], "folder": self.repo,
               "panes": False, "free_check": None}
        with mock.patch("os.statvfs", return_value=mock.Mock(f_bavail=29_960_000_000, f_frsize=1)):
            entry = place.judge({"name": "desk", "reserve_gb": 0}, place.read_facts(ask), 1)
        self.assertIn("disk", [reason["code"] for reason in entry["reasons"]])

    def test_a_missing_commit_is_not_fetched(self):
        source = self.folder("source")
        subprocess.run(["git", "clone", "-q", self.repo, source], check=True)
        for key, value in (("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"),
                           ("remote.origin.promisor", "true"), ("remote.origin.url", "file://" + source)):
            git(self.repo, "config", key, value)
        git(source, "config", "uploadpack.allowAnySHA1InWant", "true")
        commit = git(self.repo, "rev-parse", "HEAD")
        os.remove(os.path.join(self.repo, ".git/objects", commit[:2], commit[2:]))
        self.assertEqual(self.run_place(), (2, None))

    def test_a_git_variable_of_the_caller_names_no_other_repository(self):
        other = self.folder("other")
        git(other, "init", "-q")
        git(other, "commit", "-q", "--allow-empty", "-m", "other")
        trace = os.path.join(self.base, "trace")  # the Git setting of the user can also name a file to write
        with open(os.path.join(self.base, ".gitconfig"), "w", encoding="utf-8") as handle:
            handle.write("[trace2]\n" + "".join(f"\t{kind}Target = {trace}\n" for kind in ("normal", "event", "perf")))
        code, result = self.run_place(GIT_DIR=os.path.join(other, ".git"))
        self.assertFalse(os.path.exists(trace))
        self.assertEqual(result["commit"], git(self.repo, "rev-parse", "HEAD"))
        self.assertTrue(result["machines"][0]["facts"]["has_commit"])

    def test_only_the_name_of_the_repository_leaves_this_machine(self):
        user = "me:" + "zebra"
        for address, name in (("https://host.invalid/team/repo.git?access=zebra", "repo"), ("me@host.invalid:repo.git", "repo"),
                              (f"https://{user}@host.invalid/team/repo.git/#zebra", "repo"), ("/srv/git/repo", "repo"),
                              ("ssh://me@host.invalid:22/~/my_repo-1.0", "my_repo-1.0"),
                              (f"https://{user}@host.invalid", None), ("https://host.invalid", None),
                              ("https://me:a/zebra?b@host.invalid/repo", None), ("https://host.invalid/a%20b", None),
                              ("ext::sh -c zebra", None), ("", None)):
            with self.subTest(address):
                self.assertEqual(place.repo_name(address), name)
        self.setting({"machines": [{"name": "server", "on": "server", "reserve_gb": 0, "clones": ["~"]}]})
        self.fake_hc(f'echo "$@" > {self.base}/sent; cat >> {self.base}/sent')
        self.core()
        for address, name in ((f"https://{user}@host.invalid/team/repo.git?access=zebra", "repo"),
                              ("https://host.invalid/a%20zebra", "mine")):
            with self.subTest(address):
                git(self.repo, "config", "remote.origin.url", address)
                self.run_place()
                with open(os.path.join(self.base, "sent"), encoding="utf-8") as handle:
                    sent = handle.read()
                self.assertNotIn("zebra", sent)
                self.assertIn(f'"name": "{name}"', sent)

    def test_the_example_is_a_valid_setting(self):
        self.assertTrue(place.load_machines(os.path.join(os.path.dirname(SCRIPTS), "place.example.json")))


if __name__ == "__main__":
    unittest.main()
