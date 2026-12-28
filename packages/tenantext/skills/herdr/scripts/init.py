#!/usr/bin/env python3
"""Prepare the workspace layout and print who you are. Run it first. Safe to repeat.

On the first use in a workspace, the tab of the caller gets the label `coordinator`,
moves to position 1, and the caller gets the name <project>-coordinator-1.
On herdr-core (a pane of the Herdr app) the first caller of a space becomes its coordinator:
the skill writes its record and sets the label skill.role=coordinator. The core has no rename.
The first tab of a space holds the coordinator: a terminal with no skill.role label and no
-<role>-<n> name becomes the coordinator at the start of its session when the part of its `where` label
after the last " / " is `coordinator` or `1`. A terminal with a task role name is never claimed.
While another live terminal of the space is a coordinator, no run claims the role, and a run by hand
names that terminal in one line on stderr. One run at a time claims in a space, and it reads its own terminal
again directly before the write: a terminal that changed during the run gets nothing.
The first tab gets the name `coordinator` when it holds the coordinator and shows the number 1 in the Herdr app of this machine.

--session-start: the kit calls it at the start of each session. It uses the first-tab rule alone, and
only when no other live terminal of the space is a coordinator. It prints nothing and always exits 0.
PID is the process of the agent: a hook can end before this script has proved its terminal.

Usage: init.py [--session-start PID]
"""
import contextlib
import json
import os
import re
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common  # noqa: E402
from _common import (CONTRACT, ROLES, TASK_ROLES, app, core_coordinator_record, core_get, core_local, core_project,  # noqa: E402
                     LedgerError, core_record, core_role, core_role_tab, ensure_layout, handoff_refusal, hc,
                     herdr_app_pane, is_retired, ledger_dir, locked_file, pane_shown, require_backend, require_handoff_ready,
                     require_herdr_env, say_name, tabs, task_role_terminal, write_record)

START_SECONDS = 5  # a claim at the session start that is not ready by then does nothing
HAND_SECONDS = 30  # how long a run by hand waits for another claim in the space
# The role prompt that spawn.py gives to a task session (prompt_path of spawn.py) in the command line of the agent.
TASK_PROMPT = re.compile(r"/prompts/[^/\s'\"]*-(?:%s)-[0-9]+\.md\b" % "|".join(TASK_ROLES))


def name_role(name):
    """The role in a name of the form `<project>-<role>-<n>`, or None."""
    match = re.search(r"-(%s)-[0-9]+\Z" % "|".join(ROLES), name) if isinstance(name, str) else None
    return match.group(1) if match else None


def first_tab_coordinator(terminal):
    """True when the first-tab rule makes the terminal a coordinator (see roleOfTerminal of the owner popup).

    The terminal has no skill.role label and no role name, and the part of its `where` label after the last
    " / " is exactly `coordinator` or `1`. No " / ", an empty tab part or a `where` that is no text gives False.
    """
    labels = terminal.get("labels") or {}
    if isinstance(labels.get("skill.role"), str) or name_role(terminal.get("name")):
        return False
    where = labels.get("where")
    if not isinstance(where, str) or " / " not in where:
        return False
    return where.rsplit(" / ", 1)[1] in ("coordinator", "1")


def other_coordinator(terminals, address):
    """The first terminal of the list other than `address` that is a coordinator, or None. role_set.py sets the label
    before the record, so the label alone counts too."""
    return next((t for t in terminals if t.get("address") != address
                 and "coordinator" in ((t.get("labels") or {}).get("skill.role"), core_role(t))), None)


def own_coordinator(me, space):
    """True when the terminal is the coordinator of `space`: its valid record names this space, and no label or name
    shows a task role or a retired coordinator."""
    record = core_record(me) or {}
    return (core_role(me) == "coordinator" and record.get("workspace_id") == space
            and (me.get("labels") or {}).get("herdr.space") == space and not task_role_terminal(me))


