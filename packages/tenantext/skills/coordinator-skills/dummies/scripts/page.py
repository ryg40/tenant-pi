#!/usr/bin/env python3
"""Keep the human session log of a project: one local file, the newest entry first.

In a Git repository the log is `.local/DUMMIES.md` of the main checkout, also for a
call from a worktree. The file stays out of commits: before a write, `add` makes sure
that `info/exclude` of the shared Git directory has the line `/.local/DUMMIES.md`, and
that Git ignores the path. A file that Git tracks stops the write.
Outside a Git repository the log is
`<XDG_CONFIG_HOME or ~/.config>/dummies-skill/logs/<project>/DUMMIES.md`.
Only the user can read the file (mode 0600). The script uses no network.

Usage: page.py add    --summary TEXT [--again] [options] < BODY
       page.py recent [--entries N] [--lines N] [options]
       page.py check  [options]

    add      add one entry directly below the entries heading. The body comes from
             standard input. The script makes the heading, and it makes the file when
             it is absent. It reads the file back and proves that each older entry is
             unchanged. One session writes at a time: another one waits
    recent   print the summary input: the newest entry, and the label lines of each
             older one that say what is important, what is open and what is next
    check    check the log against the contract

Options: --project SLUG    the name of the project, only outside a Git repository.
                           It is necessary there
         --harness pi|claude|agy
                           the harness, when the script cannot detect it
         --model TEXT, --session ID
                           only for `add`: the session data, when the script cannot
                           read it. `add` needs a session identifier. An agy session
                           gives both itself
The variable DUMMIES_NOW (an ISO time) replaces the clock. It is for tests only:
when it is set, each heading has that time and not the time of the write.

With the log off (`state.py log off`), `add` writes nothing, prints
`log: off, no entry` and exits 0. A new file takes the zone of the system clock.

Exit codes: 0 done; 1 a fault of the script; 2 wrong arguments or a refused
input; 3 the file cannot be read or written, or Git can put it into a commit;
5 the session has an entry already; 6 the file is absent; 8 the file does not
follow the contract; 9 the write is not proven. After each `add` and each failure,
a line `page.py: next: ...` on standard error says what the agent does now (NEXT
below).
Python 3.11 standard library only.
"""
import argparse
import contextlib
import datetime
import fcntl
import glob
import json
import os
import re
import sys
import time

# A run of the script leaves no cache directory in the skill directory.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dummies_lib import (EDITION_HARNESSES, LOG_IN_REPOSITORY, Stop, detect_harness, edition_harness, git,  # noqa: E402
                         harness_options, herdr_agent, home, local_log_path, log_state, main_checkout, short, slug,
                         write_text)

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(SKILL_DIR, "page-template.md")
LOCK_SECONDS = 60
ENTRIES_HEADING = "## Session entries"
PLACEHOLDER = "No entry yet."
LABELS = ("Important", "Open", "Next", "Goal")
# The labels of an entry in the old form. `check` and `recent` read such an entry; `add` writes the new form only.
OLD_LABELS = ("Goal", "Executed", "Relevance", "Effects", "Next")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
AGENTS = {"claude": "Claude Code", "pi": "Pi", "agy": "Antigravity"}
SUMMARY_WORDS = 12
ZONE = re.compile(r"(?P<label>[A-Za-z][A-Za-z0-9_/+:-]{0,31}) \(UTC(?P<sign>[+-])(?P<hours>[0-9]{2}):(?P<minutes>[0-9]{2})\)")
HEADING = re.compile(
    r"### (?P<month>%s) (?P<day>[0-9]{1,2}), (?P<year>[0-9]{4}), (?P<hour>[0-9]{1,2}):(?P<minute>[0-9]{2}) "
    r"(?P<half>AM|PM) (?P<zone>\S+) \| Agent: (?P<agent>[^|]+?) \| Model: (?P<model>[^|]+?) \| (?P<summary>\S.*)"
    % "|".join(MONTHS))
RECORD = re.compile(r"Recorded: (?P<time>\S+) \| Session: (?P<session>\S+)")
LABEL_LINE = re.compile(r"\*\*(%s):\*\*[ \t]+\S" % "|".join(dict.fromkeys(LABELS + OLD_LABELS)))

