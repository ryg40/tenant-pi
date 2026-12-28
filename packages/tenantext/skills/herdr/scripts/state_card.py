#!/usr/bin/env python3
"""Print the state card of a coordinator (herdr-core): what is open and what limits it, read from the sources.

Usage: state_card.py [--parts FILE]

It only reads, and writes no file: redirect the output into the session folder. In a task pane, the card is that of the
live coordinator of the pane.

The card has one row `- ID [kind] text` for each thing. Page one has 9500 characters as its target: what does not fit goes
to page two, below it in the same output, and page one names each such row. A source or a row that was not read says so.
--parts    a file with one or both parts of the coordinator, below the headings "## Next step" (the step with its object,
           its condition and what not to do; at most 1000 characters) and "## Only in this conversation" (at most 3000).

Exit codes (contract.json, `state_card`): 0 done, also when a source was not read | 2 usage, a refused input file, or no pane
of the Herdr app: no card.
"""
import sys

sys.dont_write_bytecode = True  # it writes no file, also no __pycache__

import argparse  # noqa: E402
import collections  # noqa: E402
import concurrent.futures  # noqa: E402
import contextlib  # noqa: E402
import errno  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
import unicodedata  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import model_table  # noqa: E402
import owner_words  # noqa: E402
import permissions  # noqa: E402
import spawn  # noqa: E402
import watch  # noqa: E402
from _common import (CONTRACT, DUTY_KINDS, STATE_DIR, TASK_FINAL, LedgerError, core_get, core_harness,  # noqa: E402
                     core_project, core_record, core_terminals, duty_damage, duty_rows, ledger_path, ledger_read, require_backend)
from handoff import start_folder  # noqa: E402

EXIT = {name: entry["code"] for name, entry in CONTRACT["state_card"]["exit"].items()}
PAGE_CHARS = 9500
FILE_MAX = 1024 * 1024
GIT_SECONDS = 4
OWN_PARTS = {"Next step": 1000, "Only in this conversation": 3000}
QUESTIONS, LIMITS, DUTIES = "Open questions to the owner", "Limits and decisions", "Other open duties"
TASKS, GIT, ROLES, ORDERS = "Open tasks", "Git", "Role models of the owner in force", "Open standing orders"
PERMITTED = ("Permissions: only the defaults of the file. Later limits and standing orders win. Each push needs "
             "`permissions.py --push <remote>` before it")
# What moves to page two: the first kind first, and of one kind the first row first. Another kind stays on page one.
MOVES = ("lesson", "worktree", "order", "wait", "step", "word", "task", "decision", "question", "limit", "damaged")
HIDDEN = "[hidden: it can be a secret]"
REST = "[hidden to the end of the line: it can be a secret. Read the source]"
# The end of a secret cannot be found with certainty, so what follows its name is hidden to the end of the line.
KEY_BLOCK = re.compile(r"(PRIVATE KEY(?: BLOCK)?-----).*", re.S)
SENTENCE = re.compile(r"(?i)(password|passwd|passphrase)(?![\w-])(?:\s+is\s+)?.*")  # only with a digit or a key block
NAMED = re.compile(
    r"((?:(?i:api[_-]?key|private[_-]?key|access[_-]?key|token|password|passwd|passphrase|pwd|secret|authorization|bearer)"
    r"|(?i:_KEY|_PASS))[\"']?\s*[:=]\s*|(?i:(?:-|(?<!\w))-(?:password|passwd|token|secret|api-key)|\bbearer)\s+)\S.*")
KNOWN = re.compile(r"(?:gh[pousr]_|github_pat_|glpat-|\bsk-|hvs\.)[\w-]{16}|xox[abeprs]-[\w-]{10}|eyJ[\w-]{10}|A[KS]IA[0-9A-Z]{16}")


class CardRefused(ValueError):
    """An input file that cannot be used: no card is printed."""


class NotRead(Exception):
    """The cause, in words of this script, why a source or a row was not read."""


def cut(found):
    """The name of a secret and the mark. An "@" in the same word stays, because it ends the login of a URL."""
    return found[1].rstrip() + "@" * ("@" in found[0][len(found[1]):].partition(" ")[0]) + " " + REST


