#!/usr/bin/env python3
"""Start one task pane, send it the task file one time, and wait for its result file. One background call.

Usage: delegate.py [--harness pi|claude|agy] --role researcher|scout|worker|reviewer
                   [--account 1|2|3] [--model NAME] [--thinking LEVEL] [--cwd PATH] [--owner-word TEXT]
                   [--unattended] [--strict]
                   --task <task-file> --result <result-file> [--timeout SECONDS] [--notes <NOTES.md>]
                   [--then '<next step>'] [--duty <name>] [--reviews <full hash | range | task key | pane address>] [--round <1..99>]
                   [-- <extra native arguments>]

A harness that this kit edition does not start (the core edition starts pi only) exits with usage before the first
step. spawn.py checks --account.

The steps run as child processes, with their own checks and exit codes:
  spawn  spawn.py with the inputs above (SKILL.md, section B). --harness can stay out when --model is a name of the
         model table (SPAWN.md, "Model table"): spawn.py takes the harness of its row. The roles coordinator and
         --interactive are refused:
         delegate.py is for task panes only. The line `started:` names the pane as soon as the spawn gives it.
  send   ask.py <pane> --file <task-file>, with a short timeout. Exit 0 (a reply) and exit 124 (delivered, the pane
         still works) both continue to the wait. On exit 4, the line NOT SENT: or BLOCKED: of ask.py tells whether
         the task was sent before the pane stopped on a question.
  wait   watch.py --pane <pane> --file <result-file> --timeout <timeout> --blocked. The result file, not the end of a
         turn, ends the task. A pane that stops on a question or an approval ends the wait with exit 4. In a space
         with auto-approval on, the watcher answers agy permission cards (full edition only, when present) and waits on.

--timeout   the wait for the result file in seconds (default 3600)
--notes     an existing session NOTES.md: after the send, one launch line is appended (UTC time, the say name and the
            address of the pane, harness, model and thinking level, task file, result file). The file is never
            rewritten, and no line about the result is written.
--then      what you do after the result, at most 1000 characters. It goes into the duty book of the space (duty.py) in
            the same ledger write as the task, and comes back under the verdict line and in watch.py --collect. The duty
            stays open until `duty.py close` gets a proof. Use single quotes. A text with `$`, a backtick, `<(` or `>(` is refused:
            a handoff cannot match such a command to its wait, so the wait would hold the handoff.
--duty      the name of the duty. Several tasks can share one name, for example the reviewers of one round. An open duty
            of that name gets this task, and --then replaces its next step. Without --duty, the duty gets a new name.
--reviews   for the role reviewer: what the task reviews. The task row of the ledger keeps it (watch.py --register).
            Give the full hash of a commit; HEAD stays as given. Another form ends with exit 2 before a pane starts.
--round     for the role reviewer: the number of the review round, 1 to 99.
Without a task ledger (Herdr 1), --reviews and --round have no effect.
--then and --duty need herdr-core. A duty that is not valid (a closed or a bad name, a long text, a caller that is no coordinator)
ends with exit 2 before a pane starts. Without both, one line says that no next step is recorded.

On herdr-core the task also goes into the task ledger of the space before the send (watch.py --register), and this
process is its watcher: at the end it publishes the outcome there. A later coordinator of the space collects it with
watch.py --collect. A refused registration (exit 3 or 5 of watch.py, the handoff guard included) stops the flow on each
platform, and nothing is sent: a handoff sees only the sends of the ledger. After an exit 5 one more registration runs
first; only its valid registration lets the flow go on, and each other result of it stops the flow with the exit 5.
Without a ledger record for another cause (a ledger error, a timeout) of a first registration that was not refused,
the flow goes on on Linux, and a warning names the cause; on macOS it stops. After an exit 3 (also on the retry),
another watcher holds a task on the pane: the next step names it and says to collect the ledger and read that task,
with no close command and no send of this task. After another stop, the next step says whether the ledger can hold a
row of this run, and the coordinator checks the pane (panes.py, last-reply.py) before it closes the pane or sends the
task to it one time.

When the result file is ready, the output gives the result path, the verdict line, the pane and the close command.
The line `then:` gives the next step of the duty.
The verdict line is the first line of the result file that starts with "Verdict" (any case, after Markdown markers
such as #, -, *), else the first line that is not empty. The pane stays open: read the result, then close it.

The task is never sent a second time, on any exit path. Each failure keeps the exit code of the script of its step,
and the output names the step and the exit code (`delegate: step <step> ended with exit <code>`). After a failure or a
stop by SIGTERM or SIGHUP, the output gives each pane that the spawn named (also in its early output), the close
command (none after an exit 3 of the registration) and the next step. A step that ends by a signal, and a stop, give
the exit 128 + the signal number. Each printed command is quoted for the shell.
Exit codes: 0 the result file is ready | 2 usage, a refused role, duty or review option, a missing task or notes file, or a result file
            that is not empty yet (nothing was started) | 4 the pane waits on a question or an approval
            124 the wait timed out (run watch.py again; do not send again) | other codes: those of the named step
"""
import datetime
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _common import (CONTRACT, EDITION_HARNESSES, DutyRefused, LedgerError, duty_open, edition_doc,  # noqa: E402
                     exit_codes, ledger_read, require_backend, review_problem, task_publish, task_send_state, this_process)

