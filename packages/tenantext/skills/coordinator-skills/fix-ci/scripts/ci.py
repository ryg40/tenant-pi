#!/usr/bin/env python3
"""Read the CI checks of one pushed commit of one branch, on GitHub or Forgejo.

  ci.py status            read the checks one time
  ci.py watch             wait for the result, until --timeout
  ci.py logs              save the log of each failed or cancelled job in a new folder

The host comes from the URL of --remote, else of the upstream of the branch, else of the only remote.
GitHub is read with gh. Forgejo is read through its API: TRACKER_API or the Git setting tracker.api gives the
address and must name the server of the remote (for http and https also its scheme and port); without them the
address comes from the URL of the remote. The token GITEA_TOKEN goes only to the server that this setting names;
without the setting, no token is sent.

The commit is the tip of the branch on the remote, and the local branch must be at it too. With --commit, the script
reads that pushed commit, whatever the local branch is at. A repair also needs a checkout at it. The remote branch must
stay at the commit: status and watch look again after each read of the checks, and a branch that moved gives exit 2.
Only runs of the branch and its pull requests count. Another branch or tag can have checks of the same commit.
When the script cannot tell them apart, it cannot read.

Exit codes of status and watch:
  0  green: each check passed, and the host reports success for the commit (watch: in two reads)
  1  failed: a check failed or was cancelled, or a check of --require was skipped
  2  cannot read: no access, no such remote, an answer that is not clear
  3  no checks: the host knows no check of this commit and branch
  4  not finished: a check waits or runs, or a check of --require is missing (watch: the time limit passed)
  5  skipped: the other checks passed, and these did not run
logs exits 0 when it saved a log, 3 when no job failed, and 2 when it cannot read one.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import NamedTuple

GREEN, FAILED, UNREADABLE, NONE, PENDING, SKIPPED = range(6)
WORDS = ("green", "failed", "cannot read", "no checks", "not finished", "skipped")
RED = {"failed", "cancelled"}
PORTS = {"http": 80, "https": 443}
ROLLUP = """query($owner: String!, $name: String!, $oid: GitObjectID!, $endCursor: String) {
  repository(owner: $owner, name: $name) { object(oid: $oid) { ... on Commit { oid statusCheckRollup { state
    contexts(first: 100, after: $endCursor) { pageInfo { hasNextPage endCursor } nodes {
      ... on CheckRun { name status conclusion detailsUrl checkSuite { branch { name } } }
      ... on StatusContext { context state targetUrl } } } } } } } }"""


class Unreadable(Exception):
    """The host or Git gave no clear answer. `final` is false when a later read can succeed."""

    def __init__(self, text, final=True):
        super().__init__(text)
        self.final = final


class TimeUp(Exception):
    """The time limit passed; it also ends a request that still waits for its answer."""


class Check(NamedTuple):
    name: str
    state: str  # passed, failed, cancelled, skipped, waiting, running or missing
    note: str = ""  # the word of the host
    url: str = ""
    id: int = 0  # of an Actions job or run


class Run(NamedTuple):
    ours: bool  # a run of the branch or of its pull request
    ref: str
    check: Check


class Outside(NamedTuple):
    """A check that may belong to no Actions run."""
    ref: "str | None"  # None: the host does not say
    check: Check


def run(*command):
    try:
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=120)
    except FileNotFoundError:
        raise Unreadable(f"{command[0]} is not installed") from None
    except subprocess.TimeoutExpired:
        raise Unreadable(f"{command[0]} gave no answer in 120 s", final=False) from None


def git(*args):
    result = run("git", *args)
    return result.stdout.strip() if result.returncode == 0 else ""


def state_of(word, states):
    if word not in states:
        raise Unreadable(f"unknown state {word!r}")
    return states[word]


class Host:
    """A host gives `runs`, `jobs` of a run, `outside` and `log`; the verdict is the same for each."""

    shared = ()  # the other branches and tags of the remote at the same commit

    def checks(self, commit):
        runs = self.runs(commit)
        checks, calm = [], []  # calm: the links of our runs without a red job
        for item in (item.check for item in runs if item.ours):
            jobs = self.jobs(item)
            checks += jobs
            # A run can wait, or fail at its start, without a job that says so.
            if not jobs or item.state not in {job.state for job in jobs} | {"passed"}:
                checks.append(item)
            if not RED & {item.state, *(job.state for job in jobs)}:
                calm.append(item.url)
        # Read last, so that it also covers what changed since the reads above.
        combined, outside = self.outside(commit)
        others = sorted({*self.shared, *(item.ref for item in runs if not item.ours)})
        for item in outside:
            link = f"{item.check.url}/"
            if item.check.state in RED and any(link.startswith(f"{url}/") for url in calm):
                raise Unreadable(f"{item.check.name!r} is {item.check.state}, but no job of its run is red", final=False)
            if any(link.startswith(f"{known.check.url}/") for known in runs):
                continue  # its run is read above, or belongs to another ref
            if item.ref != self.branch and (item.ref or others):
                raise Unreadable(f"{', '.join(others) or item.ref} has the same commit, and the host does not say "
                                 f"if {item.check.name!r} belongs to {self.branch}")
            checks.append(item.check)
        if checks and combined == "running":
            checks.append(Check("combined status of the commit", "running"))
        elif combined != "passed" and {check.state for check in checks} <= {"passed", "skipped"} and checks:
            shared = f"; {', '.join(others)} has the same commit" if others else ""
            raise Unreadable(f"no check of {self.branch} is red, but the combined status is {combined}{shared}", final=False)
        return checks


class GitHub(Host):
    STATES = {"success": "passed", "skipped": "skipped", "neutral": "skipped", "cancelled": "cancelled",
              "failure": "failed", "error": "failed", "timed_out": "failed", "startup_failure": "failed", "stale": "failed",
              "action_required": "waiting", "in_progress": "running", "pending": "waiting", "expected": "waiting",
              "queued": "waiting", "requested": "waiting", "waiting": "waiting"}

    def __init__(self, slug, branch):
        self.slug, self.branch = slug, branch
        self.label = f"github.com {slug}"

    def api(self, *args):
        """The pages of the answer."""
        result = run("gh", "api", "--hostname", "github.com", "--paginate", "--slurp", *args)
        if result.returncode:
            text = result.stderr.strip()
            raise Unreadable(f"gh api: {text[:300]}", final=not re.search(r"HTTP 5|timeout|connect", text))
        try:
            pages = json.loads(result.stdout)
        except ValueError:
            raise Unreadable("gh api: the answer is not JSON", final=False) from None
        if not pages:
            raise Unreadable("gh api: the answer has no page", final=False)
        return pages

    def list(self, path, key):
        pages = self.api(f"repos/{self.slug}/actions/{path}per_page=100")
        found = [item for page in pages for item in page[key]]
        if len(found) != pages[-1]["total_count"]:
            raise Unreadable(f"the host did not send each of the {key}", final=False)
        return found

    def check(self, name, item, url):
        word = (item.get("conclusion") or item.get("status") or item["state"]).lower()
        return Check(name, state_of(word, self.STATES), word, url, item.get("id", 0))

    def runs(self, commit):
        return [Run(item["head_branch"] == self.branch and (item["head_repository"] or {}).get("full_name") == self.slug,
                    item["head_branch"] or "a deleted ref",
                    self.check(f"{item['name']} ({item['event']})", item, item["html_url"]))
                for item in self.list(f"runs?head_sha={commit}&", "workflow_runs") if item["head_sha"] == commit]

    def jobs(self, item):
        return [self.check(f"{item.name} / {job['name']}", job, job["html_url"])
                for job in self.list(f"runs/{item.id}/jobs?", "jobs")]

    def outside(self, commit):
        owner, name = self.slug.split("/")
        found, states = [], set()
        for page in self.api("graphql", "-f", f"query={ROLLUP}", "-f", f"owner={owner}", "-f", f"name={name}",
                             "-f", f"oid={commit}"):
            answer = page["data"]["repository"]["object"]
            if not answer or answer["oid"] != commit:
                raise Unreadable(f"the host does not know commit {commit}")
            rollup = answer["statusCheckRollup"] or {"state": "PENDING", "contexts": {"nodes": []}}
            states.add({"SUCCESS": "passed", "PENDING": "running", "EXPECTED": "running"}.get(rollup["state"], "failed"))
            for item in rollup["contexts"]["nodes"]:
                branch = (item.get("checkSuite") or {}).get("branch") or {}
                found.append(Outside(branch.get("name"), self.check(item.get("name") or item["context"], item,
                                                                    item.get("detailsUrl") or item.get("targetUrl") or "")))
        return worst(states), found

    def log(self, job):
        result = run("gh", "run", "view", "--job", str(job.id), "--log-failed", "-R", f"github.com/{self.slug}")
        if result.returncode or not result.stdout.strip():  # cancelled, or other jobs of the run still work
            result = run("gh", "api", "--hostname", "github.com", f"repos/{self.slug}/actions/jobs/{job.id}/logs")
        if result.returncode:
            raise Unreadable(f"log of job {job.id}: {result.stderr.strip()[:300]}")
        return result.stdout


class Forgejo(Host):
    STATES = {"success": "passed", "failure": "failed", "error": "failed", "warning": "failed",
              "cancelled": "cancelled", "skipped": "skipped", "pending": "waiting", "running": "running",
              "waiting": "waiting", "blocked": "waiting"}

    def __init__(self, api, token, branch):
        self.api, self.token, self.branch = api, token, branch
        self.slug = api.rsplit("/repos/", 1)[-1]
        self.label = f"{urllib.parse.urlsplit(api).hostname} {self.slug}"

    def get(self, path):
        request = urllib.request.Request(self.api + path)
        if self.token:  # urllib sends an unredirected header to no other server
            request.add_unredirected_header("Authorization", f"token {self.token}")
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            hint = "" if self.token else " (no token sent; TRACKER_API names the server that gets it)"
            raise Unreadable(f"GET {path}: HTTP {error.code}{hint}", final=error.code < 500) from None
        except OSError as error:
            raise Unreadable(f"GET {path}: {getattr(error, 'reason', error)}", final=False) from None

    def json(self, path, kind=dict):
        try:
            data = json.loads(self.get(path))
        except ValueError:
            data = None
        if not isinstance(data, kind):
            raise Unreadable(f"GET {path}: the answer has another form", final=False)
        return data

    def runs(self, commit):
        answer = self.json(f"/actions/runs?head_sha={commit}&limit=50")
        found = answer.get("workflow_runs") or []
        if len(found) != answer["total_count"]:
            raise Unreadable("the host did not send each run of the commit", final=False)
        return [Run(self.ours(item["prettyref"]), item["prettyref"],
                    Check(f"{item['workflow_id']} ({item['event']})", state_of(item["status"], self.STATES),
                          "needs approval" if item.get("need_approval") else item["status"], item["html_url"], item["id"]))
                for item in found if item["commit_sha"] == commit]

    def ours(self, ref):
        if not re.fullmatch(r"#\d+", ref):
            return ref == self.branch
        head = self.json(f"/pulls/{ref[1:]}")["head"]
        return head["ref"] == self.branch and (head["repo"] or {}).get("full_name") == self.slug

    def jobs(self, item):
        return [Check(f"{item.name} / {job['name']}", state_of(job["status"], self.STATES), job["status"],
                      job.get("html_url") or item.url, job["id"])
                for job in self.json(f"/actions/runs/{item.id}/jobs", list)]

    def outside(self, commit):
        found, states, page = {}, set(), 1  # by name: the combined status holds one status for each
        while True:
            answer = self.json(f"/commits/{commit}/status?limit=50&page={page}")
            part = {item["context"]: item for item in answer.get("statuses") or []}
            total = answer["total_count"]
            # For a commit without a status, Forgejo sends each field empty, also the commit.
            if answer["sha"] != commit and (part or total or answer["sha"] or answer["state"]):
                raise Unreadable(f"the host answered for commit {answer['sha']!r}")
            fresh = part.keys() - found.keys()
            if fresh or page == 1:
                states.add({"success": "passed", "pending": "running", "": "running"}.get(answer["state"], "failed"))
            found.update(part)
            if len(found) >= total or not fresh:
                break
            page += 1
        if len(found) < total:
            raise Unreadable("the host did not send each status", final=False)
        return worst(states), [
            Outside(None, Check(name, state_of(item.get("status"), self.STATES), item.get("description") or "",
                                urllib.parse.urljoin(self.api, item.get("target_url") or "")))
            for name, item in found.items()]

    def log(self, job):
        return self.get(f"/actions/jobs/{job.id}/logs").decode("utf-8", "replace")


def worst(states):
    return next((state for state in ("failed", "running") if state in states), "passed")


def choose_host(remote, branch):
    url = git("remote", "get-url", remote)
    match = re.fullmatch(r"(?:(\w+)://)?(?:[^@/]*@)?([^:/]+)(:\d+(?=/))?[:/](.+)", url)
    parts = match.group(4).strip("/").removesuffix(".git").split("/") if match else []
    if len(parts) < 2:
        raise Unreadable("the URL of the remote names no server with owner and repository")
    scheme, named, port = match.group(1), match.group(2).lower(), match.group(3) or ""
    server, slug = named, "/".join(parts[-2:])
    web = scheme in PORTS
    if scheme in (None, "ssh"):  # the name can be an alias of the SSH configuration, and the port is not the one of the API
        lines = run("ssh", "-G", "--", named).stdout.splitlines()
        server = next((line.split()[1].lower() for line in lines if line.startswith("hostname ")), named)
        scheme, port = "https", ""
    if server in ("github.com", "ssh.github.com"):
        return GitHub(slug, branch)
    configured = (os.environ.get("TRACKER_API") or git("config", "--get", "tracker.api")).rstrip("/")
    if not configured:
        return Forgejo(f"{scheme}://{server}{port}/api/v1/repos/{slug}", "", branch)
    tracker = urllib.parse.urlsplit(configured)
    tracker_port = tracker.port or PORTS.get(tracker.scheme)
    if tracker.hostname not in (server, named) or web and (
            (tracker.scheme, tracker_port) != (scheme, int(port[1:] or PORTS[scheme]))):
        raise Unreadable(f"the tracker address names {tracker.scheme}://{tracker.hostname}:{tracker_port}, "
                         f"but {remote} is on {scheme}://{server}{port}")
    return Forgejo(f"{configured.rsplit('/repos/', 1)[0]}/repos/{slug}", os.environ.get("GITEA_TOKEN", ""), branch)


def resolve(args):
    """`(host, full commit hash)` of the arguments, which keep the branch, the remote and the commit for the next read."""
    branch = args.branch or git("symbolic-ref", "--quiet", "--short", "HEAD")
    if not branch:
        raise Unreadable("HEAD is on no branch; name --branch")
    remotes = git("remote").split()
    remote = args.remote or git("config", "--get", f"branch.{branch}.remote")
    if not remote and len(remotes) == 1:
        remote = remotes[0]
    if not remote:
        raise Unreadable(f"the branch has no upstream; name --remote ({', '.join(remotes) or 'this repository has none'})")
    if remote not in remotes:
        raise Unreadable(f"no remote {remote!r} ({', '.join(remotes) or 'this repository has none'})")
    args.branch, args.remote = branch, remote
    listed = run("git", "ls-remote", "--heads", "--tags", remote)
    if listed.returncode:
        raise Unreadable(f"git ls-remote {remote}: {listed.stderr.strip()[:300]}", final=False)
    # An annotated tag has a second line, with ^{}, that gives its commit.
    refs = {ref.removesuffix("^{}"): tip for tip, ref in (line.split("\t") for line in listed.stdout.splitlines())}
    if f"refs/tags/{branch}" in refs:
        raise Unreadable(f"{remote} has a tag and a branch {branch}, and the host names their runs alike")
    commit = refs.pop(f"refs/heads/{branch}", None)
    if not commit:
        raise Unreadable(f"{remote} has no branch {branch!r}")
    if args.commit:
        if commit != args.commit:
            raise Unreadable(f"{branch} is at {commit} on {remote}, not at {args.commit}")
    elif commit != (local := git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")):
        here = f"{branch} is at {local} here" if local else f"no branch {branch!r} is here"
        raise Unreadable(f"{here}, and {remote} has it at {commit}. To read that commit, add --commit {commit}. "
                         "A repair also needs a checkout at it")
    args.commit = commit
    host = choose_host(remote, branch)
    host.shared = [ref.split("/", 2)[2] for ref, tip in refs.items() if tip == commit]
    return host, commit


def matches(check, pattern):
    """Only * is a wildcard: a check name can hold any other character."""
    return re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), check.name, re.DOTALL)


def judge(checks, require=()):
    """`(exit code, checks)`: --require only adds demands, so each check counts."""
    if not checks:
        return NONE, checks
    checks = checks + [Check(name, "missing", "required, not reported") for name in require
                       if not any(matches(check, name) for check in checks)]
    states = {check.state for check in checks}
    if states & RED or any(check.state == "skipped" and matches(check, name) for check in checks for name in require):
        return FAILED, checks
    if states & {"waiting", "running", "missing"}:
        return PENDING, checks
    return (SKIPPED if "skipped" in states else GREEN), checks


def watch(read, interval):
    """Read until the result is final. A late workflow can still report, so green needs two equal reads."""
    errors, last = 0, Unreadable("the time limit passed before the first full read")
    try:
        while True:
            try:
                result, errors = read(), 0
            except Unreadable as error:
                result, errors = error, errors + 1
                if error.final or errors == 3:
                    raise
            else:
                if result[0] == FAILED or (result[0] in (GREEN, SKIPPED) and result == last):
                    return result
            last = result
            time.sleep(interval)
    except TimeUp:
        if isinstance(last, Unreadable):
            raise last from None
        return (PENDING, last[1]) if last[0] in (GREEN, SKIPPED) else last


def plain(text):
    """One line without control characters: names and notes come from the host."""
    return "".join(char if char.isprintable() else " " for char in str(text))


def save_logs(host, commit):
    jobs = [job for item in host.runs(commit) if item.ours for job in host.jobs(item.check) if job.state in RED]
    if not jobs:
        print(f"no failed job of commit {commit} on {host.label}; another failed check has only its link in status")
        return NONE
    print(f"logs of commit {commit} of {host.branch} on {host.label}")
    folder, code = Path(tempfile.mkdtemp(prefix="ci-logs-")), UNREADABLE
    for job in jobs:
        print(f"{job.state:<9} job {job.id}  {plain(job.name)}  {plain(job.url)}")
        try:
            text = host.log(job)
        except Unreadable as error:
            print(f"  no log: {plain(error)}")
            continue
        path = folder / f"job-{job.id}.log"
        path.write_text(text, encoding="utf-8")
        print(f"  {path} ({len(text.splitlines())} lines)")
        code = GREEN
    return code


def positive(text):
    value = float(text)
    if not 0 < value < 1e6:
        raise argparse.ArgumentTypeError("must be above 0")
    return value


def full_hash(text):
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", text.lower()):
        raise argparse.ArgumentTypeError("must be a full commit hash")
    return text.lower()


def time_up(*_):
    raise TimeUp


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("status", "watch", "logs"))
    parser.add_argument("--remote", help="the Git remote whose host is read")
    parser.add_argument("--branch", help="default: the current branch")
    parser.add_argument("--commit", action="append", type=full_hash, metavar="HASH",
                        help="the full hash of the pushed commit to read, whatever the local branch is at; "
                             "a repair also needs a checkout at it")
    parser.add_argument("--require", action="append", default=[], metavar="NAME",
                        help="a check that must exist and pass, as the output names it; * matches any text; repeatable; "
                             "`gh pr checks NUMBER --required -R OWNER/REPO` lists those of a GitHub pull request")
    parser.add_argument("--timeout", type=positive, default=3600,
                        help="time limit of the whole command in seconds (default: 3600)")
    parser.add_argument("--interval", type=positive, default=30, help="pause between two reads in seconds (default: 30)")
    args = parser.parse_args(argv)
    if args.commit and len(args.commit) > 1:
        parser.error("--commit can stand only one time; after a push, the new hash replaces the old one")
    args.commit = args.commit[0] if args.commit else None
    signal.signal(signal.SIGALRM, time_up)
    try:
        signal.setitimer(signal.ITIMER_REAL, args.timeout)
        if args.command == "logs":
            return save_logs(*resolve(args))
        host = commit = None

        def read():
            nonlocal host, commit
            host, commit = resolve(args)
            result = judge(host.checks(commit), args.require)
            # The refs can change while the host answers; resolve refuses a branch that moved.
            if resolve(args)[0].shared != host.shared:
                raise Unreadable(f"the other refs at commit {commit} changed during the read", final=False)
            return result

        code, checks = watch(read, args.interval) if args.command == "watch" else read()
        signal.setitimer(signal.ITIMER_REAL, 0)
    except TimeUp:
        print("RESULT cannot read: the time limit passed")
        return UNREADABLE
    except Unreadable as error:
        print(f"RESULT cannot read: {plain(error)}")
        return UNREADABLE
    except (KeyError, TypeError, AttributeError, IndexError, ValueError) as error:
        print(f"RESULT cannot read: an address or an answer has another form ({type(error).__name__}: {plain(error)})")
        return UNREADABLE
    for check in checks:
        print("  ".join(filter(None, (f"{check.state:<9}", plain(check.name), plain(check.note), plain(check.url)))))
    print(f"RESULT {WORDS[code]}: commit {commit} of {host.branch} on {host.label}")
    return code


if __name__ == "__main__":
    sys.exit(main())