def clean_word(found):
    if KNOWN.search(found[0]):
        return HIDDEN
    start, scheme, rest = found[0].partition("://")
    return start + scheme + HIDDEN + rest.rpartition("@")[2] if "@" in rest else found[0]


def clean(text):
    """The one filter of the output, for one text at a time: a row, an ID or a part of the coordinator."""
    text = SENTENCE.sub(lambda found: cut(found) if re.search(r"\d|PRIVATE KEY", found[0]) else found[0],
                         KEY_BLOCK.sub(cut, text))
    return re.sub(r"\S+", clean_word, NAMED.sub(cut, text))


def flat(text):
    """`text` on one line: no text of a row can look like a line of the card."""
    return " ".join(str("" if text is None else text).split())


def cause_of(exc):
    """The cause of a failed read. The text of an exception can quote the source, so only a known one is shown."""
    if isinstance(exc, NotRead):
        return str(exc)
    if isinstance(exc, LedgerError):
        return "the ledger is damaged or not private: duty.py list names the cause"
    if isinstance(exc, model_table.TableError):
        return "the model table is not valid: model_table.py names the cause"
    if isinstance(exc, OSError) and exc.errno:
        return "it is a link" if exc.errno == errno.ELOOP else os.strerror(exc.errno)
    return f"it is damaged ({type(exc).__name__})"


def utc(at=None):
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))
    except (TypeError, ValueError, OverflowError, OSError):
        return "an unknown time"


class Row(collections.namedtuple("Row", "kind name text unread", defaults=(False,))):
    """One line `- ID [kind] text`. `unread`: it shows less than its source, and its text says why."""

    @property
    def id(self):
        return clean(flat(self.name)) or "(empty)"

    def line(self):
        return f"- {self.id} [{self.kind}{', not read' if self.unread else ''}] {clean(flat(self.text))}"


def read_file(path):
    """The bytes of a regular file of this user, None without a file. A link or another file raises OSError."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > FILE_MAX:
            raise NotRead(f"it is no regular file of this user with at most {FILE_MAX} bytes")
        return f.read()


def input_file(path, what):
    try:
        raw = read_file(path)
        if raw is None:
            raise NotRead("there is no such file")
        return raw.decode("utf-8")
    except (OSError, UnicodeError, NotRead) as exc:
        raise CardRefused(f"cannot read {what} {path}: {cause_of(exc)}") from None


def own_parts(path):
    """{heading: text} of the parts of the coordinator. A text over its limit is refused with its count."""
    found, name = {None: []}, None
    for line in input_file(path, "the parts of the coordinator").splitlines() if path else ():
        heading = line[3:].strip() if line.startswith("## ") else None
        if heading in OWN_PARTS:
            if heading in found:
                raise CardRefused(f"{path} has the heading \"## {heading}\" two times")
            name = heading
            found[name] = []
        else:
            found[name].append(line)
    if path and (len(found) == 1 or "".join(found[None]).strip()):
        raise CardRefused(f"{path} needs its text below the headings " + " and ".join(f'"## {n}"' for n in OWN_PARTS))
    parts = {name: "\n".join(found.get(name, ())).strip() for name in OWN_PARTS}
    for name, text in parts.items():
        if len(text) > OWN_PARTS[name]:
            raise CardRefused(f"the part \"{name}\" has {len(text)} characters; the limit is {OWN_PARTS[name]}")
    return {name: text for name, text in parts.items() if text}


# ---------------------------------------------------------------------------
# The sources. Each reader gives its rows. A row that cannot be read stays, with its cause, and hides no other one.
# ---------------------------------------------------------------------------
def coordinator_of(me, space):
    """The terminal that the card is about: `me`, or for a task pane its live coordinator in the same space. After a handoff
    that is the only live coordinator of the space."""
    def leads(terminal):
        return (terminal.get("state") == "live" and (terminal.get("labels") or {}).get("herdr.space") == space
                and (core_record(terminal) or {}).get("role") == "coordinator")
    if leads(me):
        return me
    state, owner = core_get((core_record(me) or {}).get("owner_pane_id"))
    if state == "ok" and leads(owner):
        return owner
    found = [terminal for terminal in core_terminals(space) or () if leads(terminal)]
    return found[0] if len(found) == 1 else me


def address_rows(me, space):
    role = (core_record(me) or {}).get("role")
    known = role == "coordinator"
    return [Row("address", me["address"], f"{me.get('name') or 'no name'}, {role or 'no role'}, harness "
                f"{core_harness(me) or 'not known'}, space {space}"
                + ("" if known else ". Not one live coordinator was found, so this is the card of the calling pane"), not known)]


class GitFault(NotRead):
    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code


def git(folder, *args):
    """The output of a git command that writes nothing and starts no file monitor."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        run = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", folder, *args],
                             capture_output=True, text=True, errors="replace", timeout=GIT_SECONDS,
                             stdin=subprocess.DEVNULL, env=dict(env, LC_ALL="C"))
    except subprocess.TimeoutExpired:
        raise GitFault(f"git {args[0]} took more than {GIT_SECONDS} seconds") from None
    if run.returncode:
        raise GitFault(f"git {args[0]} ended with exit {run.returncode}", run.returncode)
    return run.stdout


