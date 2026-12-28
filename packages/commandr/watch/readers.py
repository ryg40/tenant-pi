"""What `commandr watch` and `commandr fleet` know: panes and spaces, sizes, free disk space, quotas and their pace.

Each function here looks one time and gives plain data. None prints, waits, writes, or sends anything to a pane, and
the only other programs are `hc ls`, `hc get` and `hc exec`. This file imports only the standard library, because
`sizes` sends it to another machine as the input of `python3 -`.

Each source has one function that checks the whole form of its answer. A reading is {"value", "read_at", "unknown"}. It
is known, or `value` is None and `unknown` says why with one of CAUSES, never with a text of another program: then `last`
can hold the last known {"value", "read_at"}. NOT_SUPPORTED means that no reader exists, and every other cause that it
failed. Each time is text with the full date in UTC: 2026-01-31T23:59:00Z, for a quota with the fraction of its source.
Values are not rounded. Only `find` says whether a space, a role or a terminal is known, absent or not certain.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import glob
import importlib.util
import json
import math
import os
import re
import shutil
import stat
import subprocess
import time
import unicodedata

LOCAL = "local"  # this machine, as in `commandr record --on`
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
ADDRESS = re.compile(rf"(?:{NAME.pattern}/)?{NAME.pattern}")
NOT_AGENTS = ("bash", "env", "zsh", "sh", "fish")
TERMINAL = ("live", "finished")  # each state of a terminal in `hc schema`
MACHINE = ("connecting", "connected", "needs_login", "unreachable")  # and of a machine
STATUS = ("idle", "working", "blocked", "done", "error")
NOT_SUPPORTED = "not supported"
CAUSES = (NOT_SUPPORTED, "not configured", "cannot start", "no answer in time", "failed", "wrong form", "not found", "not connected",
          "cannot be read", "no file", "no session", "no reply yet", "no reading", "no time", "old", "time in the future",
          "the window ended", "no end of the window", "too few readings", "no finished pass", "the clocks differ")
AHEAD = 300  # seconds that a time may be later than the clock here, because clocks differ
CAUSE = re.compile(rf"(?:{'|'.join(CAUSES)})(?: \(exit -?\d+\))?")
WRONG = (ValueError, KeyError, TypeError, AttributeError, RecursionError)  # what a check of a form can raise
# A clock that also counts while this computer sleeps, unlike time.monotonic: CLOCK_BOOTTIME on Linux. On macOS that is
# CLOCK_MONOTONIC (clock_gettime(3)). Nobody can set it.
AWAKE_OR_NOT = getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC)
METERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../tenantext/skills/herdr/scripts/model_table.py")
STATE = "commandr-watch"  # the field `kind` of the state file
DEFAULTS = {
    "machines": [], "mayBeOff": [], "accounts": [], "names": {}, "quotaFolder": "~/.cache/claude-pi-footer",
    "size": 290000, "sizeStep": 40000,  # tokens
    "unreadable": 3, "noCoordinator": 3, "question": 10, "still": 25, "noSize": 15, "noDisk": 20,  # minutes
    "quotaAge": 60, "paceOver": 60,  # minutes
    "diskGB": 20,
}


class BadInput(Exception):
    pass


class Ahead(ValueError):
    """A time in the future."""


def clock():
    """Seconds, only for the time between two calls. A sleep of this computer counts."""
    return time.clock_gettime(AWAKE_OR_NOT)


# Values

def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def need(true):
    if not true:
        raise ValueError("wrong form")


def clean(text, most=160):
    """Text of another program: one line, no control or format character, at most this long."""
    text = str(text)[:most * 4]
    text = "".join(" " if unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp", "Cs") else char for char in text)
    text = " ".join(text.split())
    return text if len(text) <= most else text[:most - 3] + "..."


def epoch(value):
    """Seconds since 1970, or None. A text without a date or without a zone names no moment."""
    try:
        if isinstance(value, str):
            moment = datetime.fromisoformat(re.sub(r"[zZ]$", "+00:00", value.strip()))
            return moment.timestamp() if moment.tzinfo else None
        if number(value) and value > 0:
            value = value / 1000 if value > 1e11 else value
            datetime.fromtimestamp(value, timezone.utc)
            return value
    except (ValueError, OverflowError, OSError):
        pass
    return None


def iso(seconds, exact=False):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="auto" if exact else "seconds")[:-6] + "Z"


def past(value, latest=None, may_miss=False):
    """Check the text of a time in the answer of another program, and give it in UTC. `latest` is the last moment that it can
    have: by default now, with `AHEAD`."""
    if value is None and may_miss:
        return None
    need(isinstance(value, str) and epoch(value) is not None)
    if epoch(value) > (time.time() + AHEAD if latest is None else latest):
        raise Ahead
    return iso(epoch(value))


def known(value, now):
    return {"value": value, "read_at": iso(now), "unknown": None}


def unknown(cause, before=None):
    """No reading. `before` is an earlier reading of the same thing."""
    last = before if before and before.get("value") is not None else (before or {}).get("last")
    found = {"value": None, "read_at": None, "unknown": cause if CAUSE.fullmatch(cause) else "wrong form"}
    if last:
        found["last"] = {"value": last["value"], "read_at": last["read_at"]}
    return found


@contextmanager
def opened(path):
    """The bytes of a regular file. It never waits at a FIFO."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise OSError("not a regular file")
        yield file


