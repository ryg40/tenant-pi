#!/usr/bin/env python3
"""The free review: an advisory reviewer pane beside the main reviewer of a coordinator, and a ledger of its findings.

Usage: free_review.py on [--notes <NOTES.md>] | off [--notes <NOTES.md>] | status
       free_review.py task --task <main task> --main-result <main result> --result <free result> [--subject TEXT]
       free_review.py run  --task <main task> --main-result <main result> --result <free result> [--subject TEXT]
                           [--cwd PATH] [--notes <NOTES.md>] [--timeout SECONDS]
       free_review.py record --subject TEXT [--repo NAME] [--minutes N]
                             (--findings N --confirmed N --dropped N --missed-by-main N | --skip CAUSE)
       free_review.py report

The state is per coordinator session and off at start. It is a field of the coordinator record of the calling pane,
bound to the agent process of that pane: a new agent in the same pane starts with it off. A handoff carries it to
the successor (handoff.py writes the section "## Free review", and spawn.py --handoff-file puts the state into the
record of the new coordinator). The model and thinking level come from the host file
`<XDG_CONFIG_HOME or ~/.config>/herdr-skill/free-review.json` (`model`, `thinking`; free-review.example.json).

  on      needs a coordinator record of init.py or spawn.py, the config file, and a model that the Pi list names.
          Without them it refuses (exit 1), and the state stays off. --notes appends one state line.
  off     turns the state off. --notes appends one state line.
  status  prints one JSON line: the state, the model, the thinking level, and the counts of the ledger.
  task    writes the derived task: a copy of the main task with each mention of the main result path replaced by
          the free result path, as <free result without .md>-task.md. Prints one JSON line with the spawn inputs of
          the free reviewer (a Pi coordinator gives them to herdr_spawn, with strict and the task as prompt_file).
          State off: prints {"state": "off"} and writes nothing. A task that does not name the main result path:
          one skip line in the ledger, nothing else.
  run     the same derived task, then delegate.py as a child (--harness pi --role reviewer --strict, the model and
          thinking of the config). When the main result file has content, the free reviewer gets GRACE seconds more;
          then run stops the child (SIGTERM: delegate.py prints the pane and its close command). Each failure of the
          child (an exit other than 0, a signal, a stop) writes one skip line in the ledger. State off: prints that
          and starts nothing. A result prints `minutes: N` for the record line.
  record  appends one line to the ledger, after the coordinator confirmed or dropped each finding of the free
          reviewer. A skip line (--skip) counts as no run. At each 10th run with a result it prints that the
          report is due.
  report  prints one JSON line with the sums of the ledger: runs (lines with no skip), skips, findings, confirmed,
          dropped, missed_by_main, minutes and the causes of the skips.

The ledger is one file per host: <state folder of the skill>/free-review/ledger.jsonl.
The free review is advisory. It is no part of the merge gate: each exit of run, task and record except a usage
error is 0, and run never writes the main result file.
Exit codes: 0 done (also: state off, a skip) | 1 on refused: a failed check, the state stays off | 2 usage error
"""
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _common  # noqa: E402
from _common import STATE_DIR, descends_from, exit_codes, herdr, read_record, write_record  # noqa: E402

EXIT = exit_codes("free_review")
DELEGATE = os.path.join(HERE, "delegate.py")
GRACE = 600  # the seconds that the free reviewer gets after the main result file has content
POLL = 5
STOP_WAIT = 60  # the seconds that delegate.py gets to stop after SIGTERM
REPORT_EVERY = 10
SECTION = "## Free review"
THINKING = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
COUNTS = ("findings", "confirmed", "dropped", "missed_by_main")


def usage(msg):
    print(f"error: {msg}\n{__doc__}", file=sys.stderr)
    sys.exit(EXIT["usage"])


def refuse(msg):
    print(f"error: {msg} The free review stays off.", file=sys.stderr)
    sys.exit(EXIT["refused"])


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# The config file of the host.
# ---------------------------------------------------------------------------
def config_path():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr-skill",
                        "free-review.json")


def read_config():
    """(config, None) with `model` and maybe `thinking`, or (None, the error text)."""
    path = config_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None, f"no config file {path} (copy free-review.example.json of the herdr skill)"
    except (OSError, ValueError, UnicodeError) as exc:
        return None, f"{path}: {exc}"
    if not isinstance(data, dict) or set(data) - {"model", "thinking", "comment"}:
        return None, f"{path}: the root must be an object with the keys model, thinking and comment only"
    model, thinking = data.get("model"), data.get("thinking")
    if not isinstance(model, str) or not model.strip() or any(c.isspace() for c in model):
        return None, f"{path}: model must be a nonempty provider/model text without spaces"
    if thinking is not None and thinking not in THINKING:
        return None, f"{path}: thinking must be one of: {', '.join(THINKING)}"
    return {"model": model, "thinking": thinking}, None