def tree_state(path):
    """(text, unread) of the files of a worktree."""
    try:
        changed = len(git(path, "status", "--porcelain", "--untracked-files=normal").splitlines())
    except GitFault as exc:
        return f"state not read: {exc if os.path.isdir(path) else 'its folder is gone'}", True
    return f"{changed} changed files" if changed else "clean", False


def names_tree(text, branch, path):
    """True when the text of a duty or a task names the worktree: its branch or folder, or the topic of the branch (two or
    more words after the first one, as `state-card` of `topic/ops-state-card`). The last part of a branch name can be a
    normal word, so it counts only beside the word "branch" or as `topic/<name>`."""
    last = branch.rsplit("/", 1)[-1]
    topic = last.partition("-")[2]
    words = [w for w in (branch if "/" in branch else "", os.path.basename(path), topic if "-" in topic else "") if w]
    name, gap = rf"(?<![\w/-]){re.escape(last)}(?![\w/-])", r"[\s\"'`:]{1,4}"
    return any(re.search(rf"(?<!\w){re.escape(word)}(?![\w-])", text) for word in words) or bool(re.search(
        rf"\b[Bb]ranch{gap}{name}|{name}{gap}[Bb]ranch\b|(?<![\w/-])topic/{re.escape(last)}(?![\w/-])", text))


def integration_row(folder):
    try:
        try:
            branch = git(folder, "config", "--get", "kit.integration").strip()
        except GitFault as exc:
            if exc.code != 1:  # 1: the setting is absent, so the rule of the coordinator role applies
                raise
            branch = "main"
        full = f"refs/heads/{branch}"  # git also gives each ref below this name
        found = [line.split("\t") for line in git(
            folder, "for-each-ref", "--format=%(refname)%09%(objectname)%09%(upstream:short)%09%(upstream:track,nobracket)",
            full).splitlines()]
        ref = next((fields[1:] for fields in found if fields[0] == full), None)
        if ref is None:
            raise NotRead(f"there is no local branch {branch!r}")
    except NotRead as exc:
        return Row("git", "integration", f"integration branch not read: {exc}", True)
    commit, upstream, track = ref
    return Row("git", "integration", f"integration branch {branch} at {commit}, " + (
        f"against {upstream} of the last fetch: {track or 'equal'}" if upstream else "with no upstream to compare with"))


def git_rows(folder, texts):
    """The repository, the integration branch, and the worktrees that `texts` ({name: text} of the open duties and tasks,
    None when not read) name."""
    trees = []
    for block in git(folder, "worktree", "list", "--porcelain").strip().split("\n\n"):
        tree = dict((line.split(" ", 1) + [""])[:2] for line in block.splitlines())
        path = tree["worktree"]
        branch = tree.get("branch", "").removeprefix("refs/heads/") or f"{path}(detached)"
        trees.append((branch, tree.get("HEAD", "")[:12] or "none", path))
    named = [(tree, [name for name, text in (texts or {}).items() if names_tree(text, tree[0], tree[2])]) for tree in trees[1:]]
    named = [item for item in named if item[1]]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        states = list(pool.map(tree_state, [trees[0][2], *(tree[2] for tree, _ in named)]))
    branch, commit, path = trees[0]
    rows = [Row("git", "repository", f"{path}, branch {branch} at {commit}, {states[0][0]}", states[0][1]), integration_row(folder)]
    for ((branch, commit, path), names), (state, unread) in zip(named, states[1:]):
        rows.append(Row("worktree", branch, f"at {commit}, {state}, {path} | named by {', '.join(names)}", unread))
    if texts is None:
        rows.append(Row("git", "worktrees", f"{len(trees) - 1} worktrees not checked: the open duties and tasks are not read", True))
    elif rest := len(trees) - 1 - len(named):
        rows.append(Row("git", "worktrees", f"{rest} more worktrees that no open duty or task names: see git worktree list"))
    return rows


