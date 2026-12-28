#!/usr/bin/env python3
"""Two records in the words of their writer: `commandr done` (a deliverable) and `commandr digest add` (what Commandr changed).

Each is one line in a file of the store. A line is checked before it is written and again when it is read; nothing here
makes, changes or shortens a text.
"""
import argparse
from contextlib import contextmanager
import errno
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import time
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "watch"))
import readers  # noqa: E402
from readers import AHEAD, BadInput, NAME, clean, epoch, iso  # noqa: E402
from watch import guarded  # noqa: E402

V, MOST = 1, 16 << 20
KINDS = ("faster", "safer", "looks better", "new ability", "fixed", "cheaper", "upkeep")
STATES = ("planned", "moving", "waits for you", "done", "live")
TEXTS = {"repo": 100, "goal_revision": 40, "name": 80, "result_for_user": 300, "before": 100, "after": 100, "proof": 300}


def problem(text, most):
    """Why this is no text for a record, or None."""
    if not isinstance(text, str) or not text or text != text.strip():
        return "needs a text without a space at its ends"
    if len(text) > most:
        return f"has {len(text)} characters, and {most} is the most"
    if any(unicodedata.category(char) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") for char in text):
        return "must be one line without control or hidden characters"
    return None


def digest_problem(row):
    if row.keys() != {"v", "at", "text"}:
        return "the fields are not those of a line"
    cause = problem(row["text"], 500)
    return cause and f"the text {cause}"


def done_problem(row):
    if row.keys() != {"v", "at", "space_key", "space_name", "machine", "kind", "state", *TEXTS}:
        return "the fields are not those of a deliverable"
    for name in ("space_key", "machine"):
        if not isinstance(row[name], str) or not NAME.fullmatch(row[name]):
            return f"{name} is no name"
    if row["space_name"] is not None and problem(row["space_name"], 60):
        return "space_name is no name"
    for name, most in TEXTS.items():
        needed = name in ("name", "result_for_user") or name == "proof" and row["state"] in ("done", "live")
        if row[name] is None and needed:
            return f"{name} is missing"
        if row[name] is not None and problem(row[name], most):
            return f"{name} {problem(row[name], most)}"
    if len(row["name"].split()) > 6:
        return "name has more than 6 words"
    if row["kind"] not in KINDS or row["state"] not in STATES:
        return "kind or state is not one of the list"
    if row["after"] is not None and row["before"] is None:
        return "after needs before"
    return None


FILES = {"done": ("deliverables.jsonl", done_problem), "digest": ("digest.jsonl", digest_problem)}


def checked(line, wrong):
    """The record in a line, or None. A newer format raises BadInput: this program cannot check it."""
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(row, dict) or type(row.get("v")) is not int:
        return None
    if row["v"] > V:
        raise BadInput(f"a line has the format {row['v']}, and this commandr knows {V} at most: use the newer commandr")
    return row if row["v"] == V and isinstance(row.get("at"), str) and epoch(row["at"]) and not wrong(row) else None


@contextmanager
def held(path, flags, how):
    """An open regular file with one name, after the lock on it. It waits at most 5 seconds and follows no link."""
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(errno.EINVAL, "not a regular file with one name")
        for tries in range(51):
            try:
                fcntl.flock(fd, how | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if tries == 50:
                    raise OSError(errno.EBUSY, "another command uses it") from None
                time.sleep(0.1)
        yield fd
    finally:
        os.close(fd)


def content(fd):
    if os.fstat(fd).st_size > MOST:
        raise OSError(errno.EFBIG, f"it has more than {MOST >> 20} MB: move it away")
    parts, at = [], 0
    while part := os.pread(fd, 1 << 20, at):
        parts.append(part)
        at += len(part)
    return b"".join(parts)


def rows(text, wrong):
    """Each line that is not empty: its number, and its record or None for a damaged one."""
    return [(number, checked(line, wrong)) for number, line in enumerate(text.split(b"\n"), 1) if line.strip()]


def read(root, which):
    """The rows of a record file and None, or an empty list and the cause. A record from the future counts as damaged."""
    name, wrong = FILES[which]
    try:
        with held(os.path.join(root, name), os.O_RDONLY, fcntl.LOCK_SH) as fd:
            return rows(content(fd), lambda row: wrong(row) or epoch(row["at"]) > time.time() + AHEAD), None
    except FileNotFoundError:
        return [], "no file"
    except OSError:
        return [], "cannot be read"
    except BadInput:
        return [], "wrong form"


def append(root, which, row):
    name, wrong = FILES[which]
    cause = wrong(row)
    if cause:
        raise BadInput(f"nothing is written: {cause}")
    os.makedirs(root, mode=0o700, exist_ok=True)
    path = os.path.join(root, name)
    try:
        with held(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, fcntl.LOCK_EX) as fd:
            text = content(fd)
            had = rows(text, wrong)
            if had and not any(one for _, one in had):
                raise BadInput(f"{path} holds no record of this command, so it stays as it is. Move it away")
            line = ("" if text.endswith(b"\n") or not text else "\n") + json.dumps(row, ensure_ascii=False) + "\n"
            line = line.encode()
            if len(text) + len(line) > MOST:  # Else no command could read the file again.
                raise OSError(errno.EFBIG, f"it would have more than {MOST >> 20} MB: move it away")
            try:
                if os.write(fd, line) != len(line):
                    raise OSError(errno.ENOSPC, "the line was not written whole")
                os.fsync(fd)
            except OSError:
                os.ftruncate(fd, len(text))  # The lock is held: nothing of another command is after it.
                raise
    except BadInput as error:
        raise BadInput(f"{path}: {error}" if path not in str(error) else str(error)) from None
    except OSError as error:
        raise OSError(f"{path}: nothing is written: {error.strerror}") from None


def space_of(key):
    """The key and the name of the space: that of `--space`, else of the pane that runs this command. Only the name in the
    settings needs them, so settings that cannot be used stop no record."""
    try:
        names = readers.settings()["names"]
    except BadInput as error:
        print(f"commandr done: the name of the space in the settings is not known: {clean(error, 400)}", file=sys.stderr)
        names = {}
    if key:
        return key, names.get(key)
    address = os.environ.get("HC_TERMINAL_ID", "")
    pane = readers.ask(readers.pane_form, ["hc", "get", address, "--json"])[0] if NAME.fullmatch(address) else None
    if not pane or not pane["space"]:
        raise BadInput("nothing is written: the space of this pane is not known. Name it with --space; "
                       "`commandr fleet` shows the keys")
    return pane["space"], names.get(pane["space"]) or pane["name"]


def main(argv=None):
    which, *argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(prog=f"commandr {which}")
    if which == "digest":
        parser.description = "Add one line of what Commandr changed. Your text is kept as it is."
        adder = parser.add_subparsers(dest="action", required=True).add_parser("add", help="add one line")
        adder.add_argument("text", help="one line, at most 500 characters")
    else:
        parser.description = "Add the record of a deliverable. Your words are kept as they are; no program writes them for you."
        parser.add_argument("--name", required=True, help="at most 6 words")
        parser.add_argument("--result", required=True, metavar="SENTENCE", help="one sentence: what is better for the user")
        parser.add_argument("--kind", required=True, choices=KINDS)
        parser.add_argument("--state", required=True, choices=STATES)
        parser.add_argument("--proof", help="where it can be checked; `done` and `live` need it")
        parser.add_argument("--before", help="only a measured value")
        parser.add_argument("--after", help="only a measured value; it needs --before")
        parser.add_argument("--repo", help="the name of the repository")
        parser.add_argument("--goal-revision", metavar="TEXT", help="the revision of the goal that it belongs to")
        parser.add_argument("--space", metavar="KEY", help="the key of the space (default: that of this pane)")
    args = parser.parse_args(argv)

    def start():
        root = readers.store()
        row = {"v": V, "at": iso(time.time())}
        if which == "digest":
            row["text"] = args.text
        else:
            key, name = space_of(args.space)
            row.update(space_key=key, space_name=name and clean(name, 60) or None, machine=readers.LOCAL, repo=args.repo,
                       goal_revision=args.goal_revision, name=args.name, result_for_user=args.result, kind=args.kind,
                       before=args.before, after=args.after, state=args.state, proof=args.proof)
        append(root, which, row)
        print(f"written: {FILES[which][0]}, {row['at']}")
        return 0

    return guarded(f"commandr {which}", start)


if __name__ == "__main__":
    sys.exit(main())