# ---------------------------------------------------------------------------
# The state in the coordinator record, bound to the agent process of the pane.
# ---------------------------------------------------------------------------
def agent_pid(address, terminal=None):
    """The pid of the agent of the pane `address` when this process descends from it, else None.

    herdr-core: the foreground process of the terminal, else the terminal process. Herdr 1: a foreground process of
    the pane (`herdr pane process-info`)."""
    if terminal is not None:
        pids = [((terminal.get("foreground") or {}).get("pid")), terminal.get("pid")]
    else:
        code, data, _ = herdr("pane", "process-info", "--pane", address)
        try:
            pids = [p.get("pid") for p in data["result"]["process_info"]["foreground_processes"]]
        except (TypeError, KeyError, AttributeError):
            pids = []
    return next((p for p in pids if descends_from(p)), None)


def state_on(record, address=None, terminal=None, bind=True):
    """True when the free review is on in `record` for the agent that runs this process.

    A state with no agent pid (a handoff carried it) counts as on; with `bind`, the first reader binds it to its
    agent and writes the record."""
    state = (record or {}).get("free_review")
    if not isinstance(state, dict) or state.get("on") is not True:
        return False
    pid = state.get("pid")
    if pid is None:
        found = agent_pid(address, terminal) if bind and address else None
        if found is not None:
            write_record(address, dict(record, free_review=dict(state, pid=found)))
        return True
    return descends_from(pid)


def carried():
    """The state that spawn.py --handoff-file puts into the record of the successor: on, with no agent pid yet."""
    return {"on": True, "pid": None, "time": time.time(), "from": "handoff"}


def section(on):
    """The section SECTION of a handoff file for the state `on`, or "" when it is off."""
    if not on:
        return ""
    return (f"\n{SECTION}\n\nState: on. The free review was on for the previous coordinator, and it stays on for you. "
            "While it is on, each review run except a council also starts the free reviewer (rule 16 of the "
            "coordinator role). `/free-review status` shows it; `/free-review off` turns it off.\n")


def section_on(text):
    """True when the handoff text has the section SECTION, outside a fence, with the line `State: on.`"""
    inside, fence, on = False, None, False
    for line in text.splitlines():
        run = FENCE.match(line)
        if run:
            if fence is None:
                fence = run[1]
            elif run[1][0] == fence[0] and len(run[1]) >= len(fence):
                fence = None
            continue
        if fence:
            continue
        if line.rstrip() == SECTION:
            inside, on = True, False
        elif inside and line.startswith("#"):
            inside = False
        elif inside and line.strip().startswith("State: on"):
            on = True
    return on


def caller():
    """(record, address, terminal) of the calling coordinator pane, or None."""
    import spawn  # the caller check of spawn.py; spawn.py imports this module, so not at the top
    found = _common.require_backend("free_review", core=True)
    app = _common.herdr_app_pane(found) if found["backend"] == "core" else None
    me = spawn.caller_coordinator(app)
    if me is None:
        return None
    record, _, address, terminal = me
    return record, address, terminal


# ---------------------------------------------------------------------------
# The ledger.
# ---------------------------------------------------------------------------
def ledger_path():
    return os.path.join(STATE_DIR, "free-review", "ledger.jsonl")