# --- the first guard against a credential ----------------------------------------
# The guard finds forms, not meanings. It is a first guard only: the agent writes no credential.
# The parts keep a pattern of this file out of a scan for the same pattern.
_PASSWORD_WORDS = frozenset(("pass" + "word", "passwd", "passphrase"))
_KEY_WORDS = frozenset(("secret", "tok" + "en", "bear" + "er", "apikey"))
# A name, then `:` or `=`, then the first word of the value. The name can be in quotes, and after `export`.
_ASSIGNMENT = re.compile(
    r"(?:(?<![A-Za-z0-9_])(?P<export>export)[ \t]+)?"
    r"(?<![A-Za-z0-9])(?P<quote>[\"']?)(?P<name>[A-Za-z][A-Za-z0-9_-]*)(?P=quote)[ \t]*[:=][ \t\"'`*]*"
    r"(?P<value>[^\s\"'`]+)")
_NAME_PARTS = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z", re.IGNORECASE)
_VARIABLE_NAME = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\Z")
_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,8}\Z")
_BLOB = re.compile(r"(?=.*[A-Z])(?=.*[a-z])(?=.*[0-9])[A-Za-z0-9+/=_-]{20,}\Z")
# The characters of a key or of a token. A value with a bracket is program text, not a key.
_KEY_TEXT = re.compile(r"[A-Za-z0-9_.~/+=:@%-]+\Z")


# What the agent does after each exit code. LOG.md only points here, so a text never permits more than the rules of the
# log: no write by another way, no second write that can make a second entry, and no repair without the user.
NEXT = {
    1: "give the user the message. The entry can be in the log: read the file before you run a command again. "
       "Do not write the file in another way.",
    2: "nothing was added. Correct what the message names, then run the command again. When a line is refused as a "
       "credential and holds none, write it in other words. Never write a credential: name its place, not its value.",
    3: "give the user the message. Do not write the file in another way.",
    5: "stop. Earlier entries stay as they are. Only for a correction, or for later work of the same session, run the "
       "same command with `--again`. The summary of a correction starts with `Correction:`.",
    6: "the log is absent: tell the user that. The log of a project starts with its first entry: LOG.md of the dummies "
       "skill gives the whole `add`.",
    8: "give the user the message and the findings that `page.py check` prints (outside a Git repository, with "
       "`--project <slug>`). Do not repair the file without the user.",
    9: "give the user the message. Read the file. Do not write again.",
}


def say_next(text):
    """The next step, on standard error: standard output holds only the result line."""
    sys.stdout.flush()  # the result line comes first, also in a pipe
    print(f"page.py: next: {text}", file=sys.stderr)


def name_words(name):
    """The words of a name in small letters: `DB_NAME`, `db-name` and `dbName` give `db` and `name`."""
    return [word.lower() for word in re.split(r"[_-]+", _NAME_PARTS.sub("_", name)) if word]


def plain_value(value):
    """True for a value that names a thing: a reference, a variable, a URL or a path. It is no secret text."""
    if value[:1] in "$<{[(%*" or _VARIABLE_NAME.match(value) or "://" in value:
        return True
    # Base64 text can hold `/`. It has capital letters and no file extension, and it can hold `+` and `=`.
    return "/" in value and not {"+", "="} & set(value) and (value == value.lower() or bool(_EXTENSION.search(value)))


def named_value(line):
    """True when a name of the line has a value that looks like a credential.

    The value is the first word after `:` or `=`. It counts only with a letter and a digit, and not when it
    names a thing (`plain_value`). The name decides the smallest length.
    """
    for match in _ASSIGNMENT.finditer(line):
        parts = [word for word in name_words(match["name"]) if not word.isdigit()]
        if parts == ["key"] and re.search(r"(?i)(?<![A-Za-z0-9])api[ \t]+\Z", line[:match.start("name")]):
            parts = ["api", "key"]  # The two words `API key` in a sentence are one name.
        words = set(parts)
        value = match["value"].rstrip(".,;:!?)]}>|")
        if plain_value(value) or not (re.search("[A-Za-z]", value) and re.search("[0-9]", value)):
            continue
        if _PASSWORD_WORDS & words:
            found = len(value) >= 4
        elif _KEY_WORDS & words or (len(parts) > 1 and parts[-1] == "key"):
            # `key` alone is a normal word. As the last word of a longer name it names a credential.
            # A name of two words or more, a name in quotes and an export line are settings, not sentences.
            # After one plain word, 40 or 64 hex characters are a commit identifier.
            setting = len(parts) > 1 or match["quote"] or match["export"]
            found = bool(_KEY_TEXT.match(value)) and (
                len(value) >= 8 if setting else len(value) >= 16 and not _COMMIT.match(value))
        else:
            # An export of another name: only a long text with capital letters, small letters and digits.
            found = bool(match["export"]) and bool(_BLOB.match(value))
        if found:
            return True
    return False