def read_json(path, most=16 << 20):
    """An object from a file and None, or None and the cause; (None, None) when there is no file."""
    try:
        with opened(path) as file:
            text = file.read(most + 1)
        if len(text) > most:
            return None, "cannot be read"
        found = json.loads(text.decode())
        return (found, None) if isinstance(found, dict) else (None, "wrong form")
    except FileNotFoundError:
        return None, None
    except OSError:
        return None, "cannot be read"
    except (ValueError, RecursionError):
        return None, "wrong form"


# Settings and the last looks

def store(only_settings=False):
    """The root of the store, which `commandr` found and checked (`giveStore`). A store that it refused is refused here.
    `only_settings`: the command reads the settings there and has a place of its own for the rest."""
    root, refused = os.environ.get("_COMMANDR_STORE"), os.environ.get("_COMMANDR_REFUSED")
    if not root or refused and not only_settings:
        raise BadInput(refused or "start this with `commandr`, which checks the place of the store first")
    return root


def in_folder(path, folder):
    """Whether the path lies in this folder, or is it, also through links."""
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return os.path.commonpath((path, folder)) == folder


def settings(only_settings=False):
    """The part `watch` of settings.json, complete with defaults. A value that no command can use stops the command."""
    root = store(only_settings)
    path = os.path.join(root, "settings.json")
    found, cause = read_json(path)
    given = (found or {}).get("watch", {})

    def bad(text):
        return BadInput(f"{path}: cannot use `watch`: {text}")

    if cause:
        raise BadInput(f"{path} {'cannot be read' if cause == 'cannot be read' else 'holds no JSON object'}")
    if not isinstance(given, dict):
        raise bad("it must be an object")
    if given.keys() - DEFAULTS.keys():
        raise bad(f"no such setting: {clean(sorted(given.keys() - DEFAULTS.keys())[0], 40)}")
    config = {**DEFAULTS, **given}
    for name, default in DEFAULTS.items():
        value = config[name]
        if isinstance(default, int) and not (number(value) and value > 0):
            raise bad(f"{name} must be a number above 0")
        if isinstance(default, list) and not (isinstance(value, list)
                                              and all(isinstance(one, str) and NAME.fullmatch(one) for one in value)):
            raise bad(f"{name} must be a list of names")
    if LOCAL in config["machines"] or not set(config["mayBeOff"]) <= set(config["machines"]):
        raise bad(f"machines lists the other machines, without `{LOCAL}`, and mayBeOff names some of them")
    if not isinstance(config["names"], dict) or not all(isinstance(one, str) for one in config["names"].values()):
        raise bad("names must be an object with a text for each key")
    folder = config["quotaFolder"]
    if not isinstance(folder, str) or not os.path.isabs(os.path.expanduser(folder)):
        raise bad("quotaFolder must be an absolute path")
    config.update(quotaFolder=os.path.expanduser(folder), state=os.path.join(root, "watch.json"),
                  names={key: clean(name, 60) for key, name in config["names"].items()})
    return config


def reading_form(found, good, latest):
    """Check a stored reading, as `known` or `unknown` made it. `good` says whether a value is one."""
    last = found.get("last")
    need(found.keys() - {"last"} == {"value", "read_at", "unknown"} and (last is None or last.keys() == {"value", "read_at"}))
    if found["unknown"] is not None:
        need(CAUSE.fullmatch(found["unknown"]) and found["value"] is None and found["read_at"] is None)
    for one in [found] * (found["unknown"] is None) + [last] * (last is not None):
        need(good(one["value"]))
        past(one["read_at"], latest)