def ledger_lines():
    try:
        with open(ledger_path(), encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        print(f"warning: cannot read the ledger {ledger_path()}: {exc}", file=sys.stderr)
        return []


def append_ledger(entry):
    path = ledger_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def sums():
    lines = ledger_lines()
    runs = [e for e in lines if e.get("skip") is None]
    out = {"runs": len(runs), "skips": len(lines) - len(runs)}
    for key in (*COUNTS, "minutes"):
        out[key] = sum(e.get(key) or 0 for e in runs)
    causes = {}
    for e in lines:
        if e.get("skip") is not None:
            causes[e["skip"]] = causes.get(e["skip"], 0) + 1
    out["skip_causes"] = causes
    return out


def skip(subject, repo, cause, minutes=0):
    append_ledger({"time": now(), "repo": repo, "subject": subject, **{k: 0 for k in COUNTS},
                   "minutes": minutes, "skip": cause})
    print(f"free review: skipped ({cause}); one skip line is in the ledger {ledger_path()}. The main review goes on.")


def notes_line(path, text):
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"- {now()} free review: {text}\n")
    except OSError as exc:
        print(f"notes: could not append the state line to {path}: {exc}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Verbs.
# ---------------------------------------------------------------------------
def parse(argv, valued, flags=()):
    opts = {}
    i = 0
    while i < len(argv):
        key = argv[i][2:].replace("-", "_") if argv[i].startswith("--") else None
        if key in flags:
            opts[key] = True
            i += 1
        elif key in valued and i + 1 < len(argv):
            opts[key] = argv[i + 1]
            i += 2
        else:
            usage(f"unknown argument or missing value: {argv[i]}")
    return opts


def number(opts, key):
    try:
        value = int(opts[key])
    except (KeyError, ValueError):
        usage(f"--{key.replace('_', '-')} needs a whole number")
    if value < 0:
        usage(f"--{key.replace('_', '-')} cannot be negative")
    return value


def do_on(opts):
    me = caller()
    if me is None:
        refuse("this pane is not a coordinator pane: no coordinator record of init.py or spawn.py. Run init.py first.")
    record, address, terminal = me
    config, error = read_config()
    if error:
        refuse(error + ".")
    import spawn
    try:
        spawn.resolve_pi_model(config["model"])  # the Pi list is the authority, as for each Pi pane
    except SystemExit:
        refuse(f"the Pi list does not name the model {config['model']} of {config_path()}.")
    pid = agent_pid(address, terminal)
    write_record(address, dict(record, free_review={"on": True, "pid": pid, "time": time.time()}))
    notes_line(opts.get("notes"), f"on, model {config['model']}, thinking {config['thinking'] or 'default'}")
    print(f"free review: on (model {config['model']}, thinking {config['thinking'] or 'default'}).")
    if pid is None:
        print("note: the agent process of this pane was not found, so the state is bound to the record of the pane.")


def do_off(opts):
    me = caller()
    if me is not None:
        record, address, _ = me
        if "free_review" in record:
            write_record(address, dict(record, free_review={"on": False, "time": time.time()}))
    notes_line(opts.get("notes"), "off")
    print("free review: off.")


def do_status(_opts):
    me = caller()
    on = bool(me) and state_on(me[0], me[1], me[2])
    config, error = read_config()
    total = sums()
    print(json.dumps({"state": "on" if on else "off", "model": (config or {}).get("model"),
                      "thinking": (config or {}).get("thinking"), "config": config_path(), "config_error": error,
                      "runs": total["runs"], "skips": total["skips"],
                      "report_due": total["runs"] >= REPORT_EVERY, "ledger": ledger_path()}))


def prepare(opts):
    """Check the paths and the state, and write the derived task. Return (config, derived task path, free result
    path, subject, repo), or None when the state is off or the run is skipped (the skip is in the ledger)."""
    for key in ("task", "main_result", "result"):
        if not opts.get(key):
            usage(f"--{key.replace('_', '-')} is required")
    task, main, free = (os.path.abspath(opts[k]) for k in ("task", "main_result", "result"))
    if free in (main, task):
        usage("--result must be a file of its own, not the main result or the main task")
    if os.path.isfile(free) and os.path.getsize(free) > 0:
        usage(f"the free result file has content already: {free}")
    derived = (free[:-3] if free.endswith(".md") else free) + "-task.md"
    if derived in (task, main):
        usage("the derived task path would replace the main task or the main result")
    subject = opts.get("subject") or os.path.basename(task)
    repo = opts.get("repo") or os.path.basename(os.path.realpath(opts.get("cwd") or os.getcwd()))
    me = caller()
    if me is None or not state_on(*me):
        print(json.dumps({"state": "off"}))
        print("free review: off; nothing was started.", file=sys.stderr)
        return None
    config, error = read_config()
    if error:
        skip(subject, repo, f"config: {error}")
        return None
    try:
        with open(task, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeError) as exc:
        usage(f"cannot read the main task {task}: {exc}")
    names = sorted({opts["main_result"], main}, key=len, reverse=True)
    if not any(n in text for n in names):
        skip(subject, repo, "the main task does not name the main result path")
        return None
    text = re.sub("|".join(re.escape(n) for n in names), lambda _: free, text)  # one pass: no name inside `free`
    try:
        os.makedirs(os.path.dirname(derived), exist_ok=True)  # the folder of the derived task and the free result
        with open(derived, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as exc:
        skip(subject, repo, f"cannot write the derived task {derived}: {exc}")
        return None
    return config, derived, free, subject, repo


def do_task(opts):
    ready = prepare(opts)
    if ready is None:
        return
    config, derived, free, _, _ = ready
    print(json.dumps({"state": "on", "task": derived, "result": free, "harness": "pi", "role": "reviewer",
                      "model": config["model"], "thinking": config["thinking"], "strict": True}))


STOP = {"signum": None}


def on_signal(signum, _frame):
    STOP["signum"] = signum


def copy_output(stream):
    for line in stream:
        sys.stdout.write(line)
        sys.stdout.flush()


def do_run(opts):
    timeout = number(dict(opts, timeout=opts.get("timeout", "3600")), "timeout")
    ready = prepare(opts)
    if ready is None:
        return
    config, derived, free, subject, repo = ready
    main = os.path.abspath(opts["main_result"])
    argv = [sys.executable, DELEGATE, "--harness", "pi", "--role", "reviewer", "--model", config["model"],
            *(["--thinking", config["thinking"]] if config["thinking"] else []), "--strict",
            "--cwd", opts.get("cwd") or os.getcwd(), "--task", derived, "--result", free, "--timeout", str(timeout)]
    if opts.get("notes"):
        argv += ["--notes", opts["notes"]]
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGHUP, on_signal)
    started = time.time()
    try:
        child = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 text=True)
    except OSError as exc:
        skip(subject, repo, f"cannot start delegate.py: {exc}")
        return
    reader = threading.Thread(target=copy_output, args=(child.stdout,), daemon=True)
    reader.start()
    cause, since = None, None
    while child.poll() is None:
        if STOP["signum"] is not None:
            cause = f"stopped by signal {STOP['signum']}"
        elif since is None and os.path.isfile(main) and os.path.getsize(main) > 0:
            since = time.time()
        elif since is not None and time.time() - since >= GRACE:
            cause = f"no free result {GRACE} seconds after the main result"
        if cause:
            child.send_signal(signal.SIGTERM)  # delegate.py prints the pane and its close command
            try:
                child.wait(timeout=STOP_WAIT)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            break
        time.sleep(POLL)
    reader.join(timeout=5)
    minutes = round((time.time() - started) / 60)
    code = child.returncode
    if code == 0 and os.path.isfile(free) and os.path.getsize(free) > 0:
        print(f"free review: result {free}")
        print(f"minutes: {minutes}")
        print("next: confirm or drop each finding (reason in the notes), close the pane, then run "
              "`free_review.py record` with the counts.")
        return
    skip(subject, repo, cause or (f"delegate.py ended by signal {-code}" if code < 0 else f"delegate.py exit {code}"),
         minutes)


