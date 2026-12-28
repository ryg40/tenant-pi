#!/usr/bin/env python3
"""The duty book of a space (herdr-core): what is open, the next step, and the proof that closes it.

Usage: duty.py add --kind KIND --text TEXT [--id NAME] [--then TEXT] [--until TEXT]
       duty.py then NAME TEXT
       duty.py close NAME --proof PROOF [--repo PATH]
       duty.py sort NAME --kind KIND [--text TEXT] [--id NAME] [--then TEXT] [--until TEXT]
       duty.py word --hook pi|claude|agy --parent PID [--at SECONDS]
       duty.py list [NAME] [--all] [--json]
       duty.py check [--duty NAME] [--then TEXT]
       duty.py newest SPACE --pane ADDRESS --created MS

The rows are in the task ledger file of the space, under the key `duties`. delegate.py --then (in Pi: `then` of
herdr_spawn and herdr_watch_start) writes the duty of a task in the same write as the task.

add     a new open row. Kinds: step, decision, limit, question, wait, lesson, word. Without --id, the script makes a name.
        An existing name is refused. --until says when a decision, a limit or a wait ends.
then    replace the next step of an open row. The earlier one goes into the history of the row. A note takes none.
close   close an open row with a proof that exists:
          commit:<sha>   a commit of the repository --repo (7 or more hexadecimal digits)
          result:<path>  a regular file with content
          word:<name>    a row of the kind word that a coordinator added: the words of the owner
          row:<name>     another open row, which replaces this one
          none           only for a missed note, or for a row of the kind word with no task and no next step: nothing to do
        A row with `auto` (a hook wrote it, or it was sorted from such a row) is no proof. The check
        shows that the proof exists, not that it completes the duty.
sort    make a new open row of another kind from a word: --text, else the text of the word. The new row names the word, and
        the word closes with the new row as its proof. A sorted word can be sorted again: one text can hold two points.
        A word with a task or a next step is refused: close it with a proof.
word    what a hook of a harness runs: each text in the JSON on standard input becomes a note, a row of the kind word with
        `auto`. A note says that the text came in at the prompt, not who wrote it. An input that is one forwarded <hc>
        message or one notice gives no note; in doubt the whole input is the note. A text over 4000 characters is cut, and
        the row names the transcript. A terminal with no coordinator record writes nothing. The script says "go" when it
        knows its terminal and has the input, so that the hook can leave, and writes alone. --parent is the process that
        starts it. --at is the time of the input in Unix seconds; without it, or when it is no number or in the future,
        the clock of the script counts. A text that gets no row leaves a missed note without the text, which list shows.
list    the open rows, one line each, and the missed notes; --all adds the closed rows; with a NAME the whole row as JSON.
        It changes nothing.
check   would a task start with this --duty and --then be accepted now? A note is refused. It writes nothing. delegate.py
        and herdr_spawn run it before they start a pane.

newest  when did the newest text come in at the prompt of SPACE? For `commandr order-space`, also from another machine. ADDRESS
        and MS (`created_ms` of `hc get`) name the coordinator pane. It prints one JSON object with times and counts, never a
        text: `now` and `newest` in Unix seconds, `texts`, `open`, `missed`, and `unknown`, the cause when the time is not
        known. It writes nothing.

No command deletes a row. A closed row leaves the file 14 days after its close; an open one never leaves. Each command
except list and newest needs a live coordinator of the space. The handoff guard is checked before the ledger lock and under it.
Exit codes: 0 done | 2 usage, a refused change, a caller with no authority, or a ledger error: nothing was written.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import (DUTY_KINDS, DUTY_LIMITS, EDITION_HARNESSES, DutyRefused, HandoffRefused, LedgerError,  # noqa: E402
                     duty_add, duty_damage, duty_for_step, duty_name, duty_open, duty_rows, duty_then, duty_value, duty_writer,
                     handoff_recheck, ledger_locked, ledger_read, ledger_update, refuse_handoff, require_backend, require_handoff_ready)
from owner_words import drop_missed, missed, newest_typed, record  # noqa: E402
from watch import bounded, caller, fail, ready  # noqa: E402

if __doc__:  # python -OO removes it. edition_doc would cut the text of the commands.
    __doc__ = __doc__.replace("pi|claude|agy", "|".join(EDITION_HARNESSES))
GIT_SECONDS = 20
LINE_CHARS = 200  # the text and the next step of a row in the list


def parse(argv):
    parser = argparse.ArgumentParser(prog="duty.py", description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", allow_abbrev=False)
    add.add_argument("--kind", required=True, choices=DUTY_KINDS)
    add.add_argument("--text", required=True)
    for option in ("--id", "--then", "--until"):
        add.add_argument(option)
    then = commands.add_parser("then", allow_abbrev=False)
    then.add_argument("name")
    then.add_argument("text")
    close = commands.add_parser("close", allow_abbrev=False)
    close.add_argument("name")
    close.add_argument("--proof", required=True)
    close.add_argument("--repo")
    show = commands.add_parser("list", allow_abbrev=False)
    show.add_argument("name", nargs="?")
    show.add_argument("--all", action="store_true")
    show.add_argument("--json", action="store_true")
    sort = commands.add_parser("sort", allow_abbrev=False)
    sort.add_argument("name")
    sort.add_argument("--kind", required=True, choices=[kind for kind in DUTY_KINDS if kind != "word"])
    for option in ("--text", "--id", "--then", "--until"):
        sort.add_argument(option)
    word = commands.add_parser("word", allow_abbrev=False)
    word.add_argument("--hook", required=True, choices=EDITION_HARNESSES)
    word.add_argument("--parent", required=True, type=int)
    word.add_argument("--at")  # no type: a bad time must not cost the text
    check = commands.add_parser("check", allow_abbrev=False)
    check.add_argument("--duty")
    check.add_argument("--then")
    newest = commands.add_parser("newest", allow_abbrev=False)
    newest.add_argument("space")
    newest.add_argument("--pane", required=True)
    newest.add_argument("--created", required=True, type=int)
    return parser.parse_args(argv)


def commit_proof(sha, repo):
    """{"value", "repo"} for a commit that exists in the repository `repo`."""
    if not repo:
        raise DutyRefused("a commit proof needs --repo with the path of the repository")
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
        raise DutyRefused(f"{sha!r} is no commit id: give 7 or more hexadecimal digits, not a branch name")
    repo = os.path.abspath(repo)
    try:
        run = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", "--end-of-options",
                              f"{sha}^{{commit}}"], capture_output=True, text=True, timeout=GIT_SECONDS,
                             stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DutyRefused(f"cannot check the commit {sha} in {repo}: {exc}") from exc
    full = run.stdout.strip()
    if run.returncode != 0 or not full.lower().startswith(sha.lower()):  # a branch can have a hexadecimal name
        raise DutyRefused(f"no commit {sha} in the repository {repo}")
    return {"value": full, "repo": repo}


def read_proof(proof, repo):
    """(type, fields) of a proof, checked as far as it needs no ledger lock."""
    kind, _, value = proof.partition(":")
    if repo and kind != "commit":
        raise DutyRefused("--repo goes with a commit proof only")
    if proof == "none":
        return "none", {"value": None}
    if not value or kind not in ("commit", "result", "word", "row"):
        raise DutyRefused(f"{proof!r} is no proof: use commit:<sha>, result:<path>, word:<name>, row:<name> or none")
    if kind == "commit":
        return kind, commit_proof(value, repo)
    if kind == "result":
        path = os.path.abspath(value)
        if not ready(path):
            raise DutyRefused(f"the result {path} is no regular file with content")
        return kind, {"value": path}
    return kind, {"value": value}


def no_open_work(row):
    """Refuse a word that carries a task or a next step: its close without a proof would hide them."""
    if row.get("tasks") or row.get("then"):
        raise DutyRefused(f"the word {row['id']!r} carries a task or a next step: close it with a commit, a result or a row")


def close_row(data, name, kind, fields, by, now):
    row = duty_open(data, name)
    rows, value = duty_rows(data), fields["value"]
    if kind == "none" and row.get("kind") != "word":
        raise DutyRefused(f"the duty {name!r} is of the kind {row.get('kind')}: only a word closes with none")
    if kind == "none":
        no_open_work(row)
    if kind == "word" and (rows.get(value) or {}).get("kind") != "word":
        raise DutyRefused(f"no row {value!r} of the kind word")
    if kind in ("word", "row") and (rows.get(value) or {}).get("auto"):
        raise DutyRefused(f"the row {value!r} comes from a typed text and proves nothing: ask the owner, then add the answer")
    if kind == "row":
        if value == name:
            raise DutyRefused("a duty cannot replace itself")
        duty_open(data, value)  # open, so that no two rows close each other
    row["closed"] = {"at": now, "by": by, "proof": kind, **fields}


def sort_word(data, args, by, now):
    """A new row from the word `args.name`. The word keeps its text and closes with the first new row as its proof."""
    row = duty_rows(data).get(args.name) or duty_open(data, args.name)
    if row.get("kind") != "word":
        raise DutyRefused(f"the duty {args.name!r} is of the kind {row.get('kind')}: only a word is sorted")
    if row.get("closed") and row["closed"].get("proof") != "row":
        duty_open(data, args.name)  # closed with nothing to do: refused
    no_open_work(row)
    text = args.text
    if text is None:
        text = row.get("text") or ""
        if row.get("cut") or len(text) > DUTY_LIMITS["text"]:
            raise DutyRefused(f"the word {args.name!r} is longer than a row of another kind: give its point with --text")
    name = duty_add(data, args.id, args.kind, text, by, now, then=args.then, until=args.until)
    data["duties"][name]["word"] = args.name
    if row.get("auto"):
        data["duties"][name]["auto"] = True
    if not row.get("closed"):
        row["closed"] = {"at": now, "by": by, "proof": "row", "value": name}
    return name


def line_of(value):
    return bounded(" ".join(str(value or "").split()), LINE_CHARS)


def list_rows(space, args):
    data = ledger_read(space)
    rows, damaged = duty_rows(data), duty_damage(data)
    if args.name:
        if args.name not in data.get("duties", {}):
            raise DutyRefused(f"no duty {args.name!r} in the duty book")
        print(json.dumps(data["duties"][args.name], indent=1))
        return
    if damaged:
        print(f"damaged rows, not shown: {', '.join(damaged)}. Repair them in the ledger file by hand.", file=sys.stderr)
    shown = sorted((row for row in rows.values() if args.all or not row.get("closed")), key=lambda r: r.get("at") or 0)
    if args.json:
        print(json.dumps(shown))
        for note in missed(space):
            print(f"no row for a typed text: {json.dumps(note)}", file=sys.stderr)
        return
    print(f"Duty book of the space {space}: {sum(not r.get('closed') for r in rows.values())} open")
    for row in shown:
        def line(field):
            return line_of(row.get(field))
        print(f"- {row.get('id')} [{row.get('kind')}{', closed' if row.get('closed') else ''}] {line('text')}"
              + (f" | then: {line('then')}" if row.get("then") else "")
              + (f" | until: {line('until')}" if row.get("until") else "")
              + (f" | from the word {row['word']}" if row.get("word") else "")
              + (f" | cut, look for the rest in {row['cut'].get('transcript') or 'the transcript of the pane'}"
                 if isinstance(row.get("cut"), dict) else "")
              + (" | from a hook: no proof" if row.get("auto") else ""))
    for note in missed(space):
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(note["at"]))
        print(f"- {note['id']} [no row] a typed text at {at} in {note.get('pane')} is not in the book: {line_of(note.get('why'))}"
              f" | read it in {note.get('transcript') or 'the transcript of that pane'}, add it with `add --kind word`, "
              f"then: close {note['id']} --proof none")


def show_newest(args):
    try:
        found = {**newest_typed(args.space, args.pane, args.created), "unknown": None}
    except (DutyRefused, LedgerError, OSError, ValueError, RecursionError) as exc:
        found = {"newest": None, "unknown": str(exc)}
    print(json.dumps({"now": time.time(), **found}))


def main():
    args = parse(sys.argv[1:])
    if args.command == "newest":
        return show_newest(args)
    if args.command == "word":
        return record(args)
    found = require_backend("duty", core=True)
    if args.command == "list":
        _, space = caller(found)
        return list_rows(space, args)
    require_handoff_ready(found, "duty")
    me, space = caller(found)
    problem = duty_writer(me, space)
    if problem:
        raise DutyRefused(problem)
    if args.command == "check":
        duty_value("then", args.then)
        data = ledger_read(space)
        if duty_name(args.duty) in (*duty_rows(data), *duty_damage(data)):
            duty_for_step(data, args.duty)
        print("ok")
        return None

    def still_allowed():
        if refusal := handoff_recheck(found, space):  # the caller can lose its authority during the checks above
            raise HandoffRefused(refusal)

    proof = read_proof(args.proof, args.repo) if args.command == "close" else None
    if args.command == "close" and proof[0] == "none" and args.name in [note["id"] for note in missed(space)]:
        with ledger_locked(space):  # no read and no write of the ledger: it can be damaged
            still_allowed()
            drop_missed(space, args.name)
        print(f"note {args.name}: removed")
        return None
    by, now = {"address": me["address"], "created_ms": me.get("created_ms")}, time.time()

    def change(data):
        still_allowed()
        if args.command == "add":
            return duty_add(data, args.id, args.kind, args.text, by, now, then=args.then, until=args.until)
        if args.command == "sort":
            return sort_word(data, args, by, now)
        if args.command == "then":
            duty_then(duty_for_step(data, args.name), args.text, by, now)
        else:
            close_row(data, args.name, *proof, by, now)
        return args.name

    name = ledger_update(space, change)
    print(f"duty {name}: " + {"add": "added", "then": "next step set", "close": "closed", "sort": "added from the word"}[args.command])
    return None


if __name__ == "__main__":
    try:
        main()
    except HandoffRefused as exc:
        refuse_handoff(exc.args[0], "duty")
    except (DutyRefused, LedgerError, ValueError) as exc:
        fail(f"{exc}. " + ("The typed text is not in the duty book." if sys.argv[1:2] == ["word"]
                           else "Nothing was written."))