def name_tab(found, address):
    """Name the first tab of the space `coordinator` when it shows the number 1 and holds the terminal, a coordinator.

    The app shows the place of a tab that has no name. Its list does not tell a tab without a name from one that
    somebody named `1`, so only the first tab counts. Without an answer of the app: nothing."""
    space = found["space"]
    state, me = core_get(address, timeout=5)
    if (state != "ok" or not own_coordinator(me, space) or not str(me["labels"].get("where")).endswith(" / 1")
            or handoff_refusal(dict(found, record=me), remember=False, live=me)):
        return
    code, data, _ = app("ls", timeout=5)
    spaces = data.get("spaces") if code == 0 and isinstance(data, dict) else None
    # `where` can be old, so the list of the app decides, also about the terminal in the tab.
    for tab in (tab for shown in spaces or [] if shown.get("id") == space for tab in (shown.get("tabs") or [])[:1]):
        if tab.get("name") == "1" and any(t.get("terminal") == me["address"] for t in tab.get("terminals") or []):
            app("do", "tab.rename", "--id", tab["id"], "--name", "coordinator", timeout=5)


def has_task_prompt(terminal):
    """True when the command line of the terminal or of its agent holds the role prompt of a task session."""
    argvs = (terminal.get("argv"), (terminal.get("foreground") or {}).get("argv"))
    return any(TASK_PROMPT.search(str(arg)) for argv in argvs for arg in argv or [])


def changed(found, me):
    """What differs between the terminal of `found` and `me`, a later read of it, as text. Empty when nothing does."""
    def facts(terminal):
        labels = terminal.get("labels") or {}
        return {**{key: terminal.get(key) for key in ("state", "created_ms", "name")},
                **{key: labels.get(key) for key in ("herdr.space", "herdr.tab", "skill.role", "skill.handoff")}}
    old, new = facts(found["record"]), facts(me)
    return ", ".join(f"{key} is now {new[key]}" for key in new if new[key] != old[key])


def hand_refusal(found, me):
    """Why a run by hand claims nothing for `me`, a read of the terminal of `found`, or "" when it can claim."""
    why = changed(found, me)
    if not why and handoff_refusal(dict(found, record=me), remember=False, live=me):
        why = "a handoff of this pane is pending or not verified"
    role = (me.get("labels") or {}).get("skill.role") or core_role(me)
    return why or (f"this pane has the role {role}" if role else "")


def claimable(found, me):
    """True when the rule of --session-start allows the claim for `me`, a read of the terminal of `found`."""
    labels, record = me.get("labels") or {}, core_record(me) or {}
    return (not changed(found, me) and first_tab_coordinator(me) and not task_role_terminal(me) and not has_task_prompt(me)
            and "skill.handoff" not in labels and "handoff_attempt" not in record
            and not handoff_refusal(dict(found, record=me), remember=False, live=me)
            # A record of this space without the label is a claim whose `hc label` failed.
            and (not record or own_coordinator(me, found["space"])))


def listed_addresses(*labels):
    """The addresses of the local terminals in `hc ls` with these labels, or None without a list of that form. A row of the
    real list holds no label and no creation time: only `hc get` gives them."""
    code, data, _ = hc("ls", "--json", *(word for label in labels for word in ("--label", label)), timeout=20)
    rows = data.get("terminals") if code == 0 and isinstance(data, dict) else None
    if not isinstance(rows, list) or not all(isinstance(r, dict) and r.get("address") and isinstance(r["address"], str)
                                             for r in rows):
        return None
    return [r["address"] for r in rows if core_local(r["address"]) and r.get("state", "live") == "live"]


def checked_terminals(space, address):
    """The live terminals of the space, or None when the answers can miss a coordinator or leave out `address`. The second
    list is for a terminal that got the coordinator label during the reads."""
    addresses, terminals = listed_addresses(f"herdr.space={space}") or [], []
    for one in addresses:
        state, terminal = core_get(one)
        if state == "ok" and isinstance(terminal.get("labels"), dict) and terminal.get("created_ms"):
            terminals += [terminal] if terminal.get("state") == "live" else []
        elif state != "not_found":
            return None
    late = listed_addresses(f"herdr.space={space}", "skill.role=coordinator")
    if late is None or address not in addresses:
        return None
    return terminals + [{"address": one, "labels": {"skill.role": "coordinator"}} for one in late]