def is_time(value):
    return type(value) in (int, float)


def whole_task(key, task):
    """True when the task has each field that its row needs."""
    owner = task.get("owner") if isinstance(task, dict) else None
    return (isinstance(owner, dict) and bool(owner.get("address")) and task.get("key") == key and bool(task.get("pane"))
            and is_time(task.get("registered_at")) and is_time(task.get("deadline")))


def open_tasks(data):
    """The tasks that are not final, also the damaged ones."""
    rows = [(key, task) for key, task in data["tasks"].items() if not (isinstance(task, dict) and task.get("state") in TASK_FINAL)]
    return sorted(rows, key=lambda row: row[1]["registered_at"] if whole_task(*row) else 0)


def open_duties(data):
    """The open rows of the duty book. A damaged book gives none here: its own sections name the cause."""
    rows = data.get("duties", {})
    return {name: row for name, row in duty_rows(data).items() if not row.get("closed")} if isinstance(rows, dict) else {}


def task_text(key, task, sound, me, space, get, duties):
    """(text, unread) of one open task as watch.py --follow judges it, on a copy of the row. A finished task with a missing
    or refused proof is not read."""
    if not whole_task(key, task):
        raise NotRead("its row in the ledger file is damaged")
    if task.get("state") not in ("requested", "sent", "blocked", "ready"):
        raise NotRead("its state is not known")
    view, kind, need = watch.follow_need(task, time.time(), key, space, get, lambda: watch.shared_results(sound, {}, get))
    fields = [f"{task.get('pane')} {(kind or 'running').replace(':', '-')}, {task.get('name') or 'no name'}, "
              f"{task.get('role') or 'no role'}", need or f"deadline {utc(task.get('deadline'))}"]
    owner, outcome = (task.get("owner") or {}).get("address"), view.get("outcome") or {}
    if outcome:
        fields.append(f"outcome {outcome.get('id')}, exit {outcome.get('exit')}")
    if task.get("result"):
        fields.append(f"result {task['result']}")
    if owner != me["address"]:
        fields.append(f"started by {owner}")
    names = [name for name, row in duties.items() if key in (row.get("tasks") or ())]
    return " | ".join(fields + ([f"duty {', '.join(names)}"] if names else [])), (kind or "").startswith("refused:")


def task_rows(data, me, space):
    get, sound, rows = watch.cached_get(), {}, []
    for key, task in data["tasks"].items():
        with contextlib.suppress(Exception):  # a damaged row is named below, and must not stop the check of another one
            watch.result_path(task)
            sound[key] = task
    for key, task in open_tasks(data):
        try:
            rows.append(Row("task", key, *task_text(key, task, sound, me, space, get, open_duties(data))))
        except (Exception, SystemExit) as exc:
            rows.append(Row("task", key, f"not read: {cause_of(exc)}. See watch.py --show {key}", True))
    return rows


def unsorted(row):
    """True for a hook note that is not sorted. Its text is a typed text of a transcript: only its ID is shown."""
    return row.get("kind") == "word" and bool(row.get("auto"))


def duty_row(name, row):
    """One open duty, with the text that duty.py list gives."""
    if unsorted(row):
        return Row("word", name, f"a typed text that is not sorted: see duty.py list {name}")
    return Row(row["kind"], name, flat(row["text"]) + "".join(
        f" | {field}: {flat(row[field])}" for field in ("then", "until") if row.get(field))
        + (" | from a hook: no proof" if row.get("auto") else ""))


def duty_items(data, kinds):
    rows = [(name, row) for name, row in open_duties(data).items() if row.get("kind") in kinds and (row.get("text") or "").strip()]
    rows.sort(key=lambda item: (kinds.index(item[1]["kind"]), item[1].get("at") or 0))
    return [duty_row(name, row) for name, row in rows]