CREDENTIALS = (
    ("private key", re.compile("-----BEGIN [A-Z ]*" + "PRIVATE " + "KEY-----").search),
    ("named value", named_value),
    ("URL with a password", re.compile(r"://[^/\s:@]+:(?![<$*{\[%])[^/\s@]{4,}@").search),
    ("JSON Web Token", re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}").search),
    ("authorization header",
     re.compile(r"(?i)authorization:\s*(?:basic|bear" + r"er)\s+[A-Za-z0-9._~+/=-]{8,}").search),
    ("token form", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}"
                              r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|hvs\.[A-Za-z0-9_-]{20,})").search),
)


# --- the file ---------------------------------------------------------------------

class Log:
    """The log file of this call. `root` and `common` are the main checkout and the shared Git directory, or None."""

    def __init__(self, project):
        found = main_checkout()
        if found:
            if project:
                raise Stop(2, "in a Git repository the log is the file of the repository. Leave --project out.")
            self.root, self.common = found
            self.path = os.path.join(self.root, *LOG_IN_REPOSITORY.split("/"))
            self.project = slug(os.path.basename(self.root))
            return
        if not project:
            raise Stop(2, "the project is not known: the current directory is not in a Git repository with a main "
                          "checkout, or the git command is absent. Add --project <slug>.")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project):
            raise Stop(2, "the project is a slug: small letters, digits, `_` and `-`. Its first character is a letter "
                          "or a digit.")
        self.root = self.common = None
        self.path, self.project = local_log_path(project), project

    @property
    def name(self):
        return short(self.path)

    def read(self):
        try:
            with open(self.path, encoding="utf-8", newline="") as handle:
                return handle.read()
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError) as error:
            raise Stop(3, f"the file is not readable: {self.name}: {type(error).__name__}") from None

    def load(self):
        text = self.read()
        if text is None:
            raise Stop(6, f"the log is absent: {self.name}.")
        return Page(text)

    @contextlib.contextmanager
    def lock(self):
        """One writer at a time. The lock file is in the shared Git directory: Git never shows it."""
        try:
            if self.common:
                path = os.path.join(self.common, "dummies.lock")
            else:
                directory = os.path.dirname(self.path)
                os.makedirs(directory, mode=0o700, exist_ok=True)
                os.chmod(directory, 0o700)
                path = os.path.join(directory, ".lock")
            handle = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as error:
            raise Stop(3, f"the lock of the log is not writable: {type(error).__name__}. Nothing is written.") from None
        try:
            end = time.monotonic() + LOCK_SECONDS
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > end:
                        raise Stop(3, f"another session holds the log for more than {LOCK_SECONDS} seconds: "
                                      f"{short(path)}. Nothing is written.") from None
                    time.sleep(0.05)
                except OSError as error:
                    raise Stop(3, f"the log cannot be locked: {type(error).__name__}. Nothing is written.") from None
            yield
        finally:
            os.close(handle)

    def keep_out_of_commits(self):
        """Stop unless Git ignores the file. `info/exclude` always gets the line of the path, once: a rule in the
        `.gitignore` of the present branch is gone after a checkout of a branch without it."""
        if not self.root:
            return
        for path in (os.path.dirname(self.path), self.path):
            if os.path.islink(path):
                raise Stop(3, f"{short(path)} is a symbolic link. Nothing is written.")
        directory = os.path.dirname(self.path)
        if os.path.isdir(directory):
            top = git("rev-parse", "--show-toplevel", cwd=directory)
            if top and top.returncode == 0 and not os.path.samefile(top.stdout.removesuffix("\n"), self.root):
                raise Stop(3, f"{short(directory)} is a Git repository of its own, so the log could get into a commit "
                              "there. Nothing is written.")
        # `ls-files` ends with 1 for a path that is not tracked, and `check-ignore` with 1 for one that is not ignored.
        tracked = self._ask("ls-files", "--error-unmatch", "--", LOG_IN_REPOSITORY)
        if tracked:
            raise Stop(3, f"Git tracks {LOG_IN_REPOSITORY}, so the log would get into a commit. Nothing is written. The "
                          f"user can end that with `git rm --cached {LOG_IN_REPOSITORY}` and a commit.")
        exclude, line = os.path.join(self.common, "info", "exclude"), f"/{LOG_IN_REPOSITORY}".encode()
        try:
            try:
                with open(exclude, "rb") as handle:
                    old = handle.read()
            except FileNotFoundError:
                old = b""
            missing = line not in old.splitlines()
            if missing:
                os.makedirs(os.path.dirname(exclude), exist_ok=True)
                with open(exclude, "ab") as handle:
                    handle.write((b"\n" if old and not old.endswith(b"\n") else b"") + line + b"\n")
        except OSError as error:
            # Also when another rule ignores the log now: that rule can go with the next checkout.
            raise Stop(3, f"the line {line.decode()} cannot get into {short(exclude)}: {type(error).__name__}. Without it, "
                          "the log could get into a commit of another branch. Nothing is written.") from None
        if not self._ask("check-ignore", "-q", "--", LOG_IN_REPOSITORY):
            if missing:
                os.truncate(exclude, len(old))
            raise Stop(3, f"a rule of the repository (`.gitignore` or `info/exclude`) keeps {LOG_IN_REPOSITORY} visible "
                          "for Git, so the log could get into a commit. Nothing is written.")

    def _ask(self, *arguments):
        """True for exit 0 of a Git question in the main checkout, False for exit 1. Else the write stops."""
        done = git(*arguments, cwd=self.root)
        if done is None or done.returncode not in (0, 1):
            raise Stop(3, f"git {arguments[0]} gave no answer for {LOG_IN_REPOSITORY}. Nothing is written.")
        return done.returncode == 0

    def write(self, text, old):
        def check():
            if self.read() != old:
                raise Stop(3, f"{self.name} changed during the command. Nothing is written.")

        try:
            # The temporary file is in the Git directory: beside the log, `git add` of another session could take it.
            write_text(self.path, text, mode=0o600, temporary_directory=self.common, check=check)
        except OSError as error:
            raise Stop(3, f"the file is not writable: {self.name}: {type(error).__name__}") from None


