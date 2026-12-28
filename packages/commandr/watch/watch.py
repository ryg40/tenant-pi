#!/usr/bin/env python3
"""Wait for the next event in the spaces of the Herdr app: `commandr watch`. It reads only, and asks no model."""
import argparse
from contextlib import contextmanager, suppress
import fcntl
import json
import os
import stat
import sys
import tempfile
import time

import readers
from readers import BadInput, LOCAL, epoch, iso, span

LOOK, SIZES, DISKS = 20, 180, 600  # seconds between two looks, readings of the sizes and quotas, and of the disks
NO_EVENT, BAD_INPUT = 124, 2


# State

@contextmanager
def locked(path, busy=None):
    """Keep a second program away from this path. `busy` is the message for it."""
    if os.path.islink(path):
        raise BadInput(f"{path}: the state file must not be a symbolic link")
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise BadInput(f"{path}.lock is not a regular file")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BadInput(busy or f"another watch uses {path}. Give this one its own file with --state") from None
        yield
    finally:
        os.close(fd)


def new_state():
    return {"v": 1, "kind": readers.STATE, "looked_at": None, "machines": [], "panes": {}, "spaces": {}, "questions": {}, "held": {},
            "steps": {}, "sizes": {}, "quotas": {}, "news": []}


def mark(info):
    """What tells one version of a file from another one."""
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def present(path):
    """The mark of what is at this path now, or None when nothing is there."""
    try:
        return mark(os.lstat(path))
    except FileNotFoundError:
        return None


def place(new, path, had):
    """Give the whole file `new` the name `path`. `had` is the mark of the last file there that this program read or wrote,
    or None. Another file there stays, and FileExistsError tells it."""
    found = present(path)
    if found is None:
        os.link(new, path)  # It never takes the place of a file, unlike a rename.
        os.unlink(new)
    elif found == had:
        os.replace(new, path)
    else:
        raise FileExistsError


def put(path, text, had):
    """Write a whole file with `place` and give its mark."""
    with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(path), encoding="utf-8", delete=False) as temp:
        try:
            temp.write(text)
            temp.flush()
            os.fsync(temp.fileno())  # Else a power loss can leave an empty file with this name.
            place(temp.name, path, had)
            return mark(os.fstat(temp.fileno()))
        finally:
            with suppress(FileNotFoundError):  # It has the name of the file now.
                os.unlink(temp.name)


def save(path, state, had):
    """Write the state of this watch with `put`."""
    try:
        return put(path, json.dumps(state, indent=1), had)
    except FileExistsError:
        raise BadInput(f"{path}: another program changed this file, so this watch leaves it alone. Move it away, "
                       "or give another file with --state") from None


def move(state, seconds):
    """The clock of this computer was set: move each time since when something is so by the same step."""
    for row in (*state["held"].values(), *state["questions"].values()):
        for name in ("since", "at"):
            if name in row:
                row[name] = iso(epoch(row[name]) + seconds)


# Events