__doc__ = edition_doc(__doc__)
EXIT = exit_codes("delegate")
ASK = exit_codes("ask")
WATCH = exit_codes("watch")
GUARD = CONTRACT["handoff"]["pending_exit"]["ask"]  # ask.py refused by the handoff guard, with its NOT SENT: line
# watch.py --register recorded nothing: the pane has an open task, or the registration was refused (the handoff guard
# and a failed read of the calling terminal under the ledger lock included).
REG_REFUSED = {WATCH["refused"], CONTRACT["handoff"]["pending_exit"]["watch"]}
REG_STOP = REG_REFUSED | {WATCH["watched"]}
REG_PAUSE = 2  # seconds before the second registration after a refusal: a slow read under the lock also refuses
STEP = CONTRACT["delegate"]["step_line_prefix"]
SEND_TIMEOUT = 120  # the send only delivers the task; the wait of the result file does the long wait
GRACE = 120  # the time a child script gets past its own timeout before delegate.py stops it
# spawn.py: its default --start-timeout (60) and its longest first-message wait for agy (300 + 120), then GRACE.
SPAWN_TIMEOUT = 60 + 300 + 120 + GRACE
REAP = 10  # the wait for the output of a child after its kill; a descendant that holds the pipe cannot block it
NOT_SENT = CONTRACT["ask"]["not_sent_line_prefix"]
BLOCKED = CONTRACT["ask"]["blocked_line_prefix"]
STARTED = CONTRACT["spawn"]["started_line_prefix"]  # the early stderr line of spawn.py that names a new agy pane
TAIL = "--- screen tail ---"
VALUED = ("harness", "role", "account", "model", "thinking", "cwd", "owner-word", "task", "result", "timeout", "notes",
          "then", "duty", "reviews", "round")
FLAGS = ("unattended", "strict")
SPAWN_OPTIONS = ("harness", "role", "account", "model", "thinking", "cwd", "owner-word")
MARKERS = re.compile(r"^[\s#>*_-]*")
CHILD = None  # the running child process, stopped when delegate.py gets a signal
STATE = {"step": None, "pane": None, "watch": None, "spawn_err": []}  # what the stop report uses
STOP = {"signum": None, "armed": False}  # the first stop signal; armed: the handler may raise Stopped now
LEDGER = {"key": None, "space": None, "files": None, "watcher": None, "send": None}  # the task of this run (herdr-core)
DUTY = {}  # the duty of this run: id and then, from the registration


