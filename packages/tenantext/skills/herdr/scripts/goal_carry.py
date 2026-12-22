"""The goal of the owner over a coordinator handoff: handoff.py gives it to the new coordinator at the commit.

The record is the one of the Pi extension goal (packages/tenantext/extensions/goal/index.ts): one JSON file for each
space, `<XDG_STATE_HOME or ~/.local/state>/commandr/goals/space-<space>.json`, schema v 1. A Pi coordinator keeps its
goal there. A coordinator of another harness has its own /goal in its transcript (the module harness_<harness>.py reads
it); an open one goes into the record with its first start time. Only a /goal that the owner typed counts: a row that
the harness writes for its slash command, never the text of a handoff file, a tool output or an agent message. The new
coordinator becomes the holder, and set_at stays. Nothing changes before the commit, so a rollback leaves the goal with
the old coordinator. Pi then keeps the new coordinator on it; another harness does it with a hook of the kit.
A goal of another live coordinator of the space stays as it is, and each goal that does not go over is named in a warning.
"""
import datetime
import importlib
import json
import os
import re
import stat

from _common import EDITION_HARNESSES, core_get

STATES_OPEN = ("active", "paused")
# The limits of the Pi extension (rules.ts): the largest record in bytes, and the bytes that a new goal leaves free.
RECORD_MAX = 1024 * 1024
ROOM = 64 * 1024
SHOWN = 2000  # characters of a goal in a prompt or a warning: one program argument holds at most 128 KiB


def goal_dir():
    return os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "commandr", "goals")


def space_file(space):
    return os.path.join(goal_dir(), "space-" + re.sub(r"[^A-Za-z0-9_-]", "_", space) + ".json")


def now_iso():
    """The time in the form of JavaScript toISOString, as the Pi extension writes it."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def read_text(path):
    """The text of a record, None without a file. Only a regular file of at most RECORD_MAX bytes is a record: each other
    file raises OSError. The open does not wait, also for a named pipe."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > RECORD_MAX:
            raise OSError(f"not a regular file of at most {RECORD_MAX} bytes: {path}")
        return f.read(RECORD_MAX).decode("utf-8")


def read(path):
    """(text, goal) of a record; (None, None) without a file; goal None for another schema. Bad JSON raises ValueError."""
    raw = read_text(path)
    if raw is None:
        return None, None
    goal = json.loads(raw)
    return raw, goal if isinstance(goal, dict) and goal.get("v") == 1 and goal.get("mode") == "goal" else None