def damaged_rows(data):
    causes = dict.fromkeys(duty_damage(data), "its fields are damaged")
    for name, row in open_duties(data).items():
        if row.get("kind") not in DUTY_KINDS:
            causes[name] = "its kind is not known"
        elif not (row.get("text") or "").strip():
            causes[name] = f"the {row['kind']} has no text"
    return [Row("damaged", name, f"{why}: repair the row in the ledger file by hand", True) for name, why in sorted(causes.items())]


def missed_rows(space):
    """The texts that got no row, and each bad file among them, which missed() leaves out."""
    folder = owner_words._missed_dir(space)
    try:
        files = {name for name in os.listdir(folder) if name.endswith(".json")}
    except FileNotFoundError:
        return []
    notes = owner_words.missed(space)
    bad = [name for name in sorted(files - {f"{note['id']}.json" for note in notes}) if os.path.lexists(os.path.join(folder, name))]
    return [Row("word", note["id"], f"a typed text of {utc(note['at'])} is not in the book: see duty.py list") for note in notes] + [
        Row("damaged", name.removesuffix(".json"), f"the note of a typed text is damaged: look at missed-words/{name} beside "
            "the ledger", True) for name in bad]


def role_rows(me, own):
    """The role models in force, as spawn.py finds them. A source that spawn.py would skip in silence is named here."""
    if not own:
        raise NotRead("the newest choice shows only in the pane of the coordinator: run this script there")
    caller = spawn.caller_coordinator(me)
    if caller is None:
        raise NotRead(f"{me['address']} has no coordinator record")
    record, info, _, _ = caller
    harness = info.get("agent") or record.get("harness")
    spawn.TABLE = model_table.load()
    rows, chosen = [], []
    path = spawn.caller_transcript(info, "pi" if harness == "pi-bolt" else harness)
    if not path or spawn.transcript_sources(path) is None:
        rows.append(Row("role", "transcript", "the transcript is not found or not readable, so a newer choice can be missing", True))
    for name, file, needs in (("handoff-file", record.get("handoff_file"), str),
                              ("start-notice", os.path.join(STATE_DIR, spawn.NOTICE_RECORD), json.loads)):
        try:
            if file and (name == "handoff-file" or os.path.lexists(file)):
                with open(file, encoding="utf-8") as f:
                    needs(f.read())
        except (OSError, ValueError) as exc:
            rows.append(Row("role", name, f"not read: {cause_of(exc)}, so a choice can be missing", True))
    for coordinator in (True, False):
        source = spawn.role_models_in_force(me, coordinator=coordinator)
        if not source:
            continue
        chosen.append(f"{source['kind']} of {utc(source['time'] or 0)}, {source['where']}")
        for role, inputs in source["roles"].items():
            if (role == "coordinator") == coordinator:
                inputs = model_table.normalize_inputs(spawn.TABLE, inputs)  # as spawn.py does before its check
                bad = bool(inputs.get("unusable"))
                rows.append(Row("role", role, "the choice does not read: look at its source" if bad else ", ".join(
                    f"{key} {inputs[key]}" for key in ("harness", "account", "model", "thinking") if inputs.get(key))
                    + (" (also for the scout)" if role == "researcher" and "scout" not in source["roles"] else ""), bad))
    return rows + [Row("role", f"source-{number}", text) for number, text in enumerate(dict.fromkeys(chosen), 1)]


def orders_path():
    return os.path.join(os.path.dirname(permissions.permissions_path()), "orders.jsonl")


def is_order(row):
    """The rules of isOrder in packages/commandr/orders.mjs: change both together."""
    def name(value):
        return (isinstance(value, str) and value.strip() == value != ""
                and not any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in value))

    def names(value):
        return isinstance(value, list) and all(map(name, value))
    return (isinstance(row, dict) and name(row.get("id")) and isinstance(row.get("at"), str) and name(row.get("text"))
            and row.get("state") in ("open", "replaced", "ended")
            and (row.get("scope") == "all" or names(row.get("scope")) and bool(row["scope"]))
            and all(key not in row or names(row[key]) for key in ("machines", "replaces"))
            and ("from" not in row or name(row["from"])))