class Stopped(BaseException):
    """SIGTERM or SIGHUP, raised in the main flow. Not an Exception, so that no `except Exception` hides it."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


def usage(msg):
    print(f"error: {msg}\n{__doc__}", file=sys.stderr)
    sys.exit(EXIT["usage"])


def parse(argv):
    extra = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    opts = {"timeout": "3600"}
    i = 0
    while i < len(argv):
        key = argv[i][2:] if argv[i].startswith("--") else None
        if key == "interactive":
            usage("--interactive is refused: delegate.py starts task panes only")
        if key in FLAGS:
            opts[key] = True
            i += 1
        elif key in VALUED and i + 1 < len(argv):
            opts[key] = argv[i + 1]
            i += 2
        else:
            usage(f"unknown argument or missing value: {argv[i]}")
    for key in ("role", "task", "result"):
        if not opts.get(key):
            usage(f"--{key} is required")
    if not opts.get("harness") and not opts.get("model"):
        usage("--harness is required, unless --model is a name of the model table (spawn.py takes the harness of its row)")
    # The harnesses of this kit edition (_common.EDITION_HARNESSES; the core edition starts pi only). spawn.py checks
    # the harness of a model table row too.
    if opts.get("harness") and opts["harness"] not in EDITION_HARNESSES:
        usage(f"--harness {opts['harness']} is not part of this kit edition; it starts: {', '.join(EDITION_HARNESSES)}. "
              "No pane was started.")
    if opts["role"] == "coordinator":
        usage("--role coordinator is refused: delegate.py starts task panes only; a coordinator starts with spawn.py")
    if problem := review_problem(opts.get("reviews"), opts.get("round"), opts["role"]):
        usage(f"{problem}. No pane was started.")
    try:
        opts["timeout"] = int(opts["timeout"])
    except ValueError:
        usage("--timeout needs a whole number of seconds")
    if opts["timeout"] < 0:
        usage("--timeout cannot be negative")
    if not os.path.isfile(opts["task"]) or os.path.getsize(opts["task"]) == 0:
        usage(f"--task is not a file with content: {opts['task']}")
    if os.path.isfile(opts["result"]) and os.path.getsize(opts["result"]) > 0:
        usage(f"the result file has content already, so the wait would end at once: {opts['result']}")
    if opts.get("notes") and not os.path.isfile(opts["notes"]):
        usage(f"--notes is not an existing file: {opts['notes']}")
    opts["task"] = os.path.abspath(opts["task"])
    opts["result"] = os.path.abspath(opts["result"])
    return opts, extra


def on_signal(signum, _frame):
    """Record the first SIGTERM or SIGHUP and raise it in the main flow. No output and no child signal here."""
    if STOP["signum"] is None:
        STOP["signum"] = signum
        if STOP["armed"]:
            STOP["armed"] = False
            raise Stopped(signum)


def arm():
    """End the hold of a child launch: a signal that came during the launch is raised now, when CHILD is set.
    A hold, not pthread_sigmask: a blocked signal mask passes to the child and its descendants through exec."""
    STOP["armed"] = True
    if STOP["signum"] is not None:
        STOP["armed"] = False
        raise Stopped(STOP["signum"])


def tee(fd, keep):
    """Pass the stderr of a child through at once, and keep its lines for the stop report."""
    try:
        with open(fd, "rb") as f:
            for line in f:
                keep.append(line.decode("utf-8", "replace"))
                sys.stderr.buffer.write(line)
                sys.stderr.buffer.flush()
    except (OSError, ValueError):
        pass


def reap(child):
    """The stdout of a child that was told to stop. A descendant that holds the pipe past REAP seconds cannot block
    it, and the output that has arrived is kept."""
    try:
        return child.communicate(timeout=REAP)[0] or ""
    except subprocess.TimeoutExpired as exc:
        child.kill()
        out = exc.output or b""
        return out.decode("utf-8", "replace") if isinstance(out, bytes) else out


def run(argv, timeout=None, keep_err=None):
    """Run a script of this folder. Its stderr goes through (and into the list keep_err, when given); its stdout comes
    back. Return (code, stdout); the code is None after a timeout."""
    global CHILD
    err_r, err_w = os.pipe() if keep_err is not None else (None, None)
    STOP["armed"] = False  # hold a stop signal until CHILD names the new child
    try:
        CHILD = subprocess.Popen([sys.executable, os.path.join(HERE, argv[0]), *argv[1:]], stdout=subprocess.PIPE,
                                 stderr=err_w, stdin=subprocess.DEVNULL, text=True)
        reader = threading.Thread(target=tee, args=(err_r, keep_err), daemon=True) if err_r is not None else None
        if reader:
            reader.start()
    finally:
        if err_w is not None:
            os.close(err_w)
        arm()
    try:
        out, _ = CHILD.communicate(timeout=timeout)
        code = CHILD.returncode
    except subprocess.TimeoutExpired:
        CHILD.kill()
        code, out = None, reap(CHILD)
    if reader:
        reader.join(timeout=1)  # the last stderr lines; a descendant that holds the pipe cannot block it
    CHILD = None
    return code, out


def command(script, *args):
    """A shell command for a script of this folder, each word quoted."""
    return " ".join(shlex.quote(word) for word in ("python3", os.path.join(HERE, script), *map(str, args)))


def named(pane):
    """Add the shown name and the close command to a pane object of spawn.py."""
    address = pane["pane_id"]
    pane["shown"] = f"{pane.get('say') or pane.get('name') or address} ({address})"
    pane["close"] = command("close.py", address)
    return pane


def launched(out, err):
    """Each pane that a spawn.py with no final JSON named: in a stdout object or in its early stderr line."""
    found = []
    for line in [*(out or "").splitlines(), *(line[len(STARTED):] for line in err if line.startswith(STARTED))]:
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("pane_id") and data["pane_id"] not in [p["pane_id"] for p in found]:
            found.append(named(data))
    return found


def show(panes, close=True):
    for pane in panes:
        print(f"pane: {pane['shown']}")
        if close:
            print(f"close: {pane['close']}")


def options(opts, *keys):
    return [word for key in keys if key in opts for word in (f"--{key}", opts[key])]


def duty_options(opts):
    return options(opts, "then", "duty")


def duty_check(opts):
    """Refuse a bad duty before a pane starts. The registration checks it again under the ledger lock."""
    if not duty_options(opts):
        return
    problem = None
    if re.search(r"[$`]|[<>]\(", opts.get("then", "")):  # handoff.py: plain_expansion
        problem = "--then has a `$`, a backtick, `<(` or `>(`, and a handoff could not match this command to its wait"
    else:
        code, _ = run(["duty.py", "check", *duty_options(opts)], timeout=60)  # its stderr names the cause
        if code != 0:
            problem = "the duty was refused or could not be checked"
    if problem:
        print(f"error: {problem}. No pane was started.", file=sys.stderr)
        sys.exit(EXIT["usage"])


def show_then():
    """The next step of the duty of this run. Another start can have changed or closed it, so the ledger comes first."""
    if not DUTY:
        return
    name = DUTY["id"]
    try:
        row = duty_open(ledger_read(LEDGER["space"]), name)
        print(f"then: {' '.join((row.get('then') or 'no next step is recorded').split())} (open duty {name})")
    except DutyRefused as exc:  # closed, missing or damaged
        print(f"then: no next step: {exc}")
    except (LedgerError, KeyError) as exc:
        print(f"then: the duty book cannot be read ({exc}). The next step of {name} at the start was: "
              f"{' '.join((DUTY.get('then') or 'not recorded').split())}")


def ledger_register(pane, opts):
    """Record the task in the task ledger of the space, claimed for this process in the same write (--held): this
    process sends and waits, so no row asks for a second send (herdr-core).

    A refused registration stops the flow with nothing sent, on each platform: a send with no row is one that a handoff
    cannot see. A refusal can come from a slow read of the calling terminal under the ledger lock, so after an exit 5
    one new watch.py process registers one more time, after a short pause and outside the lock. Only a valid
    registration of that retry lets the flow go on: each other result of it (a refusal, an error, a timeout or a signal)
    stops the flow with the exit of the first refusal. The flow goes on with no row only on Linux, and only for a first
    result that is no refusal."""
    if not os.environ.get("HC_TERMINAL_ID"):
        return
    argv = ["watch.py", "--register", "--pane", pane["pane_id"], "--prompt-file", opts["task"], "--result",
            opts["result"], "--timeout", str(opts["timeout"]), "--held", *duty_options(opts),
            *options(opts, "reviews", "round")]
    code, out = run(argv, timeout=60)
    refusal = code if code in REG_REFUSED else None
    if refusal is not None:
        time.sleep(REG_PAUSE)
        code, out = run(argv, timeout=60)
    data = spawned(out or "")
    watcher = data.get("watcher")
    registered = (code == 0 and isinstance(data.get("key"), str) and isinstance(data.get("space"), str)
                  and isinstance(data.get("files"), dict))
    held = registered and (sys.platform != "darwin" or (
        isinstance(watcher, dict) and watcher.get("pid") == os.getpid()
        and watcher.get("boot") and watcher.get("start") and watcher.get("host")))
    if code in REG_STOP or (not held and (refusal is not None or sys.platform == "darwin")):
        stop, collect = refusal or code or EXIT["error"], command("watch.py", "--collect")
        if code == WATCH["watched"]:
            # Another watch registered a task on this pane first (spawn.py records the pane before it is ready), so
            # the pane is in use: no close command, and no send of this task.
            key = data.get("key")
            task = f"the task {key}" if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{16}", key) else "a task"
            fail("send", "watch.py", stop, out, [pane], (
                f"nothing was sent, and no task of this run was recorded: another watcher holds {task} on this pane. "
                f"Collect the task ledger with `{collect}` and read {task} there. Do not close the pane, and do not "
                "send this task to it."), sent=False, close=False)
        # A refusal (5) or a usage or ledger error (2) of watch.py records nothing, but it does not show that the pane
        # holds no other task. A registration that did not end (a timeout or a signal), an exit 0 that this process
        # cannot use (no valid reply, or on macOS no watcher identity that it holds) or another exit (a crash) can
        # leave a row of this run.
        unsure = code not in REG_STOP | {WATCH["usage"]}
        fail("send", "watch.py", stop, out, [pane], (
            "nothing was sent, but the registration did not end or was not confirmed, so the task ledger can hold a "
            f"row of this run: collect the ledger first with `{collect}`." if unsure else
            "nothing was sent, and no task of this run was recorded, but the result does not show that the pane holds "
            "no other task.") + f" Check the pane with `{command('panes.py')}` and "
            f"`{command('last-reply.py', pane['pane_id'])}` before a close or a send. Only when no other task runs "
            "on it, close it with the close command above, or send the task to it one time.", sent=False)
    if not registered:
        print("ledger: the task has no record in the task ledger of the space, so another coordinator cannot "
              "collect it. The flow goes on.", file=sys.stderr, flush=True)
        if duty_options(opts):
            print("then: NOT RECORDED, because the task has no ledger record. Record the next step with "
                  f"`{command('duty.py', 'add', '--kind', 'step', '--text', opts['task'])}` and --then.", flush=True)
        return
    LEDGER.update(key=data["key"], space=data["space"], files=data["files"],
                  watcher=watcher if sys.platform == "darwin" else this_process())
    if isinstance(data.get("duty"), dict):
        DUTY.update(data["duty"])


def ledger_publish(code):
    """Publish the end of this run in the task ledger, one time: exit 0 makes the result ready to collect."""
    key, LEDGER["key"] = LEDGER["key"], None
    if key:
        task_publish(LEDGER["space"], key, {"watcher": LEDGER["watcher"], "exit": code, "at": time.time(),
                                            "send": LEDGER["send"]}, LEDGER["files"])


def report(signum):
    """After a stop signal: stop the running child with its Popen methods, print the panes and the next step, exit."""
    out = ""
    if CHILD is not None:
        CHILD.terminate()
        out = reap(CHILD)
    ledger_publish(128 + signum)
    step, pane = STATE["step"], STATE["pane"]
    code = 128 + signum
    print(f"delegate: stopped by signal {signum} in the step {step}, exit {code}. The task was not sent again.")
    show([pane] if pane else launched(out, STATE["spawn_err"]) if step == "spawn" else [])
    show_then()
    if step is None:
        print("next: nothing was started.")
    elif step == "spawn":
        print("next: nothing was sent. A pane may have started: read the panes with "
              f"`{command('panes.py')}` before a new start.")
    elif step == "send":
        print("next: the delivery is not known, because the stop came during the send. Read the pane with "
              f"`{command('last-reply.py', pane['pane_id'])}`. Do not send the task again.")
    else:
        print(f"next: the task was sent. Wait for the result file with `{STATE['watch']}`. "
              "Do not send the task again.")
    sys.exit(code)


def spawned(out):
    """The JSON line of spawn.py (the last stdout line that is an object), or {}."""
    for line in reversed(out.splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return {}


def verdict(path):
    first = None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                text = MARKERS.sub("", line).strip()
                if text.lower().startswith("verdict"):
                    return text
                if first is None and line.strip():
                    first = line.strip()
    except OSError as exc:
        return f"(cannot read the result file: {exc})"
    return first or "(the result file has no text)"


def append_notes(path, pane, opts):
    when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    model = pane.get("model") or "default"
    thinking = pane.get("thinking") or "default"
    try:  # binary: the earlier content is never decoded, so a file that ends inside a character still gets the line
        # backslashreplace: a path byte that is not UTF-8 is written as an escape and cannot stop the wait
        line = (f"- {when} delegate: {pane['shown']}, {pane.get('harness')} {model}/{thinking}, "
                f"task {opts['task']}, result {opts['result']}\n").encode("utf-8", "backslashreplace")
        with open(path, "a+b") as f:
            f.seek(0, os.SEEK_END)
            if f.tell() > 0:
                f.seek(f.tell() - 1)
                if f.read(1) != b"\n":
                    line = b"\n" + line
            f.write(line)
    except Exception as exc:  # noqa: BLE001 - no error of the notes stops the wait
        print(f"notes: could not append the launch line to {path}: {exc}", file=sys.stderr)


def fail(step, script, code, out, panes=(), nxt=None, sent=True, close=True):
    """Print the output of the failed step, the panes (with their close commands unless close is False) and the next
    step; exit with the code of the step."""
    if out and out.strip():
        print(out.rstrip())
    if code is None:
        code = EXIT["error"]
        print(f"{STEP}{step} did not end within its time and was stopped, exit {code} ({script}).")
    elif code < 0:
        code = 128 - code
        print(f"{STEP}{step} ended by signal {code - 128}, exit {code} ({script}).")
    else:
        print(f"{STEP}{step} ended with exit {code} ({script}).")
    show(panes, close)
    show_then()
    if nxt:
        print(f"next: {nxt}" + (" Do not send the task again." if sent else ""))
    sys.exit(code)


def sent_state(out):
    """On exit 4 (and exit 2 of the handoff guard) of ask.py: "not_sent", "blocked" (sent, then stopped), or None when
    ask.py printed neither line."""
    for line in (out or "").partition(TAIL)[0].splitlines():  # the screen tail can quote any text
        if line.startswith(NOT_SENT):
            return "not_sent"
        if line.startswith(BLOCKED):
            return "blocked"
    return None


def main():
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGHUP, on_signal)
    STOP["armed"] = True
    try:
        try:
            flow()
        finally:
            sys.stdout.flush()  # a stop during the last write of the output is still reported
            STOP["armed"] = False
    except Stopped as stop:
        report(stop.signum)


def flow():
    require_backend("delegate", core=True)
    opts, extra = parse(sys.argv[1:])
    duty_check(opts)

    # spawn
    argv = ["spawn.py"]
    for key in SPAWN_OPTIONS:
        if opts.get(key) is not None:
            argv += [f"--{key}", opts[key]]
    argv += [f"--{key}" for key in FLAGS if opts.get(key)]
    if extra:
        argv += ["--", *extra]
    STATE["step"] = "spawn"
    code, out = run(argv, timeout=SPAWN_TIMEOUT, keep_err=STATE["spawn_err"])
    pane = spawned(out)
    address = pane.get("pane_id")
    if address:
        STATE["pane"] = named(pane)
        print(f"started: {pane['shown']}", flush=True)
    if code != 0 or not address:
        if address and code == EXIT["blocked"]:
            nxt = ("the pane stopped at a startup question. Show it to the user. After the decision, send the task "
                   f"one time with `{command('ask.py', address, '--file', opts['task'])}`, or close the pane.")
        elif address and code is not None:
            nxt = "nothing was sent. Read the error of spawn.py above."
        else:  # a timeout, or no final JSON: the output that has arrived can name a pane, and more can exist
            nxt = ("nothing was sent. A pane may have started: read the panes with "
                   f"`{command('panes.py')}` before a new start.")
        fail("spawn", "spawn.py", code if code != 0 else EXIT["error"], out,
             [pane] if address else launched(out, STATE["spawn_err"]), nxt, sent=False)

    if os.environ.get("HC_TERMINAL_ID") and not duty_options(opts):
        print("then: no next step is recorded for this task (--then).", flush=True)
    ledger_register(pane, opts)
    try:
        send_and_wait(address, pane, opts)
    except SystemExit as end:
        ledger_publish(end.code if isinstance(end.code, int) else EXIT["error"])
        raise
    ledger_publish(0)


def send_and_wait(address, pane, opts):
    # send: one time only
    watch = command("watch.py", "--pane", address, "--file", opts["result"], "--timeout", opts["timeout"], "--blocked")
    reread = command("last-reply.py", address)
    STATE["watch"] = watch
    STATE["step"] = "send"
    ledger = ["--task", LEDGER["key"], "--space", LEDGER["space"]] if LEDGER["key"] else []
    code, out = run(["ask.py", address, "--file", opts["task"], "--timeout", str(SEND_TIMEOUT), *ledger],
                    timeout=SEND_TIMEOUT + GRACE)
    LEDGER["send"] = task_send_state(out)
    if opts.get("notes"):
        append_notes(opts["notes"], pane, opts)
    if code not in (ASK["reply"], ASK["timeout"]):
        unknown = f"the delivery is not known. Read the pane with `{reread}`."
        sent = code not in (ASK["busy"], ASK["api_error"])
        if code is None or code < 0:
            nxt = unknown
        elif code == ASK["blocked"]:
            state = sent_state(out)
            if state == "not_sent":
                sent = False
                nxt = ("nothing was sent: the pane waited on a question or an approval. Show the screen text to the "
                       "user; do not answer it yourself. After the decision, send the task one time with "
                       f"`{command('ask.py', address, '--file', opts['task'])}`, or close the pane.")
            elif state == "blocked":
                nxt = ("the task was sent. In a space with auto-approval on, the watcher answers agy permission "
                       f"cards: wait for the result file with `{watch}` now. Else show the screen text to the user; do "
                       f"not answer it yourself. After the decision, wait for the result file with `{watch}`.")
            else:
                nxt = unknown
        elif code == GUARD and sent_state(out) == "not_sent":
            sent = False  # the guard refused before any text went in; the ledger row says not_sent
            nxt = ("nothing was sent: the handoff guard of ask.py refused the send (a handoff retired this coordinator "
                   "or is pending). The coordinator that owns the work " + (
                       f"collects the task ledger and follows the decision of task {LEDGER['key']}."
                       if LEDGER["key"] else "sends the task one time as a new task, or closes the pane."))
        else:
            nxt = {
                ASK["busy"]: f"nothing was sent. Wait with `{command('ask.py', address, '--wait-only')}`, then send "
                             "the task one time with ask.py.",
                ASK["no_turn"]: "read the screen of the pane before any other input.",
                ASK["api_error"]: f"read the work of the pane first with `{reread}` and its commits. Do not send the "
                                  "task to this pane again. A start of the task in a new pane is a separate decision: "
                                  "a new pane does not prove that the work did not happen.",
            }.get(code, f"read the error of ask.py and the pane with `{reread}`.")
        fail("send", "ask.py", code, out, [pane], nxt, sent=sent)

    # wait
    STATE["step"] = "wait"
    code, out = run(["watch.py", "--pane", address, "--file", opts["result"], "--timeout", str(opts["timeout"]),
                     "--blocked", *ledger], timeout=opts["timeout"] + GRACE)
    if code != 0:
        nxt = {
            EXIT["timeout"]: f"the result file is not ready yet. Run watch.py again with the same file: `{watch}`.",
            EXIT["blocked"]: "show the screen text to the user; do not answer it yourself. "
                             f"After the decision, wait again with `{watch}`.",
        }.get(code, f"read the error of watch.py, then wait with `{watch}`.")
        fail("wait", "watch.py", code, out, [pane], nxt)

    STATE["step"] = "done"
    print(f"result: {opts['result']}")
    print(f"verdict: {verdict(opts['result'])}")
    show_then()
    show([pane])


if __name__ == "__main__":
    main()
