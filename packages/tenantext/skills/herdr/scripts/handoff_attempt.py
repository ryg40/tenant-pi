"""Attempt records are observations only. New transfers need a matching commit marker and journal row."""
import functools
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import socket
import tempfile
import time
import uuid

import _common
import handoff_text

ID = re.compile("[0-9a-f]{32}")
OUTCOMES = ("delivered", "unknown", "failed")
ALERT_SECONDS = _common.LEDGER_KEEP_SECONDS  # a cleanup alert of --collect ends with the age of the task ledger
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


def journal_path(file):
    """The handoff journal: handoffs.jsonl in the folder of the handoff file `file`."""
    return Path(os.path.dirname(file)) / "handoffs.jsonl"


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
def begin(file, backend, space, me, old, harness, sid, started, key=None):
    key = key or uuid.uuid4().hex
    path = attempt_path(file, key)
    index = index_path(key)
    for folder in (path.parent, index.parent):
        _common.private_dir(folder)
        sync_dir(folder.parent)
    data = dict(attempt=key, handoff_file=file, backend=backend, space=space, started=started,
                old=dict(pane=me, created_ms=old.get("created_ms"), pid=old.get("pid")),
                harness=harness, sid=sid, requires_commit=True,
                driver=_common.this_process())  # --reconcile names a manual step only after this process ended
    data["old"]["app"] = (old.get("status") or {}).get("app") if backend == "core" else old.get("agent")
    if backend == "core":
        data["socket"] = core_socket()
        data["goal"] = "pending"  # the result of the goal carry after the commit (goal_note)
    else:
        data["old"].update(tab=old.get("tab"), label=old.get("label"), start=old.get("start"))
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


def withdraw(data):
    """Take back a commitment on Herdr 1 while the work prompt was never typed. The marker alone commits, so its removal
    ends each right of the candidate. False without proof that it is gone, also after a failed lookup: the transfer
    stands."""
    path = marker_path(data)
    try:
        path.unlink(missing_ok=True)
        sync_dir(path.parent)
    except OSError:
        pass
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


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
    """Only a verified commit grants authority. A missing marker after commitment is not a pending launch.

    Herdr 1 gives no generation with the pane, so until the delivery is recorded only the process that accepted has the
    authority. After it, the agent of the pane can start again. A receipt of the older form (legacy) gives none."""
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
        elif legacy(data) or (outcome != "delivered" and not accepted(data, pane)):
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


def has_generation(terminal):
    """Neither the pane address nor the time of a local record identifies a live terminal."""
    pid, created = terminal.get("pid"), terminal.get("created_ms")
    return (type(pid) is int and pid > 0 and type(created) in (int, float) and created > 0
            and math.isfinite(created))


def adoption_generations(data):
    # Herdr 1 records the predecessor's agent, not a verifiable pair of terminal generations.
    return data["backend"] == "core" and has_generation(data["old"]) and has_generation(data["candidate"])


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
                    or not has_generation(target)):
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


def herdr_agent(pane, running=True):
    """The live agent record of a Herdr 1 pane with its process (with_agent_pid)."""
    code, result, _ = _common._run_json(["herdr", "agent", "get", pane], 10)
    if code or result["result"]["agent"]["pane_id"] != pane:
        raise ValueError
    return _common.with_agent_pid(result["result"]["agent"], running)


def legacy(data):
    """True for a Herdr 1 attempt from before the start time of a process was saved: its receipt names no process."""
    return data["backend"] == "herdr1" and not data["old"].get("start")