def do_record(opts):
    if not opts.get("subject"):
        usage("--subject is required")
    entry = {"time": now(), "repo": opts.get("repo") or os.path.basename(os.getcwd()), "subject": opts["subject"]}
    if opts.get("skip"):
        if any(k in opts for k in COUNTS):
            usage("--skip takes no counts")
        entry.update({k: 0 for k in COUNTS})
    else:
        entry.update({k: number(opts, k) for k in COUNTS})
        if entry["confirmed"] + entry["dropped"] != entry["findings"] or entry["missed_by_main"] > entry["confirmed"]:
            usage("confirmed + dropped must equal findings, and missed-by-main cannot pass confirmed")
    entry["minutes"] = number(opts, "minutes") if "minutes" in opts else 0
    entry["skip"] = opts.get("skip") or None
    append_ledger(entry)
    total = sums()
    print(f"free review: recorded in {ledger_path()}; runs with a result {total['runs']}, skips {total['skips']}.")
    if entry["skip"] is None and total["runs"] % REPORT_EVERY == 0:
        print(f"report due: {total['runs']} runs with a result. Run `free_review.py report` and give the counts to the "
              "owner.")


def do_report(_opts):
    print(json.dumps(sums()))


VERBS = {
    "on": (do_on, ("notes",)),
    "off": (do_off, ("notes",)),
    "status": (do_status, ()),
    "task": (do_task, ("task", "main_result", "result", "subject", "repo")),
    "run": (do_run, ("task", "main_result", "result", "subject", "repo", "cwd", "notes", "timeout")),
    "record": (do_record, ("subject", "repo", "minutes", "skip", *COUNTS)),
    "report": (do_report, ()),
}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in VERBS:
        usage(f"the first word must be one of: {', '.join(VERBS)}")
    verb, valued = VERBS[argv[0]]
    opts = parse(argv[1:], valued)
    if opts.get("notes") and not os.path.isfile(opts["notes"]):
        usage(f"--notes is not an existing file: {opts['notes']}")
    verb(opts)
    sys.exit(EXIT["ok"])


if __name__ == "__main__":
    main()