def save(path, goal, seen, room=0):
    """Write the record atomically, only while the file still holds the text `seen` (None: no file). True when written.
    A record that would leave less than `room` of the RECORD_MAX bytes free raises ValueError before each change."""
    if read_text(path) != seen:
        return False
    goal["updated_at"] = now_iso()
    text = (json.dumps(goal, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if len(text) + room > RECORD_MAX:
        raise ValueError(f"the goal is too long for its record: {len(text)} bytes, and the limit is {RECORD_MAX - room}")
    os.makedirs(goal_dir(), mode=0o700, exist_ok=True)
    os.chmod(goal_dir(), 0o700)
    tmp = f"{path}.{os.getpid()}.tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(text)
    os.replace(tmp, path)
    return True


def rows(path, needles):
    """The JSON rows of a transcript that hold one of the `needles`, without the rows of a subagent. `line` in a row is
    its index in the file."""
    with open(path, encoding="utf-8", errors="replace", newline="\n") as f:
        for index, line in enumerate(f):
            if any(needle in line for needle in needles):
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and not row.get("isSidechain"):
                    yield dict(row, line=index)


def own_goal(harness, agent_pid):
    """The own /goal of the old coordinator from its transcript, read by the module harness_<harness>.py of this kit
    edition. None for Pi (the record is there) or with no goal. A transcript that cannot be found raises OSError."""
    if harness == "pi" or harness not in EDITION_HARNESSES:
        return None
    module = importlib.import_module(f"harness_{harness}")
    path = module.goal_transcript(agent_pid)
    if not path:
        raise OSError(f"no transcript of the {harness} session")
    return module.goal_of(rows(path, module.GOAL_ROWS), path)


def _instant(text):
    """The time of an ISO text of a record or a transcript (`Z`, up to nine digits of a second), or None."""
    if not isinstance(text, str):
        return None
    text = re.sub(r"(\.\d{6})\d+", r"\1", text.strip()).replace("Z", "+00:00")
    try:
        found = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=datetime.timezone.utc)


def _newer(own, record):
    """True when the owner set the own goal after the last change of the record, the rule of the hooks for an own
    /goal. A time that cannot be read counts as not newer: the record stays."""
    at, changed = _instant(own.get("set_at")), _instant(record.get("updated_at"))
    return at is not None and changed is not None and at > changed


def _live(terminal):
    """False only when herdr-core says that the holder is gone: its terminal ended, does not exist, or is no coordinator
    (`gone` of rules.ts). A read error, an answer with no state or a holder with no terminal is no proof."""
    if not isinstance(terminal, str) or not terminal:
        return True
    state, found = core_get(terminal)
    if state == "ok" and isinstance(found.get("state"), str):
        return found["state"] == "live" and (found.get("labels") or {}).get("skill.role") == "coordinator"
    return state != "not_found"


def shown(goal):
    """The text of a goal on one line, cut at SHOWN characters."""
    text = str(goal.get("text") or "(its text cannot be read)").encode("utf-8", "replace").decode().replace("\0", " ")
    text = " ".join(text.split())
    return f'"{text}"' if len(text) <= SHOWN else f'"{text[:SHOWN]}" [cut: {len(text)} characters]'


def carry(space, old, new, harness, agent_pid, session=None):
    """Give the open goal of the space to the new coordinator terminal `new`, after the commit of a handoff from `old`.
    The result is (goal, source): the open goal that `new` holds now, else None; and "own" (the /goal of the old session
    went over), "record" (the record did), "behind" (an open /goal of the old session did not) or "none". A fault raises,
    and then nothing went over.

    The own open /goal of the old Claude Code or agy coordinator becomes the record; the text that it replaces is
    printed. An own goal that ended clears a carried record of `old`. An own goal counts against an open record only when
    the owner set it after the last change of that record. Else an open record that `old` holds goes to `new`. The open
    record of another live holder never changes. An open own goal that stays behind raises, or gives "behind" and
    a warning with both texts. A write only happens while the record holds the text that was read."""
    path = space_file(space)
    raw, record = read(path)
    own = own_goal(harness, agent_pid)
    if not record or record.get("state") not in STATES_OPEN:
        record = None
    holder = record and record.get("holder")
    holds = holder.get("terminal") if isinstance(holder, dict) else None
    here = bool(record) and holds == new
    other = here or bool(record) and holds != old and _live(holds)
    behind = None
    if own and record and (other or not _newer(own, record)):
        if own["open"]:
            behind = "behind"
            print(f"warning: the /goal of {old} did not go to {new}: {shown(own)}. The goal of the space stays, held by "
                  f"{holds or 'no terminal'}: {shown(record)}. The owner decides which one counts.", flush=True)
        own = None
    if here:
        return record, behind or "record"
    if other or not own and holds != old:
        return None, behind or "none"
    room = 0
    if not own:
        goal = dict(record, holder={"session": session or new, "terminal": new}, space=space)
    elif own["open"]:
        if not own["text"] or not isinstance(own.get("set_at"), str):
            raise ValueError("the transcript does not give the whole text and the start time of the /goal")
        room = ROOM
        goal = {"v": 1, "mode": "goal", "text": own["text"], "state": "active", "set_at": own["set_at"],
                "updated_at": "", "holds": 0, "holder": {"session": session or new, "terminal": new}, "space": space}
    elif holds == old and record:
        goal = dict(record, state="cleared")
    else:
        return None, "none"
    if not save(path, goal, raw, room):
        raise OSError("the goal record changed at the same time")
    if own and record:
        print(f"The /goal of {old} {'replaces' if own['open'] else 'ended, and so did'} the goal of the space. "
              f"The old goal was: {record.get('text')}", flush=True)
    return (goal, "own" if own else behind or "record") if not own or own["open"] else (None, "none")


def prompt_line(goal):
    """The sentence of the work prompt that names the carried goal: its text on one line, cut when it is long, and the
    record with the whole text."""
    if not goal:
        return ""
    return (f" The goal of the owner for this space is now yours ({goal.get('state')}, set at {goal.get('set_at')}):"
            f" {shown(goal)}. The record {space_file(goal.get('space') or '')} has its whole text.")