def old_state(data, acceptance):
    old = data["old"]
    pane = old["pane"]
    target = observe(data, pane)
    if target is None:
        return "absent"
    record = _common.read_record(pane)
    if data["backend"] == "core":
        if (not has_generation(old) or not has_generation(target) or old["pid"] != target["pid"]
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
        if (target["workspace_id"] != data["space"] or not old["pid"] or not old.get("start")
                or (info["pid"], info["start"]) != (old["pid"], old["start"])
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
    return journal_details(data)[:3]


def journal_details(data):
    """Return the status and the exact acceptance row checked against the marker, never a different snapshot."""
    accepted, outcome, acceptance_line, recorded = "missing", None, None, None
    path = journal_path(data["handoff_file"])
    try:
        with path.open("rb") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # A torn line must not hide a later attempt's acceptance.
                if not isinstance(row, dict) or row.get("attempt") != data["attempt"]:
                    continue
                if row.get("status") == "cleanup":
                    continue  # Cleanup cannot grant or revoke authority or delivery.
                new = data.get("candidate") or {}
                if (row["old_pane_id"] != data["old"]["pane"] or row["handoff_file"] != data["handoff_file"]
                        or row["new_pane_id"] != new.get("pane") or row["new_name"] != new.get("name")):
                    raise ValueError
                if outcome == "unknown" and row["status"] == "adopted":
                    outcome = "adopted"  # Successor acknowledgment, not a transcript receipt.
                elif outcome:
                    raise ValueError
                elif row["status"] == "recorded" and accepted == "missing" and new:
                    if row.get("requires_commit") != data.get("requires_commit"):
                        raise ValueError
                    accepted, acceptance_line, recorded = "recorded", line, row
                elif row["status"] in OUTCOMES:
                    outcome = row["status"]
                else:
                    raise ValueError
    except FileNotFoundError:
        pass
    except BAD_DATA:
        # Loss of a later outcome cannot revoke a verified transfer.
        if acceptance_line and data.get("requires_commit") and commitment(data, acceptance_line) == "committed":
            return accepted, None, "committed", None
        return "unknown", None, "unknown", None
    return accepted, outcome, commitment(data, acceptance_line), recorded


def cleanup_rows(stream):
    """Read cleanup separately. A damaged cleanup row cannot hide a delivery or a transfer."""
    rows = {}
    for line in stream:
        try:
            row = json.loads(line)
            if row.get("status") == "cleanup" and ID.fullmatch(row["attempt"]):
                key = row["attempt"]
                rows[key] = row if key not in rows else None
        except BAD_DATA:
            continue
    return rows


def cleanup_state(data, rows):
    key = data["attempt"]
    if key not in rows:
        return "requested" if data.get("cleanup_requested") else "unknown"
    row = rows[key] or {}
    new = data.get("candidate") or {}
    if (row.get("handoff_file") == data["handoff_file"] and row.get("old_pane_id") == data["old"]["pane"]
            and row.get("new_pane_id") == new.get("pane") and row.get("new_name") == new.get("name")
            and row.get("cleanup") in ("failed", "removed", "finished")):
        return row["cleanup"]
    return "unknown"


def cleanup_check(data):
    """An early warning is not the deadline of the cleanup observer or permission to retry."""
    check = data.get("cleanup_check")
    return check if type(check) in (float, int) else data["cleanup_deadline"]


def cleanup_alerts(space, now):
    """Use the attempt index across session directories. No terminal calls and no deadline for older attempts.

    An alert ends ALERT_SECONDS after its cleanup deadline. Only an attempt of this space inside that window reads its
    journal."""
    journals = {}
    for index in index_path("").glob("*"):
        if not ID.fullmatch(index.name):
            continue
        try:
            data = json.loads(index.read_bytes())
            if (data["attempt"] != index.name or data["backend"] != "core" or data["space"] != space
                    or type(data.get("cleanup_deadline")) not in (int, float)
                    or now >= data["cleanup_deadline"] + ALERT_SECONDS):
                continue
            journal_file = journal_path(index.resolve().parent)  # the attempt folder lies beside the handoff file
            if journal_file not in journals:
                try:
                    with journal_file.open("rb") as stream:
                        journals[journal_file] = cleanup_rows(stream)
                except OSError:
                    journals[journal_file] = {}
            state = cleanup_state(data, journals[journal_file])
            if state == "failed" or (state in ("requested", "unknown") and now >= cleanup_check(data)):
                yield (f"Handoff cleanup {state}. Decision: inspect jobs and identity with "
                       f"handoff.py --reconcile --attempt {index.name}. Never repeat the send.")
        except BAD_DATA:
            continue


def bound_receiver(data, pane, target, file, raw):
    """The receiver of the acceptance (`pin`: its process, session and transcript bytes) when the pane still has it."""
    import ask
    core, pin = data["backend"] == "core", data["pin"]
    if not core:
        target = herdr_agent(pane)
    receiver, _, path = ask.receiver_identity(core, target, data["old"]["pane"], data["space"], pane, data["harness"],
                                              data["sid"], pin[0])
    return receiver if path == pin[0] and ask.handoff_binding(receiver, file, raw[:pin[1]]) == pin else None


def accepted(data, pane):
    """True when the Herdr 1 pane still has the process that accepted. The candidate record cannot show this: Herdr 1
    gives no process and no generation with the pane."""
    import ask
    for again in (True, True, False):
        try:
            file, raw, _ = ask.handoff_snapshot(data["pin"][0])
            if file and bound_receiver(data, pane, None, file, raw):
                return True
        except BAD_DATA:
            pass  # A write during the snapshot, or a refusal: a changed process stays changed.
        if again:
            time.sleep(0.2)
    return False


def delivery(data, new, target, recorded=False):
    """`recorded`: the journal has the commitment and the delivery. For an attempt of the older form that is the proof:
    its receipt cannot match a live process any more, and it was checked when the row was written."""
    if recorded and legacy(data):
        return "proven"
    pin = data.get("pin")
    if not pin:
        return "no transcript"
    import ask
    file, raw, growing = ask.handoff_snapshot(pin[0])
    if not file:
        return "no transcript"
    if growing or not data.get("work_digest") or not target:
        return "unconfirmed"
    receiver = bound_receiver(data, new["pane"], target, file, raw)
    if not receiver:
        return "unconfirmed"
    sender = data["old"]["pane"] if data["backend"] == "core" else None
    digest = bytes.fromhex(data["work_digest"])
    received, _ = ask.handoff_turn(raw, pin[1], data["harness"], digest, sender, True, receiver["sid"])
    return "proven" if received else "unconfirmed"


def wait_key(key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{16}", key):
        raise ValueError
    return key


def wait_command(key, space):
    if not isinstance(space, str) or not space:
        raise ValueError
    return shlex.join(["python3", str(Path(__file__).with_name("watch.py")), "--task", wait_key(key), "--space", space,
                       "--wait-only", "--handoff"])


def open_wait_keys(data, recorded):
    """The recorded waits that the successor takes: without the held sends and the waits that ended before the send."""
    held = data.get("held_sends")  # Older attempts did not save these. Missing is not the same as none.
    active = data.get("open_now")
    waits = recorded.get("open_waits", [])
    if (not isinstance(waits, list) or not isinstance(data.get("held_sends", []), list)
            or (active is not None and not isinstance(active, list))):
        raise ValueError
    # Check every source before filtering: a malformed key must not disappear as a held or ended wait.
    keys = [wait_key(wait["key"]) for wait in waits]
    skip = {wait_key(task["key"]) for task in held or []}
    if active is not None:
        active = {wait_key(key) for key in active}
    return [key for key in keys if key not in skip and (active is None or key in active)]


def recovery_tasks(data, recorded):
    """Use the committed snapshot and the final send decisions. Never lock or change the ledger during reconciliation."""
    commands = [wait_command(key, recorded["space"]) for key in open_wait_keys(data, recorded)]
    tasks = dict(open_waits=commands, held_sends=data.get("held_sends"), unread=data.get("unread", []))
    if recorded.get("wait_error"):
        tasks["wait_error"] = True
    return tasks


def can_adopt(data, outcome):
    """Only a proven refusal before dispatch permits another cleanup. Silence is not a refusal."""
    if outcome == "unknown":
        return "cleanup_deadline" not in data and "cleanup_requested" not in data
    deadline = data.get("cleanup_deadline")
    return (outcome == "adopted" and data.get("cleanup_requested") is False
            and type(deadline) in (int, float) and deadline > 0 and math.isfinite(deadline))


def adoption_hold(data):
    """An unsuccessful question capture or job protection check must survive a lost work prompt."""
    if not adoption_generations(data):
        return "Cannot verify both terminal generations for adoption."
    if data["phase"] != "done" or data.get("outcome") != "unknown":
        return "Check the sender and reconcile again."
    # Older senders put recovery warnings only in the work prompt. An unknown send can lose that prompt.
    # A verified wait of the task ledger never sets `kept`: it names other work, whose output the successor must read.
    if data.get("kept") is not False or data.get("recovery_required") is not False:
        return "Inspect protected jobs and unanswered questions."
    text = Path(data["handoff_file"]).read_text(encoding="utf-8")
    if not text.strip() or any(handoff_text.section_lines(text, heading) is not None
                               for heading in (handoff_text.QUESTION_SECTION, handoff_text.JOBS_SECTION)):
        return "Check the handoff file for jobs and unanswered questions."
    return ""


def report(data, scan=None):
    """`scan(data, successor terminal, wait keys)` gives the reason why the old pane must stay open, or ""."""
    acceptance, outcome, commit, recorded = journal_details(data)
    old = data["old"]["pane"]
    result = dict(attempt=data["attempt"], phase=data["phase"], acceptance=acceptance, commitment=commit, outcome=outcome,
                  old_pane=old, old_state="unknown", candidate=None, candidate_state="unknown", delivery="unconfirmed",
                  next="Inspect both panes and the journal. Do not send input or close a pane.")
    eligible = False
    try:
        with journal_path(data["handoff_file"]).open("rb") as stream:
            rows = cleanup_rows(stream)
            result["cleanup"] = cleanup_state(data, rows)
            eligible = data["attempt"] not in rows and can_adopt(data, outcome)
    except BAD_DATA:
        result["cleanup"] = "unknown"
    if commit == "committed" and goal_note(data):
        result["goal"] = goal_note(data)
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
        result["delivery"] = delivery(data, new, target, (commit, outcome) == ("committed", "delivered"))
    except BAD_DATA:
        pass
    proven = result["delivery"] == "proven"
    if commit != "committed":
        result["next"] = "Check commitment and rollback before assigning work. " + result["next"]
    elif result["cleanup"] in ("finished", "removed"):
        result["next"] = "Check the successor. Never repeat the send or signal the old address."
    elif result["cleanup"] == "failed":
        result["next"] = "Inspect identity, protected jobs and unanswered questions. Do not repeat the send or close."
    elif not eligible and type(data.get("cleanup_deadline")) in (int, float):
        waiting = time.time() < cleanup_check(data)
        result["next"] = ("Wait for cleanup and reconcile again." if waiting else
                          "Cleanup is overdue. The observer may still run. Inspect both panes, jobs and the journal.") + " Do not resend or close."
    elif outcome is None and data["phase"] != "done" and _common.process_ended(data.get("driver")) is False:
        result["next"] = "Reconcile again when the sender ends. Do not send input or close a pane."
    elif eligible:
        if result["old_state"] == "retired" and result["candidate_state"] == "present":
            try:
                tasks = recovery_tasks(data, recorded)
                hold = adoption_hold(data)
                if not hold and scan:
                    hold = scan(data, target, open_wait_keys(data, recorded))
                if outcome == "unknown" or hold:
                    result.update(tasks)
                if outcome == "unknown":
                    step = "Successor only: check the ledger and held sends. Resume open waits per SKILL.md B1."
                else:
                    step = ("Successor only: no close request went out. Retry cleanup only. " +
                            ("Start only the waits that are missing." if hold else "Do not repeat waits."))
                command = shlex.join(["python3", str(Path(__file__).with_name("handoff.py")), "--adopt", "--attempt",
                                      data["attempt"]])
                result["next"] = (step + " Never repeat an uncertain send. " +
                                  (hold + " Keep the old pane open." if hold else f"Once the old pane is idle, run {command}"))
            except BAD_DATA:
                result["next"] = "Inspect the handoff file and ledger. Do not resend or close."
        else:
            result["next"] = "Inspect the successor and ledger. Do not resend or close."
    elif outcome in ("unknown", "adopted"):
        result["next"] = "Inspect handoff and cleanup records. Do not resend or close."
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
    if data["backend"] == "herdr1" and commit == "not committed" and result["old_state"] == "coordinator":
        result["next"] += marker_step(data)
    return result


def goal_note(data):
    """What a person must know about the goal of the space after the commit, without its text, or ""."""
    state, old = data.get("goal"), data["old"]["pane"]
    if state == "own":
        return (f"The /goal of {old} went to the new coordinator, and its session still holds it. Owner action while {old} "
                f"stays open: type /goal clear in {old}. No agent types it.")
    if state == "behind":
        return (f"The /goal of {old} did not go to the new coordinator: the space has another open goal, which stays. Owner "
                f"action: decide which goal counts. The transcript of the old session has the text of its /goal. To use it, "
                f"set it in the new coordinator. While {old} stays open, type /goal clear in {old}. No agent types it.")
    if state == "failed":
        return "The goal of the space did not go to the new coordinator. The owner can set it there again."
    if state == "pending":
        return (f"No record shows that the goal of the space went to the new coordinator. Check for an open goal of {old}; "
                "the owner can set it again.")
    return ""


def marker_step(data):
    """The manual step for the Herdr 1 retirement marker of this attempt on the old pane, or "".

    A stop between the marker publish and the record unlink leaves the marker on the pane that owns the work. While the
    driver runs, the marker is its exclusion step, and the driver can still commit: a removal then would let the old
    pane pass the guard. So the removal is named only after a proven end of the driver (process_ended), and only when
    the reads after that end still give no commitment, the old coordinator record and the marker of this attempt."""
    old = data["old"]["pane"]
    marker = Path(_common.retired_path(old))
    try:
        if json.loads(marker.read_bytes()) != data["attempt"]:
            return ""
        ended = _common.process_ended(data.get("driver"))
        if ended is None:
            return (" The end of the handoff.py process of this attempt is not proven, so keep its retirement marker. "
                    "Inspect both panes.")
        if not ended:
            return ""  # the handoff still runs
        fresh = read_attempt(data["handoff_file"], data["attempt"])
        if (journal(fresh)[2] == "not committed" and old_state(fresh, None) == "coordinator"
                and json.loads(marker.read_bytes()) == data["attempt"]):
            return (f" {old} still owns the work and keeps the retirement marker of this attempt. "
                    f"After the candidate check, remove the marker: rm {shlex.quote(str(marker))}")
        return " The attempt changed while this report read it. Reconcile again."
    except BAD_DATA:
        return ""


def reconcile(option, value, scan=None):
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
        print(json.dumps(report(data, scan)))
        found = True
    if not found:
        raise ValueError
