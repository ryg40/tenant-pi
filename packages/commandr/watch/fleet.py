#!/usr/bin/env python3
"""The sizes of the sessions and what is left of each account: `commandr fleet`. It reads only, and asks no model."""
import argparse
import json
import sys
import time

import readers
from readers import epoch, iso, short, span
from watch import guarded, NO_EVENT, positive

REACHED, NOTHING, NO_READING, RESET = 0, 3, 4, 5


def gather(config, now=None, end=None, disks=True):
    """All that `fleet` shows. `end` is that of `readers.ask`."""
    now = time.time() if now is None else now
    state, cause = readers.load_state(config["state"], now)  # the last looks and the quota samples of `commandr watch`
    looked = state.get("looked_at")
    seen = readers.look(config, state.get("panes"), now, end=end)
    rows = readers.quotas(config, now)
    samples = state.get("quotas") or {}
    for row in rows:
        name = f"{row['account']} {row['window']}"
        series = readers.remember(samples.get(name), row, config)
        row["pace"] = readers.pace(series, row, now) if row["window"] else None
    notes, scanned = readers.notes(config, seen), readers.scans(seen, end=end)
    if cause:
        notes.append(f"no last looks and no quota samples: {config['state']}: {cause}")
    return {"v": 1, **seen, "watch": readers.known(looked, now) if looked else readers.unknown(cause or ("no time" if state else "no file")),
            "spaces": readers.spaces(seen, config),
            "scans": {machine: found["unknown"] for machine, found in scanned.items()},  # None: the list is complete
            "sizes": readers.sizes(seen, scanned, state.get("sizes"), now), "disks": readers.disks(seen, now) if disks else {},
            "quotas": rows, "notes": [readers.clean(note, 300) for note in notes]}


def shown(reading, form, now):
    """A reading as text: the value, or a question mark, the last value with its age, and the cause."""
    if reading["value"] is not None:
        return form(reading["value"]), ""
    last = reading.get("last")
    return "?", (f"last {form(last['value'])}, {span(now - epoch(last['read_at']))} ago; " if last else "") + reading["unknown"]


def moment(time_text):
    """A time without its fraction, only for display."""
    return time_text and iso(epoch(time_text))


def named(space):
    return f"{space['name']} [{space['key']}]" if space["name"] else f"[{space['key']}]"


def causes(doubt, names):
    return ", ".join(f"{names.get(name, name)}: {cause}" for name, cause in doubt.items())


def text(found, config, now):
    names, spaces, panes = config["names"], found["spaces"], found["panes"]
    lines = [f"{found['read_at']}", "", f"{'TOKENS':>8}  {'PANE':<20}{'ACCOUNT':<14}{'STATUS':<9}SPACE [KEY] / ROLE"]
    for row in sorted(found["sizes"], key=lambda row: -(row["tokens"]["value"] or 0)):
        pane = panes.get(row["pane"]) or {"read_at": None, "unknown": row["pane"]}
        size, why = shown(row["tokens"], lambda tokens: f"{tokens // 1000}k", now)
        space = spaces.get(pane.get("space"))
        place = named(space) if space else "no space" if pane["read_at"] or not row["pane"] else "space unknown"
        status = "?" if pane["unknown"] else pane.get("status") or "-"
        lines.append(f"{size:>8}  {row['pane'] or 'no pane on ' + row['machine']:<20}"
                     f"{names.get(row['account']) or row['account'] or '-':<14}{status:<9}"
                     f"{place} / {pane.get('role') or '-'}"
                     + (" as last read" if pane["unknown"] and pane["read_at"] else "") + (f"  ({why})" if why else ""))
    lines += [f"{'?':>8}  sessions of {names.get(machine, machine)}: {cause}, so some can be missing here"
              for machine, cause in found["scans"].items() if cause]
    lines += ["", "SPACES"]
    for space in spaces.values():
        lead = [address + (" as last read" if panes[address]["unknown"] else "") for address in space["coordinators"]]
        count = sum(not panes[address]["unknown"] for address in space["panes"])
        lines.append(f"  {named(space)}: coordinator {', '.join(lead) or ('not certain' if space['doubt'] else 'none')}, "
                     + (f"at least {count} panes  (not read: {causes(space['doubt'], names)})" if space["doubt"]
                        else f"{count} panes"))
    hidden = [f"  {address} cannot be read: {pane['unknown']}, "
              + (f"last read {pane['read_at']}" if pane["read_at"] else "never read, so its space is unknown")
              for address, pane in panes.items() if pane["unknown"]]
    hidden += [f"  machine {names.get(name, name)}: {reading['unknown']}, so spaces and panes can be missing here"
               for name, reading in found["machines"].items() if reading["unknown"]]
    lines += hidden if hidden or spaces else ["  none"]
    lines += ["", f"{'FREE':>8}  MACHINE"]
    for name, reading in found["disks"].items():
        free, why = shown(reading, lambda size: f"{short(size)} GB", now)
        lines.append(f"{free:>8}  {names.get(name, name)}" + (f"  ({why})" if why else ""))
    lines += ["", f"{'LEFT':>8}  {'ACCOUNT':<28}{'WINDOW':<12}{'ENDS (UTC)':<22}{'USE/H':<8}{'LASTS/H':<9}READ"]
    for row in found["quotas"]:
        left, why = shown(row["left"], lambda percent: f"{short(percent)}%", now)
        rate = row["pace"] or {"use": None, "lasts": None, "unknown": None}
        if rate["unknown"] and not why:
            why = f"{span(now - epoch(row['left']['read_at']))} ago; pace: {rate['unknown']}"
        use, lasts = (f"{short(rate[key])}%" if rate[key] is not None else "?" for key in ("use", "lasts"))
        lines.append(f"{left:>8}  {row['name'] or row['account'] or '-':<28}{row['window'] or '?':<12}"
                     f"{moment(row['resets_at']) or '?':<22}{use:<8}{lasts:<9}"
                     + (why or f"{span(now - epoch(row['left']['read_at']))} ago"))
    if not found["quotas"]:
        lines.append(f"no reading in {config['quotaFolder']}")
    lines += ["", *(f"note: {note}" for note in found["notes"])]
    return "\n".join(lines)