def read_orders():
    """({id: order} in its last valid state, [numbers of the damaged lines]), as readOrders in orders.mjs."""
    orders, broken = {}, []
    for number, line in enumerate((read_file(orders_path()) or b"").decode("utf-8", "replace").split("\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, parse_constant=model_table._no_constant)
        except (ValueError, RecursionError):
            row = None
        if is_order(row):
            orders[row["id"]] = row
        else:
            broken.append(number)
    for following in list(orders.values()):
        for name in following.get("replaces", ()):
            old = orders.get(name)
            if old and old["state"] == "open" and name != following["id"] and old.get("from") == following.get("from"):
                orders[name] = dict(old, state="replaced")
    return orders, broken


def order_rows(me, root):
    """The open orders of this space or repository. `root` is the folder of the repository, None when it was not read."""
    orders, broken = read_orders()
    rows = [Row("order", f"line-{number}", f"line {number} of the file holds no valid order", True) for number in broken]
    names, elsewhere = {core_project(me), *([os.path.basename(root)] if root else [])}, []
    for order in sorted(orders.values(), key=lambda order: order["at"]):
        if order["state"] != "open":
            continue
        here = order["scope"] == "all" or bool(names & set(order["scope"]))
        if not here and root:
            elsewhere.append(order["id"])
            continue
        rows.append(Row("order", order["id"], f"{order['at']}" + (f" from {order['from']}" if order.get("from") else "") + ": "
                        + ("" if here else "scope not read: check before you act: ") + order["text"], not here))
    return rows + ([Row("order", "other-projects", f"not for this space: {', '.join(elsewhere)}")] if elsewhere else [])


def permission_rows():
    found, cause = permissions.load()
    if cause and cause.startswith(f"{permissions.permissions_path()} is broken"):
        raise NotRead("the file is broken, so it permits nothing: permissions.py names the cause")
    return [Row("permission", key, text) for key, text in (
        ("merge", found.get("merge") and "after an approved review: merge into the integration branch"),
        ("push_to", found.get("push_to") and f"after an approved review: push to a remote below {', '.join(found['push_to'])}"),
        ("install_on", found.get("install_on") and f"after an approved review: install on {', '.join(found['install_on'])}")) if text]


Part = collections.namedtuple("Part", "title source rows cause")  # rows None: not read, for the cause


def read_part(title, source, read):
    """One part of the card. Each fault of the reader, also an exit of a shared function, becomes the cause."""
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            rows, cause = read(), None
    except (Exception, SystemExit) as exc:
        rows, cause = None, cause_of(exc)
    return Part(title, f"{source}, read {utc()}", rows, cause)


def main_checkout(folder):
    try:
        return os.path.dirname(git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir").rstrip("\n"))
    except NotRead:
        return None


def sections(me, space, folder, own, parts):
    """The parts of the card about the terminal `me` in their order. The ledger is read one time."""
    problem, data, texts, ledger = None, None, None, ledger_path(space)
    try:
        data = ledger_read(space, tolerate_bad_tasks=True)  # task_rows names a damaged task
        texts = {f"duty {name}": " ".join(str(row.get(key) or "") for key in ("id", "text", "then", "until"))
                 for name, row in open_duties(data).items() if not unsorted(row)}
        texts.update((f"task {key}", " ".join(str(task.get(field) or "") for field in ("name", "label", "result")))
                     for key, task in open_tasks(data) if isinstance(task, dict))
        if not isinstance(data.get("duties", {}), dict):
            texts = None
    except Exception as exc:
        problem = exc
    root = main_checkout(folder)
    book = "duty book" + ("" if os.path.lexists(ledger) else " (there is no ledger file)")

    def of_ledger(read):
        def run():
            if data is None:
                raise problem
            duty_rows(data) if read is not tasks else None  # a damaged book is refused, never empty
            return read()
        return run

    def tasks():
        return task_rows(data, me, space)
    orders, permitted = orders_path(), permissions.permissions_path()
    absent = {path: "" if os.path.lexists(path) else " (there is no such file)" for path in (orders, permitted)}
    return [read_part("Own address", "hc get and the pane record", lambda: address_rows(me, space))] + [
        Part(title, "the coordinator", text, None) for title, text in parts.items()] + [
        read_part(QUESTIONS, f"{book} in {ledger}", of_ledger(lambda: duty_items(data, ("question",)))),
        read_part(LIMITS, book, of_ledger(lambda: damaged_rows(data) + duty_items(data, ("limit", "decision")))),
        read_part(TASKS, "task ledger and hc get", of_ledger(tasks)),
        read_part(DUTIES, book, of_ledger(lambda: duty_items(data, ("step", "wait", "word", "lesson")) + missed_rows(space))),
        read_part(GIT, f"git in {folder}", lambda: git_rows(folder, texts)),
        read_part(ROLES, "the sources of spawn.py", lambda: role_rows(me, own)),
        read_part(ORDERS, orders + absent[orders], lambda: order_rows(me, root)),
        read_part(PERMITTED, permitted + absent[permitted], permission_rows)], root


# ---------------------------------------------------------------------------
# The two pages
# ---------------------------------------------------------------------------
def page_text(head, parts):
    lines = [head]
    for title, source, rows, cause in parts:
        lines += ["", f"## {title}", f"Source: {clean(source)}."]
        if isinstance(rows, str):  # a part of the coordinator: cleaned as a whole, because a secret can fill more lines
            lines += [f"> {line}".rstrip() for line in clean(rows).splitlines()]
        else:
            lines += [f"not read: {clean(cause)}"] if rows is None else [row.line() for row in rows] or [cause or "none"]
    return "\n".join(lines).encode("utf-8", "replace").decode() + "\n"


def render(address, space, parts, root=None):
    """The text of the card. A row that moves to page two is named on page one."""
    head = (f"# State card of {address} in the space {space}\nWritten {utc()} by state_card.py. It shows its sources at that "
            "time: check a value that can have changed before you act on it.")
    if root:  # the root of the repeated paths stands one time
        within = re.compile(re.escape(root) + r"(?=/)")
        named = [part._replace(source=within.sub("$REPO", part.source), rows=part.rows if not isinstance(part.rows, list) else [
            row._replace(text=within.sub("$REPO", flat(row.text))) for row in part.rows]) for part in parts]
        if named != parts:
            parts, head = named, f"{head}\n$REPO = {root}"
    head = "\n".join(map(clean, head.split("\n")))
    found = [(MOVES.index(row.kind), part, number, row) for part, (_, _, rows, _) in enumerate(parts)
             for number, row in enumerate(rows if isinstance(rows, list) else ()) if row.kind in MOVES]
    found.sort(key=lambda item: item[:3])
    moved = []

    def split(on_second):
        gone = {(part, number) for _, part, number, _ in moved}
        return [part if not isinstance(part.rows, list) else part._replace(rows=[
            row for number, row in enumerate(part.rows) if ((index, number) in gone) == on_second],
            cause="all rows are on page two" if part.rows else None) for index, part in enumerate(parts)]

    def first():
        names = {}
        for _, _, _, row in moved:
            names.setdefault(row.kind, []).append(row.id)
        told = [f"On page two, {kind}: {', '.join(names[kind])}" for kind in reversed(MOVES) if kind in names]
        return page_text("\n".join([head, *(["", "**Page two must be read: below in this output**", *told] if told else [])]), split(False))
    text = first()
    while len(text) > PAGE_CHARS and found:
        moved.append(found.pop(0))
        text = first()
    if moved:
        text += "\n" + page_text(clean(f"# Page two of the state card of {address}"), [
            part for part in split(True) if isinstance(part.rows, list) and part.rows])
    return text


def main():
    parser = argparse.ArgumentParser(prog="state_card.py", description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--parts")
    parts = own_parts(parser.parse_args().parts)
    sys.stdout.reconfigure(encoding="utf-8")
    caller, space = watch.caller(require_backend("state_card", core=True))
    me = coordinator_of(caller, space)
    own = me["address"] == caller["address"]
    folder = start_folder({"backend": "core", "record": me}, me["address"]) if own else me.get("cwd") or os.sep
    found, root = sections(me, space, folder, own, parts)
    print(render(me["address"], space, found, root), end="")
    return EXIT["done"]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CardRefused as refused:
        watch.fail(clean(f"{refused}. No card was made."), EXIT["usage"])