class Step:
    """The events of one look. It changes `state`, which holds each time since when something is so."""

    def __init__(self, config, state, now):
        self.config, self.state, self.now, self.events = config, state, now, []
        self.seen, self.down = None, set()  # this look, and the machines that did not answer in it

    def held(self, name, true, seconds):
        """True one time, when something has been so for this long. With None, nobody knows: the time stands still."""
        table = self.state["held"]
        row = table.get(name)
        if true is None:
            if row:
                row.update(since=iso(epoch(row["since"]) + max(0, self.now - epoch(row["at"]))), at=iso(self.now))
            return False
        if not true:
            table.pop(name, None)
            return False
        row = table.setdefault(name, {"since": iso(self.now), "told": False})
        row.update(since=min(row["since"], iso(self.now)), at=iso(self.now))  # The clock can be set back between two runs.
        if row["told"] or self.now - epoch(row["since"]) < seconds:
            return False
        row["told"] = True
        return True

    def minutes(self, name):
        return self.config[name] * 60

    def look(self, seen, moving):
        config, state, panes = self.config, self.state, seen["panes"]
        self.seen = seen
        down = self.down = {name for name, reading in seen["machines"].items() if reading["unknown"]}
        for name, reading in seen["machines"].items():
            quiet = name in config["mayBeOff"] or name != LOCAL and LOCAL in down  # Without a list, one cause is enough.
            if self.held(f"machine {name}", None if quiet else name in down, self.minutes("unreadable")):
                self.events.append(f"{self.machine(name)} cannot be read for {config['unreadable']:g} minutes: "
                                   f"{reading['unknown']}")
        for address, pane in panes.items():
            state_of = None if pane["machine"] in down else pane["unknown"] is not None
            if self.held(f"pane {address}", state_of, self.minutes("unreadable")):
                self.events.append(f"{address} cannot be read for {config['unreadable']:g} minutes: {pane['unknown']}")
        self.coordinators(readers.spaces(seen, config), panes)
        self.questions(panes)
        for key in moving:
            mine, doubt = self.find(key)
            if self.held(f"absent {key}", False if mine else None if doubt else True, 60):
                self.events.append(f"--moving {key}: no such space{self.off(key)}")
            status = [panes[address]["status"] for address in mine]
            doubt = doubt or not all(status) or not mine
            if self.held(f"still {key}", False if "working" in status else None if doubt else True, self.minutes("still")):
                self.events.append(f"{self.space(key)}: no pane works for {config['still']:g} minutes")
        for name in list(state["held"]):  # What nobody looks at any longer has no time to keep.
            kind, _, thing = name.partition(" ")
            if kind in ("pane", "size") and thing not in panes or kind in ("absent", "still") and thing not in moving:
                del state["held"][name]
        for table in ("steps", "sizes"):
            state[table] = {address: value for address, value in state[table].items() if address in panes}
        state["panes"], state["looked_at"] = panes, seen["read_at"]
        # The machines with one complete look: each pane there was read. What comes later is new.
        part = down | {pane["machine"] for pane in panes.values() if pane["unknown"]}
        state["machines"] = sorted({*state["machines"], *(seen["machines"].keys() - part)})

    def find(self, key, role=None):
        """What `readers.find` says. A machine in `mayBeOff` can be off for days: it is a doubt only when a pane or the
        last coordinator of the space was seen there."""
        last = {readers.machine_of(one) for one in self.state["spaces"].get(key, {"coordinators": []})["coordinators"]}
        found = readers.find(self.seen, key, role, but=set(self.config["mayBeOff"]) - last)
        return found["panes"], found["doubt"]

    def off(self, key):
        """What an event of an absence did not wait for, as text."""
        doubt = readers.find(self.seen, key)["doubt"]
        return f" ({', '.join(doubt)} may be off and cannot be read)" if doubt else ""

    def coordinators(self, found, panes):
        spaces = self.state["spaces"]
        for key, space in found.items():
            lead = space["coordinators"]
            if not lead:
                continue
            had = spaces.get(key)
            spaces[key] = {"name": space["name"], "coordinators": lead}
            if had and had["coordinators"] == lead:
                continue
            line = f"{self.space(key)}: coordinator {', '.join(had['coordinators']) if had else 'none'} -> {', '.join(lead)}"
            self.state["news"].append(line)
            # What a machine has up to its first complete look was there before. A handoff is no event.
            if not had and any(panes[address]["machine"] in self.state["machines"] for address in lead):
                self.events.append(line)
        for key, had in list(spaces.items()):
            machines = {readers.machine_of(address) for address in had["coordinators"]}
            if not machines & {LOCAL, *self.config["machines"]}:
                del spaces[key]  # Its machine is no longer in the settings.
                continue
            there, doubt = self.find(key, "coordinator")
            if self.held(f"lost {key}", False if there else None if doubt else True, self.minutes("noCoordinator")):
                line = f"{self.space(key)}: coordinator {', '.join(had['coordinators'])} -> none for " \
                       f"{self.config['noCoordinator']:g} minutes"
                self.events.append(line + self.off(key))
                self.state["news"].append(line)
                del spaces[key], self.state["held"][f"lost {key}"]

    def questions(self, panes):
        """Only the time and the address of a question are kept, never its text."""
        table = self.state["questions"]
        for address in list(table):
            pane = panes.get(address)  # Without a status nobody knows whether the question is still open.
            if not pane or not pane["unknown"] and pane["status"] not in ("blocked", None):
                del table[address]
        for address, pane in panes.items():
            if pane["unknown"] or pane["status"] != "blocked":
                continue
            asked = pane["asked_at"]
            row = table.get(address)
            if row is None or asked and row["asked_at"] not in (asked, None):
                since = asked if asked and epoch(asked) <= self.now else iso(self.now)
                row = table[address] = {"asked_at": asked, "since": since, "told": False}
            age = self.now - epoch(row["since"])
            if not row["told"] and age >= self.minutes("question"):
                row["told"] = True
                self.events.append(f"{self.space(pane['space'])} {address} ({pane['role'] or 'no role'}): "
                                   f"question open for {span(age)}")

    def sizes(self, rows, panes):
        steps, first, step = self.state["steps"], self.config["size"], self.config["sizeStep"]
        for address, pane in panes.items():
            reading = readers.size_of(rows, address)
            self.state["sizes"][address] = reading
            if pane["role"] != "coordinator" or pane["space"] is None:
                continue
            tokens = reading["value"]
            skip = pane["unknown"] or reading["unknown"] == readers.NOT_SUPPORTED
            if self.held(f"size {address}", None if skip else tokens is None, self.minutes("noSize")):
                self.events.append(f"{self.space(pane['space'])} {address}: no size for {self.config['noSize']:g} minutes: "
                                   f"{reading['unknown']}")
            if tokens is None or pane["unknown"]:  # Its role is that of an earlier look.
                continue
            reached = int((tokens - first) // step) + 1 if tokens >= first else 0
            if reached > steps.get(address, 0):
                self.events.append(f"SIZE {self.space(pane['space'])} {address}: {tokens // 1000}k tokens")
            if reached:
                steps[address] = max(reached, steps.get(address, 0))
            else:
                steps.pop(address, None)

    def disks(self, found):
        for name, reading in found.items():
            free, quiet = reading["value"], name in self.config["mayBeOff"] or name in self.down
            if self.held(f"no-disk {name}", None if quiet else free is None, self.minutes("noDisk")):
                self.events.append(f"{self.machine(name)}: free disk space cannot be read for "
                                   f"{self.config['noDisk']:g} minutes: {reading['unknown']}")
            if self.held(f"disk {name}", None if free is None else free < self.config["diskGB"], 0):
                self.events.append(f"{self.machine(name)}: only {readers.short(free)} GB free at the home folder")

    def quotas(self, rows):
        table = self.state["quotas"]
        for row in rows:
            if row["window"] and row["left"]["value"] is not None:
                name = f"{row['account']} {row['window']}"
                table[name] = readers.remember(table.get(name), row, self.config)

    def machine(self, name):
        shown = self.config["names"].get(name)
        return f"machine {shown} [{name}]" if shown else f"machine {name}"

    def space(self, key):
        if key is None:
            return "a pane outside the spaces"
        name = self.config["names"].get(key) or (self.state["spaces"].get(key) or {}).get("name") \
            or next((pane["name"] for pane in self.state["panes"].values() if pane["space"] == key), None)
        return f"{name} [{key}]" if name else f"[{key}]"


def ago(reading, now):
    """The last known value of a reading with its age, or nothing."""
    last = reading.get("last")
    return f", last {last['value'] // 1000}k {span(now - epoch(last['read_at']))} ago" if last else ""


def report(step):
    """What the end of a watch prints."""
    state, now, events, panes = step.state, step.now, step.events, step.state["panes"]
    lines = [f"{iso(now)} " + ("EVENT" if events else "no event, the time is over"), *events]
    lines.append("coordinators since the last end: " + ("; ".join(state["news"]) or "no change"))
    asked = [f"{address} {span(now - epoch(row['since']))}"
             + (f" (last read {panes[address]['read_at']})" if panes[address]["unknown"] else "")
             + ("" if panes[address]["status"] else " (no status now)") for address, row in state["questions"].items()]
    lines.append("open questions: " + (", ".join(asked) or "none seen"))
    near = step.config["size"] - step.config["sizeStep"]
    sizes = {address: state["sizes"].get(address) or readers.unknown("no reading") for address in panes}
    large = sorted(((reading["value"], address, reading["read_at"]) for address, reading in sizes.items()
                    if reading["value"] is not None and reading["value"] >= near), reverse=True)
    lines.append(f"sizes from {near / 1000:g}k: " + (", ".join(
        f"{address} {tokens // 1000}k, read {span(now - epoch(at))} ago" for tokens, address, at in large) or "none seen"))
    dark = [f"{address}: {reading['unknown']}{ago(reading, now)}" for address, reading in sizes.items()
            if reading["unknown"] not in (None, readers.NOT_SUPPORTED)]
    if dark:
        lines.append(f"sizes not known: {'; '.join(dark)}")
    hidden = [f"{step.machine(name)}: {step.seen['machines'][name]['unknown']}, with "
              f"{sum(pane['machine'] == name for pane in panes.values())} panes as last seen" for name in sorted(step.down)]
    hidden += [f"{address}: {pane['unknown']}, " + (f"last read {pane['read_at']}" if pane["read_at"] else "never read")
               for address, pane in panes.items() if pane["unknown"] and pane["machine"] not in step.down]
    if hidden:
        lines.append(f"not read now: {'; '.join(hidden)}")
    lines += [f"note: {note}" for note in readers.notes(step.config, step.seen)]
    return "\n".join(readers.clean(line, 1000) for line in lines)


def ready(path):
    """The state at this path and the mark of its file. Anything else there stays, and the watch stops."""
    had = present(path)
    found, cause = readers.load_state(path)
    if cause or present(path) != had:
        why = {"cannot be read": cause, "wrong form": "is not a whole state file of this commandr"}
        raise BadInput(f"{path} {why.get(cause, 'changed during the read')}. Move it away, or give another file with --state")
    return found, had


def free_place(path, root):
    """Refuse a file of `--state` in a folder of this package or of its sources. Its lock beside it, such as
    `requests.json.lock`, would stop the other commands for ever. `abspath` removes `..` before a link is followed, as the
    programs in Node do with these settings."""
    env, home = os.environ.get, os.path.expanduser
    for folder in (root, env("COMMANDR_RECORD_ROOT"), env("PICOMMANDR_RECORD_ROOT"),
                   env("COMMANDR_REQUESTS_ROOT"), home("~/.local/state/herdr-app"),
                   os.path.join(env("XDG_CONFIG_HOME") or home("~/.config"), "herdr-skill"), home("~/.cache/heavy-jobs")):
        if folder and readers.in_folder(path, os.path.abspath(folder)):
            raise BadInput(f"{path}: this folder belongs to Commandr. Give --state a file in another folder")


def watch(config, path, moving=(), until=None, most=21600):
    found, had = ready(path)
    state = {**new_state(), **found}
    begin, next_sizes, next_disks, offset = readers.clock(), 0, 0, None
    while True:
        now, passed = time.time(), readers.clock()
        if offset is not None and abs(now - passed - offset) > 1:
            move(state, now - passed - offset)
        offset = now - passed
        step = Step(config, state, now)
        seen = readers.look(config, state["panes"], now)
        step.look(seen, moving)
        if passed >= next_sizes:
            next_sizes = passed + SIZES
            step.sizes(readers.sizes(seen, readers.scans(seen), state["sizes"], now), seen["panes"])
            step.quotas(readers.quotas(config, now))
        if passed >= next_disks:
            next_disks = passed + DISKS
            step.disks(readers.disks(seen, now))
        if until and now >= until:
            step.events.append(f"time mark {iso(until)}")
        over = step.events or readers.clock() - begin >= most
        if over:
            # Print first: when nobody can read it, the state stays and the next watch tells it again.
            print(report(step), flush=True)
            state["news"] = []
        had = save(path, state, had)
        if over:
            return 0 if step.events else NO_EVENT
        time.sleep(min(LOOK, max(1, begin + most - readers.clock())))


def moment(text):
    found = epoch(text)
    if found is None:
        raise argparse.ArgumentTypeError("write the full date and the zone, for example 2026-01-31T23:30Z")
    return found


def key(text):
    if not readers.NAME.fullmatch(text):
        raise argparse.ArgumentTypeError("a space is named by its key; `commandr fleet` shows it")
    return text


def positive(text):
    value = float(text)
    if not (readers.number(value) and value > 0):
        raise argparse.ArgumentTypeError("a number above 0")
    return value


def guarded(prog, main):
    """Run a command and give its exit code."""
    try:
        return main()
    except (BadInput, OSError) as error:
        print(f"{prog}: {readers.clean(error, 400)}", file=sys.stderr)
        return BAD_INPUT if isinstance(error, BadInput) else 1
    except KeyboardInterrupt:
        return 130


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="commandr watch", description="Wait for the next event in the spaces of the Herdr app, print it and end.",
        epilog="Exit codes: 0 after an event; 124 without one when the time is over; 2 for bad input; 1 for an error.")
    parser.add_argument("--state", metavar="FILE", help="the state file (default: watch.json in the state folder)")
    parser.add_argument("--moving", metavar="KEY", type=key, action="append", default=[],
                        help="the key of a space that must not stand still; repeat it for more spaces")
    parser.add_argument("--until", metavar="TIME", type=moment, help="also end at this time, such as 2026-01-31T23:30Z")
    parser.add_argument("--max", metavar="SECONDS", type=positive, default=21600, help="end after this time (default: 21600)")
    args = parser.parse_args(argv)

    def start():
        config = readers.settings(only_settings=bool(args.state))
        path = os.path.abspath(os.path.expanduser(args.state or config["state"]))
        if not args.state:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        path = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
        if args.state:
            free_place(path, os.path.dirname(config["state"]))
        ready(path)  # before the lock file is made
        with locked(path):
            return watch(config, path, args.moving, args.until, args.max)

    return guarded("commandr watch", start)


if __name__ == "__main__":
    sys.exit(main())