def wait_size(config, target, limit, most):
    """Wait until a pane, or a coordinator of a space, has this many tokens. A coordinator can be on each machine, so for
    a space each look asks all panes, and only the sessions of its own machines are read."""
    state, _ = readers.load_state(config["state"], time.time())
    panes, end, absent, blind = state.get("panes"), readers.clock() + most, 0, 0
    while readers.clock() < end:
        now = time.time()
        seen = readers.look(config, panes, now, target, end)
        panes = seen["panes"]
        asked = readers.find(seen, address=target)
        if not asked["panes"] and "/" not in target:
            asked = readers.find(seen, target, "coordinator")
        mine, doubt = asked["panes"], asked["doubt"]
        homes = {readers.machine_of(address) for address in mine}
        rows = readers.sizes(seen, readers.scans(seen, homes, end), None, now)
        if readers.clock() >= end:
            break
        found = {address: readers.size_of(rows, address) for address in mine}
        tops = [reading["value"] for reading in found.values() if reading["value"] is not None]
        for address, reading in found.items():
            if reading["value"] is not None and reading["value"] >= limit:
                print(f"{iso(now)} {address}: {reading['value']} tokens, the limit was {limit:g}")
                return REACHED
        absent = absent + 1 if not mine and not doubt else 0
        blind = blind + 1 if not tops and (mine or doubt) else 0
        if absent >= 5:
            print(f"{target}: no such live pane, and no coordinator in a space with this key")
            return NOTHING
        if blind >= 5:
            cause = next((one["unknown"] for one in found.values()), None) or causes(doubt, config["names"])
            print(f"{target}: no reading five times: {cause}")
            return NO_READING
        time.sleep(min(20 if tops and max(tops) >= limit * 0.9 else 60, max(0, end - readers.clock())))
    print(f"{target}: the time is over")
    return NO_EVENT


def wait_quota(config, account, window, floor, most):
    """Wait until an account has at most this many percent left in a window."""
    state, _ = readers.load_state(config["state"], time.time())
    samples = (state.get("quotas") or {}).get(f"{account} {window}") or []
    end, misses, before = readers.clock() + most, 0, None
    while readers.clock() < end:
        now = time.time()
        row = next((one for one in readers.quotas(config, now) if (one["account"], one["window"]) == (account, window)), None)
        left = row["left"] if row else readers.unknown("no reading")
        if left["value"] is not None:
            new = {"left": left["value"], "resets_at": row["resets_at"], "read_at": left["read_at"]}
            if before and readers.new_window(before, new):
                print(f"{iso(now)} {account}: a new window began, {short(new['left'])}% left")
                return RESET
            samples = readers.remember(samples, row, config)
            if not before or new["left"] != before["left"]:
                rate = readers.pace(samples, row, now)
                print(f"{iso(now)} {account} {window}: {short(new['left'])}% left, read {iso(epoch(new['read_at']))}, ends "
                      f"{moment(new['resets_at']) or 'at an unknown time'}"
                      + (f"; use {short(rate['use'])}% per hour" if rate["use"] is not None else "")
                      + (f"; {short(rate['lasts'])}% per hour lasts" if rate["lasts"] is not None else ""), flush=True)
            before, misses = new, 0
            if new["left"] <= floor:
                print(f"{account}: {floor:g}% reached")
                return REACHED
        elif before and before["resets_at"] and epoch(before["resets_at"]) <= now:
            print(f"{iso(now)} {account}: the window ended at {moment(before['resets_at'])}")
            return RESET
        else:
            misses += 1
            if misses >= 3:
                print(f"{account} {window}: no reading three times: {left['unknown']}")
                return NO_READING
        time.sleep(min(60, max(0, end - readers.clock())))
    print(f"{account} {window}: the time is over")
    return NO_EVENT


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="commandr fleet", description="Show the sizes of the live sessions and what is left of each account, or wait.",
        epilog="Exit codes of a wait: 0 reached; 3 no such pane or space; 4 no reading; 5 a new window; 124 time over; "
               "2 for bad input; 1 for an error.")
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    actions = parser.add_subparsers(dest="action")
    size = actions.add_parser("wait-size", help="wait until a session has a number of tokens")
    size.add_argument("target", help="the address of a pane, or the key of a space for its coordinator")
    size.add_argument("--at", type=positive, required=True, metavar="TOKENS")
    quota = actions.add_parser("wait-quota", help="wait until an account has little left")
    quota.add_argument("account", help="the account as `commandr fleet --json` names it")
    quota.add_argument("--at", type=float, required=True, metavar="PERCENT", help="the percentage that is left")
    quota.add_argument("--window", default="7d", help="default: 7d")
    for wait in (size, quota):
        wait.add_argument("--max", type=positive, default=21600, metavar="SECONDS", help="default: 21600")
    args = parser.parse_args(argv)

    def start():
        config = readers.settings()
        if args.action == "wait-size":
            return wait_size(config, args.target, args.at, args.max)
        if args.action == "wait-quota":
            return wait_quota(config, args.account, args.window, args.at, args.max)
        now = time.time()
        found = gather(config, now)
        print(json.dumps(found, indent=1) if args.json else text(found, config, now))
        return 0

    return guarded("commandr fleet", start)


if __name__ == "__main__":
    sys.exit(main())
