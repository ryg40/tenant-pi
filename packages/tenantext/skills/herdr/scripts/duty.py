#!/usr/bin/env python3
"""The duty book of a space (herdr-core): what is open, the next step, and the proof that closes it.

Usage: duty.py add --kind KIND --text TEXT [--id NAME] [--then TEXT] [--until TEXT]
       duty.py then NAME TEXT
       duty.py close NAME --proof PROOF [--repo PATH]
       duty.py list [NAME] [--all] [--json]
       duty.py check [--duty NAME] [--then TEXT]

The rows are in the task ledger file of the space, under the key `duties`. delegate.py --then (in Pi: `then` of
herdr_spawn and herdr_watch_start) writes the duty of a task in the same write as the task.

add     a new open row. Kinds: step, decision, limit, question, wait, lesson, word. Without --id, the script makes a name.
        An existing name is refused. --until says when a decision, a limit or a wait ends.
then    replace the next step of an open row. The earlier one goes into the history of the row.
close   close an open row with a proof that exists:
          commit:<sha>   a commit of the repository --repo (7 or more hexadecimal digits)
          result:<path>  a regular file with content
          word:<name>    a row of the kind word: the words of the owner
          row:<name>     another open row, which replaces this one
          none           only for a row of the kind word: nothing to do
        The check shows that the proof exists, not that it completes the duty.
list    the open rows, one line each; --all adds the closed ones; with a NAME the whole row as JSON. It changes nothing.
check   would a task start with this --duty and --then be accepted now? It writes nothing. delegate.py and herdr_spawn
        run it before they start a pane.

No command deletes a row. A closed row leaves the file 14 days after its close; an open one never leaves. Each command
except list needs a live coordinator of the space. The handoff guard is checked before the ledger lock and under it.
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
from _common import (DUTY_KINDS, DutyRefused, HandoffRefused, LedgerError, duty_add, duty_damage,  # noqa: E402
                     duty_name, duty_open, duty_rows, duty_then, duty_value, duty_writer, handoff_recheck, ledger_read,
                     ledger_update, refuse_handoff, require_backend, require_handoff_ready)
from watch import bounded, caller, fail, ready  # noqa: E402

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
    check = commands.add_parser("check", allow_abbrev=False)
    check.add_argument("--duty")
    check.add_argument("--then")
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


def close_row(data, name, kind, fields, by, now):
    row = duty_open(data, name)
    rows, value = duty_rows(data), fields["value"]
    if kind == "none" and row.get("kind") != "word":
        raise DutyRefused(f"the duty {name!r} is of the kind {row.get('kind')}: only a word closes with none")
    if kind == "word" and (rows.get(value) or {}).get("kind") != "word":
        raise DutyRefused(f"no row {value!r} of the kind word")
    if kind == "row":
        if value == name:
            raise DutyRefused("a duty cannot replace itself")
        duty_open(data, value)  # open, so that no two rows close each other
    row["closed"] = {"at": now, "by": by, "proof": kind, **fields}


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
        return
    print(f"Duty book of the space {space}: {sum(not r.get('closed') for r in rows.values())} open")
    for row in shown:
        def line(field):
            return bounded(" ".join(str(row.get(field) or "").split()), LINE_CHARS)
        print(f"- {row.get('id')} [{row.get('kind')}{', closed' if row.get('closed') else ''}] {line('text')}"
              + (f" | then: {line('then')}" if row.get("then") else "")
              + (f" | until: {line('until')}" if row.get("until") else ""))


def main():
    args = parse(sys.argv[1:])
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
            duty_open(data, args.duty)
        print("ok")
        return None
    proof = read_proof(args.proof, args.repo) if args.command == "close" else None
    by, now = {"address": me["address"], "created_ms": me.get("created_ms")}, time.time()

    def change(data):
        refusal = handoff_recheck(found, space)  # the caller can lose its authority during the checks above
        if refusal:
            raise HandoffRefused(refusal)
        if args.command == "add":
            return duty_add(data, args.id, args.kind, args.text, by, now, then=args.then, until=args.until)
        if args.command == "then":
            duty_then(duty_open(data, args.name), args.text, by, now)
        else:
            close_row(data, args.name, *proof, by, now)
        return args.name

    name = ledger_update(space, change)
    print(f"duty {name}: " + {"add": "added", "then": "next step set", "close": "closed"}[args.command])
    return None


if __name__ == "__main__":
    try:
        main()
    except HandoffRefused as exc:
        refuse_handoff(exc.args[0], "duty")
    except (DutyRefused, LedgerError) as exc:
        fail(f"{exc}. Nothing was written.")
