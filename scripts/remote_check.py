#!/usr/bin/env python3
"""Run the full offline check of one commit on another machine over ssh, while this machine stays free.

Without a commit it takes HEAD, and then the checkout must be clean. The commit can be unpushed. The other machine
runs scripts/worktree_check.py of the commit. A passed check writes a remote stamp, which is not a local stamp and
does not count for a release. The setup is in docs/guides/remote-check.md. Exit codes:
  0      the full check passed there
  2      bad input, no local file with the way to the other machine, or no program for it in HEAD; nothing ran
  3      no result: the connection broke, the time ran out here or there, the other machine refused, or it checked another commit
  other  the check failed there with this code
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading

if __name__ == "__main__":
    sys.dont_write_bytecode = True
if __package__:
    from . import check
else:
    import check

BAD_INPUT, NO_RESULT = 2, 3
AT_LIMIT = 124  # of worktree_check.py: stopped at its limit, so neither passed nor failed
SIGN_OF_LIFE = 10  # seconds; the other side stops the check after 60 seconds without one
HOST_PART = "scripts/remote_check_host.py"


class BadInput(Exception):
    pass


def target():
    """The command that opens a bash on the other machine."""
    path = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "herdr-skill/remote-check.json"
    try:
        if path.stat().st_mode & 0o077:
            raise BadInput(f"{path} is open to other users; run: chmod 600 {path}")
        command = json.loads(path.read_text(encoding="utf-8"))["command"]
    except FileNotFoundError:
        raise BadInput(f"no other machine is set up: {path} does not exist") from None
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise BadInput(f"{path}: cannot read the list `command` ({type(error).__name__})") from None
    if not isinstance(command, list) or not command or not all(isinstance(word, str) and word for word in command):
        raise BadInput(f"{path}: `command` must be a list of words")
    return command


def commit_and_tree(root, name):
    if name is None and not check.clean_tree(root):
        raise BadInput("the checkout has changes; only a commit can go")
    try:
        commit = check.git(root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{name or 'HEAD'}^{{commit}}")
    except OSError:
        raise BadInput(f"not a commit of this repository: {name}") from None
    return commit, check.git(root, "rev-parse", f"{commit}^{{tree}}")


def host_part(root):
    """The program for the other side, as committed: a change that is not committed never goes there."""
    try:
        return check.git(root, "show", f"HEAD:{HOST_PART}").encode()
    except OSError:
        raise BadInput(f"HEAD of {root} has no {HOST_PART}") from None


def make_bundle(root, commit, folder):
    """Bundle the commit. A borrowed clone gives it a name without a write into the repository."""
    common = check.git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    borrowed = folder / "borrowed"
    check.git(root, "clone", "-q", "--shared", "--no-checkout", common, str(borrowed))
    check.git(borrowed, "update-ref", "--no-deref", "HEAD", commit)
    check.git(borrowed, "bundle", "create", "-q", str(folder / "bundle"), "HEAD")
    shallow = Path(common) / "shallow"
    return folder / "bundle", shallow.read_text().split() if shallow.exists() else []


def feed(stream, head, bundle, ended):
    """Send the program, the job and the commit, then a sign of life until the run ends."""
    try:
        stream.write(head)
        with bundle.open("rb") as data:
            shutil.copyfileobj(data, stream)
        stream.flush()
        while not ended.wait(SIGN_OF_LIFE):
            stream.write(b"\n")
            stream.flush()
    except OSError:
        pass  # The connection is gone; the reader sees the end of the output.


def ask(command, program, job, bundle, timeout):
    """Print the output of the other machine as it comes, and return its result or None."""
    token = secrets.token_hex(16)
    job = json.dumps(dict(job, token=token, size=bundle.stat().st_size, timeout=timeout)).encode()
    # bash reads its first line byte by byte, so the rest of the input stays for head and for the program.
    head = b'exec python3 -c "$(head -c %d)"\n%s%s\n' % (len(program), program, job)
    result, ended = None, threading.Event()
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    clock = threading.Timer(timeout, child.kill)
    feeder = threading.Thread(target=feed, args=(child.stdin, head, bundle, ended))
    clock.start()
    feeder.start()
    try:
        for line in child.stdout:
            text, found, answer = line.decode(errors="replace").partition(token)
            print(text, end="", flush=True)
            if found:
                result = json.loads(answer)
                break
        if clock.finished.is_set():
            result = None  # An answer after the end of the time does not count.
    finally:
        clock.cancel()
        ended.set()
        child.kill()  # The other side takes the end of its input as the order to stop.
        child.wait()
        feeder.join()
        child.stdout.close()
        try:
            child.stdin.close()
        except OSError:
            pass
    return result


def main(argv=None, root=check.ROOT):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("commit", nargs="?", help="the commit to check (default: HEAD of a clean checkout)")
    parser.add_argument("--timeout", type=check.positive, default=3600, metavar="SECONDS",
                        help="stop without a result after this time, with the wait for the lock there (default: 3600)")
    args = parser.parse_args(argv)
    try:
        command = target()
        commit, tree = commit_and_tree(root, args.commit)
        program = host_part(root)
    except BadInput as error:
        print(f"remote_check: {error}", file=sys.stderr)
        return BAD_INPUT
    print(f"remote_check: commit {commit}, tree {tree}", flush=True)
    try:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as folder:
            bundle, shallow = make_bundle(root, commit, Path(folder))
            result = ask(command, program, {"commit": commit, "tree": tree, "shallow": shallow}, bundle, args.timeout)
        reason = None
        if result is None:
            reason = "the other machine did not report the end of the check"
        elif (result["commit"], result["tree"], result["clean"]) != (commit, tree, True):
            reason = "the other machine did not check this commit"
        elif result["exit"] < 0:
            reason = "the check was killed there"
        elif result["exit"] == AT_LIMIT:
            reason = "the check there ran into the limit of its time in the lock"
        elif result["exit"] == 0 and not check.full_pass(result["stamp"]):
            reason = "the check there has no whole record of a passed run"
    except (OSError, ValueError, KeyError, TypeError) as error:
        reason = f"{type(error).__name__}: {error}"
    if reason:
        print(f"remote_check: NO RESULT, {reason}. Run the check here: python3 -B scripts/worktree_check.py",
              file=sys.stderr)
        return NO_RESULT
    if result["exit"]:
        print(f"remote_check: FAILED on the other machine, exit {result['exit']}", file=sys.stderr)
        return result["exit"]
    path = check.remote_stamp_path(root, tree)
    path.parent.mkdir(parents=True, exist_ok=True)
    # The record of the check is one level down, so that no reader of a local stamp accepts this file.
    temporary = path.with_name(f"{tree}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"remote": True, "commit": commit, "tree": tree, "check": result["stamp"],
                                     "when": datetime.now(timezone.utc).isoformat()}, indent=2) + "\n",
                         encoding="utf-8")
    temporary.replace(path)
    print(f"remote_check: passed on the other machine. Remote stamp, not for a release: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
