"""Attempt records are observations only. New transfers need a matching commit marker and journal row."""
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import socket
import tempfile
import uuid

import _common

ID = re.compile("[0-9a-f]{32}")
OUTCOMES = ("delivered", "unknown", "failed")
BAD_DATA = (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, RuntimeError)


def sync_dir(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def attempt_path(file, key):
    return Path(file).parent / "handoff-attempts" / (key + ".json")


def index_path(key):
    return Path(_common.STATE_DIR) / "handoff-attempts" / key


class AttemptError(OSError):
    """An attempt record or its index could not be saved."""


def attempt_write(write):
    @functools.wraps(write)
    def checked(*args, **kwargs):
        try:
            return write(*args, **kwargs)
        except OSError as exc:
            raise AttemptError(str(exc)) from exc
    return checked


@attempt_write
def begin(file, backend, space, me, old, harness, sid, started):
    key = uuid.uuid4().hex
    path = attempt_path(file, key)
    index = index_path(key)
    for folder in (path.parent, index.parent):
        _common.private_dir(folder)
        sync_dir(folder.parent)
    data = dict(attempt=key, handoff_file=file, backend=backend, space=space, started=started,
                old=dict(pane=me, created_ms=old.get("created_ms"), pid=old.get("pid")),
                harness=harness, sid=sid, requires_commit=True)
    data["old"]["app"] = (old.get("status") or {}).get("app") if backend == "core" else old.get("agent")
    if backend == "core":
        data["socket"] = core_socket()
    save(data, "pending")
    index.symlink_to(path)
    sync_dir(index.parent)
    return data


@attempt_write
def save(data, phase, **facts):
    path = attempt_path(data["handoff_file"], data["attempt"])
    updated = dict(data, phase=phase, **facts)
    publish(path, updated)
    data.update(updated)


def publish(path, value, *, verify=None):
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(json.dumps(value).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
        if verify:
            verify()
        os.replace(tmp.name, path)
        sync_dir(path.parent)
    except BaseException:
        Path(tmp.name).unlink(missing_ok=True)
        raise


def marker_path(data):
    return attempt_path(data["handoff_file"], data["attempt"]).with_suffix(".commit")


def marker(data, line):
    return dict(attempt=data["attempt"], old=data["old"], candidate=data["candidate"],
                sha256=hashlib.sha256(line).hexdigest())


def commitment(data, line):
    """A missing marker is different from a marker we cannot verify. Legacy rows committed by append."""
    if "requires_commit" not in data:
        return "committed" if line else "not committed"
    try:
        saved = json.loads(marker_path(data).read_bytes())
        if data["requires_commit"] is True and line and saved == marker(data, line):
            return "committed"
    except FileNotFoundError:
        return "not committed"
    except BAD_DATA:
        pass
    return "unknown"


def read_attempt(file, key):
    if not ID.fullmatch(key) or not os.path.isabs(file):
        raise ValueError
    data = json.loads(attempt_path(file, key).read_bytes())
    if data["attempt"] != key or data["handoff_file"] != file or data["requires_commit"] is not True:
        raise ValueError
    return data


def committed_edge(path, row, line):
    """The journal can contain different handoff files in one folder. Verify each marked edge separately."""
    try:
        if "requires_commit" not in row:
            # Older rows may name an attempt. A modern attempt must never fall back to the older rule.
            if not ID.fullmatch(row["attempt"]):
                return True
            try:
                saved = json.loads(attempt_path(path, row["attempt"]).read_bytes())
            except FileNotFoundError:
                return True
            return "requires_commit" not in saved
        if Path(path).parent != Path(row["handoff_file"]).parent:
            return False
        data = read_attempt(row["handoff_file"], row["attempt"])
        return (row["requires_commit"] is True
                and row["old_pane_id"] == data["old"]["pane"] and row["new_pane_id"] == data["candidate"]["pane"]
                and row["new_name"] == data["candidate"]["name"] and commitment(data, line) == "committed")
    except BAD_DATA:
        return False


def authorization(pane, record, core, live=None):
    """Only a verified commit grants authority. A missing marker after commitment is not a pending launch."""
    try:
        data = read_attempt(record["handoff_file"], record["handoff_attempt"])
        if (data["backend"] != ("core" if core else "herdr1") or record["harness"] != data["harness"]
                or not belongs(record, data["old"]["pane"], data["space"], pane, record["name"], data["started"])):
            return "unverified"
        _, outcome, commit = journal(data)
        if (commit == "not committed" and not outcome
                and data["phase"] in ("launch", "candidate", "accepted", "retired", "excluding", "excluded")):
            return "pending"
        new = data["candidate"]
        if (commit != "committed" or new["pane"] != pane or new["name"] != record["name"]
                or new["created"] != record["created_at_epoch"]):
            return "unverified"
        if core:
            target = live if live is not None else observe(data, pane)
            if not new["pid"] or not new["created_ms"] or candidate(data, pane, new["name"], target) != new:
                return "unverified"
        return "authorized"
    except BAD_DATA:
        return "unverified"


def belongs(record, me, space, pane, name, started):
    expected = dict(pane_id=pane, owner_pane_id=me, workspace_id=space, name=name, role="coordinator", session="primary")
    return (pane and pane != me and name and space and isinstance(record, dict) and not record.get("self")
            and all(record.get(k) == v for k, v in expected.items())
            and isinstance(record.get("created_at_epoch"), (int, float)) and record["created_at_epoch"] >= started)


def launch_record(data):
    """A kill can precede spawn.py's result. Only consider a unique, fresh record for this handoff."""
    hits = []
    for path in Path(_common.record_path("")).parent.glob("*.json"):
        try:
            record = json.loads(path.read_bytes())
            if (record.get("handoff_attempt") == (data["attempt"] if data.get("requires_commit") else None)
                    and record.get("handoff_file") == data["handoff_file"] and record.get("harness") == data["harness"]
                    and belongs(record, data["old"]["pane"], data["space"], record["pane_id"], record["name"],
                                data["started"])):
                hits.append(record)
        except BAD_DATA:
            continue
    if not hits:
        return None
    # A later retry can have the same parent, file, space and harness. Never borrow its pane.
    file = data["handoff_file"]
    try:
        for path in attempt_path(file, "").parent.iterdir():
            if path.suffix != ".json":
                continue
            other = json.loads(path.read_bytes())
            if (other["handoff_file"] == file and other["attempt"] != data["attempt"]
                    and other["started"] >= data["started"]):
                hits = [hit for hit in hits if hit["created_at_epoch"] < other["started"]]
    except BAD_DATA:
        return None  # We cannot establish the end of this launch window.
    return hits[0] if len(hits) == 1 else None


def candidate(data, pane, name, target, *, committed=False):
    record = _common.read_record(pane)
    me, space = data["old"]["pane"], data["space"]
    if (not belongs(record, me, space, pane, name, data["started"])
            or (data.get("requires_commit") and (not committed or "handoff_attempt" in record)
                and record.get("handoff_attempt") != data["attempt"])
            or record.get("handoff_file") != data["handoff_file"] or record.get("harness") != data["harness"]):
        return None
    if data["backend"] == "core":
        if data.get("requires_commit") and target:
            labels = target.get("labels") or {}
            if (labels.get("skill.handoff", data["attempt"]) != data["attempt"]
                    or type(target.get("pid")) is not int or target["pid"] <= 0 or not target.get("created_ms")):
                return None
        if (not target or target.get("state") != "live" or target.get("address") != pane or target.get("parent") != me
                or target.get("name") != name or (target.get("labels") or {}).get("herdr.space") != space
                or (target.get("labels") or {}).get("skill.role") != "coordinator" or _common.core_record(target) != record):
            return None
    elif not target or target.get("pane_id") != pane or target.get("workspace_id") != space:
        return None
    return dict(pane=pane, name=name, created=record["created_at_epoch"], created_ms=target.get("created_ms"),
                pid=target.get("pid"))


def core_socket():
    return os.environ.get("HC_SOCKET") or os.environ.get("HC_TERMINAL_SOCKET")


def observe(data, pane):
    """Return the live pane, None for confirmed absence. Errors must never imply absence."""
    if data["backend"] == "core":
        # hc auto-starts a missing core. Even terminal.list can prune. Use a local, caller-free get.
        path = data.get("socket")
        if (not path or not re.fullmatch("t[0-9a-z]+", pane)
                or any(os.environ.get(key) not in (None, "", path) for key in ("HC_SOCKET", "HC_TERMINAL_SOCKET"))):
            raise ValueError
        request = dict(jsonrpc="2.0", id=1, method="terminal.get", params=dict(terminal=pane))
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(10)
            conn.connect(path)
            conn.sendall(json.dumps(request).encode() + b"\n")
            with conn.makefile("rb") as stream:
                reply = json.loads(stream.readline(4 << 20))
        if reply["id"] != 1:
            raise ValueError
        if "error" in reply:
            if reply["error"]["data"]["kind"] == "not_found":
                return None
            raise ValueError
        target = reply["result"]
        if target["address"] != pane or target["state"] not in ("live", "finished"):
            raise ValueError
        return target if target["state"] == "live" else None
    code, result, _ = _common._run_json(["herdr", "pane", "get", pane], 10)
    if _common.error_code(result) == "pane_not_found":
        return None
    if code or result["result"]["pane"]["pane_id"] != pane:
        raise ValueError
    return result["result"]["pane"]


def herdr_agent(pane):
    code, result, _ = _common._run_json(["herdr", "agent", "get", pane], 10)
    if code or result["result"]["agent"]["pane_id"] != pane:
        raise ValueError
    return result["result"]["agent"]


def old_state(data, acceptance):
    old = data["old"]
    pane = old["pane"]
    target = observe(data, pane)
    if target is None:
        return "absent"
    record = _common.read_record(pane)
    if data["backend"] == "core":
        if (not old["pid"] or not old["created_ms"] or old["pid"] != target["pid"]
                or old["created_ms"] != target["created_ms"] or target["labels"]["herdr.space"] != data["space"]):
            return "unknown"
        if "app" in old and (target.get("status") or {}).get("app") != old["app"]:
            return "unknown"
        if _common.is_retired(target):
            return "retired"
        if target["labels"]["skill.role"] != "coordinator" or _common.core_record(target) != record:
            return "unknown"
    else:
        info = herdr_agent(pane)
        if (target["workspace_id"] != data["space"] or not old["pid"] or info["pid"] != old["pid"]
                or ("app" in old and info.get("agent") != old["app"])):
            return "unknown"
        if not record:
            try:
                os.lstat(_common.record_path(pane))
            except FileNotFoundError:
                if acceptance == "recorded":
                    return "retired"
                if data.get("last_phase", data["phase"]) in ("excluding", "excluded"):
                    return "record missing"
    if (record and record["pane_id"] == pane and record["role"] == "coordinator"
            and record["workspace_id"] == data["space"]):
        return "coordinator"
    return "unknown"


def journal(data):
    accepted, outcome, acceptance_line = "missing", None, None
    path = Path(data["handoff_file"]).with_name("handoffs.jsonl")
    try:
        with path.open("rb") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # A torn line must not hide a later attempt's acceptance.
                if not isinstance(row, dict) or row.get("attempt") != data["attempt"]:
                    continue
                new = data.get("candidate") or {}
                if (row["old_pane_id"] != data["old"]["pane"] or row["handoff_file"] != data["handoff_file"]
                        or row["new_pane_id"] != new.get("pane") or row["new_name"] != new.get("name") or outcome):
                    raise ValueError
                if row["status"] == "recorded" and accepted == "missing" and new:
                    if row.get("requires_commit") != data.get("requires_commit"):
                        raise ValueError
                    accepted, acceptance_line = "recorded", line
                elif row["status"] in OUTCOMES:
                    outcome = row["status"]
                else:
                    raise ValueError
    except FileNotFoundError:
        pass
    except BAD_DATA:
        # Loss of a later outcome cannot revoke a verified transfer.
        if acceptance_line and data.get("requires_commit") and commitment(data, acceptance_line) == "committed":
            return accepted, None, "committed"
        return "unknown", None, "unknown"
    return accepted, outcome, commitment(data, acceptance_line)


def delivery(data, new, target):
    pin = data.get("pin")
    if not pin:
        return "no transcript"
    import ask
    file, raw, growing = ask.handoff_snapshot(pin[0])
    if not file:
        return "no transcript"
    if growing or not data.get("work_digest") or not target:
        return "unconfirmed"
    core = data["backend"] == "core"
    sender, harness = data["old"]["pane"], data["harness"]
    if not core:
        target = herdr_agent(new["pane"])
    receiver, _, path = ask.receiver_identity(core, target, sender, data["space"], new["pane"], harness, data["sid"], pin[0])
    if path != pin[0] or ask.handoff_binding(receiver, file, raw[:pin[1]]) != pin:
        return "unconfirmed"
    digest = bytes.fromhex(data["work_digest"])
    received, _ = ask.handoff_turn(raw, pin[1], harness, digest, sender if core else None, True, receiver["sid"])
    return "proven" if received else "unconfirmed"


def report(data):
    acceptance, outcome, commit = journal(data)
    old = data["old"]["pane"]
    result = dict(attempt=data["attempt"], phase=data["phase"], acceptance=acceptance, commitment=commit, outcome=outcome,
                  old_pane=old, old_state="unknown", candidate=None, candidate_state="unknown", delivery="unconfirmed",
                  next="Inspect both panes and the journal. Do not send input or close a pane.")
    if data["phase"] == "done":
        result.update(last_phase=data["last_phase"], local_outcome=data["outcome"])
    try:
        result["old_state"] = old_state(data, acceptance if commit == "committed" else None)
    except BAD_DATA:
        pass
    new = data.get("candidate")
    target = None
    try:
        if not new and data.get("last_phase", data["phase"]) == "launch":
            record = launch_record(data)
            if record:
                new = dict(pane=record["pane_id"], name=record["name"])
        if new:
            result.update(candidate=new["pane"], name=new["name"])
            live = observe(data, new["pane"])
            if live is None:
                result["candidate_state"] = "absent"
            else:
                match = candidate(data, new["pane"], new["name"], live, committed=commit == "committed")
                if match and (not data.get("candidate") or match == new):
                    target = live
                    result["candidate_state"] = "present"
    except BAD_DATA:
        pass
    try:
        result["delivery"] = delivery(data, new, target)
    except BAD_DATA:
        pass
    proven = result["delivery"] == "proven"
    if commit != "committed":
        result["next"] = "Check commitment and rollback before assigning work. " + result["next"]
    elif data.get("kept"):
        if proven:
            result["next"] = "Inspect the protected jobs and the watchdog. Never repeat the send."
        else:
            result["next"] += " Leave the protected jobs running."
    elif proven and result["old_state"] == "retired":
        command = "hc kill" if data["backend"] == "core" else "herdr pane close"
        result["next"] = (f"Check jobs, unanswered questions and identity before manual close with "
                          f"{command} {shlex.quote(old)}. Never repeat the send.")
    elif result["old_state"] == "absent":
        result["next"] = "Inspect the successor. Never repeat the send."
    elif not proven:
        result["next"] = "Only the successor owns the work. " + result["next"]
    return result


def reconcile(option, value):
    """Read one indexed attempt, or all attempts for a file, including completed uncertain sends."""
    if option == "--attempt" and ID.fullmatch(value):
        paths = [index_path(value).resolve(strict=True)]
    elif option == "--file":
        value = os.path.realpath(value)
        paths = sorted(attempt_path(value, "").parent.glob("*.json"))
    else:
        raise ValueError
    found = False
    for path in paths:
        data = json.loads(path.read_bytes())
        key, file = data["attempt"], data["handoff_file"]
        if (not ID.fullmatch(key) or path != attempt_path(file, key) or data["backend"] not in ("core", "herdr1")
                or (option == "--attempt" and key != value)):
            raise ValueError
        if option == "--file" and file != value:
            continue
        print(json.dumps(report(data)))
        found = True
    if not found:
        raise ValueError