def system_zone():
    """The zone of the system clock now, as a label and a fixed offset. The label is the offset when the zone has no name."""
    moment = now().astimezone()
    offset = int(moment.utcoffset().total_seconds() // 60)
    fixed = "UTC%s%02d:%02d" % ("-" if offset < 0 else "+", abs(offset) // 60, abs(offset) % 60)
    text = f"{moment.tzname()} ({fixed})"
    return text if parse_zone(text) else f"{fixed} ({fixed})"


# --- the text of the log ----------------------------------------------------------

def frontmatter(text):
    """(fields, offset of the body). Only the `key: value` lines of the first block are read."""
    lines = (text or "").split("\n")
    if lines[0].strip() != "---":
        return {}, 0
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            fields = {}
            for line in lines[1:index]:
                match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_-]*):[ \t]*(.*)", line)
                if match:
                    value = match.group(2).strip()
                    if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
                        value = value[1:-1]
                    fields[match.group(1)] = value
            return fields, sum(len(line) + 1 for line in lines[:index + 1])
    return {}, 0


class Entry:
    def __init__(self, text, start):
        self.text, self.start = text, start
        self.heading = text.split("\n", 1)[0].rstrip()
        self.match = HEADING.fullmatch(self.heading)
        record = next((RECORD.fullmatch(line.strip()) for line in text.split("\n")[1:6] if RECORD.fullmatch(line.strip())),
                      None)
        self.session = record.group("session") if record else None

    def moment(self):
        """The time of the heading as a number for a comparison, or None."""
        if not self.match:
            return None
        hour = int(self.match["hour"]) % 12 + (12 if self.match["half"] == "PM" else 0)
        try:
            return datetime.datetime(int(self.match["year"]), MONTHS.index(self.match["month"]) + 1,
                                     int(self.match["day"]), hour, int(self.match["minute"]))
        except ValueError:
            return None

    def labels(self):
        """The label lines of the new form or of the old form, in the order of the entry."""
        return [line.strip() for line in self.text.split("\n") if LABEL_LINE.match(line.strip())]


