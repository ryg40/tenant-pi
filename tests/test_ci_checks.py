"""ci.py of the skill fix-ci calls nothing green that is not green for the asked commit of the asked branch.

A local server stands in for Forgejo, and small programs for gh and ssh. No test needs the network.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "packages/tenantext/skills/coordinator-skills/fix-ci/scripts/ci.py"
OTHER = "b" * 40
GREEN, FAILED, UNREADABLE, NONE, PENDING, SKIPPED = range(6)
TOKEN = "planted" + "-value"
# A gh that answers from a file: the key is the longest one that is a part of its arguments.
FAKE_GH = """import json, os, sys
answers = json.load(open(os.environ["GH_ANSWERS"]))
keys = [key for key in answers if key in " ".join(sys.argv[1:])]
if not keys:
    sys.exit("HTTP 404")
page = answers[max(keys, key=len)]
print(json.dumps([] if page is None else [page]))
"""
# An ssh that knows one repository, whatever the server is.
FAKE_SSH = """import os, sys
if "-G" in sys.argv:
    print("hostname", sys.argv[-1])
else:
    os.execvp("git", ["git", "upload-pack", os.environ["FAR"]])
"""
# A Git transport to the same repository, for a remote whose URL no server answers.
FAKE_TRANSPORT = """import os
os.execvp("git", ["git", "remote-ext", "origin", "git upload-pack " + os.environ["FAR"]])
"""


class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        server = self.server
        server.seen.append((self.path, self.headers.get("Authorization")))
        server.wake.wait(server.delay)
        code, body = 404, {}
        for part, replies in server.replies.items():
            if part in self.path:  # one reply for each read; the last one stays
                code, body = replies.pop(0) if len(replies) > 1 else replies[0]
        body = body() if callable(body) else body  # something happens while the reader waits
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except BrokenPipeError:  # the reader gave up at its time limit
            pass

    def log_message(self, *args):
        pass


class CiCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.far, self.bin = (Path(folder.name, name) for name in ("here", "far.git", "bin"))
        self.bin.mkdir()
        for name, text in (("gh", FAKE_GH), ("ssh", FAKE_SSH), ("git-remote-far", FAKE_TRANSPORT)):
            (self.bin / name).write_text(f"#!{sys.executable}\n{text}")
            (self.bin / name).chmod(0o755)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "topic", str(self.far)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "topic", str(self.root)], check=True)
        self.commit = self.new_commit()
        self.git("push", "-q", str(self.far), "topic")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@localhost", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def new_commit(self):
        self.git("commit", "-q", "--allow-empty", "-m", "one")
        return self.git("rev-parse", "HEAD")

    def ci(self, *args, **env):
        base = {key: value for key, value in os.environ.items() if key not in ("TRACKER_API", "GITEA_TOKEN")}
        base |= {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "FAR": str(self.far)}
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], cwd=self.root, env={**base, **env},
                              capture_output=True, text=True, timeout=60)

    def expect(self, code, result):
        self.assertEqual(code, result.returncode, result.stdout + result.stderr)
        return result.stdout


class ForgejoTest(CiCase):
    def setUp(self):
        super().setUp()
        self.server = self.start_server()
        self.api = f"http://127.0.0.1:{self.server.server_port}/api/v1/repos/o/r"
        self.git("remote", "add", "origin", "git@127.0.0.1:o/r.git")

    def start_server(self):
        server = HTTPServer(("127.0.0.1", 0), Server)
        server.seen, server.replies, server.delay, server.wake = [], {}, 0, threading.Event()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for step in (server.server_close, server.shutdown, server.wake.set):
            self.addCleanup(step)
        return server

    def during_the_first_read(self, *command):
        """Start a Git command at the first request of the next read; the request waits for its end."""
        self.server.seen.clear()
        self.server.wake.clear()
        self.server.delay = 20

        def change():
            while not self.server.seen:
                time.sleep(0.01)
            self.git(*command)
            self.server.wake.set()

        threading.Thread(target=change, daemon=True).start()

    def ask(self, *args, **env):
        result = self.ci(*args, **{"TRACKER_API": self.api, "GITEA_TOKEN": TOKEN, **env})
        self.assertNotIn(TOKEN, result.stdout + result.stderr)
        return result

    def serve(self, *runs, state=None, outside=(), sha=None):
        """Each run is `(ref, states of its jobs)`; the statuses of the commit follow from the jobs."""
        listed, statuses = [], [{"context": f"outside {number}", "status": item, "target_url": "https://ci.invalid/1"}
                                for number, item in enumerate(outside)]
        self.server.replies = {}
        for number, (ref, jobs) in enumerate(runs, 1):
            words = [word for word in ("failure", "cancelled", "waiting", "running", "success", "skipped") if word in jobs]
            listed.append({"id": number, "workflow_id": f"w{number}", "event": "push", "prettyref": ref,
                           "status": words[0] if words else "waiting", "html_url": f"{self.api}/actions/runs/{number}",
                           "commit_sha": self.commit})
            self.server.replies[f"/actions/runs/{number}/jobs"] = [(200, [
                {"id": number * 10 + index, "name": f"job {index}", "status": word} for index, word in enumerate(jobs)])]
            statuses += [{"context": f"w{number} / job {index}", "target_url": f"{self.api}/actions/runs/{number}/jobs/{index}",
                          "status": {"waiting": "pending", "running": "pending", "cancelled": "failure"}.get(word, word)}
                         for index, word in enumerate(jobs)]
        if state is None:
            words = {item["status"] for item in statuses}
            state = next((word for word in ("failure", "pending") if word in words), "success") if statuses else ""
        self.server.replies["/actions/runs?"] = [(200, {"total_count": len(listed), "workflow_runs": listed})]
        combined = {"sha": sha or self.commit, "total_count": len(statuses), "state": state, "statuses": statuses}
        self.server.replies["/status?"] = [(200, combined)]
        return combined

    def test_each_state_of_the_commit_has_its_exit_code(self):
        for code, jobs in ((GREEN, ("success", "success")), (FAILED, ("failure", "running")),
                           (PENDING, ("waiting", "success")), (SKIPPED, ("success", "skipped"))):
            with self.subTest(jobs=jobs):
                self.serve(("topic", jobs))
                self.expect(code, self.ask("status"))
        self.serve()
        self.expect(NONE, self.ask("status"))

    def test_a_result_of_another_ref_does_not_count(self):
        self.serve(("main", ("success",)))
        self.expect(NONE, self.ask("status"))
        self.serve(("main", ("success",)), ("topic", ("success",)))
        self.expect(GREEN, self.ask("status"))
        # The host cannot say which of the two refs these belong to.
        self.serve(("main", ("failure",)), ("topic", ("success",)))
        self.expect(UNREADABLE, self.ask("status"))
        self.serve(("main", ("success",)), outside=("success",))
        self.expect(UNREADABLE, self.ask("status"))

    def test_a_check_without_a_ref_needs_a_commit_of_one_ref(self):
        self.serve(outside=("success",))
        self.expect(GREEN, self.ask("status"))
        self.git("tag", "-a", "-m", "one", "v1")
        for ref in ("topic:refs/heads/main", "v1"):
            with self.subTest(ref=ref):
                self.git("push", "-q", str(self.far), ref)
                self.expect(UNREADABLE, self.ask("status"))
                self.git("push", "-q", str(self.far), ":refs/heads/main")

    def test_a_red_status_of_a_run_without_a_red_job_is_read_again(self):
        red = self.serve(("topic", ("cancelled",)))
        green = self.serve(("topic", ("success",)))
        self.server.replies["/status?"] = [(200, {**red, "state": "success"})]
        self.expect(UNREADABLE, self.ask("status"))
        self.server.replies["/status?"].append((200, green))
        self.server.seen.clear()
        self.expect(GREEN, self.ask("watch", "--interval", "0.1"))
        # The refused read, and then at least the two equal ones.
        self.assertLessEqual(3, sum("/status?" in path for path, _ in self.server.seen))

    def test_logs_are_those_of_the_red_jobs_of_the_branch(self):
        self.serve(("main", ("failure",)), ("topic", ("failure", "success")))
        self.server.replies["/logs"] = [(200, b"first error")]
        self.expect(0, self.ask("logs", TMPDIR=str(self.bin)))
        self.assertEqual(["job-20.log"], [path.name for path in self.bin.glob("ci-logs-*/*")])

    def test_a_pull_request_counts_when_its_head_is_the_branch(self):
        for code, head, repository in ((GREEN, "topic", "o/r"), (NONE, "topic", "fork/r"), (NONE, "main", "o/r")):
            with self.subTest(head=head, repository=repository):
                self.serve(("#5", ("success",)))
                self.server.replies["/pulls/5"] = [(200, {"head": {"ref": head, "repo": {"full_name": repository}}})]
                self.expect(code, self.ask("status"))

    def test_require_hides_no_other_check(self):
        for code, jobs, state in ((FAILED, ("success", "cancelled"), None), (UNREADABLE, ("success", "skipped"), "failure"),
                                  (SKIPPED, ("success", "skipped"), None), (GREEN, ("success", "success"), None)):
            with self.subTest(jobs=jobs, state=state):
                self.serve(("topic", jobs), state=state)
                output = self.expect(code, self.ask("status", "--require", "*job 0"))
                self.assertEqual("cancelled" in jobs, "\ncancelled " in f"\n{output}")
        self.serve(("topic", ("success", "skipped")))
        self.expect(FAILED, self.ask("status", "--require", "*job 1"))
        self.serve(("topic", ("success",)))
        self.expect(PENDING, self.ask("status", "--require", "deploy"))

    def test_only_the_star_is_a_wildcard_in_require(self):
        self.serve(("topic", ("success",)))
        for code, name in ((GREEN, "w1 (push) / job 0"), (GREEN, "w1*0"), (PENDING, "* / job [0]"), (PENDING, "* / job ?")):
            with self.subTest(name=name):
                self.expect(code, self.ask("status", "--require", name))
        jobs = self.server.replies["/actions/runs/1/jobs"][0][1]
        jobs[0]["name"] = "test [linux]"
        self.expect(GREEN, self.ask("status", "--require", "*test [linux]"))

    def test_a_run_that_waits_without_a_job_is_not_green(self):
        self.serve(("topic", ("success",)), ("topic", ()))
        self.expect(PENDING, self.ask("status"))

    def test_an_answer_that_is_not_clear_is_not_green(self):
        combined = self.serve(("topic", ("success",)))
        for code, body in ((200, b"<html>sign in</html>"), (200, []), (404, {}), (200, {"state": "success"}), (200, {**combined, "sha": OTHER}),
                           (200, {"sha": OTHER, "total_count": 0, "state": "success", "statuses": []}),
                           (200, {**combined, "total_count": 2}), (200, {**combined, "state": "failure"})):
            with self.subTest(code=code, body=body):
                self.server.replies["/status?"] = [(code, body)]
                self.expect(UNREADABLE, self.ask("status"))
        self.serve(("topic", ("new-state",)))
        self.expect(UNREADABLE, self.ask("status"))
        self.serve(("topic", ("success",)))
        self.server.replies["/actions/runs?"][0][1]["total_count"] = 2
        self.expect(UNREADABLE, self.ask("status"))

    def test_watch_counts_a_check_that_reports_after_a_green_read(self):
        self.serve(("topic", ("failure",)))
        late = self.server.replies["/actions/runs/1/jobs"][0]
        self.serve(("topic", ("success",)))
        self.server.replies["/actions/runs/1/jobs"].append(late)
        self.expect(FAILED, self.ask("watch", "--interval", "0.1"))
        self.serve(("topic", ("success",)))
        self.expect(GREEN, self.ask("watch", "--interval", "0.1"))

    def test_a_ref_that_comes_to_the_commit_during_the_first_read_counts(self):
        self.serve(outside=("success",))
        for command in ("status", "watch"):
            with self.subTest(command=command):
                self.during_the_first_read("push", "-q", str(self.far), "topic:refs/heads/main")
                result = self.ask(command, "--interval", "0.1")
                self.git("push", "-q", str(self.far), ":refs/heads/main")
                self.expect(UNREADABLE, result)

    def test_watch_keeps_the_branch_and_the_remote_of_the_first_read(self):
        self.serve(("topic", ("success",)))
        for change, undo in ((("remote", "add", "second", "git@127.0.0.1:o/other.git"), ("remote", "remove", "second")),
                             (("switch", "-q", "-c", "other"), ("switch", "-q", "topic"))):
            with self.subTest(change=change):
                self.during_the_first_read(*change)
                result = self.ask("watch", "--interval", "0.1")
                self.git(*undo)
                self.expect(GREEN, result)

    def test_one_time_limit_holds_for_the_whole_watch(self):
        self.serve(("topic", ("waiting",)))
        self.expect(PENDING, self.ask("watch", "--timeout", "2", "--interval", "0.1"))
        self.serve(("topic", ("success",)))
        self.server.delay = 20
        start = time.monotonic()
        self.expect(UNREADABLE, self.ask("watch", "--timeout", "1"))
        self.assertLess(time.monotonic() - start, 10)

    def test_the_token_goes_only_to_the_server_of_the_remote(self):
        self.serve(("topic", ("success",)))
        self.expect(GREEN, self.ask("status"))
        self.assertEqual({f"token {TOKEN}"}, {token for *_, token in self.server.seen})
        self.server.seen.clear()
        # The repository moved to another server, and the tracker address still names the old one.
        self.git("remote", "set-url", "origin", "git@new.invalid:o/r.git")
        self.expect(UNREADABLE, self.ask("status"))
        self.expect(UNREADABLE, self.ask("status", TRACKER_API="https://new.invalid:3x/api/v1"))
        self.assertEqual([], self.server.seen)
        # No tracker address: the server of the named remote is read without the token.
        self.git("remote", "add", "upstream", "git@new.invalid:o/r.git")
        self.server.replies["/info/refs"] = [(200, f"{self.commit}\trefs/heads/topic\n".encode())]
        for remote, other in (("origin", "upstream"), ("upstream", "origin")):
            with self.subTest(remote=remote):
                self.git("remote", "set-url", remote, f"http://127.0.0.1:{self.server.server_port}/o/r.git")
                self.git("remote", "set-url", other, "git@new.invalid:o/r.git")
                self.server.seen.clear()
                self.expect(GREEN, self.ask("status", "--remote", remote, TRACKER_API=""))
                self.assertEqual({None}, {token for *_, token in self.server.seen})

    def test_a_web_remote_and_the_tracker_have_one_scheme_and_port(self):
        self.serve(("topic", ("success",)))
        other = self.start_server()
        for server in (self.server, other):
            server.replies["/info/refs"] = [(200, f"{self.commit}\trefs/heads/topic\n".encode())]
        self.git("remote", "set-url", "origin", f"http://127.0.0.1:{self.server.server_port}/o/r.git")
        self.expect(GREEN, self.ask("status"))
        self.server.seen.clear()
        self.git("remote", "set-url", "origin", f"http://127.0.0.1:{other.server_port}/o/r.git")
        self.expect(UNREADABLE, self.ask("status"))
        self.git("remote", "set-url", "origin", f"https://127.0.0.1:{self.server.server_port}/o/r.git")
        self.git("config", "remote.origin.vcs", "far")
        self.expect(UNREADABLE, self.ask("status"))
        self.assertEqual([], self.server.seen)

    def test_a_named_pushed_commit_is_read_without_the_local_branch(self):
        self.serve(("topic", ("failure",)))
        self.server.replies["/logs"] = [(200, b"first error")]
        named = ("--branch", "topic", "--commit", self.commit)
        self.new_commit()
        self.git("switch", "-q", "-c", "other")
        for change in (("branch", "-f", "topic"), ("branch", "-D", "topic")):
            with self.subTest(change=change):
                self.git(*change)
                self.server.seen.clear()
                refused = self.expect(UNREADABLE, self.ask("status", "--branch", "topic"))
                self.assertIn(self.commit, refused)
                self.expect(UNREADABLE, self.ask("logs", "--branch", "topic", TMPDIR=str(self.bin)))
                self.assertEqual([], self.server.seen)
                self.expect(FAILED, self.ask("status", *named))
                self.expect(0, self.ask("logs", *named, TMPDIR=str(self.bin)))

    def test_a_named_commit_must_be_the_whole_hash_of_the_pushed_tip(self):
        self.serve(("topic", ("success",)))
        new = self.new_commit()
        # A wrong commit also exits 2, so the text shows which refusal it is.
        for name, refusal in ((self.commit[:12], "must be a full commit hash"), ("topic", "must be a full commit hash"),
                              (new, f"topic is at {self.commit} on origin, not at {new}")):
            for command in ("status", "logs"):
                with self.subTest(name=name, command=command):
                    result = self.ask(command, "--commit", name)
                    self.expect(UNREADABLE, result)
                    self.assertIn(refusal, result.stdout + result.stderr)
        self.assertEqual([], self.server.seen)
        self.git("-C", str(self.far), "update-ref", "-d", "refs/heads/topic")
        self.expect(UNREADABLE, self.ask("status", "--commit", self.commit))
        self.assertEqual([], self.server.seen)

    def test_one_call_names_one_commit(self):
        self.serve(("topic", ("success",)))
        self.expect(GREEN, self.ask("status", "--commit", self.commit.upper()))
        self.server.seen.clear()
        self.expect(UNREADABLE, self.ask("status", "--commit", OTHER, "--commit", self.commit))
        self.assertEqual([], self.server.seen)

    def test_a_branch_that_moves_during_the_last_read_is_not_green(self):
        new = self.new_commit()
        self.git("reset", "-q", "--soft", self.commit)
        for command, before in (("status", 0), ("watch", 1)):  # watch needs two equal reads
            for named in ((), ("--commit", self.commit)):
                with self.subTest(command=command, named=named):
                    combined = self.serve(("topic", ("success",)))
                    self.server.replies["/status?"] = [(200, combined)] * before + [
                        (200, lambda: self.git("push", "-q", str(self.far), f"{new}:refs/heads/topic") or combined)]
                    result = self.ask(command, *named, "--interval", "0.1")
                    self.git("push", "-q", "-f", str(self.far), "topic")
                    self.assertIn(new, self.expect(UNREADABLE, result))


class GitHubTest(CiCase):
    def setUp(self):
        super().setUp()
        self.git("remote", "add", "origin", "git@github.com:o/r.git")

    def status(self, *runs, state="SUCCESS", outside=(), oid=None, repository="o/r"):
        """Each run is `(ref, conclusions of its jobs)`, each outside check `(ref, conclusion)`."""
        listed, answers = [], {}
        for number, (ref, jobs) in enumerate(runs, 1):
            word = next((word for word in ("failure", "cancelled") if word in jobs), "success")
            listed.append({"id": number, "name": "same name", "event": "push", "head_branch": ref, "head_sha": self.commit,
                           "head_repository": {"full_name": repository}, "status": "completed", "conclusion": word,
                           "html_url": f"https://github.com/o/r/actions/runs/{number}"})
            answers[f"actions/runs/{number}/jobs"] = {"total_count": len(jobs), "jobs": [
                {"id": index, "name": f"job {index}", "status": "completed", "conclusion": item, "html_url": "u"}
                for index, item in enumerate(jobs)]}
        nodes = [{"name": "service", "status": "COMPLETED", "conclusion": item.upper(), "detailsUrl": "https://ci.invalid/1",
                  "checkSuite": {"branch": ref and {"name": ref}}} for ref, item in outside]
        answers["actions/runs?"] = {"total_count": len(listed), "workflow_runs": listed}
        answers["graphql"] = {"data": {"repository": {"object": {
            "oid": oid or self.commit, "statusCheckRollup": {"state": state, "contexts": {"nodes": nodes}}}}}}
        (self.root / "answers.json").write_text(json.dumps(answers))
        return self.ci("status", GH_ANSWERS=str(self.root / "answers.json"))

    def test_only_checks_of_the_branch_count(self):
        self.expect(GREEN, self.status(("topic", ("success",)), ("v1", ("success",))))
        self.expect(NONE, self.status(("v1", ("success",))))
        self.expect(NONE, self.status(("topic", ("success",)), repository="fork/r"))
        self.expect(UNREADABLE, self.status(("topic", ("success",)), outside=(("v1", "success"),)))
        self.expect(UNREADABLE, self.status(("topic", ("success",)), ("v1", ("failure",)), state="FAILURE"))
        self.expect(UNREADABLE, self.status(("topic", ("success",)), oid=OTHER))

    def test_no_red_check_is_hidden(self):
        # Two workflows with one name, and a check of another service.
        self.expect(FAILED, self.status(("topic", ("failure",)), ("topic", ("success",)), state="FAILURE"))
        output = self.expect(FAILED, self.status(("topic", ("success", "cancelled")), state="FAILURE"))
        self.assertIn("\ncancelled ", f"\n{output}")
        self.expect(FAILED, self.status(("topic", ("success",)), outside=(("topic", "failure"),), state="FAILURE"))
        self.expect(PENDING, self.status(("topic", ("success",)), state="PENDING"))
        self.expect(SKIPPED, self.status(("topic", ("success", "skipped"))))

    def test_an_answer_without_a_page_is_not_green(self):
        self.expect(GREEN, self.status(("topic", ("success",))))
        answers = json.loads((self.root / "answers.json").read_text())
        (self.root / "answers.json").write_text(json.dumps({**answers, "graphql": None}))
        self.expect(UNREADABLE, self.ci("status", GH_ANSWERS=str(self.root / "answers.json")))

    def test_a_tag_with_the_name_of_the_branch_is_refused(self):
        self.git("push", "-q", str(self.far), "topic:refs/tags/topic")
        self.expect(UNREADABLE, self.status(("topic", ("success",))))


if __name__ == "__main__":
    unittest.main()