def state_form(state, latest):
    """Check the whole state of `commandr watch`, each row with exactly the fields that it writes."""
    def names(*values):
        need(all(value is None or NAME.fullmatch(value) for value in values))

    need(state["kind"] == STATE and state["v"] == 1 and isinstance(state["news"], list)
         and all(isinstance(one, str) for one in state["news"]))
    need(isinstance(state["machines"], list))
    need(all(NAME.fullmatch(name) for name in state["machines"]))
    past(state.get("looked_at"), latest, may_miss=True)  # An older watch did not write it.
    for address, pane in state["panes"].items():
        need(pane.keys() == {"address", "machine", "agent", "space", "name", "role", "status", "asked_at", "read_at", "unknown"})
        need(ADDRESS.fullmatch(address) and pane["address"] == address and pane["machine"] == machine_of(address))
        need(pane["agent"] is not None and (pane["name"] is None or pane["name"] == clean(pane["name"], 60)))
        names(pane["agent"], pane["space"], pane["role"])
        need(pane["status"] in (None, *STATUS) and (pane["unknown"] is None or CAUSE.fullmatch(pane["unknown"])))
        past(pane["asked_at"], latest, may_miss=True)
        past(pane["read_at"], latest, may_miss=pane["unknown"] is not None)
        # Nothing is known of a pane that was never read.
        need(pane["read_at"] or all(pane[name] is None for name in ("space", "name", "role", "status", "asked_at")))
    for key, space in state["spaces"].items():
        need(NAME.fullmatch(key) and space.keys() == {"name", "coordinators"} and isinstance(space["name"], (str, type(None))))
        need(space["coordinators"] and all(ADDRESS.fullmatch(address) for address in space["coordinators"]))
    for address, row in state["questions"].items():
        need(ADDRESS.fullmatch(address) and row.keys() == {"asked_at", "since", "told"} and type(row["told"]) is bool)
        past(row["asked_at"], latest, may_miss=True)
        past(row["since"], latest)
    for row in state["held"].values():
        need(row.keys() == {"since", "at", "told"} and type(row["told"]) is bool)
        past(row["since"], latest)
        past(row["at"], latest)
    need(all(ADDRESS.fullmatch(address) and type(step) is int and step > 0 for address, step in state["steps"].items()))
    for address, found in state["sizes"].items():
        need(ADDRESS.fullmatch(address))
        reading_form(found, lambda value: type(value) is int and value > 0, latest)
    for samples in state["quotas"].values():
        need(isinstance(samples, list))
        for one in samples:
            need(one.keys() == {"left", "resets_at", "read_at"} and number(one["left"]) and 0 <= one["left"] <= 100)
            past(one["resets_at"], math.inf, may_miss=True)
            past(one["read_at"], latest)
        need(not any(breaks(one, new) for one, new in zip(samples, samples[1:])))


def load_state(path, now=None):
    """The state of `commandr watch` and None, or an empty one and the cause; ({}, None) before the first watch. With `now`,
    a time in the future is a cause too. The watch itself gives none: it corrects its times when the clock was set back."""
    state, cause = read_json(path)
    if state is None:
        return {}, cause
    try:
        state_form(state, math.inf if now is None else now + AHEAD)
        return state, None
    except Ahead:
        return {}, "time in the future"
    except WRONG:
        return {}, "wrong form"


# Panes and spaces