def claim(found, address, refusal, wait):
    """Make the terminal the coordinator of its space and return True. Else say why on stderr and return False.
    `refusal(me)` gives the reason against a claim for `me`, the last read of the terminal."""
    space = found["space"]
    # One claim at a time in a space, by hand and at a session start, from the first list to the label.
    with locked_file(ledger_dir(space), "coordinator-claim.lock", "coordinator claim lock", wait):
        rows = checked_terminals(space, address)
        if rows is None:
            sys.exit("error: could not list the herdr-core terminals; nothing was done")
        other = other_coordinator(rows, address)
        if other:
            who = pane_shown(other["address"], other.get("name"), (other.get("labels") or {}).get("where"))
            print(f"herdr: {who} is the coordinator of this space, so this pane claimed nothing. To give this pane the role, "
                  "the owner ends that terminal and runs init.py here again.", file=sys.stderr)
            return False
        # The last read, directly before the write: this terminal can change during the lists. The core has no write
        # with a condition, so a very short race with a program that takes no lock stays (LAYOUT.md).
        state, me = core_get(address)
        why = refusal(me) if state == "ok" else f"hc get {address} failed ({state})"
        if why:
            print(f"herdr: this pane claimed nothing: {why}. When that is settled, run init.py again.", file=sys.stderr)
            return False
        signal.alarm(0)  # from here on the claim ends as a whole
        if not core_record(me):
            write_record(address, core_coordinator_record(me, space))
        code, _, raw = hc("label", address, "skill.role=coordinator", timeout=20)
        if code != 0:
            print(f"warning: handoff requires the missing label skill.role=coordinator on {address}: {raw[:200]}", file=sys.stderr)
        return True


def session_start(pid):
    """init.py --session-start PID. The hook can leave before this ends, so the time limit is here."""
    # SystemExit passes each `except Exception`, and subprocess.run ends its child on the way out.
    signal.signal(signal.SIGALRM, lambda *_: sys.exit(0))
    signal.alarm(START_SECONDS)
    found = _common.detect_backend(pid)
    me = herdr_app_pane(found)
    if not me:
        return
    address = me.get("address") or found["terminal"]
    me = dict(me, address=address)
    # The app writes `where` a moment after the start of the terminal.
    while not {"where", "skill.role"} & set(me["labels"]):
        time.sleep(0.2)
        state, me = core_get(address)
        if state != "ok" or not me.get("labels"):
            return
    if claimable(found, me):
        # The time limit above also ends the wait for the lock.
        claim(found, address, lambda now: "" if claimable(found, now) else "the first-tab rule", START_SECONDS)
    signal.alarm(0)
    name_tab(found, address)


def init_core(found):
    """init.py on herdr-core. The space and the tab come only from the labels of the caller's terminal."""
    me = herdr_app_pane(found)
    if not me:
        print(f"error: the herdr-core terminal {found['terminal']} is no pane of the Herdr app (no herdr.space or "
              "herdr.tab label). Nothing was done.", file=sys.stderr)
        sys.exit(CONTRACT["backend"]["refusal_exit"]["init"])
    labels = me["labels"]
    space, address = labels["herdr.space"], me.get("address") or found["terminal"]
    role, claimed = core_role(me), False
    if role is None and not task_role_terminal(me) and not is_retired(me):
        try:
            claimed = claim(found, address, lambda now: hand_refusal(found, now), HAND_SECONDS)
        except LedgerError as exc:
            sys.exit(f"error: {exc}; nothing was done")
        role = "coordinator" if claimed else None
    if role == "coordinator":
        name_tab(found, address)
    out = {"backend": "herdr-core", "workspace_id": space, "workspace": core_project(me), "tab_id": labels["herdr.tab"],
           "pane_id": address, "name": me.get("name"), "say": say_name(me.get("name"), labels.get("where")), "role": role,
           "claimed": claimed,
           "role_tabs": {r: core_role_tab(labels, r) for r in ROLES if r != "coordinator" or role == "coordinator"}}
    if claimed:
        print(f"herdr: first use in space '{out['workspace']}'. You are its coordinator; your tab is the "
              "coordinator tab.", file=sys.stderr)
    print(json.dumps(out))


def main():
    if sys.argv[1:2] == ["--session-start"]:
        with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet), \
                contextlib.suppress(Exception, SystemExit):
            try:
                session_start(int(sys.argv[2]))
            finally:
                signal.alarm(0)
        return
    found = require_backend("init", core=True)
    require_handoff_ready(found, "init")
    if found["backend"] == "core":
        return init_core(found)
    require_herdr_env()
    me = ensure_layout(quiet=False)
    if not me:
        sys.exit("error: could not read your pane from Herdr")
    me["say"] = say_name(me.get("name"))
    me["role_tabs"] = {t["label"]: t["tab_id"] for t in tabs(me["workspace_id"]) if t.get("label") in ROLES}
    print(json.dumps(me))


if __name__ == "__main__":
    main()
