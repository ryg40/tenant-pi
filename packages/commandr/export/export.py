#!/usr/bin/env python3
"""Write what the commands of this package know into six files for other programs: `commandr export run`.

Each source is read by the command that owns it. Its answer is checked one time, whole, by one function here or in
`watch/readers.py`; what does not pass is unknown. Then only the fields that this file names are written: IDs, numbers, times,
fixed words, the display name of a space, and the records of `done` and `digest add`. A reading has the form of `readers.py`.
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import sys
import tempfile
import time

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "watch"))
import fleet  # noqa: E402
import readers  # noqa: E402
import records  # noqa: E402
from readers import ADDRESS, BadInput, CAUSE, CAUSES, NAME, epoch, iso, known, need, past, unknown  # noqa: E402
from watch import guarded, locked, place, present  # noqa: E402

KIND, V = "commandr-export", 1
# In the order in which they are put in place.
NAMES = ("spaces.json", "queue.json", "quotas.json", "deliverables.jsonl", "digest.jsonl", "health.json")
READ, LIMIT = 60, 120  # seconds: for the answers of `hc`, and for the whole run
OLD = 600  # seconds: from this age on a reader treats a file as unknown (README)
OLD_PASS = 3600  # seconds: a pass before that says nothing of the questions of now
AGENTS = ("claude-code", "pi", "antigravity", "codex")
ROLES = ("coordinator", "researcher", "scout", "worker", "reviewer")
WINDOWS = ("5h", "7d")


class Late(Exception):
    pass


# The fixed words

def code(cause):
    """One of CAUSES, or None. The exit code of a program stays in `fleet`."""
    cause = cause and cause.partition(" (")[0]
    return cause if cause is None or cause in CAUSES else "wrong form"


def codes(doubt):
    return {name: code(cause) for name, cause in doubt.items()}


def word(value, words):
    return value if value is None or value in words else "other"


def account(name):
    """The ID of an account. One that a program made from a text of its provider has only a fixed word."""
    if name is None or re.fullmatch(r"claude\d*|openai-codex(?:-\d+)?|agy-gemini", name):
        return name
    return "agy-other" if name.startswith("agy-") else "other"


def window(name):
    """The ID of a quota window. That of one model has no name of the model."""
    return "7d model" if name and name.startswith("7d ") else word(name, WINDOWS)


def pick(row, *names):
    return {name: row[name] for name in names}


def reading(found):
    last = found.get("last")
    return {**pick(found, "value", "read_at"), "unknown": code(found["unknown"]),
            **({"last": pick(last, "value", "read_at")} if last else {})}


# The answers of the other commands

def ask(form, args, seconds, good=(0,)):
    """What `form` gives for the JSON answer of a command of this package, (value, cause), or (None, cause). The cause is one
    of CAUSES."""
    found, cause = readers.ask(form, [str(PACKAGE / "commandr.mjs"), *args, "--json"], timeout=seconds, good=good)
    value, cause = found or (None, cause)
    return value, code(cause)


def causes_form(doubt):
    need(all((NAME.fullmatch(name) or name in ("the store", "the settings")) and CAUSE.fullmatch(cause)
             for name, cause in doubt.items()))
    return codes(doubt)


def queue_form(found):
    cause, rows = found["unknown"], []
    need(found["v"] == 1 and (cause is None or CAUSE.fullmatch(cause)))
    need(found["questions"] is None if cause else isinstance(found["questions"], list))
    for one in found["questions"] or []:
        need(re.fullmatch("q_[0-9a-f]{16}", one["id"]) and one["state"] == "open" and type(one["unread"]) is bool)
        need(all(one[name] is None or form.fullmatch(one[name]) for name, form in (
            ("space", NAME), ("machine", NAME), ("pane", ADDRESS), ("class", re.compile("[a-z][a-z-]{0,40}")))))
        rows.append({**pick(one, "id", "state", "space", "machine", "pane", "class", "unread"), "asked_at": past(one["asked_at"])})
    need(len({row["id"] for row in rows}) == len(rows))
    return {"at": past(found["last_pass"], may_miss=cause is not None), "doubt": causes_form(found["doubt"]), "rows": rows}, cause


def questions():
    """The open questions as `commandr queue` counts them, what can hide one, and the time of the last pass."""
    found, cause = ask(queue_form, ["queue"], 15)
    now = time.time()
    if not found:
        return {"questions": unknown(cause), "doubt": {"the store": cause}}, unknown(cause)
    passed = known(found["at"], now) if found["at"] else unknown(cause)
    if cause:
        return {"questions": unknown(cause), "doubt": found["doubt"]}, passed
    at = epoch(found["at"])
    for row in found["rows"]:
        age = round(now - epoch(row["asked_at"]))
        row["age_seconds"] = age if age >= 0 else None  # The clock of its machine is ahead.
    rows = known(found["rows"], at)
    return {"questions": unknown("old", rows) if now - at > OLD_PASS else rows, "doubt": found["doubt"]}, passed


def requests_form(found):
    rows = []
    need(found["v"] == 1 and isinstance(found["requests"], list))
    if past(found["written_at"], may_miss=True) is None:
        need(not found["requests"])
        return None, "no file"
    for one in found["requests"]:
        answer, why, order = one["answer"], one["answer_unknown"], one["kind"] == "order-space"
        need(re.fullmatch(r"(?:request|space-order)-\d{8}-[0-9a-f]{8}", one["id"]) and one["kind"] in ("tell", "order-space"))
        need(one["state"] in ("sent", "not sent", "not sure", "answered") and (one["state"] == "answered") == (answer is not None))
        need(why is None or CAUSE.fullmatch(why) and answer is None)
        rows.append({**pick(one, "id", "kind", "state"), "at": past(one["at"]), "state_at": past(one["state_at"]),
                     "ended": past(one["ended"], may_miss=True),  # None: the send has no known end.
                     "until": past(one["until"], float("inf")) if order else None, "known": past(one["known"]) if order else None,
                     "answered": True if answer else None if why else False, "answer_unknown": code(why),
                     "answered_at": past(answer["at"]) if answer else None})
    need(len({row["id"] for row in rows}) == len(rows))
    return rows, None


def requests():
    """The requests of `commandr tell` and `order-space`, with the answers that lie on other machines."""
    rows, cause = ask(requests_form, ["tell", "list"], 25)
    return unknown(cause) if cause else known(rows, time.time())


def copy_form(found):
    def count(value, may_miss=False):
        need(value is None and may_miss or type(value) is int and value >= 0)

    state, newest, failure = found["state"], found["newest"], found["last_failure"]
    need(found["v"] == 1 and state in ("good", "old", "none", "unknown"))
    if found["configured"] is False or state == "unknown":
        return None, "not configured" if found["configured"] is False else "cannot be read"
    past(found["written_at"])
    need((newest is None) == (state == "none") and type(found["running"]) in (bool, type(None)))
    count(found["copies"])
    need(newest is None or found["copies"] > 0)
    count(found["unusable"], may_miss=True)  # None: there is no target yet.
    if newest is not None:
        need(epoch(past(newest["started_at"])) <= epoch(past(newest["finished_at"])))
        count(newest["files"])
        count(newest["bytes"])
    return {**pick(found, "state", "copies", "unusable", "running"),
            "newest": None if newest is None else pick(newest, "started_at", "finished_at", "files", "bytes"),
            "last_failure": None if failure is None else {"at": past(failure["at"], may_miss=True)}}, None


def daily_copy():
    """What `commandr copy status` says. Its exit code is 1 for each state that is not good."""
    found, cause = ask(copy_form, ["copy", "status"], 15, good=(0, 1))
    return unknown(cause) if cause else known(found, time.time())


def health_before(head):
    """The time and the machines of the last export, and None; or (None, {}) and the cause. This computer wrote it, so no
    time in it is later than now, and the times of a machine have one order: `since` and `last_answer`, then `read_at`."""
    if head is None:
        return None, {}, "no file"
    try:
        written, rows = epoch(past(head["written_at"], time.time())), {}
        for name, one in head["machines"].items():
            says = one["answers"]
            need(NAME.fullmatch(name) and type(says) in (bool, type(None)))
            read = past(one["read_at"], written)
            since = past(one["since"], epoch(read), may_miss=says is None)
            last = past(one["last_answer"], epoch(since if says is False else read), may_miss=not says)
            need((since is None) == (says is None) and (not says or last == read))
            rows[name] = {"answers": says, "since": since, "last_answer": last}
        return written, rows, None
    except readers.Ahead:
        return None, {}, "time in the future"
    except readers.WRONG:
        return None, {}, "wrong form"


# The files

def refuse(path, text):
    raise BadInput(f"{path} {text}, so nothing is written. Move it away")


def ours(path):
    """The mark and the first record of an export at this path, or (None, None) for an empty place. Anything else stays,
    and the run stops."""
    mark = present(path)
    if mark is None:
        return None, None
    if not stat.S_ISREG(os.lstat(path).st_mode):
        refuse(path, "is not a regular file")
    try:
        with readers.opened(path) as file:
            alone = os.fstat(file.fileno()).st_nlink == 1
            text = file.readline() if path.endswith(".jsonl") else file.read()
        head = json.loads(text)
    except (OSError, ValueError, RecursionError):
        refuse(path, "cannot be read as a file of this command")
    if not isinstance(head, dict) or head.get("kind") != KIND or type(head.get("v")) is not int:
        refuse(path, "is not a file of this command")
    if not alone:
        refuse(path, "has a second name (a hard link), perhaps in a folder `tmp...` beside it that a killed run left")
    if head["v"] > V:
        raise BadInput(f"{path} has the format {head['v']}, and this commandr knows {V} at most: use the newer commandr")
    if present(path) != mark:
        refuse(path, "changed during the read")
    return mark, head


def folder(root):
    """The export folder, made when it is missing. Only the owner may enter it."""
    path = os.path.join(root, "export")
    os.makedirs(root, mode=0o700, exist_ok=True)
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        info = os.lstat(path)
        if not stat.S_ISDIR(info.st_mode):
            raise BadInput(f"{path} is a link or no folder, so nothing is written. Move it away") from None
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise BadInput(f"{path} is open to others, so nothing is written. It needs your account as owner and the "
                           "mode 0700") from None
    return path


def answers(machines, before, now):
    """Whether each machine answers. `since` is the first of the unbroken runs that saw the same, so it can be so for
    longer; a gap of `OLD` between two runs begins again. Without an answer of `hc` nobody knows."""
    written, past_rows, _ = before
    fresh, rows = written is not None and now - written < OLD, {}
    for name, found in machines.items():
        says = True if not found["unknown"] else False if found["unknown"] == "not connected" else None
        old = past_rows.get(name, {"answers": None, "since": None, "last_answer": None})
        since = old["since"] if fresh and old["answers"] is says else iso(now)
        rows[name] = {"answers": says, "unknown": code(found["unknown"]) if says is None else None, "read_at": iso(now),
                      "since": None if says is None else since, "last_answer": iso(now) if says else old["last_answer"]}
    return rows


def lines(root, which):
    """A head and the records. A damaged line gives only its number."""
    rows, cause = records.read(root, which)
    head = {"unknown": cause, "damaged": sum(row is None for _, row in rows)}
    return head, [row or {"damaged": True, "line": number} for number, row in rows]


def quota(row):
    pace = row["pace"]
    return {"account": account(row["account"]), "window": window(row["window"]), "left": reading(row["left"]),
            "resets_at": row["resets_at"],
            "pace": pace and {**pick(pace, "use", "lasts", "over_minutes", "read_at"), "unknown": code(pace["unknown"])}}


def collect(config, root, before, end, began):
    """The content of each file. Nothing here writes."""
    found = fleet.gather(config, began, end, disks=False)
    queue, passed = questions()
    watched = reading(found["watch"])
    # Without a file or a time nothing was damaged: the watch did not run, or it was an older one.
    dark = {} if watched["unknown"] in (None, "no file", "no time") else {"the watch": watched["unknown"]}
    return {
        # `doubt`: the machines and panes that could hold a space that is not here.
        "spaces.json": {
            "read_at": found["read_at"], "doubt": {**codes(readers.find(found, "")["doubt"]), **dark},
            "machines": {name: reading(one) for name, one in found["machines"].items()},
            "spaces": {key: {**pick(one, "key", "name", "coordinators", "panes", "read_at"), "doubt": codes(one["doubt"]),
                             "unknown": code(one["unknown"])} for key, one in found["spaces"].items()},
            "panes": {address: {**pick(one, "address", "machine", "space", "status", "asked_at", "read_at"),
                                "agent": word(one["agent"], AGENTS), "role": word(one["role"], ROLES),
                                "unknown": code(one["unknown"])} for address, one in found["panes"].items()},
            "sizes": [{**pick(one, "pane", "machine"), "account": account(one["account"]), "tokens": reading(one["tokens"]),
                       "doubt": codes(one["doubt"])} for one in found["sizes"]],
            "scans": codes(found["scans"])},
        "queue.json": {**queue, "requests": requests()},
        "quotas.json": {"read_at": found["read_at"], "unknown": None if found["quotas"] else "no reading",
                        "doubt": {**dark, **({} if config["accounts"] else {"the accounts": "not configured"})},
                        "quotas": [quota(row) for row in found["quotas"]]},
        "deliverables.jsonl": lines(root, "done"),
        "digest.jsonl": lines(root, "digest"),
        "health.json": {"machines": answers(found["machines"], before, began), "unlisted": found["not_configured"],
                        "pass": passed, "watch": watched, "copy": daily_copy(),
                        "export": {"began_at": iso(began),
                                   "previous": known(iso(before[0]), began) if before[0] else unknown(before[2])}},
    }


def write(at, marks, found):
    """Write all files as whole copies first. Only when all are on the disk they get their names, `health.json` last."""
    one = {"kind": KIND, "v": V, "run": secrets.token_hex(8), "written_at": iso(time.time())}
    with tempfile.TemporaryDirectory(dir=at) as new:
        for name in NAMES:
            head, rows = found[name] if isinstance(found[name], tuple) else (found[name], None)
            with open(os.path.join(new, name), "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as file:
                if rows is None:
                    file.write(json.dumps({**one, **head}, indent=1) + "\n")
                else:
                    file.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in ({**one, **head}, *rows))
                file.flush()
                os.fsync(file.fileno())  # Else a power loss can leave an empty file with this name.
        for name in NAMES:
            path = os.path.join(at, name)
            if present(path) != marks[name] or marks[name] and os.lstat(path).st_nlink != 1:
                refuse(path, "was changed by another program")
        for name in NAMES:
            try:
                place(os.path.join(new, name), os.path.join(at, name), marks[name])
            except FileExistsError:
                raise BadInput(f"{os.path.join(at, name)}: another program changed this file, so it stays, and the run stops") \
                    from None


def run(config, root):
    began = time.time()
    at = folder(root)
    with locked(at, f"another export runs in {at}, so this one stops"):
        state = {name: ours(os.path.join(at, name)) for name in NAMES}
        before = health_before(state["health.json"][1])
        found = collect(config, root, before, readers.clock() + READ, began)
        write(at, {name: mark for name, (mark, _) in state.items()}, found)
    print(f"written: {len(NAMES)} files in {at}, {time.time() - began:.1f} s")
    return 0


@contextmanager
def limited():
    """End the run after `LIMIT` seconds, or at a signal, in a way that removes the copies that were begun."""
    def stop(number, _):
        for one in (signal.SIGALRM, signal.SIGTERM, signal.SIGHUP):
            signal.signal(one, signal.SIG_IGN)  # A second one must not cut the cleaning short.
        raise Late(f"it took more than {LIMIT} seconds" if number == signal.SIGALRM else "a signal ended it")

    for one in (signal.SIGALRM, signal.SIGTERM, signal.SIGHUP):
        signal.signal(one, stop)
    signal.alarm(LIMIT)
    try:
        yield
    except Late as error:
        raise OSError(f"{error}. The files stay as they were; if it ended while they got their names, their run IDs differ") \
            from None
    finally:
        signal.alarm(0)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="commandr export", description="Write what the commands know into six files for other programs.",
        epilog="Exit codes: 0 when all six files are written; 2 for a setting, a file or a second run that stops it; "
               "1 for another error. No file changes before all six are written as copies. The six belong together when "
               "they have the same `run`.")
    parser.add_subparsers(dest="action", required=True).add_parser("run", help="write the files one time")
    parser.parse_args(argv)

    def start():
        with limited():
            config = readers.settings()
            return run(config, os.path.dirname(config["state"]))

    return guarded("commandr export", start)


if __name__ == "__main__":
    sys.exit(main())