def run(argv, timeout=30, stdin=None, good=(0,)):
    """The output and None, or None and the cause. Of a program that failed, so with an exit code that is not in `good`, only
    this code and one fixed word count."""
    env = {key: value for key, value in os.environ.items() if key != "GLIDE_API_KEY"}
    try:
        done = subprocess.run(argv, input=stdin, stdin=None if stdin else subprocess.DEVNULL, timeout=timeout, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return None, "no answer in time"
    except OSError:
        return None, "cannot start"
    if done.returncode in good:
        return done.stdout, None
    try:
        gone = json.loads(done.stderr)["error"]["kind"] == "not_found"
    except WRONG:
        gone = False
    return None, "not found" if gone else f"failed (exit {done.returncode})"


def ask(form, argv, end=None, timeout=30, stdin=None, good=(0,)):
    """The JSON answer of a program as `form` gives it and None, or None and the cause. No call runs past `end`, a
    moment of `clock`."""
    timeout = timeout if end is None else min(timeout, end - clock())
    text, cause = run(argv, timeout, stdin, good) if timeout > 0 else (None, "no answer in time")
    if cause:
        return None, cause
    try:
        return form(json.loads(text)), None
    except Ahead:
        return None, "time in the future"
    except WRONG:
        return None, "wrong form"


def list_form(found):
    """`hc ls`: the state of each machine, and the agent of each live agent pane."""
    listed = found.get("machines", [])  # Without it, each machine of the settings is "not found".
    machines, panes, live_ones = {row["name"]: row["state"] for row in listed}, {}, set()
    need(len(machines) == len(listed) and all(isinstance(name, str) and state in MACHINE for name, state in machines.items()))
    need(isinstance(found["terminals"], list))
    for row in found["terminals"]:
        address, live = row["address"], row["state"] == "live"
        agent = row["agent"] if live else None  # A live row says when it has none: null, or a shell.
        need(ADDRESS.fullmatch(address) and row["state"] in TERMINAL and isinstance(agent, (str, type(None))))
        need(not live or address not in live_ones)  # Two rows for one pane: which one is right?
        live_ones.update([address] if live else [])
        if live and agent and agent not in NOT_AGENTS:
            panes[address] = agent if NAME.fullmatch(agent) else "other"
    return machines, panes


def pane_form(found):
    """`hc get`: a live pane with what its labels say and its status, or None for an ended one."""
    labels, status, state = found["labels"], found["status"], found["state"]
    space, role = labels.get("herdr.space"), labels.get("skill.role")
    need(all(name in (None, "") or NAME.fullmatch(name) for name in (space, role)) and state in TERMINAL)
    status = None if status is None else status["state"]
    need(status is None or status in STATUS)
    asked = found["status_ms"] if status == "blocked" else None
    if asked is not None:  # A time that is none, or that lies in the future, makes the whole answer unknown.
        need(epoch(asked))
        asked = epoch(asked)
        if asked > time.time() + AHEAD:
            raise Ahead
    where = labels.get("where") or ""
    return {"space": space or None, "name": clean(where.split(" / ")[0], 60) or None, "role": role or None, "status": status,
            "asked_at": iso(asked) if asked else None} if state == "live" else None


def machine_of(address):
    return address.partition("/")[0] if "/" in address else LOCAL


def look(config, before=None, now=None, target=None, end=None):
    """The machines and the live agent panes.

    `before` holds the panes of an earlier look. A pane that cannot be read now, also because its machine does not
    answer, stays as it was then: with the time of that look in `read_at` and the cause in `unknown`. A pane that was
    never read has no `read_at`: its space is not known. With `read_at` and no `space` it is outside the spaces.
    When `target` is a terminal, only that one is asked: `only` names it then, and `find` has a doubt for all else. `end` is
    that of `ask`.
    """
    now, before = time.time() if now is None else now, before or {}
    found, cause = ask(list_form, ["hc", "ls", "--json"], end)
    states, live = found or ({}, {})
    alone = target is not None and ("/" in target or target in live)
    machines, panes = {LOCAL: unknown(cause) if cause else known("connected", now)}, {}
    for name in config["machines"]:
        problem = cause or ("not found" if name not in states else None if states[name] == "connected" else "not connected")
        machines[name] = unknown(problem) if problem else known("connected", now)
    for address, agent in live.items():
        machine = machine_of(address)
        if machine not in machines or machines[machine]["unknown"] or alone and address != target:
            continue
        pane, problem = ask(pane_form, ["hc", "get", address, "--json"], end)
        if pane:
            panes[address] = {"address": address, "machine": machine, "agent": agent, **pane, "read_at": iso(now),
                              "unknown": None}
        elif problem and problem != "not found":  # else it ended after the list was made
            panes[address] = {**(before.get(address) or {
                "address": address, "machine": machine, "agent": agent, "space": None, "name": None, "role": None,
                "status": None, "asked_at": None, "read_at": None}), "unknown": problem}
    for address, pane in before.items():
        problem = machines.get(pane["machine"], {}).get("unknown")
        if problem:
            panes[address] = {**pane, "unknown": problem}
    return {"read_at": iso(now), "machines": machines, "panes": panes, **({"only": target} if alone else {}),
            "not_configured": sorted({machine_of(address) for address in live} - machines.keys())}


def find(seen, key=None, role=None, address=None, but=()):
    """What a look says of a space, of a role in it, or of a terminal: {"panes", "doubt"}. Nothing else decides this.

    `doubt` has the cause for each machine and pane that could not be read and can hold one, or one more. Without a
    doubt the answer is certain: `panes` are all, and an empty list means that there is none. With a doubt they are a
    lower bound. They are the panes that this look read; for a terminal, itself when `seen` has it. A machine in `but`
    is no doubt, except when a pane of the space was last seen there.
    """
    machines, panes = seen["machines"], seen["panes"]
    if address is not None:
        home = machine_of(address)
        cause = machines[home]["unknown"] if home in machines else "not found"
        if not cause and address not in panes and seen.get("only", address) != address:
            cause = "no reading"
        return {"panes": [address] if address in panes else [], "doubt": {home: cause} if cause else {}}
    down = {name: reading["unknown"] or "no reading" for name, reading in machines.items()
            if reading["unknown"] or "only" in seen}
    doubt = {name: cause for name, cause in down.items() if name not in but}
    for name, pane in panes.items():
        if pane["unknown"] and pane["machine"] not in doubt \
                and (pane["space"] == key or pane["read_at"] is None and pane["machine"] not in down):
            doubt[name] = pane["unknown"]
    return {"panes": [name for name, pane in panes.items()
                      if not pane["unknown"] and pane["space"] == key and role in (None, pane["role"])], "doubt": doubt}


def notes(config, seen):
    """What is not configured, as text."""
    found = [f"machine {name}: hc knows it, but it is not in `machines` of the settings, so its spaces are not shown"
             for name in seen["not_configured"]]
    if not config["machines"]:
        found.append("no other machine is configured")
    if not config["accounts"]:
        found.append("no account is configured, so an account without a file is not missed")
    return found


def spaces(seen, config):
    """The spaces by their key (label herdr.space). A folder or a name never joins two spaces, nor splits one.

    The lists also hold panes as they were last read. With a `doubt`, that of `find`, they can lack others, and `unknown`
    is its first cause.
    """
    found = {}
    for address, pane in sorted(seen["panes"].items(), key=lambda item: (item[1]["role"] != "coordinator", item[0])):
        if pane["space"] is None:
            continue
        space = found.setdefault(pane["space"], {
            "key": pane["space"], "name": config["names"].get(pane["space"]), "coordinators": [],
            "panes": [], "read_at": pane["read_at"], "doubt": find(seen, pane["space"])["doubt"]})
        space["unknown"] = next(iter(space["doubt"].values()), None)
        space["name"] = space["name"] or pane["name"]
        space["panes"].append(address)
        if pane["role"] == "coordinator":
            space["coordinators"].append(address)
        space["read_at"] = min(space["read_at"], pane["read_at"])
    return found


# Sizes of the sessions

def context(path):
    """Tokens of the last main reply (input and cache, as the status line counts) and None, or None and the cause."""
    try:
        with opened(path) as file:
            size, step = file.seek(0, 2), 4 << 20
            while True:
                start = file.seek(max(0, size - step))
                lines = file.read(size - start).split(b"\n")
                for index, line in enumerate(reversed(lines[1:] if start else lines)):  # The first one can be cut.
                    if b'"assistant"' not in line and b"compact_boundary" not in line:
                        continue
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        if index == 0:
                            continue  # Without its line end: the session writes it now.
                        raise
                    if entry.get("subtype") == "compact_boundary":
                        return None, "no reply yet"
                    if entry.get("type") != "assistant" or entry.get("isSidechain") \
                            or entry["message"].get("model") == "<synthetic>":
                        continue
                    counts = [entry["message"]["usage"][key] for key in
                              ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
                    need(all(type(count) is int and count >= 0 for count in counts) and sum(counts))
                    return sum(counts), None
                if not start:
                    return None, "no reply yet"
                step *= 4
    except OSError:
        return None, "cannot be read"
    except WRONG:
        return None, "wrong form"


def local_sessions():
    """The live Claude Code sessions of the machine that runs this: {"sessions", "unknown"}.

    A session has its terminal (None outside a pane), account, and tokens or the cause in `unknown`. The outer `unknown`
    is None only when the list is complete: an empty list with a cause is no machine without sessions.
    """
    if not os.path.isdir("/proc/self"):  # Without it no session can be matched to its pane.
        return {"sessions": [], "unknown": NOT_SUPPORTED}
    home, slots = os.path.expanduser("~/.claude"), os.path.expanduser("~/.local/state/claude-accounts")
    sessions, cause = [], None

    def names(folder):
        nonlocal cause
        try:
            return sorted(os.listdir(folder))
        except (FileNotFoundError, NotADirectoryError):
            return []
        except OSError:
            cause = "cannot be read"
            return []

    roots = [home, *(os.path.join(slots, name) for name in names(slots))]
    for folder in dict.fromkeys(os.path.realpath(os.path.join(root, "sessions")) for root in roots):
        for name in names(folder):
            record, problem = read_json(os.path.join(folder, name)) if name.endswith(".json") else (None, None)
            if record is None:
                cause = problem or cause
                continue
            pid, session = record.get("pid"), record.get("sessionId")
            if type(pid) is not int or not isinstance(session, str) or not NAME.fullmatch(session):
                cause = "wrong form"
                continue
            try:
                with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as file:
                    started = file.read().rpartition(")")[2].split()[19]
                if record.get("procStart") and str(record["procStart"]) != started:
                    continue  # Another process has this number now.
                with open(f"/proc/{pid}/environ", "rb") as file:
                    env = dict(word.split(b"=", 1) for word in file.read().split(b"\0")
                               if word.startswith((b"HC_TERMINAL_ID=", b"CLAUDE_CONFIG_DIR=")))
            except (FileNotFoundError, ProcessLookupError):
                continue  # It ended.
            except (OSError, IndexError):
                cause = "cannot be read"
                continue
            config = os.path.normpath(env.get(b"CLAUDE_CONFIG_DIR", b"").decode(errors="replace") or home)
            slot, terminal = os.path.basename(config), env.get(b"HC_TERMINAL_ID", b"").decode(errors="replace")
            account = "claude" if config == home else \
                f"claude{slot}" if os.path.dirname(config) == slots and re.fullmatch("[0-9]+", slot) else None
            files = {os.path.realpath(path) for root in {home, config}
                     for path in glob.glob(f"{glob.escape(root)}/projects/*/{session}.jsonl")}
            try:
                tokens, problem = context(max(files, key=os.path.getmtime)) if files else (None, "no file")
            except OSError:  # It went away since the search.
                tokens, problem = None, "cannot be read"
            sessions.append({"terminal": terminal if NAME.fullmatch(terminal) else None, "account": account,
                             "tokens": tokens, "unknown": problem})
    return {"sessions": sessions, "unknown": cause}


def sessions_form(found):
    """The answer of `local_sessions` on another machine."""
    need(isinstance(found["sessions"], list) and (found["unknown"] is None or CAUSE.fullmatch(found["unknown"])))
    rows = [{key: row[key] for key in ("terminal", "account", "tokens", "unknown")} for row in found["sessions"]]
    for row in rows:
        need(row["terminal"] is None or NAME.fullmatch(row["terminal"]))
        need(row["account"] is None or re.fullmatch("claude[0-9]*", row["account"]))
        need(CAUSE.fullmatch(row["unknown"]) if row["tokens"] is None
             else type(row["tokens"]) is int and row["tokens"] > 0 and row["unknown"] is None)
    return {"sessions": rows, "unknown": found["unknown"]}


def scans(seen, only=None, end=None):
    """What `local_sessions` gives on each machine of a look, or of `only`, also where no pane runs Claude Code."""
    found = {}
    for machine, state in seen["machines"].items():
        if only is not None and machine not in only:
            continue
        cause = state["unknown"]
        if machine == LOCAL:
            found[machine] = local_sessions()  # It needs no hc.
            continue
        if not cause:
            with open(os.path.abspath(__file__), encoding="utf-8") as file:
                program = file.read() + "\nprint(json.dumps(local_sessions()))\n"
            argv = ["hc", "exec", "--on", machine, "-i", "--", "python3", "-"]
            found[machine], cause = ask(sessions_form, argv, end, 90, program)
        if cause:
            found[machine] = {"sessions": [], "unknown": cause}
    return found


def sizes(seen, scanned, before=None, now=None):
    """One row for each session: pane (None outside a pane), machine, account, the reading `tokens` and `doubt`.

    `doubt` is that of `find` for the terminal: with one, `seen` can lack the pane. `scanned` is what `scans` gave.
    Each pane of `seen` has a row, with a cause when its size is not known. `before` maps panes to earlier readings.
    """
    now, before, rows = time.time() if now is None else now, before or {}, []
    for machine, found in scanned.items():
        panes = {address: pane for address, pane in seen["panes"].items() if pane["machine"] == machine}
        matched = set()
        for session in found["sessions"]:
            address = session["terminal"]
            if address is not None and machine != LOCAL:
                address = f"{machine}/{address}"
            place = find(seen, address=address) if address else {"panes": [], "doubt": {}}
            if not place["panes"] and not place["doubt"]:
                address = None
            matched.add(address)
            rows.append({"pane": address, "machine": machine, "account": session["account"], "doubt": place["doubt"],
                         "tokens": known(session["tokens"], now) if session["tokens"]
                         else unknown(session["unknown"], before.get(address))})
        for address, pane in panes.items():
            if address not in matched:
                cause = found["unknown"] or "no session" if pane["agent"] == "claude-code" else NOT_SUPPORTED
                rows.append({"pane": address, "machine": machine, "account": None,
                             "doubt": find(seen, address=address)["doubt"],
                             "tokens": unknown(cause, before.get(address))})
    return rows


def size_of(rows, address):
    """The reading of a pane. A second session in the same pane counts when it is larger."""
    found = [row["tokens"] for row in rows if row["pane"] == address]
    return max(found, key=lambda reading: reading["value"] or 0) if found else unknown("not found")


def disks(seen, now=None):
    """Free space at the home folder of each machine, in GB."""
    now, found = time.time() if now is None else now, {}
    for machine, state in seen["machines"].items():
        if state["unknown"]:
            found[machine] = unknown(state["unknown"])
        elif machine == LOCAL:
            try:
                found[machine] = known(shutil.disk_usage(os.path.expanduser("~")).free / 1e9, now)
            except OSError:
                found[machine] = unknown("cannot be read")
        else:
            text, cause = run(["hc", "exec", "--on", machine, "--", "df", "-Pk", "."])
            free = re.search(r"\s(\d+)\s+\d+%\s", (text or "").rstrip().rpartition("\n")[2] + " ")
            found[machine] = known(int(free[1]) * 1024 / 1e9, now) if free else unknown(cause or "wrong form")
    return found


# Quotas

def rest(used):
    """What is left of a percentage that was used, or None when it is none."""
    return 100 - used if number(used) and 0 <= used <= 100 else None


def usage_form(account, data):
    """The rows of `usage-N.json`: account, window, percent left, end, time and a cause."""
    rows = []
    for limit in data["limits"]:
        model = ((limit.get("scope") or {}).get("model") or {}).get("display_name")
        window = {"weekly_all": "7d", "session": "5h"}.get(limit["kind"]) or f"7d {clean(model or limit['kind'], 40)}"
        rows.append((account, window, rest(limit["percent"]), limit.get("resets_at"), data["at"], None))
    return rows


def limits_form(account, data):
    """The rows of `rate-limits-N.json`. A window that is not in the file is one that the account does not have."""
    return [(account, window, rest(data["limits"][key]["used_percentage"]), data["limits"][key].get("resets_at"), data["at"],
             None) for key, window in (("seven_day", "7d"), ("five_hour", "5h")) if data["limits"].get(key)]


def codex_file():
    """The name of the shared Codex reading and the key of its profile, by the rule of the herdr skill, or None. The status
    line writes one file for each profile, and only `profileKey` in it says for which."""
    try:
        spec = importlib.util.spec_from_file_location("_commandr_model_table", METERS)
        table = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(table)
        name, key = table.codex_cache_name(os.path.expanduser("~"))
    except (OSError, ImportError, SyntaxError, AttributeError):
        return None
    return (f"{name}.json", key) if name else ("codex-usage.json", None)  # Without a profile, no file has a known one.


def codex_form(_, data):
    """The rows of `codex-usage.json`. An account that is not "ok" shows an earlier reading, with a time of its own."""
    rows = []
    for one in data["snapshot"]["accounts"]:
        name, state = one["provider"], one["state"]
        need(NAME.fullmatch(name) and state in ("ok", "unknown", "error"))
        at = (data.get("goodAt") or {}).get(name) or (data["at"] if state == "ok" else None)
        rows += [(name, clean(window["label"], 40), window["remainingPercent"], window.get("resetsAt"), at,
                  "no reading" if window.get("unavailable") else None) for window in one["windows"]] \
            or [(name, None, None, None, None, "no reading")]
    return rows


def agy_form(_, data):
    """The rows of `antigravity-usage.json`."""
    return [("agy-" + re.sub(r"[^a-z0-9]+", "-", clean(group["name"], 40).lower()).strip("-"), clean(window["name"], 40),
             window["percent"], window.get("resetsAt"), data["at"], "no reading" if window.get("unavailable") else None)
            for group in [{"name": "Gemini", "windows": data["windows"]}, *(data.get("other") or [])]
            for window in group["windows"]]


def quotas(config, now=None):
    """What is left of each window of each account on this machine, in percent: account, name, window, left, resets_at.

    A program of the status line writes these files; nothing here asks a provider. The window is None when the reading
    names none. A reading is not known when it is older than `quotaAge` or when its window has ended since.
    """
    now, folder, found = time.time() if now is None else now, config["quotaFolder"], {}
    try:
        names, cause = sorted(os.listdir(folder)), None
    except OSError as error:
        names, cause = [], "no file" if isinstance(error, FileNotFoundError) else "cannot be read"
    codex, problems = codex_file(), []
    sources = [("antigravity-usage.json", "agy-gemini", agy_form)]
    if codex:
        sources.insert(0, (codex[0], "openai-codex", codex_form))
    else:
        problems.append(("openai-codex", "cannot be read"))
    for name in names:
        kind = re.fullmatch(r"(usage|rate-limits)(?:-(\d+))?\.json", name)
        if kind:
            sources.append((name, "claude" + (kind[2] or ""), usage_form if kind[1] == "usage" else limits_form))
    for name, account, form in sources:
        data, problem = read_json(os.path.join(folder, name))
        if form is codex_form and data is not None and (codex[1] is None or data.get("profileKey") != codex[1]):
            data, problem = None, "wrong form"  # It is that of another profile, or nobody knows of which one.
        try:
            rows = form(account, data) if data is not None else []
        except WRONG:
            rows, problem = [], "wrong form"
        if problem or data is not None and not rows:
            problems.append((account, problem or "no reading"))
        for account, window, left, resets, at, problem in rows:
            if window is None:
                problems.append((account, problem))
                continue
            at, resets = epoch(at), epoch(resets)
            if (account, window) in found and (at or 0) <= found[account, window][0]:
                continue
            problem = problem or ("no time" if at is None else None if number(left) and 0 <= left <= 100 else "wrong form")
            reading = unknown(problem) if problem else {**known(left, at), "read_at": iso(at, exact=True)}
            if not problem:
                problem = "time in the future" if at > now + 300 else "the window ended" if resets and resets <= now else \
                    "old" if now - at > config["quotaAge"] * 60 else None
                reading = unknown(problem, reading) if problem else reading
            found[account, window] = at or 0, reading, iso(resets, exact=True) if resets else None
    rows = [{"account": account, "window": window, "left": reading, "resets_at": resets}
            for (account, window), (_, reading, resets) in sorted(found.items())]
    have = {row["account"] for row in rows} | {account for account, _ in problems}
    problems += [(account, cause or "no file") for account in config["accounts"] if account not in have]
    if cause and not problems:
        problems.append((None, cause))
    rows += [{"account": account, "window": None, "left": unknown(problem), "resets_at": None}
             for account, problem in problems]
    return [{**row, "name": config["names"].get(row["account"])} for row in rows]


def short(value):
    """A number as text, only for display."""
    return f"{round(value, 2):g}"


def span(seconds):
    minutes = int(max(0, seconds) // 60)
    if minutes >= 1440:
        return f"{minutes // 1440} d {minutes % 1440 // 60} h"
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def new_window(old, new):
    """Whether the window of the first reading surely ended before the second one. Neither a rise nor another end shows it."""
    return bool(old["resets_at"] and epoch(old["resets_at"]) <= epoch(new["read_at"]))


def breaks(last, new):
    """Whether two samples in a row do not belong to one series: another window, a rise, an end that is not known or moved
    by more than an hour, or no time between them."""
    return bool(epoch(new["read_at"]) <= epoch(last["read_at"]) or not (last["resets_at"] and new["resets_at"])
                or new_window(last, new) or abs(epoch(new["resets_at"]) - epoch(last["resets_at"])) > 3600
                or new["left"] > last["left"])


def remember(samples, row, config):
    """The samples of one window that its pace needs, with this row of `quotas` as the last one.

    They begin at the newest one that is at least `paceOver` minutes older than the last. A new window, a rise, an end
    that is not known or is another one (by more than an hour), or two values for one time begin a new series.
    """
    samples = list(samples or [])
    if row["left"]["value"] is None:
        return samples
    new = {"left": row["left"]["value"], "resets_at": row["resets_at"], "read_at": row["left"]["read_at"]}
    if samples:
        last = samples[-1]
        passed = epoch(new["read_at"]) - epoch(last["read_at"])
        if passed < 0 or new == last:
            return samples
        if breaks(last, new):
            samples = []
    samples.append(new)
    enough = [index for index, one in enumerate(samples)
              if epoch(new["read_at"]) - epoch(one["read_at"]) >= config["paceOver"] * 60]
    return samples[enough[-1]:] if enough else samples


def pace(samples, row, now=None):
    """Percent for each hour: `use` is what was used between the samples, `lasts` what lasts until the window ends.

    `row` is the row of `quotas` that `remember` got last. Without a known reading in it there is no rate.
    """
    now, left, ends = time.time() if now is None else now, row["left"], epoch(row["resets_at"])
    found = {"use": None, "lasts": None, "over_minutes": None, "read_at": left["read_at"], "unknown": left["unknown"]}
    if left["unknown"]:
        return found
    if not ends or ends <= now:
        return {**found, "unknown": "the window ended" if ends else "no end of the window"}
    at = epoch(left["read_at"])
    found["lasts"] = left["value"] / ((ends - min(at, now)) / 3600)
    minutes = (at - epoch(samples[0]["read_at"])) / 60 if samples and samples[-1]["read_at"] == left["read_at"] else 0
    if minutes < 3:
        return {**found, "unknown": "too few readings"}
    return {**found, "use": (samples[0]["left"] - left["value"]) / (minutes / 60), "over_minutes": round(minutes)}