class Page:
    """The text of a log, split at its entries heading. The entries are the `###` blocks below it."""

    def __init__(self, text):
        self.text = text
        self.fields, self.body_start = frontmatter(text)
        lines = text.split("\n")
        offsets, total = [], 0
        for line in lines:
            offsets.append(total)
            total += len(line) + 1
        fenced, marks = False, []
        for index, line in enumerate(lines):
            if offsets[index] < self.body_start:
                continue
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
            elif not fenced and line.rstrip() == ENTRIES_HEADING:
                marks.append(index)
        self.headings = len(marks)
        self.head, self.preamble, self.footer, self.entries = text, "", "", []
        if self.headings != 1:
            return
        first = marks[0] + 1
        starts, stop, fenced = [], len(lines), False
        for index in range(first, len(lines)):
            line = lines[index]
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
            elif not fenced and line.startswith("### "):
                starts.append(index)
            elif not fenced and line.startswith(("# ", "## ")):
                stop = index
                break
        end_of = lambda index: offsets[index] if index < len(lines) else len(text)  # noqa: E731
        self.head = text[:end_of(first)]
        self.preamble = text[end_of(first):end_of(starts[0] if starts else stop)]
        self.footer = text[end_of(stop):]
        for number, index in enumerate(starts):
            last = starts[number + 1] if number + 1 < len(starts) else stop
            self.entries.append(Entry("\n".join(lines[index:last]).rstrip(), offsets[index]))


def parse_zone(value):
    """(label, tzinfo) of a zone text, or None."""
    value = (value or "").strip()
    if value.upper() == "UTC":
        value = "UTC (UTC+00:00)"
    match = ZONE.fullmatch(value)
    if not match or int(match["hours"]) > 14 or int(match["minutes"]) > 59:
        return None
    delta = datetime.timedelta(hours=int(match["hours"]), minutes=int(match["minutes"]))
    return match["label"], datetime.timezone(delta if match["sign"] == "+" else -delta)


def now():
    """The time of the clock. `DUMMIES_NOW` replaces the clock in a test."""
    fixed = os.environ.get("DUMMIES_NOW")
    moment = datetime.datetime.fromisoformat(fixed) if fixed else datetime.datetime.now(datetime.timezone.utc)
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)


def heading_text(moment, label, agent, model, summary):
    return (f"### {MONTHS[moment.month - 1]} {moment.day}, {moment.year}, {moment.hour % 12 or 12}:{moment.minute:02d} "
            f"{'AM' if moment.hour < 12 else 'PM'} {label} | Agent: {agent} | Model: {model} | {summary}")


def clean(value):
    """One line with no field separator."""
    return re.sub(r"\s+", " ", str(value).replace("|", "/")).strip()


def credential(text):
    """(line number, kind) of the first line that looks like a credential, or None."""
    for number, line in enumerate(text.split("\n"), 1):
        for kind, found in CREDENTIALS:
            if found(line):
                return number, kind
    return None


def capitals(text):
    """True when the text has one item in capital letters: three words or more with no small letter."""
    run = strong = 0
    for word in text.split():
        letters = [letter for letter in word if letter.isalpha()]
        if any(letter.islower() for letter in letters):
            run = strong = 0
            continue
        run += 1
        strong += len(letters) >= 2
        if run >= 3 and strong >= 2:
            return True
    return False


def label_part(text):
    """The lines of an entry text from its first label to its last label."""
    lines = text.split("\n")
    marks = [index for index, line in enumerate(lines) if LABEL_LINE.match(line.strip())]
    if not marks:
        return ""
    end = next((index for index in range(marks[-1] + 1, len(lines))
                if not lines[index].strip() or lines[index].startswith("#")), len(lines))
    return "\n".join(lines[marks[0]:end])


def findings(page):
    """The contract findings of a log: a list of (rule, detail)."""
    found = []
    zone = parse_zone(page.fields.get("timezone"))
    if not page.body_start:
        found.append(("frontmatter", "the log has no frontmatter block with `type`, `title`, `description`, "
                                     "`order` and `timezone`"))
    else:
        for key in ("type", "title", "description"):
            if not page.fields.get(key):
                found.append((key, f"the frontmatter has no `{key}`"))
        if page.fields.get("order") != "newest-first":
            found.append(("order_field", "the frontmatter field `order` is not `newest-first`"))
        if not zone:
            found.append(("timezone", "the frontmatter field `timezone` is not a label and a fixed offset, "
                                      "for example `UTC (UTC+00:00)`"))
    if not re.search(r"(?m)^## Update contract\b", page.text[page.body_start:]):
        found.append(("contract_section", "the log has no `## Update contract` section"))
    if page.headings != 1:
        found.append(("entries_heading", f"the log has {page.headings} lines `{ENTRIES_HEADING}`, not one"))
        return found
    before = None
    for number, entry in enumerate(page.entries, 1):
        where = f"entry {number}"
        if not entry.match:
            found.append(("heading_form", f"{where}: the heading is not `### <Mon D, YYYY, H:MM AM|PM> <zone> | "
                                          "Agent: <agent> | Model: <model> | <summary>`"))
        else:
            if zone and entry.match["zone"] != zone[0]:
                found.append(("heading_zone", f"{where}: the zone of the heading is not the zone of the log"))
            moment = entry.moment()
            if moment is None:
                found.append(("heading_form", f"{where}: the date of the heading is not a date"))
            elif before is not None and moment > before:
                found.append(("newest_first", f"{where}: the entry is newer than the entry above it"))
            before = moment if moment is not None else before
        names = [LABEL_LINE.match(line).group(1) for line in entry.labels()]
        if names not in (list(LABELS), list(OLD_LABELS)):
            found.append(("labels", f"{where}: the labels are not Important, Open, Next, Goal in this order, and not "
                                    "Goal, Executed, Relevance, Effects, Next of the old form"))
        elif not capitals(label_part(entry.text)):
            found.append(("capitals", f"{where}: no item of the labels is in capital letters"))
        hit = credential(entry.text)
        if hit:
            found.append(("credential", f"{where}: line {hit[0]} of the entry looks like a credential ({hit[1]})"))
    return found


# --- the session ------------------------------------------------------------------

def session_models(path):
    """The models of the assistant messages of a session file, in the order of their first use."""
    models = []
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                message = item.get("message") if isinstance(item, dict) else None
                if not isinstance(message, dict) or message.get("role") != "assistant" or item.get("isSidechain"):
                    continue
                model = message.get("model")
                if isinstance(model, str) and model.strip() and not model.startswith("<") and clean(model) not in models:
                    models.append(clean(model))
    except OSError:
        return []
    return models


def session_id_of(path):
    """The session identifier of a session file: the `id` of its first line, or the file name."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            first = json.loads(handle.readline())
        for key in ("id", "sessionId"):
            if isinstance(first, dict) and isinstance(first.get(key), str) and first[key].strip():
                return first[key].strip()
    except (OSError, ValueError):
        pass
    return os.path.splitext(os.path.basename(path))[0]


def session_facts(args, env=None):
    """The agent, the model and the session of this session: from the session data, then from the arguments."""
    env = os.environ if env is None else env
    record = herdr_agent(env)
    # A harness that this kit edition lacks is refused before a session file of it is read.
    harness = edition_harness(detect_harness(args.harness, env, record))
    session, session_file = args.session, None
    if harness == "pi":
        session = session or env.get("PI_SESSION_ID")
        session_file = env.get("PI_SESSION_FILE")
    elif harness == "claude":
        session = session or env.get("CLAUDE_CODE_SESSION_ID")
    elif harness == "agy":
        # Each shell command of agy has the conversation identifier. No file of agy is read.
        session = session or env.get("ANTIGRAVITY_CONVERSATION_ID")
    held = (record or {}).get("agent_session") or {}
    if record and record.get("agent") == harness and isinstance(held.get("value"), str):
        if held.get("kind") == "path":
            session_file = session_file or held["value"]
        else:
            session = session or held["value"]
    if harness == "claude" and not session_file and session:
        base = env.get("CLAUDE_CONFIG_DIR") or os.path.join(home(), ".claude")
        hits = glob.glob(os.path.join(glob.escape(base), "projects", "*", glob.escape(session) + ".jsonl"))
        session_file = hits[0] if len(hits) == 1 else None
    if session_file and not os.path.isfile(session_file):
        session_file = None
    if session_file and not session:
        session = session_id_of(session_file)
    models = session_models(session_file) if session_file else []
    source = "session file"
    if not models and harness == "pi" and env.get("PI_MODEL"):
        models, source = [clean(env["PI_MODEL"])], "PI_MODEL"
    if not models and args.model:
        models, source = [clean(args.model)], "argument"
    if not models:
        models, source = ["unknown"], "not known"
    agent = AGENTS.get(harness)
    if not agent:
        raise Stop(2, f"the agent is not known: add {harness_options()}")
    return {"agent": agent, "model": ", ".join(models), "source": source,
            "session": clean(session).replace(" ", "-") if session else "unknown"}


# --- the commands -----------------------------------------------------------------

def page_zone(page, name):
    zone = parse_zone(page.fields.get("timezone"))
    if not zone:
        raise Stop(8, f"{name} has no valid `timezone` field in its frontmatter.")
    return zone


def new_text(project, zone):
    """The text of a new log, from the template of the skill."""
    try:
        with open(TEMPLATE, encoding="utf-8") as handle:
            template = handle.read()
    except OSError:
        raise Stop(2, "the template of the skill is absent: page-template.md") from None
    return template.replace("{title}", f"{project} human session log").replace("{slug}", project).replace("{zone}", zone)


def checked_body(body):
    """The body of an entry with no outer blank line, or a stop with the rule that it breaks."""
    lines = [line.rstrip() for line in body.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    body = "\n".join(lines)
    if not body:
        raise Stop(2, "the body is empty. Give it on standard input.")
    fenced = False
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced and re.match(r"#{1,3} ", line):
            raise Stop(2, "a heading in the body has four `#` or more. A `###` line starts a new entry.")
    if fenced:
        raise Stop(2, "a fenced block of the body has no end line")
    names = [LABEL_LINE.match(line.strip()).group(1) for line in lines if LABEL_LINE.match(line.strip())]
    if names != list(LABELS):
        raise Stop(2, "the body starts with four lines in this order and form: **Important:** text, **Open:** text, "
                      "**Next:** text, **Goal:** text")
    if not capitals(label_part(body)):
        raise Stop(2, "write the most important item of the four labels in CAPITAL LETTERS: three words or more")
    spaced = []
    for line in lines:
        # A reader shows each label as its own paragraph only with an empty line before it.
        if LABEL_LINE.match(line.strip()) and spaced and spaced[-1]:
            spaced.append("")
        spaced.append(line)
    return "\n".join(spaced)


def with_entry(page, entry):
    """The text of the log with the entry directly below the entries heading, above each older entry."""
    if page.entries:
        start = page.entries[0].start
        return page.text[:start] + entry + "\n\n" + page.text[start:]
    rest = page.preamble.replace(PLACEHOLDER, "", 1).strip()
    parts = [page.head.rstrip(), entry, rest, page.footer.rstrip()]
    return "\n\n".join(part for part in parts if part) + "\n"


def prove(before, after, entry):
    """Stop unless the text `after` holds the new entry first, then each older entry with no change."""
    if ([entry] + [one.text for one in before.entries] != [one.text for one in after.entries]
            or before.head.rstrip() != after.head.rstrip() or before.footer.rstrip() != after.footer.rstrip()):
        raise Stop(9, "the new entry is not above the older entries, or an older text changed")


def command_add(args):
    # The switch of the user comes first: with the log off, add needs no log file and no session data.
    if log_state() == "off":
        print("log: off, no entry")
        say_next("the user turned the log off. Give no `added:` line.")
        return
    log = Log(args.project)
    summary = clean(args.summary or "")
    if not summary or len(summary.split()) > SUMMARY_WORDS:
        raise Stop(2, f"--summary is the result of the session in 1 to {SUMMARY_WORDS} words")
    try:
        written = sys.stdin.buffer.read().decode("utf-8")
    except (OSError, UnicodeError) as error:
        raise Stop(2, f"the body is not readable: {type(error).__name__}") from None
    for part, text in (("summary", summary), ("body", written.replace("\r\n", "\n").lstrip("\n"))):
        hit = credential(text)
        if hit:
            raise Stop(2, f"refused: line {hit[0]} of the {part} looks like a credential ({hit[1]}). "
                          "No credential in the log.")
    body = checked_body(written)
    facts = session_facts(args)
    if facts["session"] == "unknown":
        raise Stop(2, "the session is not known: add --session <id>. Give the identifier that the harness has for "
                      "this session. When the harness has none, make one new unique text and give it in each add "
                      "of this session.")
    with log.lock():
        log.keep_out_of_commits()
        text = log.read()
        before = Page(new_text(log.project, system_zone()) if text is None else text)
        if before.headings != 1:
            raise Stop(8, f"{log.name} has {before.headings} lines `{ENTRIES_HEADING}`, not one.")
        zone = page_zone(before, log.name)
        same = [] if args.again else [one for one in before.entries if one.session == facts["session"]]
        if same:
            raise Stop(5, f"this session has an entry already ({same[0].heading[4:].split(' | ')[0]}). Earlier entries "
                          "stay as they are. For a correction or for later work of the same session, add a new entry "
                          "with --again.")
        moment = now().astimezone(zone[1])
        heading = heading_text(moment, zone[0], facts["agent"], facts["model"], summary)
        if any(one.heading == heading for one in before.entries):
            raise Stop(5, "an entry with this heading is in the log already. Change the summary.")
        entry = (f"{heading}\n\nRecorded: {moment.isoformat(timespec='seconds')} | Session: {facts['session']}\n\n{body}")
        after = with_entry(before, entry)
        # The first proof comes before the write, so a fault here changes no file. The second one reads the file back.
        try:
            prove(before, Page(after), entry)
        except Stop as stop:
            raise Stop(8, f"{log.name} cannot take the entry: {stop}. Nothing is written.") from None
        log.write(after, text)
        try:
            proven = log.read() == after
        except Stop:  # Not exit 3: the entry can be in the file.
            proven = False
        if not proven:
            raise Stop(9, f"the write to {log.name} is not proven: the file does not give the written text back.")
    print(f"added: {log.name} | {heading[4:].split(' | ')[0]} | Agent: {facts['agent']} | Model: {facts['model']} "
          f"({facts['source']}) | older entries unchanged: {len(before.entries)}")
    say_next("give the user the `added:` line.")


def command_recent(args):
    log = Log(args.project)
    page = log.load()
    print(f"log: {log.name} | zone: {page.fields.get('timezone', 'not set')} | entries: {len(page.entries)}")
    print("The log gives the last checked state, not a live status. Check a fact that can change before you act on it.")
    for number, entry in enumerate(page.entries[:max(1, args.entries)]):
        print()
        lines = entry.text.split("\n")
        if number == 0:
            print("\n".join(lines[:args.lines]))
            if len(lines) > args.lines:
                print(f"[more lines of this entry in the log: {len(lines) - args.lines}]")
        else:
            print(lines[0])
            # The new form gives three lines. The old form has no `Open` label: it gives two lines.
            print("\n".join(line for line in entry.labels()
                            if line.startswith(("**Important:**", "**Open:**", "**Relevance:**", "**Next:**"))))
    if not page.entries:
        print("\nThe log has no entry.")
    elif len(page.entries) > args.entries:
        print(f"\n[older entries in the log: {len(page.entries) - args.entries}]")


def command_check(args):
    log = Log(args.project)
    page = log.load()
    found = findings(page)
    for rule, detail in found:
        print(f"finding: {rule}: {detail}")
    if found:
        raise Stop(8, f"check: {len(found)} findings in {log.name}")
    print(f"check: valid | {log.name} | entries: {len(page.entries)} | zone: {page.fields['timezone']}")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="page.py", description="Keep the human session log of a project.",
        epilog="The variable DUMMIES_NOW (an ISO time) replaces the clock. It is for tests only.")
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--project", help="the name of the project, only outside a Git repository")
    shared.add_argument("--harness", choices=EDITION_HARNESSES)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("add", parents=[shared])
    one.add_argument("--summary", required=True)
    one.add_argument("--again", action="store_true")
    one.add_argument("--model")
    one.add_argument("--session")
    one = commands.add_parser("recent", parents=[shared])
    one.add_argument("--entries", type=int, default=3)
    one.add_argument("--lines", type=int, default=60)
    commands.add_parser("check", parents=[shared])
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        if stop.code:
            say_next(NEXT[2])
        raise
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        # A harness that this kit edition lacks is refused before each command, before the log, the state file,
        # the body or a session file is read. With no detected harness each command runs as before.
        edition_harness(detect_harness(args.harness, os.environ, herdr_agent()))
        {"add": command_add, "recent": command_recent, "check": command_check}[args.command](args)
    except Stop as stop:
        print(f"page.py: {stop}", file=sys.stderr)
        say_next(NEXT[stop.code])
        return stop.code
    except Exception as error:  # A fault of the script: one line and a fixed code, no trace.
        print(f"page.py: fault of the script: {type(error).__name__}: {error}", file=sys.stderr)
        say_next(NEXT[1])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
